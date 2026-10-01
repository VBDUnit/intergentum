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
from sync.tasks import TaskHandle
from tests.contract.kernel.data_units._support import (THRESHOLD, UnitsAsyncContractCase, UnitsContractCase,
                                                       as_module)
from tests.contract.sync._support import QUANTUM, deadline_sanity

CODE = 'kernel.loop_auto_attached'


class _Poster(KernelSubsystem):
    """Подсистема-оснастка: ставит задачу из-под `KernelLock`."""

    @atomic_operation('poster.spawn')
    def spawn_atomic(self, fn, loop):
        with frame_scope(ActionFrame(kind='module_function', module='poster')):
            return spawn_detached_kernel_task(fn, name='poster', loop=loop)


async def noop_body(**kwargs):
    return None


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

    async def test_tool_execution_without_signal_warns_through_the_same_door(self):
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
