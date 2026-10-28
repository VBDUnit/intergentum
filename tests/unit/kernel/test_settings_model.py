# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Объект настроек `Settings` (ТЗ `TZ_kernel_settings_storage_and_timers` §3.2): значение-копия — собирается из
умолчаний с разметкой `#@` и текущих значений; меняется только методами `set` / `reset` / `clear_secret` с проверкой
по разметке; копия независима; значения секрета в объекте нет."""
import unittest

from kernel.modules import SettingsValueError
from kernel.modules.settings_model import build_settings

DEFAULTS = '''#@ title = { ru = "Модуль", en = "Module" }
#@ tabs = [ { id = "main", ru = "Основное", en = "General" } ]

#@ title = { ru = "Порт", en = "Port" }
#@ min = 1
#@ max = 65535
port = 8080

#@ type = "enum"
#@ values = ["fair", "priority"]
policy = "fair"

#@ type = "secret"
token = ""

#@ readonly = true
status = ""

ratio = 0.5
tags = ["a"]

[module]
name = "demo"

#@ title = { ru = "Пределы", en = "Limits" }
#@ tab = "main"
[limits]
max = 5

#@ type = "entities"
#@ template.family = { default = "openai", values = ["openai", "local"] }
#@ template.url = { default = "" }
#@ template.key = { type = "secret", default = "" }
[providers]

[providers.main]
family = "openai"
url = ""
key = ""
'''


def make(current=None, secrets=None, target='demo', **extra):
    return build_settings(target=target, defaults_text=DEFAULTS, current_values=current or {}, storage='changes',
                          defaults_path='/repo/demo/settings.toml', current_path='/cfg/demo/settings.toml',
                          stamp=None, changed_since_start=False, secrets_set=secrets or set(), **extra)[0]


class BuildTest(unittest.TestCase):
    def test_values_merge_and_markup(self):
        settings = make({'port': 9000, 'limits': {'max': 7}})
        self.assertEqual(settings.get('port'), 9000)
        self.assertEqual(settings.get(('limits', 'max')), 7)
        node = settings.node('port')
        self.assertEqual((node.value, node.default, node.changed), (9000, 8080, True))
        self.assertEqual(node.markup['title'], {'ru': 'Порт', 'en': 'Port'})
        self.assertFalse(settings.node(('limits', 'max')).secret)
        self.assertEqual(settings.header['title'], {'ru': 'Модуль', 'en': 'Module'})
        self.assertEqual(settings.section_markup(('limits',))['tab'], 'main')

    def test_secret_value_is_never_in_object(self):
        settings = make({'token': 'LEAK'}, secrets={('token',)})
        self.assertEqual(settings.get('token'), '')
        self.assertNotIn('LEAK', repr(settings.values()))
        node = settings.node('token')
        self.assertTrue(node.secret and node.secret_set)
        entity_key = settings.node(('providers',))
        self.assertTrue(entity_key.entities)

    def test_values_are_a_copy(self):
        settings = make()
        values = settings.values()
        values['limits']['max'] = 99
        self.assertEqual(settings.get(('limits', 'max')), 5)


class CopySemanticsTest(unittest.TestCase):
    def test_set_changes_only_this_copy(self):
        first = make()
        second = first.copy()
        first.set('port', 1234)
        self.assertEqual(first.get('port'), 1234)
        self.assertEqual(second.get('port'), 8080)
        self.assertEqual(first.pending_changes().values, {('port',): 1234})
        self.assertEqual(second.pending_changes().values, {})

    def test_read_only_parts_cannot_be_assigned(self):
        settings = make()
        for name in ('target', 'stamp', 'header', 'defaults_path', 'current_path'):
            with self.assertRaises(AttributeError):
                setattr(settings, name, 'x')
        node = settings.node('port')
        with self.assertRaises((AttributeError, TypeError)):
            node.markup['title'] = 'x'

    def test_reset_and_set_again(self):
        settings = make({'port': 9000})
        settings.reset('port')
        self.assertEqual(settings.get('port'), 8080)
        self.assertEqual(settings.pending_changes().resets, frozenset({('port',)}))
        settings.set('port', 7000)
        self.assertEqual(settings.pending_changes().resets, frozenset())
        self.assertEqual(settings.pending_changes().values, {('port',): 7000})


class SameValueTest(unittest.TestCase):
    """ТЗ §10 п.2: `set` тем же значением — не изменение."""

    def test_same_value_leaves_no_pending_change(self):
        settings = make({'port': 9000})
        settings.set('port', 9000)
        settings.set(('limits', 'max'), 5)
        changes = settings.pending_changes()
        self.assertEqual((changes.values, changes.resets, changes.cleared), ({}, frozenset(), frozenset()))

    def test_a_real_change_is_kept(self):
        settings = make()
        settings.set('port', 1992)
        self.assertEqual(settings.pending_changes().values, {('port',): 1992})

    def test_same_value_is_still_checked(self):
        settings = make()
        with self.assertRaises(SettingsValueError):
            settings.set('status', '')                 # readonly, вызывающий — не владелец


class ChecksTest(unittest.TestCase):
    def test_unknown_key(self):
        with self.assertRaises(SettingsValueError):
            make().set('nope', 1)

    def test_type_and_limits(self):
        settings = make()
        for path, value in (('port', 'x'), ('port', 0), ('port', 70000), ('port', True), ('ratio', 'a'),
                            ('tags', 'x')):
            with self.assertRaises(SettingsValueError, msg=(path, value)):
                settings.set(path, value)
        settings.set('ratio', 1)

    def test_enum_values(self):
        with self.assertRaises(SettingsValueError):
            make().set('policy', 'random')

    def test_module_section_and_secret(self):
        settings = make()
        with self.assertRaises(SettingsValueError):
            settings.set(('module', 'name'), 'x')
        with self.assertRaises(SettingsValueError):
            settings.set('token', 'new')
        settings.clear_secret('token')
        self.assertEqual(settings.pending_changes().cleared, frozenset({('token',)}))
        with self.assertRaises(SettingsValueError):
            settings.clear_secret('port')

    def test_entities(self):
        settings = make()
        settings.set(('providers',), {'local': {'family': 'local', 'url': 'http://x'}})
        self.assertEqual(settings.get(('providers', 'local', 'family')), 'local')
        for bad in ({'x': {'family': 'mars'}}, {'x': {'unknown': 1}}, {'x': {'key': 'secret!'}}, {'x': 3}, 'str'):
            with self.assertRaises(SettingsValueError, msg=bad):
                settings.set(('providers',), bad)
        settings.set(('providers', 'local', 'url'), 'http://y')
        self.assertEqual(settings.get(('providers', 'local', 'url')), 'http://y')

    def test_readonly_only_for_owner(self):
        make(caller='demo').set('status', 'ok')
        with self.assertRaises(SettingsValueError):
            make(caller='other').set('status', 'ok')


class KernelTargetTest(unittest.TestCase):
    def test_apply_class(self):
        settings = make(target=None, apply_class=lambda name: 'live' if name == 'port' else 'restart')
        self.assertEqual(settings.node('port').apply_class, 'live')
        self.assertEqual(settings.node('ratio').apply_class, 'restart')
        self.assertIsNone(make().node('port').apply_class)


if __name__ == '__main__':
    unittest.main()


SPARE_DEFAULTS = '''plain = 1

#@ key = "spare_0905"
#@ title = { ru = "Про запас", en = "Spare" }

other = 2
'''


class SpareKeysTest(unittest.TestCase):
    """Ключ «про запас» (разметка без значения): узел есть всегда; без значения в текущем файле — в конце, `None`."""

    def build(self, current):
        return build_settings(target='demo', defaults_text=SPARE_DEFAULTS, current_values=current, storage='changes',
                              defaults_path='/repo/demo/settings.toml', current_path='/cfg/demo/settings.toml',
                              stamp=None, changed_since_start=False)[0]

    def test_absent_spare_is_the_last_node_without_a_value(self):
        nodes = self.build({}).nodes()
        self.assertEqual([node.path for node in nodes], [('plain',), ('other',), ('spare_0905',)])
        spare = nodes[-1]
        self.assertEqual((spare.value, spare.default, spare.changed), (None, None, False))
        self.assertEqual(spare.markup['title'], {'ru': 'Про запас', 'en': 'Spare'})

    def test_spare_given_in_the_current_file_is_an_ordinary_node(self):
        nodes = self.build({'spare_0905': 'x1992'}).nodes()
        spares = [node for node in nodes if node.path == ('spare_0905',)]
        self.assertEqual(len(spares), 1, 'узел ключа — один')
        self.assertEqual((spares[0].value, spares[0].changed), ('x1992', True))
