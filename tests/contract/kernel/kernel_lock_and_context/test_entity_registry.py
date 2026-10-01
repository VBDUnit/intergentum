# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Один каркас реестра сущностей на ядро — `kernel/registry.py::EntityRegistry` (вердикт архитектора по F-08
ревизии 1.1–1.10; арх 040 §1.1; навык `kernel` §9): RW-словарь внутри и наружу не отдаётся, снимок публикуется
после каждой мутации, менеджеры актов, правил, событий и тулов стоят на нём композицией."""
import inspect

from kernel.acts import manager as acts_manager
from kernel.events import manager as events_manager
from kernel.registry import EntityRegistry, emit_registry_event
from kernel.rules import engine as rules_engine
from kernel.tools import manager as tools_manager
from sync.collections_rw import ReadWriteDict
from tests.contract.kernel.data_units._support import UnitsContractCase


class _Vetoed(Exception):
    pass


class _Events:
    def __init__(self, subscribers, vetoes=()):
        self.subscribers = subscribers
        self.vetoes = vetoes
        self.built = 0

    def has_subscribers(self, event):
        return self.subscribers

    def kernel_emit_lazy_atomic(self, event, factory):
        self.built += 1
        factory()
        return type('R', (), {'vetoes': self.vetoes})()


class EntityRegistryTest(UnitsContractCase):
    def test_publish_after_each_mutation_and_ordered_views(self):
        registry = EntityRegistry('test.registry')
        self.assertTrue(registry.try_add('b', 2))
        self.assertTrue(registry.try_add('a', 1))
        self.assertFalse(registry.try_add('a', 9), 'занятый ключ не подменяется')
        self.assertEqual(registry.get('a'), 1)
        self.assertEqual(registry.get('zzz', 'd'), 'd')
        self.assertTrue(registry.contains('b'))
        self.assertEqual(registry.keys(), ('a', 'b'))
        self.assertEqual(registry.items(), (('a', 1), ('b', 2)))
        self.assertEqual(registry.values(), (1, 2))
        self.assertEqual(registry.size(), 2)
        registry.set('a', 10)
        self.assertEqual(registry.get('a'), 10)
        self.assertEqual(registry.try_remove('a'), (True, 10))
        self.assertEqual(registry.try_remove('a'), (False, None))
        self.assertFalse(registry.contains('a'))

    def test_view_is_a_fresh_dict_per_publish_and_store_is_private(self):
        registry = EntityRegistry('test.registry')
        registry.try_add('a', 1)
        before = registry._view
        registry.try_add('b', 2)
        self.assertIsNot(before, registry._view, 'старый снимок остаётся читателям, новый — новый объект')
        self.assertEqual(before, {'a': 1})
        self.assertIsInstance(registry._items, ReadWriteDict)
        for name in ('items', 'store', 'dict', 'view'):
            self.assertFalse(isinstance(getattr(registry, name, None), (dict, ReadWriteDict)), name)

    def test_remove_where_is_one_publish_in_key_order(self):
        registry = EntityRegistry('test.registry')
        for key, value in (('m.b', 'm'), ('o.a', 'o'), ('m.a', 'm')):
            registry.try_add(key, value)
        removed = registry.remove_where(lambda key, value: value == 'm')
        self.assertEqual(removed, (('m.a', 'm'), ('m.b', 'm')))
        self.assertEqual(registry.keys(), ('o.a',))
        self.assertEqual(registry.remove_where(lambda key, value: False), ())

    def test_emit_registry_event_contract(self):
        quiet = _Events(False)
        self.assertIsNone(emit_registry_event(quiet, 'e', lambda: 1, _Vetoed, 'регистрация'))
        self.assertEqual(quiet.built, 0, 'без подписчиков нагрузка не собирается')
        loud = _Events(True)
        self.assertIsNotNone(emit_registry_event(loud, 'e', lambda: 1, _Vetoed, 'регистрация'))
        with self.assertRaises(_Vetoed) as caught:
            emit_registry_event(_Events(True, (('mod', 'нельзя'),)), 'e', lambda: 1, _Vetoed, 'регистрация акта «x»')
        self.assertIn('mod: нельзя', str(caught.exception))
        self.assertIsNone(emit_registry_event(None, 'e', lambda: 1, _Vetoed, 'что угодно'))

    def test_four_managers_stand_on_the_registry(self):
        kernel = self.make_units_kernel()
        self.assertIsInstance(kernel.acts._registry, EntityRegistry)
        self.assertIsInstance(kernel.rules._registry, EntityRegistry)
        self.assertIsInstance(kernel.events._kinds, EntityRegistry)
        self.assertIsInstance(kernel.tools._registry, EntityRegistry)
        self.assertIsInstance(kernel.tools._aliases, EntityRegistry)
        for module in (acts_manager, rules_engine, events_manager, tools_manager):
            source = inspect.getsource(module)
            for copy in ('def _publish_view', 'def _publish(', 'self._view = dict(', 'def _emit_registry'):
                self.assertNotIn(copy, source, f'{module.__name__}: {copy}')
