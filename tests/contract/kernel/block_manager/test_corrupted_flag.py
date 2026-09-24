# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ §3 п.3–5 — флаг «ошибочный»: метода снятия нет; `raise` → исключение у обоих чтений; `warn` → чтение с
предупреждением; отпечаток до/после (подмена `block.stat`, изменение файла между окнами); переклассификация
ошибочного при `warn` и размере > порога (концепт 010 «Меры защиты»; арх 010 §4–§5)."""
import os

from kernel.blocks import ALWAYS_COLD, CHANGING, COLD, HOT, BlockCorruptedError
from kernel.events import HandlerResult
from tests.contract.kernel.block_manager._support import (BlocksAsyncContractCase, BlocksContractCase, HEADER,
                                                          THRESHOLD, payload)

#: Имена, которых у блока и менеджера быть не должно: снять флаг нельзя никому (концепт 010).
FORBIDDEN_NAMES = ('clear_corrupted', 'reset_corrupted', 'uncorrupt', 'unmark_corrupted', 'set_corrupted',
                   'kernel_clear_block_corrupted_atomic', 'kernel_uncorrupt_block_atomic',
                   'kernel_reset_block_corrupted_atomic')


class NoClearMethodTest(BlocksContractCase):
    def test_there_is_no_way_to_clear_the_flag(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        for owner in (block, kernel.blocks, type(block), type(kernel.blocks)):
            for name in FORBIDDEN_NAMES:
                self.assertFalse(hasattr(owner, name), f'{type(owner).__name__}.{name} существовать не должно')
            suspicious = [n for n in dir(owner) if 'corrupt' in n.casefold()
                          and any(part in ('clear', 'reset', 'uncorrupt', 'unmark', 'unset', 'unflag', 'heal')
                                  for part in n.casefold().strip('_').split('_'))]
            self.assertEqual(suspicious, [], f'подозрительные имена у {type(owner).__name__}')
        kernel.blocks.kernel_mark_block_corrupted_atomic(block, 'тест')
        self.assertTrue(block.is_corrupted)
        self.assertEqual(block.corruption_reason, 'тест')
        with self.assertRaises(AttributeError):
            block.is_corrupted = False
        # Повторная пометка не меняет причину и не шумит второй раз.
        kernel.blocks.kernel_mark_block_corrupted_atomic(block, 'ещё раз')
        self.assertEqual(block.corruption_reason, 'тест')
        self.assertEqual(len(self.notifications(kernel, code='blocks.corrupted')), 1)
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted',))


class ReactionTest(BlocksAsyncContractCase):
    async def test_raise_reaction_both_reads_raise(self):
        kernel = self.make_blocks_kernel(block_corrupted_reaction='raise')
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        kernel.blocks.kernel_mark_block_corrupted_atomic(block, 'файл подменён')
        with self.assertRaises(BlockCorruptedError) as caught:
            kernel.blocks.kernel_try_read_block_atomic(block, 0, 10)
        self.assertIn('файл подменён', str(caught.exception))
        with self.assertRaises(BlockCorruptedError):
            await kernel.blocks.kernel_read_block_async(block, 0, 10)
        # Метаинформация доступна всегда.
        self.assertEqual((block.size, block.category, block.is_hot), (1000, CHANGING, True))
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted',))

    async def test_warn_reaction_reads_with_warning_limited_per_tick(self):
        kernel = self.make_blocks_kernel(block_corrupted_reaction='warn', block_corrupted_warnings_per_tick=2)
        data = payload(1000)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        kernel.blocks.kernel_mark_block_corrupted_atomic(block, 'файл подменён')
        for _ in range(5):
            self.assertEqual(bytes(kernel.blocks.kernel_try_read_block_atomic(block, 0, 10)), data[:10])
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, 0, 10)), data[:10])
        self.assertEqual(len(self.notifications(kernel, code='blocks.read_of_corrupted')), 2)
        await kernel.blocks.kernel_run_swap_cycle_async()
        kernel.blocks.kernel_try_read_block_atomic(block, 0, 10)
        self.assertEqual(len(self.notifications(kernel, code='blocks.read_of_corrupted')), 3)
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted', 'blocks.read_of_corrupted'))


class FingerprintTest(BlocksAsyncContractCase):
    async def _cold_block(self, kernel, size=3000, seed=1):
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(size, seed))
        outcome = await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertTrue(outcome.changed, outcome)
        return block

    async def test_fingerprint_mismatch_before_read_marks_corrupted(self):
        """Дамми-`block.stat` (подмена результата обработчиком) отвечает другим размером → флаг взведён."""
        kernel = self.make_blocks_kernel(block_corrupted_reaction='raise')
        block = await self._cold_block(kernel)
        calls = []

        def lie(event_payload):
            calls.append(event_payload.result)
            size, mtime = event_payload.result
            return HandlerResult.substitute(result=(size + 1, mtime))
        self.on_act(kernel, 'block.stat', lie, phase='after')
        with self.assertRaises(BlockCorruptedError):
            await kernel.blocks.kernel_read_block_async(block, HEADER, 100)
        self.assertTrue(block.is_corrupted)
        self.assertIn('размер', block.corruption_reason)
        self.assertEqual(len(calls), 1, 'после расхождения «до» к файлу не обращаются')
        self.assertEqual(len(self.notifications(kernel, code='blocks.corrupted')), 1)
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted',))

    async def test_change_between_windows_is_caught_by_the_check_after(self):
        """Файл меняется, пока читают (после первого окна) — ловит проверка «после»; данные не выдаются при `raise`."""
        kernel = self.make_blocks_kernel(block_corrupted_reaction='raise')
        block = await self._cold_block(kernel, size=3000)
        swap_path = self.swap_path_of(block)
        touched = []

        def grow_file(event_payload):
            if not touched:
                touched.append(True)
                with open(swap_path, 'ab') as f:      # оснастка теста: внешний мир напрямую разрешён тестам
                    f.write(b'x')
            return None
        self.on_act(kernel, 'block.read.next', grow_file, phase='after', sync='async')
        with self.assertRaises(BlockCorruptedError):
            await kernel.blocks.kernel_read_block_async(block, 0, 3000)
        self.assertTrue(block.is_corrupted)
        self.assertEqual(touched, [True])
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted',))

    async def test_change_between_windows_under_warn_returns_data_and_flag(self):
        kernel = self.make_blocks_kernel(block_corrupted_reaction='warn')
        data = payload(3000, seed=6)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        swap_path = self.swap_path_of(block)
        touched = []

        def grow_file(event_payload):
            if not touched:
                touched.append(True)
                with open(swap_path, 'ab') as f:
                    f.write(b'x')
            return None
        self.on_act(kernel, 'block.read.next', grow_file, phase='after', sync='async')
        view = await kernel.blocks.kernel_read_block_async(block, 0, 3000)
        self.assertEqual(bytes(view), data)
        self.assertTrue(block.is_corrupted)
        self.assertEqual(len(self.notifications(kernel, code='blocks.read_of_corrupted')), 1)
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted', 'blocks.read_of_corrupted'))

    async def test_missing_file_marks_corrupted_with_reason(self):
        kernel = self.make_blocks_kernel(block_corrupted_reaction='raise')
        block = await self._cold_block(kernel)
        os.remove(self.swap_path_of(block))
        with self.assertRaises(BlockCorruptedError):
            await kernel.blocks.kernel_read_block_async(block, HEADER, 10)
        self.assertTrue(block.is_corrupted)
        self.assertIn('отсутствует', block.corruption_reason)
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted',))

    async def test_linked_file_is_fingerprinted_too(self):
        kernel = self.make_blocks_kernel(block_corrupted_reaction='raise')
        path = self.write_file('linked.bin', payload(THRESHOLD + 100))
        block = await kernel.blocks.kernel_create_block_from_file_async(path)
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, HEADER, 10)),
                         payload(THRESHOLD + 100)[HEADER:HEADER + 10])
        with open(path, 'ab') as f:
            f.write(b'tail')
        with self.assertRaises(BlockCorruptedError):
            await kernel.blocks.kernel_read_block_async(block, HEADER, 10)
        self.assertTrue(block.is_corrupted)
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted',))


class ReclassificationTest(BlocksAsyncContractCase):
    async def test_corrupted_block_grown_past_threshold_becomes_always_cold_under_warn(self):
        kernel = self.make_blocks_kernel(block_corrupted_reaction='warn')
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        kernel.blocks.kernel_mark_block_corrupted_atomic(block, 'тест: файл переписан')
        with open(self.swap_path_of(block), 'ab') as f:
            f.write(payload(THRESHOLD))          # файл стал больше порога вечной холодности
        outcome = await kernel.blocks.kernel_request_temperature_async(block, HOT)
        self.assertFalse(outcome.accepted)
        self.assertEqual(block.category, ALWAYS_COLD)
        self.assertFalse(block.is_hot)
        self.assertEqual(len(self.notifications(kernel, code='blocks.reclassified')), 1)
        again = await kernel.blocks.kernel_request_temperature_async(block, HOT)
        self.assertFalse(again.accepted)
        self.assertIn('вечно холод', again.reason)
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted',))

    async def test_corrupted_block_is_never_warmed_under_raise(self):
        kernel = self.make_blocks_kernel(block_corrupted_reaction='raise')
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        kernel.blocks.kernel_mark_block_corrupted_atomic(block, 'тест')
        outcome = await kernel.blocks.kernel_request_temperature_async(block, HOT)
        self.assertFalse(outcome.accepted)
        self.assertIn('ошибоч', outcome.reason)
        self.assertEqual(block.category, CHANGING)
        self.assertFalse(block.is_hot)
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted',))

    async def test_corrupted_block_within_threshold_warms_under_warn(self):
        kernel = self.make_blocks_kernel(block_corrupted_reaction='warn')
        data = payload(1000)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        kernel.blocks.kernel_mark_block_corrupted_atomic(block, 'тест')
        outcome = await kernel.blocks.kernel_request_temperature_async(block, HOT)
        self.assertTrue(outcome.accepted and outcome.changed, outcome)
        self.assertTrue(block.is_hot)
        self.assertEqual(bytes(kernel.blocks.kernel_try_read_block_atomic(block, 0, 1000)), data)
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted', 'blocks.read_of_corrupted'))

    async def test_swap_of_corrupted_block_is_dropped_under_raise(self):
        """Вердикт 4: при `raise` менеджер вправе выбросить своп-файл ошибочного блока; файл под ссылкой — нет."""
        kernel = self.make_blocks_kernel(block_corrupted_reaction='raise')
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        swap_path = self.swap_path_of(block)
        kernel.blocks.kernel_mark_block_corrupted_atomic(block, 'тест')
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertFalse(os.path.exists(swap_path))
        self.assertEqual(len(self.notifications(kernel, code='blocks.corrupted_swap_dropped')), 1)
        with self.assertRaises(BlockCorruptedError):
            await kernel.blocks.kernel_read_block_async(block, HEADER, 10)
        path = self.write_file('linked.bin', payload(THRESHOLD + 100))
        link = await kernel.blocks.kernel_create_block_from_file_async(path)
        kernel.blocks.kernel_mark_block_corrupted_atomic(link, 'тест')
        await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertTrue(os.path.exists(path), 'файл под блоком-ссылкой трогать нельзя никогда')
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted',))
