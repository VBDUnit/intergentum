# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конверт блока (арх 078 §2) и тест-набор канона №1–4, 7: магии, версия, свёртка над телом «как едет», сжатие,
вырожденный блок, предел блока, порча и ресинхронизация сканом, незнакомый id — ошибка с позицией."""
import struct
import zlib

from kernel.serialization import (BlockIntegrityError, BlockSizeError, FormatVersionError, SerializationError,
                                  UnknownTypeError, format as fmt, kernel_deserialize_non_atomic,
                                  kernel_deserialize_stream_non_atomic, kernel_deserialize_value_non_atomic,
                                  kernel_serialize_non_atomic, kernel_serialize_value_non_atomic)
from tests.contract.kernel.serialization_078._support import (SerializationContractCase, raw_block, u16, vint,
                                                              xor_words)


class EnvelopeTest(SerializationContractCase):
    def test_magics_version_flags_length_checksum_end_magic_byte_for_byte(self):
        block = kernel_serialize_value_non_atomic(7)
        body = u16(fmt.T_U8) + b'\x07'
        self.assertEqual(fmt.START_MAGIC, b'\x09\xf8\x2f\x01')     # 19920905 как u32 LE — вердикт архитектора
        self.assertEqual(fmt.EMPTY_MAGIC, b'\x09\xf8\x2f\x02')
        self.assertEqual(fmt.END_MAGIC[:4], b'\x05\x09\x19\x92')
        self.assertEqual(len(fmt.END_MAGIC), 16)
        self.assertEqual(block, fmt.START_MAGIC + struct.pack('<I', fmt.VERSION) + b'\x00\x00' + vint(len(body)) + body
                         + struct.pack('<Q', xor_words(body)) + fmt.END_MAGIC)
        # Конечная магия — невалидный UTF-8, без самоперекрытий, стартовой магии внутри нет.
        with self.assertRaises(UnicodeDecodeError):
            fmt.END_MAGIC.decode('utf-8')
        self.assertEqual([k for k in range(1, 16) if fmt.END_MAGIC[:k] == fmt.END_MAGIC[-k:]], [])
        self.assertNotIn(fmt.START_MAGIC[:3], fmt.END_MAGIC)

    def test_degenerate_block_is_four_bytes_and_differs_from_a_block_with_an_empty_value(self):
        empty = kernel_serialize_non_atomic(())
        self.assertEqual(empty, fmt.EMPTY_MAGIC)
        self.assertEqual(kernel_deserialize_non_atomic(empty), ((), 4))
        with_empty_value = kernel_serialize_value_non_atomic('')
        self.assertNotEqual(with_empty_value, empty)
        self.assertEqual(kernel_deserialize_value_non_atomic(with_empty_value), '')

    def test_empty_values_do_not_vanish_or_shift(self):
        """Канон-тест 2: `["", b"", [], "после"]` — ровно четыре значения, первые три пустые."""
        back = kernel_deserialize_value_non_atomic(kernel_serialize_value_non_atomic(['', b'', [], 'после']))
        self.assertEqual(back, ['', b'', [], 'после'])
        values, _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic(('', b'', [], 'после')))
        self.assertEqual(values, ('', b'', [], 'после'))

    def test_bytes_of_any_content_travel_untouched_and_text_is_distinguished_by_id(self):
        """Канон-тесты 1 и 3: любые байты побайтно; `"AB"` и `b"AB"` различены типом, не содержимым."""
        payload = b'\x00\xff\xfe' + fmt.START_MAGIC + fmt.END_MAGIC[:4] + bytes(range(256)) * 3 + 'текст'.encode() + b'\x80\x81'
        self.assertEqual(kernel_deserialize_value_non_atomic(kernel_serialize_value_non_atomic(payload)), payload)
        text, raw = kernel_deserialize_value_non_atomic(kernel_serialize_value_non_atomic(('AB', b'AB')))
        self.assertIsInstance(text, str)
        self.assertIsInstance(raw, bytes)
        self.assertEqual(text.encode(), raw)
        valid_utf8_bytes = 'привет'.encode()
        self.assertIsInstance(kernel_deserialize_value_non_atomic(kernel_serialize_value_non_atomic(valid_utf8_bytes)), bytes)

    def test_compression_flag_round_trips_and_checksum_covers_the_body_as_shipped(self):
        value = ['повтор ' * 1000, b'\x00' * 5000]
        plain = kernel_serialize_value_non_atomic(value)
        packed = kernel_serialize_value_non_atomic(value, compress=True)
        self.assertLess(len(packed), len(plain) // 2)
        self.assertEqual(kernel_deserialize_value_non_atomic(packed), value)
        head = len(fmt.START_MAGIC) + 4
        self.assertEqual(struct.unpack_from('<H', packed, head)[0] & fmt.FLAG_COMPRESSED, fmt.FLAG_COMPRESSED)
        length, shift = fmt.read_vint(packed, head + 2)
        body = packed[shift:shift + length]
        self.assertEqual(struct.unpack_from('<Q', packed, shift + length)[0], xor_words(body), 'свёртка — над сжатым телом')
        self.assertEqual(zlib.decompress(body)[:2], u16(fmt.T_LIST))

    def test_version_mismatch_and_foreign_magic_are_refused_honestly(self):
        body = u16(fmt.T_U8) + b'\x01'
        with self.assertRaises(FormatVersionError):
            kernel_deserialize_non_atomic(raw_block(body, version=fmt.VERSION + 1))
        with self.assertRaises(SerializationError):
            kernel_deserialize_non_atomic(fmt.MAGIC_PREFIX + b'\x07' + raw_block(body)[4:])
        with self.assertRaises(SerializationError):
            kernel_deserialize_non_atomic(b'')
        with self.assertRaises(SerializationError):
            kernel_deserialize_non_atomic(raw_block(body, flags=0x0002))       # резервные флаги обязаны быть 0

    def test_corruption_is_caught_by_checksum_and_end_magic_and_truncation_by_length(self):
        body = u16(fmt.T_STRING) + vint(5) + b'hello'
        good = raw_block(body)
        broken = bytearray(good)
        broken[len(fmt.START_MAGIC) + 4 + 2 + 1 + 4] ^= 0x01        # байт внутри тела
        with self.assertRaises(BlockIntegrityError):
            kernel_deserialize_non_atomic(bytes(broken))
        with self.assertRaises(BlockIntegrityError):
            kernel_deserialize_non_atomic(good[:-1] + bytes((good[-1] ^ 0xFF,)))       # конечная магия
        with self.assertRaises(SerializationError) as caught:
            kernel_deserialize_non_atomic(good[:len(good) // 2])     # обрыв
        self.assertIsInstance(caught.exception.offset, int)
        with self.assertRaises(UnknownTypeError) as caught:
            kernel_deserialize_non_atomic(raw_block(u16(0x7FFF)))
        self.assertEqual(caught.exception.offset, len(fmt.START_MAGIC) + 4 + 2 + 1, 'позиция незнакомого id')
        with self.assertRaises(SerializationError):
            kernel_deserialize_non_atomic(raw_block(body + b'\x00'))  # мусор после последнего значения в теле

    def test_block_size_limit_refuses_on_write_not_truncates(self):
        """Канон-тест 4: блок сверх предела — внятный отказ на укладке."""
        big = b'x' * 10_000
        with self.assertRaises(BlockSizeError):
            kernel_serialize_value_non_atomic(big, max_block_bytes=1_000)
        self.assertEqual(len(kernel_deserialize_value_non_atomic(kernel_serialize_value_non_atomic(big, max_block_bytes=20_000))), 10_000)
        block = kernel_serialize_value_non_atomic(big)
        with self.assertRaises(BlockSizeError):
            kernel_deserialize_non_atomic(block, max_block_bytes=1_000)   # и читатель не читает обещанный эксабайт

    def test_stream_resynchronises_by_scanning_for_the_start_magic(self):
        """Канон-тест 7: порча середины кадра — этот блок теряется, следующий ловится, поток жив."""
        first = kernel_serialize_value_non_atomic('первый')
        second = kernel_serialize_value_non_atomic({'второй': [1, 2]})
        third = kernel_serialize_non_atomic(())
        inner = fmt.START_MAGIC + 'внутри тела стартовая магия'.encode()
        fourth = kernel_serialize_value_non_atomic(inner)
        spoiled = bytearray(first)
        spoiled[len(fmt.START_MAGIC) + 4 + 2 + 1 + 3] ^= 0xFF
        stream = b'\x00\x01' + 'мусор'.encode() + bytes(spoiled) + b'\xff\xfe' + second + third + fourth
        values, report = kernel_deserialize_stream_non_atomic(stream)
        self.assertEqual(values, (({'второй': [1, 2]},), (), (inner,)))
        self.assertGreaterEqual(len(report.skipped), 1, 'битый блок учтён как пропущенный')
        self.assertEqual(report.blocks, 3)

    def test_unknown_id_policy_warn_skip_drops_the_whole_block_and_continues(self):
        good = kernel_serialize_value_non_atomic(1)
        bad = raw_block(u16(0x7FFE))
        with self.assertRaises(UnknownTypeError):
            kernel_deserialize_stream_non_atomic(bad + good)
        values, report = kernel_deserialize_stream_non_atomic(bad + good, on_unknown=fmt.ON_WARN_SKIP)
        self.assertEqual(values, ((1,),))
        self.assertEqual(len(report.skipped), 1)
        self.assertIn('0x7ffe', report.skipped[0].reason.lower())
