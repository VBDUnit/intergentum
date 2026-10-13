# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенный домен `fs.*`/`fs.binary.*` (041_builtin): тела через конвейер, сессии и потоки через карантин."""
import datetime
import os

from kernel.acts import ActNotRegisteredError, TalonError
from tests.contract.kernel.acts_manager._support import (ActsAsyncContractCase, ActsContractCase, KIND_BARE,
                                                         KIND_WRAPPED, as_module)


class FsDomainTest(ActsContractCase):
    def setUp(self):
        super().setUp()
        self.dir = self.tmp_dir()

    def test_file_dir_and_binary_acts(self):
        kernel = self.make_acts_kernel()
        get = kernel.acts.kernel_get_act_atomic
        path = os.path.join(self.dir, 'a.bin')
        with as_module('user'):
            self.assertFalse(get('fs.file.exists').run(path).value)
            self.assertEqual(get('fs.file.write').run(path, b'hello').value, 5)
            self.assertEqual(get('fs.file.append').run(path, b' world').value, 6)
            self.assertEqual(get('fs.file.read').run(path).value, b'hello world')
            info = get('fs.file.info').run(path).value
            self.assertEqual(info.size, 11)
            for stamp in (info.modified, info.created):
                # Второе ревью, S-02: время файла — `datetime` с поясом, как любое время в системе; наносекундный
                # отпечаток для менеджера блоков — отдельный акт `block.stat`.
                self.assertIsInstance(stamp, datetime.datetime)
                self.assertIsNotNone(stamp.tzinfo)
            self.assertEqual(get('fs.binary.read').run(path, 6, 3).value, b'wor')
            self.assertEqual(get('fs.binary.patch').run(path, 0, b'HELLO').value, 5)
            self.assertEqual(get('fs.binary.probe').run(path, 5).value, b'HELLO')
            self.assertEqual(get('fs.binary.scan_signature').run(path, b'o', 5).value, [7])
            self.assertEqual(get('fs.binary.scan_signature').run(path, b'w\x00r', 1, True, 0, b'\xff\x00\xff').value, [6])
            self.assertFalse(get('fs.binary.check_filled').run(path, 0).value)
            self.assertEqual(len(get('fs.binary.hash').run(path, 'sha256').value), 64)
            listing = get('fs.dir.list').run(self.dir).value
            self.assertEqual([e.name for e in listing], ['a.bin'])
            sub = os.path.join(self.dir, 'sub', 'deep')
            get('fs.dir.create').run(sub, True)
            self.assertTrue(get('fs.file.exists').run(sub).value)
            get('fs.dir.delete').run(os.path.join(self.dir, 'sub'), True)
            for flag in (True, False):                       # ТЗ 1.15ж, пакет 3.4 (R-02): путь проверяется в обеих ветвях
                with self.assertRaises(ValueError):
                    get('fs.dir.create').run('', flag)
                with self.assertRaises(ValueError):
                    get('fs.dir.delete').run('', flag)
            moved = os.path.join(self.dir, 'b.bin')
            get('fs.file.rename').run(path, moved)
            get('fs.file.delete').run(moved)
            self.assertFalse(get('fs.file.exists').run(moved).value)
            with self.assertRaises(FileNotFoundError):
                get('fs.file.read').run(moved)
            self.assertGreaterEqual(len(get('fs.drive.list').run().value), 1)
        for act in kernel.acts.kernel_find_acts_atomic('fs.*', max_results=100):
            # Акты, трогающие содержимое файлов, — обёрнутые (обёртка спрашивает менеджер блоков, заход 1.6);
            # метаданные и папки — голые.
            self.assertIn(act.kind, (KIND_BARE, KIND_WRAPPED), act.name)
            self.assertTrue(act.is_kernel_act, act.name)
            self.assertIn('filesystem', act.categories)
        self.assert_no_warnings(kernel)

    def test_file_session_via_quarantine_talons(self):
        kernel = self.make_acts_kernel()
        get = kernel.acts.kernel_get_act_atomic
        path = os.path.join(self.dir, 's.bin')
        with as_module('user'):
            talon = get('fs.file.session.open').run(path, 'write').value
            self.assertIsInstance(talon, str)
            get('fs.file.session.write').run(talon, b'0123456789')
            get('fs.file.session.flush').run(talon)
            self.assertEqual(get('fs.file.session.tell').run(talon).value, 10)
            get('fs.file.session.truncate').run(talon, 6)
            get('fs.file.session.close').run(talon)
            with self.assertRaises(TalonError):
                get('fs.file.session.tell').run(talon)
            talon = get('fs.file.session.open').run(path, 'read').value
            self.assertEqual(get('fs.file.session.seek').run(talon, 2, 0).value, 2)
            self.assertEqual(get('fs.file.session.read').run(talon, 3).value, b'234')
        with as_module('other'), self.assertRaises(TalonError):
            get('fs.file.session.read').run(talon, 1)
        with as_module('user'):
            get('fs.file.session.close').run(talon)
        self.assert_no_warnings(kernel)


class FsStreamTest(ActsAsyncContractCase):
    async def test_stream_write_then_read(self):
        kernel = self.make_acts_kernel()
        kernel.kernel_attach_event_loop_non_atomic()
        get = kernel.acts.kernel_get_act_atomic
        directory = self.tmp_dir()
        path = os.path.join(directory, 'stream.bin')
        with as_module('user'):
            talon = (await get('fs.binary.stream_write.begin').run_async(path, True)).value
            for chunk in (b'aaa', b'bbb', b'cc'):
                await get('fs.binary.stream_write.next').run_async(talon, chunk)
            await get('fs.binary.stream_write.finish').run_async(talon)
            talon = (await get('fs.binary.stream_read.begin').run_async(path, 4)).value
            chunks = []
            while True:
                chunk = (await get('fs.binary.stream_read.next').run_async(talon)).value
                if chunk is None:
                    break
                chunks.append(chunk)
            await get('fs.binary.stream_read.finish').run_async(talon)
        self.assertEqual(chunks, [b'aaab', b'bbcc'])
        # Асинхронные двойники (041_builtin «Классы синхронности»): то же тело, тот же результат, класс async.
        with as_module('user'):
            self.assertEqual((await get('fs.file.read_async').run_async(path)).value, b'aaabbbcc')
            talon = (await get('fs.file.session.open_async').run_async(path, 'read')).value
            self.assertEqual((await get('fs.file.session.read_async').run_async(talon, 4)).value, b'aaab')
            await get('fs.file.session.close_async').run_async(talon)
        sync_names = {a.name for a in kernel.acts.kernel_find_acts_atomic('fs.*', max_results=200)
                      if a.sync == 'sync'}
        async_names = {a.name for a in kernel.acts.kernel_find_acts_atomic('fs.*', max_results=200)
                       if a.sync == 'async'}
        self.assertEqual({f'{n}_async' for n in sync_names} | {n for n in async_names if 'stream' in n}, async_names)
        self.assertFalse(kernel.acts.has_quarantine('user'))       # карантин — у владельца акта (ядро), не у зовущего
        self.assertTrue(kernel.acts.has_quarantine('kernel'))
        with self.assertRaises(ActNotRegisteredError):
            get('fs.volume.create')
        self.assert_no_warnings(kernel)
