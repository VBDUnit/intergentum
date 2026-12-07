# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля работы с файлами (арх §8), заход 1: класс совпадает с декларацией, вызов — по
обязательной процедуре; канонизация пути (ссылки по компоненту, выход за базу, правила Windows), известные папки,
рабочая папка.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import dataclasses
import os
import shutil
import unittest

from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from tests._support.frames import as_module
from tests.stand.files._support import MODULE, FilesStandCase

DECLARED = {
    'canonize_path': FUNCTION_NON_ATOMIC,
    'write_path_key': FUNCTION_NON_ATOMIC,
    'is_virtual_path': FUNCTION_NON_ATOMIC,
    'get_known_dir': FUNCTION_NON_ATOMIC,
    'set_working_directory_pf': FUNCTION_NON_ATOMIC,
    'get_tree_entry_path': FUNCTION_ATOMIC,
    'gui_files_menu_state': FUNCTION_ASYNC,
    'gui_files_menu_click': FUNCTION_ASYNC,
}
#: Бинарные (арх §8): синхронная форма — долгая, `_async` — асинхронная.
BINARY = ('read_binary_file_pf', 'write_binary_file_pf', 'append_binary_file_pf', 'edit_binary_file_pf',
          'search_binary_file_pf', 'calculate_file_hash_pf', 'get_file_encoding_pf', 'check_binary_filled_pf',
          'detect_binary_content_type_pf')
DECLARED.update({'feed_directories': FUNCTION_ATOMIC, 'feed_attachment': FUNCTION_ATOMIC,
                 'feed_input_files': FUNCTION_NON_ATOMIC})
DECLARED.update({name: FUNCTION_NON_ATOMIC for name in BINARY})
DECLARED.update({name + '_async': FUNCTION_ASYNC for name in BINARY})
DECLARED.update({'companion_file_plan': FUNCTION_ASYNC, 'allowed_working_directory': FUNCTION_ASYNC})
#: Папка (ТЗ `TZ_files_one_door.md` §3.5): дверь для модулей, которым нужна пустая папка (распаковка архива).
DECLARED.update({'create_directory_pf': FUNCTION_NON_ATOMIC, 'create_directory_pf_async': FUNCTION_ASYNC})
#: Виртуальные диски (арх §8): создание и снос без сохранения — долгие синхронные, остальное — асинхронные.
DECLARED.update({'vdisk_create_pf': FUNCTION_NON_ATOMIC, 'vdisk_create_pf_async': FUNCTION_ASYNC,
                 'vdisk_delete_pf': FUNCTION_NON_ATOMIC,
                 'vdisk_delete_pf_async': FUNCTION_ASYNC, 'vdisk_dump_pf': FUNCTION_ASYNC,
                 'vdisk_load_pf': FUNCTION_ASYNC, 'vdisk_copy_in_pf': FUNCTION_ASYNC,
                 'vdisk_copy_out_pf': FUNCTION_ASYNC})


