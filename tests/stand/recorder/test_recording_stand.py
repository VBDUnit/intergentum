# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля записи: загрузка и выгрузка, модель вкладки в кадрах, запись (ТЗ `TZ_module_recorder` §13, п. 1–4)."""
import asyncio
import os
from pathlib import Path
from unittest.mock import patch
import tomllib

from kernel.entities.message import Message
from kernel.snapshots import records as frame_records
from kernel.snapshots.settings import CaptureSettings
from tests.stand.recorder._support import MODULE, RecorderStandCase, as_module


class LoadTest(RecorderStandCase):
    async def test_loads_registers_and_unloads_clean(self):
        with as_module('tester'):
            names = {item.name for item in self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)}
        self.assertTrue({'gui_custom_tab_call', 'gui_world_view_frames', 'gui_world_view_body', 'recorder_seek',
                         'recorder_start_recording', 'recorder_set_breakpoint'} <= names)
        await self.call('recorder_set_breakpoint', {'kind': 'agent_appeared'})
        await self.call('recorder_start_recording')
        await self.kernel.kernel_shutdown_async()
        self.assertFalse(self.notifications(self.kernel, code='modules.registration_auto_removed'))

    async def test_storage_is_in_the_working_folder(self):
        storage = self.module('model').get('storage')
        self.assertEqual(storage, {'ok': True, 'root': self.root_dir, 'reason': None})


class ModelTest(RecorderStandCase):
    def capture(self):
        with as_module('tester'):
            context = self.kernel.snapshots.kernel_create_capture_context_atomic(CaptureSettings())
        self.addCleanup(self.release, context)
        return context

    def release(self, context):
        with as_module('tester'):
            self.kernel.snapshots.kernel_release_capture_context_atomic(context)

    @staticmethod
    def mine(frame):
        found = [record.fields[3] for record in frame.records
                 if record.label == frame_records.LABEL_MODULE_STATE and record.fields[1] == MODULE]
        frame.release()
        return found[0] if found else None

    async def test_model_goes_whole_in_i_and_only_changes_in_p(self):
        context = self.capture()
        first = self.mine(context.capture_frame())
        self.assertIn('paused', first['model'])
        self.assertIsNone(self.mine(context.try_capture_p_frame()), 'без изменений — записи нет')
        await self.tab('pause')
        changed = self.mine(context.try_capture_p_frame())
        self.assertEqual(changed['set'], {'paused': True})
        other = self.capture()
        whole = self.mine(other.capture_frame())
        self.assertTrue(whole['model']['paused'], 'второй контекст — своё: I целиком')
        self.resume()


