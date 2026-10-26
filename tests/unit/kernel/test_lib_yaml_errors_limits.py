# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""YAML ядра: ступени конвейера (токены, события, позиции), диагностируемые ошибки (место и ступень), потолки
(«миллион смехов», глубина, размер, длина ключа — отказ до работы и быстро), fuzz «падает только `YamlError`»."""

from kernel.lib import yaml
from kernel.lib.yaml import YamlError, YamlLimitError, limits
from kernel.lib.yaml.parser import Parser
from kernel.lib.yaml.reader import Source
from kernel.lib.yaml.scanner import Scanner
from tests._support import world
from tests.base import FmaosTestCase


def _tokens(text):
    scanner = Scanner(text, Source(text))
    out = []
    while True:
        token = scanner.take()
        out.append((token.kind, token.value))
        if token.kind == 'stream-end':
            return out, scanner


def _events(text):
    return [(event.kind, event.value) for event in Parser(Scanner(text, Source(text))).events()]


class StagesTest(FmaosTestCase):
    def test_tokens_of_a_block_mapping(self):
        tokens, scanner = _tokens('a: 1  # note\nb:\n  - x\n')
        self.assertEqual([kind for kind, _ in tokens], [
            'stream-start', 'block-mapping-start', 'key', 'scalar', 'value', 'scalar', 'key', 'scalar', 'value',
            'block-sequence-start', 'block-entry', 'scalar', 'block-end', 'block-end', 'stream-end'])
        self.assertEqual([(comment.start, comment.text, comment.own_line) for comment in scanner.comments],
                         [(6, '# note', False)])

    def test_indentless_sequence_and_flow_events(self):
        self.assertEqual(_events('k:\n- a\n- {b: [c]}\n'), [
            ('stream-start', None), ('document-start', None), ('mapping-start', None), ('scalar', 'k'),
            ('sequence-start', None), ('scalar', 'a'), ('mapping-start', None), ('scalar', 'b'),
            ('sequence-start', None), ('scalar', 'c'), ('sequence-end', None), ('mapping-end', None),
            ('sequence-end', None), ('mapping-end', None), ('document-end', None), ('stream-end', None)])

    def test_node_positions(self):
        text = 'key: value\nlist:\n  - item\n'
        scanner = Scanner(text, Source(text))
        scalars = [(event.value, event.start, event.end, event.lead) for event in Parser(scanner).events()
                   if event.kind == 'scalar']
        self.assertEqual(scalars, [('key', 0, 3, 0), ('value', 5, 10, 4), ('list', 11, 15, 11),
                                   ('item', 21, 25, 20)])

    def test_bytes_and_encodings(self):
        for data in ('a: Я\n'.encode('utf-8'), '\ufeffa: Я\n'.encode('utf-8'), 'a: Я\n'.encode('utf-16-le'),
                     'a: Я\n'.encode('utf-16'), 'a: Я\n'.encode('utf-32-be'), 'a: Я\n'.encode('utf-32')):
            with self.subTest(data=data[:4]):
                self.assertEqual(yaml.load(data), {'a': 'Я'})
        with self.assertRaises(YamlError) as caught:
            yaml.load(b'a: \xff\xfe\xfa\n')
        self.assertEqual(caught.exception.kind, 'read')


class ErrorPlaceTest(FmaosTestCase):
    CASES = (
        ('a: [1, 2\n', 'scan', 2),
        ('a: b: c\n', 'scan', 1),
        ('a:\n\t- b\n', 'scan', 2),
        ('a: 1\n b: 2\n', 'scan', 2),
        ('- a\nb: c\n', 'parse', 2),
        ('a: 1\na: 2\n', 'construct', 2),
        ('a: *nope\n', 'compose', 1),
        ('a: &x [*x]\n', 'compose', 1),
        ('a: "\\q"\n', 'scan', 1),
        ("a: 'open\n", 'scan', 1),
        ('a: |0\n  x\n', 'scan', 1),
        ('a: \x01\n', 'read', 1),
        ('%YAML 1.2\n%YAML 1.2\n---\na\n', 'parse', 2),
        ('{a: 1}}\n', 'scan', 1),
        ('- !<> x\n', 'scan', 1),
        ('"a"#c\n', 'scan', 1),
    )

    def test_errors_carry_kind_and_line(self):
        for text, kind, line in self.CASES:
            with self.subTest(text=text), self.assertRaises(YamlError) as caught:
                yaml.load(text)
            self.assertEqual((caught.exception.kind, caught.exception.line), (kind, line), str(caught.exception))
            self.assertIsInstance(caught.exception, ValueError)
            self.assertTrue(str(caught.exception).startswith(f'строка {line}, позиция '))

    def test_two_documents_for_load(self):
        with self.assertRaises(YamlError) as caught:
            yaml.load('a: 1\n---\nb: 2\n')
        self.assertEqual(caught.exception.line, 2)
        self.assertEqual(yaml.load(''), None)
        self.assertEqual(yaml.load_all(''), ())


class LimitsTest(FmaosTestCase):
    def test_billion_laughs_is_refused_on_the_graph(self):
        lines = ['a0: &a0 [lol, lol, lol, lol, lol, lol, lol, lol, lol, lol]']
        for index in range(1, 10):
            refs = ', '.join([f'*a{index - 1}'] * 10)
            lines.append(f'a{index}: &a{index} [{refs}]')
        started = world.monotonic()
        with self.assertRaises(YamlLimitError):
            yaml.load('\n'.join(lines) + '\n')
        self.assertLess(world.monotonic() - started, 1.0)

    def test_expansion_ratio(self):
        lines = ['base: &b [' + ', '.join(['x'] * 500) + ']'] + [f'r{index}: *b' for index in range(200)]
        with self.assertRaises(YamlLimitError):
            yaml.load('\n'.join(lines) + '\n')
        honest = ['base: &b {image: x, restart: always}'] + [f's{index}: {{<<: *b, name: n{index}}}'
                                                             for index in range(50)]
        self.assertEqual(len(yaml.load('\n'.join(honest) + '\n')), 51)

    def test_depth(self):
        deep = '[' * (limits.MAX_DEPTH + 1) + ']' * (limits.MAX_DEPTH + 1)
        with self.assertRaises(YamlLimitError):
            yaml.load(deep)
        fine = '[' * limits.MAX_DEPTH + ']' * limits.MAX_DEPTH
        value = yaml.load(fine)
        for _ in range(limits.MAX_DEPTH - 1):
            value = value[0]
        self.assertEqual(value, [])
        block = ''.join(' ' * index + f'k{index}:\n' for index in range(limits.MAX_DEPTH + 2))
        with self.assertRaises(YamlLimitError):
            yaml.load(block)
        nested = []
        for _ in range(limits.MAX_DEPTH + 2):
            nested = [nested]
        with self.assertRaises(YamlLimitError):
            yaml.dump(nested)

    def test_strict_depth(self):
        block = ''.join(' ' * (2 * index) + f'k{index}:\n' for index in range(limits.MAX_DEPTH + 2)) + \
            ' ' * (2 * limits.MAX_DEPTH + 4) + 'v: 1\n'
        with self.assertRaises(YamlLimitError):
            yaml.load(block, schema='strict')

    def test_size_and_key_length(self):
        with self.assertRaises(YamlLimitError):
            limits.check_input('x' * (limits.MAX_INPUT + 1))
        with self.assertRaises(YamlError):
            yaml.load('k' * (limits.MAX_PLAIN_KEY + 1) + ': v\n')
        self.assertEqual(yaml.load('? ' + 'k' * 2000 + '\n: v\n'), {'k' * 2000: 'v'})


class FuzzTest(FmaosTestCase):
    """Сотни случайных и испорченных входов: только `YamlError` (или значение), никаких других исключений."""

    PIECES = ('a', ' ', '  ', '\n', '\t', ':', ': ', '- ', '? ', ',', '[', ']', '{', '}', '#', '&a', '*a', '!t',
              '!!str', '|', '>', '|+', '>-2', '"', "'", '\\', '\\u12', '%YAML 1.1', '%TAG ! x', '---', '...', '<<',
              '\r', '\ufeff', 'Я', '12', 'yes', '\x00')

    def test_random_inputs(self):
        rng = world.seeded_random(26102026)
        for _ in range(3000):
            text = ''.join(rng.choice(self.PIECES) for _ in range(rng.randint(1, 25)))
            for schema in (None, 'yaml11', 'strict'):
                try:
                    yaml.load_all(text, schema=schema)
                except YamlError:
                    pass

    def test_corrupted_documents(self):
        rng = world.seeded_random(7)
        source = yaml.dump({'services': {'web': {'image': 'nginx', 'ports': ['80:80', 443], 'env': {'A': 'x\ny'}}},
                            'list': [[1, 2], {'k': None}], 'text': 'long text here'})
        for _ in range(1500):
            chars = list(source)
            for _ in range(rng.randint(1, 4)):
                chars[rng.randrange(len(chars))] = rng.choice(self.PIECES)
            try:
                yaml.load_document(''.join(chars))
            except YamlError:
                pass
