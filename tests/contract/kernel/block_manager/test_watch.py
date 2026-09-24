# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Наблюдение за файлами под блоками (концепт 010 «Меры защиты»: подписка на события изменения файлов ОС;
вердикт 1.6 п.6): изменение файла-ссылки → WARNING `blocks.file_changed` на такте; по настройке — пометка."""
import asyncio
import gc
import os

from kernel.blocks import COLD, HOT
from tests.contract.kernel.block_manager._support import BlocksAsyncContractCase, THRESHOLD, payload


class WatchTest(BlocksAsyncContractCase):
    async def _changed(self, kernel, path, expect=True):
        """Изменить файл и брать такты до первого замеченного изменения (лестница наблюдения с дедлайном:
        нативному наблюдателю нужно время потока ОС); `expect=False` — убедиться, что за дедлайн тишина."""
        with open(path, 'ab') as f:
            f.write(b'tail')
        stop_at = asyncio.get_running_loop().time() + (5.0 if expect else 0.3)
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        while report.file_changes == 0 and asyncio.get_running_loop().time() < stop_at:
            await asyncio.sleep(0.01)
            report = await kernel.blocks.kernel_run_swap_cycle_async()
        return report

    async def test_linked_file_change_is_reported_on_tick(self):
        kernel = self.make_blocks_kernel()
        path = self.write_file('linked.bin', payload(THRESHOLD + 1))
        block = await kernel.blocks.kernel_create_block_from_file_async(path)
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(report.file_changes, 0)
        report = await self._changed(kernel, path)
        self.assertEqual(report.file_changes, 1)
        self.assertEqual(len(self.notifications(kernel, code='blocks.file_changed')), 1)
        self.assertFalse(block.is_corrupted, 'по умолчанию наблюдение только предупреждает')
        self.assert_no_warnings(kernel, allowed=('blocks.file_changed',))

    async def test_setting_marks_corrupted(self):
        kernel = self.make_blocks_kernel(block_watch_marks_corrupted=True)
        path = self.write_file('linked.bin', payload(THRESHOLD + 1))
        block = await kernel.blocks.kernel_create_block_from_file_async(path)
        report = await self._changed(kernel, path)
        self.assertEqual(report.file_changes, 1)
        self.assertTrue(block.is_corrupted)
        self.assert_no_warnings(kernel, allowed=('blocks.file_changed', 'blocks.corrupted'))

    async def test_swap_file_of_cold_block_is_watched_and_twin_is_not_reported(self):
        kernel = self.make_blocks_kernel()
        cold = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        await kernel.blocks.kernel_request_temperature_async(cold, COLD)
        report = await self._changed(kernel, self.swap_path_of(cold))
        self.assertEqual(report.file_changes, 1)
        twin = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000, seed=2))
        await kernel.blocks.kernel_request_temperature_async(twin, COLD)
        await kernel.blocks.kernel_request_temperature_async(twin, HOT)
        report = await self._changed(kernel, self.swap_path_of(twin), expect=False)
        self.assertEqual(report.file_changes, 0, 'двойник горячего блока: истина в ОЗУ, шума нет')
        self.assertFalse(twin.is_corrupted)
        self.assert_no_warnings(kernel, allowed=('blocks.file_changed',))

    async def test_dead_block_is_unwatched(self):
        kernel = self.make_blocks_kernel()
        path = self.write_file('linked.bin', payload(THRESHOLD + 1))
        block = await kernel.blocks.kernel_create_block_from_file_async(path)
        del block
        gc.collect()
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(report.tombstones_cleared, 1)
        report = await self._changed(kernel, path, expect=False)
        self.assertEqual(report.file_changes, 0, 'файл умершего блока больше не наблюдается')
        self.assertTrue(os.path.exists(path))
        self.assert_no_warnings(kernel)
