# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11в §2.2, §4: `AsyncObjectPool` — универсальный асинхронный пул объектов слоя `sync/`.

Ленивость, потолок всех объектов с ожиданием по Правилу 3, фабрика вне участка решения (медленная фабрика не держит
выдачу свободного), сбой фабрики освобождает место, возврат сверх потолка свободных уничтожает отдельной задачей и не
ждёт уничтожения, списание сломанного, закрытие, ошибки деструктора не глотаются, отказ из чужого потока, стресс.
"""
import asyncio

from sync.async_floor import AsyncManualResetEvent
from sync.async_pool import AsyncObjectPool
from sync.errors import FloorViolationError, PoolClosedError, WaitExhaustedError
from sync.threads import run_blocking
from tests._support.waiting import wait_until_async
from tests.contract.sync._support import QUANTUM, SyncAsyncContractCase, deadline_sanity


class _Item:
    """Объект пула с номером рождения — по нему видно, новый он или возвращённый."""

    def __init__(self, number):
        self.number = number

    def __repr__(self):
        return f'item#{self.number}'


class _Factory:
    """Счётчик вызовов фабрики; `gate` — заставить фабрику ждать; `fail` — сколько первых вызовов упадёт."""

    def __init__(self, fail=0):
        self.calls = 0
        self.fail = fail
        self.gate = None
        self.destroyed = []
        self.destroy_gate = None
        self.destroy_error = None

    async def make(self):
        self.calls += 1
        number = self.calls
        if self.gate is not None:
            await self.gate.wait(deadline_sanity(), QUANTUM)
        if self.fail:
            self.fail -= 1
            raise ValueError(f'фабрика упала на вызове {number}')
        return _Item(number)

    async def destroy(self, item):
        if self.destroy_gate is not None:
            await self.destroy_gate.wait(deadline_sanity(), QUANTUM)
        self.destroyed.append(item)
        if self.destroy_error is not None:
            raise self.destroy_error


async def _until(predicate):
    """Отдать циклу такты, пока предикат не станет истинным (дедлайн — потолок теста)."""
    if not await wait_until_async(predicate):
        raise AssertionError('условие не наступило до дедлайна теста')


class AsyncObjectPoolTest(SyncAsyncContractCase):
    def _pool(self, factory, **kwargs):
        pool = AsyncObjectPool(factory.make, destructor=factory.destroy, name='p', quantum=QUANTUM, **kwargs)
        self.addAsyncCleanup(self._close_quietly, pool)
        return pool

    @staticmethod
    async def _close_quietly(pool):
        for item in pool.issued_snapshot():
            pool.discard(item)
        try:
            await pool.close_async(deadline_sanity(), QUANTUM)
        except ValueError:
            pass                                     # ошибки деструктора проверяет свой тест

    async def test_lazy_and_reuses_returned_object(self):
        factory = _Factory()
        pool = self._pool(factory, max_total=2, max_idle=1)
        self.assertEqual(factory.calls, 0, 'до первой выдачи объектов нет')
        first = await pool.acquire_async(deadline_sanity(), QUANTUM)
        self.assertEqual(factory.calls, 1)
        pool.release(first)
        again = await pool.acquire_async(deadline_sanity(), QUANTUM)
        self.assertIs(again, first, 'возвращённый объект выдаётся снова, фабрика не зовётся')
        self.assertEqual(factory.calls, 1)
        pool.release(again)

    async def test_ceiling_makes_acquire_wait_for_release(self):
        factory = _Factory()
        pool = self._pool(factory, max_total=1, max_idle=1)
        first = await pool.acquire_async(deadline_sanity(), QUANTUM)
        waiter = asyncio.ensure_future(pool.acquire_async(deadline_sanity(), QUANTUM))
        await asyncio.sleep(QUANTUM * 3)
        self.assertFalse(waiter.done(), 'сверх потолка выдача ждёт')
        pool.release(first)
        self.assertIs(await waiter, first)
        self.assertEqual(factory.calls, 1)
        pool.release(first)

    async def test_slow_factory_does_not_hold_idle_object(self):
        factory = _Factory()
        pool = self._pool(factory, max_total=2, max_idle=2)
        first = await pool.acquire_async(deadline_sanity(), QUANTUM)
        factory.gate = AsyncManualResetEvent(name='factory-gate')
        slow = asyncio.ensure_future(pool.acquire_async(deadline_sanity(), QUANTUM))
        await _until(lambda: factory.calls == 2)
        pool.release(first)
        quick = await asyncio.wait_for(pool.acquire_async(deadline_sanity(), QUANTUM), 5)
        self.assertIs(quick, first, 'свободный выдан, пока фабрика второго ещё работает')
        self.assertFalse(slow.done())
        factory.gate.set()
        second = await slow
        self.assertEqual(second.number, 2)
        pool.release(quick)
        pool.release(second)

    async def test_factory_failure_frees_the_place(self):
        factory = _Factory(fail=1)
        pool = self._pool(factory, max_total=1, max_idle=1)
        with self.assertRaises(ValueError):
            await pool.acquire_async(deadline_sanity(), QUANTUM)
        self.assertEqual(pool.issued_count(), 0)
        item = await pool.acquire_async(deadline_sanity(), QUANTUM)
        self.assertEqual(item.number, 2, 'место освобождено — второй вызов фабрики прошёл')
        pool.release(item)

    async def test_release_beyond_idle_ceiling_destroys_in_separate_task(self):
        factory = _Factory()
        pool = self._pool(factory, max_total=2, max_idle=0)
        item = await pool.acquire_async(deadline_sanity(), QUANTUM)
        factory.destroy_gate = AsyncManualResetEvent(name='destroy-gate')
        pool.release(item)                          # синхронно, без ожидания уничтожения
        self.assertEqual(pool.idle_count(), 0)
        self.assertEqual(factory.destroyed, [])
        factory.destroy_gate.set()
        await _until(lambda: factory.destroyed == [item])

    async def test_release_hands_object_to_waiter_instead_of_destroying(self):
        """Возвращённый объект, которого уже ждут, не уничтожается ради потолка свободных и не заменяется новым от
        фабрики: ждущий получает его (найдено пулом воркеров, заход 1.11г: «вернул — уничтожил — ждущий родил новый»)."""
        factory = _Factory()
        pool = self._pool(factory, max_total=2, max_idle=0)
        first = await pool.acquire_async(deadline_sanity(), QUANTUM)
        second = await pool.acquire_async(deadline_sanity(), QUANTUM)
        waiters = [asyncio.ensure_future(pool.acquire_async(deadline_sanity(), QUANTUM)) for _ in range(2)]
        await asyncio.sleep(QUANTUM * 3)
        pool.release(first)
        pool.release(second)
        got = await asyncio.wait_for(asyncio.gather(*waiters), 5)
        self.assertEqual({id(item) for item in got}, {id(first), id(second)}, 'ждущие получили возвращённые')
        self.assertEqual(factory.calls, 2, 'фабрика больше не звалась')
        self.assertEqual(factory.destroyed, [])
        for item in got:
            pool.release(item)

    async def test_cancelled_waiter_does_not_leave_idle_objects_beyond_the_ceiling(self):
        """ТЗ 1.15ж, пакет 2.13 (WP-05): возврат при ждущем кладёт объект в свободные сверх потолка; ждущий отменён и
        объект не забрал — лишний свободный уничтожается, а не живёт до следующей выдачи."""
        factory = _Factory()
        pool = self._pool(factory, max_total=1, max_idle=0)
        item = await pool.acquire_async(deadline_sanity(), QUANTUM)
        waiter = asyncio.ensure_future(pool.acquire_async(deadline_sanity(), QUANTUM))
        await asyncio.sleep(QUANTUM * 3)
        pool.release(item)                                   # ждущий есть — объект в свободные сверх потолка
        waiter.cancel()                                      # ... но ждущий ушёл, не забрав
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        await _until(lambda: factory.destroyed == [item])
        self.assertEqual(len(pool._idle), 0, 'свободных не больше потолка')

    async def test_discard_destroys_and_does_not_return(self):
        factory = _Factory()
        pool = self._pool(factory, max_total=1, max_idle=1)
        item = await pool.acquire_async(deadline_sanity(), QUANTUM)
        pool.discard(item)
        self.assertEqual(pool.idle_count(), 0)
        await _until(lambda: factory.destroyed == [item])
        fresh = await pool.acquire_async(deadline_sanity(), QUANTUM)
        self.assertIsNot(fresh, item)
        pool.release(fresh)

    async def test_foreign_object_is_an_error(self):
        factory = _Factory()
        pool = self._pool(factory, max_total=1)
        with self.assertRaises(ValueError):
            pool.release(_Item(99))
        with self.assertRaises(ValueError):
            pool.discard(_Item(99))

    async def test_exhausted_sanity_is_an_error_not_eternal_wait(self):
        factory = _Factory()
        pool = self._pool(factory, max_total=1)
        item = await pool.acquire_async(deadline_sanity(), QUANTUM)
        with self.assertRaises(WaitExhaustedError):
            await asyncio.wait_for(pool.acquire_async(deadline_sanity(QUANTUM * 4), QUANTUM), 5)
        pool.release(item)

    async def test_close_refuses_new_wakes_waiters_and_waits_issued(self):
        factory = _Factory()
        pool = self._pool(factory, max_total=1, max_idle=1)
        item = await pool.acquire_async(deadline_sanity(), QUANTUM)
        waiter = asyncio.ensure_future(pool.acquire_async(deadline_sanity(), QUANTUM))
        await asyncio.sleep(QUANTUM * 2)
        closing = asyncio.ensure_future(pool.close_async(deadline_sanity(), QUANTUM))
        with self.assertRaises(PoolClosedError):
            await waiter
        await asyncio.sleep(QUANTUM * 2)
        self.assertFalse(closing.done(), 'закрытие ждёт выданный объект')
        with self.assertRaises(PoolClosedError):
            await pool.acquire_async(deadline_sanity(), QUANTUM)
        pool.release(item)
        await closing
        self.assertEqual(factory.destroyed, [item], 'возвращённый после закрытия — уничтожен')
        await pool.close_async(deadline_sanity(), QUANTUM)      # повторно — без эффекта

    async def test_destructor_error_is_not_swallowed(self):
        factory = _Factory()
        factory.destroy_error = ValueError('деструктор упал')
        pool = AsyncObjectPool(factory.make, destructor=factory.destroy, max_total=1, max_idle=0, name='p',
                               quantum=QUANTUM)
        item = await pool.acquire_async(deadline_sanity(), QUANTUM)
        pool.release(item)
        with self.assertRaises(ValueError):
            await pool.close_async(deadline_sanity(), QUANTUM)

    async def test_call_from_foreign_thread_is_a_floor_violation(self):
        factory = _Factory()
        pool = self._pool(factory, max_total=1)
        item = await pool.acquire_async(deadline_sanity(), QUANTUM)
        with self.assertRaises(FloorViolationError):
            await run_blocking(pool.release, item, sanity=deadline_sanity(), quantum=QUANTUM)
        pool.release(item)

    async def test_stress_no_object_is_issued_twice(self):
        factory = _Factory()
        pool = self._pool(factory, max_total=5, max_idle=2)
        in_use = set()
        violations = []

        async def worker(index):
            for _ in range(20):
                item = await pool.acquire_async(deadline_sanity(), QUANTUM)
                if id(item) in in_use:
                    violations.append(item)
                in_use.add(id(item))
                await asyncio.sleep(0)
                in_use.discard(id(item))
                if index % 7 == 0:
                    pool.discard(item)
                else:
                    pool.release(item)

        await asyncio.gather(*(worker(i) for i in range(50)))
        self.assertEqual(violations, [])
        self.assertEqual(pool.issued_count(), 0)
        self.assertLessEqual(pool.idle_count(), 2)
        snapshot = pool.debug_snapshot()
        self.assertLessEqual(snapshot['peak_total'], 5, 'потолок всех объектов не превышен ни разу')