class RecordingTest(RecorderStandCase):
    async def test_recording_writes_i_then_changes_and_no_empty_frames(self):
        recording = await self.record_some()
        files = self.files(recording)
        self.assertTrue(files[0].endswith('_I.frame'), files)
        self.assertGreaterEqual(len(files), 4, f'I + три изменения: {files}')
        for file in files:
            size = os.path.getsize(os.path.join(self.root_dir, recording, file))
            self.assertGreater(size, 4, f'пустой кадр (4 байта) на диск не пишется: {file}')
        name, stamp = recording.split('_', 1)
        self.assertIn(name, self.module('words').NOUNS)
        self.assertRegex(stamp, r'^\d{8}_\d{6}$')
        numbers = [int(file.split('_')[3]) for file in files]
        self.assertEqual(numbers, sorted(numbers))
        self.assertGreater(numbers[-1] - numbers[0], 3, 'между записанными — номера пустых кадров (пропуски)')
        self.assertIsNone(self.module('model').get('recording'))
        self.assertEqual(self.kernel.snapshots.contexts_count(), 0, 'контекст записи освобождён')

    async def test_binary_body_written_once(self):
        recording = await self.call('recorder_start_recording')
        session = self.state.RECORDING.get()
        with as_module('tester'):
            chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'\x89PNG' + b'x' * 5000,
                                                                           type_hint='image/png')
            self.acts.kernel_add_message_atomic(self.root, Message((chunk,)))
        await self.wait_for(lambda: session.frames >= 2, 5)
        with as_module(MODULE):
            session.context.update_settings(i_frame_interval=1)
        before = session.frames
        self.say('ещё')
        await self.wait_for(lambda: session.frames > before + 1, 5)
        await self.call('recorder_stop_recording')
        bodies = os.listdir(os.path.join(self.root_dir, recording, 'bodies'))
        self.assertEqual(len(bodies), 1, bodies)

    async def test_no_frames_while_paused(self):
        recording = await self.call('recorder_start_recording')
        session = self.state.RECORDING.get()
        await self.tab('pause')
        frames = session.frames
        self.say('на паузе')
        await self.wait_for(lambda: False, 0.5)
        self.assertEqual(session.frames, frames, 'на паузе кадры не снимаются')
        await self.tab('resume')
        self.assertTrue(await self.wait_for(lambda: session.frames > frames, 5), 'после паузы — кадр с изменением')
        await self.call('recorder_stop_recording')
        self.assertTrue(self.files(recording))

    async def test_second_start_refused(self):
        await self.call('recorder_start_recording')
        with self.assertRaises(RuntimeError):
            await self.call('recorder_start_recording')

    async def test_chain_with_gaps_materializes(self):
        recording = await self.record_some()
        storage = self.module('storage')
        _, index = self.state.INDEXES.try_get(recording)
        chain = await storage.chain_bytes(index, index.snapshot())
        self.assertGreater(len(chain), index.count(), 'пустышки на местах пропусков')
        with as_module(MODULE):
            world = await self.kernel.snapshots.kernel_materialize_snapshot_async(chain[0], tuple(chain[1:]))
        self.assertTrue(world.activities)

    async def test_recordings_scanned_on_start(self):
        recording = await self.record_some(('a',))
        listed = await self.call('recorder_list_recordings')
        self.assertEqual([item['id'] for item in listed['items']], [recording])
        self.assertEqual(listed['items'][0]['frames'], len(self.files(recording)))

    async def test_cold_catalog_exposes_first_recording_and_pages_from_memory(self):
        storage = self.module('storage')
        lifecycle = self.module('handlers.lifecycle')
        root = Path(self.root_dir)
        root.mkdir()
        names = [f'test_20261204_{n // 60:04d}{n % 60:02d}' for n in range(213)]
        for name in names:
            folder = root / name
            folder.mkdir()
            (folder / '20261204_120000_000_0_I.frame').touch()
        (root / (names[-1] + '.tar.xz')).touch()
        entered, release = asyncio.Event(), asyncio.Event()
        load = storage.load_index

        async def hold_second(index):
            if index.name == names[-2]:
                entered.set()
                await release.wait()
            await load(index)

        with patch.object(storage, 'load_index', hold_second), as_module(MODULE):
            scan = asyncio.create_task(lifecycle.scan_catalog())
            try:
                await asyncio.wait_for(entered.wait(), 10)
                page = await self.tab('recordings', {'from': 0, 'count': 32})
                self.assertEqual(page['scan']['phase'], 'scanning')
                self.assertEqual([row['id'] for row in page['items']], names[-1:])
                self.assertTrue(page['items'][0]['packed'])
                await self.tab('play_open', {'recording': names[-1]})
            finally:
                release.set()
                await scan
        with patch.object(storage, 'run_act', wraps=storage.run_act) as run, as_module(MODULE):
            rows = []
            for offset in range(0, len(names), 32):
                page = await self.tab('recordings', {'from': offset, 'count': 32})
                self.assertEqual(page['total'], len(names))
                rows.extend(page['items'])
            self.assertEqual([row['id'] for row in rows], names[::-1])
            run.assert_awaited_once_with(storage.LIST_ACT, self.root_dir)


class AutostartTest(RecorderStandCase):
    SETTINGS_TEXT = '[record]\nautostart = true\n'

    async def test_recording_starts_by_itself_once_storage_is_known(self):
        model = self.module('model')
        self.assertTrue(await self.wait_for(lambda: self.state.RECORDING.get() is not None, 5), 'запись не стартовала')
        self.assertTrue(await self.wait_for(lambda: model.get(model.RECORDING) is not None, 5))
        listed = await self.call('recorder_list_recordings')
        self.assertEqual(len(listed['items']), 1)
        self.assertTrue(listed['items'][0]['recording'])


class AutostartOffTest(RecorderStandCase):
    async def test_default_does_not_record(self):
        self.assertIsNone(self.state.RECORDING.get())


