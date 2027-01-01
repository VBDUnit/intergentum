# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Вернуться сюда» через настоящий HTTP, когда launch_gui — корень главной комнаты."""
import asyncio
import importlib
import io
import subprocess
import sys
import tomllib
import zipfile
from contextlib import AsyncExitStack
from pathlib import Path
from unittest.mock import patch

from kernel.acts import ASYNC_ACT_RUN_AFTER, ASYNC_ACT_RUN_BEFORE
from kernel.entities.activity import ToolLaunchParams
from kernel.entities.message import Message
from kernel.launch_config import LaunchConfiguration
from kernel.serialization import kernel_deserialize_non_atomic
from tests._support.module_packages import load_modules
from tests._support.waiting import DEADLINE, within
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase, as_module
from tests.stand.gui._support import CLOCK_PERIOD_MS, GuiStandCase, module_set
from tests.stand.gui.probe_input import probe
from tests.stand.gui.test_commands_stand import REPLY, command
from tests.stand.gui.test_stream_stand import NOTICE, records
from tests.stand.net._support import Client, free_port


class RecorderHttpTest(SnapshotsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_snapshot_kernel(kernel_clock_period_ms=CLOCK_PERIOD_MS,
                                                launch=LaunchConfiguration(settings_dir=self.tmp_dir('settings-')))
        table = {**GuiStandCase.TABLE, 'recorder': {'critical': True}, 'archives': {'critical': True}}
        load_modules(self.kernel, module_set(with_files=True, recorder_http=True), table)
        self.gui = importlib.import_module('modules.gui.state')
        self.recorder = importlib.import_module('modules.recorder.state')
        model = importlib.import_module('modules.recorder.model')
        self.assertTrue(await self.wait_for(lambda: self.gui.SCANNED.is_set() and model.get(model.STORAGE) is not None))
        self.port = free_port()
        with as_module('tester'):
            self.room_id = self.kernel.activities.kernel_create_tool_room_atomic(
                None, ToolLaunchParams('launch_gui', (('port', str(self.port)), ('open_browser', 'false'))), 'local')
            self.root = self.kernel.activities.kernel_get_activity_info_atomic(self.room_id).root_activity_id
            self.assertEqual(self.kernel.activities.kernel_get_main_room_atomic(), self.room_id)
        self.assertTrue(await self.wait_for(lambda: self.gui.PORTS.contains(self.port)))
        self.token = self.gui.PORTS.try_get(self.port)[1].config.auto_token

    async def request(self, path, *, payload=None, session=None):
        client = await Client.connect(self.port)
        self.addCleanup(client.close)
        method = 'GET' if payload is None else 'POST'
        head = f'{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Token: {self.token}\r\n'
        if session is not None:
            head += f'X-Session: {session}\r\n'
        if payload is not None:
            head += f'Content-Length: {len(payload)}\r\nContent-Type: application/octet-stream\r\n'
        await client.send((head + '\r\n').encode() + (payload or b''))
        return client

    async def stream(self, old_session=None):
        path = '/api/stream' if old_session is None else f'/api/stream?session={old_session}&from=0'
        client = await self.request(path)
        status, headers = await client.head()
        self.assertEqual((status, headers['transfer-encoding']), (200, 'chunked'))
        size = int((await within(client.reader.readline())).strip(), 16)
        block = await within(client.reader.readexactly(size + 2))
        hello, = records(block[:-2], NOTICE)
        self.assertEqual(hello.fields[2], 'hello')
        return client, hello.fields[3]['session']

    async def post(self, session, name, **args):
        client = await self.request('/api/command', payload=command(1, name, args), session=session)
        try:
            status, _, body = await client.response()
        finally:
            client.close()
        self.assertEqual(status, 200)
        record, = kernel_deserialize_non_atomic(body)[0]
        self.assertEqual(record.label, REPLY)
        return record.fields[2:]

    async def done(self, session, name, **args):
        status, reason, description, value = await self.post(session, name, **args)
        self.assertEqual(status, 'done', (reason, description))
        return value

    async def timeline(self, session, op, args=None, **kwargs):
        return (await self.done(session, 'custom_tab_call', module='recorder', tab='timeline', op=op,
                                args=args, **kwargs))['value']

    async def instant_result(self, session, job):
        async with asyncio.timeout(DEADLINE):
            while True:
                status = await self.timeline(session, 'instant_status', job)
                if status['phase'] != 'preparing':
                    return status

    async def download_instant(self, session, job):
        self.assertEqual(await self.instant_result(session, job), {'phase': 'ready'})
        storage = importlib.import_module('modules.recorder.storage')
        with as_module('recorder'):
            root, _ = storage.root()
        staging = Path(root) / 'snapshots'
        archive, = staging.glob('*/*.zip')
        self.assertTrue(archive.is_file())
        url = (await self.done(session, 'custom_tab_download', module='recorder', tab='timeline',
                               op='instant_download', args=job))['url']
        self.assertEqual(await self.timeline(session, 'instant_current'), {**job, 'phase': 'issued'})
        client = await self.request(url)
        try:
            status, headers, data = await client.response()
        finally:
            client.close()
        self.assertEqual((status, headers['content-type']), (200, 'application/zip'))
        self.assertTrue(await self.wait_for(lambda: not self.recorder.INSTANT_JOBS.size()))
        self.assertIsNone(await self.timeline(session, 'instant_current'))
        self.assertEqual(list(staging.iterdir()), [])
        return zipfile.ZipFile(io.BytesIO(data))

    def add_body(self, data):
        with as_module('tester'):
            chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data)
            self.kernel.activities.kernel_add_message_atomic(self.root, Message((chunk,)))

    def check_snapshot_reader(self, archive, frames, message):
        target = Path(self.tmp_dir('instant-reader-'))
        archive.extractall(target)
        reader = target / 'reader'
        for name in ('README.md', 'README.en.md', 'stats.py', 'world.py', 'feed.py',
                     'frames.py', 'labels.py', 'serialization078/reader.py'):
            self.assertTrue((reader / name).is_file(), name)
        snapshot = target / Path(frames[0]).parts[0]

        def run_reader(name, *args):
            result = subprocess.run([sys.executable, '-I', '-X', 'utf8', reader / name, snapshot, *args], cwd=target,
                                    capture_output=True, encoding='utf-8', timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        self.assertIn(f'frames: {len(frames)} (', run_reader('stats.py'))
        timeline, feeds = target / 'timeline.txt', target / 'feeds.txt'
        run_reader('world.py', timeline, feeds)
        self.assertIn(message, feeds.read_text(encoding='utf-8'))
        self.assertIn(message, run_reader('feed.py', str(self.root)))

    async def test_foreign_input_outside_world_recordings(self):
        """Настоящие акты и запись. Только вымышленный источник на свободном порту стенда.

        Проверяется набор модулей стенда. При подписке на «после» результат акта виден до фильтра потребителя.
        Не устанавливать такую подписку для проверки.
        """
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)
        stream, session = await self.stream()
        await self.timeline(session, 'record_start')
        recording = self.recorder.RECORDING.get()
        control = 'visible-world-marker'
        markers = ('foreign-device-marker', 'foreign-text-marker', 'foreign-binary-marker', 'foreign-end-marker',
                   'foreign-greeting-marker')

        async def act(name, *args):
            with as_module('tester'):
                return (await self.kernel.acts.kernel_get_act_atomic('net.' + name).run_async(*args)).value

        with as_module('tester'):
            for event in (ASYNC_ACT_RUN_BEFORE, ASYNC_ACT_RUN_AFTER):
                self.assertFalse(self.kernel.events.kernel_get_subscriptions_atomic(event))
        async with asyncio.timeout(DEADLINE), AsyncExitStack() as stack:
            port = free_port()
            listener = await act('http_server.listen', port, '127.0.0.1')
            stack.push_async_callback(act, 'http_server.close', listener)
            incoming = await act('http_server.accept.begin', listener)
            stack.push_async_callback(act, 'http_server.accept.finish', incoming)

            async def offer(greeting=False):
                request = await act('http_server.accept.next', incoming)
                peer = await act('http_server.upgrade_ws', request['session'])
                try:
                    if greeting:
                        await act('ws.send', peer, '{"type":"server.info.notify.M2A","version":"4.7.9",'
                                  '"protocol_version":"1.0.5","systemId":"' + markers[4] + '"}')
                        replies = await act('ws.recv.begin', peer)
                        try:
                            self.assertTrue((await act('ws.recv.next', replies))['done'])
                        finally:
                            await act('ws.recv.finish', replies)
                        return
                    await act('ws.send', peer, '{"device":"' + markers[0] + '","text":"' + markers[1] + '"}')
                    await act('ws.send', peer, b'{' + markers[2].encode(), 'binary')
                finally:
                    await act('ws.close', peer, 4000, markers[3])

            async with asyncio.TaskGroup() as group:
                group.create_task(offer())
                ws = await act('ws.connect', f'ws://127.0.0.1:{port}/', None, DEADLINE, '')
                stack.push_async_callback(act, 'ws.close', ws)
            receiver = await act('ws.recv.begin', ws)
            stack.push_async_callback(act, 'ws.recv.finish', receiver)
            message = await act('ws.recv.next', receiver)
            for marker in markers[:2]:
                self.assertIn(marker, message['data'])
            self.assertIn(markers[2].encode(), (await act('ws.recv.next', receiver))['data'])
            self.assertEqual((await act('ws.recv.next', receiver))['reason'], markers[3])

            # На том же слушателе и при той же записи специальный акт возвращает лишь версии.
            module = importlib.import_module('modules.gui.acts.input_probe')
            with patch.object(module, 'ADDRESS', ('127.0.0.1', port)):
                async with asyncio.TaskGroup() as group:
                    group.create_task(offer(greeting=True))
                    answer = await probe(self.kernel)
            self.assertEqual(answer, {'status': 'greeting', 'version': '4.7.9', 'protocol_version': '1.0.5'})

            # Контрольная строка мира должна попасть в оба носителя при ещё живых талонах.
            count = recording.frames
            self.add(self.kernel, self.root, control)
            self.assertTrue(await self.wait_for(lambda: recording.frames > count))
            job = await self.timeline(session, 'instant_start', world_view_live=True)
            with await self.download_instant(session, job) as archive:
                self.check_input_markers((archive.read(name) for name in archive.namelist()), control, markers)

        await self.timeline(session, 'record_stop')
        files = Path(recording.index.path).rglob('*')
        self.check_input_markers((path.read_bytes() for path in files if path.is_file()), control, markers)
        stream.close()
        notifications = repr(self.notifications(self.kernel))
        for marker in markers:
            self.assertNotIn(marker, notifications)
        # У стенда есть заведомо неверные вклады gui_probe. Медленный кадр под нагрузкой допустим.
        self.assert_no_warnings(self.kernel, GuiStandCase.EXPECTED + ('snapshots.slow_module_state',))

    def check_input_markers(self, blocks, control, markers):
        found = False
        for block in blocks:
            found |= control.encode() in block
            for marker in markers:
                self.assertFalse(marker.encode() in block, 'посторонний ввод в записи')
        self.assertTrue(found, 'контрольная строка мира отсутствует в записи')

    async def test_instant_live_while_paused_and_recording(self):
        _, session = await self.stream()
        with patch('kernel.kernel.__version__', 'stand-live'):
            await self.timeline(session, 'record_start')
        recording = self.recorder.RECORDING.get()
        with as_module('tester'):
            self.kernel.globals.kernel_pause_world_atomic()
        self.recorder.SETTINGS.pack.compress_instant = False
        binary = b'example' * (1 << 17)
        self.add(self.kernel, self.root, 'live instant snapshot')
        self.add_body(binary)
        with patch('kernel.kernel.__version__', 'stand-snapshot'):
            job = await self.timeline(session, 'instant_start', world_view_live=True)
        for event in ('closed', 'opened', 'shown'):
            await self.done(session, 'custom_tab_event', module='recorder', tab='timeline', event=event)
        _, other = await self.stream()
        self.assertIsNone(await self.timeline(other, 'instant_current'))
        self.assertEqual(await self.timeline(session, 'instant_start', world_view_live=True), {**job, 'existing': True})
        await self.instant_result(session, job)
        self.assertEqual(await self.timeline(session, 'instant_current'), {**job, 'phase': 'ready'})
        with await self.download_instant(session, job) as archive:
            metadata, = [name for name in archive.namelist() if name.endswith('/trace.toml')]
            self.assertEqual(tomllib.loads(archive.read(metadata).decode()),
                             {'source_system_version': 'stand-snapshot', 'snapshot_system_version': 'stand-snapshot'})
            self.assertTrue(all(item.compress_type == zipfile.ZIP_STORED for item in archive.infolist()))
            frame, = [n for n in archive.namelist() if n.endswith('_I.frame')]
            body, = [n for n in archive.namelist() if n.endswith('.body')]
            self.assertEqual(archive.read(body), binary)
            self.check_snapshot_reader(archive, [frame], 'live instant snapshot')
            world = await self.materialize(self.kernel, archive.read(frame),
                                           bodies={Path(body).stem: archive.read(body)})
            self.assertIn(self.root, [a.identifier for a in world.activities])
        self.assertIs(self.recorder.RECORDING.get(), recording)
        with as_module('tester'):
            self.assertTrue(self.kernel.globals.kernel_is_world_paused_atomic())

    async def test_instant_history_uses_confirmed_target_and_its_bodies(self):
        _, session = await self.stream()
        with patch('kernel.kernel.__version__', 'stand-origin'):
            name = (await self.timeline(session, 'record_start'))['recording']
        recording = self.recorder.RECORDING.get()
        self.add(self.kernel, self.root, 'historical instant snapshot')
        self.add_body(b'body before target')
        self.assertTrue(await self.wait_for(lambda: recording.frames > 1))
        position = recording.index.count() - 1
        self.add_body(b'future body')
        await self.timeline(session, 'record_stop')
        self.assertGreater(recording.index.count() - 1, position)
        await self.timeline(session, 'play_open', {'recording': name, 'position': position}, world_view_intent=1)
        invalid = await self.post(session, 'custom_tab_call', module='recorder', tab='timeline',
                                  op='instant_start', world_view_live=True)
        self.assertEqual(invalid[:2], ('refused', 'stale_world_view'))
        batch = await self.done(session, 'world_view_frames', fresh=True)
        proof = {'revision': batch['revision'], 'intent': 1}
        await self.done(session, 'world_view_shown', **proof)
        with patch('kernel.kernel.__version__', 'stand-export'):
            job = await self.timeline(session, 'instant_start', world_view_shown=proof)
        await self.timeline(session, 'play_seek', {'position': 0}, world_view_intent=2)
        with await self.download_instant(session, job) as archive:
            metadata, = [name for name in archive.namelist() if name.endswith('/trace.toml')]
            self.assertEqual(tomllib.loads(archive.read(metadata).decode()),
                             {'source_system_version': 'stand-origin', 'snapshot_system_version': 'stand-export'})
            self.assertTrue(all(item.compress_type == zipfile.ZIP_DEFLATED for item in archive.infolist()))
            frames = [n for n in archive.namelist() if n.endswith('.frame')]
            self.assertEqual([Path(n).name for n in frames], [e.name for e in recording.index.snapshot()[:position + 1]])
            body, = [n for n in archive.namelist() if n.endswith('.body')]
            self.assertEqual(archive.read(body), b'body before target')
            self.check_snapshot_reader(archive, frames, 'historical instant snapshot')
            exported = Path(frames[0]).parts[0]
            archive.extractall(Path(recording.index.path).parent,
                               members=[name for name in archive.namelist() if name.startswith(exported + '/')])
        storage = importlib.import_module('modules.recorder.storage')
        with as_module('recorder'):
            await storage.scan()
        opened = await self.timeline(session, 'play_open', {'recording': exported}, world_view_intent=3)
        self.assertEqual(opened['frame']['position'], position)
        batch = await self.done(session, 'world_view_frames', fresh=True)
        proof = {'revision': batch['revision'], 'intent': 3}
        await self.done(session, 'world_view_shown', **proof)
        try:
            await self.timeline(session, 'play_return_here', world_view_shown=proof)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        self.assertTrue(await self.wait_for(lambda: self.notifications(self.kernel, code='recorder.seek_performed')))
        with as_module('tester'):
            feed = self.kernel.activities.kernel_get_feed_messages_non_atomic(self.root)
            bodies = [chunk for message in feed for chunk in message.chunks_non_atomic() if hasattr(chunk, 'read_async')]
            self.assertEqual([await chunk.read_async(0, chunk.size) for chunk in bodies], [b'body before target'])

    async def test_realtime_restart_and_override_through_gui(self):
        _, session = await self.stream()
        name = (await self.timeline(session, 'record_start'))['recording']
        recording = self.recorder.RECORDING.get()
        for i in range(4):
            count = recording.frames
            self.add(self.kernel, self.root, f'tick {i}')
            self.assertTrue(await self.wait_for(lambda: recording.frames > count))
        await self.timeline(session, 'record_stop')
        last = recording.index.count() - 1
        await self.timeline(session, 'play_open', {'recording': name, 'position': last}, world_view_intent=1)

        async def confirm(intent):
            while True:
                batch = await self.done(session, 'world_view_frames')
                if not batch['more']:
                    break
            proof = {'intent': intent, 'revision': batch['revision']}
            await self.done(session, 'world_view_shown', **proof)
            return dict(world_view_shown=proof, world_view_intent=intent)

        denied = await self.post(session, 'custom_tab_call', module='recorder', tab='timeline', op='pause')
        self.assertNotEqual(denied[0], 'done')
        opened = await self.timeline(session, 'play_start', **await confirm(1))
        self.assertEqual(opened['frame']['position'], 0)
        proof = await confirm(1)
        token = {'run': opened['run']}
        playback = importlib.import_module('modules.recorder.playback')
        with patch.object(playback, '_clock', side_effect=[1000, 1100]):
            wait = await self.timeline(session, 'play_tick', token, **proof)
            self.assertGreater(wait['wait_ms'], 0)
            late = await self.timeline(session, 'play_tick', token, **proof)
        self.assertEqual(late['frame']['position'], last)
        self.assertEqual(await self.timeline(session, 'play_tick', token, **await confirm(1)), {'ended': True})
        await self.timeline(session, 'play_seek', {'position': 1}, world_view_intent=2)
        stale = await self.post(session, 'custom_tab_call', module='recorder', tab='timeline', op='play_tick',
                                args=token, **proof)
        self.assertNotEqual(stale[0], 'done')
        await confirm(2)

    async def test_instant_history_refuses_missing_body(self):
        _, session = await self.stream()
        name = (await self.timeline(session, 'record_start'))['recording']
        recording = self.recorder.RECORDING.get()
        self.add_body(b'wanted body')
        await self.timeline(session, 'record_stop')
        body, = Path(recording.index.bodies).glob('*.body')
        body.unlink()
        await self.timeline(session, 'play_open', {'recording': name}, world_view_intent=1)
        batch = await self.done(session, 'world_view_frames', fresh=True)
        proof = {'revision': batch['revision'], 'intent': 1}
        await self.done(session, 'world_view_shown', **proof)
        job = await self.timeline(session, 'instant_start', world_view_shown=proof)
        failure = await self.instant_result(session, job)
        self.assertEqual(failure['phase'], 'failed')
        self.assertIn(f'отсутствует тело {body.stem}', failure['error'])
        self.assertTrue(await self.wait_for(lambda: not self.recorder.INSTANT_JOBS.size()))

    async def test_restored_gui_survives_previous_execution_cleanup(self):
        old_stream, session = await self.stream()
        source = (await self.timeline(session, 'record_start'))['recording']
        await self.timeline(session, 'record_stop')
        await self.timeline(session, 'play_open', {'recording': source, 'position': 0}, world_view_intent=1)
        batch = await self.done(session, 'world_view_frames', fresh=True)
        proof = {'revision': batch['revision'], 'intent': 1}
        await self.done(session, 'world_view_shown', **proof)

        owners = importlib.import_module('modules.net.handlers.owners')
        cleanup = owners.release_execution
        old_number = self.kernel.tools._executions.try_get(self.root)[1].lifetime.number
        previous = self.gui.PORTS.try_get(self.port)[1]
        entered, proceed, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def delayed(number):
            if number != old_number:
                return await cleanup(number)
            entered.set()
            await within(proceed.wait())
            await cleanup(number)
            finished.set()

        with patch.object(owners, 'release_execution', delayed):
            try:
                try:
                    await self.timeline(session, 'play_return_here', world_view_shown=proof)
                except (ConnectionError, asyncio.IncompleteReadError):
                    pass
                await within(entered.wait())
                self.assertTrue(await self.wait_for(lambda: self.gui.PORTS.try_get(self.port)[1]
                                                    not in (None, previous)))
                restored_stream, new_session = await self.stream(session)
                self.assertNotEqual(session, new_session)
            finally:
                proceed.set()
            await within(finished.wait())
            await self.done(new_session, 'about')
            fresh_stream, fresh_session = await self.stream()
            await self.done(fresh_session, 'about')
            self.assertTrue(self.kernel.is_alive())
            self.assertIsNone(self.kernel.exit_code)
            for stream in (old_stream, restored_stream, fresh_stream):
                stream.close()

    async def test_return_twice_with_live_http_stream(self):
        old, session_id = await self.stream()
        source = (await self.timeline(session_id, 'record_start'))['recording']
        self.add(self.kernel, self.root, 'после первого кадра')
        await self.timeline(session_id, 'record_stop')
        index = self.recorder.INDEXES.try_get(source)[1]
        self.assertGreater(index.count(), 1)
        original = index.snapshot()
        for step in range(2):
            previous = self.gui.PORTS.try_get(self.port)[1]
            await self.timeline(session_id, 'play_open', {'recording': source, 'position': 0}, world_view_intent=1)
            batch = await self.done(session_id, 'world_view_frames', fresh=True)
            self.assertFalse(batch['more'])
            proof = {'revision': batch['revision'], 'intent': 1}
            await self.done(session_id, 'world_view_shown', **proof)
            if step == 1:
                departing, _ = await self.stream()
                asyncio.get_running_loop().call_soon(departing.close)
            try:
                await self.timeline(session_id, 'play_return_here', world_view_shown=proof)
            except (ConnectionError, asyncio.IncompleteReadError):
                pass  # команда загружает мир, пока её собственный HTTP-обработчик ещё работал
            self.assertTrue(await self.wait_for(lambda: self.gui.PORTS.try_get(self.port)[1] not in (None, previous)))
            self.assertTrue(previous.port_released)
            try:
                await within(old.reader.read())
            except ConnectionError:
                pass
            old.close()
            old, new_session = await self.stream(session_id)
            self.assertNotEqual(new_session, session_id)
            refused = await self.post(session_id, 'about')
            self.assertEqual(refused[:2], ('refused', 'no_session'))
            session_id = new_session
            self.assertEqual(self.gui.PORTS.try_get(self.port)[1].activity_id, self.root)
            self.assertEqual(index.snapshot(), original)
            with as_module('tester'):
                self.assertEqual(self.kernel.activities.kernel_get_main_room_atomic(), self.room_id)
                self.assertTrue(self.kernel.globals.kernel_is_world_paused_atomic())
                self.assertNotIn('после первого кадра', self.texts(self.kernel, self.root))
            self.assertTrue(self.kernel.is_alive())
        self.assertFalse(self.notifications(self.kernel, code='gui.restore_failed'))
        self.assertFalse(self.notifications(self.kernel, code='errors.reported'))
        old.close()
        with as_module('tester'):
            self.kernel.globals.kernel_resume_world_atomic()
            await self.kernel.activities.kernel_delete_activity_async(self.root, cancel=True)
        self.assertTrue(await self.wait_for(lambda: not self.kernel.is_alive()))
        self.assertEqual(self.kernel.exit_code, 0)
