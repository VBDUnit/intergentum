# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правка TOML по месту — две операции текущих настроек (ТЗ `TZ_kernel_settings_storage_and_timers` §3.1): убрать
ключ (сброс к умолчанию в режиме «только изменённое») и заменить таблицу целиком (набор сущностей хранится в
текущем файле целиком)."""
import tomllib
import unittest

from kernel.lib.toml_update import TomlUpdateError, remove_table, remove_values, replace_table


class RemoveValuesTest(unittest.TestCase):
    def test_removes_key_and_keeps_comments(self):
        text = '# шапка\nport = 8080  # порт\nhost = "a"\n\n[limits]\nmax = 5\nmin = 1\n'
        out = remove_values(text, [('', 'port'), ('limits', 'max')])
        self.assertEqual(tomllib.loads(out), {'host': 'a', 'limits': {'min': 1}})
        self.assertIn('# шапка', out)

    def test_empty_section_goes_away(self):
        out = remove_values('a = 1\n\n[limits]\nmax = 5\n', [('limits', 'max')])
        self.assertEqual(tomllib.loads(out), {'a': 1})
        self.assertNotIn('[limits]', out)

    def test_missing_key_is_quiet(self):
        out = remove_values('a = 1\n', [('', 'b'), ('nope', 'c')])
        self.assertEqual(tomllib.loads(out), {'a': 1})

    def test_multiline_value_is_refused(self):
        with self.assertRaises(TomlUpdateError):
            remove_values('a = """x\ny"""\nb = 2\n', [('', 'a')])


class ReplaceTableTest(unittest.TestCase):
    def test_replaces_entity_set(self):
        text = ('top = 1\n\n[providers]\n\n[providers.main]\nfamily = "anthropic"\n\n[providers.old]\nfamily = "x"\n'
                '\n[other]\nk = 2\n')
        out = replace_table(text, ('providers',), {'main': {'family': 'openai'}, 'new': {'family': 'local'}})
        self.assertEqual(tomllib.loads(out), {'top': 1, 'other': {'k': 2},
                                              'providers': {'main': {'family': 'openai'}, 'new': {'family': 'local'}}})

    def test_adds_missing_table_and_empty_one(self):
        out = replace_table('a = 1\n', ('servers',), {})
        self.assertEqual(tomllib.loads(out), {'a': 1, 'servers': {}})

    def test_nested_path_keeps_parent(self):
        text = '[a]\nx = 1\n\n[a.items.one]\nv = 1\n'
        out = replace_table(text, ('a', 'items'), {'two': {'v': 2}})
        self.assertEqual(tomllib.loads(out), {'a': {'x': 1, 'items': {'two': {'v': 2}}}})

    def test_inline_table_in_parent_is_replaced(self):
        out = replace_table('providers = { main = { family = "x" } }\nb = 2\n', ('providers',), {'m': {'f': 'y'}})
        self.assertEqual(tomllib.loads(out), {'b': 2, 'providers': {'m': {'f': 'y'}}})

    def test_array_of_tables_is_replaced(self):
        out = replace_table('[[users]]\nname = "a"\n\n[[users]]\nname = "b"\n', ('users',), {'one': {'name': 'c'}})
        self.assertEqual(tomllib.loads(out), {'users': {'one': {'name': 'c'}}})


class RemoveTableTest(unittest.TestCase):
    def test_removes_table_and_keeps_rest(self):
        text = 'a = 1\n\n[providers.main]\nfamily = "x"\n\n[other]\nk = 2\n'
        self.assertEqual(tomllib.loads(remove_table(text, ('providers',))), {'a': 1, 'other': {'k': 2}})

    def test_missing_table_is_quiet(self):
        self.assertEqual(remove_table('a = 1\n', ('nope',)), 'a = 1\n')


if __name__ == '__main__':
    unittest.main()