class FolderLookTest(RecorderStandCase):
    """Папка записи в дереве файлов — запись: описание `.folder.toml` и значок (арх files §4 «Описание папки»)."""

    def look(self, recording):
        folder = os.path.join(self.root_dir, recording)
        with open(os.path.join(folder, '.folder.toml'), 'rb') as file:
            described = tomllib.load(file)['folder']
        with open(os.path.join(folder, described['icon']), 'rb') as file:
            icon = file.read()
        return described, icon

    async def test_new_recording_is_sealed_with_icon(self):
        self.assertFalse(os.path.exists(self.root_dir))
        recording = await self.record_some(('a',))
        with open(os.path.join(self.root_dir, '.folder.toml'), 'rb') as file:
            self.assertEqual(tomllib.load(file), {'folder': {'exclude_from_file_search': True}})
        described, icon = self.look(recording)
        self.assertEqual(described, {'icon': 'recording.svg', 'sealed': True})
        self.assertIn(b'<svg', icon)
        self.assertLessEqual(len(icon), 64 * 1024, 'значок модуля файлов — до 64 КБ')
        listed = await self.call('recorder_list_recordings')
        self.assertEqual(listed['items'][0]['frames'], len(self.files(recording)), 'описание и значок — не кадры')

    async def test_scan_marks_old_recordings_quietly(self):
        recording = await self.record_some(('a',))
        folder = os.path.join(self.root_dir, recording)
        for name in ('.folder.toml', 'recording.svg'):
            os.remove(os.path.join(folder, name))
        await self.module('storage').scan()
        self.assertEqual(self.look(recording)[0]['sealed'], True)
        with open(os.path.join(folder, 'recording.svg'), 'wb') as file:
            file.write(b'<svg>old</svg>')                       # значок прежней версии модуля
        await self.module('storage').scan()
        self.assertIn(b'<circle', self.look(recording)[1], 'сменившийся значок модуля переписан')
        loud = [n for n in self.notifications(self.kernel) if n.severity in ('WARNING', 'ERROR', 'CRITICAL')]
        self.assertEqual(loud, [], [f'{n.severity} {n.code}' for n in loud])

    async def test_scan_adds_the_root_marker_and_preserves_existing_settings(self):
        os.makedirs(self.root_dir)
        path = os.path.join(self.root_dir, '.folder.toml')
        original = '# Root settings\n[folder]\nicon = "mark.svg"\n\n[other]\nkey = "value"\n'
        with open(path, 'w', encoding='utf-8') as file:
            file.write(original)
        await self.module('storage').scan()
        with open(path, encoding='utf-8') as file:
            self.assertEqual(file.read(), original.replace('\n\n[other]', '\nexclude_from_file_search = true\n\n[other]'))
        custom = original.replace('\n\n[other]', '\nexclude_from_file_search = false\n\n[other]')
        with open(path, 'w', encoding='utf-8') as file:
            file.write(custom)
        await self.module('storage').scan()
        with open(path, encoding='utf-8') as file:
            self.assertEqual(file.read(), custom)
        self.assertEqual(os.listdir(self.root_dir), ['.folder.toml'])


class QuietTest(RecorderStandCase):
    async def test_routine_work_makes_no_warnings(self):
        recording = await self.record_some()
        target = (await self.tab('play_open', {'recording': recording}))['world_view']['position']
        await self.call('gui_world_view_frames', recording, None, target, self.window)
        await self.tab('play_close')
        loud = [n for n in self.notifications(self.kernel) if n.severity in ('WARNING', 'ERROR', 'CRITICAL')]
        self.assertEqual(loud, [], [f'{n.severity} {n.code}' for n in loud])


