# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд тулов записи модуля работы с файлами (арх §7): кодировка файла сохраняется, новые — по настройкам; штамп
`expect`; разделы markdown; папки, перенос, копирование, удаление; отказы текстом; рестарт со сверкой.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import dataclasses
import importlib
import os

from kernel.entities.chunks import TextChunk
from tests._support import world
from tests._support.frames import as_module
from tests.stand.files.test_tools_reading import MARKDOWN, ToolsCase


class WriteTest(ToolsCase):
    def chunk(self, data):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, extension='bin')

    def read(self, name):
        with open(os.path.join(self.workspace, self.rel(name)), 'rb') as handle:
            return handle.read()

    async def test_write_new_file_is_utf8_without_bom(self):
        answer = await self.call('write_file', path=self.rel('n.txt'), text='привет\nмир')
        self.assertIn('2', answer)
        self.assertEqual(self.read('n.txt'), 'привет\nмир'.encode('utf-8'))

    async def test_multilink_refusal_reaches_tools_and_preserves_both_names(self):
        target = self.rel('draft.py')
        self.put('draft.py', b'value = 1\n')
        self.put('source.py', b'value = 2\n')
        alias = self.rel('alias.py')
        world.hard_link(os.path.join(self.workspace, target), os.path.join(self.workspace, alias))
        for tool, args in (
            ('write_file', dict(path=alias, text='value = 2')),
            ('apply_diff', dict(path=alias, diff='<<<<<<< SEARCH\nvalue = 1\n=======\nvalue = 2\n>>>>>>> REPLACE')),
            ('copy_file', dict(source=self.rel('source.py'), destination=alias, overwrite='true')),
        ):
            with self.subTest(tool=tool):
                self.assertIn('жёстких имён', await self.call(tool, **args))
                for name in ('draft.py', 'alias.py'):
                    self.assertEqual(self.read(name), b'value = 1\n')

    async def test_overwrite_keeps_encoding_bom_and_newlines(self):
        self.put('cp.txt', 'старый текст файла в windows-1251\r\nвторая строка\r\n'.encode('cp1251'))
        await self.call('write_file', path=self.rel('cp.txt'), text='новый текст\nещё строка\n')
        self.assertEqual(self.read('cp.txt'), 'новый текст\r\nещё строка\r\n'.encode('cp1251'))
        self.put('bom.txt', '﻿старое\n'.encode('utf-8'))
        await self.call('write_file', path=self.rel('bom.txt'), text='новое\n')
        self.assertEqual(self.read('bom.txt'), '﻿новое\n'.encode('utf-8'))

    async def test_auto_binary_keeps_original_bytes_even_for_text(self):
        self.module_state.SETTINGS.tools.text_max_size = 2
        self.module_state.SETTINGS.feed_io.window_bytes = 3
        for name, data in (('utf8.txt', 'новое\n'.encode('utf-8')),
                           ('bom.txt', 'новое\n'.encode('utf-8-sig')),
                           ('raw.bin', b'\x00\xff\r\n'), ('empty.bin', b'')):
            self.put(name, 'старый текст в windows-1251\r\n'.encode('cp1251'))
            answer = await self.call('write_file', path=self.rel(name), content=(self.chunk(data),))
            self.assertEqual(self.read(name), data, answer)
            self.assertIn(str(len(data)), answer)

    async def test_text_chunk_and_forced_utf8_transport_preserve_destination_format(self):
        for name, content, mode in (('text.txt', TextChunk('новый\nтекст\n'), 'auto'),
                                    ('upload.txt', self.chunk('новый\nтекст\n'.encode('utf-8')), 'text')):
            self.put(name, 'старый текст в windows-1251\r\n'.encode('cp1251'))
            answer = await self.call('write_file', path=self.rel(name), content=(content,), mode=mode)
            self.assertEqual(self.read(name), 'новый\r\nтекст\r\n'.encode('cp1251'), answer)

    async def test_binary_expect_and_yaml_reply(self):
        self.put('s.bin', b'original')
        info = await self.call('get_file_info', path=self.rel('s.bin'))
        stamp = info.rsplit(' ', 1)[-1]
        answer = await self.call('write_file', path=self.rel('s.bin'), content=(self.chunk(b'\xffnew'),),
                                 expect=stamp, format='yaml')
        data = self.kernel.kernel_load_yaml_non_atomic(answer)
        self.assertEqual((data['size'], self.read('s.bin')), (4, b'\xffnew'))
        self.assertNotEqual(data['stamp'], stamp)
        stale = await self.call('write_file', path=self.rel('s.bin'), content=(self.chunk(b'bad'),),
                                expect=stamp, format='yaml')
        self.assertTrue(self.kernel.kernel_load_yaml_non_atomic(stale)['changed'])
        self.assertEqual(self.read('s.bin'), b'\xffnew')

    async def test_create_accepts_both_chunk_kinds_and_refuses_existing(self):
        for name, content, expected in (('binary.txt', self.chunk(b'\xff\x00'), b'\xff\x00'),
                                        ('text.txt', TextChunk('привет'), 'привет'.encode('utf-8'))):
            answer = await self.call('create_file', path=self.rel(name), content=(content,))
            self.assertEqual(self.read(name), expected, answer)
            await self.call('create_file', path=self.rel(name), content=(self.chunk(b'replacement'),))
            self.assertEqual(self.read(name), expected)
        answer = await self.call('create_file', path=self.rel('encoded.txt'),
                                 content=(self.chunk('привет'.encode('utf-8')),), mode='text', encoding='cp1251')
        self.assertEqual(self.read('encoded.txt'), 'привет'.encode('cp1251'), answer)

    async def test_invalid_input_leaves_destination_untouched(self):
        self.put('keep', b'keep')
        for args in ({'content': (self.chunk(b'\xff'),), 'mode': 'text'},
                     {'content': (self.chunk(b'x'),), 'encoding': 'cp1251'},
                     {'content': (TextChunk('x'),), 'mode': 'attachment'},
                     {'text': 'x', 'mode': 'attachment'}, {'text': 'x', 'mode': 'guess'},
                     {'text': 'x', 'content': (self.chunk(b'x'),)},
                     {'content': (self.chunk(b'x'), self.chunk(b'y'))}, {}):
            answer = await self.call('write_file', path=self.rel('keep'), **args)
            self.assertEqual(self.read('keep'), b'keep', answer)
        self.module_state.SETTINGS.tools.text_max_size = 1
        answer = await self.call('write_file', path=self.rel('keep'),
                                 content=(self.chunk(b'long'),), mode='text')
        self.assertEqual(self.read('keep'), b'keep', answer)

    async def test_attachment_mode_and_binary_overwrite_directory_refusal(self):
        answer = await self.call('write_file', path=self.rel('new/deep/file.bin'),
                                 content=(self.chunk(b'\xff'),), mode='attachment')
        self.assertEqual(self.read('new/deep/file.bin'), b'\xff', answer)
        answer = await self.call('write_file', path=self.rel('new'), content=(self.chunk(b'bad'),))
        self.assertTrue(os.path.isdir(os.path.join(self.workspace, self.rel('new'))), answer)

    async def test_binary_content_uses_virtual_disk_routing(self):
        await self.call('create_virtual_disk', name='/universal-write', size='4MB', children_visible='false')
        try:
            for tool in ('write_file', 'create_file'):
                path = f'/universal-write/{tool}.txt'
                answer = await self.call(tool, path=path, content=(self.chunk(b'\xff\x00'),))
                found = await self.call('get_file_info', path=path, format='yaml')
                self.assertEqual(self.kernel.kernel_load_yaml_non_atomic(found)['size'], 2, answer)
                await self.call('write_file', path=path, content=(TextChunk('text'),))
                self.assertIn('text', await self.call('read_file', path=path))
        finally:
            await self.call('delete_virtual_disk', name='/universal-write')

    async def test_unencodable_character_leaves_file_untouched(self):
        original = 'текст в windows-1251 для проверки\r\n'.encode('cp1251')
        self.put('cp.txt', original)
        answer = await self.call('write_file', path=self.rel('cp.txt'), text='эмодзи 😀')
        self.assertIn('😀', answer)
        self.assertEqual(self.read('cp.txt'), original)
        forced = await self.call('write_file', path=self.rel('cp.txt'), text='эмодзи 😀', encoding='utf-8')
        self.assertIn('utf-8', forced)
        self.assertEqual(self.read('cp.txt'), 'эмодзи 😀'.encode('utf-8'))

    async def test_expect_stamp(self):
        self.put('s.txt', 'one\n')
        info = await self.call('get_file_info', path=self.rel('s.txt'))
        stamp = info.rsplit(' ', 1)[-1]
        ok = await self.call('write_file', path=self.rel('s.txt'), text='two\n', expect=stamp)
        self.assertIn('1', ok)
        stale = await self.call('write_file', path=self.rel('s.txt'), text='three\n', expect=stamp)
        self.assertIn(stamp, stale)
        self.assertEqual(self.read('s.txt'), b'two\n')

    async def test_every_creating_tool_gets_missing_folders_from_the_act(self):
        """Папки создаёт акт записи модуля (ТЗ `TZ_files_one_door.md` §3) — значит, у всех создающих тулов сразу."""
        for tool, name in (('write_file', 'w'), ('create_file', 'c')):
            answer = await self.call(tool, path=self.rel(f'research/{name}/vienna/plan.md'), text='# plan\n')
            self.assertEqual(self.read(f'research/{name}/vienna/plan.md'), b'# plan\n', answer)
        self.put('src.txt', 'moved')
        await self.call('move_file', source=self.rel('src.txt'), destination=self.rel('moved/deep/dst.txt'))
        self.assertEqual(self.read('moved/deep/dst.txt'), b'moved')

    async def test_switched_off_missing_folder_is_the_error_of_the_world(self):
        state = importlib.import_module('modules.files.state')
        before = state.SETTINGS
        state.SETTINGS = dataclasses.replace(before, write=dataclasses.replace(before.write, create_parents=False))
        self.addCleanup(setattr, state, 'SETTINGS', before)
        answer = await self.call('write_file', path=self.rel('nowhere/plan.md'), text='# plan\n')
        self.assertIn('nowhere', answer)
        self.assertFalse(os.path.exists(os.path.join(self.workspace, self.rel('nowhere'))))

    async def test_file_in_place_of_a_folder_is_refused(self):
        self.put('notes', 'a file, not a folder')
        answer = await self.call('write_file', path=self.rel('notes/inner/x.txt'), text='x')
        self.assertIn('notes', answer)
        self.assertFalse(os.path.isdir(os.path.join(self.workspace, self.rel('notes'))))

    async def test_create_refuses_existing(self):
        first = await self.call('create_file', path=self.rel('c.txt'), text='a')
        self.assertIn('c.txt', first)
        second = await self.call('create_file', path=self.rel('c.txt'), text='b')
        self.assertIn('c.txt', second)
        self.assertEqual(self.read('c.txt'), b'a')

    async def test_append_adds_missing_newline_in_file_style(self):
        self.put('log.txt', b'first\r\nsecond')
        answer = await self.call('append_to_file', path=self.rel('log.txt'), line='third')
        self.assertIn('3→third', answer)
        self.assertEqual(self.read('log.txt'), b'first\r\nsecond\r\nthird\r\n')

    async def test_append_does_not_substitute_path(self):
        self.put('log.txt', b'x\n')
        answer = await self.call('append_to_file', path=self.rel('logg.txt'), line='y')
        self.assertIn('log.txt', answer)
        self.assertEqual(self.read('log.txt'), b'x\n')


