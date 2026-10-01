# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Помощники тел встроенных актов `fs.*` и `block.*` — один модуль (ревизия 1.1–1.10, этап 8, F-09; арх 041 §2:
тело — функция без замыканий, общий модуль-помощник замыканий не создаёт)."""
import os
import tempfile

from kernel.acts.builtin import _shared, block, fs
from tests.contract.kernel.acts_manager._support import ActsAsyncContractCase, as_module

SHARED = ('check_path', 'check_bytes', 'diag', 'deadline_sanity', 'open_at', 'read_window')


class BuiltinSharedHelpersTest(ActsAsyncContractCase):
    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp(prefix='fmaos-shared-')
        self.addCleanup(lambda: __import__('shutil').rmtree(self.dir, ignore_errors=True))

    def test_domains_import_the_same_helpers(self):
        for name in SHARED:
            with self.subTest(name=name):
                self.assertTrue(callable(getattr(_shared, name)))
        for module in (fs, block):
            for name in ('_path', '_diag', '_deadline_sanity', '_open_at', '_read_window'):
                self.assertFalse(hasattr(module, name), f'{module.__name__}.{name} — своя копия помощника')
            self.assertIs(module.diag, _shared.diag)
            self.assertIs(module.check_path, _shared.check_path)
            self.assertIs(module.deadline_sanity, _shared.deadline_sanity)

    async def test_missing_file_and_existing_file_diagnosed_identically(self):
        kernel = self.make_acts_kernel()
        get = kernel.acts.kernel_get_act_atomic
        missing = os.path.join(self.dir, 'missing.bin')
        existing = os.path.join(self.dir, 'existing.bin')
        with as_module('user'):
            get('fs.file.write').run(existing, b'data')
            with self.assertRaises(FileNotFoundError) as fs_error:
                get('fs.file.read').run(missing)
            with self.assertRaises(FileExistsError) as exists_error:
                get('fs.file.write').run(existing, b'x', False)
        with self.assertRaises(FileNotFoundError) as block_error:
            await get('block.read.begin').run_async(missing, 0, 4, 2)
        self.assertEqual(str(fs_error.exception), str(block_error.exception))
        self.assertEqual(str(fs_error.exception), f'файл не найден: {missing}')
        self.assertEqual(str(exists_error.exception), f'уже существует: {existing}')
        self.assertIsInstance(_shared.diag(FileExistsError(), 'p'), FileExistsError)

    async def test_windows_read_by_block_and_fs_are_the_same_bytes(self):
        kernel = self.make_acts_kernel()
        get = kernel.acts.kernel_get_act_atomic
        path = os.path.join(self.dir, 'data.bin')
        payload = bytes(range(256)) * 3
        with as_module('user'):
            get('fs.file.write').run(path, payload)
            self.assertEqual(get('fs.binary.read').run(path, 100, 50).value, payload[100:150])
            talon = (await get('fs.binary.stream_read.begin').run_async(path, 64)).value
            fs_windows = []
            while (piece := (await get('fs.binary.stream_read.next').run_async(talon)).value) is not None:
                fs_windows.append(piece)
            await get('fs.binary.stream_read.finish').run_async(talon)
        self.assertEqual((await get('block.warm').run_async(path, 100, 50)).value, payload[100:150])
        talon = (await get('block.read.begin').run_async(path, 0, len(payload), 64)).value
        block_windows = []
        while (piece := (await get('block.read.next').run_async(talon)).value) is not None:
            block_windows.append(piece)
        get('block.read.finish').run(talon)
        self.assertEqual(block_windows, fs_windows)
        self.assertEqual(b''.join(block_windows), payload)