class PackTest(RecorderStandCase):
    """Упаковка записи в `.tar.xz` рядом с её папкой (решение владельца 02.11)."""

    def tree(self, root):
        out = {}
        for folder, _dirs, files in os.walk(root):
            for name in files:
                path = os.path.join(folder, name)
                with open(path, 'rb') as stream:
                    out[os.path.relpath(path, root)] = stream.read()
        return out

    async def test_archive_unpacks_into_the_same_recording(self):
        import tarfile
        recording = await self.record_some()
        answer = await self.call('recorder_pack_recording', recording)
        archive = os.path.join(self.root_dir, recording + '.tar.xz')
        self.assertEqual(answer, {'archive': archive})
        model = self.module('model')
        self.assertTrue(await self.wait_for(lambda: not (model.get(model.PACKING) or {}) and os.path.exists(archive), 10))
        self.assertFalse(os.path.exists(archive + '.part'), 'временного файла нет')
        target = self.tmp_dir()
        with tarfile.open(archive, 'r:xz') as packed:
            packed.extractall(target, filter='data')
        self.assertEqual(self.tree(os.path.join(target, recording)), self.tree(os.path.join(self.root_dir, recording)))
        listed = await self.call('recorder_list_recordings')
        self.assertTrue(listed['items'][0]['packed'])
        self.assertTrue(self.notifications(self.kernel, code='recorder.recording_packed'))
        loud = [n for n in self.notifications(self.kernel) if n.severity in ('WARNING', 'ERROR', 'CRITICAL')]
        self.assertEqual(loud, [], [f'{n.severity} {n.code}' for n in loud])

    async def test_live_and_unknown_are_refused(self):
        live = await self.call('recorder_start_recording')
        with self.assertRaises(RuntimeError):
            await self.tab('recording_pack', {'recording': live})
        await self.call('recorder_stop_recording')
        with self.assertRaises(ValueError):
            await self.tab('recording_pack', {'recording': 'nope_20200101_000000'})

    async def test_download_describes_the_archive_and_streams_its_bytes(self):
        """Скачивание (решение владельца 03.11; договор gui `tab_downloads.py`): `recording_download` описывает архив,
        `gui_custom_tab_download` отдаёт его окнами — склеенные куски равны файлу; без архива — отказ."""
        recording = await self.record_some()
        with self.assertRaises(RuntimeError):
            await self.tab('recording_download', {'recording': recording})
        await self.call('recorder_pack_recording', recording)
        archive = os.path.join(self.root_dir, recording + '.tar.xz')
        model = self.module('model')
        self.assertTrue(await self.wait_for(lambda: not (model.get(model.PACKING) or {}) and os.path.exists(archive), 10))
        described = await self.tab('recording_download', {'recording': recording})
        with open(archive, 'rb') as stream:
            data = stream.read()
        self.assertEqual(described, {'download': {'ref': recording, 'name': recording + '.tar.xz', 'size': len(data),
                                                  'type': 'application/x-xz'}})
        parts, offset = [], 0
        while True:
            chunk = await self.call('gui_custom_tab_download', 'timeline', recording, offset, 1000, self.window)
            if not chunk:
                break
            parts.append(bytes(chunk))
            offset += len(chunk)
        self.assertEqual(b''.join(parts), data)
        self.assertEqual(await self.call('gui_custom_tab_download', 'timeline', recording, len(data) + 5, 10,
                                         self.window), b'')


