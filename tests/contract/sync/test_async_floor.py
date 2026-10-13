# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты канона асинхронного этажа: те же сигнатуры ожидания, Правило 3 (арх 006 §2–§3; навык §5.3)."""
import asyncio

from sync.async_floor import (AsyncAutoResetEvent, AsyncLock, AsyncManualResetEvent, AsyncMonitor, AsyncQueue,
                              AsyncReadWriteLock, AsyncRLock, AsyncSemaphore)
from sync.base import _AsyncWaiters
from sync.errors import DeadlockCycleError, LockUpgradeError, SemaphoreOverflowError, WaitExhaustedError
from tests.contract.sync._support import QUANTUM, SyncAsyncContractCase, SyncContractCase, deadline_sanity

#: Число ожидающих задач в тестах «будит ровно одну из N».
N_WAITERS = 5


class AsyncRule3Test(SyncAsyncContractCase):
    async def test_acquire_without_sanity_is_a_type_error(self):
        """`await acquire()` без `sanity` — `TypeError` у каждого ожидающего примитива этажа."""
        cases = (
            AsyncLock(name='l').acquire, AsyncRLock(name='r').acquire, AsyncMonitor(name='m').acquire,
            AsyncSemaphore(1, name='s').acquire, AsyncManualResetEvent(name='mre').wait,
            AsyncAutoResetEvent(name='are').wait, AsyncReadWriteLock(name='rw').acquire_read,
            AsyncReadWriteLock(name='rw').acquire_write, AsyncQueue(name='q').dequeue,
        )
        for method in cases:
            with self.subTest(method=method.__qualname__):
                with self.assertRaises(TypeError):
                    await method()

    async def test_sanity_no_gives_a_diagnosed_error_within_a_quantum(self):
        """Замок занят другой задачей, `sanity` = «нет» — ошибка не позже одного кванта, с держателем."""
        lock = AsyncLock(name='async-lock')
        release = AsyncManualResetEvent(name='release')

        async def holder():
            await lock.acquire(deadline_sanity(), QUANTUM)
            await release.wait(deadline_sanity(), QUANTUM)
            lock.release()

        task = asyncio.ensure_future(holder())
        while not lock.is_held():
            await asyncio.sleep(0)
        with self.assertRaises(WaitExhaustedError) as caught:
            await lock.acquire(lambda: False, QUANTUM)
        self.assertEqual(caught.exception.quanta, 1)
        self.assertIn('async-lock', str(caught.exception))
        release.set()
        await task

    async def test_try_acquire_is_instant(self):
        """`try_acquire()` без ожидания — есть у всех."""
        lock = AsyncLock(name='l')
        self.assertTrue(lock.try_acquire())
        self.assertFalse(lock.try_acquire())
        lock.release()


class AsyncSignalsTest(SyncAsyncContractCase):
    async def test_notify_skips_a_cancelled_waiter_that_has_not_left_the_queue_yet(self):
        """Ждун отменён (задача гаснет при остановке), но из очереди ещё не вычеркнут — `notify` его пропускает, а не
        падает на чтении отменённого обещания (найдено остановкой ядра из cleanup теста, 1.15д)."""
        waiters = _AsyncWaiters()
        task = asyncio.ensure_future(waiters.wait(1.0))
        await asyncio.sleep(0)
        self.assertEqual(len(waiters), 1)
        task.cancel()
        self.assertEqual(waiters.notify(1), 0, 'сигнал отменённому не достаётся')
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(len(waiters), 0)

    async def _waiters(self, wait):
        passed = []
        tasks = []
        for index in range(N_WAITERS):
            async def body(index=index):
                await wait(deadline_sanity(), QUANTUM)
                passed.append(index)
            tasks.append(asyncio.ensure_future(body()))
        for _ in range(N_WAITERS):
            await asyncio.sleep(0)
        return passed, tasks

    async def test_auto_reset_wakes_exactly_one(self):
        """`AsyncAutoResetEvent.set` будит ровно одну задачу из N."""
        event = AsyncAutoResetEvent(name='auto')
        passed, tasks = await self._waiters(event.wait)
        event.set()
        for _ in range(N_WAITERS):
            await asyncio.sleep(0)
        self.assertEqual(len(passed), 1)
        for _ in range(N_WAITERS - 1):
            event.set()
        await asyncio.gather(*tasks)
        self.assertEqual(len(passed), N_WAITERS)

    async def test_manual_reset_wakes_all(self):
        """`AsyncManualResetEvent.set` будит всех."""
        event = AsyncManualResetEvent(name='manual')
        passed, tasks = await self._waiters(event.wait)
        event.set()
        await asyncio.gather(*tasks)
        self.assertEqual(len(passed), N_WAITERS)

    async def test_semaphore_is_bounded(self):
        """`AsyncSemaphore.release` сверх счётчика — исключение."""
        semaphore = AsyncSemaphore(1, name='s')
        with self.assertRaises(SemaphoreOverflowError):
            semaphore.release()


