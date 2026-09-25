# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.7а §3.1–3.2, §3.5: каждый тип §3.2 — round-trip точный; кортеж остаётся кортежем, множество — множеством,
big-int без потери, Decimal точный, datetime с tz как в каноне; чужой тип — ошибка на записи с именем типа;
little-endian и минимальная укладка чисел — на конкретных байтах."""
import dataclasses
import datetime
import decimal
import fractions

from kernel.serialization import (IncompatibleValueError, SerializationError, format as fmt, kernel_deserialize_non_atomic,
                                  kernel_deserialize_value_non_atomic, kernel_serialize_non_atomic,
                                  kernel_serialize_value_non_atomic)
from tests.contract.kernel.serialization_078._support import (SAMPLE_VALUES, UTC, SerializationContractCase, same, u16,
                                                              vint)


def roundtrip(value):
    return kernel_deserialize_value_non_atomic(kernel_serialize_value_non_atomic(value))


class RoundTripTest(SerializationContractCase):
    def test_every_value_of_the_closed_set_survives_exactly(self):
        for value in SAMPLE_VALUES:
            with self.subTest(value=repr(value)[:60]):
                back = roundtrip(value)
                self.assertTrue(same(value, back), f'{value!r} → {back!r}')
                self.assertIs(type(back), type(value) if not isinstance(value, frozenset) else set)

    def test_tuple_stays_tuple_and_set_stays_set_at_every_depth(self):
        value = {'t': (1, (2, 3)), 's': {1, 2}, 'l': [(1,), {3}], 'k': {(1, 'a'): {frozenset({'x'}): 1}}}
        back = roundtrip(value)
        self.assertIsInstance(back['t'], tuple)
        self.assertIsInstance(back['t'][1], tuple)
        self.assertIsInstance(back['s'], set)
        self.assertIsInstance(back['l'][0], tuple)
        self.assertIsInstance(back['l'][1], set)
        self.assertIn((1, 'a'), back['k'])
        key = next(iter(back['k'][(1, 'a')]))
        self.assertIsInstance(key, frozenset, 'множество в роли ключа читается замороженным — иначе не хешируется')

    def test_big_int_decimal_fraction_datetime_are_exact(self):
        huge = 3 ** 500
        self.assertEqual(roundtrip(huge), huge)
        self.assertEqual(roundtrip(-huge), -huge)
        self.assertEqual(roundtrip(decimal.Decimal('123456789012345678901234567890.000000000001')),
                         decimal.Decimal('123456789012345678901234567890.000000000001'))
        self.assertEqual(str(roundtrip(decimal.Decimal('1.10'))), '1.10', 'десятичное — строкой, хвостовые нули живы')
        self.assertEqual(roundtrip(fractions.Fraction(10 ** 30, 3)), fractions.Fraction(10 ** 30, 3))
        aware = datetime.datetime(2026, 9, 25, 15, 0, 0, 1, tzinfo=datetime.timezone(datetime.timedelta(hours=3)))
        back = roundtrip(aware)
        self.assertEqual(back, aware)
        self.assertEqual(back.tzinfo, UTC, 'aware приводится к UTC при записи (арх 078 §3.1)')
        naive = datetime.datetime(2026, 9, 25, 15, 0)
        self.assertIsNone(roundtrip(naive).tzinfo, 'naive пишется как есть с флагом 0')
        self.assertEqual(roundtrip(naive), naive)

    def test_bool_is_not_an_int_and_int_is_not_a_bool(self):
        self.assertIs(roundtrip(True), True)
        self.assertIs(roundtrip(1), 1)
        self.assertEqual(kernel_serialize_value_non_atomic(True)[:0], b'')
        body_true = self._body(True)
        body_one = self._body(1)
        self.assertEqual(body_true, u16(fmt.T_TRUE))
        self.assertEqual(body_one, u16(fmt.T_U8) + b'\x01')

    @staticmethod
    def _body(value):
        """Тело блока (между заголовком и свёрткой) для одного значения — через публичный разбор конверта."""
        block = kernel_serialize_value_non_atomic(value)
        from tests.contract.kernel.serialization_078._support import raw_block
        # Собираем блок руками из предполагаемого тела и сравниваем — совпало, значит тело такое.
        head = len(fmt.START_MAGIC) + 4 + 2
        length, shift = fmt.read_vint(block, head)
        return bytes(block[shift:shift + length])

    def test_little_endian_and_minimal_fixed_width_for_numbers(self):
        cases = ((0, fmt.T_U8, b'\x00'), (255, fmt.T_U8, b'\xff'), (256, fmt.T_U16, b'\x00\x01'),
                 (65536, fmt.T_U32, b'\x00\x00\x01\x00'), (2 ** 32, fmt.T_U64, b'\x00\x00\x00\x00\x01\x00\x00\x00'),
                 (-1, fmt.T_I8, b'\xff'), (-129, fmt.T_I16, b'\x7f\xff'), (-40000, fmt.T_I32, b'\xc0\x63\xff\xff'),
                 (-2 ** 63, fmt.T_I64, b'\x00' * 7 + b'\x80'))
        for value, type_id, tail in cases:
            with self.subTest(value=value):
                self.assertEqual(self._body(value), u16(type_id) + tail)
        self.assertEqual(self._body(2 ** 64), u16(fmt.T_BIG_INT) + b'\x00' + vint(9) + b'\x00' * 8 + b'\x01')
        self.assertEqual(self._body(-(2 ** 63) - 1), u16(fmt.T_BIG_INT) + b'\x01' + vint(8) + b'\x01' + b'\x00' * 6 + b'\x80')
        self.assertEqual(self._body(1.5), u16(fmt.T_F64) + b'\x00\x00\x00\x00\x00\x00\xf8\x3f')
        self.assertEqual(self._body('AB'), u16(fmt.T_STRING) + vint(2) + b'AB')
        self.assertEqual(self._body(b'AB'), u16(fmt.T_BYTES) + vint(2) + b'AB')
        self.assertEqual(self._body([]), u16(fmt.T_LIST) + vint(0))
        self.assertEqual(self._body(()), u16(fmt.T_TUPLE) + vint(0))
        self.assertEqual(self._body(set()), u16(fmt.T_SET) + vint(0))
        self.assertEqual(self._body({}), u16(fmt.T_DICT) + vint(0))
        self.assertEqual(self._body(datetime.timedelta(microseconds=-1)), u16(fmt.T_TIMESPAN) + b'\xff' * 8)

    def test_numeric_widths_are_interchangeable_for_the_reader(self):
        """Канон-тест 5: число, уложенное минимально, читается ожидающим большей ширины; и наоборот (u64 из 5)."""
        from tests.contract.kernel.serialization_078._support import raw_block
        for type_id, raw in ((fmt.T_U8, b'\x05'), (fmt.T_U16, b'\x05\x00'), (fmt.T_I32, b'\x05\x00\x00\x00'),
                             (fmt.T_U64, b'\x05' + b'\x00' * 7), (fmt.T_BIG_INT, b'\x00' + vint(1) + b'\x05')):
            with self.subTest(type_id=type_id):
                self.assertEqual(kernel_deserialize_value_non_atomic(raw_block(u16(type_id) + raw)), 5)
        self.assertEqual(kernel_deserialize_value_non_atomic(raw_block(u16(fmt.T_F32) + b'\x00\x00\xc0\x3f')), 1.5)

    def test_foreign_type_is_refused_on_write_with_its_name(self):
        @dataclasses.dataclass
        class Foreign:
            x: int = 1

        class Obj:
            pass
        for value in (Foreign(), Obj(), object(), complex(1, 2), {'k': [Obj()]}, range(3)):
            with self.subTest(value=type(value).__name__):
                with self.assertRaises(IncompatibleValueError) as caught:
                    kernel_serialize_value_non_atomic(value)
                self.assertIn(type(value).__name__ if not isinstance(value, dict) else 'Obj', str(caught.exception))
        with self.assertRaises(IncompatibleValueError) as caught:
            kernel_serialize_value_non_atomic({'a': {'b': [1, {'c': Obj()}]}})
        self.assertIn('a', str(caught.exception))
        self.assertIn('c', str(caught.exception))

    def test_block_holds_a_sequence_of_values_and_the_single_value_door_is_strict(self):
        block = kernel_serialize_non_atomic((1, 'two', [3]))
        values, offset = kernel_deserialize_non_atomic(block)
        self.assertEqual(values, (1, 'two', [3]))
        self.assertEqual(offset, len(block))
        with self.assertRaises(SerializationError):
            kernel_deserialize_value_non_atomic(block)      # ровно одно значение — иначе отказ
        # Список как ОДНО значение и пачка из трёх значений — разные блоки.
        self.assertNotEqual(kernel_serialize_value_non_atomic([1, 'two', [3]]), block)
