# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вложения из живой ленты GUI сохраняются на файловом стенде даже без подключения окна."""
from pathlib import Path
import asyncio
import tempfile

from kernel.acts.names import FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from tests._support.frames import as_activity, as_module
from tests.stand.gui._support import GuiStandCase


class ForwardAttachmentsCase(GuiStandCase):
    WITH_FILES = True

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.workspace = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='forward-attachments-')))
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        self.output = self.workspace / 'forward_attachments'
        with as_module('tester'):
            self.kernel.modules.kernel_call_module_function_non_atomic(
                'files', 'set_working_directory_pf', self.workspace.as_posix())
        self.gui, _ = await self.gui_up(root=True)
        self.server = self.state.SERVERS.try_get(self.gui)[1]

    def chunk(self, data, name='report'):
        return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            data, identifier=new_identifier_with_custom_tail(ChunkId, name))

    def deliver(self, data, name='report'):
        with as_module('tester'):
            message = Message((self.chunk(data, name),), author=self.root)
            self.kernel.activities.kernel_add_message_atomic(self.gui, message)
            return message

    async def wait_for_file(self, path, expected):
        found = lambda: path.is_file() and path.stat().st_size == len(expected) and path.read_bytes() == expected
        self.assertTrue(await self.wait_for(found, 5), f'no complete file {path}')
        return path


class ForwardAttachmentsTest(ForwardAttachmentsCase):
    async def test_new_incoming_attachment_without_a_browser(self):
        data = b'attachment bytes'
        message = self.deliver(data)
        target = await self.wait_for_file(self.output / message.chunks_non_atomic()[0].visible_name, data)
        from modules.files import tree_scan
        self.assertTrue(await self.wait_for(lambda: tree_scan.entry_id_of(target.as_posix()) is not None, 5))

    async def test_pause_and_name_collision_do_not_replace_the_existing_file(self):
        self.output.mkdir()
        existing = self.output / 'report.bin'
        existing.write_bytes(b'original')
        with as_module('tester'):
            self.kernel.globals.kernel_pause_world_atomic()
        self.deliver(b'new bytes')
        pending = self.output / 'report (2).bin'
        try:
            self.assertFalse(await self.wait_for(pending.exists, .3))
        finally:
            with as_module('tester'):
                self.kernel.globals.kernel_resume_world_atomic()
        await self.wait_for_file(pending, b'new bytes')
        self.assertEqual(existing.read_bytes(), b'original')

    async def test_active_write_finishes_on_pause_and_next_waits(self):
        paused = []

        def pause_when_writing(payload):
            if payload.act == FS_BINARY_STREAM_WRITE_NEXT_ACT_NAME and not paused:
                paused.append(True)
                self.kernel.globals.kernel_pause_world_atomic()

        self.subscribe(self.kernel, 'async_act_run_before_non_atomic', pause_when_writing, module='tester')
        self.deliver(b'first attachment', 'first')
        self.deliver(b'second attachment', 'second')
        try:
            await self.wait_for_file(self.output / 'first.bin', b'first attachment')
            self.assertTrue(paused)
            self.assertFalse((self.output / 'second.bin').exists())
        finally:
            with as_module('tester'):
                self.kernel.globals.kernel_resume_world_atomic()
        await self.wait_for_file(self.output / 'second.bin', b'second attachment')

    async def test_filled_delivery_slot_and_service_reply_and_meta_change(self):
        with as_module('tester'):
            acts = self.kernel.activities
            incoming = acts.kernel_add_message_atomic(self.gui, Message((), author=self.root))
            acts.kernel_replace_or_add_message_atomic(self.gui, incoming, Message((self.chunk(b'result'),), author=self.root))
            acts.kernel_get_message_atomic(self.gui, incoming).meta.set(AREA_GLOBAL, 'test_attachment', True)
        await self.wait_for_file(self.output / 'report.bin', b'result')
        path = self.workspace / 'read.bin'
        path.write_bytes(b'read bytes')
        outcome = await asyncio.wait_for(self.server.calls.run('read_binary_file', (('path', path.as_posix()),)), 5)
        self.assertEqual(outcome.status, 'done', outcome)
        self.assertEqual(len(outcome.chunks), 1)
        self.assertFalse(await self.wait_for(lambda: len(list(self.output.iterdir())) > 1, .4))

    async def test_redirected_destination_is_refused(self):
        outside = self.workspace / 'other'
        outside.mkdir()
        try:
            self.output.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest('directory links are unavailable')
        self.deliver(b'must stay in the workspace destination')
        warning = lambda: self.notifications(self.kernel, code='gui.attachment_save_failed')
        self.assertTrue(await self.wait_for(warning, 5))
        self.assertEqual(list(outside.iterdir()), [])


class FinishedAgentAttachmentsTest(ForwardAttachmentsCase):
    WITH_INFERENCE = True
    TABLE = {**GuiStandCase.TABLE, 'inference': {'critical': True}}

    async def test_finish_task_reaches_the_gui_after_the_agent_is_removed(self):
        outcome = await asyncio.wait_for(self.server.calls.run('create_agent', (('role', 'concierge'),)), 7)
        self.assertEqual(outcome.status, 'done', outcome)
        agent = outcome.activity
        self.assertIsNotNone(agent, outcome)
        role = await asyncio.wait_for(self.server.calls.run(
            'assign_role_interroom', (('target_activity_id', agent), ('role', 'worker'))), 7)
        self.assertEqual(role.status, 'done', role)

        from kernel.entities.identifiers import AgentActivityId
        agent_id = AgentActivityId(agent)
        with as_activity('tester', agent_id, self.gui_room):
            chunk = self.chunk(b'agent attachment')
            self.kernel.activities.kernel_add_message_atomic(agent_id, Message((chunk,), author=self.gui))
            text = self.kernel.kernel_generate_tool_call_text_atomic(
                'finish_task', (('answer', 'Finished the task.'), ('attachments', chunk.attachment_reference)))
            self.kernel.activities.kernel_add_message_atomic(agent_id, Message((TextChunk(text),), author=agent_id))
        if not await self.wait_for(lambda: not self.kernel.activities.kernel_activity_exists_atomic(agent_id), 7):
            self.fail(self.texts(self.kernel, agent_id))
        gui_feed = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(self.gui).messages
        final = next((m for m in reversed(gui_feed) if any(
            isinstance(c, TextChunk) and c.text == 'Finished the task.' for c in m.chunks)), None)
        self.assertIsNotNone(final)
        delivered = [c for c in final.chunks if isinstance(c, BinaryChunk)]
        self.assertEqual(len(delivered), 1)
        await self.wait_for_file(self.output / delivered[0].visible_name, b'agent attachment')
