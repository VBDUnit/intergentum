# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""YAML ядра: запись (представитель + эмиттер) — эталонные тексты, круг `load(dump(x)) == x` на генерируемых
структурах во всех схемах, стабильный вывод (требование Г2 головной сессии: одна структура → те же байты при любом
порядке сборки и в любом процессе), стили скаляров, теги, байты, даты."""

import datetime

from kernel.lib import yaml
from kernel.lib.yaml import Tagged, YamlError
from tests._support import world
from tests.base import FmaosTestCase

_ALPHABET = ('a', 'Я', ' ', '  ', '\t', '\n', '\n\n', '-', '#', ':', ': ', ' #', '|', '>', '---', '...', '"', "'",
             '\\', '[', ']', '{', '}', ',', '?', '&', '*', '!', '%', '@', '`', '~', 'null', 'yes', '12', '0x1F', '1e3',
             '.inf', '\r', '\x85', '\u2028', '\ufeff', '\x00', '\x1b', '\U0001F600', '<<')


def _random_string(rng):
    return ''.join(rng.choice(_ALPHABET) for _ in range(rng.randint(0, 10)))


def _random_value(rng, depth=0):
    roll = rng.random()
    if depth > 5 or roll < 0.55:
        pick = rng.randint(0, 9)
        if pick == 0:
            return None
        if pick == 1:
            return rng.random() < 0.5
        if pick == 2:
            return rng.randint(-10 ** 20, 10 ** 20)
        if pick == 3:
            return rng.choice((0.0, -1.5, 1e300, 2.5e-300, rng.random() * 10 ** rng.randint(-8, 8)))
        return _random_string(rng)
    if roll < 0.8:
        return [_random_value(rng, depth + 1) for _ in range(rng.randint(0, 4))]
    keys = [_random_string(rng) if rng.random() < 0.8 else rng.randint(-5, 5) for _ in range(rng.randint(0, 4))]
    return {key: _random_value(rng, depth + 1) for key in keys}


class GoldenDumpTest(FmaosTestCase):
    def test_reference_text(self):
        value = {
            'name': 'demo', 'version': 2, 'ratio': 0.5, 'on': True, 'nothing': None, 'empty': '', 'yes': 'yes',
            'number_like': '12', 'list': ['a', 1, {'k': 'v', 'n': [1, 2]}, [], {}], 'nested': {'deep': {'x': 'y'}},
            'text': 'line one\nline two\n', 'strip': 'no newline\nat end', 'keep': 'trailing\n\n',
            'lead': '  spaced\nlines', 'colon': 'a: b', 'hash': 'a #b', 'quote': "it's", 'control': 'bell\x07',
        }
        text = yaml.dump(value)
        self.assertEqual(yaml.load(text), value)
        self.assertIn('empty: \'\'\n', text)
        self.assertIn('number_like: \'12\'\n', text)
        self.assertIn('text: |\n  line one\n  line two\n', text)
        self.assertIn('lead: |2-\n    spaced\n  lines\n', text)
        self.assertIn('control: "bell\\a"\n', text)
        self.assertIn("  - k: v\n    n:\n      - 1\n      - 2\n  - []\n  - {}\n", text)

    def test_exact_small_documents(self):
        self.assertEqual(yaml.dump({'a': 1, 'b': [True, None]}), 'a: 1\nb:\n  - true\n  - null\n')
        self.assertEqual(yaml.dump([]), '[]\n')
        self.assertEqual(yaml.dump('hello'), 'hello\n')
        self.assertEqual(yaml.dump(None), 'null\n')
        self.assertEqual(yaml.dump({'a': 1}, explicit_start=True), '---\na: 1\n')
        self.assertEqual(yaml.dump_all([{'a': 1}, 'b']), 'a: 1\n--- b\n')
        self.assertEqual(yaml.dump({'k': [[1, 2], [3]]}), 'k:\n  - - 1\n    - 2\n  - - 3\n')
        self.assertEqual(yaml.dump({('a', 'b'): 1}), '? - a\n  - b\n: 1\n')
        self.assertEqual(yaml.dump({'b': 1, 'a': 2}, sort_keys=True), 'a: 2\nb: 1\n')
        self.assertEqual(yaml.dump({'a': {'b': 1}}, indent=4), 'a:\n    b: 1\n')

    def test_long_values_are_folded_and_read_back(self):
        text = 'word ' * 30 + 'end'
        dumped = yaml.dump({'k': text}, width=40)
        self.assertGreater(dumped.count('\n'), 2)
        self.assertTrue(all(len(line) <= 40 for line in dumped.splitlines()))
        self.assertEqual(yaml.load(dumped), {'k': text})


class RoundTripTest(FmaosTestCase):
    def test_random_structures_in_all_schemas(self):
        rng = world.seeded_random(20261026)
        for _ in range(600):
            value = _random_value(rng)
            for schema in ('core', 'yaml11'):
                text = yaml.dump(value, schema=schema)
                self.assertEqual(yaml.load(text, schema=schema), value, repr(text))

    def test_json_and_failsafe(self):
        value = {'a': [1, 2.5, None, True, 'text', {'b': ''}]}
        self.assertEqual(yaml.load(yaml.dump(value, schema='json'), schema='json'), value)
        strings = {'a': ['1', 'true', '', 'x y']}
        self.assertEqual(yaml.load(yaml.dump(strings, schema='failsafe'), schema='failsafe'), strings)
        with self.assertRaises(YamlError):
            yaml.dump({'a': 1}, schema='failsafe')
        with self.assertRaises(YamlError):
            yaml.dump(float('nan'), schema='json')

    def test_special_values(self):
        value = {'bytes': bytes(range(256)) * 3, 'date': datetime.date(2026, 10, 26),
                 'moment': datetime.datetime(2026, 10, 26, 9, 30, 1, 250000, tzinfo=datetime.timezone.utc),
                 'naive': datetime.datetime(2026, 1, 2, 3, 4, 5), 'set': {'a', 'b'},
                 'tagged': Tagged('!Ref', 'Bucket'), 'tagged_list': Tagged('!Sub', ['a', 1]),
                 'tagged_map': Tagged('tag:example.com,2026:x', {'k': 'v'}), 'inf': float('-inf')}
        for schema in ('core', 'yaml11'):
            with self.subTest(schema=schema):
                self.assertEqual(yaml.load(yaml.dump(value, schema=schema), schema=schema), value)
        self.assertIn('tagged: !Ref Bucket\n', yaml.dump(value))
        self.assertIn('tagged_map: !<tag:example.com,2026:x>\n', yaml.dump(value))

    def test_not_expressible(self):
        loop = []
        loop.append(loop)
        for bad in (loop, object(), {'k': object()}, {'k': {'a': loop}}):
            with self.subTest(bad=type(bad).__name__), self.assertRaises((YamlError, TypeError)):
                yaml.dump(bad)


class StableOutputTest(FmaosTestCase):
    """Г2: одна и та же структура → байт в байт один и тот же текст."""

    def test_equal_structures_built_differently(self):
        first = {}
        first['tool'] = 'read_file'
        first['args'] = {'path': '/a', 'n': 1}
        shared = [1, 2]
        second = dict([('tool', 'read_file'), ('args', dict(path='/a', n=1))])
        self.assertEqual(yaml.dump(first), yaml.dump(second))
        self.assertEqual(yaml.dump({'a': shared, 'b': shared}), yaml.dump({'a': [1, 2], 'b': [1, 2]}))
        self.assertNotIn('&', yaml.dump({'a': shared, 'b': shared}))

    def test_repeated_dumps_and_dump_after_load(self):
        rng = world.seeded_random(1992)
        for _ in range(200):
            value = _random_value(rng)
            text = yaml.dump(value)
            self.assertEqual(text, yaml.dump(value))
            self.assertEqual(text, yaml.dump(yaml.load(text)))

    def test_a_fixed_reference_text(self):
        """Независимый от процесса эталон: текст зашит, не вычислен — другой процесс и другая сборка дают его же."""
        value = {'tool': 'write_file', 'arguments': {'path': 'a.txt', 'content': 'x\ny\n', 'mode': '0644'},
                 'flags': [True, None, 1.25, -3]}
        self.assertEqual(yaml.dump(value), "tool: write_file\narguments:\n  path: a.txt\n  content: |\n    x\n    y\n"
                                           "  mode: '0644'\nflags:\n  - true\n  - null\n  - 1.25\n  - -3\n")
