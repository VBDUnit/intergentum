# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Синхронная фаза эмита (арх 050 §3–§4; навык `events-manager` §4; ТЗ §3 п.3–8, 11)."""
from kernel.action_context import action_context_snapshot, current_frame
from kernel.events import (EventScopeError, EventVetoedError, FORM_SYNC, HandlerResult, PayloadSubstitutionError)
from kernel.lock import KernelGateError, assert_allowed_here, in_atomic_operation, in_sync_handler
from tests.contract.kernel.events_manager._support import FREE, UNDER, EventsContractCase, Note, as_module


class ZeroSubscribersTest(EventsContractCase):
    def test_lazy_factory_not_called_and_result_is_shared_constant(self):
        """Ноль подписчиков: фабрика нагрузки не вызвана; эмит не аллоцирует — результат один и тот же объект."""
        kernel = self.make_events_kernel()
        calls = []

        def factory():
            calls.append(1)
            return Note(text='дорогая сборка')

        first = kernel.subsystem('emitter').emit_lazy_atomic(UNDER, factory)
        second = kernel.subsystem('emitter').emit_lazy_atomic(UNDER, factory)
        third = kernel.events.kernel_emit_lazy_non_atomic(FREE, factory)
        self.assertEqual(calls, [])
        self.assertIs(first, second)
        self.assertIs(second, third)
        self.assertEqual((first.vetoes, first.delivered, first.stopped_by, first.tasks), ((), (), None, ()))
        self.assert_no_warnings(kernel)


class OrderTest(EventsContractCase):
    def test_priority_then_casefold_owner_regardless_of_subscription_order(self):
        kernel = self.make_events_kernel()
        seen = []

        def make(tag):
            def handler(payload):
                seen.append(tag)
            handler.__name__ = f'on_{tag}'
            return handler

        for owner, priority in (('beta', 0), ('Gamma', 10), ('alpha', 0), ('delta', -5)):
            with as_module(owner):
                kernel.events.kernel_subscribe_atomic(UNDER, make(owner), FORM_SYNC, priority=priority)
        result = kernel.subsystem('emitter').emit_atomic(UNDER, Note(text='x'))
        self.assertEqual(seen, ['Gamma', 'alpha', 'beta', 'delta'])
        self.assertEqual(result.delivered, ('Gamma', 'alpha', 'beta', 'delta'))
        self.assert_no_warnings(kernel)


class SyncHandlerContextTest(EventsContractCase):
    def test_flag_frame_and_exception_visibility(self):
        """`in_sync_handler` истинен внутри и снят после (и при исключении); кадр виден; исключение летит в эмит."""
        kernel = self.make_events_kernel()
        observed = {}

        def on_under(payload):
            observed['flag'] = in_sync_handler()
            observed['atomic'] = in_atomic_operation()
            frame = current_frame()
            observed['frame'] = (frame.kind, frame.module, frame.entity)
            observed['payload'] = (payload.event, payload.initiator, payload.text)
            observed['time'] = payload.time
            with self.assertRaises(KernelGateError):
                assert_allowed_here('act')                    # белый список З-10 действует под обработчиком

        def on_free(payload):
            observed['free_flag'] = in_sync_handler()
            observed['free_atomic'] = in_atomic_operation()

        def failing(payload):
            raise KeyError('обработчик упал')

        with as_module('alpha'):
            kernel.events.kernel_subscribe_atomic(UNDER, on_under, FORM_SYNC)
            kernel.events.kernel_subscribe_atomic(FREE, on_free, FORM_SYNC)
        with as_module('initiator'):
            kernel.subsystem('emitter').emit_atomic(UNDER, Note(text='hello'))
            kernel.events.kernel_emit_non_atomic(FREE, Note())
        self.assertEqual(observed['flag'], True)
        self.assertEqual(observed['atomic'], True)
        self.assertEqual(observed['frame'], ('sync_handler', 'alpha', UNDER))
        self.assertEqual(observed['payload'], (UNDER, 'initiator', 'hello'))
        self.assertTrue(observed['time'])
        self.assertEqual((observed['free_flag'], observed['free_atomic']), (True, False))
        self.assertFalse(in_sync_handler())
        with as_module('beta'):
            kernel.events.kernel_subscribe_atomic(UNDER, failing, FORM_SYNC, priority=100)
        with self.assertRaises(KeyError):
            kernel.subsystem('emitter').emit_atomic(UNDER, Note())
        self.assertFalse(in_sync_handler())
        self.assertFalse(in_atomic_operation())
        self.assertEqual(action_context_snapshot(), ())
        self.assertFalse(kernel.lock.is_held_by_current_context())
        self.assert_no_warnings(kernel)


