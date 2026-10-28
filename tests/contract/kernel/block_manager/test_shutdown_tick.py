# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Такт свопа при завершении ядра (ТЗ `TZ_kernel_settings_storage_and_timers` §5 п.1): такт, начатый до остановки,
завершается до того, как остановка снимает акты менеджера блоков и убирает надгробия, — остановка его дожидается."""
import asyncio

from sync.signals import ManualResetEvent
from tests.contract.kernel.block_manager._support import BlocksAsyncContractCase, payload

SIZE = 1000
WAIT_S = 30
POLL_S = 0.01


class SwapTickAtShutdownTest(BlocksAsyncContractCase):
    async def test_a_swap_tick_in_flight_is_finished_before_shutdown_ends(self):
        kernel = self.make_blocks_kernel(block_swap_target_bytes=SIZE, block_swap_hysteresis_bytes=1)
        blocks = [kernel.blocks.kernel_create_block_from_bytes_atomic(payload(SIZE, seed=i)) for i in range(3)]
        entered, gate = ManualResetEvent('test.plan_entered'), ManualResetEvent('test.plan_gate')
        plan = kernel.blocks._plan
        test_running = [True]
        self.addCleanup(lambda: (test_running.__setitem__(0, False), gate.set()))

        def stuck_plan(tick):
            entered.set()
            gate.wait(lambda: test_running[0], 0.05)
            return plan(tick)
        kernel.blocks._plan = stuck_plan
        timer = kernel.blocks._timer
        timer.poke()
        for _ in range(int(WAIT_S / POLL_S)):
            if entered.is_set():
                break
            await asyncio.sleep(POLL_S)
        self.assertTrue(entered.is_set(), 'такт свопа начался')
        await asyncio.wait_for(self._shutdown(kernel), WAIT_S)
        self.assertTrue(timer.handle.is_done(), 'такт в полёте завершён (отменён и дождан) до конца остановки ядра')
        gate.set()
        del blocks

    @staticmethod
    async def _shutdown(kernel):
        """Порядок `Kernel.kernel_shutdown_async` без менеджера модулей (в ядре теста его нет): асинхронная
        финализация подсистем в обратном порядке старта, затем синхронная."""
        for name in reversed(kernel._started):
            await kernel.subsystem(name)._shutdown_async()
        kernel.shutdown()
