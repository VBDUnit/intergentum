# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Скоуп использования тела (вердикт архитектора, заход 1.11г): снаружи его открывают для чанка; внутри менеджер
закрепляет его за конкретным представлением тела — своп-файлом, который есть у блока в момент открытия. Пока
скоуп открыт, этот файл не удаляется: ни со смертью блока, ни по бюджету двойников, ни у ошибочного под `raise`;
изменённый двойник под скоупом не переписывается на месте, а уходит в новый файл. Память скоуп не держит — это
забота сборщика. Скоуп — на конкретный файл, не на все своп-файлы системы: глобального удержания больше нет.
Собственное асинхронное чтение менеджера держит файл на время чтения само. Скоуп, закрытый сборщиком мусора, а
не владельцем, — WARNING `blocks.hold_leaked`."""
import gc
import os

from kernel.blocks import COLD, HOT, BlockStateError
from kernel.blocks.model import PLACEMENT_IN_MEMORY, PLACEMENT_OWN_FILE
from tests.contract.kernel.block_manager._support import BlocksAsyncContractCase, CHUNK, THRESHOLD, payload

#: Размер блока для тестов: несколько окон чтения, заведомо больше шапки.
SIZE = CHUNK * 3


class BodyHoldTest(BlocksAsyncContractCase):
    async def cold_block(self, kernel, seed=1, size=SIZE):
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(size, seed))
        outcome = await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertTrue(outcome.changed, outcome)
        return block

    async def test_hold_pins_the_file_of_this_block_only(self):
        kernel = self.make_blocks_kernel()
        held_block = await self.cold_block(kernel, seed=1)
        other = await self.cold_block(kernel, seed=2)
        held_path, other_path = self.swap_path_of(held_block), self.swap_path_of(other)
        hold = kernel.blocks.kernel_hold_block_file_atomic(held_block)
        self.assertEqual(hold.path, held_path)
        self.assertTrue(hold.active)
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().held, 1)
        del held_block, other
        gc.collect()
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertTrue(os.path.exists(held_path), 'файл под скоупом живёт и после смерти блока')
        self.assertFalse(os.path.exists(other_path), 'скоуп — на свой файл: чужой своп-файл убран как обычно')
        use = kernel.blocks.kernel_is_file_used_by_block_atomic(held_path)
        self.assertTrue(use.used and use.kind == 'swap', 'пока файл не удалён, для fs.* он остаётся свопом ядра')
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().tombstones, 1, 'отложенное удаление — надгробие')
        hold.release()
        self.assertFalse(hold.active)
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().held, 0)
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertFalse(os.path.exists(held_path), 'после закрытия скоупа уборка догнала')
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().tombstones, 0)
        self.assert_no_warnings(kernel)

    async def test_hold_survives_twin_budget_and_corrupted_drop(self):
        kernel = self.make_blocks_kernel(block_swap_twin_budget=0, block_corrupted_reaction='raise')
        twin = await self.cold_block(kernel, seed=3)
        corrupt = await self.cold_block(kernel, seed=4)
        twin_hold = kernel.blocks.kernel_hold_block_file_atomic(twin)
        corrupt_hold = kernel.blocks.kernel_hold_block_file_atomic(corrupt)
        twin_path, corrupt_path = twin_hold.path, corrupt_hold.path
        self.assertTrue((await kernel.blocks.kernel_request_temperature_async(twin, HOT)).changed)
        with open(corrupt_path, 'ab') as f:                       # оснастка: файл изменён снаружи
            f.write(b'!')
        stat = os.stat(corrupt_path)
        os.utime(corrupt_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000))
        with self.assertRaises(Exception):
            await kernel.blocks.kernel_read_block_async(corrupt, 0, SIZE)
        self.assertTrue(corrupt.is_corrupted)
        for _ in range(2):
            await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertTrue(os.path.exists(twin_path), 'двойник под скоупом не удаляется бюджетом')
        self.assertTrue(os.path.exists(corrupt_path), 'своп-файл ошибочного под скоупом не выбрасывается')
        twin_hold.release()
        corrupt_hold.release()
        for _ in range(2):
            await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertFalse(os.path.exists(twin_path))
        self.assertFalse(os.path.exists(corrupt_path))
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted', 'blocks.read_of_corrupted', 'blocks.file_changed'))

    async def test_hold_on_a_body_in_memory_pins_nothing(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(SIZE, 5))
        hold = kernel.blocks.kernel_hold_block_file_atomic(block)
        self.assertIsNone(hold.path, 'тело в памяти: файла нет, держать нечего — память держит сборщик')
        self.assertTrue(hold.active)
        self.assertTrue((await kernel.blocks.kernel_request_temperature_async(block, COLD)).changed)
        path = self.swap_path_of(block)
        del block
        gc.collect()
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertFalse(os.path.exists(path), 'файл, появившийся после открытия скоупа, скоупом не закреплён')
        hold.release()
        self.assert_no_warnings(kernel)

    async def test_changed_twin_under_hold_goes_to_a_new_file(self):
        kernel = self.make_blocks_kernel()
        block = await self.cold_block(kernel, seed=6)
        hold = kernel.blocks.kernel_hold_block_file_atomic(block)
        old_path = hold.path
        self.assertTrue((await kernel.blocks.kernel_request_temperature_async(block, HOT)).changed)
        with open(old_path, 'ab') as f:                           # оснастка: двойник изменён снаружи
            f.write(b'!')
        stat = os.stat(old_path)
        os.utime(old_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000))
        self.assertTrue((await kernel.blocks.kernel_request_temperature_async(block, COLD)).changed)
        new_path = self.swap_path_of(block)
        self.assertNotEqual(new_path, old_path, 'под скоупом изменённый двойник не переписывается на месте')
        self.assertTrue(os.path.exists(old_path))
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, 0, SIZE)), payload(SIZE, 6))
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertTrue(os.path.exists(old_path), 'старый файл живёт, пока скоуп открыт')
        hold.release()
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertFalse(os.path.exists(old_path), 'старый файл убран после закрытия скоупа')
        self.assertTrue(os.path.exists(new_path))
        self.assert_no_warnings(kernel, allowed=('blocks.swap_twin_changed',))

    async def test_release_twice_is_an_error_and_with_form_closes(self):
        kernel = self.make_blocks_kernel()
        block = await self.cold_block(kernel, seed=7)
        with kernel.blocks.kernel_hold_block_file_atomic(block) as hold:
            self.assertTrue(hold.active)
            self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().held, 1)
        self.assertFalse(hold.active)
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().held, 0)
        with self.assertRaises(BlockStateError):
            hold.release()
        self.assert_no_warnings(kernel)

    async def test_hold_closed_by_the_garbage_collector_is_reported(self):
        kernel = self.make_blocks_kernel()
        block = await self.cold_block(kernel, seed=8)
        path = self.swap_path_of(block)
        hold = kernel.blocks.kernel_hold_block_file_atomic(block)
        del hold
        gc.collect()
        del block
        gc.collect()
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(len(self.notifications(kernel, code='blocks.hold_leaked')), 1,
                         'скоуп закрыл сборщик, а не владелец — ошибки не молчат')
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().held, 0)
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertFalse(os.path.exists(path), 'утёкший скоуп не держит файл вечно')
        self.assert_no_warnings(kernel, allowed=('blocks.hold_leaked',))

    async def test_own_async_read_holds_the_file_while_reading(self):
        """Чтение холодного блока идёт из файла окнами; между окнами такт мог бы нагреть блок и удалить двойник —
        менеджер держит файл сам, без скоупа вызывающего (концепт 010: внутри системы — автоматически)."""
        kernel = self.make_blocks_kernel()
        block = await self.cold_block(kernel, seed=9)
        seen = []

        def during_window(event_payload):
            seen.append((kernel.blocks.kernel_get_swap_state_atomic().held,
                         kernel.blocks.kernel_detach_block_file_atomic(block)))
            return None
        self.on_act(kernel, 'block.read.next', during_window, phase='after', sync='async')
        data = await kernel.blocks.kernel_read_block_async(block, 0, SIZE)
        self.assertEqual(bytes(data), payload(SIZE, 9))
        self.assertGreaterEqual(len(seen), 2)
        self.assertTrue(all(held == 1 and detached is None for held, detached in seen),
                        f'во время чтения файл удержан и снять его нельзя: {seen}')
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().held, 0, 'после чтения удержания нет')
        self.assertIsNotNone(self.swap_path_of(block), 'файл остался при блоке: снять его во время чтения не дали')
        self.assert_no_warnings(kernel)

    async def test_global_hold_of_all_swap_files_no_longer_exists(self):
        kernel = self.make_blocks_kernel()
        self.assertFalse(hasattr(kernel.blocks, 'kernel_hold_swap_files_atomic'))
        self.assertFalse(hasattr(kernel.blocks, 'kernel_release_swap_files_atomic'))


class HoldConsistencyTest(BlocksAsyncContractCase):
    """ТЗ 1.15ж, пакет 1.16 (старые-02, старые-03): скоуп несёт расположение тела, вычисленное той же атомарной
    операцией, — охлаждение между «открыть скоуп» и «спросить расположение» не разводит их; два блока-ссылки на один
    файл, умершие под скоупом, оба отпускают свои записи."""

    async def test_hold_carries_the_location_of_the_same_operation(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(SIZE, 7))
        hold = kernel.blocks.kernel_hold_block_file_atomic(block)
        self.assertEqual(hold.location.placement, PLACEMENT_IN_MEMORY)
        self.assertIsNone(hold.path, 'тело в памяти — держать нечего')
        self.assertTrue((await kernel.blocks.kernel_request_temperature_async(block, COLD)).changed)
        later = kernel.blocks.kernel_get_block_body_location_atomic(block)
        self.assertEqual(later.placement, PLACEMENT_OWN_FILE, 'после охлаждения тело в файле')
        self.assertEqual(hold.location.placement, PLACEMENT_IN_MEMORY,
                         'расположение у скоупа — то, что было при его открытии: путь скоупа = путь расположения')
        self.assertEqual(hold.location.path, hold.path)
        hold.release()
        cold_hold = kernel.blocks.kernel_hold_block_file_atomic(block)
        self.assertEqual((cold_hold.location.placement, cold_hold.location.path), (PLACEMENT_OWN_FILE, cold_hold.path))
        cold_hold.release()
        self.assert_no_warnings(kernel)

    async def test_two_link_blocks_on_one_file_dead_under_a_hold_both_let_go(self):
        kernel = self.make_blocks_kernel()
        path = self.write_file('shared.bin', payload(THRESHOLD + 500, seed=11))
        first = await kernel.blocks.kernel_create_block_from_file_async(path)
        second = await kernel.blocks.kernel_create_block_from_file_async(path)
        hold = kernel.blocks.kernel_hold_block_file_atomic(first)
        self.assertEqual(hold.path, path)
        del first, second
        gc.collect()
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertTrue(kernel.blocks.kernel_is_file_used_by_block_atomic(path).used, 'под скоупом ссылки живут')
        hold.release()
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertFalse(kernel.blocks.kernel_is_file_used_by_block_atomic(path).used,
                         'обе отложенные записи сняты: второе откладывание не затёрло первое')
        self.assertEqual(kernel.blocks.kernel_get_swap_state_atomic().tombstones, 0)
        self.assert_no_warnings(kernel)


class ShutdownReleasesDeferredTest(BlocksAsyncContractCase):
    """ТЗ 1.15ж, пакет 2.13 (старые-19): при завершении ядра отложенные под скоупом файлы снимаются тоже — скоупы
    никому не нужны; лок ОС на чужой файл не держится до выхода процесса."""

    async def test_link_under_an_open_hold_is_unlinked_at_shutdown(self):
        kernel = self.make_blocks_kernel()
        path = self.write_file('held_at_exit.bin', payload(THRESHOLD + 509, seed=5))
        block = await kernel.blocks.kernel_create_block_from_file_async(path)
        hold = kernel.blocks.kernel_hold_block_file_atomic(block)
        del block
        gc.collect()
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertTrue(kernel.blocks.kernel_is_file_used_by_block_atomic(path).used, 'под скоупом ссылка отложена')
        disposed = []
        original = kernel.blocks._dispose_file
        kernel.blocks._dispose_file = lambda backing, key: (disposed.append(backing.path), original(backing, key))
        kernel.shutdown()
        self.assertIn(path, disposed, 'отложенная ссылка снята при завершении, несмотря на открытый скоуп')
        self.assertFalse(kernel.blocks._links.contains(path))
        del hold
