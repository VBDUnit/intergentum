# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд бинарных тулов (арх §7): файл → вложение и обратно окнами, правка диапазона, поиск сигнатуры с маской и
направлением, проверка заполненности; отказы текстом.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os

from kernel.entities.chunks import BinaryChunk
from tests._support.frames import as_module
from tests.stand.files.test_tools_reading import ToolsCase

DATA = bytes(range(256)) * 40          # больше окна стенда? окно — `[feed_io].window_bytes`; данные — 10 КБ


class BinaryTest(ToolsCase):
    def chunk(self, data):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, extension='bin')

    def read(self, name):
        with open(os.path.join(self.workspace, self.rel(name)), 'rb') as handle:
            return handle.read()

    async def call_feed(self, name, **arguments):
        """Вызов → финальное сообщение целиком (чанки ответа)."""
        feeds = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, 'before_kernel_delete_activity_atomic', grab, module=f'grab-b-{name}')
        launched.append(self.launch(self.kernel, self.root, name, tuple(arguments.items())))
        await self.wait_gone(self.kernel, launched[0])
        return feeds['feed'][-1]

    async def test_read_binary_file_to_chunk(self):
        self.put('pic.png', DATA)
        message = await self.call_feed('read_binary_file', path=self.rel('pic.png'))
        chunks = [chunk for chunk in message.chunks if isinstance(chunk, BinaryChunk)]
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].visible_name, 'pic.png')
        self.assertEqual(bytes(await chunks[0].read_async(0, chunks[0].size)), DATA)
        self.put('makefile', b'all:\n')
        bare = await self.call_feed('read_binary_file', path=self.rel('makefile'))
        self.assertEqual([chunk.visible_name for chunk in bare.chunks if isinstance(chunk, BinaryChunk)],
                         ['makefile.__missing_extension__'])

    async def test_cyrillic_name_becomes_the_attachment_name(self):
        """Имя файла — хвост имени вложения (арх 005), какие бы знаки ни дала его запись: «Вена_последние_новости»
        в записи содержит «-», и прежде ядро такой хвост отвергало, а модуль отвечал «Invalid argument»."""
        for name in ('Вена_последние_новости.docx', 'возможности_системы.docx', 'отчёт за март.csv'):
            with self.subTest(name=name):
                self.put(name, DATA)
                message = await self.call_feed('read_binary_file', path=self.rel(name))
                chunks = [chunk for chunk in message.chunks if isinstance(chunk, BinaryChunk)]
                self.assertEqual([chunk.visible_name for chunk in chunks], [name])

    async def test_write_create_append(self):
        await self.call('write_binary_file', path=self.rel('w.bin'), content=(self.chunk(DATA),))
        self.assertEqual(self.read('w.bin'), DATA)
        refused = await self.call('create_binary_file', path=self.rel('w.bin'), content=(self.chunk(b'x'),))
        self.assertIn('w.bin', refused)
        await self.call('create_binary_file', path=self.rel('c.bin'), content=(self.chunk(DATA),))
        self.assertEqual(self.read('c.bin'), DATA)
        await self.call('append_binary_file', path=self.rel('c.bin'), content=(self.chunk(b'END'),))
        self.assertEqual(self.read('c.bin'), DATA + b'END')
        two = await self.call('write_binary_file', path=self.rel('w.bin'),
                              content=(self.chunk(b'a'), self.chunk(b'b')))
        self.assertIn('2', two)

    async def test_write_binary_creates_folders_and_answers_text(self):
        answer = await self.call('write_binary_file', path=self.rel('out/deep/w.bin'), content=(self.chunk(DATA),))
        self.assertEqual(self.read('out/deep/w.bin'), DATA)
        self.assertIn('out/deep', answer)
        self.assertIn(str(len(DATA)), answer)
        again = await self.call('write_binary_file', path=self.rel('out/deep/w.bin'), content=(self.chunk(b'xy'),))
        self.assertIn('w.bin', again)
        self.assertIn('2', again)

    async def test_edit_in_place_and_resize(self):
        self.put('e.bin', b'0123456789')
        await self.call('edit_binary_file', path=self.rel('e.bin'), offset='2', content=(self.chunk(b'AB'),))
        self.assertEqual(self.read('e.bin'), b'01AB456789')
        await self.call('edit_binary_file', path=self.rel('e.bin'), offset='2', length='2',
                        content=(self.chunk(b'xyz'),))
        self.assertEqual(self.read('e.bin'), b'01xyz456789')
        past = await self.call('edit_binary_file', path=self.rel('e.bin'), offset='20', content=(self.chunk(b'q'),))
        self.assertIn('20', past)

    async def test_search_signature(self):
        self.put('s.bin', b'\x00PNG\x00\x00PNG\x00PXG')
        first = await self.call('search_binary_file', path=self.rel('s.bin'), signature='504e47')
        self.assertIn(': 1 (0x1)', first.replace('occurrences', '').replace('вхождений', ''))
        both = await self.call('search_binary_file', path=self.rel('s.bin'), signature='504e47', max_hits='5')
        self.assertIn('6 (0x6)', both)
        last = await self.call('search_binary_file', path=self.rel('s.bin'), signature='504e47', direction='backward')
        self.assertIn('6 (0x6)', last)
        self.assertNotIn('1 (0x1)', last)
        masked = await self.call('search_binary_file', path=self.rel('s.bin'), signature='504e47', mask='1',
                                 max_hits='5')
        self.assertIn('10 (0xa)', masked)
        bad = await self.call('search_binary_file', path=self.rel('s.bin'), signature='zz')
        self.assertIn('zz', bad)

    async def test_check_filled(self):
        self.put('z.bin', bytes(5000))
        yes = await self.call('check_binary_filled', path=self.rel('z.bin'))
        self.assertIn('5000', yes)
        self.put('z.bin', bytes(4999) + b'\x01')
        no = await self.call('check_binary_filled', path=self.rel('z.bin'))
        self.assertNotEqual(yes.split(' — ')[0], no.split(' — ')[0])
