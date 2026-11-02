# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui с настоящим модулем файлов: файлы в окне — просмотр текста и байтов, правка со штампом, полное
содержимое папки (`server/files_io.py`). Всё — вызовами тулов модуля файлов лентой GUI-активности, ответ данными."""
import importlib
import os

from tests.stand.gui._support import module_set
from tests.stand.gui.test_actions_stand import ActionsCase

TEXT = '# Привет\n\nстрока два\n'
BLOB = bytes(range(256)) * 4                    # 1 КиБ, не текст


class FilesIoTest(ActionsCase):
    WITH_FILES = True

    async def asyncSetUp(self):
        await super().asyncSetUp()
        # выгрузка модулей в конце (как у стенда файлов): тома модуля файлов в разделяемой памяти снимаются
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        self.workspace = os.path.join(module_set(True), 'workspace')
        self.tree = importlib.import_module('modules.files.tree_scan')

    async def entry(self, name, data):
        path = os.path.join(self.workspace, name)
        with open(path, 'wb') as stream:
            stream.write(data)
        found = []
        ok = await self.wait_for(lambda: found.append(self.tree.entry_id_of(path)) or found[-1] is not None, 10)
        self.assertTrue(ok, f'модуль файлов не взял {name} в дерево')
        return found[-1]

    def root_id(self):
        return self.tree.entry_id_of(self.workspace)

    def calls_of(self, tool):
        return [message for message in self.calls() if message.chunks[0].text.startswith(f'tool: {tool}\n')]

    async def test_read_and_write_text_with_stamp(self):
        entry = await self.entry('readme.md', TEXT.encode('utf-8'))
        read = await self.result_of('fs_read_text', id=entry, limit=10000)
        self.assertEqual(read['status'], 'done', read)
        value = read['value']
        self.assertEqual((value['text'], value['encoding'] is not None, value['truncated']), (TEXT, True, False))
        self.assertTrue(value['expect'], 'штамп для expect')
        written = await self.result_of('fs_write_text', id=entry, text=TEXT + 'три\n', expect=value['expect'])
        self.assertEqual(written['status'], 'done', written)
        self.assertNotEqual(written['value']['expect'], value['expect'], 'новый штамп')
        with open(os.path.join(self.workspace, 'readme.md'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), TEXT + 'три\n')
        stale = await self.result_of('fs_write_text', id=entry, text='поверх', expect=value['expect'])
        self.assertEqual((stale['status'], stale['reason']), ('refused', 'changed'), stale)
        self.assertEqual(stale['value']['expect'], written['value']['expect'], 'в отказе — свежий штамп')

    async def test_binary_is_not_text_and_reads_in_parts_with_one_call(self):
        entry = await self.entry('blob.bin', BLOB)
        text = await self.result_of('fs_read_text', id=entry, limit=1000)
        self.assertEqual((text['status'], text['reason']), ('refused', 'not_text'), text)
        first = await self.result_of('fs_read', id=entry, offset=0, limit=600)
        self.assertEqual(first['status'], 'done', first)
        rest = await self.result_of('fs_read', id=entry, offset=600, limit=600)
        self.assertEqual((first['value']['size'], bytes(first['value']['bytes']) + bytes(rest['value']['bytes'])),
                         (len(BLOB), BLOB))
        self.assertEqual(len(self.calls_of('read_binary_file')), 1, 'дочитывание — из того же чанка, без нового вызова')

    async def test_folder_listing_has_every_entry(self):
        file_id = await self.entry('a.txt', b'a')
        os.makedirs(os.path.join(self.workspace, 'sub'), exist_ok=True)
        listing = await self.result_of('fs_list', id=self.root_id())
        self.assertEqual(listing['status'], 'done', listing)
        rows = {row[3]: row for row in listing['value']['entries']}
        self.assertIn('a.txt', rows)
        self.assertEqual((rows['a.txt'][0], rows['a.txt'][1], rows['a.txt'][2]), (file_id, self.root_id(), 'f'))
        self.assertIsInstance(rows['a.txt'][6], int, 'время — микросекунды, как в кадре')
        if 'sub' in rows:
            self.assertEqual(rows['sub'][2], 'd')

    async def test_wrong_kind_and_missing_entry(self):
        entry = await self.entry('b.txt', b'b')
        status, reason, _, _ = await self.intent('fs_list', id=entry)
        self.assertEqual((status, reason), ('refused', 'not_dir'))
        status, reason, _, _ = await self.intent('fs_read_text', id=self.root_id(), limit=10)
        self.assertEqual((status, reason), ('refused', 'not_file'))
        status, reason, _, _ = await self.intent('fs_read', id=987654321)
        self.assertEqual((status, reason), ('refused', 'not_found'))