class SectionTest(ToolsCase):
    def read(self, name):
        with open(os.path.join(self.workspace, self.rel(name)), encoding='utf-8') as handle:
            return handle.read()

    async def test_replace_section_keeps_heading_and_neighbours(self):
        self.put('doc.md', MARKDOWN)
        answer = await self.call('edit_markdown_section', path=self.rel('doc.md'), section='Установка',
                                 text='## 2. Установка\nТолько pip.')
        self.assertIn('Установка', answer)
        text = self.read('doc.md')
        self.assertEqual(text.count('Установка'), 1)
        self.assertIn('## 2. Установка\nТолько pip.\n\n## Использование', text)
        self.assertNotIn('apt install', text)
        self.assertTrue(text.startswith('# Введение\nТекст введения.\n'))

    async def test_append_without_heading_goes_before_subsections(self):
        self.put('doc.md', MARKDOWN)
        await self.call('append_markdown_section', path=self.rel('doc.md'), section='Установка', text='Ещё общее.')
        text = self.read('doc.md')
        self.assertIn('Общее.\nЕщё общее.\n\n### Linux', text)

    async def test_append_with_heading_goes_to_section_end(self):
        self.put('doc.md', MARKDOWN)
        await self.call('append_markdown_section', path=self.rel('doc.md'), section='Установка',
                        text='### macOS\nbrew install')
        text = self.read('doc.md')
        self.assertIn('скачать\n\n### macOS\nbrew install\n\n## Использование', text)

    async def test_missing_section(self):
        self.put('doc.md', MARKDOWN)
        answer = await self.call('edit_markdown_section', path=self.rel('doc.md'), section='Удаление', text='x')
        self.assertIn('Удаление', answer)
        self.assertEqual(self.read('doc.md'), MARKDOWN)


