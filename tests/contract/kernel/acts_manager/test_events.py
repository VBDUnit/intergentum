# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""События актов: пара на вызов, вето, подмена, ленивая нагрузка, эмит из тела (арх 041 §7; ТЗ §3 п.4)."""
from kernel.acts import (ACT_RUN_AFTER, ACT_RUN_BEFORE, ASYNC_ACT_RUN_AFTER, ASYNC_ACT_RUN_BEFORE,
                         ATOMIC_ACT_RUN_AFTER, ATOMIC_ACT_RUN_BEFORE, ActProtocolError, ActVetoedError)
from kernel.events import EventScopeError, FORM_ASYNC_TASK, FORM_SYNC, HandlerResult
from tests.contract.kernel.acts_manager._support import (CALLS, KIND_ATOMIC, ActsAsyncContractCase,
                                                         ActsContractCase, as_module, async_echo, constant_one, echo,
                                                         echo_two, emit_from_body)
from tests.contract.sync._support import QUANTUM, deadline_sanity


class EventPairTest(ActsContractCase):
    def test_exactly_one_pair_per_call_with_payload(self):
        kernel = self.make_acts_kernel()
        seen = []

        def before(payload):
            seen.append(('before', payload.act, payload.arguments, payload.caller, payload.hints, payload.categories))

        def after(payload):
            seen.append(('after', payload.act, payload.arguments, payload.result, payload.external_touched))

        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(ACT_RUN_BEFORE, before, FORM_SYNC)
            kernel.events.kernel_subscribe_atomic(ACT_RUN_AFTER, after, FORM_SYNC)
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', echo_two, categories=('filesystem', 'local'))
        with as_module('caller'):
            outcome = act.run('a', [1], hints=('mcp',))
        self.assertEqual(outcome.value, ('a', [1]))
        self.assertEqual(seen, [('before', 'test.thing.read', ('a', [1]), 'caller', ('mcp',), ('filesystem', 'local')),
                                ('after', 'test.thing.read', ('a', [1]), ('a', [1]), True)])
        self.assertEqual(CALLS, ['echo_two'])
        # Нагрузка — копии: обработчик не видит живых объектов вызывающего и тела.
        self.assertIsNot(seen[0][2][1], outcome.value[1])
        self.assert_no_warnings(kernel)

    def test_veto_before_body_not_called_reason_notified(self):
        kernel = self.make_acts_kernel()

        def before(payload):
            return HandlerResult.veto('политика: чтение запрещено')

        with as_module('guard'):
            kernel.events.kernel_subscribe_atomic(ACT_RUN_BEFORE, before, FORM_SYNC)
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', echo)
        with self.assertRaises(ActVetoedError) as caught:
            act.run('x')
        self.assertIn('политика: чтение запрещено', str(caught.exception))
        self.assertIn('guard', str(caught.exception))
        self.assertEqual(CALLS, [])
        notes = self.notifications(kernel, code='acts.vetoed')
        self.assertEqual(len(notes), 1)
        self.assertIn('политика: чтение запрещено', str(notes[0].payload))
        self.assert_no_warnings(kernel, allowed=('acts.vetoed',))

    def test_veto_after_result_not_returned(self):
        kernel = self.make_acts_kernel()

        def after(payload):
            return HandlerResult.veto('результат заражён')

        with as_module('guard'):
            kernel.events.kernel_subscribe_atomic(ACT_RUN_AFTER, after, FORM_SYNC)
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', echo)
        with self.assertRaises(ActVetoedError):
            act.run('x')
        self.assertEqual(CALLS, ['echo'])

    def test_argument_substitution_reaches_body_through_boundary(self):
        kernel = self.make_acts_kernel()

        def before(payload):
            return HandlerResult.substitute(arguments=('подменено', payload.arguments[1]))

        def before_live(payload):
            return HandlerResult.substitute(arguments=(object(), 1))

        with as_module('rewriter'):
            sub = kernel.events.kernel_subscribe_atomic(ACT_RUN_BEFORE, before, FORM_SYNC)
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', echo_two)
        outcome = act.run('исходное', 2)
        self.assertEqual(outcome.value, ('подменено', 2))
        self.assertEqual(outcome.substituted_by, ('rewriter',))
        with as_module('rewriter'):
            kernel.events.kernel_unsubscribe_atomic(sub)
            kernel.events.kernel_subscribe_atomic(ACT_RUN_BEFORE, before_live, FORM_SYNC)
        with self.assertRaises(ActProtocolError):
            act.run('исходное', 2)
        self.assertEqual(CALLS, ['echo_two'])

    def test_result_substitution_reaches_caller(self):
        kernel = self.make_acts_kernel()

        def after(payload):
            return HandlerResult.substitute(result=payload.result + '!')

        with as_module('rewriter'):
            kernel.events.kernel_subscribe_atomic(ACT_RUN_AFTER, after, FORM_SYNC)
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', echo)
        outcome = act.run('x')
        self.assertEqual(outcome.value, 'x!')
        self.assertEqual(outcome.substituted_by, ('rewriter',))

    def test_emit_from_body_is_error(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', emit_from_body)
        with self.assertRaises(EventScopeError):
            act.run()
        self.assertEqual(CALLS, ['emit_from_body'])

    def test_lazy_payload_not_built_without_subscribers(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', echo)
        for _ in range(5):
            act.run('x')
        self.assertEqual(kernel.acts.debug_snapshot()['payloads_built'], 0)
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(ACT_RUN_BEFORE, lambda payload: None, FORM_SYNC)
        act.run('x')
        self.assertEqual(kernel.acts.debug_snapshot()['payloads_built'], 1)

    def test_atomic_act_under_lock_emits_under_lock_pair(self):
        kernel = self.make_acts_kernel()
        seen = []

        # В отладочном режиме сторожа ядра сами зовут акт монотонных часов из-под замка — его пары
        # тоже приходят подписчику; тест смотрит только на свой акт.
        def before(payload):
            if payload.act == 'test.thing.count':
                seen.append(('before', payload.act))

        def after(payload):
            if payload.act == 'test.thing.count':
                seen.append(('after', payload.act, payload.result))

        def outside(payload):
            if payload.act == 'test.thing.count':
                seen.append(('outside', payload.act))

        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(ATOMIC_ACT_RUN_BEFORE, before, FORM_SYNC)
            kernel.events.kernel_subscribe_atomic(ATOMIC_ACT_RUN_AFTER, after, FORM_SYNC)
            kernel.events.kernel_subscribe_atomic(ACT_RUN_BEFORE, outside, FORM_SYNC)
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.count', constant_one, kind=KIND_ATOMIC)
        kernel.subsystem('probe').run_act_atomic(act)
        self.assertEqual(seen, [('before', 'test.thing.count'), ('after', 'test.thing.count', 1)])
        seen.clear()
        act.run()                              # вне замка — пара «вне замка»
        self.assertEqual(seen, [('outside', 'test.thing.count')])
        self.assert_no_warnings(kernel)


class AsyncSubscriberTest(ActsAsyncContractCase):
    async def test_async_subscriber_cannot_veto_or_substitute(self):
        kernel = self.make_acts_kernel()
        kernel.kernel_attach_event_loop_non_atomic()

        async def before(payload):
            return HandlerResult.substitute(arguments=('подменено',)).with_veto('нельзя')

        with as_module('lurker'):
            kernel.events.kernel_subscribe_atomic(ACT_RUN_BEFORE, before, FORM_ASYNC_TASK)
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', echo)
        outcome = act.run('исходное')
        self.assertEqual(outcome.value, 'исходное')
        self.assertEqual(outcome.substituted_by, ())
        for handle in outcome.tasks:
            await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(len(self.notifications(kernel, code='events.async_result_ignored')), 1)
        self.assert_no_warnings(kernel, allowed=('events.async_result_ignored',))

    async def test_async_act_pair_and_result(self):
        kernel = self.make_acts_kernel()
        kernel.kernel_attach_event_loop_non_atomic()
        seen = []

        def before(payload):
            seen.append(('before', payload.act))

        def after(payload):
            seen.append(('after', payload.result))

        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(ASYNC_ACT_RUN_BEFORE, before, FORM_SYNC)
            kernel.events.kernel_subscribe_atomic(ASYNC_ACT_RUN_AFTER, after, FORM_SYNC)
        with as_module('alpha'):
            act = self.register(kernel, 'test.thing.read', async_echo, sync='async')
        outcome = await act.run_async('x')
        self.assertEqual(outcome.value, 'x')
        self.assertEqual(seen, [('before', 'test.thing.read'), ('after', 'x')])
        with self.assertRaises(TypeError):
            act.run('x')                        # синхронный вызов асинхронного акта — ошибка класса
        self.assert_no_warnings(kernel)
