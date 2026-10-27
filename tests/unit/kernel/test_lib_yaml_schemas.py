# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""YAML ядра: таблицы разрешения простых скаляров по схемам (ТЗ «полный YAML в ядре» §2.2, §8 п.3) — ядерная 1.2,
JSON, failsafe, 1.1, строгий профиль; директива `%YAML` и параметр схемы; ключ слияния `<<`; незнакомые теги."""

from kernel.lib import yaml
from kernel.lib.yaml import Tagged, YamlError
from tests.base import FmaosTestCase

_NAN = object()

#: текст простого скаляра → ожидаемое значение в схемах (core, yaml11, strict, json, failsafe); `YamlError` — ошибка.
TABLE = (
    ('', None, None, '', None, ''),
    ('~', None, None, '~', YamlError, '~'),
    ('null', None, None, 'null', None, 'null'),
    ('Null', None, None, 'Null', YamlError, 'Null'),
    ('true', True, True, True, True, 'true'),
    ('True', True, True, 'True', YamlError, 'True'),
    ('FALSE', False, False, 'FALSE', YamlError, 'FALSE'),
    ('yes', 'yes', True, 'yes', YamlError, 'yes'),
    ('No', 'No', False, 'No', YamlError, 'No'),
    ('on', 'on', True, 'on', YamlError, 'on'),
    ('off', 'off', False, 'off', YamlError, 'off'),
    ('y', 'y', True, 'y', YamlError, 'y'),
    ('n', 'n', False, 'n', YamlError, 'n'),
    ('12', 12, 12, 12, 12, '12'),
    ('-3', -3, -3, -3, -3, '-3'),
    ('+12', 12, 12, '+12', YamlError, '+12'),
    ('0777', 777, 511, '0777', YamlError, '0777'),
    ('007', 7, 7, '007', YamlError, '007'),
    ('-0', 0, 0, 0, 0, '-0'),
    ('01.5', 1.5, 1.5, '01.5', YamlError, '01.5'),
    ('0o17', 15, '0o17', '0o17', YamlError, '0o17'),
    ('0x1F', 31, 31, '0x1F', YamlError, '0x1F'),
    ('0b101', '0b101', 5, '0b101', YamlError, '0b101'),
    ('1_000', '1_000', 1000, '1_000', YamlError, '1_000'),
    ('1:30', '1:30', 90, '1:30', YamlError, '1:30'),
    ('1.5', 1.5, 1.5, 1.5, 1.5, '1.5'),
    ('-0.25', -0.25, -0.25, -0.25, -0.25, '-0.25'),
    ('1e3', 1000.0, '1e3', '1e3', 1000.0, '1e3'),
    ('1.0e+3', 1000.0, 1000.0, '1.0e+3', 1000.0, '1.0e+3'),
    ('.5', 0.5, 0.5, '.5', YamlError, '.5'),
    ('1.', 1.0, 1.0, '1.', 1.0, '1.'),
    ('.inf', float('inf'), float('inf'), '.inf', YamlError, '.inf'),
    ('-.Inf', float('-inf'), float('-inf'), '-.Inf', YamlError, '-.Inf'),
    ('.nan', _NAN, _NAN, '.nan', YamlError, '.nan'),
    ('2026-10-26', '2026-10-26', 'date', '2026-10-26', YamlError, '2026-10-26'),
    ('<<', '<<', '<<', '<<', YamlError, '<<'),
    ('hello world', 'hello world', 'hello world', 'hello world', YamlError, 'hello world'),
)
SCHEMAS = ('core', 'yaml11', 'strict', 'json', 'failsafe')


class ResolutionTableTest(FmaosTestCase):
    def test_table(self):
        for row in TABLE:
            text = row[0]
            for schema, expected in zip(SCHEMAS, row[1:]):
                with self.subTest(text=text, schema=schema):
                    source = f'- {text}\n' if schema != 'strict' else f'k: {text}\n'
                    if expected is YamlError:
                        with self.assertRaises(YamlError):
                            yaml.load(source, schema=schema)
                        continue
                    value = yaml.load(source, schema=schema)
                    value = value[0] if schema != 'strict' else value['k']
                    if expected is _NAN:
                        self.assertNotEqual(value, value)
                    elif expected == 'date':
                        self.assertEqual(value.isoformat(), text)
                    else:
                        self.assertEqual(value, expected)
                        self.assertIs(type(value), type(expected))

    def test_quoted_scalars_are_strings_everywhere(self):
        for schema in SCHEMAS:
            for text in ('"12"', "'true'", '"null"', "''"):
                with self.subTest(schema=schema, text=text):
                    source = f'{{"k": {text}}}\n' if schema != 'strict' else f'k: {text}\n'
                    self.assertIsInstance(yaml.load(source, schema=schema)['k'], str)


class DirectiveAndParameterTest(FmaosTestCase):
    def test_yaml_11_directive_switches_the_schema(self):
        self.assertEqual(yaml.load('%YAML 1.1\n---\non: yes\n'), {True: True})
        self.assertEqual(yaml.load('%YAML 1.2\n---\non: yes\n'), {'on': 'yes'})
        self.assertEqual(yaml.load('on: yes\n'), {'on': 'yes'})

    def test_parameter_beats_the_directive(self):
        self.assertEqual(yaml.load('%YAML 1.1\n---\non: yes\n', schema='core'), {'on': 'yes'})
        self.assertEqual(yaml.load('on: yes\n', schema='yaml11'), {True: True})

    def test_unsupported_major_version_and_unknown_schema(self):
        with self.assertRaises(YamlError):
            yaml.load('%YAML 2.0\n---\na\n')
        with self.assertRaises(ValueError):
            yaml.load('a', schema='pyyaml')


class MergeKeyTest(FmaosTestCase):
    def test_single_and_list_merges(self):
        text = ('base: &base {a: 1, b: 2}\nmore: &more {b: 20, c: 30}\n'
                'one:\n  <<: *base\n  b: 3\nmany:\n  <<: [*base, *more]\n  d: 4\n')
        for schema in ('core', 'yaml11'):
            with self.subTest(schema=schema):
                value = yaml.load(text, schema=schema)
                self.assertEqual(value['one'], {'a': 1, 'b': 3})
                self.assertEqual(value['many'], {'a': 1, 'b': 2, 'c': 30, 'd': 4})

    def test_merge_of_a_scalar_is_an_error(self):
        with self.assertRaises(YamlError) as caught:
            yaml.load('a:\n  <<: 1\n')
        self.assertEqual(caught.exception.kind, 'construct')

    def test_json_schema_has_no_merge(self):
        self.assertEqual(yaml.load('{"<<": {"a": 1}}', schema='json'), {'<<': {'a': 1}})


class TagsTest(FmaosTestCase):
    def test_unknown_tags_are_wrapped_never_constructed(self):
        value = yaml.load('ref: !Ref MyBucket\nsub: !Sub ["${A}", {A: 1}]\nsecret: !secret token\n'
                          'python: !!python/object:os.system ls\n')
        self.assertEqual(value['ref'], Tagged('!Ref', 'MyBucket'))
        self.assertEqual(value['sub'], Tagged('!Sub', ['${A}', {'A': 1}]))
        self.assertEqual(value['python'], Tagged('tag:yaml.org,2002:python/object:os.system', 'ls'))

    def test_explicit_core_tags(self):
        self.assertEqual(yaml.load('[!!int "12", !!float 1, !!str 12, !!bool true, !!null ""]'),
                         [12, 1.0, '12', True, None])
        with self.assertRaises(YamlError):
            yaml.load('!!int twelve')
        with self.assertRaises(YamlError):
            yaml.load('!!str [a]')

    def test_tag_directive_and_verbatim(self):
        value = yaml.load('%TAG !e! tag:example.com,2026:\n---\n- !e!thing x\n- !<tag:other.org,1:y> z\n')
        self.assertEqual(value, [Tagged('tag:example.com,2026:thing', 'x'), Tagged('tag:other.org,1:y', 'z')])
        with self.assertRaises(YamlError):
            yaml.load('- !e!thing x\n')

    def test_pairs_and_omap(self):
        self.assertEqual(yaml.load('!!pairs [a: 1, a: 2]'), [('a', 1), ('a', 2)])
        with self.assertRaises(YamlError):
            yaml.load('!!omap [a: 1, a: 2]')
