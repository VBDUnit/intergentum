# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Наблюдатель файловой системы ядра (ТЗ `TZ_kernel_fs_watcher` часть 1; решения владельца 24.10): обход `fs.tree.*`
пачками, публичное наблюдение `fs.watch.*` с видом событий и одним экземпляром inotify на процесс, учёт «записи в
полёте» в обёртке файловых актов, объект наблюдателя (`on_change`, владелец, эхо, запасной режим, потолки).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import errno
import os
import unittest

from kernel.acts import names as act_names
from kernel.acts.errors import ActVetoedError
from kernel.acts.results import (ORIGIN_EXTERNAL, ORIGIN_INTERNAL, WATCH_CREATED, WATCH_DELETED, WATCH_MODIFIED,
                                 WATCH_RENAMED, WATCH_RESCAN, WatchEvent)
from kernel.events import FORM_SYNC, HandlerResult
from kernel.file_watch.errors import FileWatchLimitError, FileWatchOwnerError
from kernel.file_watch.watcher import MODE_NATIVE, MODE_POLLING
from tests._support import world
from tests._support.frames import as_module
from tests.contract.kernel.data_units._support import UnitsAsyncContractCase

TICK_MS = 40
POLL_MS = 80
LINUX = world.PLATFORM.startswith('linux')
#: Корень, о котором затеняющий тестовый слой сообщает (тела затенения — без замыканий: только глобалы модуля).
SHADOW_ROOT = ['']


async def _shadow_next_rescan(talon, *, original):
    await original(talon)
    return (WatchEvent(SHADOW_ROOT[0], WATCH_RESCAN, None),)


async def _shadow_next_internal(talon, *, original):
    await original(talon)
    return (WatchEvent(os.path.join(SHADOW_ROOT[0], 'virtual.txt'), WATCH_CREATED, False, None, ORIGIN_INTERNAL,
                       'gamma', None),)


async def _shadow_begin_refuses(path, recursive=False, *, original):
    raise OSError(errno.ENOTSUP, 'нативного наблюдения нет (тестовое затенение)', path)


#: Активность, от имени которой затеняющий слой увидел вызов `fs.watch.begin`.
SEEN_ACTIVITY = []


async def _shadow_begin_records_activity(path, recursive=False, *, original):
    from kernel.action_context import action_context_snapshot
    SEEN_ACTIVITY.append(next((f.activity for f in reversed(action_context_snapshot()) if f.activity is not None), None))
    return await original(path, recursive)


def _veto_write(payload):
    if payload.act == act_names.FS_FILE_WRITE_ACT_NAME:
        return HandlerResult.veto('тестовое вето записи')
    return None


