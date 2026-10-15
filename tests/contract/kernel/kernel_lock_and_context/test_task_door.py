# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Одна дверь для задач ядра: постановка «сейчас или по сигналу» и автоприцеп цикла (ревизия 1.1–1.10, этап 4,
F-06; навык `kernel` §3, §12; арх 070 §2 шаг 7).

До сигнала «цикл запущен» задача, поставленная через дверь, не создаётся — лежит в очереди отложенных ядра;
по сигналу все отложенные ставятся в порядке постановки. Эмит, операция блока и запуск тула из корутины
работающего цикла без сигнала — одно и то же оповещение `kernel.loop_auto_attached` из одного места.
"""
import asyncio

from kernel.action_context import ActionFrame, action_context_snapshot, frame_scope
from kernel.atomic import detached_context, in_atomic_operation
from kernel.entities.activity import ToolLaunchParams
from kernel.lock import atomic_operation
from kernel.subsystem import KernelSubsystem
from kernel.tasks import schedule_or_defer_kernel_task, spawn_detached_kernel_task
from kernel.tools import ToolArgument
from sync.atomic import Atomic
from sync.signals import ManualResetEvent
from sync.tasks import TaskHandle
from sync.threads import spawn_thread
from tests.contract.kernel.data_units._support import (THRESHOLD, UnitsAsyncContractCase, UnitsContractCase,
                                                       as_module)
from tests.contract.kernel.tools_manager._support import noop_body
from tests.contract.sync._support import QUANTUM, deadline_sanity

CODE = 'kernel.loop_auto_attached'
RACERS = 16
PER_RACER = 64


class _Poster(KernelSubsystem):
    """Подсистема-оснастка: ставит задачу из-под `KernelLock`."""

    @atomic_operation('poster.spawn')
    def spawn_atomic(self, fn, loop):
        with frame_scope(ActionFrame(kind='module_function', module='poster')):
            return spawn_detached_kernel_task(fn, name='poster', loop=loop)


class DeferralTest(UnitsContractCase):
    def test_tasks_wait_for_the_signal_and_drain_in_order_with_the_same_handles(self):
        kernel = self.make_units_kernel()
        seen = []

        async def job(index):
            seen.append(index)

        handles = []
        for index in range(3):
            handle = TaskHandle(f'deferred-{index}')
            returned = schedule_or_defer_kernel_task(kernel, handle, job, (index,), context=detached_context(),
                                                     reason='тест двери')
            self.assertIs(returned, handle)
            handles.append(handle)
        self.assertEqual(kernel.deferred_tasks_count(), 3)
        self.assertEqual(seen, [])
        self.assertIsNone(kernel.event_loop)
        self.assertEqual(self.notifications(kernel, code=CODE), ())

        async def main():
            self.assertEqual(kernel.kernel_attach_event_loop_non_atomic(), 3)
            for handle in handles:
                await handle.result_async(deadline_sanity(), QUANTUM)
            self.assertEqual(seen, [0, 1, 2])
            self.assertEqual(kernel.deferred_tasks_count(), 0)
            self.assertEqual(kernel.kernel_attach_event_loop_non_atomic(), 0)

        asyncio.run(main())


class AutoAttachTest(UnitsAsyncContractCase):
    def _warnings(self, kernel):
        return self.notifications(kernel, code=CODE, severity='WARNING')

    async def test_door_attaches_once_and_warns_once(self):
        kernel = self.make_units_kernel(attach=False)
        self.assertIsNone(kernel.event_loop)
        first = schedule_or_defer_kernel_task(kernel, TaskHandle('first'), noop_body, (), context=detached_context(),
                                              reason='первой задаче')
        self.assertIs(kernel.event_loop, asyncio.get_running_loop())
        second = schedule_or_defer_kernel_task(kernel, TaskHandle('second'), noop_body, (), context=detached_context(),
                                               reason='второй задаче')
        await first.result_async(deadline_sanity(), QUANTUM)
        await second.result_async(deadline_sanity(), QUANTUM)
        warned = self._warnings(kernel)
        self.assertEqual(len(warned), 1)
        self.assertIn('первой задаче', str(warned[0].payload))
        self.assertEqual(warned[0].source, 'kernel')

    async def test_block_operation_without_signal_warns_through_the_same_door(self):
        kernel = self.make_units_kernel(attach=False)
        kernel.blocks.kernel_create_block_from_bytes_atomic(bytes(THRESHOLD + 1))
        self.assertIs(kernel.event_loop, asyncio.get_running_loop())
        kernel.blocks.kernel_create_block_from_bytes_atomic(bytes(THRESHOLD + 1))
        warned = self._warnings(kernel)
        self.assertEqual(len(warned), 1)
        self.assertIn('блока', str(warned[0].payload))
        self.assertEqual(warned[0].source, 'kernel')

    async def test_room_waiter_attaches_first_and_later_tool_executions_add_no_warning(self):
        """Первая задача ядра в комнате без сигнала — ждун комнаты: он и прицепляет цикл с одним предупреждением;
        исполнения тулов идут той же дверью под уже прицепленным циклом и второго предупреждения не дают."""
        kernel = self.make_units_kernel(attach=False, kernel_language='en')
        with as_module('tester'):
            kernel.tools.kernel_register_tool_atomic('probe', noop_body, {'ru': 'тул', 'en': 'tool'},
                                                     (ToolArgument('x', 'text', {'ru': 'х', 'en': 'x'},
                                                                   optional=True),), default_timeout=0)
        # Первое исполнение, которое регистрирует менеджер тулов, — ждун комнаты (у комнаты от двери тула нет).
        room_id, root = self.room(kernel)
        self.assertIs(kernel.event_loop, asyncio.get_running_loop())
        with as_module('tester'):
            kernel.activities.kernel_create_tool_activity_atomic(root, ToolLaunchParams('probe', ()))
            kernel.activities.kernel_create_tool_activity_atomic(root, ToolLaunchParams('probe', ()))
        warned = self._warnings(kernel)
        self.assertEqual(len(warned), 1)
        self.assertIn('tool-less room', str(warned[0].payload))
        self.assertEqual(warned[0].source, 'kernel')


class DetachedTaskTest(UnitsAsyncContractCase):
    async def test_task_spawned_from_under_the_lock_is_detached_but_keeps_the_frames(self):
        kernel = self.make_units_kernel()
        poster = _Poster(kernel, 'poster')
        observed = {}

        async def body():
            observed['atomic'] = in_atomic_operation()
            observed['modules'] = tuple(frame.module for frame in action_context_snapshot() if frame.module)
            observed['kinds'] = tuple(frame.kind for frame in action_context_snapshot())

        handle = poster.spawn_atomic(body, asyncio.get_running_loop())
        await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertFalse(observed['atomic'])
        self.assertIn('poster', observed['modules'])
        self.assertEqual(observed['kinds'][-1], 'task')


class SignalRaceTest(UnitsContractCase):
    """Второе ревью, R-01: проверка «цикл есть?» и постановка в очередь отложенных — одно неделимое действие
    против сигнала «цикл запущен»; задача, поставленная из потока во время сигнала, не теряется никогда."""

    def test_try_defer_task_is_the_public_door_of_deferral(self):
        kernel = self.make_units_kernel(attach=False)
        seen = []

        async def job():
            seen.append(1)

        handle = TaskHandle('deferred')
        self.assertEqual(kernel.try_defer_task(handle, job, (), detached_context()), (True, None))
        self.assertEqual(kernel.deferred_tasks_count(), 1)

        async def main():
            loop = asyncio.get_running_loop()
            self.assertEqual(kernel.kernel_attach_event_loop_non_atomic(), 1)
            await handle.result_async(deadline_sanity(), QUANTUM)
            self.assertEqual(seen, [1])
            deferred, known = kernel.try_defer_task(TaskHandle('late'), job, (), detached_context())
            self.assertFalse(deferred, 'цикл известен — ставит вызывающий, очередь не растёт')
            self.assertIs(known, loop)
            self.assertEqual(kernel.deferred_tasks_count(), 0)

        asyncio.run(main())

    def test_no_task_is_lost_when_threads_race_the_signal(self):
        kernel = self.make_units_kernel(attach=False)
        ran = Atomic(0)
        posted = Atomic(0)
        gate = ManualResetEvent(name='racers-gate')

        async def job():
            ran.increment()

        def racer():
            gate.wait(deadline_sanity(), QUANTUM)
            for _ in range(PER_RACER):
                schedule_or_defer_kernel_task(kernel, TaskHandle('racer'), job, (), context=detached_context(),
                                              reason='гонке с сигналом')
                posted.increment()

        total = RACERS * PER_RACER

        async def main():
            racers = [spawn_thread(racer, sanity=deadline_sanity(), name=f'racer-{index}') for index in range(RACERS)]
            gate.set()
            sanity = deadline_sanity()
            while posted.get() < total // 4 and sanity():
                await asyncio.sleep(0)
            kernel.kernel_attach_event_loop_non_atomic()
            for handle in racers:
                await handle.result_async(deadline_sanity(), QUANTUM)
            sanity = deadline_sanity()
            while ran.get() < total and sanity():
                await asyncio.sleep(QUANTUM)

        asyncio.run(main())
        self.assertEqual(kernel.deferred_tasks_count(), 0, 'после сигнала в очереди отложенных пусто')
        self.assertEqual(ran.get(), total, 'каждая поставленная задача исполнена')


class FailureReportTest(UnitsAsyncContractCase):
    """ТЗ 1.15е-0 §1: упавшая фоновая задача ядра без своего обработчика не молчит — с захода 1.16 это доклад воронки
    `internal_kernel_error` (оповещение `errors.reported`) из единственной двери постановки; отмена — штатный финал; место со своим докладом (`handles_failure`) не
    дублируется; `on_done`, который ошибку не разбирает, доклада не отменяет."""

    CODE = 'errors.reported'
    #: Ядро — критический виновник всегда, умолчание для него — остановка; тесту нужен доклад, а не остановка.
    POLICIES = {'kinds': {'internal_kernel_error': {'critical': 'log'}}}

    def make_units_kernel(self, **overrides):
        overrides.setdefault('error_policies', self.POLICIES)
        return super().make_units_kernel(**overrides)

    def _errors(self, kernel):
        return tuple(n for n in self.notifications(kernel, code=self.CODE, severity='ERROR')
                     if n.payload['kind'] == 'internal_kernel_error')

    async def _boom(self):
        raise RuntimeError('задача упала нарочно 0905')

    async def test_a_failing_task_without_a_handler_is_reported_once_with_its_name(self):
        kernel = self.make_units_kernel()
        handle = schedule_or_defer_kernel_task(kernel, TaskHandle('probe.boom'), self._boom, (),
                                               context=detached_context(), reason='тесте доклада')
        with self.assertRaises(RuntimeError):
            await handle.result_async(deadline_sanity(), QUANTUM)
        errors = self._errors(kernel)
        self.assertEqual(len(errors), 1)
        text = errors[0].payload['text']
        self.assertIn('probe.boom', text)
        self.assertIn('RuntimeError', text)
        self.assertIn('0905', text)
        self.assertEqual(errors[0].source, 'kernel')

    async def test_on_done_that_ignores_the_error_does_not_silence_the_report(self):
        kernel = self.make_units_kernel()
        seen = []
        handle = TaskHandle('probe.ignoring', on_done=lambda h: seen.append(h.name))
        schedule_or_defer_kernel_task(kernel, handle, self._boom, (), context=detached_context(), reason='тесте')
        with self.assertRaises(RuntimeError):
            await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(seen, ['probe.ignoring'], 'свой on_done отработал')
        self.assertEqual(len(self._errors(kernel)), 1, 'а доклад ядра всё равно есть')

    async def test_a_handle_that_handles_failure_itself_is_not_reported_twice(self):
        kernel = self.make_units_kernel()
        own = []
        handle = TaskHandle('probe.handled', on_done=lambda h: own.append(h.error), handles_failure=True)
        self.assertTrue(handle.handles_failure)
        schedule_or_defer_kernel_task(kernel, handle, self._boom, (), context=detached_context(), reason='тесте')
        with self.assertRaises(RuntimeError):
            await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertIsInstance(own[0], RuntimeError)
        self.assertEqual(self._errors(kernel), ())

    async def test_cancellation_is_a_normal_finish_not_a_failure(self):
        kernel = self.make_units_kernel()
        started = asyncio.Event()

        async def forever():
            started.set()
            await asyncio.sleep(3600)

        handle = schedule_or_defer_kernel_task(kernel, TaskHandle('probe.forever'), forever, (),
                                               context=detached_context(), reason='тесте отмены')
        await started.wait()
        handle.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(self._errors(kernel), ())

    async def test_detached_spawn_with_the_kernel_reports_the_same_way(self):
        kernel = self.make_units_kernel()
        handle = spawn_detached_kernel_task(self._boom, name='probe.detached', loop=asyncio.get_running_loop(),
                                            kernel=kernel)
        with self.assertRaises(RuntimeError):
            await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(len(self._errors(kernel)), 1)
        self.assertIn('probe.detached', self._errors(kernel)[0].payload['text'])

    async def test_success_and_a_task_after_shutdown_are_silent(self):
        kernel = self.make_units_kernel()
        handle = schedule_or_defer_kernel_task(kernel, TaskHandle('probe.ok'), noop_body, (),
                                               context=detached_context(), reason='тесте')
        await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(self._errors(kernel), ())
