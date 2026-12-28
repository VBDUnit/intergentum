# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля работы с файлами, заход 1 (быстрый слой): загрузка и регистрации, выгрузка без остатка, лентовые
точки по ID активности из тела тула, реальный путь через затенение, гейты, алиасы.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import errno
import importlib
import os
import unittest

from kernel.acts import names as act_names
from kernel.entities.meta import AREA_GLOBAL
from tests._support.frames import as_module
from tests.stand.files._support import MODULE, FilesStandCase

READ = act_names.FS_FILE_READ_ACT_NAME
WRITE = act_names.FS_FILE_WRITE_ACT_NAME
APPEND = act_names.FS_FILE_APPEND_ACT_NAME
INFO = act_names.FS_FILE_INFO_ACT_NAME
EXISTS = act_names.FS_FILE_EXISTS_ACT_NAME
DELETE = act_names.FS_FILE_DELETE_ACT_NAME
RENAME = act_names.FS_FILE_RENAME_ACT_NAME
LIST = act_names.FS_DIR_LIST_ACT_NAME
BREAD = act_names.FS_BINARY_READ_ACT_NAME
SESSION = act_names.FS_FILE_SESSION_OPEN_ACT_NAME


class RegistrationStand(FilesStandCase):
    async def test_every_fs_act_is_shadowed_by_files(self):
        state = self.module_state
        router = __import__(f'modules.{MODULE}.router', fromlist=['router'])
        self.assertEqual(set(state.SHADOWED), set(router.shadowed_names()))
        for name in act_names.FS_ACT_NAMES:
            act = self.act(name)
            self.assertTrue(act.is_shadowed, name)
            self.assertEqual(act.owner, MODULE, name)
        self.assertEqual(set(state.ACTS), {'fs.known_dir.get', 'fs.link.read', 'fs.dir.names', 'fs.dir.names_async', 'vdisk.volume.create',
                                           'vdisk.volume.delete', 'vdisk.volume.list', 'vdisk.volume.dump',
                                           'vdisk.volume.load', 'vdisk.volume.capture', 'vdisk.volume.restore',
                                           'vdisk.volume.share', 'vdisk.volume.attach'})
        functions = self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)
        self.assertEqual({f.name for f in functions}, set(state.PUBLIC_FUNCTIONS))

    async def test_working_dir_is_the_stand_workspace(self):
        found, value = self.kernel.globals.kernel_global_try_get_atomic('working_dir')
        self.assertTrue(found)
        self.assertEqual(value, self.workspace)
        self.assert_no_warnings(self.kernel)

    async def test_unload_leaves_nothing(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.journal_gap'), ())


class FeedStand(FilesStandCase):
    async def test_feed_attachment_reads_into_a_chunk_on_the_same_block(self):
        """Ленточная точка — уже чанк: чтение во вложение — копия на том же блоке, байты не копируются."""
        source = self.attach(self.root, 'photo', 'bin', b'\x89PNG\r\n\x1a\n' + bytes(40))

        async def scenario():
            modules = self.kernel.modules
            asynchronous = await modules.kernel_call_module_function_async('files', 'read_binary_file_pf_async',
                                                                           self.emitter_feed + '/photo.bin')
            synchronous = modules.kernel_call_module_function_non_atomic('files', 'read_binary_file_pf',
                                                                         self.emitter_feed + '/photo.bin')
            return asynchronous, synchronous

        value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        for chunk in value:
            self.assertIsNot(chunk, source)
            self.assertEqual(chunk.body_token, source.body_token, 'тот же блок')
            self.assertEqual(chunk.visible_name, 'photo.bin')


    async def test_feed_lists_and_reads_emitter_attachments(self):
        self.attach(self.root, 'report', 'txt', b'hello feed')
        self.attach(self.root, 'image', 'png', b'\x89PNG....')

        async def scenario():
            names = sorted(e.name for e in self.act(LIST).run(self.emitter_feed).value)
            data = self.act(READ).run(self.emitter_feed + '/report.txt').value
            window = self.act(BREAD).run(self.emitter_feed + '/report.txt', 6, 4).value
            info = self.act(INFO).run(self.emitter_feed + '/report.txt').value
            exists = (self.act(EXISTS).run(self.emitter_feed + '/report.txt').value,
                      self.act(EXISTS).run(self.emitter_feed + '/none.txt').value)
            asynchronous = (await self.act(act_names.async_twin(READ)).run_async(self.emitter_feed + '/image.png')).value
            return names, data, window, info.size, exists, asynchronous

        value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        names, data, window, size, exists, asynchronous = value
        self.assertEqual(names, ['image.png', 'report.txt'])
        self.assertEqual(data, b'hello feed')
        self.assertEqual(window, b'feed')
        self.assertEqual(size, 10)
        self.assertEqual(exists, (True, False))
        self.assertEqual(asynchronous, b'\x89PNG....')
        self.assert_no_warnings(self.kernel)

    async def test_feed_is_read_only(self):
        self.attach(self.root, 'report', 'txt', b'x')

        async def scenario():
            self.act(WRITE).run(self.emitter_feed + '/new.txt', b'y')

        _value, error, _feed = await self.in_tool(scenario)
        self.assertIsInstance(error, OSError)
        self.assertEqual(error.errno, errno.EROFS)

    async def test_missing_file_is_not_found(self):
        async def scenario():
            self.act(READ).run(self.emitter_feed + '/absent.txt')

        _value, error, _feed = await self.in_tool(scenario)
        self.assertIsInstance(error, FileNotFoundError)

    async def test_legacy_drafts_are_read_only_and_only_visible_to_the_owner(self):
        meta = ((AREA_GLOBAL, 'files.draft', 'old.txt'), (AREA_GLOBAL, 'no_forward', True))
        self.attach(self.root, 'foreign', 'txt', b'hidden', meta=meta)
        self.attach(self.root, 'received', 'txt', b'ordinary', meta=((AREA_GLOBAL, 'no_forward', True),))

        async def scenario():
            self.assertEqual(self.act(READ).run(self.emitter_feed + '/received.txt').value, b'ordinary')
            for path in (self.draft_dir, self.emitter_feed + '/temp'):
                self.assertFalse(self.act(EXISTS).run(path).value)
                self.assertIsNone(self.act(act_names.FS_FILE_LINK_INFO_ACT_NAME).run(path).value)
                for name in (INFO, LIST):
                    with self.assertRaises(FileNotFoundError):
                        self.act(name).run(path)
            self.assertEqual(self.act(LIST).run(self.own_feed).value, [])
            owner = self.kernel.tools.kernel_get_current_activity_atomic().id
            self.attach(owner, 'source', 'txt', b'old', meta=meta)
            self.assertEqual([e.name for e in self.act(LIST).run(self.own_feed).value], ['temp'])
            self.assertEqual([e.name for e in self.act(LIST).run(self.draft_dir).value], ['old.txt'])
            path = self.draft_dir + '/old.txt'
            for item in (self.own_feed, self.draft_dir, path):
                self.assertTrue(self.act(EXISTS).run(item).value)
                self.assertEqual(self.act(INFO).run(item).value.mode & 0o777, 0o444 if item == path else 0o555)
            for name, args in ((WRITE, (path, b'new')), (DELETE, (path,)), (RENAME, (path, self.own_feed + '/out'))):
                with self.assertRaises(OSError) as exc:
                    self.act(name).run(*args)
                self.assertEqual(exc.exception.errno, errno.EROFS)
            self.assertEqual(self.act(READ).run(path).value, b'old')

        _, error, _ = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))

    async def test_all_mutations_refuse_before_touching_either_side(self):
        saved = self.write('projection-existing.bin', b'disk')
        missing = os.path.join(self.workspace, 'projection-missing', 'copy.bin')
        self.attach(self.root, 'input', 'bin', b'input')

        async def scenario():
            owner = self.kernel.tools.kernel_get_current_activity_atomic().id
            chunk = self.attach(owner, 'owned', 'bin', b'owned', meta=((AREA_GLOBAL, 'forward_group', 'Test'),))
            dest = self.own_feed + '/owned.bin'
            new = self.own_feed + '/folder/new.bin'
            parent = self.emitter_feed + '/input.bin'
            def snapshot():
                messages = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(owner).messages
                return [(m.id, tuple(m.meta), [(c.id, tuple(c.meta.pairs())) for c in m.chunks]) for m in messages]

            before = snapshot()
            cases = ((WRITE, (dest, b'new')), (WRITE, (new, b'')), (APPEND, (dest, b'x')),
                     (SESSION, (dest, 'write')), (DELETE, (dest,)), (RENAME, (dest, missing)),
                     (RENAME, (saved, new)), (RENAME, (dest, parent)), (RENAME, (parent, dest)),
                     (act_names.FS_DIR_DELETE_ACT_NAME, (self.own_feed, True)),
                     (act_names.FS_DIR_CREATE_ACT_NAME, (self.draft_dir, True)),
                     (act_names.FS_BINARY_WRITE_ACT_NAME, (dest, b'x', True)),
                     (act_names.FS_BINARY_APPEND_ACT_NAME, (dest, b'')),
                     (act_names.FS_BINARY_PATCH_ACT_NAME, (dest, 0, b'x')),
                     (WRITE, ((self.own_feed + '/./old/../owned.bin').replace('/', '\\'), b'x')),
                     (WRITE, ('/mnt/attachments_in_feed_as_files/missing/x', b'x')))
            for name, args in cases:
                for asynchronous in (False, True):
                    with self.assertRaises(OSError, msg=(name, asynchronous)) as exc:
                        if asynchronous:
                            await self.act(act_names.async_twin(name)).run_async(*args)
                        else:
                            self.act(name).run(*args)
                    self.assertEqual(exc.exception.errno, errno.EROFS, name)
            modules = self.kernel.modules
            for name, args in (('write_binary_file_pf', (chunk, new, False)),
                               ('write_binary_file_pf', (chunk, dest, True)),
                               ('append_binary_file_pf', (chunk, dest)),
                               ('edit_binary_file_pf', (chunk, dest, 0))):
                with self.assertRaises(OSError) as exc:
                    modules.kernel_call_module_function_non_atomic('files', name, *args)
                self.assertEqual(exc.exception.errno, errno.EROFS)
                with self.assertRaises(OSError) as exc:
                    await modules.kernel_call_module_function_async('files', name + '_async', *args)
                self.assertEqual(exc.exception.errno, errno.EROFS)
            self.assertEqual(snapshot(), before)
            self.assertEqual(self.act(READ).run(dest).value, b'owned')
            self.assertEqual(self.act(READ).run(parent).value, b'input')
            self.assertEqual(self.act(INFO).run(dest).value.mode & 0o777, 0o444)
            self.assertEqual(self.act(READ).run(saved).value, b'disk')
            self.assertFalse(self.act(EXISTS).run(new).value)

        _, error, _ = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        self.assertFalse(os.path.exists(os.path.dirname(missing)))

    async def test_tools_copy_out_and_refuse_other_directions(self):
        chunk = self.attach(self.root, 'input', 'txt', b'original')
        source = self.emitter_feed + '/input.txt'
        target = self.write('taken.txt', b'old')
        missing = os.path.join(self.workspace, 'no-parent', 'moved.txt')
        await self.call('copy_file', source=source, destination=target)
        with open(target, 'rb') as f:
            self.assertEqual(f.read(), b'old')
        await self.call('copy_file', source=source, destination=target, overwrite='true')
        with open(target, 'rb') as f:
            self.assertEqual(f.read(), b'original')
        for tool, args in [('copy_file', dict(source=target, destination=source, overwrite='true')),
                           ('move_file', dict(source=source, destination=missing)),
                           ('move_file', dict(source=target, destination=source)),
                           ('delete_file', dict(path=source)), ('create_directory', dict(path=self.emitter_feed)),
                           ('write_file', dict(path=source, text='replacement'))]:
            text = await self.call(tool, **args)
            self.assertTrue('read-only' in text or 'только для чтения' in text, (tool, text))
        self.assertFalse(os.path.exists(os.path.dirname(missing)))
        self.assertTrue(os.path.exists(target))
        self.assertEqual(bytes(await chunk.read_all_async()), b'original')

    async def test_projection_stays_available_without_access_to_real_disks(self):
        self.attach(self.root, 'note', 'txt', b'bound')
        self.module_state.SETTINGS.real_fs.deny_real = True

        async def scenario():
            path = self.emitter_feed + '/note.txt'
            modules = self.kernel.modules
            chunk = await modules.kernel_call_module_function_async('files', 'read_binary_file_pf_async', path)
            self.assertEqual(bytes(await chunk.read_all_async()), b'bound')
            with self.assertRaises(PermissionError):
                self.act(INFO).run('/mnt/attachments_in_feed_as_files_extra')
            with self.assertRaises(OSError) as exc:
                await modules.kernel_call_module_function_async('files', 'write_binary_file_pf_async', chunk, path)
            self.assertEqual(exc.exception.errno, errno.EROFS)
            self.assertEqual([e.name for e in self.act(LIST).run('/').value], ['mnt'])
            listing = self.act(LIST).run('/mnt').value
            self.assertEqual([e.name for e in listing], ['attachments_in_feed_as_files'])

        _, error, _ = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))

    async def test_projection_path_resolution_and_closed_activity(self):
        router = importlib.import_module('modules.files.router')
        self.attach(self.root, 'note', 'txt', b'contents')

        async def scenario():
            current = self.kernel.tools.kernel_get_current_activity_atomic().id
            self.attach(current, 'note', 'txt', b'local')
            self.assertEqual(self.act(READ).run(self.own_feed + '/./old/../note.txt').value, b'local')
            self.assertFalse(router.target_of('/mnt/attachments_in_feed_as_files2').virtual)
            self.assertFalse(router.target_of('/mnt/some-other-directory/item').virtual)
            for path in (self.own_feed + '/bad?.txt', '/mnt//./attachments_in_feed_as_files/invalid/bad?.txt'):
                self.assertIsNotNone(router.target_of(path).place)
                with self.assertRaises(OSError) as exc:
                    self.act(WRITE).run(path, b'blocked')
                self.assertEqual(exc.exception.errno, errno.EROFS)
            self.assertFalse(router.target_of('/mnt//./attachments_in_feed_as_files2/bad?.txt').virtual)
            return self.own_feed + '/note.txt'

        stale, error, _ = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))

        async def later():
            with self.assertRaises(FileNotFoundError):
                self.act(READ).run(stale)
            with self.assertRaises(OSError) as exc:
                self.act(WRITE).run(stale, b'no')
            self.assertEqual(exc.exception.errno, errno.EROFS)

        _, error, _ = await self.in_tool(later)
        self.assertIsNone(error, repr(error))

    async def test_symlink_and_relative_working_directory(self):
        self.attach(self.root, 'note', 'txt', b'bound')
        link = os.path.join(self.workspace, 'feed-link')
        os.symlink(self.emitter_feed, link, target_is_directory=True)

        async def scenario():
            path = link + '/note.txt'
            modules = self.kernel.modules
            incoming = await modules.kernel_call_module_function_async('files', 'read_binary_file_pf_async', path)
            self.assertEqual(bytes(await incoming.read_all_async()), b'bound')
            with self.assertRaises(OSError) as exc:
                await modules.kernel_call_module_function_async('files', 'write_binary_file_pf_async', incoming, path)
            self.assertEqual(exc.exception.errno, errno.EROFS)
            api = importlib.import_module('modules.files.public.api')
            relative = api.canonize_path(self.own_feed, './sub/../relative.txt')
            self.assertEqual(relative, self.own_feed + '/relative.txt')
            with self.assertRaises(OSError) as exc:
                self.act(WRITE).run(relative, b'no')
            self.assertEqual(exc.exception.errno, errno.EROFS)

        _, error, _ = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))

    async def test_multi_file_patch_does_not_change_earlier_disk_target(self):
        self.attach(self.root, 'note', 'txt', b'old\n')
        saved = self.write('mixed.txt', b'first\n')
        patch = ('*** Begin Patch\n*** Update File: mixed.txt\n@@\n-first\n+other\n'
                 f'*** Update File: {self.emitter_feed}/note.txt\n@@\n-old\n+new\n*** End Patch\n')
        answer = await self.call('apply_patch', patch=patch)
        self.assertTrue('read-only' in answer or 'только для чтения' in answer, answer)
        with open(saved, 'rb') as f:
            self.assertEqual(f.read(), b'first\n')

    async def test_displayed_permissions_match_actions(self):
        self.attach(self.root, 'note', 'txt', b'old\n')
        for tool, path, mode in [('get_file_info', self.emitter_feed + '/note.txt', '-r--r--r--'),
                                 ('get_directory_info', self.emitter_feed, 'dr-xr-xr-x')]:
            data = self.kernel.kernel_load_yaml_non_atomic(await self.call(tool, path=path, format='yaml'))
            self.assertEqual(data['mode'], mode)
        listed = self.kernel.kernel_load_yaml_non_atomic(
            await self.call('list_dir', path=self.emitter_feed, format='yaml'))
        self.assertEqual([(e['name'], e['readonly']) for e in listed['entries']], [('note.txt', True)])

    async def test_unrelated_feeds_never_fall_through_to_host_paths(self):
        sibling = self.agent(self.kernel, self.room_id)
        _foreign_room, foreign = self.room(self.kernel)
        self.attach(sibling, 'private', 'bin', b'private sibling')
        self.attach(foreign, 'private', 'bin', b'private room')

        async def scenario():
            root = self.own_feed.rsplit('/', 1)[0]
            for owner in (sibling, foreign):
                path = f'{root}/{owner.value}/private.bin'
                self.assertFalse(self.act(EXISTS).run(path).value)
                with self.assertRaises(FileNotFoundError):
                    self.act(READ).run(path)
                self.assertIsNone(self.act('fs.link.read').run(path).value)

        _value, error, _messages = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))

    async def test_projection_names_survive_appending_a_file_with_an_assigned_alias(self):
        chunks = [self.attach(self.root, stem, ext, body) for stem, ext, body in (
            ('note', 'md', b'first'), ('note.md', '__missing_extension__', b'second'),
            ('temp', '__missing_extension__', b'file named temp'))]

        async def listing():
            root = self.emitter_feed
            result = {}
            for entry in self.act(LIST).run(root).value:
                if entry.is_dir:
                    continue
                path = root + '/' + entry.name
                chunk = self.kernel.modules.kernel_call_module_function_atomic('files', 'feed_attachment', path)
                result[entry.name] = (chunk.attachment_reference, bytes(self.act(READ).run(path).value))
            return result

        before, error, _ = await self.in_tool(listing)
        self.assertIsNone(error, repr(error))
        self.assertEqual(before, {'note.md': (chunks[0].attachment_reference, b'first'),
                                  'note.md (2)': (chunks[1].attachment_reference, b'second'),
                                  'temp (2)': (chunks[2].attachment_reference, b'file named temp')})
        self.attach(self.root, 'note.md (2)', '__missing_extension__', b'later')
        self.attach(self.root, 'temp (2)', '__missing_extension__', b'later temp')
        after, error, _ = await self.in_tool(listing)
        self.assertIsNone(error, repr(error))
        self.assertEqual({name: after[name] for name in before}, before)
        self.assertEqual(sorted(body for _, body in after.values()), sorted(
            (b'first', b'second', b'file named temp', b'later', b'later temp')))

    async def test_projection_paths_never_retarget_after_removal(self):
        from kernel.entities.message import Message
        from kernel.entities.chunks import TextChunk
        ops = self.kernel.activities
        with as_module(MODULE):
            chunks = [ops.kernel_create_binary_chunk_from_bytes_atomic(data, extension='txt', id_tail=tail)
                      for tail, data in [('План', b'one'), ('План', b'two'), ('План (2)', b'literal')]]
            first, second, _, duplicate = [ops.kernel_add_message_atomic(self.root, Message((c,)))
                                           for c in (*chunks, chunks[1])]

        async def projection():
            root = self.emitter_feed
            return {e.name: bytes(self.act(READ).run(root + '/' + e.name).value)
                    for e in self.act(LIST).run(root).value if not e.is_dir}

        before, error, _ = await self.in_tool(projection)
        self.assertIsNone(error, repr(error))
        self.assertEqual(before, {'План.txt': b'one', 'План (3).txt': b'two', 'План (2).txt': b'literal'})
        with as_module(MODULE):
            ops.kernel_remove_message_atomic(self.root, first)
            ops.kernel_remove_message_atomic(self.root, second)
        after, error, _ = await self.in_tool(projection)
        self.assertIsNone(error, repr(error))
        self.assertEqual(after, {'План (3).txt': b'two', 'План (2).txt': b'literal'})
        with as_module(MODULE):
            ops.kernel_remove_message_atomic(self.root, duplicate)
            ops.kernel_add_message_atomic(self.root, Message((TextChunk('other'),)))
        self.attach(self.root, 'План', 'txt', b'new')
        final, error, _ = await self.in_tool(projection)
        self.assertIsNone(error, repr(error))
        self.assertEqual(final, {'План (4).txt': b'new', 'План (2).txt': b'literal'})

    async def test_special_names_are_read_verbatim(self):
        names = ('report.txt', 'report.pdf', 'Makefile', 'Makefile.bin', 'a.tar.gz', 'v1.2.txt', '.bashrc')
        for name in names:
            stem, _, ext = name.rpartition('.')
            self.attach(self.root, stem or name, ext if stem else '__missing_extension__', name.encode())

        async def scenario():
            return {e.name: self.act(READ).run(self.emitter_feed + '/' + e.name).value
                    for e in self.act(LIST).run(self.emitter_feed).value}

        value, error, _ = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        self.assertEqual(value, {name: name.encode() for name in names})

    async def test_mnt_listing_includes_points(self):
        async def scenario():
            return sorted(e.name for e in self.act(LIST).run('/mnt').value)

        value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))          # настоящей /mnt может не быть — точки видны всё равно
        self.assertTrue('attachments_in_feed_as_files' in value, value)

    async def test_sessions_on_points_are_not_supported(self):
        async def scenario():
            self.act(SESSION).run(self.draft_dir + '/x.txt', 'read')

        _value, error, _feed = await self.in_tool(scenario)
        self.assertIsInstance(error, OSError)
        self.assertEqual(error.errno, errno.EOPNOTSUPP)

    async def test_refused_stream_and_stale_talons_do_not_disturb_another_target(self):
        begin = self.act(act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME)
        step = self.act(act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME)
        finish = self.act(act_names.FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME)
        disk = os.path.join(self.workspace, 'real-stream.bin')

        async def scenario():
            real = (await begin.run_async(disk, False)).value
            await step.run_async(real, b'first')
            try:
                for path in (self.own_feed, self.draft_dir, self.emitter_feed):
                    with self.assertRaises(OSError) as exc:
                        await begin.run_async(path + '/old.bin', False)
                    self.assertEqual(exc.exception.errno, errno.EROFS)
                for act, args in ((step, (b'bad',)), (finish, ()), (finish, ())):
                    with self.assertRaises(OSError) as exc:
                        await act.run_async('\0feedstream\0old', *args)
                    self.assertEqual(exc.exception.errno, errno.EBADF)
                await step.run_async(real, b'last')
            finally:
                await finish.run_async(real)
            self.assertEqual(self.act(LIST).run(self.own_feed).value, [])

        _, error, _ = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        with open(disk, 'rb') as stream:
            self.assertEqual(stream.read(), b'firstlast')

    async def test_no_activity_is_not_found(self):
        with as_module('tester'):
            with self.assertRaises(FileNotFoundError):
                self.act(READ).run(self.emitter_feed + '/report.txt')


