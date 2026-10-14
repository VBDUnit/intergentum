# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ §3 п.7 — кусочный хеш: при включении пересчитываются только задетые куски (счётчик); выше потолка
таблица не ведётся; расхождение куска — флаг (концепт 010 «Проверка хеша файла»; вердикты 1.6 п.4, п.9)."""

from kernel.blocks import COLD, BlockCorruptedError
from tests._support import world
from tests.contract.kernel.block_manager._support import (BlocksAsyncContractCase, CHUNK, THRESHOLD, payload)


class ChunkHashTest(BlocksAsyncContractCase):
    async def test_only_touched_chunks_are_checked(self):
        kernel = self.make_blocks_kernel(block_hash_check=True)
        size = CHUNK * 4 + 100                       # пять кусков, последний неполный
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(size, seed=2))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertEqual(block.debug_snapshot()['hashes'], 5)
        base = kernel.blocks.kernel_get_swap_state_atomic().hash_checks
        await kernel.blocks.kernel_read_block_async(block, CHUNK + 10, 50)
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().hash_checks - base, 1)
        await kernel.blocks.kernel_read_block_async(block, CHUNK - 5, 10)
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().hash_checks - base, 3)
        await kernel.blocks.kernel_read_block_async(block, 0, size)
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().hash_checks - base, 8)
        self.assertFalse(block.is_corrupted)
        self.assert_no_warnings(kernel)

    async def test_hash_is_off_by_default(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(CHUNK * 3))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertIsNone(block.debug_snapshot()['hashes'])
        await kernel.blocks.kernel_read_block_async(block, 0, CHUNK * 3)
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().hash_checks, 0)
        self.assert_no_warnings(kernel)

    async def test_above_ceiling_only_fingerprint(self):
        kernel = self.make_blocks_kernel(block_hash_check=True, block_hash_max_size=CHUNK * 2)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(CHUNK * 3))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertIsNone(block.debug_snapshot()['hashes'])
        path = self.write_file('big.bin', payload(THRESHOLD + 10))
        link = await kernel.blocks.kernel_create_block_from_file_async(path)
        self.assertIsNone(link.debug_snapshot()['hashes'])
        await kernel.blocks.kernel_read_block_async(block, 0, CHUNK * 3)
        await kernel.blocks.kernel_read_block_async(link, 0, 200)
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().hash_checks, 0)
        self.assert_no_warnings(kernel)

    async def test_linked_file_gets_a_table_within_ceiling_and_same_size_change_is_caught(self):
        """Подмена байт с сохранением размера и времени изменения — слепая зона отпечатка; хеш её закрывает."""
        kernel = self.make_blocks_kernel(block_hash_check=True, block_corrupted_reaction='raise')
        data = bytearray(payload(THRESHOLD + CHUNK, seed=4))
        path = self.write_file('big.bin', bytes(data))
        link = await kernel.blocks.kernel_create_block_from_file_async(path)
        self.assertEqual(link.debug_snapshot()['hashes'], (THRESHOLD + CHUNK + CHUNK - 1) // CHUNK)
        stat = world.stat(path)
        data[CHUNK + 7] ^= 0xFF
        with world.open_file(path, 'r+b') as f:
            f.seek(CHUNK + 7)
            f.write(bytes([data[CHUNK + 7]]))
        world.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))     # тот же размер, то же время изменения
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(link, 0, CHUNK)), bytes(data[:CHUNK]))
        with self.assertRaises(BlockCorruptedError):
            await kernel.blocks.kernel_read_block_async(link, CHUNK, 10)
        self.assertTrue(link.is_corrupted)
        self.assertIn('хеш', link.corruption_reason)
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted',))

    async def test_warm_verifies_chunks_and_refuses_torn_body(self):
        kernel = self.make_blocks_kernel(block_hash_check=True, block_corrupted_reaction='warn')
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(CHUNK * 3, seed=5))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        swap_path = self.swap_path_of(block)
        stat = world.stat(swap_path)
        with world.open_file(swap_path, 'r+b') as f:
            f.seek(CHUNK * 2 + 3)
            f.write(b'\x00\x01\x02')
        world.utime(swap_path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        from kernel.blocks import HOT
        outcome = await kernel.blocks.kernel_request_temperature_async(block, HOT)
        self.assertFalse(outcome.changed, outcome)
        self.assertFalse(block.is_hot, 'рваное тело в ОЗУ не устанавливается никогда')
        self.assertTrue(block.is_corrupted)
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted', 'blocks.warm_failed'))
