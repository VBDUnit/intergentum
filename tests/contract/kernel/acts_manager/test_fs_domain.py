# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Встроенный домен `fs.*`/`fs.binary.*` (041_builtin): тела через конвейер, сессии и потоки через карантин."""
import datetime
import os

from kernel.acts import ActNotRegisteredError, TalonError
from tests._support import world
from tests.contract.kernel.acts_manager._support import (ActsAsyncContractCase, ActsContractCase, KIND_BARE,
                                                         KIND_WRAPPED, as_module)


class ScanSignatureTest(ActsContractCase):
    """ТЗ 1.15ж, пакет 4.14 (R-01, N-03): поиск сигнатуры идёт окнами с перекрытием «длина сигнатуры − 1» — файл не
    читается в память целиком, а вхождение на стыке окон не теряется; обратный поиск без `start` начинает с конца."""

    def setUp(self):
        super().setUp()
        from kernel.acts.builtin import fs as fs_acts
        self.window = fs_acts.CHUNK_SIZE
        self.path = os.path.join(self.tmp_dir(), 'scan-1992.bin')
        self.signature = b'\x19\x92\x09\x05'
        # Вхождения: на стыке первого и второго окна, внутри второго и последнее — у конца файла (больше двух окон).
        self.hits = [self.window - 2, self.window + 905, 2 * self.window + 1992]
        data = bytearray(2 * self.window + 1992 + len(self.signature))
        for hit in self.hits:
            data[hit:hit + len(self.signature)] = self.signature
        world.write_bytes(self.path, bytes(data))
        self.kernel = self.make_acts_kernel()

    def _scan(self, *args):
        with as_module('user'):
            return self.kernel.acts.kernel_get_act_atomic('fs.binary.scan_signature').run(self.path, self.signature,
                                                                                    *args).value

    def test_forward_finds_every_hit_across_window_borders(self):
        self.assertEqual(self._scan(9), self.hits)
        self.assertEqual(self._scan(1, True, self.hits[0] + 1), [self.hits[1]], '`start` — первая позиция поиска')

    def test_backward_without_start_begins_at_the_end(self):
        self.assertEqual(self._scan(9, False), list(reversed(self.hits)))
        self.assertEqual(self._scan(1, False, self.hits[1]), [self.hits[1]], 'назад — с `start` включительно')

    def test_mask_matches_across_window_borders(self):
        self.assertEqual(self._scan(9, True, None, b'\xff\x00\x00\xff'), self.hits)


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


class LinkInfoTest(ActsAsyncContractCase):
    """`fs.file.link_info` (письмо №7 пачки A сессии модулей, вердикт архитектора 20.10 — в ядро): сведения об имени
    без разыменования ссылок — вид имени и число имён файла; имени нет — `None`."""

    def setUp(self):
        super().setUp()
        self.dir = self.tmp_dir()
        self.file = os.path.join(self.dir, 'report-1992.txt')
        world.write_bytes(self.file, b'0905')
        self.kernel = self.make_acts_kernel()

    def _info(self, path):
        with as_module('user'):
            return self.kernel.acts.kernel_get_act_atomic('fs.file.link_info').run(path).value

    def test_kinds_and_names(self):
        from kernel.acts import results
        bridge = os.path.join(self.dir, 'bridge')
        world.symlink(self.file, bridge)
        twin = os.path.join(self.dir, 'twin.txt')
        self.assertEqual(self._info(self.file), (results.LINK_KIND_FILE, 1))
        world.hard_link(self.file, twin)
        info = self._info(self.file)
        self.assertIs(type(info), results.LinkInfo)
        self.assertEqual((info.kind, info.links), (results.LINK_KIND_FILE, 2))
        self.assertEqual(self._info(bridge).kind, results.LINK_KIND_SYMLINK, 'ссылка не разыменовывается')
        self.assertEqual(self._info(self.dir).kind, results.LINK_KIND_DIR)
        with as_module('user'):
            self.assertTrue(self.kernel.acts.kernel_get_act_atomic('fs.file.info').run(bridge).value.is_file,
                            '`fs.file.info` по-прежнему разыменовывает')

    def test_windows_junction_is_a_link_and_a_cloud_placeholder_is_not(self):
        """Windows: точка соединения (`mklink /J`) — `S_ISLNK` ложно, это точка повторной обработки с тегом
        «имя-заместитель»: ссылка. Облачная заглушка OneDrive — тоже точка повторной обработки, но тег без этого бита:
        сам файл. Стенд не на Windows — проверяется разбор сведений `lstat`, как их отдаёт Windows."""
        import stat
        import types
        from kernel.acts.builtin import fs
        reparse = stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_DIRECTORY

        def windows(mode, attributes, tag):
            return types.SimpleNamespace(st_mode=mode, st_nlink=1, st_file_attributes=attributes, st_reparse_tag=tag)

        self.assertTrue(fs._is_link(windows(stat.S_IFDIR | 0o777, reparse, 0xA0000003)), 'точка соединения')
        self.assertTrue(fs._is_link(windows(stat.S_IFLNK | 0o777, stat.FILE_ATTRIBUTE_REPARSE_POINT, 0xA000000C)))
        self.assertFalse(fs._is_link(windows(stat.S_IFREG | 0o666, stat.FILE_ATTRIBUTE_REPARSE_POINT, 0x9000001A)),
                         'облачная заглушка OneDrive')
        self.assertFalse(fs._is_link(windows(stat.S_IFDIR | 0o777, stat.FILE_ATTRIBUTE_DIRECTORY, 0)))
        self.assertFalse(fs._is_link(types.SimpleNamespace(st_mode=stat.S_IFDIR | 0o777)), 'POSIX: полей Windows нет')

    def test_missing_name_is_none(self):
        self.assertIsNone(self._info(os.path.join(self.dir, 'нет такого')))
        self.assertIsNone(self._info(os.path.join(self.file, 'внутри файла')))

    def test_registration_and_async_twin(self):
        acts = self.kernel.acts
        for name in ('fs.file.link_info', 'fs.file.link_info_async'):
            act = acts.kernel_get_act_atomic(name)
            self.assertEqual(act.kind, KIND_BARE)
            self.assertEqual(tuple(act.categories), ('filesystem', 'local'))

    async def test_async_twin_answers_the_same(self):
        with as_module('user'):
            result = await self.kernel.acts.kernel_get_act_atomic('fs.file.link_info_async').run_async(self.file)
        self.assertEqual(result.value, self._info(self.file))


