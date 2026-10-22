# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Асинхронная фаза эмита (арх 050 §3 п.5, 040 §2.1; навык `events-manager` §4 п.6; ТЗ §3 п.7–8, 13; очередь до цикла)."""
import asyncio

from kernel.action_context import action_context_snapshot
from kernel.events import FORM_ASYNC_TASK, FORM_SYNC, HandlerResult
from kernel.lock import in_atomic_operation, in_sync_handler
from sync.threads import spawn_thread
from tests.contract.kernel.events_manager._support import FREE, UNDER, EventsAsyncContractCase, EventsContractCase, Note, as_module
from tests.contract.sync._support import QUANTUM, deadline_sanity


class AsyncHandlerContextTest(EventsAsyncContractCase):
    async def test_async_handler_gets_context_snapshot_of_emit_moment(self):
        kernel = self.make_events_kernel()
        kernel.kernel_attach_event_loop_non_atomic()
        observed = {}

        async def on_under(payload):
            observed['frames'] = tuple((f.kind, f.module, f.entity) for f in action_context_snapshot())
            observed['sync_flag'] = in_sync_handler()
            observed['payload'] = (payload.event, payload.initiator, payload.text)
            return 'ignored'

        with as_module('alpha'):
            kernel.events.kernel_subscribe_atomic(UNDER, on_under, FORM_ASYNC_TASK)
        with as_module('initiator'):
            result = kernel.subsystem('emitter').emit_atomic(UNDER, Note(text='snap'))
        self.assertEqual(len(result.tasks), 1)
        self.assertEqual(result.delivered, ())
        await result.tasks[0].result_async(deadline_sanity(), QUANTUM)
        # Снимок момента эмита: кадр инициатора и кадр атомарной операции-эмитента, поверх — кадр «задача»
        # (постановка ядром) и кадр обработчика; форма обработчика читается по кадру «задача» под ним.
        self.assertEqual(observed['frames'][0], ('module_function', 'initiator', None))
        self.assertEqual(observed['frames'][1], ('atomic_operation', None, 'emitter.emit'))
        self.assertEqual(observed['frames'][-2][0], 'task')
        self.assertEqual(observed['frames'][-1], ('handler', 'alpha', UNDER))
        self.assertFalse(observed['sync_flag'])
        self.assertEqual(observed['payload'], (UNDER, 'initiator', 'snap'))
        self.assert_no_warnings(kernel)

    async def test_async_handler_spawned_from_under_the_lock_is_not_under_the_lock(self):
        """Задача обработчика получает копию контекста БЕЗ флагов замка: эмит из-под замка не делает
        асинхронный обработчик «атомарным» — иначе гейт З-10 запретил бы ему акты (найдено заходом 1.6)."""
        kernel = self.make_events_kernel()
        kernel.kernel_attach_event_loop_non_atomic()
        observed = {}

        async def on_under(payload):
            observed['atomic'] = in_atomic_operation()
            observed['sync'] = in_sync_handler()
            with as_module('alpha'):
                observed['pid'] = kernel.acts.kernel_get_act_atomic('sys.pid').run().value

        with as_module('alpha'):
            kernel.events.kernel_subscribe_atomic(UNDER, on_under, FORM_ASYNC_TASK)
        result = kernel.subsystem('emitter').emit_atomic(UNDER, Note(text='x'))
        await result.tasks[0].result_async(deadline_sanity(), QUANTUM)
        self.assertEqual((observed['atomic'], observed['sync']), (False, False))
        self.assertIsInstance(observed['pid'], int)
        self.assert_no_warnings(kernel)

    async def test_async_veto_and_substitution_are_ignored_with_notification(self):
        kernel = self.make_events_kernel()
        kernel.kernel_attach_event_loop_non_atomic()

        async def vetoing(payload):
            return HandlerResult.veto('поздно')

        async def substituting(payload):
            return HandlerResult.substitute(text='поздно')

        with as_module('late'):
            kernel.events.kernel_subscribe_atomic(FREE, vetoing, FORM_ASYNC_TASK)
        with as_module('later'):
            kernel.events.kernel_subscribe_atomic(FREE, substituting, FORM_ASYNC_TASK)
        result = kernel.events.kernel_emit_non_atomic(FREE, Note(text='x'))
        self.assertFalse(result.vetoed)
        self.assertEqual(result.payload.text, 'x')
        for task in result.tasks:
            await task.result_async(deadline_sanity(), QUANTUM)
        warned = self.notifications(kernel, code='events.async_result_ignored', severity='WARNING')
        self.assertEqual(sorted(('«late»' in str(n.payload), '«later»' in str(n.payload)) for n in warned),
                         [(False, True), (True, False)])
        self.assert_no_warnings(kernel, allowed=('events.async_result_ignored',))

    async def test_async_handler_error_is_notified_not_raised(self):
        kernel = self.make_events_kernel()
        kernel.kernel_attach_event_loop_non_atomic()

        async def failing(payload):
            raise ValueError('асинхронный обработчик упал')

        with as_module('fragile'):
            kernel.events.kernel_subscribe_atomic(FREE, failing, FORM_ASYNC_TASK)
        result = kernel.events.kernel_emit_non_atomic(FREE, Note())
        (task,) = result.tasks
        with self.assertRaises(ValueError):
            await task.result_async(deadline_sanity(), QUANTUM)
        errors = self.notifications(kernel, code='events.handler_failed', severity='ERROR')
        self.assertEqual(len(errors), 1)
        self.assertIn('fragile', str(errors[0].payload))
        self.assertIn(FREE, str(errors[0].payload))
        self.assert_no_warnings(kernel, allowed=('events.handler_failed',))

    async def test_anti_echo_applies_to_async_offspring(self):
        kernel = self.make_events_kernel()
        kernel.kernel_attach_event_loop_non_atomic()
        seen = []
        offspring = {}

        async def echoing(payload):
            seen.append(('echoing', payload.text))
            if payload.text == 'root':
                offspring['result'] = kernel.events.kernel_emit_non_atomic(FREE, Note(text='offspring'))

        async def other(payload):
            seen.append(('other', payload.text))

        with as_module('echo'):
            kernel.events.kernel_subscribe_atomic(FREE, echoing, FORM_ASYNC_TASK)
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(FREE, other, FORM_ASYNC_TASK)
        result = kernel.events.kernel_emit_non_atomic(FREE, Note(text='root'))
        for task in result.tasks:
            await task.result_async(deadline_sanity(), QUANTUM)
        for task in offspring['result'].tasks:
            await task.result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(sorted(seen), [('echoing', 'root'), ('other', 'offspring'), ('other', 'root')])
        self.assertEqual(offspring['result'].echoes, ('echo',))
        self.assert_no_warnings(kernel)

    async def test_sync_then_async_order_and_sync_stop_does_not_reach_async(self):
        kernel = self.make_events_kernel()
        kernel.kernel_attach_event_loop_non_atomic()
        seen = []

        def stopper(payload):
            seen.append('sync')
            return HandlerResult.stop()

        async def reactor(payload):
            seen.append('async')

        with as_module('alpha'):
            kernel.events.kernel_subscribe_atomic(FREE, stopper, FORM_SYNC)
        with as_module('beta'):
            kernel.events.kernel_subscribe_atomic(FREE, reactor, FORM_ASYNC_TASK)
        result = kernel.events.kernel_emit_non_atomic(FREE, Note())
        self.assertEqual(seen, ['sync'])                      # асинхронный ещё не начался — задача, не вызов
        await result.tasks[0].result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(seen, ['sync', 'async'])             # прерывание на асинхронных не действует
        self.assert_no_warnings(kernel)

    async def test_emit_from_foreign_thread_schedules_onto_attached_loop(self):
        """События актов рождаются в потоках: асинхронный обработчик уезжает задачей в выданный ядру цикл."""
        kernel = self.make_events_kernel()
        kernel.kernel_attach_event_loop_non_atomic()
        seen = []
        loop = asyncio.get_running_loop()

        async def reactor(payload):
            seen.append(asyncio.get_running_loop() is loop)

        with as_module('beta'):
            kernel.events.kernel_subscribe_atomic(FREE, reactor, FORM_ASYNC_TASK)
        handle = spawn_thread(lambda: kernel.events.kernel_emit_non_atomic(FREE, Note()), sanity=deadline_sanity(), name='act-thread')
        result = await handle.result_async(deadline_sanity(), QUANTUM)
        await result.tasks[0].result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(seen, [True])
        self.assert_no_warnings(kernel)


