# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ §3 п.6 — чтение: в пределах шапки синхронно у холодного; через границу шапки — «не получилось» синхронно,
успех асинхронно; отмена асинхронного чтения — исключение отмены; результат — всегда readonly `memoryview`;
границы диапазона; статистика (арх 010 §5; вердикты 1.6 п.1–2)."""
import asyncio

from kernel.blocks import COLD, BlockRangeError, FullBody
from kernel.blocks.model import OPERATION_WARM
from tests._support import world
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
        self.assertIsNone(crossing, 'попытка не удалась — None (вердикт по S-14: один стиль «не нашёл»)')
        self.assertIsNone(kernel.blocks.kernel_try_read_block_atomic(block, HEADER, 1))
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
            world.sleep(WINDOW_DELAY)           # оснастка теста: тормозим внешний мир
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


class BeginReadTest(BlocksAsyncContractCase):
    """ТЗ 1.15ж, пакет 1.16 (старые-01): асинхронное чтение начинается одной атомарной операцией — байты из ОЗУ либо
    закреплённый файл; нагрев между попыткой из ОЗУ и закреплением невозможен по построению."""

    def _warm_by_commit(self, kernel, block, data):
        """Нагрев «в лоб» той же точкой смены температуры, что и такт: хранилище шапки → полное тело."""
        header = block._storage.get()
        self.assertTrue(kernel.blocks.kernel_commit_block_temperature_atomic(block, header, FullBody(data, header),
                                                                              OPERATION_WARM))
        self.assertTrue(block.is_hot)

    async def test_warming_between_the_try_and_the_pin_does_not_break_the_read(self):
        kernel = self.make_blocks_kernel()
        data = payload(CHUNK * 3, seed=12)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        self.assertTrue((await kernel.blocks.kernel_request_temperature_async(block, COLD)).changed)
        original = kernel.blocks.kernel_try_read_block_atomic
        warmed = []

        def try_then_warm(target, offset, size):
            result = original(target, offset, size)
            if result is None and not warmed:
                warmed.append(True)
                self._warm_by_commit(kernel, target, data)      # такт успел нагреть между попыткой и закреплением
            return result
        kernel.blocks.kernel_try_read_block_atomic = try_then_warm
        self.addCleanup(lambda: setattr(kernel.blocks, 'kernel_try_read_block_atomic', original))
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, 0, CHUNK * 3)), data)
        self.assertEqual(warmed, [], 'чтение не ходит в отдельную попытку: окна между попыткой и закреплением нет')
        self.assert_no_warnings(kernel)

    async def test_warming_after_begin_leaves_the_pinned_file_readable(self):
        kernel = self.make_blocks_kernel()
        data = payload(CHUNK * 3, seed=14)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        self.assertTrue((await kernel.blocks.kernel_request_temperature_async(block, COLD)).changed)
        view, hold_id, backing = kernel.blocks.kernel_begin_block_read_atomic(block, 0, CHUNK * 3)
        self.assertIsNone(view)
        self._warm_by_commit(kernel, block, data)                # нагрев после начала чтения: двойник под скоупом
        self.assertIsNone(kernel.blocks.kernel_detach_block_file_atomic(block), 'двойник закреплён чтением')
        self.assertTrue(world.exists(backing.path))
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, 0, CHUNK * 3)), data)
        kernel.blocks.kernel_release_block_file_atomic(hold_id)
        self.assertIs(kernel.blocks.kernel_detach_block_file_atomic(block), backing, 'после закрытия — снять можно')
        self.assert_no_warnings(kernel)

    async def test_begin_read_gives_bytes_or_a_pinned_file_in_one_operation(self):
        kernel = self.make_blocks_kernel()
        data = payload(CHUNK * 3, seed=13)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        view, hold_id, backing = kernel.blocks.kernel_begin_block_read_atomic(block, 0, CHUNK * 2)
        self.assertEqual((bytes(view), hold_id, backing), (data[:CHUNK * 2], None, None), 'горячий: байты, скоупа нет')
        self.assertTrue((await kernel.blocks.kernel_request_temperature_async(block, COLD)).changed)
        view, hold_id, backing = kernel.blocks.kernel_begin_block_read_atomic(block, 0, CHUNK * 2)
        self.assertIsNone(view)
        self.assertEqual(backing.path, self.swap_path_of(block))
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().held, 1, 'файл закреплён той же операцией')
        self.assertIsNone(kernel.blocks.kernel_detach_block_file_atomic(block), 'снять файл под чтением нельзя')
        kernel.blocks.kernel_release_block_file_atomic(hold_id)
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().held, 0)
        view, hold_id, backing = kernel.blocks.kernel_begin_block_read_atomic(block, 0, HEADER)
        self.assertEqual((bytes(view), hold_id), (data[:HEADER], None), 'шапка холодного — из ОЗУ, без скоупа')
        self.assert_no_warnings(kernel)
