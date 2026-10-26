# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Либы захода 1.13: валидатор ядра (§1 п.6), обновление TOML по месту (§1 п.7), гейт имени «не ядро» (§1 п.13)."""
import dataclasses
import tomllib

from kernel.lib.names import check_not_kernel_name
from kernel.lib.toml_update import TomlUpdateError, update_values
from kernel.lib.validation import ValidationError, validate
from tests.base import FmaosTestCase


@dataclasses.dataclass(frozen=True)
class Inner:
    count: int
    ratio: float = 1.0


@dataclasses.dataclass(frozen=True)
class Outer:
    name: str
    inner: Inner
    tags: list[str] = dataclasses.field(default_factory=list)
    note: str | None = None
    pairs: dict[str, int] = dataclasses.field(default_factory=dict)
    flag: bool = False


class ValidationTest(FmaosTestCase):
    def test_valid_value_becomes_an_instance(self):
        value = validate({'name': 'x', 'inner': {'count': 2}, 'tags': ['a'], 'pairs': {'k': 1}}, Outer, where='t')
        self.assertEqual(value, Outer('x', Inner(2), ['a'], None, {'k': 1}, False))
        self.assertEqual(validate({'count': 1, 'ratio': float('inf')}, Inner, where='t').ratio, float('inf'))

    def test_errors_name_the_path(self):
        cases = [({'name': 'x', 'inner': {'count': 'two'}}, 'inner.count'),
                 ({'name': 'x'}, 'inner'),
                 ({'name': 'x', 'inner': {'count': 1}, 'tags': ['a', 2]}, 'tags[1]'),
                 ({'name': 'x', 'inner': {'count': 1}, 'typo': 1}, 'typo'),
                 ({'name': 'x', 'inner': {'count': 1}, 'flag': 1}, 'flag'),
                 ({'name': 'x', 'inner': {'count': True}}, 'inner.count'),
                 ({'name': 'x', 'inner': {'count': 1}, 'pairs': {'k': 'v'}}, 'pairs.k')]
        for value, path in cases:
            with self.subTest(path=path):
                with self.assertRaises(ValidationError) as caught:
                    validate(value, Outer, where='t')
                self.assertIn(path, str(caught.exception))
                self.assertTrue(str(caught.exception).startswith('t'))

    def test_int_is_accepted_for_float_but_not_the_reverse(self):
        self.assertEqual(validate({'count': 1, 'ratio': 2}, Inner, where='t').ratio, 2.0)
        with self.assertRaises(ValidationError):
            validate({'count': 1.5}, Inner, where='t')


class TomlUpdateTest(FmaosTestCase):
    TEXT = ('# шапка\n[a]\nx = 1   # комментарий x\ny = "s"\n\n[b]\nz = [1, 2]\n')

    def test_values_are_replaced_in_place(self):
        out = update_values(self.TEXT, {('a', 'x'): 5, ('a', 'y'): 'new', ('b', 'z'): [3]})
        self.assertEqual(tomllib.loads(out), {'a': {'x': 5, 'y': 'new'}, 'b': {'z': [3]}})
        self.assertIn('# комментарий x', out)
        self.assertIn('# шапка', out)
        self.assertEqual(out.count('\n'), self.TEXT.count('\n'))

    def test_missing_key_and_section_are_appended(self):
        out = update_values(self.TEXT, {('a', 'w'): True, ('c', 'q'): 1.5})
        self.assertEqual(tomllib.loads(out), {'a': {'x': 1, 'y': 's', 'w': True}, 'b': {'z': [1, 2]}, 'c': {'q': 1.5}})
        self.assertLess(out.index('w = true'), out.index('[b]'), 'ключ — в конец своей секции')

    def test_tables_and_bad_values_are_refused(self):
        with self.assertRaises(TomlUpdateError):
            update_values(self.TEXT, {('a', 'x'): {'nested': 1}})
        with self.assertRaises(TomlUpdateError):
            update_values(self.TEXT, {('a', 'x'): None})
        with self.assertRaises(TomlUpdateError):
            update_values('[a]\nx = 1\n[a]\n', {('a', 'x'): 2})

    def test_round_trip_is_checked(self):
        out = update_values('[a]\nx = 1\n', {('a', 'y'): 'line\nbreak'})
        self.assertEqual(tomllib.loads(out)['a']['y'], 'line\nbreak')

    def test_dotted_sections_are_key_paths(self):
        """Секция — путь ключей TOML: `[providers.alpha]` — вложенная таблица, не ключ `'providers.alpha'`; заголовок
        и адрес сравниваются путями (пробелы вокруг точек, ключи в кавычках — как у `tomllib`)."""
        text = '[providers]\n\n[providers.alpha]\nurl = "a"   # адрес\ntoken = "x"\n\n[ providers . "b.c" ]\nurl = "b"\n'
        out = update_values(text, {('providers.alpha', 'token'): '', ('providers."b.c"', 'url'): 'bb'})
        self.assertEqual(tomllib.loads(out), {'providers': {'alpha': {'url': 'a', 'token': ''}, 'b.c': {'url': 'bb'}}})
        self.assertIn('url = "a"   # адрес', out)
        added = update_values(text, {('providers.gamma', 'url'): 'g'})
        self.assertEqual(tomllib.loads(added)['providers']['gamma'], {'url': 'g'})
        with self.assertRaises(TomlUpdateError):
            update_values('[a.b]\nx = 1\n[ a . b ]\n', {('a.b', 'x'): 2})


class NotKernelNameTest(FmaosTestCase):
    def test_kernel_in_every_disguise_is_refused(self):
        for bad in ('kernel', 'Kernel', 'KERNEL', '_kernel', '__kernel__', 'kernel_', 'kernel_x', '__Kernel_x',
                    'kenrel', 'kernle_y', 'kerenl', 'krenel', 'kernal', 'kermel__'):
            with self.subTest(name=bad):
                with self.assertRaises(ValueError):
                    check_not_kernel_name(bad, ValueError, 'имя')

    def test_other_names_pass(self):
        for good in ('kern', 'kernels', 'mykernel', 'kernelx', 'files', 'x_kernel_y', 'colonel'):
            with self.subTest(name=good):
                self.assertEqual(check_not_kernel_name(good, ValueError, 'имя'), good)