class PublicFunctionsStand(FilesStandCase):
    def call(self, function, *args):
        """Обязательная процедура: модуль загружен → функция есть и класс тот → вызов дверью класса."""
        modules = self.kernel.modules
        with as_module('tester'):
            self.assertTrue(modules.kernel_module_exists_atomic(MODULE))
            found = {f.name: f for f in modules.kernel_get_module_public_functions_atomic(MODULE)}
            self.assertEqual(found[function].function_class, DECLARED[function])
            if DECLARED[function] == FUNCTION_ATOMIC:
                return modules.kernel_call_module_function_atomic(MODULE, function, *args)
            return modules.kernel_call_module_function_non_atomic(MODULE, function, *args)

    def api(self):
        return __import__(f'modules.{MODULE}.public.api', fromlist=['api'])

    async def test_classes_match_declaration(self):
        found = {f.name: f.function_class
                 for f in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertEqual(found, DECLARED)

    async def test_canonize_relative_and_dots(self):
        base = os.path.realpath(self.tmp_dir())
        self.assertEqual(self.call('canonize_path', base, 'a/./b/../c.txt'), base + '/a/c.txt')
        self.assertEqual(self.call('canonize_path', base, '/etc//hosts'), '/etc/hosts')

    async def test_is_virtual_path_answers_like_the_assertion(self):
        """«Путь на виртуальном носителе?» (решение владельца 03.11) — та же логика, что утверждение
        `path.on_virtual`: лентовые точки — да, настоящий путь и относительный от рабочей папки — нет."""
        rules = self.kernel.rules
        with as_module('tester'):
            tree = rules.kernel_parse_assertion_tree_non_atomic('assert: path.on_virtual\n', 'yaml', strict=True)
        for path, virtual in (('/mnt/attachments_in_feed_as_files/agent_fixture/temp/x.txt', True), ('/mnt/attachments_in_feed_as_files/agent_fixture', True), ('/etc/hosts', False),
                              ('notes.txt', False), (os.path.realpath(self.tmp_dir()) + '/a.txt', False)):
            with self.subTest(path=path):
                self.assertIs(self.call('is_virtual_path', path), virtual)
                with as_module('tester'):
                    judged = await rules.kernel_check_assertion_tree_async(tree, path)
                self.assertIs(judged is True, virtual, 'функция и утверждение разошлись')
        with self.assertRaises(self.api().PathInvalid):
            self.call('is_virtual_path', '')

    async def test_canonize_refuses_escape(self):
        base = os.path.realpath(self.tmp_dir())
        with self.assertRaises(self.api().PathEscapesBase):
            self.call('canonize_path', base, '../outside.txt')

    async def test_canonize_expands_links_and_checks_them(self):
        base = os.path.realpath(self.tmp_dir())
        os.makedirs(os.path.join(base, 'real'))
        os.symlink(os.path.join(base, 'real'), os.path.join(base, 'inner'))
        os.symlink('/etc', os.path.join(base, 'out'))
        os.symlink('../..', os.path.join(base, 'real', 'up'))
        os.symlink('real', os.path.join(base, 'near'))
        self.assertEqual(self.call('canonize_path', base, 'inner/x.txt'), base + '/real/x.txt')
        self.assertEqual(self.call('canonize_path', base, 'near/x.txt'), base + '/real/x.txt')
        for escaping in ('out/hosts', 'real/up/etc'):
            with self.subTest(path=escaping), self.assertRaises(self.api().PathEscapesBase):
                self.call('canonize_path', base, escaping)

    async def test_canonize_link_loop_hits_the_ceiling(self):
        base = os.path.realpath(self.tmp_dir())
        os.symlink(os.path.join(base, 'b'), os.path.join(base, 'a'))
        os.symlink(os.path.join(base, 'a'), os.path.join(base, 'b'))
        with self.assertRaises(self.api().LinkDepthExceeded):
            self.call('canonize_path', base, 'a')
        self.assertEqual(len(self.notifications(self.kernel, 'files.canonize_link_depth')), 1)

    async def test_canonize_windows_rules(self):
        state = self.module_state
        previous, state.PLATFORM = state.PLATFORM, 'win32'
        try:
            for bad in ('C:/dir/CON.txt', 'C:/dir/file.txt:stream', 'C:/dir/name. ', '//?/C:/x', 'C:relative'):
                with self.subTest(path=bad), self.assertRaises(self.api().PathInvalid):
                    self.call('canonize_path', 'C:/', bad)
        finally:
            state.PLATFORM = previous

    async def test_known_dirs_exist(self):
        for kind in ('temp', 'user_home'):
            with self.subTest(kind=kind):
                path = self.call('get_known_dir', kind)
                self.assertTrue(os.path.isdir(path), path)
        with self.assertRaises(ValueError):
            self.call('get_known_dir', 'nowhere')

    async def test_set_working_directory(self):
        target = os.path.realpath(self.tmp_dir())
        previous = self.call('set_working_directory_pf', target)
        self.assertEqual(previous, self.workspace)
        self.assertEqual(self.kernel.globals.kernel_global_try_get_atomic('working_dir'), (True, target))
        with self.assertRaises(FileNotFoundError):
            self.call('set_working_directory_pf', os.path.join(target, 'absent'))
        self.call('set_working_directory_pf', self.workspace)


if __name__ == '__main__':
    unittest.main()


class LargeRealFileTest(FilesStandCase):
    """Асинхронная форма читает настоящий файл любого размера (тело поднимает ядро; больше порога вечной холодности —
    ссылка на файл без копии в ОЗУ); синхронная — только в пределах `[binary].max_size` и говорит, что звать."""
    KERNEL_OVERRIDES = {'block_always_cold_threshold': 8192}

    async def test_async_reads_above_the_ceiling_and_sync_refuses(self):
        path = os.path.join(self.workspace, 'pf_huge.bin')
        data = bytes(range(256)) * 80
        with open(path, 'wb') as handle:
            handle.write(data)
        settings = __import__(f'modules.{MODULE}.state', fromlist=['state']).SETTINGS
        settings.binary.max_size = 4096                  # потолок модуля ниже файла
        modules = self.kernel.modules
        with as_module('tester'):
            chunk = await modules.kernel_call_module_function_async('files', 'read_binary_file_pf_async', path)
            self.assertEqual(bytes(await chunk.read_all_async()), data)
            with self.assertRaises(OSError) as refused:
                modules.kernel_call_module_function_non_atomic('files', 'read_binary_file_pf', path)
        self.assertIn('read_binary_file_pf_async', str(refused.exception))


class BinaryPublicFunctionsTest(FilesStandCase):
    async def test_a_real_file_is_not_read_whole_by_an_act(self):
        """Настоящий файл — дверью ядра «чанк из файла»: тип распознаётся по шапке самого чанка (письмо GUI 03.11),
        тело поднимает менеджер блоков — актом файл целиком не читается (без второй копии байтов в ОЗУ)."""
        path = os.path.join(self.workspace, 'pf_big.bin')
        data = bytes(range(256)) * 400
        with open(path, 'wb') as handle:
            handle.write(data)
        sizes = []

        def keep(payload):
            if payload.act.startswith('fs.binary.read'):
                sizes.append(payload.arguments[2])
            return None

        self.subscribe(self.kernel, 'async_act_run_before_non_atomic', keep, module='watcher')
        with as_module('tester'):
            chunk = await self.kernel.modules.kernel_call_module_function_async('files', 'read_binary_file_pf_async',
                                                                               path)
        self.assertEqual(bytes(await chunk.read_all_async()), data)
        self.assertEqual(chunk.visible_name, 'pf_big.bin')
        self.assertLess(max(sizes, default=0), len(data), f'тело актом не читается целиком: {sizes}')

    async def test_round_trip_both_forms(self):
        path = os.path.join(self.workspace, 'pf_round.bin')
        data = bytes(range(256)) * 10
        with open(path, 'wb') as handle:
            handle.write(data)
        modules = self.kernel.modules
        classes = {item.name: item.function_class for item in modules.kernel_get_module_public_functions_atomic('files')}
        self.assertEqual(classes['read_binary_file_pf'], FUNCTION_NON_ATOMIC)
        self.assertEqual(classes['read_binary_file_pf_async'], FUNCTION_ASYNC)
        with as_module('tester'):
            chunk = modules.kernel_call_module_function_non_atomic('files', 'read_binary_file_pf', path)
            self.assertEqual(chunk.visible_name, 'pf_round.bin')
            again = await modules.kernel_call_module_function_async('files', 'read_binary_file_pf_async', path)
            self.assertEqual(bytes(await again.read_all_async()), data)
            copy = os.path.join(self.workspace, 'pf_copy.bin')
            await modules.kernel_call_module_function_async('files', 'write_binary_file_pf_async', again, copy)
            with self.assertRaises(FileExistsError):
                await modules.kernel_call_module_function_async('files', 'write_binary_file_pf_async', again, copy)
            self.assertEqual(modules.kernel_call_module_function_non_atomic(
                'files', 'calculate_file_hash_pf', copy, 'crc32'),
                await modules.kernel_call_module_function_async('files', 'calculate_file_hash_pf_async', path, 'crc32'))
            hits = modules.kernel_call_module_function_non_atomic('files', 'search_binary_file_pf', copy, b'\x10\x11', 3)
            self.assertEqual(hits, [16, 272, 528])
            self.assertEqual(modules.kernel_call_module_function_non_atomic('files', 'get_file_encoding_pf', copy),
                             'binary')
            self.assertFalse(modules.kernel_call_module_function_non_atomic('files', 'check_binary_filled_pf', copy))


class AtomicWriteTest(FilesStandCase):
    """Запись публичной функцией — атомарная (ТЗ `TZ_files_one_door.md` §3.5): временный файл рядом и
    переименование; недостающие папки создаёт акт; занятое имя при `overwrite=False` — `FileExistsError`."""

    async def pf(self, function, *args):
        with as_module('tester'):
            return await self.kernel.modules.kernel_call_module_function_async(MODULE, function, *args)

    def pf_sync(self, function, *args):
        with as_module('tester'):
            return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, function, *args)

    def chunk(self, data):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, extension='bin')

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.base = os.path.join(self.workspace, 'pf_atomic_' + self.id().rsplit('.', 1)[-1])
        shutil.rmtree(self.base, ignore_errors=True)
        self.addCleanup(shutil.rmtree, self.base, True)

    def leftovers(self, folder):
        return sorted(name for name in os.listdir(folder) if name.endswith('.partial'))

    async def test_writes_into_missing_folders_and_leaves_no_partial(self):
        target = os.path.join(self.base, 'a', 'b', 'out.bin')
        await self.pf('write_binary_file_pf_async', self.chunk(b'first'), target)
        self.pf_sync('write_binary_file_pf', self.chunk(b'second'), target, True)
        with open(target, 'rb') as stream:
            self.assertEqual(stream.read(), b'second')
        self.assertEqual(self.leftovers(os.path.dirname(target)), [])

    async def test_taken_name_without_overwrite_is_refused_and_untouched(self):
        os.makedirs(self.base)
        target = os.path.join(self.base, 'taken.bin')
        with open(target, 'wb') as stream:
            stream.write(b'mine')
        with self.assertRaises(FileExistsError):
            await self.pf('write_binary_file_pf_async', self.chunk(b'theirs'), target)
        with self.assertRaises(FileExistsError):
            self.pf_sync('write_binary_file_pf', self.chunk(b'theirs'), target)
        with open(target, 'rb') as stream:
            self.assertEqual(stream.read(), b'mine')
        self.assertEqual(self.leftovers(self.base), [])

    async def test_interrupted_write_leaves_nothing_under_the_name(self):
        """Тело чанка пропало посреди записи: первое окно уже записано, перед вторым файл, к которому привязан чанк,
        удалили. Под настоящим именем — ничего, временного файла нет; при `overwrite=False` занятое имя освобождено."""
        state = self.module_state
        before = state.SETTINGS
        state.SETTINGS = dataclasses.replace(before, feed_io=dataclasses.replace(before.feed_io, window_bytes=4096))
        self.addCleanup(setattr, state, 'SETTINGS', before)
        os.makedirs(self.base)
        source = os.path.join(self.base, 'source.bin')
        appended = []

        def cut(payload):
            if payload.act.startswith('fs.binary.append') and not appended:
                appended.append(payload.arguments[0])
                os.remove(source)                      # оснастка: мир меняется посреди записи
            return None

        self.subscribe(self.kernel, 'async_act_run_before_non_atomic', cut, module='cutter')
        for overwrite in (True, False):
            appended.clear()
            with open(source, 'wb') as stream:
                stream.write(os.urandom(1 << 16))
            with as_module('tester'):
                chunk = await self.kernel.activities.kernel_create_binary_chunk_from_file_async(source, want_cold=True)
            target = os.path.join(self.base, f'out_{overwrite}.bin')
            with self.assertRaises(Exception):
                await self.pf('write_binary_file_pf_async', chunk, target, overwrite)
            self.assertTrue(appended, 'запись дошла до второго окна')
            self.assertFalse(os.path.exists(target), overwrite)
        self.assertEqual(self.leftovers(self.base), [])

    async def test_create_directory(self):
        folder = os.path.join(self.base, 'x', 'y')
        await self.pf('create_directory_pf_async', folder)
        self.pf_sync('create_directory_pf', folder)                 # есть — не ошибка
        self.assertTrue(os.path.isdir(folder))
        blocker = os.path.join(self.base, 'file')
        with open(blocker, 'wb') as stream:
            stream.write(b'f')
        with self.assertRaises(OSError):
            await self.pf('create_directory_pf_async', os.path.join(blocker, 'inner'))

    async def test_virtual_disk(self):
        await self.pf('write_binary_file_pf_async', self.chunk(b'vdisk'), 'Ъ:\\pf_atomic\\deep\\v.bin')
        chunk = await self.pf('read_binary_file_pf_async', 'Ъ:/pf_atomic/deep/v.bin')
        self.assertEqual(bytes(await chunk.read_all_async()), b'vdisk')
        with self.assertRaises(FileExistsError):
            await self.pf('write_binary_file_pf_async', self.chunk(b'again'), 'Ъ:/pf_atomic/deep/v.bin')
        await self.pf('create_directory_pf_async', 'Ъ:/pf_atomic/empty')

        async def listed():
            act = self.kernel.acts.kernel_get_act_atomic('fs.dir.list')
            names = sorted(entry.name for entry in act.run('Ъ:/pf_atomic').value)
            inner = sorted(entry.name for entry in act.run('Ъ:/pf_atomic/deep').value)
            self.kernel.acts.kernel_get_act_atomic('fs.dir.delete').run('Ъ:/pf_atomic', True)
            return names, inner
        value, error, _feed = await self.in_tool(listed)
        self.assertIsNone(error, repr(error))
        self.assertEqual(value, (['deep', 'empty'], ['v.bin']))


