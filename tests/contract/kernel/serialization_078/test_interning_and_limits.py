# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.7а §3.3–3.4: интернирование строк (дважды → один раз в потоке; номера по порядку появления, сквозные на
блок, ключи словарей и строки Decimal — тоже); глубина > лимита — ошибка при записи И при чтении; кольца — ошибка
с путём; чужой режим несовместимости `warn_skip` — none плюс предупреждение с путём."""
import decimal

from kernel.serialization import (DepthLimitError, IncompatibleValueError, format as fmt, kernel_deserialize_non_atomic,
                                  kernel_deserialize_value_non_atomic, kernel_serialize_non_atomic,
                                  kernel_serialize_value_non_atomic)
from tests._support import world
from tests.contract.kernel.serialization_078._support import SerializationContractCase, raw_block, u16, vint


def body_of(block):
    head = len(fmt.START_MAGIC) + 4 + 2
    length, shift = fmt.read_vint(block, head)
    return bytes(block[shift:shift + length])


class InterningTest(SerializationContractCase):
    def test_repeated_string_is_written_once_and_referenced_by_number(self):
        body = body_of(kernel_serialize_value_non_atomic(['abc', 'abc', 'xyz', 'abc', 'xyz']))
        expected = (u16(fmt.T_LIST) + vint(5)
                    + u16(fmt.T_STRING) + vint(3) + b'abc'
                    + u16(fmt.T_STRING_REF) + vint(0)
                    + u16(fmt.T_STRING) + vint(3) + b'xyz'
                    + u16(fmt.T_STRING_REF) + vint(0)
                    + u16(fmt.T_STRING_REF) + vint(1))
        self.assertEqual(body, expected)
        self.assertEqual(body.count(b'abc'), 1)
        self.assertEqual(kernel_deserialize_value_non_atomic(kernel_serialize_value_non_atomic(['abc', 'abc', 'xyz', 'abc'])),
                         ['abc', 'abc', 'xyz', 'abc'])

    def test_numbering_is_by_first_appearance_across_the_whole_block(self):
        block = kernel_serialize_non_atomic(({'k': 'v'}, 'k', 'v', decimal.Decimal('1.5'), 'k', decimal.Decimal('1.5')))
        body = body_of(block)
        # Порядок появления: 'k' → 0, 'v' → 1, '1.5' (строка Decimal) → 2; дальше только ссылки.
        self.assertEqual(body.count(u16(fmt.T_STRING)), 3)
        self.assertEqual(body.count(u16(fmt.T_STRING_REF)), 4)
        values, _ = kernel_deserialize_non_atomic(block)
        self.assertEqual(values, ({'k': 'v'}, 'k', 'v', decimal.Decimal('1.5'), 'k', decimal.Decimal('1.5')))

    def test_reference_to_an_unknown_number_is_an_error_with_offset(self):
        from kernel.serialization import SerializationError
        with self.assertRaises(SerializationError) as caught:
            kernel_deserialize_value_non_atomic(raw_block(u16(fmt.T_STRING_REF) + vint(3)))
        self.assertIsInstance(caught.exception.offset, int)

    def test_empty_string_is_interned_too_and_bytes_are_never_interned(self):
        body = body_of(kernel_serialize_value_non_atomic(['', '', b'ab', b'ab']))
        self.assertEqual(body.count(u16(fmt.T_STRING_REF)), 1)
        self.assertEqual(body.count(b'ab'), 2)


class LimitsTest(SerializationContractCase):
    def test_depth_over_the_limit_is_refused_on_write_and_on_read(self):
        nested = 0
        for _ in range(fmt.DEFAULT_MAX_DEPTH):
            nested = [nested]
        kernel_serialize_value_non_atomic(nested)                       # ровно предел — проходит
        with self.assertRaises(DepthLimitError):
            kernel_serialize_value_non_atomic([nested])
        with self.assertRaises(DepthLimitError):
            kernel_serialize_value_non_atomic(nested, max_depth=5)
        # Заранее сконструированный поток: сто вложенных списков без единого элемента внутри.
        bomb = (u16(fmt.T_LIST) + vint(1)) * 100 + u16(fmt.T_NONE)
        with self.assertRaises(DepthLimitError) as caught:
            kernel_deserialize_value_non_atomic(raw_block(bomb))
        self.assertIsInstance(caught.exception.offset, int)
        self.assertEqual(kernel_deserialize_value_non_atomic(raw_block(bomb), max_depth=200), world.evaluate('[' * 100 + 'None' + ']' * 100))

    def test_rings_are_refused_with_a_path_but_a_shared_branch_is_legal(self):
        ring = {'a': [1]}
        ring['a'].append(ring)
        with self.assertRaises(IncompatibleValueError) as caught:
            kernel_serialize_value_non_atomic(ring)
        self.assertIn('a', str(caught.exception))
        shared = [1, 2]
        self.assertEqual(kernel_deserialize_value_non_atomic(kernel_serialize_value_non_atomic({'x': shared, 'y': shared})),
                         {'x': [1, 2], 'y': [1, 2]})

    def test_incompatible_policy_warn_skip_replaces_with_none_and_reports_the_path(self):
        class Obj:
            pass
        warnings = []
        block = kernel_serialize_value_non_atomic({'ok': 1, 'bad': [Obj()]}, on_incompatible=fmt.ON_WARN_SKIP,
                                                  warnings=warnings)
        self.assertEqual(kernel_deserialize_value_non_atomic(block), {'ok': 1, 'bad': [None]})
        self.assertEqual(len(warnings), 1)
        self.assertIn('bad', warnings[0])
        self.assertIn('Obj', warnings[0])
        with self.assertRaises(ValueError):
            kernel_serialize_value_non_atomic(1, on_incompatible='maybe')