class TreeOpsTest(ToolsCase):
    def exists(self, name):
        return os.path.exists(os.path.join(self.workspace, self.rel(name)))

    async def test_create_directory_with_parents(self):
        self.put('keep', 'k')
        await self.call('create_directory', path=self.rel('a/b/c'))
        self.assertTrue(os.path.isdir(os.path.join(self.workspace, self.rel('a/b/c'))))
        again = await self.call('create_directory', path=self.rel('a/b/c'))
        self.assertNotIn('exists', again)

    async def test_move_refuses_taken_target_and_into_itself(self):
        self.put('src.txt', 'S')
        self.put('dst.txt', 'D')
        busy = await self.call('move_file', source=self.rel('src.txt'), destination=self.rel('dst.txt'))
        self.assertIn('dst.txt', busy)
        await self.call('move_file', source=self.rel('src.txt'), destination=self.rel('moved.txt'))
        self.assertFalse(self.exists('src.txt'))
        self.assertTrue(self.exists('moved.txt'))
        self.put('d/x', 'x')
        inside = await self.call('move_file', source=self.rel('d'), destination=self.rel('d/inner'))
        self.assertIn('inner', inside)
        self.assertTrue(self.exists('d/x'))

    async def test_copy_file_and_tree(self):
        self.put('t/a.txt', 'A' * 100)
        self.put('t/sub/b.bin', bytes(range(256)) * 300)
        answer = await self.call('copy_file', source=self.rel('t'), destination=self.rel('t2'))
        self.assertIn('2', answer)
        with open(os.path.join(self.workspace, self.rel('t2/sub/b.bin')), 'rb') as handle:
            self.assertEqual(handle.read(), bytes(range(256)) * 300)
        busy = await self.call('copy_file', source=self.rel('t/a.txt'), destination=self.rel('t2/a.txt'))
        self.assertIn('a.txt', busy)
        self.put('t/a.txt', 'new')
        await self.call('copy_file', source=self.rel('t/a.txt'), destination=self.rel('t2/a.txt'), overwrite='true')
        with open(os.path.join(self.workspace, self.rel('t2/a.txt')), 'rb') as handle:
            self.assertEqual(handle.read(), b'new')

    async def test_delete_file_and_folders(self):
        self.put('f.txt', 'f')
        await self.call('delete_file', path=self.rel('f.txt'))
        self.assertFalse(self.exists('f.txt'))
        self.put('full/x', 'x')
        refused = await self.call('delete_file', path=self.rel('full'))
        self.assertIn('recursive', refused)
        self.assertTrue(self.exists('full/x'))
        await self.call('delete_file', path=self.rel('full'), recursive='true')
        self.assertFalse(self.exists('full'))

    async def test_module_folder_with_settings_is_protected(self):
        folder = importlib.import_module('modules.files').__path__[0]
        answer = await self.call('delete_file', path=folder, recursive='true')
        self.assertIn('settings.toml', answer)
        self.assertTrue(os.path.exists(os.path.join(folder, 'settings.toml')))


class RestartCheckTest(ToolsCase):
    async def test_delete_and_copy_repeat_after_snapshot_succeed(self):
        snapshot = importlib.import_module('modules.files.snapshot')

        class Activity:
            def __init__(self, name, arguments):
                self.tool_name = name
                self.arguments = arguments

        base = self.workspace + '/' + self.rel()
        self.put('gone.txt', 'g')
        os.remove(os.path.join(self.workspace, self.rel('gone.txt')))
        value, error, _feed = await self.in_tool(snapshot.restore_body(
            Activity('delete_file', (('path', base + '/gone.txt'),))))
        self.assertIsNone(error)
        self.assertIn('gone.txt', value)
        self.put('a.txt', 'same')
        self.put('b.txt', 'same')
        value, error, _feed = await self.in_tool(snapshot.restore_body(
            Activity('copy_file', (('source', base + '/a.txt'), ('destination', base + '/b.txt')))))
        self.assertIsNone(error)
        self.assertIn('1', value)
        self.assertNotIn('taken', value)
