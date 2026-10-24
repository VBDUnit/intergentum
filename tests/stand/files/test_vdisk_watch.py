# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд наблюдения за виртуальными дисками (ТЗ `TZ_kernel_fs_watcher` часть 2; решения владельца 24.10): наблюдатель
ФС ядра зовёт публичные `fs.watch.*` и `fs.tree.*`, модуль файлов затеняет их для путей на томах. Опроса нет: о своих
записях модуль узнаёт в обёртке маршрутизатора и отдаёт их одним событием `internal` с автором; запись в общий диск
из другого процесса видна по сдвигу поколения тома — событием `external`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import importlib
import types

from kernel.acts import names as act_names
from kernel.acts.results import ORIGIN_EXTERNAL, ORIGIN_INTERNAL
from kernel.file_watch.watcher import MODE_NATIVE
from tests._support import world
from tests._support.frames import as_module
from tests._support.waiting import wait_until_async
from tests.stand.files._support import MODULE, FilesStandCase

WRITE = act_names.FS_FILE_WRITE_ACT_NAME
RENAME = act_names.FS_FILE_RENAME_ACT_NAME
MKDIR = act_names.FS_DIR_CREATE_ACT_NAME
RMDIR = act_names.FS_DIR_DELETE_ACT_NAME
DELETE = act_names.FS_FILE_DELETE_ACT_NAME


class VdiskWatchStand(FilesStandCase):
    KERNEL_OVERRIDES = {'fs_watch_tick_ms': 50, 'fs_watch_poll_ms': 100}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.changes = []

    def shared(self):
        return importlib.import_module(f'modules.{MODULE}.vdisk_shared')

    async def record(self, change):
        self.changes.append(change)

    def watch(self, path, recursive=True):
        with as_module('watcher'):
            watcher = self.kernel.file_watch.kernel_create_fs_watcher_atomic(path, recursive)
            watcher.on_change += self.record
        return watcher

    async def started(self, watcher):
        self.assertTrue(await wait_until_async(lambda: watcher.mode != 'starting'))
        await asyncio.sleep(0.2)

    def seen(self, predicate):
        return [(c.kind, c.path, c.origin, c.author_module) for c in self.changes if predicate(c)]

    async def test_our_writes_on_a_disk_come_once_as_internal_with_author(self):
        with as_module(MODULE):
            await self.shared().create(name='/pub', size=2 * 1024 * 1024)
        watcher = self.watch('/pub')
        await self.started(watcher)
        self.assertEqual(watcher.mode, MODE_NATIVE, 'путь на томе — затенённое нативное наблюдение')
        with as_module('tester'):
            self.act(MKDIR).run('/pub/src', True)
            self.act(WRITE).run('/pub/src/a.txt', b'one')
            self.act(WRITE).run('/pub/src/a.txt', b'two!')
            self.act(RENAME).run('/pub/src/a.txt', '/pub/src/b.txt')
            self.act(DELETE).run('/pub/src/b.txt')
        await wait_until_async(lambda: any(c.kind == 'deleted' for c in self.changes))
        await asyncio.sleep(0.3)
        kinds = [(c.kind, c.path) for c in self.changes]
        self.assertIn(('created', '/pub/src'), kinds)
        self.assertIn(('created', '/pub/src/a.txt'), kinds)
        self.assertIn(('modified', '/pub/src/a.txt'), kinds)
        self.assertIn(('renamed', '/pub/src/b.txt'), kinds)
        self.assertIn(('deleted', '/pub/src/b.txt'), kinds)
        self.assertTrue(all(c.origin == ORIGIN_INTERNAL and c.author_module == 'tester' for c in self.changes),
                        self.changes)
        renamed = [c for c in self.changes if c.kind == 'renamed'][0]
        self.assertEqual(renamed.old_path, '/pub/src/a.txt')

    async def test_recursive_delete_on_a_disk_is_one_internal_event(self):
        with as_module(MODULE):
            await self.shared().create(name='/tree', size=2 * 1024 * 1024)
        with as_module('tester'):
            self.act(MKDIR).run('/tree/a/b', True)
            self.act(WRITE).run('/tree/a/b/c.txt', b'x')
        watcher = self.watch('/tree')
        await self.started(watcher)
        with as_module('tester'):
            self.act(RMDIR).run('/tree/a', True)
        await wait_until_async(lambda: bool(self.changes))
        await asyncio.sleep(0.3)
        self.assertEqual(self.seen(lambda c: True), [('deleted', '/tree/a', ORIGIN_INTERNAL, 'tester')])

    async def test_write_from_another_process_is_external(self):
        """Общий диск пишет другой процесс: этот видит запись по сдвигу поколения тома — `external` без автора."""
        from modules.files.acts import vdisk_host
        from modules.files.lib.vbdisk import DiskConfig, VirtualDisk
        vdisk_host.install()
        foreign = VirtualDisk.create(DiskConfig(size_bytes=2 * 1024 * 1024, name='watchforeign'))
        self.addCleanup(foreign.destroy)
        foreign.format_fs(label='FOREIGN')
        offer = {'name': '/far', 'mount': '/far', 'library': 'watchforeign', 'visible': True, 'encryption': 'on',
                 'shading': False, 'handle': foreign.handle.to_dict(), 'key': foreign.export_key()}
        with as_module(MODULE):
            await self.shared().on_wave(types.SimpleNamespace(kind='files.vdisk_created', payload=offer,
                                                              source='uplink'))
        watcher = self.watch('/far')
        await self.started(watcher)
        foreign.fs.write_file('/OUTSIDE.TXT', b'from another process')
        self.assertTrue(await wait_until_async(lambda: bool(self.changes), seconds=5))
        await asyncio.sleep(0.3)
        self.assertEqual([(c.kind, c.origin, c.author_module) for c in self.changes],
                         [('created', ORIGIN_EXTERNAL, None)])
        self.assertEqual(self.changes[0].path.casefold(), '/far/outside.txt')
        self.changes.clear()
        with as_module('tester'):
            self.act(WRITE).run('/far/ours.txt', b'ours')
        await wait_until_async(lambda: bool(self.changes))
        await asyncio.sleep(1.5)                       # сверка поколения прошла и не выдала нашу запись второй раз
        self.assertEqual(self.seen(lambda c: True), [('created', '/far/ours.txt', ORIGIN_INTERNAL, 'tester')])

    async def test_disk_and_real_folder_watched_side_by_side(self):
        with as_module(MODULE):
            await self.shared().create(name='/side', size=2 * 1024 * 1024)
        real = world.abspath(self.tmp_dir('vdisk-watch-real-'))
        disk_watcher = self.watch('/side')
        real_watcher = self.watch(real)
        await self.started(disk_watcher)
        await self.started(real_watcher)
        with as_module('tester'):
            self.act(WRITE).run('/side/v.txt', b'v')
            self.act(WRITE).run(real + '/r.txt', b'r')
        await wait_until_async(lambda: len(self.changes) >= 2)
        await asyncio.sleep(0.3)
        paths = sorted(c.path for c in self.changes)
        self.assertEqual(paths, sorted(['/side/v.txt', self.kernel.file_watch.normalize(real + '/r.txt')]))
        self.assertTrue(all(c.origin == ORIGIN_INTERNAL for c in self.changes))
        self.assertEqual({c.author_module for c in self.changes}, {'tester'}, 'автор — вызывающий акт, не затенитель')

    async def test_tree_walk_on_a_disk(self):
        with as_module(MODULE):
            await self.shared().create(name='/walk', size=8 * 1024 * 1024)
        with as_module('tester'):
            self.act(MKDIR).run('/walk/d', True)
            for i in range(600):
                self.act(WRITE).run(f'/walk/d/f{i:03}.txt', b'1')
            talon = self.act(act_names.FS_TREE_BEGIN_ACT_NAME).run('/walk', True, True).value
            batches = []
            while batch := self.act(act_names.FS_TREE_NEXT_ACT_NAME).run(talon).value:
                batches.append(batch)
            self.act(act_names.FS_TREE_FINISH_ACT_NAME).run(talon)
        self.assertEqual([len(b) for b in batches], [512, 89])
        entries = [entry for batch in batches for entry in batch]
        self.assertEqual(entries[0].path, 'd')
        self.assertTrue(entries[0].is_dir)
        self.assertIsNotNone(entries[1].modified)


