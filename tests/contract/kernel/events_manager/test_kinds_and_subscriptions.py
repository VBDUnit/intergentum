# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты реестра типов и подписок (арх 050 §1–§2; навык `events-manager` §3; ТЗ §3 п.1, 2, 12, 14)."""
from kernel.events import (EventKindError, SCOPE_OUTSIDE_LOCK, SCOPE_UNDER_LOCK, SubscriptionError,
                           SubscriptionRingError, FORM_ASYNC_TASK, FORM_SYNC, declare_operation_events)
from tests.contract.kernel.events_manager._support import FREE, FREE_2, UNDER, UNDER_2, EventsContractCase, Note, as_module


def _sync_handler(payload):
    return None


def _other_handler(payload):
    return None


async def _async_handler(payload):
    return None


class KindRegistrationTest(EventsContractCase):
    def test_collision_scope_and_postfix_gates(self):
        """Коллизия имени → ошибка; тип без скоупа → ошибка; постфикс имени не согласован со скоупом → ошибка."""
        kernel = self.make_events_kernel()
        events = kernel.events
        with self.assertRaises(EventKindError):
            events.kernel_register_event_kind_atomic(UNDER, 'повтор', SCOPE_UNDER_LOCK)
        with self.assertRaises(EventKindError):
            events.kernel_register_event_kind_atomic('test_no_scope_atomic', 'без скоупа', None)
        with self.assertRaises(EventKindError):
            events.kernel_register_event_kind_atomic('test_mismatch_atomic', 'скоуп вне, имя под', SCOPE_OUTSIDE_LOCK)
        with self.assertRaises(EventKindError):
            events.kernel_register_event_kind_atomic('test_mismatch_non_atomic', 'скоуп под, имя вне', SCOPE_UNDER_LOCK)
        with self.assertRaises(EventKindError):
            events.kernel_register_event_kind_atomic('test_without_postfix', 'нет постфикса', SCOPE_UNDER_LOCK)
        with self.assertRaises(EventKindError):
            events.kernel_register_event_kind_atomic('Test_Upper_atomic', 'не casefold', SCOPE_UNDER_LOCK)
        self.assertTrue(events.kernel_event_kind_exists_atomic(UNDER))
        self.assertFalse(events.kernel_event_kind_exists_atomic('test_nothing_atomic'))
        kinds = {k.name: k for k in events.kernel_get_event_kinds_atomic()}
        self.assertEqual(kinds[UNDER].scope, SCOPE_UNDER_LOCK)
        self.assertEqual(kinds[FREE].scope, SCOPE_OUTSIDE_LOCK)
        self.assertEqual(kinds[UNDER].owner, 'kernel')
        # Сторож долгого удержания KernelLock — временно́й, срабатывает под нагрузкой машины (как в тесте менеджера
        # блоков); гейты регистрации типов его не порождают по смыслу.
        self.assert_no_warnings(kernel, allowed=('kernel.lock.long_hold',))

    def test_module_owned_kind_takes_owner_from_context(self):
        kernel = self.make_events_kernel()
        with as_module('metrics'):
            kind = kernel.events.kernel_register_event_kind_atomic('metrics_tick_non_atomic', 'тик', SCOPE_OUTSIDE_LOCK)
        self.assertEqual(kind.owner, 'metrics')

    def test_declared_operations_get_derived_pair_at_start(self):
        """Производные типы операций: пара before_/after_ со скоупом из постфикса операции, регистрируется в _start."""
        declare_operation_events('kernel_add_test_thing_atomic')
        declare_operation_events('kernel_delete_test_thing_async')
        kernel = self.make_events_kernel()
        kinds = {k.name: k for k in kernel.events.kernel_get_event_kinds_atomic()}
        self.assertEqual(kinds['before_kernel_add_test_thing_atomic'].scope, SCOPE_UNDER_LOCK)
        self.assertEqual(kinds['after_kernel_add_test_thing_atomic'].scope, SCOPE_UNDER_LOCK)
        self.assertEqual(kinds['before_kernel_delete_test_thing_async'].scope, SCOPE_OUTSIDE_LOCK)
        self.assertEqual(kinds['after_kernel_delete_test_thing_async'].scope, SCOPE_OUTSIDE_LOCK)
        with self.assertRaises(ValueError):
            declare_operation_events('kernel_add_without_postfix')


