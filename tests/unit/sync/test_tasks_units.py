# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Unit-тесты обёртки задач `sync/tasks.py`: результат, ошибка, контекст, постановка из чужого потока, без цикла."""
import asyncio
import contextvars

from sync.tasks import TaskHandle, schedule_task, spawn_task
from sync.threads import spawn_thread
from tests.contract.sync._support import QUANTUM, SyncAsyncContractCase, SyncContractCase, deadline_sanity

_var = contextvars.ContextVar('unit_tasks_var', default='none')


class TasksAsyncTest(SyncAsyncContractCase):
    async def test_result_error_and_context_copy(self):
        async def body(x):
            return (x, _var.get())

        _var.set('outer')
        handle = spawn_task(body, 7, name='unit-body')
        self.assertIsNotNone(handle.task)
        self.assertEqual(await handle.result_async(deadline_sanity(), QUANTUM), (7, 'outer'))
        self.assertTrue(handle.is_done())

        async def failing():
            raise KeyError('boom')

        seen = []
        handle = spawn_task(failing, name='unit-failing', on_done=lambda h: seen.append(type(h.error).__name__))
        with self.assertRaises(KeyError):
            await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(seen, ['KeyError'])
        self.assertIn('unit-failing', repr(handle.debug_snapshot()))

    async def test_schedule_from_foreign_thread_and_type_gates(self):
        loop = asyncio.get_running_loop()

        async def body():
            return asyncio.get_running_loop() is loop

        handle = TaskHandle('from-thread')
        context = contextvars.copy_context()
        thread = spawn_thread(lambda: schedule_task(handle, body, (), loop, context), sanity=deadline_sanity(), name='scheduler')
        self.assertIsNone(await thread.result_async(deadline_sanity(), QUANTUM))   # из чужого потока задача появится позже
        self.assertTrue(await handle.result_async(deadline_sanity(), QUANTUM))
        with self.assertRaises(TypeError):
            schedule_task('not a handle', body, (), loop, context)
        with self.assertRaises(TypeError):
            schedule_task(TaskHandle('x'), body, (), loop, 'not a context')
        bad = TaskHandle('not-coroutine')
        with self.assertRaises(TypeError):
            schedule_task(bad, lambda: 5, (), loop, context)
        with self.assertRaises(TypeError):
            TaskHandle('')
        with self.assertRaises(TypeError):
            TaskHandle('x', on_done='nope')


class TasksSyncTest(SyncContractCase):
    def test_spawn_without_loop_is_an_error(self):
        async def body():
            return 1
        with self.assertRaises(RuntimeError):
            spawn_task(body, name='no-loop')
