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
        for text in ('a: &anchor x\n', 'a: *ref\n', 'a: [1, 2]\n', 'a: {b: c}\n', 'a: !tag x\n', 'a: "quoted"\n',
                     "a: 'quoted'\n", 'a: x\n b: y\n', '- a\nb: c\n', 'a: x\na: y\n', 'a:\n\tb: c\n'):
            with self.subTest(text=text), self.assertRaises(StrictYamlError) as caught:
                strict_yaml.loads(text)
            self.assertIsInstance(caught.exception.line, int)

    def test_assertion_trees_in_yaml_and_toml_are_one_structure(self):
        kernel = self.make_tools_kernel()
        rules = kernel.rules
        structure = {'assert': 'bool.all', 'inner': [{'assert': 'str.starts_with', 'prefix': '/srv'},
                                                     {'assert': 'str.ends_with', 'suffix': '.csv', 'not': True}]}
        tree = rules.kernel_parse_assertion_tree_non_atomic(structure, format='structure')
        yaml_text = rules.kernel_serialize_assertion_tree_non_atomic(tree, format='yaml')
        toml_text = rules.kernel_serialize_assertion_tree_non_atomic(tree, format='toml')
        again = rules.kernel_parse_assertion_tree_non_atomic(yaml_text, format='yaml')
        self.assertEqual(rules.kernel_serialize_assertion_tree_non_atomic(again, format='toml'), toml_text)
        self.assertEqual(rules.kernel_serialize_assertion_tree_non_atomic(again, format='structure'),
                         rules.kernel_serialize_assertion_tree_non_atomic(tree, format='structure'))
        self.assertIs(again.check('/srv/a.txt'), True)
        self.assertIsNot(again.check('/srv/a.csv'), True)
