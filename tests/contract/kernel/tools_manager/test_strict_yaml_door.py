# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь разбора строгого YAML для модулей (ТЗ `TZ_kernel_strict_yaml_door`; арх инференса §7.1 п.2, п.4): круг
«печать эталона → разбор» замкнут, документы после `---` — отдельно, битый текст — `ValueError`."""
from kernel.entities.activity import ToolLaunchParams
from kernel.modules.context import ModuleContext
from tests.contract.kernel.tools_manager._support import ToolsContractCase


class StrictYamlDoorTest(ToolsContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_tools_kernel()

    def test_the_reference_print_parses_back(self):
        text = self.kernel.kernel_generate_tool_call_text_atomic('read_file', {'path': '/a', 'note': 'l1\nl2'},
                                                                 payload=ToolLaunchParams('x', (('k', 'v'),)))
        documents = self.kernel.kernel_parse_strict_yaml_non_atomic(text)
        self.assertEqual(documents, ({'tool': 'read_file', 'path': '/a', 'note': 'l1\nl2'}, {'tool': 'x', 'k': 'v'}))

    def test_broken_text_is_a_value_error(self):
        with self.assertRaises(ValueError):
            self.kernel.kernel_parse_strict_yaml_non_atomic('tool: x\n  bad: indent')
        with self.assertRaises(TypeError):
            self.kernel.kernel_parse_strict_yaml_non_atomic(b'tool: x')

    def test_modules_have_a_context_door(self):
        self.assertTrue(callable(getattr(ModuleContext, 'kernel_parse_strict_yaml_non_atomic', None)))


class StrictYamlDumpDoorTest(ToolsContractCase):
    """Пара к разбору (ТЗ 2.5 §6 К-2; арх 040 §6.3): структура → текст строгого YAML; разбор возвращает то же."""

    def setUp(self):
        super().setUp()
        self.kernel = self.make_tools_kernel()

    def round_trip(self, value):
        text = self.kernel.kernel_dump_strict_yaml_non_atomic(value)
        self.assertIsInstance(text, str)
        self.assertEqual(self.kernel.kernel_parse_strict_yaml_non_atomic(text), (value,))

    def test_a_right_round_trips(self):
        self.round_trip({
            'tool': 'read_file', 'description': 'Reads a file.\nSecond line.',
            'taboo_kept': ['untrusted', 'confidential'],
            'arguments': {'path': {'description': 'Path.', 'uses': ['src'],
                                   'constraint': 'assert: str.starts_with\nprefix: |-\n  {{global.working_dir}}\n'}},
            'deny': True, 'n': 1992, 'tricky': '{{global.a}}', 'not': '[not] x', 'lead': ' space', 'empty': ''})

    def test_lists_of_mappings_round_trip(self):
        self.round_trip({'tools': [{'tool': 'a', 'arguments': {'x': {'constraint': 'assert: const.true\n'}}},
                                   {'tool': 'b'}]})

    def test_documents(self):
        text = self.kernel.kernel_dump_strict_yaml_non_atomic([{'a': 1}, {'b': 2}], documents=True)
        self.assertEqual(self.kernel.kernel_parse_strict_yaml_non_atomic(text), ({'a': 1}, {'b': 2}))

    def test_modules_have_a_context_door(self):
        self.assertTrue(callable(getattr(ModuleContext, 'kernel_dump_strict_yaml_non_atomic', None)))
