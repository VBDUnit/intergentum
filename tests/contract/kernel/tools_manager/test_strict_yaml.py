# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.10 §3 п.13: строгое подмножество YAML (приложение §11): текст лент — вызовы, первое сообщение, деревья
утверждений (`format='yaml'`); вне подмножества — ошибка разбора с позицией."""
from kernel.lib import strict_yaml
from kernel.lib.strict_yaml import StrictYamlError
from tests.contract.kernel.tools_manager._support import ToolsContractCase


class StrictYamlTest(ToolsContractCase):
    def test_subset_round_trip(self):
        document = {
            'tool': 'write_file',
            'path': 'C:\\Users\\x: y',
            'content': 'first line\n  indented "quoted"\nlast',
            'count': 3,
            'ratio': 0.5,
            'flag': True,
            'nested': {'a': 'x', 'list': [{'k': 'v'}, {'k': 'w'}], 'empty': ''},
            'items': ['one', 'two words', '3'],
        }
        text = strict_yaml.dumps(document)
        self.assertEqual(strict_yaml.loads(text), [document])
        self.assertNotIn('"', text.split('\n')[0])

    def test_comments_and_multiple_documents(self):
        text = '# header\ntool: read_file   # trailing\npath: /srv/a\n# footer\n---\nrecognizer.checks:\n  path: |\n    x\n'
        self.assertEqual(strict_yaml.loads(text), [{'tool': 'read_file', 'path': '/srv/a'},
                                                   {'recognizer.checks': {'path': 'x\n'}}])
        self.assertEqual(strict_yaml.loads('# only a comment\n'), [])
        self.assertEqual(strict_yaml.dumps([{'a': 1}, {'b': 2}], documents=True), 'a: 1\n---\nb: 2\n')

    def test_scalars_are_strings_unless_explicitly_typed(self):
        parsed = strict_yaml.loads('a: yes\nb: 0o17\nc: 2026-09-28\nd: 1e3\ne: null\nf: 12\ng: -1.5\nh: false\n')[0]
        self.assertEqual(parsed, {'a': 'yes', 'b': '0o17', 'c': '2026-09-28', 'd': '1e3', 'e': 'null', 'f': 12,
                                  'g': -1.5, 'h': False})

    def test_outside_the_subset_is_an_error_with_a_position(self):
        for text in ('a: &anchor x\n', 'a: *ref\n', 'a: !tag x\n', 'a: >\n  folded\n', 'a: [&x 1]\n', 'a: {b: !t c}\n',
                     'a: x\n b: y\n', '- a\nb: c\n', 'a: x\na: y\n', 'a:\n\tb: c\n', 'a: {b: 1, b: 2}\n'):
            with self.subTest(text=text), self.assertRaises(StrictYamlError) as caught:
                strict_yaml.loads(text)
            self.assertIsInstance(caught.exception.line, int)

    def test_quotes_and_flow_are_read(self):
        """Строгий профиль либы YAML ядра (ТЗ «полный YAML в ядре» §8, решение 24.10): кавычки — всегда строка,
        flow-список и flow-словарь — по тем же правилам, что блочные."""
        parsed = strict_yaml.loads('a: [1, 2]\nb: {c: d, e: 1.5}\nq: "quoted"\ns: \'12\'\nt: "true"\n'
                                   '"k y": [yes, "x\\ty", [n]]\n')[0]
        self.assertEqual(parsed, {'a': [1, 2], 'b': {'c': 'd', 'e': 1.5}, 'q': 'quoted', 's': '12', 't': 'true',
                                  'k y': ['yes', 'x\ty', ['n']]})
        self.assertEqual(strict_yaml.loads('- [a,\n   b]  # comment\n- {x: 1}\n- "k": v\n  w: 2\n')[0],
                         [['a', 'b'], {'x': 1}, {'k': 'v', 'w': 2}])

    def test_assertion_trees_in_yaml_and_toml_are_one_structure(self):
        kernel = self.make_tools_kernel()
        rules = kernel.rules
        structure = {'assert': 'bool.all', 'inners': [{'assert': 'str.starts_with', 'prefix': '/srv'},
                                                     {'assert': '[not]str.ends_with', 'suffix': '.csv'}]}
        tree = rules.kernel_parse_assertion_tree_non_atomic(structure, format='structure')
        yaml_text = rules.kernel_serialize_assertion_tree_non_atomic(tree, format='yaml')
        toml_text = rules.kernel_serialize_assertion_tree_non_atomic(tree, format='toml')
        again = rules.kernel_parse_assertion_tree_non_atomic(yaml_text, format='yaml')
        self.assertEqual(rules.kernel_serialize_assertion_tree_non_atomic(again, format='toml'), toml_text)
        self.assertEqual(rules.kernel_serialize_assertion_tree_non_atomic(again, format='structure'),
                         rules.kernel_serialize_assertion_tree_non_atomic(tree, format='structure'))
        self.assertIs(again.check('/srv/a.txt'), True)
        self.assertIsNot(again.check('/srv/a.csv'), True)


class LosslessLiteralTest(ToolsContractCase):
    """Эталонный YAML не теряет текст значения (ТЗ `TZ_kernel_cascade_yaml` К7): общий ведущий отступ, хвостовые
    переводы строк, строки из пробелов, табы внутри значения, строка `---` в содержимом — круг «печать → чтение»
    отдаёт значение как было. Отступ документа с табом по-прежнему ошибка."""

    CASES = ('    def f():\n        pass', '    def f():\n        pass\n', 'a\n\n\n', '\n', '\n\nx', '  x', ' ',
             'a\n   \nb', 'line\twith\ttabs\n\tindented by tab', '---\ntitle: x\n---\nbody', 'x\r\ny\r\n', '\t',
             '   \n', 'end with spaces   ', '#not a comment\n  # neither', '- not a list\n- item')

    def round_trip(self, value):
        text = strict_yaml.dumps({'tool': 'write_file', 'content': value, 'path': 'a'}, typed=False)
        self.assertEqual(strict_yaml.loads(text), [{'tool': 'write_file', 'content': value, 'path': 'a'}], repr(text))

    def test_hard_values_round_trip(self):
        for value in self.CASES:
            self.round_trip(value)

    def test_random_values_round_trip(self):
        from tests._support import world
        rng = world.seeded_random(19920905)
        alphabet = ('a', 'Я', ' ', '  ', '\t', '\n', '\n\n', '-', '#', ':', '|', '---', '"', "'", '\r')
        for _ in range(1992):
            self.round_trip(''.join(rng.choice(alphabet) for _ in range(rng.randint(0, 24))))

    def test_value_as_last_key_and_in_a_list_and_in_documents(self):
        for value in self.CASES:
            document = {'tool': 'x', 'items': [value, 'b'], 'last': value}
            self.assertEqual(strict_yaml.loads(strict_yaml.dumps(document, typed=False)), [document], repr(value))
            text = strict_yaml.dumps([{'a': value}, {'b': value}], documents=True, typed=False)
            self.assertEqual(strict_yaml.loads(text), [{'a': value}, {'b': value}], repr(value))

    def test_printed_tool_call_keeps_the_file(self):
        from kernel.tools.printing import format_tool_call
        content = '\tmake: all\n    indented\n\n'
        text = format_tool_call('write_file', (('path', 'Makefile'), ('content', content)))
        self.assertEqual(strict_yaml.loads(text), [{'tool': 'write_file', 'path': 'Makefile', 'content': content}])

    def test_printed_payload_keeps_trailing_lines_of_both_documents(self):
        from kernel.entities.activity import ToolLaunchParams
        from kernel.tools.printing import format_tool_call
        inner = ToolLaunchParams('write_file', (('content', 'x\n\n'),))
        text = format_tool_call('run_in_background', (('note', 'a\n\n\n'),), inner)
        self.assertEqual(strict_yaml.loads(text), [{'tool': 'run_in_background', 'note': 'a\n\n\n'},
                                                   {'tool': 'write_file', 'content': 'x\n\n'}])
        self.assertFalse(format_tool_call('read_file', (('path', 'a'),)).endswith('\n'), 'обычный вызов — как прежде')

    def test_tab_in_document_indentation_is_still_an_error(self):
        with self.assertRaises(StrictYamlError):
            strict_yaml.loads('tool: x\n\tpath: a\n')
        with self.assertRaises(StrictYamlError):
            strict_yaml.loads('a:\n\tb: 1\n')