class AutoAttachTest(EventsAsyncContractCase):
    async def test_emit_from_coroutine_without_signal_attaches_and_warns(self):
        """Страховка встраивания (070 §2 шаг 7): сигнала не было, эмит из корутины работающего цикла —
        ядро прицепляется само и рождает WARNING; дальше всё как после сигнала."""
        kernel = self.make_events_kernel()
        seen = []

        async def reactor(payload):
            seen.append(payload.text)

        with as_module('beta'):
            kernel.events.kernel_subscribe_atomic(FREE, reactor, FORM_ASYNC_TASK)
        self.assertIsNone(kernel.event_loop)
        result = kernel.events.kernel_emit_non_atomic(FREE, Note(text='1'))
        self.assertIs(kernel.event_loop, asyncio.get_running_loop())
        self.assertEqual(kernel.events.pending_async_count(), 0)
        await result.tasks[0].result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(seen, ['1'])
        warned = self.notifications(kernel, code='kernel.loop_auto_attached', severity='WARNING')
        self.assertEqual(len(warned), 1)
        self.assertIn(FREE, str(warned[0].payload))
        self.assertEqual(kernel.kernel_attach_event_loop_non_atomic(), 0)      # сигнал после страховки — ноль
        self.assert_no_warnings(kernel, allowed=('kernel.loop_auto_attached',))