class StopTest(EventsContractCase):
    critical = ('security', 'guard')

    def test_noncritical_stop_skips_noncritical_only_critical_stop_skips_all(self):
        kernel = self.make_events_kernel()
        seen = []

        def make(tag, result=None):
            def handler(payload):
                seen.append(tag)
                return result
            handler.__name__ = f'on_{tag}'
            return handler

        plan = (('security', 100, None), ('metrics', 50, HandlerResult.stop()), ('guard', 40, None),
                ('telemetry', 30, None), ('ui', 20, None))
        ids = {}
        for owner, priority, result in plan:
            with as_module(owner):
                ids[owner] = kernel.events.kernel_subscribe_atomic(UNDER, make(owner, result), FORM_SYNC, priority=priority)
        outcome = kernel.subsystem('emitter').emit_atomic(UNDER, Note())
        self.assertEqual(seen, ['security', 'metrics', 'guard'])
        self.assertEqual(outcome.stopped_by, 'metrics')
        seen.clear()
        with as_module('guard'):
            self.assertTrue(kernel.events.kernel_unsubscribe_atomic(ids['guard']))
            kernel.events.kernel_subscribe_atomic(UNDER, make('guard', HandlerResult.stop()), FORM_SYNC, priority=60)
        outcome = kernel.subsystem('emitter').emit_atomic(UNDER, Note())
        self.assertEqual(seen, ['security', 'guard'])
        self.assertEqual(outcome.stopped_by, 'guard')
        self.assert_no_warnings(kernel)


class VetoTest(EventsContractCase):
    def test_veto_collects_reasons_and_emitting_operation_raises(self):
        kernel = self.make_events_kernel()
        seen = []

        def veto_a(payload):
            seen.append('a')
            return HandlerResult.veto('секрет в тексте')

        def observer(payload):
            seen.append('observer')

        def veto_b(payload):
            seen.append('b')
            return HandlerResult.veto('нет прав')

        for owner, handler, priority in (('security', veto_a, 100), ('watcher', observer, 50), ('audit', veto_b, 10)):
            with as_module(owner):
                kernel.events.kernel_subscribe_atomic(UNDER, handler, FORM_SYNC, priority=priority)
        result = kernel.subsystem('emitter').emit_atomic(UNDER, Note(text='пароль'))
        self.assertEqual(seen, ['a', 'observer', 'b'])                     # вето не останавливает перебор
        self.assertEqual(result.vetoes, (('security', 'секрет в тексте'), ('audit', 'нет прав')))
        self.assertTrue(result.vetoed)
        with self.assertRaises(EventVetoedError) as caught:
            result.raise_if_vetoed()
        text = str(caught.exception)
        self.assertIn('секрет в тексте', text)
        self.assertIn('нет прав', text)
        self.assertIn(UNDER, text)
        self.assertEqual(caught.exception.vetoes, result.vetoes)
        again = kernel.subsystem('emitter').emit_atomic(UNDER, Note())
        self.assertTrue(again.vetoed)                                       # те же подписчики — вето снова
        self.assert_no_warnings(kernel)

    def test_veto_reason_must_be_text(self):
        with self.assertRaises(ValueError):
            HandlerResult.veto('')
        with self.assertRaises(ValueError):
            HandlerResult.veto(None)