class LatePulseTest(SyncAsyncContractCase):
    """ТЗ 1.15 §3 п.14 (отчёт 1.15а, вопрос 5): сигнал между квантами не теряется.

    Ждун ждёт квантами: на квант — обещание в очереди ждущих с таймером. Зазор: таймер истёк (обещание исполнено
    «нет»), а задача ещё не возобновилась и не положила новое. Сигнал в этот зазор обязан дойти: ждун просыпается с
    «да». Порядок в тесте детерминирован порядком таймеров цикла: таймер кванта ждуна поставлен раньше таймера
    сигнала, оба истекают в одном проходе цикла, ждун возобновляется только проходом позже."""

    async def test_pulse_after_the_quantum_expired_but_before_the_waiter_resumed_is_not_lost(self):
        waiters = _AsyncWaiters()
        loop = asyncio.get_running_loop()
        task = asyncio.ensure_future(waiters.wait(0.0))             # квант нулевой: таймер истекает следующим проходом
        await asyncio.sleep(0)                                      # ждун положил обещание и поставил таймер
        self.assertEqual(len(waiters), 1)
        loop.call_later(0.0, waiters.notify_all)                    # таймер сигнала — после таймера кванта
        self.assertTrue(await task, 'сигнал в зазор между квантами засчитан')

    async def test_pulse_wakes_exactly_one_even_when_the_first_waiter_is_in_the_gap(self):
        waiters = _AsyncWaiters()
        loop = asyncio.get_running_loop()
        first = asyncio.ensure_future(waiters.wait(0.0))        # оба ждуна стартуют одним проходом, в этом порядке:
        second = asyncio.ensure_future(waiters.wait(1.0))       # первый — в очереди первым, его таймер — раньше
        await asyncio.sleep(0)
        self.assertEqual(len(waiters), 2)
        woken = []
        loop.call_later(0.0, lambda: woken.append(waiters.notify(1)))
        self.assertTrue(await first, 'первый в очереди — в зазоре, сигнал его')
        self.assertEqual(woken, [1])
        self.assertFalse(second.done(), 'второй не разбужен: `pulse` — ровно одному')
        waiters.notify_all()
        self.assertTrue(await second)


