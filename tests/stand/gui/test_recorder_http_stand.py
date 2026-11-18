# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Вернуться сюда» через настоящий HTTP, когда launch_gui — корень главной комнаты."""
import asyncio
import importlib

from kernel.entities.activity import ToolLaunchParams
from kernel.launch_config import LaunchConfiguration
from kernel.serialization import kernel_deserialize_non_atomic
from tests._support.module_packages import load_modules
from tests._support.waiting import within
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase, as_module
from tests.stand.gui._support import CLOCK_PERIOD_MS, GuiStandCase, module_set
from tests.stand.gui.test_commands_stand import REPLY, command
from tests.stand.gui.test_stream_stand import NOTICE, records
from tests.stand.net._support import Client, free_port


class RecorderHttpTest(SnapshotsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_snapshot_kernel(kernel_clock_period_ms=CLOCK_PERIOD_MS,
                                                launch=LaunchConfiguration(settings_dir=self.tmp_dir('settings-')))
        load_modules(self.kernel, module_set(recorder_http=True), {**GuiStandCase.TABLE, 'recorder': {'critical': True}})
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