class DiskPublicFunctionsTest(FilesStandCase):
    """Публичные функции дисков (арх §8): создать, скопировать дерево внутрь и наружу обычными файловыми актами,
    образ чанком и файлом, поднять из образа, снести."""

    def sync(self, function, *args, **kwargs):
        with as_module('tester'):
            return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, function, *args, **kwargs)

    async def run_async(self, function, *args, **kwargs):
        with as_module('tester'):
            return await self.kernel.modules.kernel_call_module_function_async(MODULE, function, *args, **kwargs)

    async def test_create_copy_dump_load_delete(self):
        source = os.path.join(self.workspace, 'pf_tree')
        os.makedirs(os.path.join(source, 'sub'), exist_ok=True)
        for relative, data in (('a.txt', b'alpha'), ('sub/b.txt', b'beta')):
            with open(os.path.join(source, relative), 'wb') as handle:
                handle.write(data)
        with self.assertRaises(BlockingIOError):
            self.sync('vdisk_create_pf', '/pf', '4MB', 'global')        # глобальный — у головного процесса
        summary = await self.run_async('vdisk_create_pf_async', '/pf', '4MB', 'global')
        self.assertEqual((summary['mount'], summary['shading']), ('/pf', False))
        seen = []
        copied = await self.run_async('vdisk_copy_in_pf', source, '/pf/tree', lambda done, total: seen.append(done))
        self.assertEqual((copied, seen[-1]), (9, 9))
        with self.assertRaises(ValueError):
            await self.run_async('vdisk_copy_in_pf', '/pf/tree', source)             # направление — с диска внутрь нет
        back = os.path.join(self.workspace, 'pf_back')
        await self.run_async('vdisk_copy_out_pf', '/pf/tree', back)
        with open(os.path.join(back, 'sub', 'b.txt'), 'rb') as handle:
            self.assertEqual(handle.read(), b'beta')
        chunk = await self.run_async('vdisk_dump_pf', '/pf', None, False, False, 'key')
        self.assertEqual(chunk.visible_name, 'pf.vbdump')
        image = await self.run_async('vdisk_dump_pf', '/pf', os.path.join(self.workspace, 'pf.img'), True)
        self.assertTrue(image.endswith('pf.img'))
        with self.assertRaises(BlockingIOError):
            self.sync('vdisk_delete_pf', '/pf')
        self.assertTrue(await self.run_async('vdisk_delete_pf_async', '/pf'))
        with self.assertRaises(ValueError):
            await self.run_async('vdisk_load_pf', chunk, '/again', 'key', 'global')
        owner = self.root.value
        self.assertEqual(await self.run_async('vdisk_load_pf', chunk, '/again', 'key', 'private', owner), '/again')
        self.assertEqual(await self.run_async('vdisk_load_pf', image, '/third', None, 'private', owner), '/third')

        async def read_both():
            act = self.kernel.acts.kernel_get_act_atomic('fs.file.read')
            return [act.run(f'{name}/tree/a.txt').value for name in ('/again', '/third')]
        value, error, _feed = await self.in_tool(read_both)
        self.assertIsNone(error, repr(error))
        self.assertEqual(value, [b'alpha', b'alpha'], 'приватные диски хозяина видны его тулу')


