# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Граница типов и размеров, клонирование в обе стороны (арх 041 §4; навык `acts-manager` §5; ТЗ §3 п.3)."""
import tracemalloc
from decimal import Decimal
from fractions import Fraction

from kernel.acts import ActProtocolError
from tests.contract.kernel.acts_manager._support import (CALLS, ActsContractCase, as_module, echo, is_self_cycle,
                                                         keep_in_quarantine, mutate_list, object_id,
                                                         read_from_quarantine, returns_live_object, same_object)


class InputBoundaryTest(ActsContractCase):
    def test_invalid_type_on_input_body_not_called(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', echo)
        for bad in (object(), {'k': object()}, [1, [2, [object()]]], bytearray(b'x'), 3+4j, act):
            with self.assertRaises(ActProtocolError, msg=repr(bad)):
                act.run(bad)
        self.assertEqual(CALLS, [])
        self.assertEqual(len(self.notifications(kernel, code='acts.protocol_error')), 6)
        # Допустимый набор проходит целиком.
        value = {'n': None, 'b': True, 's': 'текст', 'i': 10**100, 'f': 1.5, 'd': Decimal('1.25'),
                 'q': Fraction(1, 3), 'l': [1, (2, 3)], 'set': {1, 2}, 'bytes': b'\x00\xff'}
        self.assertEqual(act.run(value).value, value)
        self.assertEqual(CALLS, ['echo'])

    def test_huge_number_refused(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', echo)
        with self.assertRaises(ActProtocolError):
            act.run(1 << 9000)              # > 1024 байт представления
        self.assertEqual(act.run(1 << 8000).value, 1 << 8000)

    def test_object_limit_checked_before_clone(self):
        """Сверх лимита объектов — отказ ДО клона: память не выросла на размер клона."""
        kernel = self.make_acts_kernel(act_max_objects=100_000)
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', echo)
        payload = [0] * 100_001
        tracemalloc.start()
        try:
            before = tracemalloc.get_traced_memory()[0]
            with self.assertRaises(ActProtocolError) as caught:
                act.run(payload)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak - before, 200_000)      # клон списка на 100 001 ссылок стоил бы ~800 КБ
        self.assertIn('объект', str(caught.exception))
        self.assertEqual(CALLS, [])

    def test_byte_limit_checked_before_clone(self):
        kernel = self.make_acts_kernel(act_max_bytes=1_000)
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', echo)
        with self.assertRaises(ActProtocolError) as caught:
            act.run(b'x' * 1_001)
        self.assertIn('байт', str(caught.exception))
        self.assertEqual(act.run(b'x' * 1_000).value, b'x' * 1_000)


class CloneTest(ActsContractCase):
    def test_mutation_in_body_is_invisible_to_caller(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', mutate_list)
        items = ['своё']
        self.assertEqual(act.run(items).value, 2)
        self.assertEqual(items, ['своё'])

    def test_result_mutation_by_caller_is_invisible_to_quarantine(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            keep = self.register(kernel, 'test.thing.keep', keep_in_quarantine)
            read = self.register(kernel, 'test.thing.read', read_from_quarantine)
        given = [1, 2]
        outcome = keep.run('k', given)
        self.assertEqual(outcome.value, [1, 2])
        self.assertIsNot(outcome.value, given)
        outcome.value.append(3)
        given.append(4)
        self.assertEqual(read.run('k').value, [1, 2])

    def test_topology_and_cycles_preserved(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            same = self.register(kernel, 'test.thing.same', same_object)
            cycle = self.register(kernel, 'test.thing.cycle', is_self_cycle)
            back = self.register(kernel, 'test.thing.read', echo)
        shared = [1]
        self.assertTrue(same.run([shared, shared]).value)
        self.assertFalse(same.run([[1], [1]]).value)
        node = []
        node.append(node)
        self.assertTrue(cycle.run(node).value)
        # На выходе — та же топология: два входа в один объект остаются одним объектом.
        out = back.run({'a': shared, 'b': shared}).value
        self.assertIs(out['a'], out['b'])
        self.assertIsNot(out['a'], shared)

    def test_bytes_and_str_are_cloned_both_ways(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            ident = self.register(kernel, 'test.thing.id', object_id)
            back = self.register(kernel, 'test.thing.read', echo)
        blob = b'abc' * 100
        text = 'слово' * 100
        self.assertNotEqual(ident.run(blob).value, id(blob))
        self.assertNotEqual(ident.run(text).value, id(text))
        self.assertIsNot(back.run(blob).value, blob)
        self.assertEqual(back.run(blob).value, blob)
        self.assertIsNot(back.run((1, 2)).value, (1, 2))

    def test_invalid_result_is_dropped_with_protocol_error(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', returns_live_object)
        with self.assertRaises(ActProtocolError):
            act.run()
        self.assertEqual(CALLS, ['returns_live_object'])
        self.assertEqual(len(self.notifications(kernel, code='acts.protocol_error')), 1)