class RealPathStand(FilesStandCase):
    async def test_real_path_goes_to_the_kernel_act(self):
        path = os.path.join(self.workspace, 'real.txt')

        async def scenario():
            self.act(WRITE).run(path, b'real')
            return self.act(READ).run(path).value, (await self.act(act_names.async_twin(READ)).run_async(path)).value

        value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        self.assertEqual(value, (b'real', b'real'))
        os.remove(path)

    async def test_working_dir_template_is_rendered(self):
        async def scenario():
            self.act(WRITE).run('{{global.working_dir}}/tpl.txt', b'tpl')
            return self.act(READ).run(os.path.join(self.workspace, 'tpl.txt')).value

        value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        self.assertEqual(value, b'tpl')
        os.remove(os.path.join(self.workspace, 'tpl.txt'))

    async def test_dot_folder_write_is_refused(self):
        path = os.path.join(self.workspace, '.hidden', 'x.txt')

        async def scenario():
            self.act(WRITE).run(path, b'x')

        _value, error, _feed = await self.in_tool(scenario)
        self.assertIsInstance(error, PermissionError)
        self.assertFalse(os.path.exists(path))

    async def test_dot_folder_write_is_refused_for_a_windows_path(self):
        """Путь с диском Windows — абсолютный (дверь ядра `kernel_is_absolute_path_atomic`): гейт `deny_dot_write`
        стоит и на нём (было: «начинается с /» — `C:\\…` считался неразобранным и шёл мимо гейтов, трасса durban)."""
        async def scenario():
            self.act(WRITE).run('C:\\fmaos_dot_1992\\.hidden\\x.txt', b'x')

        _value, error, _feed = await self.in_tool(scenario)
        self.assertIsInstance(error, PermissionError)



if __name__ == '__main__':
    unittest.main()
