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

    async def test_files_menu_has_no_seal_actions(self):
        groups = (await self.done('files_menu_groups'))['groups']
        items = {item.get('id') for group in groups if group['module'] == 'files' for item in group['items']}
        self.assertTrue(items.isdisjoint({'seal', 'unseal'}), items)

    async def test_read_and_write_text_with_stamp(self):
        entry = await self.entry('readme.md', TEXT.encode('utf-8'))
        path = os.path.join(self.workspace, 'readme.md')
        mtime = 1_796_217_946_501_653
        os.utime(path, ns=(mtime * 1000, mtime * 1000))
        listing = await self.result_of('fs_list', id=self.root_id())
        self.assertEqual(listing['status'], 'done', listing)
        row = next(row for row in listing['value']['entries'] if row[0] == entry)
        self.assertEqual(row[6], mtime)
        read = await self.result_of('fs_read_text', id=entry, limit=10000)
        self.assertEqual(read['status'], 'done', read)
        value = read['value']
        self.assertEqual((value['text'], value['encoding'] is not None, value['truncated']), (TEXT, True, False))
        self.assertEqual(value['mtime'], mtime)
        self.assertTrue(value['expect'], 'штамп для expect')
        written = await self.result_of('fs_write_text', id=entry, text=TEXT + 'три\n', expect=value['expect'])
        self.assertEqual(written['status'], 'done', written)
        self.assertNotEqual(written['value']['expect'], value['expect'], 'новый штамп')
        self.assertEqual(written['value']['mtime'], int(written['value']['expect'].split(':', 1)[0]))
        with open(path, encoding='utf-8') as stream:
            self.assertEqual(stream.read(), TEXT + 'три\n')
        stale = await self.result_of('fs_write_text', id=entry, text='поверх', expect=value['expect'])
        self.assertEqual((stale['status'], stale['reason']), ('refused', 'changed'), stale)
        self.assertEqual(stale['value'], written['value'], 'в отказе — свежий штамп и время')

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

    async def test_uploaded_utf8_text_keeps_cp1251_and_crlf(self):
        entry = await self.entry('legacy.txt', 'старый текст в windows-1251\r\n'.encode('cp1251'))
        read = await self.result_of('fs_read_text', id=entry)
        references = []
        for new_text in ('новый\nтекст\n', 'другая\nверсия\n'):
            raw = new_text.encode('utf-8')
            upload = (await self.done('upload_start', name='edit.txt', hint='text/plain', size=len(raw)))['upload']
            await self.done('upload_part', upload=upload, offset=0, bytes=raw)
            written = await self.result_of('fs_write_text', id=entry, upload=upload, expect=read['value']['expect'])
            self.assertEqual(written['status'], 'done', written)
            with open(os.path.join(self.workspace, 'legacy.txt'), 'rb') as stream:
                self.assertEqual(stream.read(), new_text.replace('\n', '\r\n').encode('cp1251'))
            call = self.calls_of('write_file')[-1]
            text, uploaded = call.chunks
            self.assertIn('mode: text', text.text)
            self.assertIn('content: ' + uploaded.attachment_reference, text.text)
            references.append(uploaded.attachment_reference)
            read = await self.result_of('fs_read_text', id=entry)
        self.assertNotEqual(references[0], references[1])

    async def open_view(self, entry):
        opened = await self.result_of('view_file_open', id=entry)
        self.assertEqual(opened['status'], 'done', opened)
        return opened['value']

    async def viewer_call(self, source, op, args=None, session=None):
        from kernel.serialization import kernel_serialize_non_atomic
        from kernel.serialization.record import Record
        from tests.stand.gui._support import PROBE
        from tests.stand.gui.test_viewers_stand import VIEWER_CALL
        body = kernel_serialize_non_atomic((Record(VIEWER_CALL, (1, 7, source, op, args or {})),))
        return await self.request('POST', f'/api/viewer/{PROBE}.probe_view/call',
                                  {'X-Token': self.token, 'X-Session': session or self.hello_of(self.stream)['session']},
                                  body)

    async def test_file_source_for_viewers(self):
        """Просмотрщик открывает и файл (владелец 03.11): `view_file_open` даёт знак источника, труба отдаёт по нему
        сведения и байты; чужой сессии — нет; закрыли — нет."""
        from kernel.serialization import kernel_deserialize_non_atomic
        entry = await self.entry('blob.bin', BLOB)
        value = await self.open_view(entry)
        source = value['source']
        self.assertTrue(source.startswith('file_'), value)
        self.assertEqual((value['size'], value['viewer']), (len(BLOB), None), 'у двоичного без типа просмотрщика нет')
        info = await self.viewer_call(source, 'gui.info')
        self.assertEqual(info.status, 200, info.body)
        self.assertEqual(kernel_deserialize_non_atomic(info.body)[0][0].fields[2]['size'], len(BLOB))
        window = await self.viewer_call(source, 'gui.body', {'offset': 10, 'size': 5})
        self.assertEqual((window.status, window.body), (200, BLOB[10:15]))
        other = await self.open_stream()
        stranger = await self.viewer_call(source, 'gui.body', session=self.hello_of(other)['session'])
        self.assertEqual(stranger.status, 404, 'знак — только своей сессии')
        status, _, _, _ = await self.intent('view_file_close', source=source)
        self.assertEqual(status, 'done')
        self.assertEqual((await self.viewer_call(source, 'gui.info')).status, 404, 'закрыли — источника нет')
        self.assertEqual((await self.intent('view_file_open', id=self.root_id()))[:2], ('refused', 'not_file'))

    async def test_open_files_are_limited_and_swept(self):
        self.state.SETTINGS.viewer.open_files_max = 2
        entries = [await self.entry(f'f{i}.bin', BLOB) for i in range(3)]
        sources = [(await self.open_view(e))['source'] for e in entries]
        self.assertEqual((await self.viewer_call(sources[0], 'gui.info')).status, 404, 'сверх потолка — давний отпущен')
        self.assertEqual((await self.viewer_call(sources[2], 'gui.info')).status, 200)
        sessions = self.broadcaster.sessions
        for key, _ in sessions.snapshot():
            sessions.try_remove(key)                           # окно ушло
        self.server.view_sources.sweep()
        self.assertEqual(self.server.view_sources._files.size(), 0, 'знаки ушедших сессий подметены')

    async def test_folder_listing_has_every_entry(self):
        file_id = await self.entry('a.txt', b'a')
        os.makedirs(os.path.join(self.workspace, 'sub'), exist_ok=True)
        for index in range(130):
            with open(os.path.join(self.workspace, f'many-{index:03}.txt'), 'wb') as stream:
                stream.write(b'x')
        listing = await self.result_of('fs_list', id=self.root_id())
        self.assertEqual(listing['status'], 'done', listing)
        call = self.kernel.kernel_load_yaml_non_atomic(self.calls_of('list_dir')[-1].chunks[0].text)
        self.assertEqual(str(call.get('max_depth')), '1', 'GUI явно запрашивает только один уровень')
        rows = {row[3]: row for row in listing['value']['entries']}
        self.assertIn('a.txt', rows)
        self.assertTrue(all(f'many-{index:03}.txt' in rows for index in range(130)),
                        'GUI явно запрашивает полный список, лимит агента 128 его не обрезает')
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

    def test_listing_row_without_tree_number_is_kept(self):
        """Строка листинга, которую модель дерева модуля файлов ещё не знает, не выбрасывается: номер — `None`, окно
        покажет её «призраком» (письмо сессии модуля файлов 04.11)."""
        row_tuple = importlib.import_module('modules.gui.server.files_io').row_tuple
        self.assertEqual(row_tuple({'name': 'new.svg', 'kind': 'f', 'size': 9}, 7)[:5], [None, 7, 'f', 'new.svg', 9])
        self.assertEqual(row_tuple({'id': 12, 'name': 'a.txt', 'kind': 'f', 'size': 1}, 7)[:4], [12, 7, 'f', 'a.txt'])
