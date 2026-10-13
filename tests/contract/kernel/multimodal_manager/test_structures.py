# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §1 п.5–6: структура анализаторов и генераторов — всегда словарь, `value` для одиночного, допустимые
значения (с bytes), без циклов, потолки; схема: вход генератора — лояльно, выход анализатора — строго."""
from decimal import Decimal

from kernel.multimodal import (Analyzer, EffectorExecutionError, Field, Generator, Schema, StructureError,
                               check_structure)
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, within
from tests.base import FmaosTestCase


class StructureRulesTest(FmaosTestCase):
    def test_allowed_values_and_nesting(self):
        check_structure({'value': 1}, max_bytes=1024, max_depth=8)
        check_structure({'a': None, 'b': True, 'c': 1.5, 'd': 'x', 'e': b'\x00', 'f': [1, {'g': 2}]},
                        max_bytes=1024, max_depth=8)

    def test_refusals(self):
        box = {}
        box['self'] = box
        for bad in ([1, 2], {'Не латиница': 1}, {1: 'x'}, {'a': object()}, box, {'a': b'x' * 2048}):
            with self.subTest(bad=repr(bad)[:40]):
                with self.assertRaises(StructureError):
                    check_structure(bad, max_bytes=1024, max_depth=8)
        deep = {'a': 1}
        for _ in range(10):
            deep = {'a': deep}
        with self.assertRaises(StructureError):
            check_structure(deep, max_bytes=1024, max_depth=8)
        shared = {'k': 1}
        check_structure({'a': shared, 'b': shared}, max_bytes=1024, max_depth=8)   # повтор — не цикл

    def test_bytearray_is_one_rule_in_and_out_of_the_schema(self):
        """ТЗ 1.15ж, пакет 4.13 (MM-12.3): изменяемые байты в структуре — отказ и вне схемы, и в строгом поле `bytes`
        (структура неизменяема по построению; лояльное приведение входа — отдельный сорт проверки)."""
        with self.assertRaises(StructureError):
            check_structure({'value': bytearray(b'\x19\x92')}, max_bytes=1024, max_depth=8)
        with self.assertRaises(StructureError):
            Schema((Field('value', 'bytes'),)).check({'value': bytearray(b'\x19\x92')})

    def test_lenient_coercion_by_schema(self):
        schema = Schema((Field('width', 'float'), Field('count', 'int'), Field('data', 'bytes'),
                         Field('items', 'list'), Field('note', 'str', default='-')))
        coerced = schema.coerce({'width': 2, 'count': 3.0, 'data': bytearray(b'ab'), 'items': (1, 2), 'extra': 'x'})
        self.assertEqual(coerced, {'width': 2.0, 'count': 3, 'data': b'ab', 'items': [1, 2], 'note': '-'})
        self.assertEqual(schema.coerce({'width': Decimal('1.5'), 'count': 1, 'data': b'', 'items': []})['width'], 1.5)
        for bad in ({'width': True, 'count': 1, 'data': b'', 'items': []},
                    {'width': '5', 'count': 1, 'data': b'', 'items': []},
                    {'width': 1, 'count': 2.5, 'data': b'', 'items': []},
                    {'count': 1, 'data': b'', 'items': []}):
            with self.subTest(bad=bad):
                with self.assertRaises(StructureError):
                    schema.coerce(bad)

    def test_strict_check_by_schema(self):
        schema = Schema((Field('value', 'int'),))
        schema.check({'value': 3})
        for bad in ({'value': 3.0}, {'value': '3'}, {}):
            with self.subTest(bad=bad):
                with self.assertRaises(StructureError):
                    schema.check(bad)


class StructureExecutionTest(MultimodalAsyncCase):
    async def test_generator_input_is_coerced_and_analyzer_output_is_checked(self):
        kernel = self.make_kernel()
        painter = self.register(kernel, Generator(name='generator_text_painter', session=samples.Painter,
                                                  output_types=('text/plain',),
                                                  input_schema=Schema((Field('title', 'str'), Field('width', 'float'))),
                                                  max_duration=9.05))
        self.assertEqual(painter.try_invoke({'title': 'w', 'width': 2, 'ignored': 1})[1].text, 'w:2.0')
        with self.assertRaises(EffectorExecutionError):
            painter.try_invoke({'title': 'w', 'width': 'два'})
        liar = self.register(kernel, Analyzer(name='analyzer_test_liar', session=samples.Liar,
                                              input_types=('test/raw',), output_schema=Schema((Field('value', 'int'),)),
                                              max_duration=9.05))
        raw = self.hot_chunk(kernel, b'x', type_hint='test/raw')
        with self.assertRaises(EffectorExecutionError):
            liar.try_invoke(raw)
        cyclic = self.register(kernel, Analyzer(name='analyzer_test_cyclic', session=samples.Cyclic,
                                                input_types=('test/raw',), max_duration=9.05))
        with self.assertRaises(EffectorExecutionError):
            await within(cyclic.invoke_async(raw))

    async def test_structure_ceiling_comes_from_settings(self):
        kernel = self.make_kernel(multimodal_structure_max_bytes=4)
        analyzer = self.register(kernel, Analyzer(name='analyzer_test_size', session=samples.PidAnalyzer,
                                                  input_types=('test/raw',), max_duration=9.05))
        self.assertEqual(set(analyzer.try_invoke(self.hot_chunk(kernel, b'x', type_hint='test/raw'))[1]),
                         {'value', 'by_reference'})
        big = self.register(kernel, Analyzer(name='analyzer_test_big', session=samples.Liar,
                                             input_types=('test/raw',), max_duration=9.05))
        with self.assertRaises(EffectorExecutionError):
            big.try_invoke(self.hot_chunk(kernel, b'x', type_hint='test/raw'))