class ReadProtectedTest(ActsContractCase):
    """`fs.binary.read_protected` (решение владельца 04.11): маленький файл целиком по одному дескриптору — проверка
    «обычный файл, не больше max_size» и чтение без окна между ними; хеш и число имён в ответе."""

    def setUp(self):
        super().setUp()
        self.dir = self.tmp_dir()
        self.kernel = self.make_acts_kernel()

    def _read(self, path, max_size):
        with as_module('user'):
            return self.kernel.acts.kernel_get_act_atomic('fs.binary.read_protected').run(path, max_size).value

    def test_small_regular_file_is_read_with_hash_and_names(self):
        import hashlib
        path = os.path.join(self.dir, 'font.ttf')
        world.write_bytes(path, b'font-bytes')
        found = self._read(path, 64)
        self.assertEqual(found['data'], b'font-bytes')
        self.assertEqual(found['size'], 10)
        self.assertEqual(found['names'], 1)
        self.assertEqual(found['sha256'], hashlib.sha256(b'font-bytes').hexdigest())
        world.hard_link(path, os.path.join(self.dir, 'twin.ttf'))
        self.assertEqual(self._read(path, 64)['names'], 2)

    def test_too_big_directory_and_fifo_are_refused(self):
        path = os.path.join(self.dir, 'big.ttf')
        world.write_bytes(path, b'x' * 100)
        with self.assertRaises(OSError):
            self._read(path, 99)
        with self.assertRaises(OSError):
            self._read(self.dir, 1000)
        if world.can_make_fifo():
            fifo = os.path.join(self.dir, 'pipe.ttf')
            world.make_fifo(fifo)
            with self.assertRaises(OSError):
                self._read(fifo, 1000)        # открытие не виснет: неблокирующее, затем отказ «не обычный файл»


class ReadProtectedCeilingTest(ActsContractCase):
    """Потолок ядра `fs_read_protected_max_bytes` (решение владельца 04.11): аргумент max_size его не поднимает."""

    def test_kernel_ceiling_wins_over_the_argument(self):
        directory = self.tmp_dir()
        path = os.path.join(directory, 'big.ttf')
        world.write_bytes(path, b'x' * 300)
        kernel = self.make_acts_kernel(fs_read_protected_max_bytes=200)
        with as_module('user'):
            act = kernel.acts.kernel_get_act_atomic('fs.binary.read_protected')
            with self.assertRaises(OSError):
                act.run(path, 10 ** 9)
            world.write_bytes(path, b'x' * 100)
            self.assertEqual(act.run(path, 10 ** 9).value['size'], 100)


class ReadProtectedHashTest(ActsContractCase):
    """Перечитывание и сверка хеша (решение владельца 04.11): содержимое, сменившееся между первым и вторым чтением
    при тех же размере и времени, — отказ."""

    def test_content_changed_between_reads_is_refused(self):
        from unittest import mock
        from kernel.acts.builtin import fs as fs_acts
        path = os.path.join(self.tmp_dir(), 'font.ttf')
        world.write_bytes(path, b'AAAA')
        answers = iter((b'AAAA', b'', b'BBBB', b''))
        with mock.patch.object(fs_acts.os, 'read', side_effect=lambda fd, n: next(answers)):
            with self.assertRaises(OSError):
                fs_acts.binary_read_protected(path, 64)
