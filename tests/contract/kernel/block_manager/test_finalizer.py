# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ §3 п.10 — финализатор: удалённый блок → надгробие мгновенно (ничего тяжёлого), такт снимает лок и удаляет
своп-файл; удержание записей свопа для снимков (концепт 010; арх 010 §4; `design_block_manager.md` §3.9)."""
import asyncio
import gc
import os
import time

from kernel.blocks import COLD
from tests.contract.kernel.block_manager._support import BlocksAsyncContractCase, THRESHOLD, payload

#: Потолок «ничего тяжёлого»: обратный вызов — один `deque.append`; 50 мс — с запасом на сборку мусора в CI.
LIGHT = 0.05


class FinalizerTest(BlocksAsyncContractCase):
    async def test_dead_block_leaves_tombstone_and_tick_deletes_swap_file(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        swap_path = self.swap_path_of(block)
        key = block.key
        started = time.perf_counter()
        del block
        gc.collect()
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, LIGHT)
        state = kernel.blocks.kernel_get_swap_state_atomic()
        self.assertEqual(state.tombstones, 1)
        self.assertTrue(os.path.exists(swap_path), 'финализатор не трогает диск — это делает такт')
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(report.tombstones_cleared, 1)
        self.assertFalse(os.path.exists(swap_path))
        state = kernel.blocks.kernel_get_swap_state_atomic()
        self.assertEqual((state.tombstones, state.blocks_total), (0, 0))
        self.assertNotIn(key, [s['key'] for s in kernel.blocks.debug_snapshot()['slots']])
        self.assert_no_warnings(kernel)

    async def test_dead_link_releases_file(self):
        kernel = self.make_blocks_kernel()
        path = self.write_file('linked.bin', payload(THRESHOLD + 1))
        block = await kernel.blocks.kernel_create_block_from_file_async(path)
        self.assertTrue(kernel.blocks.kernel_is_file_used_by_block_atomic(path).used)
        del block
        gc.collect()
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertFalse(kernel.blocks.kernel_is_file_used_by_block_atomic(path).used)
        self.assertTrue(os.path.exists(path), 'файл пользователя не удаляется никогда')
        self.assert_no_warnings(kernel)

    async def test_hold_keeps_swap_files_until_release(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        swap_path = self.swap_path_of(block)
        hold = kernel.blocks.kernel_hold_swap_files_atomic()
        del block
        gc.collect()
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertTrue(os.path.exists(swap_path), 'удержание для снимка: своп-файл живёт до отпускания')
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().held, 1)
        kernel.blocks.kernel_release_swap_files_atomic(hold)
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertFalse(os.path.exists(swap_path))
        with self.assertRaises(KeyError):
            kernel.blocks.kernel_release_swap_files_atomic(hold)
        self.assert_no_warnings(kernel)

    async def test_death_during_cooling_is_safe(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(3000))
        task = asyncio.ensure_future(kernel.blocks.kernel_request_temperature_async(block, COLD))
        del block
        gc.collect()
        outcome = await task
        self.assertTrue(outcome.accepted, outcome)
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(report.tombstones_cleared, 1)
        self.assertEqual(self.swap_files(), [])
        self.assert_no_warnings(kernel)

    async def test_shutdown_leaves_swap_files_of_live_blocks(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        swap_path = self.swap_path_of(block)
        kernel.shutdown()
        self.assertTrue(os.path.exists(swap_path), 'судьба своп-файлов живых блоков — у снимков (заход 15)')