class PendingBeforeLoopTest(EventsContractCase):
    def test_tasks_queue_until_loop_attached_then_drain_in_order(self):
        """До цикла (загрузка модулей в главном потоке) асинхронные обработчики копятся; сигнал изнутри
        цикла стравливает очередь по порядку постановки."""
        kernel = self.make_events_kernel()
        seen = []

        async def reactor(payload):
            seen.append(payload.text)

        with as_module('beta'):
            kernel.events.kernel_subscribe_atomic(FREE, reactor, FORM_ASYNC_TASK)
        first = kernel.events.kernel_emit_non_atomic(FREE, Note(text='1'))
        second = kernel.events.kernel_emit_non_atomic(FREE, Note(text='2'))
        self.assertEqual(kernel.events.pending_async_count(), 2)
        self.assertEqual(seen, [])
        self.assertIsNone(kernel.event_loop)

        async def main():
            drained = kernel.kernel_attach_event_loop_non_atomic()
            self.assertEqual(drained, 2)
            self.assertIs(kernel.event_loop, asyncio.get_running_loop())
            await first.tasks[0].result_async(deadline_sanity(), QUANTUM)
            await second.tasks[0].result_async(deadline_sanity(), QUANTUM)
            self.assertEqual(seen, ['1', '2'])
            self.assertEqual(kernel.events.pending_async_count(), 0)
            third = kernel.events.kernel_emit_non_atomic(FREE, Note(text='3'))
            self.assertEqual(kernel.events.pending_async_count(), 0)
            await third.tasks[0].result_async(deadline_sanity(), QUANTUM)
            self.assertEqual(kernel.kernel_attach_event_loop_non_atomic(), 0)      # повтор с тем же циклом — ноль

        asyncio.run(main())
        self.assertEqual(seen, ['1', '2', '3'])
        self.assert_no_warnings(kernel)


class AttachOutsideLoopTest(EventsContractCase):
    def test_attach_requires_running_loop(self):
        kernel = self.make_events_kernel()
        with self.assertRaises(RuntimeError):
            kernel.kernel_attach_event_loop_non_atomic()
        self.assertIsNone(kernel.event_loop)


class TaskBoundaryEchoTest(EventsAsyncContractCase):
    """Анти-эхо — про текущее исполнение (арх 050 §3.1; навык `event-handlers` §7): кадры ниже кадра «задача» —
    происхождение задачи, не исполнение. Обработчик, поставивший задачу, событие из неё получает: так тело тула,
    запущенного обработчиком распознавателя, печатает вызов, и распознаватель его видит."""

    async def test_event_from_a_task_spawned_by_the_handler_reaches_it(self):
        from kernel.tasks import spawn_detached_kernel_task
        kernel = self.make_events_kernel()
        kernel.kernel_attach_event_loop_non_atomic()
        seen = []
        spawned = []

        async def from_task():
            return kernel.events.kernel_emit_non_atomic(FREE, Note(text='from_task'))

        def echoing(payload):
            seen.append(payload.text)
            if payload.text == 'root':
                spawned.append(spawn_detached_kernel_task(from_task, name='echo:offspring', loop=kernel.event_loop,
                                                          kernel=kernel))

        with as_module('echo'):
            kernel.events.kernel_subscribe_atomic(FREE, echoing, FORM_SYNC)
        kernel.events.kernel_emit_non_atomic(FREE, Note(text='root'))
        result = await spawned[0].result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(seen, ['root', 'from_task'])
        self.assertEqual(result.echoes, ())
        self.assert_no_warnings(kernel)

    async def test_echo_above_the_task_frame_still_holds(self):
        # Асинхронный обработчик — тоже задача, но его кадр выше кадра «задача»: своё порождение он не получает.
        kernel = self.make_events_kernel()
        kernel.kernel_attach_event_loop_non_atomic()
        seen = []
        offspring = {}

        async def echoing(payload):
            seen.append(payload.text)
            if payload.text == 'root':
                offspring['result'] = kernel.events.kernel_emit_non_atomic(FREE, Note(text='offspring'))

        with as_module('echo'):
            kernel.events.kernel_subscribe_atomic(FREE, echoing, FORM_ASYNC_TASK)
        result = kernel.events.kernel_emit_non_atomic(FREE, Note(text='root'))
        for task in result.tasks:
            await task.result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(seen, ['root'])
        self.assertEqual(offspring['result'].echoes, ('echo',))