class SubscriptionGatesTest(EventsContractCase):
    def test_subscribe_and_unsubscribe_gates(self):
        """Несуществующий тип → ошибка; повтор обработчика → ошибка; форма ↔ класс; чужая отписка → ошибка; снятая → False."""
        kernel = self.make_events_kernel()
        events = kernel.events
        with as_module('alpha'):
            with self.assertRaises(SubscriptionError):
                events.kernel_subscribe_atomic('test_missing_atomic', _sync_handler, FORM_SYNC)
            sub_id = events.kernel_subscribe_atomic(UNDER, _sync_handler, FORM_SYNC)
            with self.assertRaises(SubscriptionError):
                events.kernel_subscribe_atomic(UNDER, _sync_handler, FORM_SYNC)          # не идемпотентна
            with self.assertRaises(SubscriptionError):
                events.kernel_subscribe_atomic(UNDER, _async_handler, FORM_SYNC)         # async def в sync-форме
            with self.assertRaises(SubscriptionError):
                events.kernel_subscribe_atomic(UNDER, _other_handler, FORM_ASYNC_TASK)   # def в async-форме
            with self.assertRaises(SubscriptionError):
                events.kernel_subscribe_atomic(UNDER, _other_handler, 'sometimes')       # формы нет
            with self.assertRaises(SubscriptionError):
                events.kernel_subscribe_atomic(UNDER, 'not callable', FORM_SYNC)
        with as_module('beta'):
            with self.assertRaises(SubscriptionError):
                events.kernel_unsubscribe_atomic(sub_id)                                 # чужая
        with as_module('alpha'):
            self.assertTrue(events.kernel_unsubscribe_atomic(sub_id))
            self.assertFalse(events.kernel_unsubscribe_atomic(sub_id))                   # уже снята — без шума
        self.assertEqual(events.kernel_get_subscriptions_atomic(UNDER), ())
        self.assert_no_warnings(kernel)

    def test_subscription_record(self):
        kernel = self.make_events_kernel()
        with as_module('alpha'):
            sub_id = kernel.events.kernel_subscribe_atomic(UNDER, _sync_handler, FORM_SYNC, priority=7, emits=(FREE,))
        (sub,) = kernel.events.kernel_get_subscriptions_atomic(UNDER)
        self.assertEqual((sub.id, sub.event, sub.form, sub.priority, sub.owner, sub.emits, sub.critical),
                         (sub_id, UNDER, FORM_SYNC, 7, 'alpha', (FREE,), False))
        self.assertIs(sub.handler, _sync_handler)


class EmitsGraphTest(EventsContractCase):
    def test_sync_ring_refused_async_ring_warned_empty_legal(self):
        """`emits`: синхронное кольцо → отказ с распечаткой; асинхронное → предупреждение; пустой emits — легален."""
        kernel = self.make_events_kernel()
        events = kernel.events

        def on_under(payload):
            return None

        def on_free(payload):
            return None

        async def on_free_async(payload):
            return None

        with as_module('alpha'):
            events.kernel_subscribe_atomic(UNDER, on_under, FORM_SYNC, emits=(FREE,))
            events.kernel_subscribe_atomic(UNDER_2, _sync_handler, FORM_SYNC)            # пустой emits
        with as_module('beta'):
            with self.assertRaises(SubscriptionRingError) as caught:
                events.kernel_subscribe_atomic(FREE, on_free, FORM_SYNC, emits=(UNDER,))
            text = str(caught.exception)
            self.assertIn(UNDER, text)
            self.assertIn(FREE, text)
            self.assertEqual(events.kernel_get_subscriptions_atomic(FREE), ())
            self.assertEqual(kernel.events.kernel_get_subscriptions_atomic(FREE), ())
            sub_id = events.kernel_subscribe_atomic(FREE, on_free_async, FORM_ASYNC_TASK, emits=(UNDER,))
        self.assertTrue(sub_id)
        warned = self.notifications(kernel, code='events.emits_ring_async', severity='WARNING')
        self.assertEqual(len(warned), 1)
        self.assertIn(UNDER, str(warned[0].payload))
        self.assert_no_warnings(kernel, allowed=('events.emits_ring_async',))

    def test_own_ring_passes_foreign_ring_refused(self):
        """Кольцо целиком из подписок одного модуля — проходит (его обрывает анти-эхо); с ребром чужого модуля —
        отказ, как раньше (ТЗ микрозахода `TZ_kernel_events_own_ring`)."""
        kernel = self.make_events_kernel()
        events = kernel.events

        def on_under(payload):
            return None

        def on_under_2(payload):
            return None

        def on_foreign(payload):
            return None

        with as_module('alpha'):
            events.kernel_subscribe_atomic(UNDER, on_under, FORM_SYNC, emits=(UNDER, UNDER_2))   # прямо на себя
            events.kernel_subscribe_atomic(UNDER_2, on_under_2, FORM_SYNC, emits=(UNDER,))       # через своё второе
        with as_module('beta'), self.assertRaises(SubscriptionRingError) as caught:
            events.kernel_subscribe_atomic(UNDER_2, on_foreign, FORM_SYNC, emits=(UNDER,))
        self.assertIn(UNDER, str(caught.exception))
        self.assertEqual([sub.owner for sub in events.kernel_get_subscriptions_atomic(UNDER_2)], ['alpha'])
        self.assert_no_warnings(kernel, allowed=('kernel.lock.long_hold',))

    def test_own_ring_fires_once_at_run(self):
        """Обработчик, порождающий своё же событие, срабатывает ровно раз: анти-эхо обрывает кольцо в работе."""
        kernel = self.make_events_kernel()
        calls = []

        def on_under(payload):
            calls.append(payload)
            kernel.subsystem('emitter').emit_atomic(UNDER, Note(text='own'))
            return None

        with as_module('alpha'):
            kernel.events.kernel_subscribe_atomic(UNDER, on_under, FORM_SYNC, emits=(UNDER,))
        result = kernel.subsystem('emitter').emit_atomic(UNDER, Note(text='root'))
        self.assertEqual([payload.text for payload in calls], ['root'])
        self.assertEqual(result.echoes, ())
        self.assertEqual(kernel.events.debug_snapshot()['echoes'], 1)
        self.assert_no_warnings(kernel, allowed=('kernel.lock.long_hold',))

    def test_emits_must_name_existing_kinds(self):
        kernel = self.make_events_kernel()
        with as_module('alpha'), self.assertRaises(SubscriptionError):
            kernel.events.kernel_subscribe_atomic(UNDER, _sync_handler, FORM_SYNC, emits=('test_missing_atomic',))