class VdiskWatchVisibilityStand(FilesStandCase):
    """Решения владельца 24.10: наблюдатель ядра принимает путь диска с буквой (`Ъ:` — стартовый общий) и зовёт акты от
    имени активности создания — видит приватный диск агента так же, как сам агент."""
    KERNEL_OVERRIDES = {'fs_watch_tick_ms': 50, 'fs_watch_poll_ms': 100}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.changes = []

    async def record(self, change):
        self.changes.append(change)

    async def test_letter_disk_is_watched(self):
        with as_module('watcher'):
            watcher = self.kernel.file_watch.kernel_create_fs_watcher_atomic('Ъ:/', True)
            watcher.on_change += self.record
        self.assertTrue(await wait_until_async(lambda: watcher.mode != 'starting'))
        self.assertEqual(watcher.mode, MODE_NATIVE)
        with as_module('tester'):
            self.act(WRITE).run('Ъ:\\letter.txt', b'1')
        self.assertTrue(await wait_until_async(lambda: bool(self.changes)))
        await asyncio.sleep(0.2)
        self.assertEqual([(c.kind, c.path, c.origin) for c in self.changes],
                         [('created', 'Ъ:/letter.txt', ORIGIN_INTERNAL)])

    async def test_private_disk_is_seen_by_a_watcher_created_in_the_agent(self):
        from tests._support.frames import as_activity
        vdisks = importlib.import_module(f'modules.{MODULE}.vdisks')
        with as_module(MODULE):
            vdisks.create('/own', 2 * 1024 * 1024, sort=vdisks.PRIVATE, owner=self.root)
        with as_activity('watcher', self.root, self.room_id):
            watcher = self.kernel.file_watch.kernel_create_fs_watcher_atomic('/own', True)
            watcher.on_change += self.record
        self.assertTrue(await wait_until_async(lambda: watcher.mode != 'starting'))
        self.assertEqual(watcher.mode, MODE_NATIVE, 'приватный диск виден от имени агента-хозяина')
        with as_activity('tester', self.root, self.room_id):
            self.act(WRITE).run('/own/mine.txt', b'1')
        self.assertTrue(await wait_until_async(lambda: bool(self.changes)))
        await asyncio.sleep(0.2)
        self.assertEqual([(c.kind, c.path, c.origin, c.author_activity) for c in self.changes],
                         [('created', '/own/mine.txt', ORIGIN_INTERNAL, self.root.value)])
