# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейт канона: обёртки потоков — единственная дверь в многопоточность (арх 006 §6а; навык §5.7; ТЗ §3 п.9).

Обёртки переносят `contextvars` (значение, выставленное до запуска, видно в потоке); `run_blocking` из
корутины не блокирует луп; результат ожидается по Правилу 3.
"""
import contextvars

from sync import debug as sync_debug
from sync.errors import WaitExhaustedError
from sync.signals import ManualResetEvent
from sync.threads import run_blocking, run_blocking_acquire, run_blocking_joined, run_in_pool, spawn_thread
from tests._support import world
from tests.contract.sync._support import (QUANTUM, SyncAsyncContractCase, SyncContractCase, deadline_sanity,
                                          wait_until)

#: Контекстная переменная теста — аналог кадра `ActionFrame`, который ядро кладёт в `contextvars`.
FRAME = contextvars.ContextVar('fmaos_test_frame', default=None)


class SpawnThreadTest(SyncContractCase):
    def test_spawned_thread_sees_context_set_before_start(self):
        """Значение `contextvars`, выставленное до запуска, видно в потоке (`copy_context`)."""
        token = FRAME.set('frame-of-caller')
        try:
            handle = spawn_thread(FRAME.get, sanity=deadline_sanity(), name='ctx')
            self.assertEqual(handle.result(deadline_sanity(), QUANTUM), 'frame-of-caller')
        finally:
            FRAME.reset(token)

    def test_thread_context_is_a_copy_not_shared(self):
        """Поток пишет в свою копию: изменение внутри потока не протекает наружу."""
        token = FRAME.set('outer')
        try:
            handle = spawn_thread(lambda: FRAME.set('inner'), sanity=deadline_sanity(), name='ctx-copy')
            handle.join(deadline_sanity(), QUANTUM)
            self.assertEqual(FRAME.get(), 'outer')
        finally:
            FRAME.reset(token)

    def test_result_is_waited_by_rule_3(self):
        """`result(sanity, quantum)`: поток ещё работает и `sanity` = «нет» — ошибка ожидания через квант."""
        release = ManualResetEvent(name='release')
        handle = spawn_thread(lambda: release.wait(deadline_sanity(), QUANTUM) or 42,
                              sanity=deadline_sanity(), name='slow')
        with self.assertRaises(WaitExhaustedError) as caught:
            handle.result(lambda: False, QUANTUM)
        self.assertIn('slow', str(caught.exception))
        release.set()
        self.assertEqual(handle.result(deadline_sanity(), QUANTUM), 42)
        with self.assertRaises(TypeError):
            handle.join()

    def test_exception_in_thread_is_re_raised_to_the_waiter(self):
        """Исключение тела потока не глотается: `result` поднимает его ожидающему."""
        def body():
            raise KeyError('from-thread')

        handle = spawn_thread(body, sanity=deadline_sanity(), name='failing')
        with self.assertRaises(KeyError):
            handle.result(deadline_sanity(), QUANTUM)

    def test_thread_is_registered_in_layer_diagnostics(self):
        """Поток виден в диагностике слоя по имени, пока живёт; после завершения — снят."""
        release = ManualResetEvent(name='release')
        handle = spawn_thread(lambda: release.wait(deadline_sanity(), QUANTUM),
                              sanity=deadline_sanity(), name='registered-thread')
        names = [entry['name'] for entry in sync_debug.threads_snapshot()]
        self.assertIn('registered-thread', names)
        release.set()
        handle.join(deadline_sanity(), QUANTUM)
        self.assertTrue(wait_until(lambda: 'registered-thread' not in
                                   [entry['name'] for entry in sync_debug.threads_snapshot()]))


class PoolTest(SyncContractCase):
    def test_run_in_pool_result_is_waited_by_rule_3(self):
        """`run_in_pool(fn)` — задача пула; результат ждётся `result(sanity, quantum)` по Правилу 3."""
        token = FRAME.set('pool-caller')
        try:
            task = run_in_pool(FRAME.get)
            self.assertEqual(task.result(deadline_sanity(), QUANTUM), 'pool-caller')
        finally:
            FRAME.reset(token)
        release = ManualResetEvent(name='release')
        task = run_in_pool(lambda: release.wait(deadline_sanity(), QUANTUM))
        with self.assertRaises(WaitExhaustedError):
            task.result(lambda: False, QUANTUM)
        release.set()
        task.result(deadline_sanity(), QUANTUM)


class RunBlockingTest(SyncAsyncContractCase):
    async def test_joined_step_keeps_borrowed_object_through_repeated_cancellation(self):
        import asyncio
        entered = ManualResetEvent(name='compressing')
        release = ManualResetEvent(name='finish-compression')

        def step():
            entered.set()
            release.wait(deadline_sanity(), QUANTUM)

        task = asyncio.create_task(run_blocking_joined(step, sanity=deadline_sanity()))
        try:
            async with asyncio.timeout(10):
                while not entered.is_set():
                    await asyncio.sleep(0)
            for _ in range(2):
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
        finally:
            release.set()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_run_blocking_does_not_block_the_loop(self):
        """`run_blocking(fn)` из корутины: луп живёт, пока `fn` блокируется в потоке."""
        import asyncio
        gate = ManualResetEvent(name='gate')
        started = ManualResetEvent(name='started')

        def blocking():
            started.set()
            gate.wait(deadline_sanity(), QUANTUM)
            return 'done'

        task = asyncio.ensure_future(run_blocking(blocking, sanity=deadline_sanity(), quantum=QUANTUM))
        stop_at = world.monotonic() + 20.0
        while not started.is_set():
            self.assertLess(world.monotonic(), stop_at)
            await asyncio.sleep(0)
        # Мы здесь, значит луп не заблокирован, пока fn стоит в потоке; отпускаем.
        gate.set()
        self.assertEqual(await task, 'done')

    async def test_run_blocking_carries_context_and_waits_by_rule_3(self):
        """Контекст едет в поток; ожидание результата — по Правилу 3 (`sanity` = «нет» → ошибка)."""
        token = FRAME.set('coroutine-frame')
        try:
            self.assertEqual(await run_blocking(FRAME.get, sanity=deadline_sanity(), quantum=QUANTUM),
                             'coroutine-frame')
        finally:
            FRAME.reset(token)
        release = ManualResetEvent(name='release')
        with self.assertRaises(WaitExhaustedError):
            await run_blocking(lambda: release.wait(deadline_sanity(), QUANTUM),
                               sanity=lambda: False, quantum=QUANTUM)
        release.set()
        with self.assertRaises(TypeError):
            await run_blocking(lambda: 1)

    async def test_run_blocking_under_contention_never_trips_the_floor_check(self):
        """Внутренний замок пула — микросекунды: столкновение `run_blocking` из корутины с воркером на нём —
        не блокирующее ожидание поточного примитива в лупе (найдено soak-тестом менеджера блоков, заход 1.6)."""
        import asyncio
        for _ in range(50):
            results = await asyncio.gather(*(run_blocking(len, b'x' * i, sanity=deadline_sanity(), quantum=QUANTUM)
                                             for i in range(16)))
            self.assertEqual(results, list(range(16)))

    async def test_pool_does_not_keep_result_or_arguments_after_the_call(self):
        """Исполненная задача пула не держит ни результат, ни аргументы: простаивающий поток пула и ручка после
        выдачи результата не продлевают жизнь объектов (найдено очисткой объектов пула воркеров, заход 1.11г)."""
        import gc
        import weakref

        class Box:
            pass

        argument = Box()
        watch_argument = weakref.ref(argument)
        result = await run_blocking(lambda box: Box(), argument, sanity=deadline_sanity(), quantum=QUANTUM)
        watch_result = weakref.ref(result)
        del argument, result
        gc.collect()
        self.assertIsNone(watch_result(), 'поток пула держит результат последней задачи')
        self.assertIsNone(watch_argument(), 'задача пула держит аргументы после исполнения')


class RunBlockingAcquireTest(SyncAsyncContractCase):
    """Получение ресурса в потоке пула (открыть файл) не теряет ресурс, когда ожидание прервано: поток всё равно его
    получит, и ожидающий отдаёт его `release`, а затем поднимает своё прерывание (ТЗ 1.15ж: утечка временного файла
    свопа при отмене достройки тела по дедлайну, найдена прогоном пакета 4.11)."""

    def _gated(self):
        gate = ManualResetEvent(name='gate')
        started = ManualResetEvent(name='started')
        resource = object()

        def acquire():
            started.set()
            gate.wait(deadline_sanity(), QUANTUM)
            return resource
        return gate, started, resource, acquire

    async def _until(self, event):
        import asyncio
        stop_at = world.monotonic() + 20.0
        while not event.is_set():
            self.assertLess(world.monotonic(), stop_at)
            await asyncio.sleep(0)

    async def test_resource_is_returned_and_not_released_on_the_normal_path(self):
        released = []
        resource = object()
        got = await run_blocking_acquire(lambda: resource, release=released.append, sanity=deadline_sanity(),
                                         release_sanity=deadline_sanity(), quantum=QUANTUM)
        self.assertIs(got, resource)
        self.assertEqual(released, [])

    async def test_cancelled_wait_releases_the_resource_the_thread_still_gets(self):
        import asyncio
        gate, started, resource, acquire = self._gated()
        released = []
        task = asyncio.ensure_future(run_blocking_acquire(acquire, release=released.append, sanity=deadline_sanity(),
                                                          release_sanity=deadline_sanity(), quantum=QUANTUM))
        await self._until(started)
        task.cancel()
        await asyncio.sleep(0)
        gate.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(released, [resource], 'ресурс, полученный потоком после отмены, отдан release')

    async def test_exhausted_sanity_releases_the_resource_too(self):
        gate, started, resource, acquire = self._gated()
        released = []
        alive = [True]

        def sanity():
            if started.is_set():
                gate.set()                     # поток получит ресурс уже после того, как ожидание сдалось
                return False
            return True
        with self.assertRaises(WaitExhaustedError):
            await run_blocking_acquire(acquire, release=released.append, sanity=sanity,
                                       release_sanity=lambda: alive[0], quantum=QUANTUM)
        self.assertEqual(released, [resource])

    async def test_failed_acquire_releases_nothing_and_raises_its_own_error(self):
        def acquire():
            raise OSError('нет файла')
        released = []
        with self.assertRaises(OSError):
            await run_blocking_acquire(acquire, release=released.append, sanity=deadline_sanity(),
                                       release_sanity=deadline_sanity(), quantum=QUANTUM)
        self.assertEqual(released, [])
