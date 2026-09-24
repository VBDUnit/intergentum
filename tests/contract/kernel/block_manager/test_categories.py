# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ §3 п.1 — категории: ≤ шапки → вечно горячий; > порога из байт → вечно холодный в своп; из файла > порога
→ ссылка без копирования; из своп-файла → отказ (концепт 010 «Вечно горячие/холодные»; арх 010 §4)."""
import os

from kernel.blocks import (ALWAYS_COLD, ALWAYS_HOT, CHANGING, COLD, HOT, BlockCategoryError, BlockSourceError,
                           NOT_IN_RAM)
from tests.contract.kernel.block_manager._support import (BlocksAsyncContractCase, HEADER, THRESHOLD, payload)


class CategoriesTest(BlocksAsyncContractCase):
    async def test_small_block_is_always_hot_and_refuses_cooling(self):
        kernel = self.make_blocks_kernel()
        data = payload(HEADER)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        self.assertEqual((block.category, block.size, block.header_size), (ALWAYS_HOT, HEADER, HEADER))
        self.assertTrue(block.is_hot)
        outcome = await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertFalse(outcome.accepted)
        self.assertIn('вечно горяч', outcome.reason)
        self.assertTrue(block.is_hot)
        self.assertEqual(self.swap_files(), [])
        self.assertEqual(bytes(kernel.blocks.kernel_try_read_block_atomic(block, 0, HEADER)), data)
        # Просьба «создать холодным» для вечно горячего — решает менеджер: блок остаётся горячим, без шума.
        small = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(10), want_cold=True)
        self.assertEqual((small.category, small.is_hot), (ALWAYS_HOT, True))
        self.assert_no_warnings(kernel)

    async def test_medium_block_changes_temperature(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        self.assertEqual((block.category, block.is_hot), (CHANGING, True))
        cooled = await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertTrue(cooled.accepted and cooled.changed, cooled)
        self.assertFalse(block.is_hot)
        self.assertEqual(len(self.swap_files()), 1)
        warmed = await kernel.blocks.kernel_request_temperature_async(block, HOT)
        self.assertTrue(warmed.accepted and warmed.changed, warmed)
        self.assertTrue(block.is_hot)
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, 0, 1000)), payload(1000))
        self.assert_no_warnings(kernel)

    async def test_huge_bytes_become_always_cold_in_swap_and_refuse_warming(self):
        kernel = self.make_blocks_kernel()
        data = payload(THRESHOLD + 1)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        self.assertEqual(block.category, ALWAYS_COLD)
        # Тело уходит в своп фоновой операцией сразу при рождении; просьба «холодным» присоединяется к ней.
        outcome = await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertTrue(outcome.accepted, outcome)
        self.assertFalse(block.is_hot)
        self.assertEqual(len(self.swap_files()), 1)
        self.assertEqual(self.swap_dir_size(), THRESHOLD + 1)
        warm = await kernel.blocks.kernel_request_temperature_async(block, HOT)
        self.assertFalse(warm.accepted)
        self.assertIn('вечно холод', warm.reason)
        self.assertFalse(block.is_hot)
        self.assertIs(kernel.blocks.kernel_try_read_block_atomic(block, HEADER - 1, 2), NOT_IN_RAM)
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, 0, THRESHOLD + 1)), data)
        self.assert_no_warnings(kernel)

    async def test_huge_file_becomes_link_without_copying(self):
        kernel = self.make_blocks_kernel()
        data = payload(THRESHOLD + 500, seed=3)
        path = self.write_file('huge.bin', data)
        before = self.swap_dir_size()
        block = await kernel.blocks.kernel_create_block_from_file_async(path)
        self.assertEqual((block.category, block.is_hot, block.size), (ALWAYS_COLD, False, len(data)))
        self.assertEqual(self.swap_dir_size(), before, 'файл больше порога скопирован в своп — а должен быть ссылкой')
        use = kernel.blocks.kernel_is_file_used_by_block_atomic(path)
        self.assertEqual((use.used, use.kind), (True, 'link'))
        warm = await kernel.blocks.kernel_request_temperature_async(block, HOT)
        self.assertFalse(warm.accepted)
        self.assertEqual(bytes(kernel.blocks.kernel_try_read_block_atomic(block, 0, HEADER)), data[:HEADER])
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, 100, 5000)), data[100:5100])
        self.assert_no_warnings(kernel)

    async def test_small_file_is_copied_hot_or_cold_as_asked(self):
        kernel = self.make_blocks_kernel()
        data = payload(3000, seed=5)
        path = self.write_file('mid.bin', data)
        hot = await kernel.blocks.kernel_create_block_from_file_async(path)
        self.assertEqual((hot.category, hot.is_hot), (CHANGING, True))
        self.assertFalse(kernel.blocks.kernel_is_file_used_by_block_atomic(path).used)
        cold = await kernel.blocks.kernel_create_block_from_file_async(path, want_cold=True)
        self.assertEqual((cold.category, cold.is_hot), (CHANGING, False))
        self.assertEqual(len(self.swap_files()), 1, 'копия файла в своп — один своп-файл')
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(cold, 0, 3000)), data)
        self.assertEqual(bytes(kernel.blocks.kernel_try_read_block_atomic(hot, 0, 3000)), data)
        self.assert_no_warnings(kernel)

    async def test_block_from_swap_file_is_refused(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        swap_path = self.swap_path_of(block)
        self.assertTrue(os.path.isfile(swap_path))
        with self.assertRaises(BlockSourceError):
            await kernel.blocks.kernel_create_block_from_file_async(swap_path)
        stranger = os.path.join(self.swap_dir, 'stranger.bin')
        with open(stranger, 'wb') as f:
            f.write(payload(THRESHOLD + 10))
        with self.assertRaises(BlockSourceError):
            await kernel.blocks.kernel_create_block_from_file_async(stranger)
        self.assert_no_warnings(kernel)

    async def test_no_swap_dir_policy(self):
        """Своп выключен: вечно холодный из байт — отказ (`refuse`) либо горячий с предупреждением (`keep_hot`)."""
        kernel = self.make_blocks_kernel(block_swap_dir=None)
        with self.assertRaises(BlockSourceError):
            kernel.blocks.kernel_create_block_from_bytes_atomic(payload(THRESHOLD + 1))
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        outcome = await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertFalse(outcome.accepted)
        self.assertTrue(block.is_hot)
        kernel.shutdown()
        kernel = self.make_blocks_kernel(block_swap_dir=None, block_no_swap_policy='keep_hot')
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(THRESHOLD + 1))
        self.assertEqual((block.category, block.is_hot), (ALWAYS_COLD, True))
        self.assertEqual(len(self.notifications(kernel, code='blocks.no_swap_kept_hot')), 1)
        self.assert_no_warnings(kernel, allowed=('blocks.swap_disabled', 'blocks.no_swap_kept_hot'))

    async def test_category_is_frozen_and_temperature_argument_is_checked(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        with self.assertRaises(BlockCategoryError):
            await kernel.blocks.kernel_request_temperature_async(block, 'lukewarm')
        with self.assertRaises(AttributeError):
            block.category = ALWAYS_HOT
        self.assert_no_warnings(kernel)
