# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Строгий YAML ядра после перевода на либу YAML (ТЗ «полный YAML в ядре» §5, решение Я5): эталонные тексты,
снятые с прежней реализации `kernel/lib/strict_yaml.py` ДО перевода, — запись (`dumps`, `format_pair`, печать
вызова тула), чтение (значения) и ошибки (строка, позиция) байт в байт те же. Кавычки и flow — новое (§8), их здесь
нет: прежняя реализация на них отвечала ошибкой (см. contract-тест строгого YAML). Одно намеренное отличие
чтения: формы с ведущим нулём (`0777`) — строки (ответ головной сессии 26.10)."""

from kernel.entities.activity import ToolLaunchParams
from kernel.lib import strict_yaml
from kernel.tools.printing import format_tool_call
from tests.base import FmaosTestCase

# Сняты прежней реализацией: (значение, typed, текст).
VALUES = (
    ({'tool': 'read_file', 'path': '/srv/a.txt'}, True, 'tool: read_file\npath: /srv/a.txt\n'),
    ({'tool': 'write_file', 'path': 'C:\\x: y', 'content': 'line1\n  line2\n', 'n': '12', 'flag': 'true'}, False, 'tool: write_file\npath: |-\n  C:\\x: y\ncontent: |\n  line1\n    line2\nn: 12\nflag: true\n'),
    ({'tool': 'write_file', 'content': 'x\n\n', 'lead': '  indented', 'blank': ' \n', 'empty': ''}, False, 'tool: write_file\ncontent: |+\n  x\n\nlead: |2-\n    indented\nblank: |2\n   \nempty: |-\n\n'),
    ({'assert': 'bool.all', 'inners': [{'assert': 'str.starts_with', 'prefix': '/srv'}, {'assert': '[not]str.ends_with', 'suffix': '.csv'}]}, True, 'assert: bool.all\ninners:\n  - assert: str.starts_with\n    prefix: /srv\n  - assert: |-\n      [not]str.ends_with\n    suffix: .csv\n'),
    ({'n': 12, 'f': 1.5, 'neg': -3, 'b': True, 's12': '12', 'strue': 'true', 'syes': 'yes', 'snum': '1.5', 'colon': 'a: b', 'hash': 'a #b', 'dash': '- x', 'pct': '%x'}, True, 'n: 12\nf: 1.5\nneg: -3\nb: true\ns12: |-\n  12\nstrue: |-\n  true\nsyes: yes\nsnum: |-\n  1.5\ncolon: |-\n  a: b\nhash: |-\n  a #b\ndash: |-\n  - x\npct: |-\n  %x\n'),
    ({'n': 12, 'f': 1.5, 'neg': -3, 'b': True, 's12': '12', 'strue': 'true', 'syes': 'yes', 'snum': '1.5'}, False, 'n: 12\nf: 1.5\nneg: -3\nb: true\ns12: 12\nstrue: true\nsyes: yes\nsnum: 1.5\n'),
    ({'list': ['a', 'b c', '3', {'k': 'v', 'w': ['x']}], 'nested': {'deep': {'deeper': 'z'}}}, True, 'list:\n  - a\n  - b c\n  - |-\n    3\n  - k: v\n    w:\n      - x\nnested:\n  deep:\n    deeper: z\n'),
    ({'tabs': '\tmake: all\n    indented\n\n', 'cr': 'x\r\ny\r\n', 'sep': '---\ntitle: x\n---\nbody', 'only': '\n'}, False, 'tabs: |2+\n  \tmake: all\n      indented\n\ncr: |\n  x\r\n  y\r\nsep: |-\n  ---\n  title: x\n  ---\n  body\nonly: |+\n\n'),
    ({'unicode': 'Привет, мир', 'quote': '"quoted" and \'single\'', 'bracket': '[not a list]', 'brace': '{x}'}, True, 'unicode: Привет, мир\nquote: |-\n  "quoted" and \'single\'\nbracket: |-\n  [not a list]\nbrace: |-\n  {x}\n'),
)
PAIRS = (
    ('tool', 'read_file', True, 'tool: read_file'),
    ('path', '12', False, 'path: 12'),
    ('path', '12', True, 'path: |-\n  12'),
    ('content', 'a\nb', False, 'content: |-\n  a\n  b'),
    ('note', '  x', False, 'note: |2-\n    x'),
    ('k', ['a', 'b'], True, 'k:\n  - a\n  - b'),
    ('k', {'a': 1}, True, 'k:\n  a: 1'),
)
TEXTS = (
    ('tool: x\npath: /a  # c\n', ('ok', [{'tool': 'x', 'path': '/a'}])),
    ('a: yes\nb: 0o17\nc: 2026-09-28\nd: 1e3\ne: null\nf: 12\ng: -1.5\nh: false\ni: 0777\nj: +12\n', ('ok', [{'a': 'yes', 'b': '0o17', 'c': '2026-09-28', 'd': '1e3', 'e': 'null', 'f': 12, 'g': -1.5, 'h': False, 'i': '0777', 'j': '+12'}])),
    ('# h\n---\na: 1\n---\n# only\n---\nb:\n  - x\n  - y: z\n    w: |\n      lit\n', ('ok', [{'a': 1}, {'b': ['x', {'y': 'z', 'w': 'lit\n'}]}])),
    ('k: |2-\n    two\n  one\n', ('ok', [{'k': '  two\none'}])),
    ('k: |+\n  keep\n\n\nn: 1\n', ('ok', [{'k': 'keep\n\n\n', 'n': 1}])),
    ('a: x\n b: y\n', ('err', 2, 2)),
    ('- a\nb: c\n', ('err', 2, 1)),
    ('a: x\na: y\n', ('err', 2, 1)),
    ('a:\n\tb: c\n', ('err', 2, 1)),
    ('a: &x 1\n', ('err', 1, 4)),
    ('a: *x\n', ('err', 1, 4)),
    ('a: !t x\n', ('err', 1, 4)),
    ('a: >\n  x\n', ('err', 1, 4)),
    ('  a: 1\n', ('err', 1, 3)),
    ('a: 1\nzzz\n', ('err', 2, 1)),
    ('a: |x\n', ('err', 1, 1)),
    ('a:b\n', ('err', 1, 1)),
    (': x\n', ('err', 1, 1)),
    ('- - a\n', ('ok', [['- a']])),
    ('a: b: c\n', ('ok', [{'a': 'b: c'}])),
    ('list:\n- a\n', ('err', 2, 1)),
    ('k: v # c\n- x\n', ('err', 2, 1)),
    ('a:\n  - 1\n  -\n  - |\n    t\n', ('ok', [{'a': [1, '', 't\n']}])),
)
DOCUMENTS = 'a: 1\n---\nb: |\n  x\n'


# Печать вызова тула прежним писателем.
CALLS = (
    ('read_file', (('path', '/srv/a.txt'),), None, 'tool: read_file\npath: /srv/a.txt'),
    ('write_file', (('path', 'Makefile'), ('content', '\tmake: all\n    indented\n\n')), None, 'tool: write_file\npath: Makefile\ncontent: |2+\n  \tmake: all\n      indented\n\n'),
    ('run_in_background', (('note', 'a\n\n\n'),), ToolLaunchParams('write_file', (('content', 'x\n\n'), ('mode', '0644'))), 'tool: run_in_background\nnote: |+\n  a\n\n\n---\ntool: write_file\ncontent: |+\n  x\n\nmode: 0644'),
    ('search', (('query', '12'), ('flag', 'true'), ('pattern', '- [x]: y #z')), None, 'tool: search\nquery: 12\nflag: true\npattern: |-\n  - [x]: y #z'),
)


class StrictGoldenTest(FmaosTestCase):
    def test_dumps(self):
        for value, typed, text in VALUES:
            with self.subTest(value=value):
                self.assertEqual(strict_yaml.dumps(value, typed=typed), text)
                self.assertEqual(strict_yaml.loads(text), [value] if typed else strict_yaml.loads(text))
        self.assertEqual(strict_yaml.dumps([{'a': 1}, {'b': 'x\n'}], documents=True), DOCUMENTS)

    def test_format_pair(self):
        for key, value, typed, text in PAIRS:
            with self.subTest(key=key, value=value, typed=typed):
                self.assertEqual(strict_yaml.format_pair(key, value, typed=typed), text)

    def test_tool_call_print(self):
        for name, arguments, payload, text in CALLS:
            with self.subTest(name=name):
                self.assertEqual(format_tool_call(name, arguments, payload), text)

    def test_reading_and_errors(self):
        for text, expected in TEXTS:
            with self.subTest(text=text):
                if expected[0] == 'ok':
                    self.assertEqual(strict_yaml.loads(text), expected[1])
                    continue
                with self.assertRaises(strict_yaml.StrictYamlError) as caught:
                    strict_yaml.loads(text)
                self.assertEqual((caught.exception.line, caught.exception.column), expected[1:])
