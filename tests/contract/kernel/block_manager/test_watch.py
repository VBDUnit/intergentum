# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Наблюдение за файлами под блоками (концепт 010 «Меры защиты»: подписка на события изменения файлов ОС;
вердикт 1.6 п.6): изменение файла-ссылки → WARNING `blocks.file_changed` на такте; по настройке — пометка."""
import asyncio
import gc
import os

from kernel.blocks import COLD, HOT, BlockWatchLimitError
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

    async def test_watch_limit_links_evict_swap_watches(self):
        """Вердикт (отчёт 1.6, в. 4): потолок наблюдений один на свопы и ссылки; при заполнении ссылка вытесняет
        наблюдение за своп-файлом; своп сверх потолка идёт без наблюдения молча."""
        kernel = self.make_blocks_kernel(block_watch_limit=2)
        colds = []
        for i in range(3):
            block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000, seed=i + 1))
            await kernel.blocks.kernel_request_temperature_async(block, COLD)
            colds.append(block)
        state = kernel.blocks.kernel_get_swap_state_atomic()
        self.assertEqual((state.watched, state.watch_skipped, state.watch_evictions), (2, 1, 0))
        report = await self._changed(kernel, self.swap_path_of(colds[2]), expect=False)
        self.assertEqual(report.file_changes, 0, 'третий своп — без наблюдения')
        path = self.write_file('linked.bin', payload(THRESHOLD + 1))
        link = await kernel.blocks.kernel_create_block_from_file_async(path)
        state = kernel.blocks.kernel_get_swap_state_atomic()
        self.assertEqual((state.watched, state.watch_evictions), (2, 1), 'ссылка вытеснила одно своп-наблюдение')
        report = await self._changed(kernel, path)
        self.assertEqual(report.file_changes, 1, 'ссылка наблюдается')
        self.assertTrue(link.is_hot is False)
        self.assert_no_warnings(kernel, allowed=('blocks.file_changed',))

    async def test_watch_exhausted_reaction_for_links(self):
        """Вытеснять нечего (все наблюдения — ссылки): `warn` — WARNING и блок есть; `ignore` — тишина;
        `raise` — блок-ссылка не создан, лок файла снят."""
        for reaction in ('warn', 'ignore', 'raise'):
            with self.subTest(reaction=reaction):
                kernel = self.make_blocks_kernel(block_watch_limit=1, block_watch_exhausted_reaction=reaction)
                first = await kernel.blocks.kernel_create_block_from_file_async(
                    self.write_file(f'a-{reaction}.bin', payload(THRESHOLD + 1)))
                second_path = self.write_file(f'b-{reaction}.bin', payload(THRESHOLD + 2))
                if reaction == 'raise':
                    with self.assertRaises(BlockWatchLimitError):
                        await kernel.blocks.kernel_create_block_from_file_async(second_path)
                    self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().blocks_total, 1)
                    self.assertFalse(kernel.blocks.kernel_is_file_used_by_block_atomic(second_path).used)
                    self.assert_no_warnings(kernel)
                else:
                    second = await kernel.blocks.kernel_create_block_from_file_async(second_path)
                    self.assertTrue(second.is_hot is False)
                    state = kernel.blocks.kernel_get_swap_state_atomic()
                    self.assertEqual((state.blocks_total, state.watched, state.watch_skipped), (2, 1, 1))
                    warnings = self.notifications(kernel, code='blocks.watch_limit')
                    self.assertEqual(len(warnings), 1 if reaction == 'warn' else 0)
                    self.assert_no_warnings(kernel, allowed=('blocks.watch_limit',))
                del first
                kernel.shutdown()
