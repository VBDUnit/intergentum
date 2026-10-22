# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ §3 п.9 — `fs.*` и менеджер блоков: своп-файл закрыт для `fs.*`; блок-ссылка на своп → отказ; «используется
ли файл» — истина для ссылки и во время чтения при создании; запись в файл под ссылкой — предупреждение или
отказ по настройке (концепт 010 «Работа с файловой системой и блоки»; арх 040 §6.2; вердикт 1.6 п.7)."""
import os

from kernel.acts import KIND_BARE, KIND_WRAPPED
from kernel.blocks import COLD, BlockLinkedFileError, BlockSourceError, BlockSwapFileError
from tests._support import world
from tests.contract.kernel.block_manager._support import (BlocksAsyncContractCase, THRESHOLD, as_module, payload)

#: Файловые акты ядра, трогающие содержимое файлов, — обёрнутые (обёртка спрашивает менеджер блоков).
GUARDED = ('fs.file.read', 'fs.file.write', 'fs.file.append', 'fs.file.rename', 'fs.file.delete',
           'fs.file.session.open', 'fs.binary.read', 'fs.binary.write', 'fs.binary.append', 'fs.binary.patch',
           'fs.binary.probe', 'fs.binary.hash', 'fs.binary.scan_signature', 'fs.binary.check_filled',
           'fs.binary.stream_read.begin', 'fs.binary.stream_write.begin', 'fs.file.read_async', 'fs.file.write_async')


def passthrough_read(path, *, original):
    """Затеняющее тело «как есть»: путь — оригиналу ядра целиком (с его обёрткой)."""
    return original(path)


async def passthrough_read_async(path, *, original):
    return await original(path)


def passthrough_wrapper(path, *, call_body, raise_external_touched, original):
    """Маршрутизатор затенителя: реальный путь — оригинал ядра целиком из обёртки, своё тело не зовётся."""
    return original(path)


def own_body(path):
    return b'virtual'


class FsIntegrationTest(BlocksAsyncContractCase):
    async def test_content_acts_are_wrapped(self):
        kernel = self.make_blocks_kernel()
        with as_module('user'):
            for name in GUARDED:
                self.assertEqual(kernel.acts.kernel_get_act_atomic(name).kind, KIND_WRAPPED, name)
            for name in ('fs.file.info', 'fs.file.exists', 'fs.dir.list', 'fs.drive.list'):
                self.assertNotEqual(kernel.acts.kernel_get_act_atomic(name).kind, KIND_WRAPPED, name)
        self.assert_no_warnings(kernel)

    async def test_swap_file_is_closed_to_fs_acts(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        swap_path = self.swap_path_of(block)
        stranger = os.path.join(self.swap_dir, 'stranger.bin')
        with as_module('user'):
            get = kernel.acts.kernel_get_act_atomic
            for path in (swap_path, stranger):
                with self.assertRaises(BlockSwapFileError):
                    get('fs.file.read').run(path)
                with self.assertRaises(BlockSwapFileError):
                    get('fs.file.write').run(path, b'x')
                with self.assertRaises(BlockSwapFileError):
                    get('fs.binary.read').run(path, 0, 10)
                with self.assertRaises(BlockSwapFileError):
                    get('fs.file.session.open').run(path, 'read')
                with self.assertRaises(BlockSwapFileError):
                    await get('fs.file.read_async').run_async(path)
            with self.assertRaises(BlockSwapFileError):
                get('fs.file.rename').run(swap_path, os.path.join(self.files_dir, 'stolen.bin'))
            with self.assertRaises(BlockSwapFileError):
                get('fs.file.delete').run(swap_path)
            # Метаданные — не содержимое: без отказа.
            self.assertTrue(get('fs.file.exists').run(swap_path).value)
        self.assertTrue(world.exists(swap_path))
        self.assertFalse(world.exists(stranger))
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, 0, 1000)), payload(1000))
        use = kernel.blocks.kernel_is_file_used_by_block_atomic(swap_path)
        self.assertEqual((use.used, use.kind), (True, 'swap'))
        self.assert_no_warnings(kernel)

    async def test_swap_file_stays_closed_through_a_shadow(self):
        """Находка 22.10: затенение подставляло затенителю голое тело акта ядра, и обёртка ядра (защита своп-файла)
        пропадала у всех потребителей. Оригинал — акт целиком: из тела и из обёртки затенителя своп закрыт."""
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        swap_path = self.swap_path_of(block)
        with as_module('shadowy'):
            kernel.acts.kernel_shadow_act_atomic('fs.file.read', passthrough_read, kind=KIND_BARE)
            kernel.acts.kernel_shadow_act_atomic('fs.file.read_async', passthrough_read_async, kind=KIND_BARE)
            kernel.acts.kernel_shadow_act_atomic('fs.binary.probe', own_body, wrapper=passthrough_wrapper)
        with as_module('user'):
            get = kernel.acts.kernel_get_act_atomic
            with self.assertRaises(BlockSwapFileError):
                get('fs.file.read').run(swap_path)
            with self.assertRaises(BlockSwapFileError):
                await get('fs.file.read_async').run_async(swap_path)
            with self.assertRaises(BlockSwapFileError):
                get('fs.binary.probe').run(swap_path)
            plain = self.write_file('plain.bin', b'hello')
            self.assertEqual(get('fs.file.read').run(plain).value, b'hello', 'обычный файл читается сквозь затенение')
        self.assert_no_warnings(kernel)

    async def test_link_on_swap_file_is_refused(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(THRESHOLD + 1))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        with self.assertRaises(BlockSourceError):
            await kernel.blocks.kernel_create_block_from_file_async(self.swap_path_of(block))
        self.assert_no_warnings(kernel)

    async def test_linked_file_write_warns_by_default_and_refuses_by_setting(self):
        kernel = self.make_blocks_kernel()
        data = payload(THRESHOLD + 10)
        path = self.write_file('linked.bin', data)
        block = await kernel.blocks.kernel_create_block_from_file_async(path)
        with as_module('user'):
            get = kernel.acts.kernel_get_act_atomic
            self.assertEqual(get('fs.file.read').run(path).value, data)     # чтение файла под ссылкой — свободно
            self.assertEqual(len(self.notifications(kernel, code='blocks.linked_file_write')), 0)
            get('fs.file.append').run(path, b'tail')
        self.assertEqual(len(self.notifications(kernel, code='blocks.linked_file_write')), 1)
        self.assertEqual(world.getsize(path), len(data) + 4, 'при warn тело зовётся')
        self.assert_no_warnings(kernel, allowed=('blocks.linked_file_write',))
        kernel.shutdown()
        kernel = self.make_blocks_kernel(block_linked_file_write='refuse')
        path = self.write_file('linked2.bin', data)
        block = await kernel.blocks.kernel_create_block_from_file_async(path)
        with as_module('user'):
            get = kernel.acts.kernel_get_act_atomic
            with self.assertRaises(BlockLinkedFileError):
                get('fs.file.append').run(path, b'tail')
            with self.assertRaises(BlockLinkedFileError):
                get('fs.file.delete').run(path)
            with self.assertRaises(BlockLinkedFileError):
                get('fs.file.rename').run(path, path + '.moved')
            with self.assertRaises(BlockLinkedFileError):
                get('fs.file.session.open').run(path, 'write')
            self.assertEqual(get('fs.file.session.open').run(path, 'read').value.__class__, str)
        self.assertEqual(world.getsize(path), len(data))
        self.assertTrue(block.is_hot is False)
        self.assert_no_warnings(kernel)

    async def test_file_is_reported_used_while_being_read_for_creation(self):
        kernel = self.make_blocks_kernel()
        path = self.write_file('mid.bin', payload(3000))
        seen = []

        def ask(event_payload):
            use = kernel.blocks.kernel_is_file_used_by_block_atomic(path)
            seen.append((use.used, use.kind))
            return None
        self.on_act(kernel, 'block.warm', ask, phase='after', sync='async')
        block = await kernel.blocks.kernel_create_block_from_file_async(path)
        self.assertTrue(seen)
        self.assertTrue(all(entry == (True, 'reading') for entry in seen), seen)
        self.assertFalse(kernel.blocks.kernel_is_file_used_by_block_atomic(path).used)
        self.assertTrue(block.is_hot)
        self.assert_no_warnings(kernel)

    async def test_file_use_requires_absolute_path(self):
        kernel = self.make_blocks_kernel()
        with self.assertRaises(ValueError):
            kernel.blocks.kernel_is_file_used_by_block_atomic('relative/path.bin')
        self.assertFalse(kernel.blocks.kernel_is_file_used_by_block_atomic(os.path.join(self.files_dir, 'nope')).used)
        self.assert_no_warnings(kernel)
