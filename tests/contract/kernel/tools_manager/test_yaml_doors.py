# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Двери YAML ядра для модулей (арх 040 §6.3; ТЗ «полный YAML в ядре» §3): разбор и запись YAML 1.2 со схемой
параметром, документ круговой правки; двери строгого YAML — прежние имена, внутри та же либа со строгим профилем.
Все — класса `_non_atomic` (данные бывают мегабайтами), у контекста модуля и в его протоколе."""
from kernel.modules.context import ModuleContext
from kernel.modules.protocol import ModuleContextProtocol
from tests.contract.kernel.tools_manager._support import ToolsContractCase

DOORS = ('kernel_load_yaml_non_atomic', 'kernel_dump_yaml_non_atomic', 'kernel_load_yaml_document_non_atomic',
         'kernel_dump_yaml_document_non_atomic', 'kernel_parse_strict_yaml_non_atomic',
         'kernel_dump_strict_yaml_non_atomic')


class YamlDoorsTest(ToolsContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_tools_kernel()

    def test_doors_exist_for_modules(self):
        for name in DOORS:
            self.assertTrue(callable(getattr(self.kernel, name, None)), name)
            self.assertTrue(callable(getattr(ModuleContext, name, None)), name)
            self.assertTrue(hasattr(ModuleContextProtocol, name), name)

    def test_load_and_dump(self):
        kernel = self.kernel
        text = 'on: yes\nmode: 0777\nlist: [1, "2", ~]\n'
        self.assertEqual(kernel.kernel_load_yaml_non_atomic(text), {'on': 'yes', 'mode': 777, 'list': [1, '2', None]})
        self.assertEqual(kernel.kernel_load_yaml_non_atomic(text, schema='yaml11'),
                         {True: True, 'mode': 511, 'list': [1, '2', None]})
        self.assertEqual(kernel.kernel_load_yaml_non_atomic('a\n---\nb\n', documents=True), ('a', 'b'))
        value = {'b': [1, {'c': 'x\ny'}], 'a': None}
        text = kernel.kernel_dump_yaml_non_atomic(value)
        self.assertEqual(text, kernel.kernel_dump_yaml_non_atomic(value))
        self.assertEqual(kernel.kernel_load_yaml_non_atomic(text), value)
        self.assertTrue(kernel.kernel_dump_yaml_non_atomic(value, sort_keys=True).startswith('a: null\n'))
        self.assertEqual(kernel.kernel_dump_yaml_non_atomic([1, 2], documents=True), '1\n--- 2\n')

    def test_errors_are_value_errors_with_a_place(self):
        with self.assertRaises(ValueError) as caught:
            self.kernel.kernel_load_yaml_non_atomic('a: [1, 2\n')
        self.assertEqual((caught.exception.line, caught.exception.kind), (2, 'scan'))

    def test_document_round_trip(self):
        text = '# settings\nname: demo   # kept\nport: 80\n'
        document = self.kernel.kernel_load_yaml_document_non_atomic(text)
        self.assertEqual(self.kernel.kernel_dump_yaml_document_non_atomic(document), text)
        document.set('port', 8080)
        self.assertEqual(self.kernel.kernel_dump_yaml_document_non_atomic(document),
                         '# settings\nname: demo   # kept\nport: 8080\n')

    def test_strict_doors_are_the_strict_profile(self):
        self.assertEqual(self.kernel.kernel_load_yaml_non_atomic('a: [1, 2]\nb: yes\n', schema='strict'),
                         {'a': [1, 2], 'b': 'yes'})
        self.assertEqual(self.kernel.kernel_parse_strict_yaml_non_atomic('a: [1, 2]\n---\nb: "12"\n'),
                         ({'a': [1, 2]}, {'b': '12'}))
        with self.assertRaises(ValueError):
            self.kernel.kernel_parse_strict_yaml_non_atomic('a: &x 1\n')
        self.assertEqual(self.kernel.kernel_dump_strict_yaml_non_atomic({'n': '12'}), 'n: |-\n  12\n')
