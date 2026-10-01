# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Один каркас реестра сущностей на ядро — `kernel/registry.py::EntityRegistry` (вердикт архитектора по F-08
ревизии 1.1–1.10; арх 040 §1.1; навык `kernel` §9): RW-словарь внутри и наружу не отдаётся, снимок публикуется
после каждой мутации, менеджеры актов, правил, событий и тулов стоят на нём композицией."""
import inspect
import types

from kernel.acts import manager as acts_manager
from kernel.events import EMPTY_RESULT, FORM_SYNC, EmitResult, HandlerResult
from kernel.events import manager as events_manager
from kernel.registry import EntityRegistry, emit_registry_after, emit_registry_before
from kernel.rules import engine as rules_engine
from kernel.tools import ToolArgument
from kernel.tools import manager as tools_manager
from sync.collections_rw import ReadWriteDict
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module, text_message
from tests.contract.kernel.tools_manager._support import noop_body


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
        # Как настоящий менеджер: без подписчиков фабрика не зовётся и возвращается пустой итог.
        if not self.subscribers:
            return EMPTY_RESULT
        self.built += 1
        return EmitResult(payload=types.SimpleNamespace(event=event), vetoes=self.vetoes)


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

    def test_before_event_turns_veto_into_the_registration_error(self):
        """Арх 050 §4: вето — для событий «перед»; эмитировавшая операция превращает его в ошибку вызвавшему."""
        quiet = _Events(False)
        self.assertFalse(emit_registry_before(quiet, 'e', lambda: 1, _Vetoed, 'регистрация').vetoed)
        self.assertEqual(quiet.built, 0, 'без подписчиков нагрузка не собирается')
        self.assertFalse(emit_registry_before(_Events(True), 'e', lambda: 1, _Vetoed, 'регистрация').vetoed)
        with self.assertRaises(_Vetoed) as caught:
            emit_registry_before(_Events(True, (('mod', 'нельзя'),)), 'e', lambda: 1, _Vetoed, 'регистрация акта «x»')
        self.assertIn('регистрация акта «x»', str(caught.exception))
        self.assertIn('mod: нельзя', str(caught.exception))
        self.assertIsNone(emit_registry_before(None, 'e', lambda: 1, _Vetoed, 'что угодно'))

    def test_after_event_turns_veto_into_one_warning_without_error(self):
        """Второе ревью, R-03: у события «после» откатывать нечего — вето не ошибка, а одно предупреждение."""
        notes = []

        def notify(severity, code, payload=None):
            notes.append((severity, code, str(payload)))
        vetoed = _Events(True, (('mod', 'нельзя'), ('other', 'тоже')))
        result = emit_registry_after(vetoed, 'after_e', lambda: 1, notify, 'demo.veto_ignored')
        self.assertTrue(result.vetoes)
        self.assertEqual(len(notes), 1)
        severity, code, text = notes[0]
        self.assertEqual((severity, code), ('WARNING', 'demo.veto_ignored'))
        self.assertIn('after_e', text)
        self.assertIn('mod: нельзя; other: тоже', text)
        self.assertFalse(emit_registry_after(_Events(True), 'after_e', lambda: 1, notify, 'demo.veto_ignored').vetoed)
        self.assertIsNone(emit_registry_after(None, 'after_e', lambda: 1, notify, 'demo.veto_ignored'))
        self.assertEqual(len(notes), 1)

    def test_veto_on_after_register_tool_keeps_the_tool_and_warns_once(self):
        kernel = self.make_units_kernel()
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic('after_kernel_register_tool_atomic',
                                                  lambda payload: HandlerResult().with_veto('поздно'), FORM_SYNC)
        with as_module('tester'):
            kernel.tools.kernel_register_tool_atomic('probe', noop_body, {'ru': 'тул', 'en': 'tool'},
                                                     (ToolArgument('x', 'text', {'ru': 'х', 'en': 'x'}, optional=True),),
                                                     default_timeout=0)
        self.assertTrue(kernel.tools.kernel_tool_exists_atomic('probe'), 'регистрация состоялась')
        warned = self.notifications(kernel, code='tools.veto_ignored', severity='WARNING')
        self.assertEqual(len(warned), 1)
        self.assertIn('watcher: поздно', str(warned[0].payload))

    def test_veto_on_after_add_message_keeps_the_message_and_warns_once(self):
        kernel = self.make_units_kernel()
        _, root = self.room(kernel)
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic('after_kernel_add_message_atomic',
                                                  lambda payload: HandlerResult().with_veto('поздно'), FORM_SYNC)
        with as_module('tester'):
            message_id = kernel.activities.kernel_add_message_atomic(root, text_message('hi'))
        self.assertTrue(kernel.activities.kernel_get_message_atomic(root, message_id) is not None)
        warned = self.notifications(kernel, code='activities.veto_ignored', severity='WARNING')
        self.assertEqual(len(warned), 1)
        self.assertIn('watcher: поздно', str(warned[0].payload))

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
