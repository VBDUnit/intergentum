# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Unit-тесты сериализации 078 — замысел реализации (канон — в contract-тестах): служебный varint, свёртка,
каскад минимальной ширины, свойства конечной магии, режимы и пределы как аргументы, отчёт потока."""
import datetime
import decimal

from kernel.serialization import (BlockSizeError, IncompatibleValueError, SerializationError, format as fmt,
                                  kernel_deserialize_non_atomic, kernel_deserialize_stream_non_atomic,
                                  kernel_deserialize_value_non_atomic, kernel_serialize_non_atomic,
                                  kernel_serialize_value_non_atomic)
from tests.base import FmaosTestCase


class VintTest(FmaosTestCase):
    def test_write_read_boundaries(self):
        for value in (0, 1, 127, 128, 16383, 16384, 2 ** 32, 2 ** 63, 2 ** 64 - 1):
            out = bytearray()
            fmt.write_vint(value, out)
            self.assertEqual(fmt.read_vint(bytes(out) + b'\xff', 0), (value, len(out)))
        self.assertEqual(bytes(out), b'\xff' * 9 + b'\x01')          # 2**64-1 — десять байт, предел контракта

    def test_truncated_and_overlong_are_errors(self):
        with self.assertRaises(ValueError):
            fmt.read_vint(b'\x80\x80', 0)
        with self.assertRaises(ValueError):
            fmt.read_vint(b'\x80' * 10 + b'\x01', 0)


class ChecksumTest(FmaosTestCase):
    def test_fold_is_xor_of_little_endian_words_with_zero_padded_tail(self):
        self.assertEqual(fmt.fold_checksum(b''), 0)
        self.assertEqual(fmt.fold_checksum(b'\x01'), 1)
        self.assertEqual(fmt.fold_checksum(b'\x00' * 7 + b'\x01'), 1 << 56)
        self.assertEqual(fmt.fold_checksum(b'\x01' * 8 + b'\x01' * 8), 0)
        self.assertEqual(fmt.fold_checksum(b'\x01' * 8 + b'\x02'), 0x0101010101010101 ^ 0x02)
        self.assertEqual(fmt.fold_checksum(memoryview(b'\xff' * 9)), 0x00FF_FFFF_FFFF_FFFF ^ 0xFF00_0000_0000_0000 ^ 0xFF)


class MagicTest(FmaosTestCase):
    def test_constant_b_is_date_reversed_plus_number_and_magics_are_distinct(self):
        self.assertEqual(fmt.END_MAGIC[4:8], b'\x92\x19\x09\x05')
        self.assertEqual(int.from_bytes(fmt.END_MAGIC[8:], 'little'), 1992090519920905)
        self.assertNotEqual(fmt.START_MAGIC, fmt.EMPTY_MAGIC)
        self.assertEqual(fmt.START_MAGIC[:3], fmt.EMPTY_MAGIC[:3])
        self.assertNotIn(fmt.MAGIC_PREFIX, fmt.END_MAGIC)
        self.assertNotIn(fmt.END_MAGIC[:4], fmt.START_MAGIC + fmt.EMPTY_MAGIC)


class WidthCascadeTest(FmaosTestCase):
    def test_signed_and_unsigned_boundaries_pick_the_next_width(self):
        def type_of(value):
            block = kernel_serialize_value_non_atomic(value)
            head = len(fmt.START_MAGIC) + 4 + 2
            _, shift = fmt.read_vint(block, head)
            return fmt.unpack_u16_from(block, shift)[0]
        self.assertEqual([type_of(v) for v in (255, 256, 65535, 65536, 2 ** 32 - 1, 2 ** 32, 2 ** 64 - 1, 2 ** 64)],
                         [fmt.T_U8, fmt.T_U16, fmt.T_U16, fmt.T_U32, fmt.T_U32, fmt.T_U64, fmt.T_U64, fmt.T_BIG_INT])
        self.assertEqual([type_of(v) for v in (-128, -129, -32768, -32769, -2 ** 31, -2 ** 31 - 1, -2 ** 63, -2 ** 63 - 1)],
                         [fmt.T_I8, fmt.T_I16, fmt.T_I16, fmt.T_I32, fmt.T_I32, fmt.T_I64, fmt.T_I64, fmt.T_BIG_INT])


class ArgumentsTest(FmaosTestCase):
    def test_modes_and_limits_are_validated(self):
        with self.assertRaises(ValueError):
            kernel_serialize_value_non_atomic(1, on_incompatible=fmt.ON_WARN_SKIP)      # без приёмника предупреждений
        with self.assertRaises(ValueError):
            kernel_serialize_value_non_atomic(1, max_depth=0)
        with self.assertRaises(ValueError):
            kernel_deserialize_non_atomic(kernel_serialize_value_non_atomic(1), max_depth=0)
        with self.assertRaises(ValueError):
            kernel_deserialize_stream_non_atomic(b'', on_unknown='drop')

    def test_subclasses_and_bad_strings_are_foreign(self):
        class MyInt(int):
            pass
        with self.assertRaises(IncompatibleValueError):
            kernel_serialize_value_non_atomic(MyInt(3))
        with self.assertRaises(IncompatibleValueError) as caught:
            kernel_serialize_value_non_atomic(['ok', '\udc80'])
        self.assertIn('UTF-8', str(caught.exception))
        self.assertIsInstance(caught.exception.offset, int)

    def test_bytearray_and_memoryview_travel_as_bytes(self):
        self.assertEqual(kernel_deserialize_value_non_atomic(kernel_serialize_value_non_atomic(bytearray(b'ab'))), b'ab')
        self.assertEqual(kernel_deserialize_value_non_atomic(kernel_serialize_value_non_atomic(memoryview(b'cd'))), b'cd')

    def test_size_limit_stops_the_writer_early(self):
        with self.assertRaises(BlockSizeError):
            kernel_serialize_non_atomic((b'x' * 100 for _ in range(10 ** 6)), max_block_bytes=10_000)

    def test_datetime_without_offset_tzinfo_is_naive_and_out_of_range_moment_is_an_error(self):
        moment = datetime.datetime(2026, 1, 1)
        self.assertIsNone(kernel_deserialize_value_non_atomic(kernel_serialize_value_non_atomic(moment)).tzinfo)
        body = fmt.pack_u16(fmt.T_DATETIME) + (2 ** 62).to_bytes(8, 'little') + b'\x00'
        from tests.contract.kernel.serialization_078._support import raw_block
        with self.assertRaises(SerializationError):
            kernel_deserialize_value_non_atomic(raw_block(body))
        with self.assertRaises(SerializationError):
            kernel_deserialize_value_non_atomic(raw_block(fmt.pack_u16(fmt.T_DECIMAL) + fmt.pack_u16(fmt.T_STRING) + b'\x02xy'))
        with self.assertRaises(SerializationError):
            kernel_deserialize_value_non_atomic(raw_block(fmt.pack_u16(fmt.T_FRACTION) + b'\x00\x01\x01' + b'\x00\x01\x00'))
        self.assertEqual(kernel_deserialize_value_non_atomic(kernel_serialize_value_non_atomic(decimal.Decimal('-0'))),
                         decimal.Decimal('-0'))


class StreamReportTest(FmaosTestCase):
    def test_report_ranges_cover_garbage_and_broken_blocks(self):
        good = kernel_serialize_value_non_atomic('ok')
        broken = bytearray(good)
        broken[-1] ^= 0xFF
        stream = b'zz' + bytes(broken) + b'q' + good + b'tail'
        values, report = kernel_deserialize_stream_non_atomic(stream)
        self.assertEqual(values, (('ok',),))
        self.assertEqual(report.blocks, 1)
        self.assertEqual([(r.offset, r.end) for r in report.skipped], [(0, 2), (2, 2 + len(good) + 1), (2 + 2 * len(good) + 1, len(stream))])
        self.assertIn('конечная магия', report.skipped[1].reason)
        self.assertEqual(kernel_deserialize_stream_non_atomic(b''), ((), report.__class__(0, ())))