class AutoUnsubscribeTest(EventsContractCase):
    def test_unsubscribe_all_of_owner_removes_and_warns_each(self):
        """`kernel_unsubscribe_all_of_atomic(owner)` снимает всё владельца и оповещает по каждой (ТЗ §3 п.14)."""
        kernel = self.make_events_kernel()
        events = kernel.events
        with as_module('metrics'):
            a = events.kernel_subscribe_atomic(UNDER, _sync_handler, FORM_SYNC)
            b = events.kernel_subscribe_atomic(FREE, _async_handler, FORM_ASYNC_TASK)
        with as_module('other'):
            c = events.kernel_subscribe_atomic(FREE_2, _other_handler, FORM_SYNC)
        removed = events.kernel_unsubscribe_all_of_atomic('metrics')
        self.assertEqual(removed, 2)
        self.assertEqual(events.kernel_get_subscriptions_atomic(UNDER), ())
        self.assertEqual(events.kernel_get_subscriptions_atomic(FREE), ())
        self.assertEqual(len(events.kernel_get_subscriptions_atomic(FREE_2)), 1)
        warned = self.notifications(kernel, code='events.subscription_auto_removed', severity='WARNING')
        self.assertEqual(sorted(str(n.payload).count('metrics') > 0 for n in warned), [True, True])
        with as_module('metrics'):
            self.assertFalse(events.kernel_unsubscribe_atomic(a))
            self.assertFalse(events.kernel_unsubscribe_atomic(b))
        with as_module('other'):
            self.assertTrue(events.kernel_unsubscribe_atomic(c))
        self.assertEqual(events.kernel_unsubscribe_all_of_atomic('nobody'), 0)
        self.assert_no_warnings(kernel, allowed=('events.subscription_auto_removed',))


class OwnerDeletesKindTest(EventsContractCase):
    def test_owner_deletes_its_kind_and_subscribers_are_warned(self):
        """`kernel_delete_event_kind_atomic(name)` — своё снимается (подписки — с предупреждением), чужое и ядерное —
        ошибка, повтор — `False` (порядок `unload` модуля: типы снимает владелец)."""
        kernel = self.make_events_kernel()
        events = kernel.events
        with as_module('metrics'):
            events.kernel_register_event_kind_atomic('metrics_tick_atomic', 'тик', SCOPE_UNDER_LOCK)
            events.kernel_subscribe_atomic('metrics_tick_atomic', _sync_handler, FORM_SYNC)
        with as_module('other'):
            events.kernel_subscribe_atomic('metrics_tick_atomic', _other_handler, FORM_SYNC)
            with self.assertRaises(EventKindError):
                events.kernel_delete_event_kind_atomic('metrics_tick_atomic')
            with self.assertRaises(EventKindError):
                events.kernel_delete_event_kind_atomic(UNDER)
            self.assertFalse(events.kernel_delete_event_kind_atomic('metrics_ghost_atomic'))
        self.assertTrue(events.kernel_event_kind_exists_atomic('metrics_tick_atomic'))
        with as_module('metrics'):
            self.assertTrue(events.kernel_delete_event_kind_atomic('metrics_tick_atomic'))
            self.assertFalse(events.kernel_delete_event_kind_atomic('metrics_tick_atomic'))
        self.assertFalse(events.kernel_event_kind_exists_atomic('metrics_tick_atomic'))
        warned = self.notifications(kernel, code='events.subscription_auto_removed', severity='WARNING')
        self.assertEqual(len(warned), 2, 'обе подписки на снятый тип сняты с предупреждением')
        self.assert_no_warnings(kernel, allowed=('events.subscription_auto_removed',))