class _Base(UnitsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_units_kernel(fs_watch_tick_ms=TICK_MS, fs_watch_poll_ms=POLL_MS,
                                             fs_watch_limit=4, fs_watch_fingerprint_limit=8)
        self.root = world.abspath(self.tmp_dir('fs-watch-'))
        self.changes = []

    def act(self, name, *args, module='alpha'):
        with as_module(module):
            return self.kernel.acts.kernel_get_act_atomic(name).run(*args).value

    async def act_async(self, name, *args, module='alpha'):
        with as_module(module):
            return (await self.kernel.acts.kernel_get_act_atomic(name).run_async(*args)).value

    def watcher(self, path=None, recursive=True, module='alpha'):
        with as_module(module):
            watcher = self.kernel.file_watch.kernel_create_fs_watcher_atomic(path or self.root, recursive)
            watcher.on_change += self._record
        self.addCleanup(lambda: watcher._close())
        return watcher

    async def _record(self, change):
        self.changes.append(change)

    async def settle(self, watcher, ticks=6):
        """Дождаться режима наблюдателя и нескольких тактов (доставка — задачей после такта)."""
        for _ in range(200):
            if watcher.mode in (MODE_NATIVE, MODE_POLLING):
                break
            await asyncio.sleep(TICK_MS / 1000)
        await asyncio.sleep(ticks * TICK_MS / 1000)

    def path(self, *parts):
        return self.kernel.file_watch.normalize(os.path.join(self.root, *parts))

    def of(self, path):
        return [(c.kind, c.origin) for c in self.changes if c.path == path]


class TreeActsTest(_Base):
    def test_batches_of_512_and_mtime_option(self):
        for i in range(1300):
            world.write_bytes(os.path.join(self.root, f'f{i:04}.txt'), b'x')
        talon = self.act(act_names.FS_TREE_BEGIN_ACT_NAME, self.root, True, False)
        sizes = []
        entries = []
        while True:
            batch = self.act(act_names.FS_TREE_NEXT_ACT_NAME, talon)
            if not batch:
                break
            sizes.append(len(batch))
            entries.extend(batch)
        self.act(act_names.FS_TREE_FINISH_ACT_NAME, talon)
        self.assertEqual(sizes, [512, 512, 276])
        self.assertTrue(all(entry.modified is None and entry.mtime_ns is None for entry in entries))
        talon = self.act(act_names.FS_TREE_BEGIN_ACT_NAME, self.root, True, True)
        first = self.act(act_names.FS_TREE_NEXT_ACT_NAME, talon)[0]
        self.act(act_names.FS_TREE_FINISH_ACT_NAME, talon)
        self.assertIsNotNone(first.modified)
        self.assertIsInstance(first.mtime_ns, int)

    def test_recursion_does_not_follow_directory_links(self):
        world.makedirs(os.path.join(self.root, 'a', 'b'))
        world.write_bytes(os.path.join(self.root, 'a', 'b', 'deep.txt'), b'1')
        world.symlink(os.path.join(self.root, 'a'), os.path.join(self.root, 'loop'))
        talon = self.act(act_names.FS_TREE_BEGIN_ACT_NAME, self.root, True, False)
        paths = set()
        while batch := self.act(act_names.FS_TREE_NEXT_ACT_NAME, talon):
            paths.update(entry.path for entry in batch)
        self.act(act_names.FS_TREE_FINISH_ACT_NAME, talon)
        self.assertIn(os.path.join('a', 'b', 'deep.txt'), paths)
        self.assertIn('loop', paths)
        self.assertNotIn(os.path.join('loop', 'b'), paths, 'ссылка на папку не разыменовывается')

    def test_root_must_be_an_existing_directory(self):
        world.write_bytes(os.path.join(self.root, 'file.txt'), b'1')
        with self.assertRaises(NotADirectoryError):
            self.act(act_names.FS_TREE_BEGIN_ACT_NAME, os.path.join(self.root, 'file.txt'), True, False)
        with self.assertRaises(FileNotFoundError):
            self.act(act_names.FS_TREE_BEGIN_ACT_NAME, os.path.join(self.root, 'none'), True, False)

    def test_dir_list_mtime_is_an_option(self):
        world.write_bytes(os.path.join(self.root, 'a.txt'), b'1')
        plain = self.act(act_names.FS_DIR_LIST_ACT_NAME, self.root)
        dated = self.act(act_names.FS_DIR_LIST_ACT_NAME, self.root, True)
        self.assertIsNone(plain[0].modified)
        self.assertIsNotNone(dated[0].modified)


@unittest.skipUnless(LINUX, 'нативный бекенд проверяется на Linux (inotify)')
class WatchActsTest(_Base):
    async def drain(self, talon, until, attempts=50):
        events = []
        for _ in range(attempts):
            events.extend(self.act(act_names.FS_WATCH_NEXT_ACT_NAME, talon))
            if until(events):
                return events
            await asyncio.sleep(0.02)
        return events

    async def test_kinds_of_events(self):
        talon = self.act(act_names.FS_WATCH_BEGIN_ACT_NAME, self.root, True)
        self.addCleanup(lambda: self.act(act_names.FS_WATCH_FINISH_ACT_NAME, talon))
        target = os.path.join(self.root, 'a.txt')
        world.write_bytes(target, b'1')
        world.append_bytes(target, b'2')
        world.rename(target, os.path.join(self.root, 'b.txt'))
        world.remove(os.path.join(self.root, 'b.txt'))
        events = await self.drain(talon, lambda e: any(x.kind == WATCH_DELETED for x in e))
        kinds = [event.kind for event in events]
        self.assertIn(WATCH_CREATED, kinds)
        self.assertIn(WATCH_MODIFIED, kinds)
        renamed = [event for event in events if event.kind == WATCH_RENAMED]
        self.assertEqual([(e.old_path, e.path) for e in renamed], [(target, os.path.join(self.root, 'b.txt'))])
        self.assertEqual(kinds[-1], WATCH_DELETED)
        self.assertTrue(all(event.origin is None for event in events), 'бекенд ядра не знает, кто писал')

    async def test_new_subdirectory_is_watched_recursively(self):
        talon = self.act(act_names.FS_WATCH_BEGIN_ACT_NAME, self.root, True)
        self.addCleanup(lambda: self.act(act_names.FS_WATCH_FINISH_ACT_NAME, talon))
        world.makedirs(os.path.join(self.root, 'sub'))
        await self.drain(talon, lambda e: any(x.is_dir for x in e))
        world.write_bytes(os.path.join(self.root, 'sub', 'deep.txt'), b'1')
        events = await self.drain(talon, lambda e: any(x.path.endswith('deep.txt') for x in e))
        self.assertTrue(any(event.path == os.path.join(self.root, 'sub', 'deep.txt') for event in events))

    async def test_file_watch_survives_replacement_by_rename(self):
        target = os.path.join(self.root, 'settings.toml')
        world.write_bytes(target, b'a=1')
        talon = self.act(act_names.FS_WATCH_BEGIN_ACT_NAME, target, False)
        self.addCleanup(lambda: self.act(act_names.FS_WATCH_FINISH_ACT_NAME, talon))
        world.write_bytes(target + '.tmp', b'a=2')
        world.rename(target + '.tmp', target)
        world.write_bytes(os.path.join(self.root, 'other.txt'), b'x')
        events = await self.drain(talon, lambda e: bool(e))
        await asyncio.sleep(0.1)
        events += self.act(act_names.FS_WATCH_NEXT_ACT_NAME, talon)
        self.assertTrue(events)
        self.assertTrue(all(event.path == target for event in events), 'чужие имена папки отбрасываются')
        world.write_bytes(target, b'a=3')
        events = await self.drain(talon, lambda e: bool(e))
        self.assertTrue(events, 'после замены переименованием наблюдение живо')

    def test_one_inotify_instance_for_many_watches(self):
        from kernel.acts.builtin.watch.watchers import linux
        talons = []
        for i in range(100):
            world.makedirs(os.path.join(self.root, f'd{i}'))
            talons.append(self.act(act_names.FS_WATCH_BEGIN_ACT_NAME, os.path.join(self.root, f'd{i}'), False))
        self.assertEqual(linux.hub_count(), 1)
        for talon in talons:
            self.act(act_names.FS_WATCH_FINISH_ACT_NAME, talon)

    def test_missing_path_is_not_found(self):
        with self.assertRaises(FileNotFoundError):
            self.act(act_names.FS_WATCH_BEGIN_ACT_NAME, os.path.join(self.root, 'no', 'such'), False)


class WatcherEchoTest(_Base):
    """Эхо — сравнением состояния: наша запись — ровно одно `internal` с автором, запись мимо — одно `external`."""

    async def test_our_write_is_reported_once_as_internal(self):
        watcher = self.watcher()
        await self.settle(watcher)
        target = self.path('a.txt')
        self.act(act_names.FS_FILE_WRITE_ACT_NAME, target, b'hello')
        await self.settle(watcher, 10)
        self.assertEqual(self.of(target), [(WATCH_CREATED, ORIGIN_INTERNAL)])
        change = [c for c in self.changes if c.path == target][0]
        self.assertEqual(change.author_module, 'alpha')

    async def test_refused_multilink_write_leaves_no_internal_change(self):
        target = self.path('draft.py')
        alias = self.path('shared.py')
        world.write_bytes(target, b'original')
        world.hard_link(target, alias)
        watcher = self.watcher()
        await self.settle(watcher)
        self.changes.clear()
        with self.assertRaisesRegex(PermissionError, 'жёстк'):
            self.act(act_names.FS_FILE_WRITE_ACT_NAME, target, b'')
        await self.settle(watcher, 10)
        self.assertFalse(self.of(target))
        self.assertFalse(self.of(alias))
        world.remove(alias)
        self.act(act_names.FS_FILE_APPEND_ACT_NAME, target, b' ours')
        await self.settle(watcher, 10)
        self.assertEqual(self.of(target), [(WATCH_MODIFIED, ORIGIN_INTERNAL)])

    async def test_external_write_is_reported_once_as_external(self):
        watcher = self.watcher()
        await self.settle(watcher)
        target = self.path('b.txt')
        world.write_bytes(target, b'outside')
        await self.settle(watcher, 10)
        self.assertEqual(self.of(target), [(WATCH_CREATED, ORIGIN_EXTERNAL)])

    async def test_ours_then_external_gives_two_events(self):
        watcher = self.watcher()
        await self.settle(watcher)
        target = self.path('c.txt')
        self.act(act_names.FS_FILE_WRITE_ACT_NAME, target, b'ours')
        await self.settle(watcher, 10)
        world.write_bytes(target, b'outside, longer')
        await self.settle(watcher, 10)
        self.assertEqual(self.of(target), [(WATCH_CREATED, ORIGIN_INTERNAL), (WATCH_MODIFIED, ORIGIN_EXTERNAL)])

    async def test_signal_during_our_write_waits_for_its_end(self):
        """Сигнал ОС пришёл, пока наш акт ещё пишет: до конца записи не разбирается, после — одно `internal`."""
        watcher = self.watcher()
        await self.settle(watcher)
        manager = self.kernel.file_watch
        target = self.path('d.txt')
        manager.begin_write((target,))
        world.write_bytes(target, b'being written')        # то, что «тело» уже положило на диск
        await self.settle(watcher, 10)
        self.assertEqual(self.of(target), [], 'пока запись «в полёте», сигнал не судится')
        note = manager.note(target, WATCH_CREATED, False, manager.stamp(target), ('alpha', None))
        manager.end_write((target,), (note,))
        await self.settle(watcher, 10)
        self.assertEqual(self.of(target), [(WATCH_CREATED, ORIGIN_INTERNAL)])

    async def test_failed_body_releases_the_flight_mark(self):
        watcher = self.watcher()
        await self.settle(watcher)
        target = self.path('no-such-dir', 'e.txt')
        with self.assertRaises(FileNotFoundError):
            self.act(act_names.FS_FILE_WRITE_ACT_NAME, target, b'x')
        self.assertFalse(self.kernel.file_watch.in_flight(target))

    async def test_veto_before_body_does_not_touch_the_counter(self):
        watcher = self.watcher()
        await self.settle(watcher)
        target = self.path('f.txt')
        with as_module('censor'):
            self.kernel.events.kernel_subscribe_atomic(act_names_event(), _veto_write, FORM_SYNC)
        with self.assertRaises(ActVetoedError):
            self.act(act_names.FS_FILE_WRITE_ACT_NAME, target, b'x')
        self.assertFalse(self.kernel.file_watch.in_flight(target))
        self.assertEqual(self.kernel.file_watch.in_flight_paths(), frozenset())

    async def test_session_steps_are_ours_and_outside_write_is_not(self):
        watcher = self.watcher()
        await self.settle(watcher)
        target = self.path('g.txt')
        talon = self.act(act_names.FS_FILE_SESSION_OPEN_ACT_NAME, target, 'write')
        self.act(act_names.FS_FILE_SESSION_WRITE_ACT_NAME, talon, b'part one')
        self.act(act_names.FS_FILE_SESSION_CLOSE_ACT_NAME, talon)
        await self.settle(watcher, 10)
        self.assertTrue(self.of(target))
        self.assertTrue(all(origin == ORIGIN_INTERNAL for _kind, origin in self.of(target)))
        self.changes.clear()
        world.append_bytes(target, b' and outside')
        await self.settle(watcher, 10)
        self.assertEqual(self.of(target), [(WATCH_MODIFIED, ORIGIN_EXTERNAL)])
        self.assertIsNone(self.kernel.file_watch.session_path(talon), 'закрытая сессия забыта')

    async def test_rename_and_recursive_delete_by_acts_are_ours(self):
        watcher = self.watcher()
        await self.settle(watcher)
        self.act(act_names.FS_DIR_CREATE_ACT_NAME, self.path('tree', 'deep'), True)
        self.act(act_names.FS_FILE_WRITE_ACT_NAME, self.path('tree', 'deep', 'x.txt'), b'1')
        self.act(act_names.FS_FILE_RENAME_ACT_NAME, self.path('tree', 'deep', 'x.txt'), self.path('tree', 'deep', 'y.txt'))
        await self.settle(watcher, 10)
        renamed = [c for c in self.changes if c.kind == WATCH_RENAMED]
        self.assertEqual([(c.old_path, c.path, c.origin) for c in renamed],
                         [(self.path('tree', 'deep', 'x.txt'), self.path('tree', 'deep', 'y.txt'), ORIGIN_INTERNAL)])
        self.changes.clear()
        self.act(act_names.FS_DIR_DELETE_ACT_NAME, self.path('tree'), True)
        await self.settle(watcher, 10)
        self.assertTrue(self.changes)
        self.assertTrue(all(c.origin == ORIGIN_INTERNAL for c in self.changes),
                        f'удаление поддерева нашим актом — без эха извне: {self.changes}')

    async def test_async_twin_is_accounted_too(self):
        watcher = self.watcher()
        await self.settle(watcher)
        target = self.path('h.txt')
        await self.act_async(act_names.async_twin(act_names.FS_FILE_WRITE_ACT_NAME), target, b'async')
        self.assertEqual(self.kernel.file_watch.in_flight_paths(), frozenset())
        await self.settle(watcher, 10)
        self.assertEqual(self.of(target), [(WATCH_CREATED, ORIGIN_INTERNAL)])


def act_names_event():
    from kernel.acts.model import ACT_RUN_BEFORE
    return ACT_RUN_BEFORE


class WatcherModesTest(_Base):
    async def test_polling_fallback_when_native_is_refused(self):
        with as_module('shadowing'):
            self.kernel.acts.kernel_shadow_act_atomic(act_names.async_twin(act_names.FS_WATCH_BEGIN_ACT_NAME),
                                                      _shadow_begin_refuses)
        watcher = self.watcher()
        await self.settle(watcher)
        self.assertEqual(watcher.mode, MODE_POLLING)
        outside = self.path('p.txt')
        world.write_bytes(outside, b'outside')
        await self.settle(watcher, 10)
        self.assertEqual(self.of(outside), [(WATCH_CREATED, ORIGIN_EXTERNAL)])
        ours = self.path('q.txt')
        self.act(act_names.FS_FILE_WRITE_ACT_NAME, ours, b'ours')
        await self.settle(watcher, 10)
        self.assertEqual(self.of(ours), [(WATCH_CREATED, ORIGIN_INTERNAL)])
        world.remove(outside)
        await self.settle(watcher, 10)
        self.assertEqual(self.of(outside), [(WATCH_CREATED, ORIGIN_EXTERNAL), (WATCH_DELETED, ORIGIN_EXTERNAL)])

    async def test_polling_of_a_path_that_does_not_exist_yet(self):
        with as_module('shadowing'):
            self.kernel.acts.kernel_shadow_act_atomic(act_names.async_twin(act_names.FS_WATCH_BEGIN_ACT_NAME),
                                                      _shadow_begin_refuses)
        target = self.path('later.txt')
        watcher = self.watcher(target, recursive=False)
        await self.settle(watcher)
        world.write_bytes(target, b'now')
        await self.settle(watcher, 10)
        self.assertEqual(self.of(target), [(WATCH_CREATED, ORIGIN_EXTERNAL)])

    @unittest.skipUnless(LINUX, 'нативный бекенд проверяется на Linux (inotify)')
    async def test_rescan_is_passed_to_subscribers(self):
        SHADOW_ROOT[0] = self.path()
        with as_module('shadowing'):
            self.kernel.acts.kernel_shadow_act_atomic(act_names.async_twin(act_names.FS_WATCH_NEXT_ACT_NAME),
                                                      _shadow_next_rescan)
        watcher = self.watcher()
        await self.settle(watcher, 4)
        self.assertEqual(watcher.mode, MODE_NATIVE)
        self.assertIn((WATCH_RESCAN, ORIGIN_EXTERNAL), self.of(self.path()))

    @unittest.skipUnless(LINUX, 'нативный бекенд проверяется на Linux (inotify)')
    async def test_shadow_event_with_origin_is_passed_as_is(self):
        SHADOW_ROOT[0] = self.path()
        with as_module('shadowing'):
            self.kernel.acts.kernel_shadow_act_atomic(act_names.async_twin(act_names.FS_WATCH_NEXT_ACT_NAME),
                                                      _shadow_next_internal)
        watcher = self.watcher()
        await self.settle(watcher, 4)
        changes = [c for c in self.changes if c.path.endswith('virtual.txt')]
        self.assertTrue(changes)
        self.assertEqual((changes[0].origin, changes[0].author_module), (ORIGIN_INTERNAL, 'gamma'))

    async def test_fingerprint_memory_is_capped(self):
        watcher = self.watcher()
        await self.settle(watcher)
        for i in range(20):
            self.act(act_names.FS_FILE_WRITE_ACT_NAME, self.path(f'm{i}.txt'), b'1')
        await self.settle(watcher, 6)
        if watcher.mode == MODE_NATIVE:
            self.assertLessEqual(len(watcher._known), 8)


class WatcherOwnershipTest(_Base):
    async def test_only_the_owner_subscribes_and_closes(self):
        watcher = self.watcher()

        async def handler(change):
            pass
        with as_module('beta'), self.assertRaises(FileWatchOwnerError):
            watcher.on_change += handler
        with as_module('beta'), self.assertRaises(FileWatchOwnerError):
            watcher.close()
        with as_module('alpha'):
            watcher.close()
        self.assertTrue(watcher.closed)

    async def test_sync_handler_is_refused(self):
        watcher = self.watcher()
        with as_module('alpha'), self.assertRaises(TypeError):
            watcher.on_change += lambda change: None

    async def test_failing_handler_is_reported_and_others_still_get_events(self):
        watcher = self.watcher()

        async def broken(change):
            raise RuntimeError('обработчик сломан')
        with as_module('alpha'):
            watcher.on_change += broken
        await self.settle(watcher)
        target = self.path('r.txt')
        world.write_bytes(target, b'1')
        await self.settle(watcher, 10)
        self.assertEqual(self.of(target), [(WATCH_CREATED, ORIGIN_EXTERNAL)])

    async def test_limit_per_module(self):
        for i in range(4):
            world.makedirs(os.path.join(self.root, f'l{i}'))
            self.watcher(os.path.join(self.root, f'l{i}'))
        with as_module('alpha'), self.assertRaises(FileWatchLimitError):
            self.kernel.file_watch.kernel_create_fs_watcher_atomic(self.root, True)
        with as_module('beta'):
            other = self.kernel.file_watch.kernel_create_fs_watcher_atomic(self.root, True)
        other._close()

    async def test_close_all_of_a_module(self):
        self.watcher()
        self.watcher(module='alpha')
        self.assertEqual(self.kernel.file_watch.kernel_close_all_fs_watchers_of_atomic('alpha'), 2)

    async def test_path_is_any_nonempty_string(self):
        """Путь — как у файловых актов: куда ведёт, решает затенение (диск модуля с буквой `Ъ:` по правилу ОС не
        абсолютный)."""
        for bad in ('', None, 5):
            with as_module('alpha'), self.assertRaises(ValueError):
                self.kernel.file_watch.kernel_create_fs_watcher_atomic(bad, True)
        with as_module('alpha'):
            watcher = self.kernel.file_watch.kernel_create_fs_watcher_atomic('Ъ:/proj/../src', True)
        self.addCleanup(watcher._close)
        self.assertEqual(watcher.path, os.path.normpath('Ъ:/src'))

    async def test_acts_go_on_behalf_of_the_creating_activity(self):
        """Решение владельца 24.10: наблюдатель зовёт акты от имени активности создания — видит то же, что создатель
        (приватный диск агента)."""
        from tests._support.frames import as_activity
        room_id, root_id = self.room(self.kernel)
        with as_module('shadowing'):
            self.kernel.acts.kernel_shadow_act_atomic(act_names.async_twin(act_names.FS_WATCH_BEGIN_ACT_NAME),
                                                      _shadow_begin_records_activity)
        with as_activity('alpha', root_id, room_id):
            watcher = self.kernel.file_watch.kernel_create_fs_watcher_atomic(self.root, True)
        self.addCleanup(watcher._close)
        self.assertEqual((watcher.activity, watcher.room), (root_id, room_id))
        await self.settle(watcher)
        self.assertEqual(SEEN_ACTIVITY, [root_id])


class WatcherJournalTest(_Base):
    """Через `ModuleContext`: создание — в журнал регистраций модуля; закрытый модулем вычёркивается сам, не закрытый к
    выгрузке закрывает ядро (оповещение об автоснятии)."""

    async def test_unclosed_watcher_is_closed_at_unload_and_closed_one_leaves_the_journal(self):
        from kernel.modules.context import JOURNAL_FS_WATCHER
        from kernel.notifications import SEVERITY_WARNING
        from tests.contract.kernel.modules_manager._support import module_state, set_dir
        self.kernel.modules.kernel_load_modules_non_atomic(set_dir('fs_watching'), {})
        ctx = module_state('fs_watching').CTX
        kept = ctx.kernel_create_fs_watcher_atomic(self.root, True)
        closed = ctx.kernel_create_fs_watcher_atomic(self.root, False)
        self.assertEqual(kept.owner, 'fs_watching')
        self.assertTrue(ctx._journal_has(JOURNAL_FS_WATCHER, closed.number))
        with as_module('fs_watching'):
            closed.close()
        self.assertFalse(ctx._journal_has(JOURNAL_FS_WATCHER, closed.number), 'закрытый вычеркнут из журнала')
        await asyncio.wait_for(self.kernel.kernel_shutdown_async(0), 30)
        self.assertTrue(kept.closed, 'не закрытый модулем закрыло ядро при выгрузке')
        auto = [str(n.payload) for n in self.notifications(self.kernel, 'modules.registration_auto_removed',
                                                            SEVERITY_WARNING)]
        self.assertTrue(any(JOURNAL_FS_WATCHER in text for text in auto), auto)
        self.assertEqual(self.notifications(self.kernel, 'modules.journal_gap'), ())


#: Ворота затенения «такт застрял»: такт входит в `fs.watch.next` и ждёт, пока тест не откроет (тела затенения — без
#: замыканий: только глобалы модуля).
STUCK = {'entered': None, 'gate': None}


async def _shadow_next_stuck(talon, *, original):
    STUCK['entered'].set()
    await STUCK['gate'].wait()
    return await original(talon)


class WatcherShutdownTest(_Base):
    """Запуск системы 27.10: при завершении такт наблюдателя, начатый до остановки, доходил до актов уже после
    снятия менеджера актов — ERROR `file_watch.tick_failed` («акт sys.time.monotonic не зарегистрирован»). Такт в
    полёте при завершении — отменяется и дожидается асинхронной финализацией наблюдателя, до снятия актов."""

    @unittest.skipUnless(LINUX, 'нативный бекенд проверяется на Linux (inotify)')
    async def test_a_tick_in_flight_is_finished_before_the_acts_go(self):
        STUCK['entered'], STUCK['gate'] = asyncio.Event(), asyncio.Event()
        with as_module('shadowing'):
            self.kernel.acts.kernel_shadow_act_atomic(act_names.async_twin(act_names.FS_WATCH_NEXT_ACT_NAME),
                                                      _shadow_next_stuck)
        self.watcher()
        await asyncio.wait_for(STUCK['entered'].wait(), 30)
        await asyncio.wait_for(self.kernel.kernel_shutdown_async(0), 30)
        timer = self.kernel.file_watch._timer
        self.assertTrue(timer.handle.is_done(), 'такт в полёте завершён до конца остановки ядра')
        STUCK['gate'].set()
        await asyncio.sleep(4 * TICK_MS / 1000)