class FilesMenuStand(FilesStandCase):
    """Меню записи дерева в окне GUI (решение владельца 02.11): «запечатать / распечатать» — тулом write_file от
    имени человека; значок в описании сохраняется."""

    class Action:
        def __init__(self):
            self.calls = []

        async def run_tool_async(self, tool, args):
            self.calls.append((tool, args))
            return {'status': 'done', 'text': '', 'activity': None}

    async def call(self, name, *args, **kwargs):
        with as_module('tester'):
            return await self.kernel.modules.kernel_call_module_function_async(MODULE, name, *args, **kwargs)

    async def test_state_offers_the_switch(self):
        folder = {'kind': 'd', 'path': '/w/rec', 'sealed': False}
        state = await self.call('gui_files_menu_state', folder, ['seal', 'unseal'], {'language': 'ru'})
        self.assertTrue(state['items']['seal']['visible'])
        self.assertFalse(state['items']['unseal']['visible'])
        sealed = await self.call('gui_files_menu_state', dict(folder, sealed=True), ['seal', 'unseal'], {})
        self.assertEqual((sealed['items']['seal']['visible'], sealed['items']['unseal']['visible']), (False, True))
        file_ = await self.call('gui_files_menu_state', {'kind': 'f', 'path': '/w/a'}, ['seal'], {})
        self.assertFalse(file_['items']['seal']['visible'])

    async def test_click_updates_sealed_keeping_other_descriptor_keys_and_comments(self):
        folder = os.path.join(self.workspace, 'menu_rec')
        original = ('# Folder settings\n[folder]\nicon = "mark.svg"\nexclude_from_file_search = true\n'
                    '\n[other]\nkey = "value"\n')
        self.write('menu_rec/.folder.toml', original)
        action = self.Action()
        self.assertIsNone(await self.call('gui_files_menu_click', {'kind': 'd', 'path': folder}, 'seal', {},
                                          action=action))
        (tool, args), = action.calls
        self.assertEqual(tool, 'write_file')
        self.assertTrue(args['path'].endswith('.folder.toml'))
        self.assertIn('expect', args)
        self.assertEqual(args['text'], original.replace('\n\n[other]', '\nsealed = true\n\n[other]'))
        self.write('menu_rec/.folder.toml', args['text'])
        action = self.Action()
        await self.call('gui_files_menu_click', {'kind': 'd', 'path': folder}, 'unseal', {}, action=action)
        self.assertEqual(action.calls[0][1]['text'], original.replace('\n\n[other]', '\nsealed = false\n\n[other]'))
        self.write('menu_rec/.folder.toml', '[folder\n')
        action = self.Action()
        self.assertIn('could not update .folder.toml', await self.call(
            'gui_files_menu_click', {'kind': 'd', 'path': folder}, 'seal', {}, action=action))
        self.assertEqual(action.calls, [])
        self.assertIn('путь', await self.call('gui_files_menu_click', {'kind': 'd'}, 'seal', {'language': 'ru'},
                                              action=self.Action()))

