# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настоящие маршруты GUI и дверь 043: тип, область источника, ограниченное представление.

Оснастка — не образец: код tests/ не копируется в модули и ядро.
"""
import importlib
import asyncio
import gc

from kernel.entities.message import Message
from kernel.multimodal import Analyzer, Field, Schema, UNIVERSAL_BINARY
from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.record import Record
from kernel.snapshots import records as frame_records
from tests._support.frames import as_module
from tests.stand.gui.test_viewers_stand import ViewersCase, PROBE
from tests.stand.gui.test_commands_stand import command, reply_of
from tests.stand.gui.test_stream_stand import FRAME, NOTICE, records


class ContentTest(ViewersCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.probe = importlib.import_module(f'modules.{PROBE}.content')
        self.probe.READS.clear()
        self.probe.SEGMENTS.clear()
        self.probe.DESCRIPTION = dict(self.probe.DEFAULT_DESCRIPTION)
        with as_module(PROBE):
            self.kernel.multimodal.kernel_register_effector_atomic(Analyzer(
                name='analyzer_probe_is_content', session=self.probe.Header, universality=UNIVERSAL_BINARY,
                output_schema=Schema((Field('value', 'any'), Field('extensions', 'list', default=[]))),
                cost=1, max_duration=10))

    async def intent(self, name, args, session=None):
        response = await self.request('POST', '/api/command',
            {'X-Token': self.token, 'X-Session': session or self.session}, command(1, name, args))
        return reply_of(response)

    async def representation_call(self, source, token, op, args=None, part=None, session=None, viewer='stream_view'):
        headers = {'X-Token': self.token, 'X-Session': session or self.session, 'X-Preview': token}
        if part:
            headers['X-Preview-Part'] = part
        data = kernel_serialize_non_atomic((Record(0x10100, (1, 1, source, op, args or {})),))
        return await self.request('POST', f'/api/viewer/{PROBE}.{viewer}/call', headers, data)

    @staticmethod
    def representation_value(response):
        values, _end = kernel_deserialize_non_atomic(response.body)
        return values[0].fields[2]

    async def stream_lease(self):
        chunk = self.chunk(b'PRB1' + bytes(10000), 'application/x-probe-stream')
        await self.seen(chunk)
        self.server.preview_budget.settings.auto_bytes = 2048
        opened = await self.intent('content_preview_begin', {'source': chunk.id.value})
        token = opened[4]['token']
        response = await self.representation_call(chunk.id.value, token, 'gui.preview')
        self.assertEqual(response.status, 200, response.body)
        self.assertEqual(self.representation_value(response)['mode'], 'stream')
        return chunk, token

    async def test_stream_sliding_buffer_outlives_finite_budget_without_reading_entire_source(self):
        chunk, token = await self.stream_lease()
        for offset in range(0, 4096, 128):
            opened = await self.intent('content_preview_part_begin', {'token': token, 'bytes': 128})
            self.assertEqual(opened[1], 'done', opened)
            part = opened[4]['part']
            response = await self.representation_call(chunk.id.value, token, 'segment',
                                                      {'offset': offset, 'size': 128}, part)
            self.assertEqual(response.status, 200)
            self.assertEqual(len(response.body), 128)
            await self.intent('content_preview_part_end', {'token': token, 'part': part})
        view = self.server.preview_budget.views.try_get(token)[1]
        self.assertEqual(view.parts.size(), 0)
        self.assertLess(view.used, 2048, 'lifetime stream traffic is not charged against finite metadata budget')
        self.assertEqual(len(self.probe.SEGMENTS), 32)
        self.assertTrue(all(args['size'] == 128 for _op, args in self.probe.SEGMENTS))

    async def test_stream_buffer_rate_and_part_tokens_are_enforced(self):
        chunk, token = await self.stream_lease()
        parts = []
        for _index in range(4):
            result = await self.intent('content_preview_part_begin', {'token': token, 'bytes': 128})
            parts.append(result[4]['part'])
        overflow = await self.intent('content_preview_part_begin', {'token': token, 'bytes': 1})
        self.assertEqual(overflow[1:3], ('refused', 'busy'))
        response = await self.representation_call(chunk.id.value, token, 'segment', {'size': 128}, parts[0])
        self.assertEqual(response.status, 200)
        response = await self.representation_call(chunk.id.value, token, 'segment', {'size': 128}, parts[0])
        self.assertEqual(response.status, 413, 'cached response cannot reuse an exhausted part')
        await self.intent('content_preview_part_end', {'token': token, 'part': parts[0]})
        response = await self.representation_call(chunk.id.value, token, 'segment', {'size': 128}, parts[0])
        self.assertEqual(response.status, 409)
        await self.intent('content_preview_end', {'token': token})
        self.probe.DESCRIPTION['bytes_per_s'] = 1
        chunk, token = await self.stream_lease()
        self.assertIn('part', (await self.intent('content_preview_part_begin', {'token': token, 'bytes': 128}))[4])
        waiting = await self.intent('content_preview_part_begin', {'token': token, 'bytes': 128})
        self.assertGreater(waiting[4]['wait_ms'], 100000)
        self.assertEqual(self.server.preview_budget.views.try_get(token)[1].parts.size(), 1)

    async def test_description_includes_dependencies_and_old_provider_is_unknown(self):
        self.probe.DESCRIPTION = {'version': 1, 'mode': 'finite', 'bytes': 4096,
                                  'resources': [{'key': 'texture', 'bytes': 100}], 'decoded_bytes': 8192}
        chunk = self.chunk(b'PRB1', 'application/x-probe-stream')
        await self.seen(chunk)
        opened = await self.intent('content_preview_begin', {'source': chunk.id.value})
        token = opened[4]['token']
        response = await self.representation_call(chunk.id.value, token, 'gui.preview')
        self.assertEqual(response.status, 200)
        self.assertEqual(self.representation_value(response)['transfer_bytes'], 4196)
        self.assertEqual(self.probe.SEGMENTS, [], 'description did not prepare or fetch the representation')
        response = await self.representation_call(chunk.id.value, token, 'gui.preview', viewer='probe_view')
        self.assertEqual(response.status, 409, 'lease is bound to its selected viewer')
        opened = await self.intent('content_preview_begin', {'source': chunk.id.value})
        response = await self.representation_call(chunk.id.value, opened[4]['token'], 'gui.preview', viewer='probe_view')
        self.assertEqual(response.status, 200)
        desc = self.representation_value(response)
        self.assertEqual(desc['mode'], 'finite')
        self.assertIsNone(desc['transfer_bytes'])
        self.assertIsNone(desc['decoded_bytes'])

    async def test_stream_token_is_scoped_to_window_and_source(self):
        chunk, token = await self.stream_lease()
        other = await self.open_stream()
        session = self.hello_of(other)['session']
        answer = await self.intent('content_preview_part_begin', {'token': token, 'bytes': 128}, session=session)
        self.assertEqual(answer[1:3], ('refused', 'not_found'))
        response = await self.representation_call(chunk.id.value, token, 'segment', {'size': 128}, session=session)
        self.assertEqual(response.status, 404)

    async def test_timeout_replies_without_freeing_the_actual_operation(self):
        chunk = self.chunk(b'PRB1' + bytes(5000), None)
        await self.seen(chunk)
        work = self.server.content_detection.work
        work.limits.timeout_s = 0.02
        self.probe.ENTERED.clear()
        self.probe.RELEASE.clear()
        task = None
        try:
            self.probe.BLOCK = True
            task = asyncio.create_task(self.intent('content_detect', {'source': chunk.id.value, 'ticket': 'timeout'}))
            self.assertTrue(await self.wait_for(self.probe.ENTERED.is_set))
            answer = await task
            self.assertEqual(answer[1:3], ('refused', 'timeout'))
            self.assertEqual(work.active, 1)
            self.assertEqual(work.jobs.size(), 1)
            retry = await self.intent('content_detect', {'source': chunk.id.value, 'ticket': 'retry'})
            self.assertEqual(retry[1:3], ('refused', 'busy'))
            self.probe.RELEASE.set()
            self.assertTrue(await self.wait_for(lambda: work.active == 0))
            retry = await self.intent('content_detect', {'source': chunk.id.value, 'ticket': 'after'} )
            self.assertEqual(retry[4]['type'], 'text/x-probe')
        finally:
            self.probe.BLOCK = False
            self.probe.RELEASE.set()
            if task:
                await asyncio.gather(task, return_exceptions=True)

    async def test_releasing_queued_work_and_preview_leases_notifies_waiting_windows(self):
        first = self.chunk(b'PRB1' + bytes(5000), None)
        second = self.chunk(b'PRB1' + bytes([1]) * 5000, None)
        await self.seen(first)
        await self.seen(second)
        work = self.server.content_detection.work
        work.limits.window_active = 1
        self.probe.ENTERED.clear()
        self.probe.RELEASE.clear()
        self.probe.BLOCK = True
        tasks = []

        def notices():
            return sum(record.fields[2] == 'content_capacity' for record in records(bytes(self.stream.body), NOTICE))

        try:
            tasks.append(asyncio.create_task(self.intent('content_detect', {'source': first.id.value, 'ticket': 'active'})))
            self.assertTrue(await self.wait_for(self.probe.ENTERED.is_set))
            tasks.append(asyncio.create_task(self.intent('content_detect', {'source': second.id.value, 'ticket': 'queued'})))
            self.assertTrue(await self.wait_for(lambda: work.jobs.size() == 2 and work.active == 1))
            before = notices()
            await self.intent('content_cancel', {'ticket': 'queued'})
            self.assertEqual((await tasks[1])[1:3], ('refused', 'cancelled'))
            await self.broadcaster.tick()
            self.assertTrue(await self.wait_for(lambda: notices() > before))
            self.assertEqual(work.active, 1)

            lease = (await self.intent('content_preview_begin', {'source': first.id.value}))[4]['token']
            before = notices()
            await self.intent('content_preview_end', {'token': lease})
            await self.broadcaster.tick()
            self.assertTrue(await self.wait_for(lambda: notices() > before))
        finally:
            self.probe.BLOCK = False
            self.probe.RELEASE.set()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def test_multiple_windows_share_work_and_keep_another_window_progressing(self):
        work = self.server.content_detection.work
        work.limits.window_active, work.limits.server_active = 1, 2
        sessions = [self.session]
        for _index in range(2):
            stream = await self.open_stream()
            sessions.append(self.hello_of(stream)['session'])
        chunks = [self.chunk(b'PRB1' + bytes([n]) + bytes(5000), None) for n in range(3)]
        for chunk in chunks:
            await self.seen(chunk)
        self.probe.ENTERED.clear()
        self.probe.RELEASE.clear()
        tasks = []
        try:
            self.probe.BLOCK = True
            tasks.append(asyncio.create_task(self.intent('content_detect', {'source': chunks[0].id.value, 'ticket': 'first'}, sessions[0])))
            self.assertTrue(await self.wait_for(self.probe.ENTERED.is_set))
            tasks.append(asyncio.create_task(self.intent('content_detect', {'source': chunks[0].id.value, 'ticket': 'shared'}, sessions[1])))
            tasks.append(asyncio.create_task(self.intent('content_detect', {'source': chunks[1].id.value, 'ticket': 'queued'}, sessions[0])))
            self.assertTrue(await self.wait_for(lambda: work.demands.size() == 3))
            self.assertEqual(work.active, 1)
            tasks.append(asyncio.create_task(self.intent('content_detect', {'source': chunks[2].id.value, 'ticket': 'independent'}, sessions[2])))
            self.assertTrue(await self.wait_for(lambda: work.active == 2 and len(self.probe.READS) == 2))
            self.assertEqual(work.jobs.size(), 3)
            self.assertTrue(all(work.active_windows.try_get(session)[1] == 1 for session in sessions))
            self.probe.RELEASE.set()
            results = await asyncio.gather(*tasks)
            self.assertTrue(all(answer[1] == 'done' for answer in results), results)
            self.assertEqual(self.probe.READS, [4096, 4096, 4096], 'one read for shared source, no duplicate operation')
        finally:
            self.probe.BLOCK = False
            self.probe.RELEASE.set()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def test_real_analyzer_registration_and_removal_invalidate_negative_result(self):
        chunk = self.chunk(b'NEW1' + bytes(5000), None)
        await self.seen(chunk)
        result = await self.intent('content_detect', {'source': chunk.id.value, 'ticket': 'unknown'})
        self.assertIsNone(result[4]['type'])
        revision = result[4]['revision']
        with as_module(PROBE):
            self.kernel.multimodal.kernel_register_effector_atomic(Analyzer(
                name='analyzer_new_probe_is_content', session=self.probe.NewHeader, universality=UNIVERSAL_BINARY,
                output_schema=Schema((Field('value', 'any'), Field('extensions', 'list', default=[]))),
                cost=1, max_duration=10))
        result = await self.intent('content_detect', {'source': chunk.id.value, 'ticket': 'new'})
        self.assertGreater(result[4]['revision'], revision)
        self.assertEqual(result[4]['type'], 'text/x-new-probe')
        revision = result[4]['revision']
        with as_module(PROBE):
            self.kernel.multimodal.kernel_delete_effector_atomic('analyzer_new_probe_is_content')
        result = await self.intent('content_detect', {'source': chunk.id.value, 'ticket': 'gone'})
        self.assertGreater(result[4]['revision'], revision)
        self.assertIsNone(result[4]['type'])

    async def test_recognition_is_lazy_cached_and_does_not_mutate_hint(self):
        chunk = self.chunk(b'PRB1' + bytes(10000), 'image/png')
        await self.seen(chunk)
        self.assertEqual(self.probe.READS, [])
        for ticket in ('a', 'b'):
            answer = await self.intent('content_detect', {'source': chunk.id.value, 'ticket': ticket})
            self.assertEqual(answer[1], 'done', answer)
            self.assertEqual(answer[4]['type'], 'text/x-probe')
        self.assertEqual(self.probe.READS, [4096])
        self.assertEqual(chunk.type_hint, 'image/png')

    async def test_unavailable_source_is_not_read(self):
        answer = await self.intent('content_detect', {'source': 'not-in-window', 'ticket': 'a'})
        self.assertEqual(answer[1:3], ('refused', 'not_found'))
        self.assertEqual(self.probe.READS, [])

    def named_attachment(self, data):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
                data, type_hint='application/x-probe-stream',
                id_tail='repro')

    def attach(self, chunk):
        with as_module('tester'):
            activities = self.kernel.activities
            message_id = activities.kernel_add_message_atomic(self.agent_id, Message((chunk,)))
            message = activities.kernel_get_message_atomic(self.agent_id, message_id)
        return message_id, message.chunks_non_atomic()[0]

    def remove_attachment(self, message_id):
        with as_module('tester'):
            self.kernel.activities.kernel_remove_message_atomic(self.agent_id, message_id)

    async def test_shared_body_with_two_names_in_one_delta(self):
        await self.frames(self.stream)
        data = b'PRB1' + bytes(10000)
        original_id, original = self.attach(self.named_attachment(data))
        with as_module('tester'):
            copy = self.kernel.activities.kernel_copy_chunk_atomic(original, id_tail='repro (2)')
        alias_id, alias = self.attach(copy)
        del copy
        self.assertEqual(alias.visible_name, 'repro (2).bin')
        self.assertNotEqual(original.id, alias.id)
        self.assertEqual(original.body_token, alias.body_token)
        _other_room, other_root = self.room(self.kernel)
        with as_module('tester'):
            activities = self.kernel.activities
            hidden = activities.kernel_copy_chunk_atomic(original)
            activities.kernel_add_message_atomic(other_root, Message((hidden,)))
        self.assertEqual(hidden.body_token, original.body_token)
        token = str(original.body_token[1])
        before = len(records(bytes(self.stream.body), FRAME))
        await self.broadcaster.tick()
        frame = (await self.frames(self.stream, before + 1))[before]
        rows, _end = kernel_deserialize_non_atomic(frame.fields[2])
        self.assertEqual(frame_records.parse_header(rows[0]).kind, 'P')
        self.assertEqual(sum(row.label == frame_records.LABEL_BODY for row in rows), 1)
        original_source, alias_source = original.id.value, alias.id.value
        detected = await self.intent('content_detect', {'source': alias_source, 'ticket': 'renamed'})
        self.assertEqual(detected[1], 'done', detected)
        self.assertEqual(detected[4]['type'], 'text/x-probe')
        for source in (original_source, alias_source):
            info = await self.call(f'{PROBE}.stream_view', source, 'gui.info')
            self.assertEqual(info.status, 200)
        self.assertIs(self.broadcaster.chunk_by_id(alias_source), alias)
        self.assertIsNone(self.broadcaster.chunk_by_id(hidden.id.value))
        self.remove_attachment(original_id)
        del original
        await self.broadcaster.tick()
        gc.collect()
        self.assertIsNone(self.broadcaster.chunk_by_id(original_source))
        body = await self.call(f'{PROBE}.stream_view', alias_source, 'gui.body')
        self.assertEqual((body.status, body.body), (200, data))
        download = await self.request('GET', f'/api/body/{token}?download=1', self.headers())
        self.assertEqual((download.status, download.body), (200, data))
        self.remove_attachment(alias_id)
        del alias
        await self.broadcaster.tick()
        gc.collect()
        self.assertEqual((await self.request('GET', f'/api/body/{token}', self.headers())).status, 404)

    async def test_shared_body_from_distinct_deltas_and_full_frame(self):
        data = b'PRB1'
        original_id, original = self.attach(self.named_attachment(data))
        await self.seen(original)
        alias_id, alias = self.attach(original)
        await self.seen(alias)
        complete = type(self.broadcaster)(self.server._ctx, self.room_id, self.state.SETTINGS, self.server.is_alive)
        try:
            await complete.snapshot()
            self.assertIs(complete.chunk_by_id(original.id.value), original)
            self.assertIs(complete.chunk_by_id(alias.id.value), alias)
        finally:
            complete.shutdown()
        token = str(original.body_token[1])
        self.remove_attachment(alias_id)
        del alias
        await self.broadcaster.tick()
        gc.collect()
        self.assertEqual((await self.request('GET', f'/api/body/{token}', self.headers())).body, data)
        self.remove_attachment(original_id)
        del original
        await self.broadcaster.tick()
        gc.collect()
        self.assertEqual((await self.request('GET', f'/api/body/{token}', self.headers())).status, 404)

    async def test_coalesced_recognition_survives_one_consumers_cancellation(self):
        chunk = self.chunk(b'PRB1' + bytes(10000), None)
        await self.seen(chunk)
        self.probe.ENTERED.clear()
        self.probe.RELEASE.clear()
        tasks = []
        try:
            self.probe.BLOCK = True
            tasks.append(asyncio.create_task(self.intent('content_detect', {'source': chunk.id.value, 'ticket': 'one'})))
            self.assertTrue(await self.wait_for(self.probe.ENTERED.is_set))
            tasks.append(asyncio.create_task(self.intent('content_detect', {'source': chunk.id.value, 'ticket': 'two'})))
            work = self.server.content_detection.work
            self.assertTrue(await self.wait_for(lambda: work.demands.size() == 2))
            await self.intent('content_cancel', {'ticket': 'one'})
            self.assertEqual((await tasks[0])[1:3], ('refused', 'cancelled'))
            self.assertEqual(work.active, 1, 'cancelled consumer does not free the actual operation slot')
            self.probe.RELEASE.set()
            answer = await tasks[1]
            self.assertEqual(answer[4]['type'], 'text/x-probe')
            self.assertEqual(self.probe.READS, [4096])
        finally:
            self.probe.BLOCK = False
            self.probe.RELEASE.set()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def test_preview_budget_covers_multiple_replies_and_manual_is_finite(self):
        chunk = self.chunk(b'PRB1' + bytes(200), 'text/x-probe')
        await self.seen(chunk)
        budget = self.server.preview_budget
        original = budget.settings.auto_bytes
        budget.settings.auto_bytes = 100
        try:
            opened = await self.intent('content_preview_begin', {'source': chunk.id.value})
            self.assertEqual(opened[1], 'done', opened)
            token = opened[4]['token']
            found, view = budget.views.try_get(token)
            self.assertTrue(found)
            self.assertTrue(await budget.consume(view, 60))
            self.assertFalse(await budget.consume(view, 41))
            headers = {'X-Token': self.token, 'X-Session': self.session, 'X-Preview': token}
            response = await self.request('GET', '/api/content/body/' + chunk.id.value, headers)
            self.assertEqual(response.status, 413)
            await self.intent('content_preview_end', {'token': token})
            opened = await self.intent('content_preview_begin', {'source': chunk.id.value, 'manual': True})
            self.assertEqual(opened[4]['limit'], budget.settings.manual_bytes)
        finally:
            budget.settings.auto_bytes = original

    async def test_queue_is_finite_and_cancel_does_not_release_running_work(self):
        chunks = [self.chunk(b'PRB1' + bytes([n]) + bytes(5000), None) for n in range(3)]
        for chunk in chunks:
            await self.seen(chunk)
        work = self.server.content_detection.work
        work.limits.window_active = work.limits.server_active = 1
        work.limits.window_queue = work.limits.server_queue = 1
        self.probe.ENTERED.clear()
        self.probe.RELEASE.clear()
        tasks = []
        try:
            self.probe.BLOCK = True
            tasks.append(asyncio.create_task(self.intent('content_detect', {'source': chunks[0].id.value, 'ticket': 'first'})))
            self.assertTrue(await self.wait_for(self.probe.ENTERED.is_set))
            tasks.append(asyncio.create_task(self.intent('content_detect', {'source': chunks[1].id.value, 'ticket': 'queued'})))
            self.assertTrue(await self.wait_for(lambda: work.demands.size() == 2))
            answer = await self.intent('content_detect', {'source': chunks[2].id.value, 'ticket': 'overflow'})
            self.assertEqual(answer[1:3], ('refused', 'busy'))
            await self.intent('content_cancel', {'ticket': 'first'})
            self.assertEqual((await tasks[0])[1:3], ('refused', 'cancelled'))
            self.assertEqual(work.active, 1)
            self.assertEqual(self.probe.READS, [4096], 'queued work has not read its chunk')
            await self.intent('content_cancel', {'ticket': 'queued'})
            self.assertEqual((await tasks[1])[1:3], ('refused', 'cancelled'))
            self.assertEqual(work.jobs.size(), 1, 'running operation remains accounted for')
        finally:
            self.probe.BLOCK = False
            self.probe.RELEASE.set()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def test_backend_preview_is_not_limited_by_source_size(self):
        chunk = self.chunk(b'PRB1' + bytes(5000), 'text/x-probe')
        await self.seen(chunk)
        original = self.server.preview_budget.settings.auto_bytes
        self.server.preview_budget.settings.auto_bytes = 1024
        try:
            response = await self.call(f'{PROBE}.probe_view', chunk.id.value, 'png')
            self.assertEqual(response.status, 200)
            self.assertLess(len(response.body), 1024)
        finally:
            self.server.preview_budget.settings.auto_bytes = original
