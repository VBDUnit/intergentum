# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Слияние умолчаний и текущего файла настроек (ТЗ `TZ_kernel_settings_storage_and_timers` §3.1): умолчания, поверх —
ключи текущего файла; набор сущностей — целиком; устаревший ключ и неподходящий тип не применяются; в режиме полной
копии недостающий ключ берётся из умолчаний и называется."""
import unittest

from kernel.lib.settings_merge import merge_settings

DEFAULTS = {'port': 8080, 'ratio': 0.5, 'on': True, 'name': 'a', 'tags': ['x'],
            'limits': {'max': 5, 'min': 1},
            'providers': {'main': {'family': 'anthropic', 'url': ''}}}
ENTITIES = {('providers',)}


class MergeTest(unittest.TestCase):
    def test_no_current_is_defaults_copy(self):
        result = merge_settings(DEFAULTS, {}, ENTITIES)
        self.assertEqual(result.values, DEFAULTS)
        self.assertIsNot(result.values['limits'], DEFAULTS['limits'])
        self.assertEqual((result.obsolete, result.mismatched, result.missing), ((), (), ()))

    def test_current_keys_override_leaves(self):
        result = merge_settings(DEFAULTS, {'port': 9000, 'limits': {'max': 7}}, ENTITIES)
        self.assertEqual(result.values['port'], 9000)
        self.assertEqual(result.values['limits'], {'max': 7, 'min': 1})

    def test_new_default_key_arrives_by_itself(self):
        result = merge_settings(dict(DEFAULTS, fresh=3), {'port': 9000}, ENTITIES)
        self.assertEqual(result.values['fresh'], 3)

    def test_entity_set_is_taken_whole(self):
        result = merge_settings(DEFAULTS, {'providers': {'local': {'family': 'local'}}}, ENTITIES)
        self.assertEqual(result.values['providers'], {'local': {'family': 'local'}})

    def test_obsolete_key_is_skipped_and_named(self):
        result = merge_settings(DEFAULTS, {'gone': 1, 'limits': {'old': 2}}, ENTITIES)
        self.assertNotIn('gone', result.values)
        self.assertEqual(result.obsolete, (('gone',), ('limits', 'old')))

    def test_mismatched_type_keeps_default(self):
        result = merge_settings(DEFAULTS, {'port': 'x', 'on': 1, 'limits': 3, 'tags': 'y'}, ENTITIES)
        self.assertEqual((result.values['port'], result.values['on'], result.values['tags']), (8080, True, ['x']))
        self.assertEqual(result.values['limits'], {'max': 5, 'min': 1})
        self.assertEqual(result.mismatched, (('limits',), ('on',), ('port',), ('tags',)))

    def test_int_fits_float_but_not_bool(self):
        result = merge_settings(DEFAULTS, {'ratio': 1, 'port': True}, ENTITIES)
        self.assertEqual(result.values['ratio'], 1)
        self.assertEqual(result.mismatched, (('port',),))

    def test_entity_set_absent_from_defaults_is_accepted_when_declared(self):
        result = merge_settings({'a': 1}, {'users': {'u': {'name': 'n'}}}, {('users',)})
        self.assertEqual(result.values, {'a': 1, 'users': {'u': {'name': 'n'}}})

    def test_full_copy_names_missing_keys(self):
        current = {'port': 9000, 'ratio': 0.5, 'on': True, 'name': 'a', 'tags': ['x'], 'limits': {'max': 5},
                   'providers': {}}
        result = merge_settings(DEFAULTS, current, ENTITIES, report_missing=True)
        self.assertEqual(result.values['limits'], {'max': 5, 'min': 1})
        self.assertEqual(result.missing, (('limits', 'min'),))


if __name__ == '__main__':
    unittest.main()