class AsyncMonitorTest(SyncAsyncContractCase):
    async def test_pulse_wakes_one_and_pulse_all_wakes_all(self):
        """`pulse` — одну задачу, `pulse_all` — все; `wait` возвращает замок ждавшему."""
        monitor = AsyncMonitor(name='m')
        passed = []
        tasks = []
        for index in range(N_WAITERS):
            async def body(index=index):
                await monitor.acquire(deadline_sanity(), QUANTUM)
                await monitor.wait(deadline_sanity(), QUANTUM)
                self.assertTrue(monitor.is_held_by_current_task())
                monitor.release()
                passed.append(index)
            tasks.append(asyncio.ensure_future(body()))
        while monitor.debug_snapshot()['waiting'] < N_WAITERS:
            await asyncio.sleep(0)
        await monitor.acquire(deadline_sanity(), QUANTUM)
        monitor.pulse()
        monitor.release()
        for _ in range(N_WAITERS * 2):
            await asyncio.sleep(0)
        self.assertEqual(len(passed), 1)
        await monitor.acquire(deadline_sanity(), QUANTUM)
        monitor.pulse_all()
        monitor.release()
        await asyncio.gather(*tasks)
        self.assertEqual(len(passed), N_WAITERS)

    async def test_wait_follows_rule_3_and_requires_the_lock(self):
        """`wait` без пульса и с `sanity` = «нет» — ошибка через квант; без замка — ошибка сразу."""
        monitor = AsyncMonitor(name='m')
        with self.assertRaises(RuntimeError):
            await monitor.wait(deadline_sanity(), QUANTUM)
        await monitor.acquire(deadline_sanity(), QUANTUM)
        await monitor.acquire(deadline_sanity(), QUANTUM)
        with self.assertRaises(WaitExhaustedError):
            await monitor.wait(lambda: False, QUANTUM)
        self.assertEqual(monitor.debug_snapshot()['depth'], 2)
        monitor.release()
        monitor.release()


class AsyncReadWriteLockTest(SyncAsyncContractCase):
    async def test_writer_preference_and_no_upgrade(self):
        """Писатель ждёт читателей; новые читатели ждут писателя; upgrade — ошибка; реентерабельность."""
        lock = AsyncReadWriteLock(name='rw')
        release_reader = AsyncManualResetEvent(name='release-reader')

        async def reader():
            await lock.acquire_read(deadline_sanity(), QUANTUM)
            await lock.acquire_read(lambda: False, QUANTUM)          # повторный вход — без ожидания
            with self.assertRaises(LockUpgradeError):
                await lock.acquire_write(deadline_sanity(), QUANTUM)
            with self.assertRaises(LockUpgradeError):
                lock.try_acquire_write()
            await release_reader.wait(deadline_sanity(), QUANTUM)
            lock.release_read()
            lock.release_read()

        reader_task = asyncio.ensure_future(reader())
        while lock.debug_snapshot()['readers'] < 1:
            await asyncio.sleep(0)
        self.assertFalse(lock.try_acquire_write(), 'писатель ждёт активного читателя')
        writer_in = []

        async def writer():
            await lock.acquire_write(deadline_sanity(), QUANTUM)
            writer_in.append(True)
            lock.release_write()

        writer_task = asyncio.ensure_future(writer())
        while lock.debug_snapshot()['writers_waiting'] < 1:
            await asyncio.sleep(0)
        self.assertFalse(lock.try_acquire_read(), 'новый читатель (другая задача) ждёт ожидающего писателя')
        release_reader.set()
        await reader_task
        await writer_task
        self.assertEqual(writer_in, [True])
        await lock.acquire_write(deadline_sanity(), QUANTUM)
        await lock.acquire_write(lambda: False, QUANTUM)
        await lock.acquire_read(lambda: False, QUANTUM)              # писатель читает — он и так один
        lock.release_read()
        lock.release_write()
        lock.release_write()


class AsyncQueueTest(SyncAsyncContractCase):
    async def test_dequeue_waits_by_rule_3(self):
        """`dequeue(sanity, quantum)` — ожидание элемента по Правилу 3; `enqueue` не блокирует."""
        queue = AsyncQueue(name='q')
        with self.assertRaises(WaitExhaustedError):
            await queue.dequeue(lambda: False, QUANTUM)
        queue.enqueue('a')
        self.assertEqual(await queue.dequeue(deadline_sanity(), QUANTUM), 'a')
        self.assertEqual(queue.try_dequeue(), (False, None))