class SubstitutionTest(EventsContractCase):
    def test_declared_fields_chain_and_undeclared_refused(self):
        kernel = self.make_events_kernel()
        seen = []

        def first(payload):
            seen.append(('first', payload.text, payload.substituted_by))
            return HandlerResult.substitute(text=payload.text + '+a')

        def second(payload):
            seen.append(('second', payload.text, payload.substituted_by))
            return HandlerResult.substitute(text=payload.text + '+b')

        def third(payload):
            seen.append(('third', payload.text, payload.substituted_by))

        for owner, handler, priority in (('alpha', first, 30), ('beta', second, 20), ('gamma', third, 10)):
            with as_module(owner):
                kernel.events.kernel_subscribe_atomic(UNDER, handler, FORM_SYNC, priority=priority)
        result = kernel.subsystem('emitter').emit_atomic(UNDER, Note(text='x', fixed=1))
        self.assertEqual(seen, [('first', 'x', ()), ('second', 'x+a', ('alpha',)), ('third', 'x+a+b', ('alpha', 'beta'))])
        self.assertEqual(result.payload.text, 'x+a+b')
        self.assertEqual(result.payload.fixed, 1)
        self.assertEqual(result.payload.substituted_by, ('alpha', 'beta'))
        self.assertEqual(result.substitutions, (('alpha', ('text',)), ('beta', ('text',))))

        def bad(payload):
            return HandlerResult.substitute(fixed=2)

        with as_module('delta'):
            kernel.events.kernel_subscribe_atomic(UNDER, bad, FORM_SYNC, priority=100)
        with self.assertRaises(PayloadSubstitutionError) as caught:
            kernel.subsystem('emitter').emit_atomic(UNDER, Note(text='x'))
        self.assertIn('fixed', str(caught.exception))
        self.assertIn('delta', str(caught.exception))
        self.assert_no_warnings(kernel)

    def test_stop_veto_and_substitution_are_independent(self):
        result = HandlerResult.substitute(text='y').with_veto('плохо').with_stop()
        self.assertEqual((result.stopped, result.veto_reason, result.substitutions), (True, 'плохо', {'text': 'y'}))
        with self.assertRaises(ValueError):
            HandlerResult.substitute()


class ScopePostfixTest(EventsContractCase):
    def test_event_postfix_must_match_emit_class(self):
        """Событие под замком через неатомарный эмит → ошибка; вне замка через атомарный → ошибка;
        неатомарный эмит из-под замка → ошибка; атомарный эмит из неатомарного кода — вход в операцию, легален."""
        kernel = self.make_events_kernel()
        with self.assertRaises(EventScopeError) as caught:
            kernel.events.kernel_emit_non_atomic(UNDER, Note())
        self.assertIn(UNDER, str(caught.exception))
        with self.assertRaises(EventScopeError) as caught:
            kernel.events.kernel_emit_atomic(FREE, Note())
        self.assertIn(FREE, str(caught.exception))
        with self.assertRaises(EventScopeError):
            kernel.subsystem('emitter').emit_lazy_atomic(FREE, Note)
        with self.assertRaises(EventScopeError) as caught:
            kernel.subsystem('emitter').free_from_lock_atomic(FREE, Note())
        self.assertIn('emitter.free_from_lock', str(caught.exception))
        seen = []

        def on_under(payload):
            seen.append(in_atomic_operation())

        with as_module('alpha'):
            kernel.events.kernel_subscribe_atomic(UNDER, on_under, FORM_SYNC)
        kernel.events.kernel_emit_atomic(UNDER, Note())              # из неатомарного кода — замок берётся
        self.assertEqual(seen, [True])
        self.assertFalse(kernel.lock.is_held_by_current_context())
        with self.assertRaises(KeyError):
            kernel.events.kernel_emit_non_atomic('test_unknown_non_atomic', Note())
        self.assert_no_warnings(kernel)

    def test_payload_must_be_event_payload(self):
        kernel = self.make_events_kernel()
        with self.assertRaises(TypeError):
            kernel.events.kernel_emit_non_atomic(FREE, {'text': 'dict'})
        with self.assertRaises(TypeError):
            kernel.events.kernel_emit_atomic(UNDER, {'text': 'dict'})
