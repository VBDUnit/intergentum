# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ §3 п.8 — своп: превышение порога включения → статистика работает; выше цели — охлаждает до цели; ниже
«цель − гистерезис» — греет проверенных, сначала самого читаемого; в мёртвой зоне не дёргает
(концепт 010 «Менеджер блоков»; `design_block_manager.md` §1.2, §3.5)."""
import gc
import os

from kernel.blocks import COLD
from tests._support import world
from tests.contract.kernel.block_manager._support import BlocksAsyncContractCase, HEADER, payload

#: Размер блока в тестах политики; горячий стоит `SIZE`, холодный — `HEADER`.
SIZE = 1000
COUNT = 5
#: Цель 3200 и гистерезис 100: пять горячих (5000) → такт охлаждает двоих (3128 ≤ 3200); мёртвая зона —
#: 3100..3200; после смерти одного горячего (2128) нагрев одного (+936 = 3064) помещается под 3100, второго — нет.
TARGET = 3200
HYSTERESIS = 100


class SwapPolicyTest(BlocksAsyncContractCase):
    async def test_statistics_start_only_above_start_threshold(self):
        kernel = self.make_blocks_kernel(block_swap_start_bytes=10_000)
        blocks = [kernel.blocks.kernel_create_block_from_bytes_atomic(payload(SIZE, seed=i)) for i in range(2)]
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(report.aged, 0)
        self.assertFalse(kernel.blocks.kernel_get_swap_state_atomic().statistics_active)
        blocks += [kernel.blocks.kernel_create_block_from_bytes_atomic(payload(SIZE, seed=i)) for i in range(2, 12)]
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(report.aged, 12)
        self.assertTrue(kernel.blocks.kernel_get_swap_state_atomic().statistics_active)
        self.assertEqual(report.cooled, ())        # цель не превышена — охлаждать нечего
        self.assert_no_warnings(kernel)

    async def test_cool_above_target_dead_band_and_warm_most_read_first(self):
        kernel = self.make_blocks_kernel(block_swap_target_bytes=TARGET, block_swap_hysteresis_bytes=HYSTERESIS)
        blocks = [kernel.blocks.kernel_create_block_from_bytes_atomic(payload(SIZE, seed=i)) for i in range(COUNT)]
        state = kernel.blocks.kernel_get_swap_state_atomic()
        self.assertEqual((state.load, state.target, state.hysteresis), (COUNT * SIZE, TARGET, HYSTERESIS))
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(len(report.cooled), 2, report)
        state = kernel.blocks.kernel_get_swap_state_atomic()
        self.assertLessEqual(state.load, TARGET)
        self.assertEqual(state.load, 3 * SIZE + 2 * HEADER)
        cold = [b for b in blocks if not b.is_hot]
        hot = [b for b in blocks if b.is_hot]
        self.assertEqual(len(cold), 2)
        # Мёртвая зона: чтения холодных (первый — в трёх тактах, второй — в одном) и такты ничего не дёргают.
        first, second = cold
        for round_ in range(3):
            await kernel.blocks.kernel_read_block_async(first, HEADER, 10)
            if round_ == 0:
                await kernel.blocks.kernel_read_block_async(second, HEADER, 10)
            report = await kernel.blocks.kernel_run_swap_cycle_async()
            self.assertEqual((report.cooled, report.warmed), ((), ()), report)
        state = kernel.blocks.kernel_get_swap_state_atomic()
        self.assertEqual((state.cools, state.warms), (2, 0))
        # Один горячий умирает → нагрузка 2128, ниже «цель − гистерезис»: греется проверенный и самый читаемый
        # (первый: три такта присутствия); второй (один такт) не доказал, что нужен.
        victim = hot.pop()
        blocks.remove(victim)
        del victim
        gc.collect()
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(report.tombstones_cleared, 1)
        self.assertEqual(len(report.warmed), 1, report)
        self.assertTrue(first.is_hot, 'первым греется самый читаемый из проверенных')
        self.assertFalse(second.is_hot)
        state = kernel.blocks.kernel_get_swap_state_atomic()
        self.assertEqual(state.load, 3 * SIZE + HEADER)
        # Второй доказывает нужность (второй такт присутствия), но места под «цель − гистерезис» нет: 3064 + 936 > 3100.
        await kernel.blocks.kernel_read_block_async(second, HEADER, 10)
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(report.warmed, ())
        self.assertFalse(second.is_hot)
        self.assert_no_warnings(kernel)

    async def test_one_time_scan_does_not_warm_a_cold_block(self):
        """Одноразовое чтение окнами (тысячи вызовов в одном такте) — один бит присутствия, нагрева нет."""
        kernel = self.make_blocks_kernel(block_swap_target_bytes=10 * SIZE, block_swap_hysteresis_bytes=HYSTERESIS)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(SIZE))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        for offset in range(HEADER, SIZE - 10, 3):
            await kernel.blocks.kernel_read_block_async(block, offset, 8)
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(report.warmed, ())
        self.assertFalse(block.is_hot)
        slot = block.debug_snapshot()['slot']
        self.assertEqual(slot['popcount'], 1, 'такт скана — один бит присутствия, не тысячи')
        await kernel.blocks.kernel_read_block_async(block, HEADER, 8)
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(len(report.warmed), 1, 'второй такт присутствия — доказательство, нагрев')
        self.assert_no_warnings(kernel)

    async def test_probation_blocks_are_cooled_before_proven_ones(self):
        """Цель вмещает один горячий: проверенный (читан в трёх тактах) остаётся, новичок уходит первым — даже
        если новичка прочитали пятьдесят раз в одном такте (частота — такты, не число чтений)."""
        kernel = self.make_blocks_kernel(block_swap_target_bytes=SIZE + HEADER + 10, block_swap_hysteresis_bytes=1)
        proven = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(SIZE, seed=1))
        for _ in range(3):
            kernel.blocks.kernel_try_read_block_atomic(proven, 0, 10)
            await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertTrue(proven.is_hot)
        newcomer = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(SIZE, seed=2))
        for _ in range(50):
            kernel.blocks.kernel_try_read_block_atomic(newcomer, 0, 10)
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(len(report.cooled), 1)
        self.assertFalse(newcomer.is_hot, 'новичок на испытании охлаждается раньше проверенного')
        self.assertTrue(proven.is_hot)
        self.assert_no_warnings(kernel)

    async def test_swap_twin_is_kept_after_warming_and_reused(self):
        """Вердикт 10: после нагрева своп-файл остаётся; повторное охлаждение — без записи на диск."""
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(SIZE))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        swap_path = self.swap_path_of(block)
        from kernel.blocks import HOT
        await kernel.blocks.kernel_request_temperature_async(block, HOT)
        self.assertEqual(self.swap_files(), [os.path.basename(swap_path)])
        writes = []
        self.on_act(kernel, 'block.write.begin', lambda p: writes.append(1) or None, phase='before', sync='async')
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertEqual(writes, [], 'двойник цел — запись не нужна')
        self.assertFalse(block.is_hot)
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, HEADER, 100)), payload(SIZE)[HEADER:HEADER + 100])
        self.assert_no_warnings(kernel)

    async def test_changed_twin_is_rewritten_with_warning_and_no_flag(self):
        kernel = self.make_blocks_kernel()
        data = payload(SIZE, seed=3)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        swap_path = self.swap_path_of(block)
        from kernel.blocks import HOT
        await kernel.blocks.kernel_request_temperature_async(block, HOT)
        world.append_bytes(swap_path, b'junk')
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertFalse(block.is_corrupted, 'истина — в ОЗУ: флаг не ставится')
        self.assertEqual(len(self.notifications(kernel, code='blocks.swap_twin_changed')), 1)
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, 0, SIZE)), data)
        self.assert_no_warnings(kernel, allowed=('blocks.swap_twin_changed',))

    async def test_twin_budget_deletes_oldest_twins_of_hot_blocks(self):
        kernel = self.make_blocks_kernel(block_swap_twin_budget=SIZE * 2)
        from kernel.blocks import HOT
        blocks = [kernel.blocks.kernel_create_block_from_bytes_atomic(payload(SIZE, seed=i)) for i in range(3)]
        for b in blocks:
            await kernel.blocks.kernel_request_temperature_async(b, COLD)
            await kernel.blocks.kernel_run_swap_cycle_async()
            await kernel.blocks.kernel_request_temperature_async(b, HOT)
        self.assertEqual(len(self.swap_files()), 3)
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(report.twins_deleted, 1)
        self.assertEqual(len(self.swap_files()), 2)
        self.assertIsNone(self.swap_path_of(blocks[0]), 'удаляется двойник дольше всех не охлаждавшегося')
        self.assert_no_warnings(kernel)
