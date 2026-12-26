# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля работы с файлами, заход 1 (быстрый слой): загрузка и регистрации, выгрузка без остатка, лентовые
точки по ID активности из тела тула, реальный путь через затенение, гейты, алиасы.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import errno
import importlib
import os
import unittest

from kernel.acts import names as act_names
from sync.threads import run_blocking
from tests._support.frames import as_module
from tests._support.waiting import wait_until_async
from tests.contract.sync._support import deadline_sanity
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
#: Потолок ожидания потоков сценария, с.
DEADLINE = 60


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
        self.assertEqual(names, ['image.png', 'report.txt', 'temp'])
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

    async def test_stamp_of_a_feed_file_changes_on_same_length_overwrite(self):
        """Штамп `expect` файла лентовой точки: время у него — время сообщения, а перезапись той же длины кладёт новый
        чанк — штамп обязан стать другим (иначе «пиши, только если файл ещё такой» не заметит чужую запись)."""
        textfile = importlib.import_module(f'modules.{MODULE}.tools.textfile')

        async def scenario():
            self.act(WRITE).run(self.draft_dir + '/s.txt', b'one')
            first = textfile.stamp(self.act(INFO).run(self.draft_dir + '/s.txt').value, self.draft_dir + '/s.txt')
            again = textfile.stamp(self.act(INFO).run(self.draft_dir + '/s.txt').value, self.draft_dir + '/s.txt')
            self.act(WRITE).run(self.draft_dir + '/s.txt', b'two')
            second = textfile.stamp(self.act(INFO).run(self.draft_dir + '/s.txt').value, self.draft_dir + '/s.txt')
            return first, again, second

        value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        first, again, second = value
        self.assertEqual(first, again, 'файл не менялся — штамп тот же')
        self.assertNotEqual(first, second)
        self.assertEqual(first.split(':')[1], second.split(':')[1], 'размер тот же — различает отпечаток чанка')

    async def test_drafts_and_published_files_share_the_feed(self):
        from kernel.entities.meta import AREA_GLOBAL

        self.attach(self.root, 'received', 'txt', b'from another agent',
                    meta=((AREA_GLOBAL, 'no_forward', True),))

        async def scenario():
            own, draft = self.own_feed, self.draft_dir
            self.act(WRITE).run(draft + '/answer.txt', b'one')
            self.act(APPEND).run(draft + '/answer.txt', b'+two')
            self.act(WRITE).run(own + '/answer.txt', b'done')
            self.act(RENAME).run(draft + '/answer.txt', draft + '/renamed.txt')
            with self.assertRaises(FileExistsError):
                self.act(WRITE).run(own + '/answer.txt', b'over')
            with self.assertRaises(OSError) as deletion:
                self.act(DELETE).run(own + '/answer.txt')
            self.assertEqual(deletion.exception.errno, errno.EROFS)
            read = self.act(READ)
            self.assertEqual(read.run(self.emitter_feed + '/received.txt').value, b'from another agent')
            self.assertEqual(read.run(draft + '/renamed.txt').value, b'one+two')
            self.assertEqual(read.run(own + '/answer.txt').value, b'done')
            root = own.rsplit('/', 1)[0]
            return ({entry.name for entry in self.act(LIST).run(root).value}, own.rsplit('/', 1)[1])

        value, error, feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        names, own_id = value
        self.assertEqual(names, {own_id, self.root.value})
        drafts = [m for m in feed if m.meta.find_visible('files.draft')[0]]
        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts[0].meta.find_visible('files.draft'), (True, 'renamed.txt'))
        self.assertEqual(drafts[0].meta.find_visible('no_forward'), (True, True))
        published = [m for m in feed if m.meta.find_visible('forward_group')[0]]
        self.assertEqual(self.binary_names(published), ['answer.txt'])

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

    async def test_parallel_appends_lose_nothing(self):
        """Дописывание — «прочитал тело → собрал новое → поставил»: потоки пула слоя перекрываются по-настоящему, и
        без «сравнить и заменить» часть дописанного теряется (замена по устаревшему чтению)."""
        appenders, rounds = 8, 30
        append = self.act(APPEND)

        def one(index):
            for i in range(rounds):
                append.run(self.draft_dir + '/log.txt', f'[{index}.{i}]'.encode())

        async def scenario():
            self.act(WRITE).run(self.draft_dir + '/log.txt', b'')
            await asyncio.gather(*(run_blocking(one, index, sanity=deadline_sanity(DEADLINE))
                                   for index in range(appenders)))
            return self.act(READ).run(self.draft_dir + '/log.txt').value, [e.name for e in self.act(LIST).run(self.draft_dir).value]

        value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        body, names = value
        self.assertEqual(names, ['log.txt'])
        pieces = sorted(body.decode().strip('[]').split(']['))
        self.assertEqual(pieces, sorted(f'{index}.{i}' for index in range(appenders) for i in range(rounds)))

    async def test_file_without_extension(self):
        """Файл без расширения: в ленте — чанк с меткой `__missing_extension__`, в точке — имя как записано; имя с меткой
        явно — «Invalid argument»."""
        async def scenario():
            self.act(WRITE).run(self.draft_dir + '/Makefile', b'all:')
            names = [e.name for e in self.act(LIST).run(self.draft_dir).value]
            body = self.act(READ).run(self.draft_dir + '/Makefile').value
            try:
                self.act(WRITE).run(self.draft_dir + '/x.__missing_extension__', b'?')
                refused = None
            except OSError as error:
                refused = error.errno
            return names, body, refused

        value, error, feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        names, body, refused = value
        self.assertEqual(names, ['Makefile'])
        self.assertEqual(body, b'all:')
        self.assertEqual(refused, errno.EINVAL)
        self.assertTrue(any(m.meta.find_visible('files.draft') == (True, 'Makefile') for m in feed))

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

    async def test_names_behave_like_file_names(self):
        """Имена на точке ведут себя как имена файлов (имена вложений ядра, решение архитектора 22.10): одно имя с
        разными расширениями, точки внутри имени, удалить и создать снова, переименовать туда и обратно."""
        names = ('report.txt', 'report.pdf', 'Makefile', 'Makefile.bin', 'a.tar.gz', 'v1.2.txt', '.bashrc')

        async def scenario():
            for name in names:
                self.act(WRITE).run(self.draft_dir + '/' + name, name.encode())
            self.act(DELETE).run(self.draft_dir + '/report.txt')
            self.act(WRITE).run(self.draft_dir + '/report.txt', b'again')
            self.act(RENAME).run(self.draft_dir + '/a.tar.gz', self.draft_dir + '/b.tar.gz')
            self.act(RENAME).run(self.draft_dir + '/b.tar.gz', self.draft_dir + '/a.tar.gz')
            listed = sorted(e.name for e in self.act(LIST).run(self.draft_dir).value)
            bodies = {name: self.act(READ).run(self.draft_dir + '/' + name).value for name in names}
            return listed, bodies

        value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        listed, bodies = value
        self.assertEqual(listed, sorted(names))
        self.assertEqual(bodies, {name: (b'again' if name == 'report.txt' else name.encode()) for name in names})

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

    async def test_stream_write_on_a_point_is_an_ordinary_file(self):
        """Потоковая тройка `fs.binary.stream_write.*` на в черновиках (концепт 110 «лента как файловая система»: любой
        тул, пишущий потоком): исключительное создание, куски, закрытие → вложение ленты; переименование на место;
        погашенный талон — `EBADF`, а не талон ядра. До правки `begin` отвечал `EOPNOTSUPP`."""
        begin = self.act(act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME)
        step = self.act(act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME)
        finish = self.act(act_names.FS_BINARY_STREAM_WRITE_FINISH_ACT_NAME)

        async def scenario():
            talon = (await begin.run_async(self.draft_dir + '/a.zip.partial', False)).value
            opened = self.act(EXISTS).run(self.draft_dir + '/a.zip.partial').value
            for piece in (b'PK', b'\x03\x04', b'tail'):
                await step.run_async(talon, piece)
            await finish.run_async(talon)
            self.act(RENAME).run(self.draft_dir + '/a.zip.partial', self.draft_dir + '/a.zip')
            try:
                await begin.run_async(self.draft_dir + '/a.zip', False)
                exclusive = None
            except FileExistsError as error:
                exclusive = error
            try:
                await step.run_async(talon, b'late')
                late = None
            except OSError as error:
                late = error
            listed = sorted(e.name for e in self.act(LIST).run(self.draft_dir).value)
            return opened, self.act(READ).run(self.draft_dir + '/a.zip').value, exclusive, late, listed

        value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        opened, body, exclusive, late, listed = value
        self.assertFalse(opened, 'файл виден только после завершения потока')
        self.assertEqual(body, b'PK\x03\x04tail')
        self.assertIsInstance(exclusive, FileExistsError)
        self.assertEqual(getattr(late, 'errno', None), errno.EBADF)
        self.assertEqual(listed, ['a.zip'])
        self.assertEqual(self.module_state.FEED_STREAMS.snapshot(), (), 'поток закрыт — записи нет')

    async def test_abandoned_point_stream_goes_with_its_feed(self):
        """Поток, брошенный без `finish`: лента удалена — запись потока снята (память модуля не течёт)."""
        begin = self.act(act_names.FS_BINARY_STREAM_WRITE_BEGIN_ACT_NAME)
        step = self.act(act_names.FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME)

        async def scenario():
            talon = (await begin.run_async(self.draft_dir + '/left.bin', True)).value
            await step.run_async(talon, b'x' * 10)
            return len(self.module_state.FEED_STREAMS.snapshot())

        value, error, _feed = await self.in_tool(scenario)
        self.assertIsNone(error, repr(error))
        self.assertEqual(value, 1)
        self.assertTrue(await wait_until_async(lambda: not self.module_state.FEED_STREAMS.snapshot(), seconds=10))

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
