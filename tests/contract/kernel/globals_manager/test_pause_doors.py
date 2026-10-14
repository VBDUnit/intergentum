# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Двери паузы мира и рабочие часы (ТЗ 1.15з §2.1–2.2; канон 040 §5, 020; вердикты 1 и 6).

- `kernel_is_world_paused_atomic` — одно чтение флага `kernel_pause` своего хранилища;
- `kernel_wait_world_resumed_async` — сразу при снятой паузе, иначе ожидание снятия: своё снятие будит сразу, снятие
  соседом по сегменту (события у этого процесса нет) — не позже периода опроса; ожидание отменяемо (отмена проходит
  сквозь паузу), смерть ядра заканчивает его ошибкой, а не «снятием»;
- акт `sys.time.work` — монотонные секунды без времени, проведённого этим процессом на паузе: на паузе стоят, после
  снятия идут дальше с того же места; паузу соседа процесс замечает сам — не позже периода опроса.
"""
import asyncio

from kernel.kernel import KernelNotAliveError
from sync.base import deadline_sanity
from sync.threads import run_blocking
from tests._support import world
from tests._support.waiting import CHILD_DEADLINE
from tests.contract.kernel.globals_manager._support import Child, GlobalsAsyncContractCase

#: Период опроса флага в тестах: 50 мс — переход виден быстро, допуски считаются от него.
POLL = 0.05
#: Сколько стоим на паузе в тестах часов: десятки периодов опроса — погрешность наблюдателя видна на фоне.
PAUSE = 0.6


async def child_result(child):
    """Дождаться результата дочернего ядра в потоке слоя: цикл теста (и наблюдатель паузы ядра) не стоит."""
    return await run_blocking(child.result, sanity=deadline_sanity(CHILD_DEADLINE * 2, world.monotonic))


def work(kernel):
    return kernel.acts.kernel_get_act_atomic('sys.time.work').run().value


class PauseDoorsTest(GlobalsAsyncContractCase):
    def kernel(self):
        return self.make_globals_kernel(globals_pause_poll_period=POLL)

    async def test_flag_door_follows_pause_and_resume(self):
        manager = self.kernel().globals
        self.assertFalse(manager.kernel_is_world_paused_atomic(), 'с порога пауза снята')
        manager.kernel_pause_world_atomic()
        self.assertTrue(manager.kernel_is_world_paused_atomic())
        manager.kernel_resume_world_atomic()
        self.assertFalse(manager.kernel_is_world_paused_atomic())

    async def test_wait_returns_at_once_when_the_world_is_not_paused(self):
        manager = self.kernel().globals
        await asyncio.wait_for(manager.kernel_wait_world_resumed_async(), POLL)

    async def test_wait_holds_until_own_resume_and_wakes_at_once(self):
        manager = self.kernel().globals
        manager.kernel_pause_world_atomic()
        waiter = asyncio.ensure_future(manager.kernel_wait_world_resumed_async())
        await asyncio.sleep(POLL * 6)
        self.assertFalse(waiter.done(), 'на паузе ожидание стоит')
        started = world.monotonic()
        manager.kernel_resume_world_atomic()
        await asyncio.wait_for(waiter, POLL * 20)
        self.assertLess(world.monotonic() - started, POLL, 'своё снятие будит ждущих сразу, не по опросу')

    async def test_resume_by_another_process_releases_the_waiter_within_a_poll_period(self):
        kernel = self.kernel()
        manager = kernel.globals
        manager.kernel_pause_world_atomic()
        waiter = asyncio.ensure_future(manager.kernel_wait_world_resumed_async())
        await asyncio.sleep(POLL * 2)
        child = Child(self, manager.segment_name, 'resume_world').start()
        self.assertTrue(await child_result(child))
        released_at = world.monotonic()
        await asyncio.wait_for(waiter, POLL * 20)
        self.assertLess(world.monotonic() - released_at, POLL * 4,
                        'снятие соседом замечено опросом флага — не позже периода (с запасом на планировщик)')

    async def test_wait_is_cancellable_and_cancellation_does_not_resume_the_world(self):
        manager = self.kernel().globals
        manager.kernel_pause_world_atomic()
        waiter = asyncio.ensure_future(manager.kernel_wait_world_resumed_async())
        await asyncio.sleep(POLL * 2)
        started = world.monotonic()
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        self.assertLess(world.monotonic() - started, POLL, 'отмена проходит сквозь паузу сразу')
        self.assertTrue(manager.kernel_is_world_paused_atomic(), 'отмена ожидания паузу не снимает')

    async def test_kernel_death_ends_the_wait_with_an_error_not_with_a_resume(self):
        kernel = self.kernel()
        kernel.globals.kernel_pause_world_atomic()
        waiter = asyncio.ensure_future(kernel.globals.kernel_wait_world_resumed_async())
        await asyncio.sleep(POLL * 2)
        kernel.shutdown()
        with self.assertRaises(KernelNotAliveError):
            await asyncio.wait_for(waiter, POLL * 20)

    async def test_work_clock_goes_like_monotonic_without_pause(self):
        kernel = self.kernel()
        work_before, mono_before = work(kernel), world.monotonic()
        await asyncio.sleep(POLL * 4)
        work_gone, mono_gone = work(kernel) - work_before, world.monotonic() - mono_before
        self.assertAlmostEqual(work_gone, mono_gone, delta=POLL / 2)

    async def test_work_clock_stands_on_own_pause_and_goes_on_after_resume(self):
        kernel = self.kernel()
        manager = kernel.globals
        before = work(kernel)
        manager.kernel_pause_world_atomic()
        paused_at = work(kernel)
        await asyncio.sleep(PAUSE)
        self.assertLess(work(kernel) - paused_at, POLL / 2, 'своя пауза останавливает часы сразу')
        manager.kernel_resume_world_atomic()
        resumed_at = work(kernel)
        await asyncio.sleep(POLL * 4)
        self.assertGreater(work(kernel) - resumed_at, POLL * 3, 'после снятия часы идут')
        self.assertLess(resumed_at - before, POLL, 'время паузы в рабочие часы не вошло')

    async def test_work_clock_stands_on_a_pause_set_by_another_process(self):
        kernel = self.kernel()
        child = Child(self, kernel.globals.segment_name, 'pause_world').start()
        self.assertTrue(await child_result(child))
        await asyncio.sleep(POLL * 3)                   # наблюдатель процесса заметил чужую паузу
        try:
            paused_at = work(kernel)
            await asyncio.sleep(PAUSE)
            self.assertLess(work(kernel) - paused_at, POLL, 'паузу соседа процесс замечает сам и часы стоят')
        finally:
            kernel.globals.kernel_resume_world_atomic()
        resumed_at = work(kernel)
        await asyncio.sleep(POLL * 4)
        self.assertGreater(work(kernel) - resumed_at, POLL * 3)
