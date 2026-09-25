# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ §3 п.6 — чтение: в пределах шапки синхронно у холодного; через границу шапки — «не получилось» синхронно,
успех асинхронно; отмена асинхронного чтения — исключение отмены; результат — всегда readonly `memoryview`;
границы диапазона; статистика (арх 010 §5; вердикты 1.6 п.1–2)."""
import asyncio
import time

from kernel.blocks import COLD, NOT_IN_RAM, BlockRangeError
from tests.contract.kernel.block_manager._support import (BlocksAsyncContractCase, CHUNK, HEADER, payload)

#: Задержка каждого окна чтения в тесте отмены: 20 мс × 16 окон — чтение заведомо переживёт отмену.
WINDOW_DELAY = 0.02


class ReadingTest(BlocksAsyncContractCase):
    async def test_header_reads_are_sync_on_cold_block_and_boundary_crossing_is_not(self):
        kernel = self.make_blocks_kernel()
        data = payload(2000, seed=7)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        inside = kernel.blocks.kernel_try_read_block_atomic(block, 0, HEADER)
        self.assertEqual(bytes(inside), data[:HEADER])
        self.assertEqual(bytes(kernel.blocks.kernel_try_read_block_atomic(block, HEADER - 4, 4)), data[HEADER - 4:HEADER])
        crossing = kernel.blocks.kernel_try_read_block_atomic(block, HEADER - 4, 8)
        self.assertIs(crossing, NOT_IN_RAM)
        self.assertFalse(crossing)                       # ложный признак, но не None и не пустые байты
        self.assertIsNot(crossing, None)
        self.assertNotEqual(crossing, b'')
        self.assertIs(kernel.blocks.kernel_try_read_block_atomic(block, HEADER, 1), NOT_IN_RAM)
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, HEADER - 4, 8)), data[HEADER - 4:HEADER + 4])
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, 0, 2000)), data)
        self.assert_no_warnings(kernel)

    async def test_result_is_always_readonly_memoryview(self):
        kernel = self.make_blocks_kernel()
        data = payload(2000, seed=8)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        for view in (kernel.blocks.kernel_try_read_block_atomic(block, 0, 10),
                     kernel.blocks.kernel_try_read_block_atomic(block, 500, 100),
                     await kernel.blocks.kernel_read_block_async(block, 500, 100)):
            self.assertIsInstance(view, memoryview)
            self.assertTrue(view.readonly)
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        for view in (kernel.blocks.kernel_try_read_block_atomic(block, 0, 10),
                     await kernel.blocks.kernel_read_block_async(block, 500, 100)):
            self.assertIsInstance(view, memoryview)
            self.assertTrue(view.readonly)
        empty = kernel.blocks.kernel_try_read_block_atomic(block, 1000, 0)
        self.assertIsInstance(empty, memoryview)
        self.assertEqual(len(empty), 0)
        self.assert_no_warnings(kernel)

    async def test_hot_read_is_a_reference_not_a_copy(self):
        kernel = self.make_blocks_kernel()
        data = payload(2000)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        view = kernel.blocks.kernel_try_read_block_atomic(block, 0, 2000)
        self.assertIs(view.obj, block.debug_snapshot()['body'], 'горячий блок отдаёт ссылку на своё тело')
        self.assert_no_warnings(kernel)

    async def test_range_errors(self):
        # Предел разового чтения не ниже порога вечной холодности (валидация настроек): блок в 2000 байт при
        # пороге 1500 — вечно холодный, читается асинхронно; ошибки диапазона одинаковы для обоих путей.
        kernel = self.make_blocks_kernel(block_max_read_bytes=1500, block_always_cold_threshold=1500)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(2000))
        for offset, size in ((-1, 10), (0, -1), (1995, 10), (2001, 0), (0, 1501)):
            with self.subTest(offset=offset, size=size):
                with self.assertRaises(BlockRangeError):
                    kernel.blocks.kernel_try_read_block_atomic(block, offset, size)
                with self.assertRaises(BlockRangeError):
                    await kernel.blocks.kernel_read_block_async(block, offset, size)
        self.assertEqual(len(await kernel.blocks.kernel_read_block_async(block, 0, 1500)), 1500)
        self.assert_no_warnings(kernel)

    async def test_async_read_cancellation_raises_and_closes_file(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(CHUNK * 16, seed=3))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        windows = []
        finished = []

        def slow_window(event_payload):
            windows.append(1)
            time.sleep(WINDOW_DELAY)           # оснастка теста: тормозим внешний мир
            return None

        def note_finish(event_payload):
            finished.append(1)
            return None
        self.on_act(kernel, 'block.read.next', slow_window, phase='after', sync='async')
        self.on_act(kernel, 'block.read.finish', note_finish, phase='after')
        task = asyncio.ensure_future(kernel.blocks.kernel_read_block_async(block, 0, CHUNK * 16))
        while len(windows) < 2:
            await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertLess(len(windows), 16, 'чтение дочитало всё, отмена не сработала')
        self.assertEqual(finished, [1], 'файл не закрыт после отмены')
        # Блок цел: следующее чтение работает.
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, 0, CHUNK * 16)),
                         payload(CHUNK * 16, seed=3))
        self.assert_no_warnings(kernel)

    async def test_reads_go_to_statistics_of_changing_blocks_only(self):
        kernel = self.make_blocks_kernel()
        small = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(HEADER))
        medium = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        for _ in range(3):
            kernel.blocks.kernel_try_read_block_atomic(small, 0, 10)
            kernel.blocks.kernel_try_read_block_atomic(medium, 0, 10)
        await kernel.blocks.kernel_read_block_async(medium, 0, 10)
        self.assertEqual(medium.debug_snapshot()['reads'], 4)
        self.assertIsNone(small.debug_snapshot()['reads'])
        self.assert_no_warnings(kernel)

    async def test_async_read_of_hot_block_finishes_without_awaiting_acts(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        acts = []
        self.on_act(kernel, 'block.stat', lambda p: acts.append(p.act) or None, phase='before')
        self.on_act(kernel, 'block.read.begin', lambda p: acts.append(p.act) or None, phase='before', sync='async')
        await kernel.blocks.kernel_read_block_async(block, 0, 1000)
        self.assertEqual(acts, [], 'горячий блок читается синхронным путём, без единого акта')
        self.assert_no_warnings(kernel)