class AsyncWaitGraphTest(SyncAsyncContractCase):
    async def test_cycle_of_two_tasks_is_detected_for_both_sides(self):
        """Ревизия A.3: задача A держит L1 и ждёт L2, задача B — наоборот; обе получают ошибку с циклом."""
        first = AsyncLock(name='task-lock-one')
        second = AsyncLock(name='task-lock-two')
        holding_first = AsyncManualResetEvent(name='holding-first')
        holding_second = AsyncManualResetEvent(name='holding-second')

        async def body(mine, theirs, i_hold, they_hold):
            await mine.acquire(deadline_sanity(), QUANTUM)
            i_hold.set()
            await they_hold.wait(deadline_sanity(), QUANTUM)
            try:
                await theirs.acquire(deadline_sanity(), QUANTUM)
                theirs.release()
            finally:
                mine.release()

        a = asyncio.ensure_future(body(first, second, holding_first, holding_second))
        b = asyncio.ensure_future(body(second, first, holding_second, holding_first))
        results = await asyncio.gather(a, b, return_exceptions=True)
        for outcome in results:
            self.assertIsInstance(outcome, DeadlockCycleError)
            self.assertIn('task-lock-one', str(outcome))
            self.assertIn('task-lock-two', str(outcome))
        self.assertFalse(first.is_held())
        self.assertFalse(second.is_held())


#: Квант нарочно огромный: проснуться вовремя можно только по побудке, не по опросу.
HUGE_QUANTUM = 30.0


class SetFromThreadTest(SyncAsyncContractCase):
    """Переход «поток → цикл» — примитив слоя, не копия `call_soon_threadsafe` у каждого пользователя
    (второе ревью, R-04; арх 006 §3 железное правило этажей)."""

    async def test_set_from_thread_wakes_a_waiting_coroutine(self):
        from sync.threads import spawn_thread
        loop = asyncio.get_running_loop()
        for factory in (AsyncManualResetEvent, AsyncAutoResetEvent):
            with self.subTest(kind=factory.__name__):
                event = factory(name='from-thread')
                waiter = asyncio.ensure_future(event.wait(deadline_sanity(), HUGE_QUANTUM))
                await asyncio.sleep(0)
                self.assertFalse(waiter.done())
                setter = spawn_thread(lambda: event.set_from_thread(loop), sanity=deadline_sanity(), name='setter')
                await asyncio.wait_for(waiter, 5.0)
                self.assertTrue(await setter.result_async(deadline_sanity(), QUANTUM), 'цикл жив — побудка доставлена')

    async def test_set_from_thread_inside_the_loop_sets_at_once(self):
        event = AsyncManualResetEvent(name='in-loop')
        self.assertTrue(event.set_from_thread(asyncio.get_running_loop()))
        self.assertTrue(event.is_set())

    async def test_manual_reset_try_wait_for_is_one_attempt(self):
        event = AsyncManualResetEvent(name='attempt')
        self.assertFalse(await event.try_wait_for(QUANTUM))
        event.set()
        self.assertTrue(await event.try_wait_for(0))
        with self.assertRaises(ValueError):
            await event.try_wait_for(-1)

    async def test_task_handle_cancel_works_from_any_thread(self):
        from sync.tasks import TaskHandle, spawn_task
        from sync.threads import spawn_thread
        self.assertIsNone(TaskHandle('unscheduled').cancel(), 'задачи ещё нет — отменять нечего, без ошибки')
        gate = AsyncManualResetEvent(name='never')

        async def body():
            await gate.wait(deadline_sanity(), HUGE_QUANTUM)
        handle = spawn_task(body, name='cancel-me')
        await asyncio.sleep(0)
        handle.cancel()                                          # из потока цикла; исход — по задаче
        with self.assertRaises(asyncio.CancelledError):
            await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertIsNone(handle.cancel(), 'завершённая — ничего не делать')
        second = spawn_task(body, name='cancel-me-from-thread')
        await asyncio.sleep(0)
        canceller = spawn_thread(second.cancel, sanity=deadline_sanity(), name='canceller')
        with self.assertRaises(asyncio.CancelledError):
            await second.result_async(deadline_sanity(), QUANTUM)
        self.assertIsNone(await canceller.result_async(deadline_sanity(), QUANTUM), 'исход — по задаче, не по возврату')


class SetFromThreadClosedLoopTest(SyncContractCase):
    def test_set_from_thread_into_a_closed_loop_reports_false(self):
        loop = asyncio.new_event_loop()
        loop.close()
        self.assertFalse(AsyncAutoResetEvent(name='orphan').set_from_thread(loop), 'будить некого — честное False')
