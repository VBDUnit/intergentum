# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Секундомер ядра (заход К-2 ТЗ 2.6; вердикт В6): сроки и длительности мира — по грубым рабочим часам, пауза мира
их замораживает (1 с работы + пауза + 1 с работы = 2 с); срок никогда не наступает раньше заказанного, вырожденного
случая «таймаут в один период прождал ноль» не существует.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio

from kernel import system_acts
from kernel.clock import ClockWaitAbandonedError, KernelStopwatch
from sync.async_floor import AsyncManualResetEvent
from tests.contract.kernel.kernel_lock_and_context._support import KernelAsyncContractCase, settings

PERIOD_MS = 50
PERIOD = PERIOD_MS / 1000


class StopwatchContractTest(KernelAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_kernel(settings=settings(kernel_clock_period_ms=PERIOD_MS))
        self.kernel.kernel_attach_event_loop_non_atomic()
        self.clock = self.kernel.clock

    def test_timeout_is_positive_seconds_or_none(self):
        for bad in (0, -1, True, '1', float('inf')):
            with self.subTest(bad=bad), self.assertRaises((ValueError, TypeError)):
                self.clock.kernel_create_stopwatch_atomic(bad)
        watch = self.clock.kernel_create_stopwatch_atomic(0.905)
        self.assertIsInstance(watch, KernelStopwatch)
        self.assertEqual(watch.timeout, 0.905)
        self.assertEqual(watch.period, PERIOD)
        self.assertIsNone(self.clock.kernel_create_stopwatch_atomic().timeout)

    async def test_fresh_stopwatch_reads_zero_and_is_not_expired(self):
        watch = self.clock.kernel_create_stopwatch_atomic(1.0)
        self.assertEqual(watch.elapsed, 0.0)
        self.assertEqual(watch.remaining, 1.0)
        self.assertFalse(watch.expired)
        self.assertIsNone(self.clock.kernel_create_stopwatch_atomic().remaining, 'без срока остатка нет')

    async def test_expiry_is_never_early_even_when_the_timeout_equals_the_period(self):
        """Вырожденный случай В1: срок равен периоду часов — ждём не меньше срока; не дольше срока плюс три периода."""
        for _ in range(3):
            watch = self.clock.kernel_create_stopwatch_atomic(PERIOD)
            started = system_acts.monotonic()
            outcome = await watch.wait_async()
            took = system_acts.monotonic() - started
            self.assertIs(outcome, False, 'без события исход — срок вышел')
            self.assertTrue(watch.expired)
            self.assertGreaterEqual(took, PERIOD, f'срок наступил раньше заказанного: {took:.3f}')
            self.assertLessEqual(took, PERIOD * 4 + 0.05, f'срок опоздал больше трёх периодов: {took:.3f}')

    async def test_elapsed_is_a_lower_bound_of_real_time(self):
        watch = self.clock.kernel_create_stopwatch_atomic()
        started = system_acts.monotonic()
        await asyncio.sleep(PERIOD * 6)
        real = system_acts.monotonic() - started
        self.assertGreaterEqual(watch.elapsed, PERIOD * 3)
        self.assertLessEqual(watch.elapsed, real + 1e-9, 'секундомер не завышает прошедшее')

    async def test_pause_freezes_the_stopwatch(self):
        """1 с работы + пауза + 1 с работы = 2 с: на паузе срок не идёт, после снятия доходит остаток."""
        watch = self.clock.kernel_create_stopwatch_atomic(PERIOD * 6)
        started = system_acts.monotonic()
        await asyncio.sleep(PERIOD * 2)
        self.kernel.globals.kernel_pause_world_atomic()
        self.addCleanup(lambda: self.kernel.globals.kernel_resume_world_atomic() if self.kernel.is_alive() else None)
        await asyncio.sleep(PERIOD * 8)
        self.assertFalse(watch.expired, 'на паузе срок не наступает')
        self.assertLess(watch.elapsed, PERIOD * 6)
        self.kernel.globals.kernel_resume_world_atomic()
        outcome = await watch.wait_async()
        took = system_acts.monotonic() - started
        self.assertIs(outcome, False)
        self.assertGreaterEqual(took, PERIOD * (6 + 8), 'срок наступил, не дождавшись остатка после паузы')

    async def test_wait_returns_true_when_the_event_is_set(self):
        watch = self.clock.kernel_create_stopwatch_atomic(PERIOD * 20)
        event = AsyncManualResetEvent(name='test.stopwatch')

        async def setter():
            await asyncio.sleep(PERIOD * 2)
            event.set()
        task = asyncio.ensure_future(setter())
        self.addCleanup(task.cancel)
        self.assertIs(await watch.wait_async(event), True)
        self.assertFalse(watch.expired)
        self.assertGreater(watch.remaining, 0.0)
        self.assertIs(await watch.wait_async(event), True, 'взведённое событие — ответ сразу')

    async def test_wait_without_timeout_and_without_event_is_refused(self):
        watch = self.clock.kernel_create_stopwatch_atomic()
        with self.assertRaises(ValueError):
            await watch.wait_async()

    async def test_wait_without_timeout_waits_for_the_event(self):
        watch = self.clock.kernel_create_stopwatch_atomic()
        event = AsyncManualResetEvent(name='test.stopwatch.endless')
        asyncio.get_running_loop().call_later(PERIOD * 2, event.set)
        self.assertIs(await watch.wait_async(event), True)

    async def test_restart_resets_the_count(self):
        watch = self.clock.kernel_create_stopwatch_atomic(PERIOD * 4)
        await asyncio.sleep(PERIOD * 3)
        self.assertGreaterEqual(watch.elapsed, PERIOD)
        watch.restart()
        self.assertEqual(watch.elapsed, 0.0)
        self.assertFalse(watch.expired)
        await asyncio.sleep(PERIOD * 3)
        self.assertGreaterEqual(watch.elapsed, PERIOD)
        self.assertLess(watch.elapsed, PERIOD * 4)

    async def test_sanity_no_abandons_the_wait(self):
        watch = self.clock.kernel_create_stopwatch_atomic(PERIOD * 40)
        with self.assertRaises(ClockWaitAbandonedError):
            await watch.wait_async(sanity=lambda: False)

    async def test_dead_kernel_abandons_the_wait(self):
        watch = self.clock.kernel_create_stopwatch_atomic(PERIOD * 40)
        asyncio.get_running_loop().call_later(PERIOD * 2, self.kernel.shutdown)
        with self.assertRaises(ClockWaitAbandonedError):
            await watch.wait_async()