class ReaderInArchiveTest(RecorderStandCase):
    """Читалка в архиве (решение владельца 03.11): `reader/` рядом с записью — скрипты, README на двух языках и копия
    читалки 078; распакованный архив читается без системы (`python3 -I`); метки набора совпадают с ядром."""

    async def test_unpacked_archive_reads_without_the_system(self):
        import subprocess
        import sys
        import tarfile
        recording = await self.record_some()
        await self.call('recorder_pack_recording', recording)
        archive = os.path.join(self.root_dir, recording + '.tar.xz')
        model = self.module('model')
        self.assertTrue(await self.wait_for(lambda: not (model.get(model.PACKING) or {}) and os.path.exists(archive), 10))
        target = self.tmp_dir()
        with tarfile.open(archive, 'r:xz') as packed:
            names = packed.getnames()
            packed.extractall(target, filter='data')
        for name in ('reader/README.md', 'reader/README.en.md', 'reader/stats.py', 'reader/world.py',
                     'reader/feed.py', 'reader/serialization078/reader.py'):
            self.assertIn(name, names)
        with open(os.path.join(target, 'reader', 'serialization078', '__init__.py'), encoding='utf-8') as stream:
            self.assertNotIn('kernel.serialization', stream.read())
        result = subprocess.run([sys.executable, '-I', os.path.join(target, 'reader', 'stats.py'),
                                 os.path.join(target, recording)], capture_output=True, text=True, timeout=120,
                                cwd=target)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('frames:', result.stdout)
        timeline, feeds = os.path.join(target, 't.txt'), os.path.join(target, 'f.txt')
        result = subprocess.run([sys.executable, '-I', os.path.join(target, 'reader', 'world.py'),
                                 os.path.join(target, recording), timeline, feeds], capture_output=True, text=True,
                                timeout=120, cwd=target)
        self.assertEqual(result.returncode, 0, result.stderr)
        with open(feeds, encoding='utf-8') as stream:
            self.assertIn('два', stream.read(), 'текст сообщений записи читается')

    def test_kit_labels_match_the_kernel(self):
        import importlib.util
        from kernel.serialization.structural import kinds
        from kernel.snapshots import records
        path = os.path.join(os.path.dirname(self.module('pack').__file__), 'external_environment', 'trace_kit',
                            'labels.py')
        spec = importlib.util.spec_from_file_location('trace_kit_labels', path)
        labels = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(labels)
        for name in dir(records):
            if name.startswith('LABEL_') and not hasattr(kinds, name):     # свои метки кадра; сущности — ниже
                self.assertEqual(getattr(labels, name[6:]), getattr(records, name), name)
        for kit_name, kernel_name in (('META', 'LABEL_META'), ('TEXT_CHUNK', 'LABEL_TEXT_CHUNK'),
                                      ('MESSAGE', 'LABEL_MESSAGE'), ('BINARY_REF', 'LABEL_BINARY_CHUNK_BODY_REF'),
                                      ('BINARY_INLINE', 'LABEL_BINARY_CHUNK_INLINE'),
                                      ('BINARY_FILE', 'LABEL_BINARY_CHUNK_FILE'), ('BODY', 'LABEL_BODY')):
            self.assertEqual(getattr(labels, kit_name), getattr(kinds, kernel_name), kit_name)


class RecordingBadgeTest(RecorderStandCase):
    """Кнопка вкладки мигает, пока идёт запись (решение владельца 03.11; `badge.js`, навык `custom_tabs.md` §4в):
    признак — ключ `recording` модели вкладки; `badge.js` по нему чередует «красный фон, белый значок» и обычный вид
    каждые 500 мс, во время показа записи и без записи — кнопка как в tab.toml."""

    async def test_recording_key_follows_recording(self):
        model = self.module('model')
        self.assertIsNone(model.get(model.RECORDING))
        await self.call('recorder_start_recording')
        self.assertIsNotNone(model.get(model.RECORDING))
        await self.call('recorder_stop_recording')
        self.assertIsNone(model.get(model.RECORDING))

    def test_badge_blinks_by_recording_key(self):
        import json
        import os
        from tests._support.world import ROOT, run_process, which
        node = which('node')
        if node is None:
            self.skipTest('node не найден в PATH — badge.js не исполнялся')
        path = os.path.join(ROOT, 'modules', 'recorder', '.gui', 'custom_tabs', 'timeline', 'badge.js')
        script = (f"import {{ icon }} from {json.dumps('file://' + path)};\n"
                  "const rec = { i: { v: 1, model: { recording: null } }, p: [{ v: 2, set: { recording: { name: 'x' } } }] };\n"
                  "const idle = { i: { v: 1, model: { recording: { name: 'x' } } }, p: [{ v: 2, set: { recording: null } }] };\n"
                  "console.log(JSON.stringify([icon(rec, null, 1000), icon(rec, null, 1700), icon(rec, null, 1499),\n"
                  "  icon(rec, { module: 'recorder' }, 1000), icon(idle, null, 1000), icon(null, null, 1000)]));\n")
        done = run_process([node, '--input-type=module', '-e', script], cwd=ROOT, capture_output=True, text=True,
                           encoding='utf-8', timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        on, off, edge, viewing, idle, empty = json.loads(done.stdout)
        self.assertEqual((on['background'], on['ink'], on['again_ms']), ('#ff3b30', '#ffffff', 500))
        self.assertNotIn('background', off)
        self.assertEqual(off['again_ms'], 300)
        self.assertEqual(edge['again_ms'], 1)
        self.assertIsNone(viewing)
        self.assertIsNone(idle)
        self.assertIsNone(empty)
