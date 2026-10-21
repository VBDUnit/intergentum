# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Грубые часы ядра (заход К-2 ТЗ 2.6; вердикт В1): ядро само раз в период зовёт акты времени и кладёт снимок в поле;
читатели берут поле без актов — объявленная точность ± период.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import dataclasses
import datetime

from kernel.clock import CoarseTime
from kernel.settings import KernelSettings
from tests.contract.kernel.kernel_lock_and_context._support import KernelAsyncContractCase, KernelContractCase, settings

#: Период часов в тестах, миллисекунды: мелкий, чтобы такты шли десятками за секунду теста.
PERIOD_MS = 50


class CoarseClockSettingsTest(KernelContractCase):
    def test_default_period_is_one_second(self):
        self.assertEqual(KernelSettings().kernel_clock_period_ms, 1000)
        kernel = self.make_kernel()
        self.assertEqual(kernel.clock.kernel_get_coarse_time_atomic().period, 1.0)

    def test_period_is_a_positive_integer_of_milliseconds(self):
        for bad in (0, -5, 0.5, True, '1000', None):
            with self.subTest(bad=bad), self.assertRaises((ValueError, TypeError)):
                KernelSettings(kernel_clock_period_ms=bad)
        self.assertEqual(KernelSettings(kernel_clock_period_ms=1992).kernel_clock_period_ms, 1992)

    def test_before_the_loop_the_snapshot_is_the_start_sample(self):
        """Без цикла тактов нет: снимок — замер на старте подсистемы, такт 0, период — из настройки."""
        kernel = self.make_kernel(settings=settings(kernel_clock_period_ms=PERIOD_MS))
        now = kernel.clock.kernel_get_coarse_time_atomic()
        self.assertIsInstance(now, CoarseTime)
        self.assertEqual(now.tick, 0)
        self.assertEqual(now.period, PERIOD_MS / 1000)
        self.assertIsInstance(now.monotonic, float)
        self.assertIsInstance(now.work, float)
        self.assertIsInstance(now.local, datetime.datetime)
        self.assertIsNotNone(now.local.tzinfo, 'календарное время — с поясом')
        self.assertIs(kernel.clock.kernel_get_coarse_time_atomic(), now, 'без такта снимок тот же объект')

    def test_snapshot_is_immutable(self):
        kernel = self.make_kernel()
        now = kernel.clock.kernel_get_coarse_time_atomic()
        with self.assertRaises(dataclasses.FrozenInstanceError):
            now.tick = 9


class CoarseClockTicksTest(KernelAsyncContractCase):
    async def test_ticks_advance_the_snapshot(self):
        kernel = self.make_kernel(settings=settings(kernel_clock_period_ms=PERIOD_MS))
        kernel.kernel_attach_event_loop_non_atomic()
        first = kernel.clock.kernel_get_coarse_time_atomic()
        await asyncio.sleep(PERIOD_MS / 1000 * 6)
        later = kernel.clock.kernel_get_coarse_time_atomic()
        self.assertGreaterEqual(later.tick, 3, 'за шесть периодов — не меньше трёх тактов')
        self.assertGreaterEqual(later.monotonic - first.monotonic, PERIOD_MS / 1000 * 2)
        self.assertGreaterEqual(later.work - first.work, PERIOD_MS / 1000 * 2)
        self.assertLessEqual(later.work, later.monotonic + 1e-9, 'рабочие часы не обгоняют монотонные')
        self.assertGreater(later.local, first.local, 'календарное время снимается тем же тактом')

    async def test_calendar_time_is_read_without_acts_from_a_tool_without_external_flag(self):
        """Тело тула без флага внешнего взаимодействия актов не зовёт — а календарное «сейчас» из грубых часов
        читает: снимок уже лежит в поле."""
        from kernel.acts.scope import allowed_acts_scope
        kernel = self.make_kernel(settings=settings(kernel_clock_period_ms=PERIOD_MS))
        with allowed_acts_scope(()):
            now = kernel.clock.kernel_get_coarse_time_atomic().local
        self.assertIsInstance(now, datetime.datetime)

    async def test_pause_stops_the_work_clock_but_not_the_monotonic_one(self):
        kernel = self.make_kernel(settings=settings(kernel_clock_period_ms=PERIOD_MS))
        kernel.kernel_attach_event_loop_non_atomic()
        kernel.globals.kernel_pause_world_atomic()
        self.addCleanup(lambda: kernel.globals.kernel_resume_world_atomic() if kernel.is_alive() else None)
        await asyncio.sleep(PERIOD_MS / 1000 * 2)
        first = kernel.clock.kernel_get_coarse_time_atomic()
        await asyncio.sleep(PERIOD_MS / 1000 * 6)
        later = kernel.clock.kernel_get_coarse_time_atomic()
        self.assertGreater(later.tick, first.tick, 'такты идут и на паузе')
        self.assertGreaterEqual(later.monotonic - first.monotonic, PERIOD_MS / 1000 * 2)
        self.assertLess(later.work - first.work, PERIOD_MS / 1000, 'рабочие секунды на паузе стоят')

    async def test_shutdown_stops_the_ticker(self):
        kernel = self.make_kernel(settings=settings(kernel_clock_period_ms=PERIOD_MS))
        kernel.kernel_attach_event_loop_non_atomic()
        await asyncio.sleep(PERIOD_MS / 1000 * 2)
        self.assertTrue(kernel.clock.debug_snapshot()['running'])
        self.assertFalse(kernel.clock.debug_snapshot()['stopped'])
        kernel.shutdown()
        self.assertTrue(kernel.clock.debug_snapshot()['stopped'], 'завершение ядра останавливает такты')
