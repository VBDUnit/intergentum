# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд чтения записи целиком по пути папки (письмо головной сессии 05.11): сведения, мир на кадре, записи между
кадрами. Запись делает тот же модуль — ей читают так же, как чужой, по пути.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.notifications import SEVERITY_WARNING
from tests._support.frames import as_module
from tests.stand.recorder._support import RecorderStandCase


class ReadingTest(RecorderStandCase):
    async def recorded(self):
        recording = await self.record_some(('раз', 'два', 'три'))
        return os.path.join(self.root_dir, recording), recording

    async def test_trace_info(self):
        path, recording = await self.recorded()
        info = await self.call('recorder_get_trace_info', path)
        frames = self.files(recording)
        self.assertEqual(info['frames'], len(frames))
        self.assertEqual(info['i_positions'][0], 0)
        self.assertLessEqual(info['first_time'], info['last_time'])
        self.assertGreater(info['bytes'], 0)

    async def test_frame_has_the_world_at_that_moment(self):
        path, _ = await self.recorded()
        info = await self.call('recorder_get_trace_info', path)
        last = await self.call('recorder_get_frame', path, info['frames'] - 1)
        texts = [message['text'] for feed in last['feeds'].values() for message in feed]
        for word in ('раз', 'два', 'три'):
            self.assertIn(word, texts)
        first = await self.call('recorder_get_frame', path, 0)
        texts = [message['text'] for feed in first['feeds'].values() for message in feed]
        self.assertNotIn('три', texts, 'кадр 0 — мир до третьего сообщения')
        ids = {activity['id'] for activity in last['activities']}
        self.assertIn(self.root.value, ids)
        self.assertTrue(all(isinstance(activity['alive'], bool) for activity in last['activities']))
        bare = await self.call('recorder_get_frame', path, info['frames'] - 1, False)
        self.assertNotIn('feeds', bare)

    async def test_recorded_continuations_keep_the_exact_version_and_its_meta(self):
        first = TextChunk('A', id_tail='План')
        with as_module('tester'):
            mid = self.acts.kernel_add_message_atomic(self.root, Message((first,)))
            second = self.acts.kernel_add_message_atomic(self.root, Message((first,)))
        recording = await self.call('recorder_start_recording')
        session = self.state.RECORDING.get()
        before = session.frames
        with as_module('tester'):
            def extend(text):
                self.acts.kernel_append_chunk_atomic(self.root, mid, TextChunk(text), concatenate=True)
                return self.acts.kernel_get_message_atomic(self.root, mid).chunks_non_atomic()[0]
            middle = extend('B')
            middle.meta.set(AREA_GLOBAL, 'marker', 4)
            last = extend('')
            first.meta.set(AREA_GLOBAL, 'marker', 9)
            attachment = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'abc', id_tail='План')
            self.acts.kernel_append_chunk_atomic(self.root, second, attachment)
        await self.wait_for(lambda: session.frames > before, 5)
        await self.call('recorder_stop_recording')
        path = os.path.join(self.root_dir, recording)
        info = await self.call('recorder_get_trace_info', path)
        final = await self.call('recorder_get_frame', path, info['frames'] - 1, True, ('marker',))
        feed = {msg['id']: msg for msg in final['feeds'][self.root.value]}
        for message, version, marker in ((mid, last, 4), (second, first, 9)):
            item = feed[message.value]['chunks'][0]
            self.assertEqual((item['id'], item['reference']), (version.id.value, version.attachment_reference))
            self.assertEqual(item['meta'], {'marker': marker})
            self.assertEqual(feed[message.value]['text'], version.text)
        self.assertEqual(feed[second.value]['chunks'][1]['reference'], attachment.attachment_reference)
        appended = await self.call('recorder_get_records', path, ('message_appended',), 0, 100)
        event, = (r for r in appended['records'] if r['id'] == second.value)
        self.assertEqual(event['chunks'][0]['id'], attachment.id.value)
        self.assertEqual(event['attachments'], [attachment.visible_name])
        records = await self.call('recorder_get_records', path, ('message_text_extended',), 0, 100)
        self.assertEqual([(r['chunk_id'], r['addition']) for r in records['records'] if r['id'] == mid.value],
                         [(middle.id.value, 'B'), (last.id.value, '')])

    async def test_records_between_frames_in_order_and_by_pieces(self):
        recording = await self.call('recorder_start_recording')
        session = self.state.RECORDING.get()
        before = session.frames
        with as_module('tester'):
            self.kernel.notifications.kernel_notify_atomic(SEVERITY_WARNING, 'tester.something_odd', {'x': 1})
        self.say('после оповещения')
        await self.wait_for(lambda: session.frames > before, 5)
        await self.call('recorder_stop_recording')
        path = os.path.join(self.root_dir, recording)
        notes = await self.call('recorder_get_records', path, ('notification',), 0, 100)
        codes = [record['code'] for record in notes['records']]
        self.assertIn('tester.something_odd', codes)
        added = await self.call('recorder_get_records', path, ('message_added',), 0, 100)
        self.assertIn('после оповещения', [record['text'] for record in added['records']])
        everything = await self.call('recorder_get_records', path, (), 0, 1000)
        piece = await self.call('recorder_get_records', path, (), 1, 2)
        self.assertEqual(piece['total'], everything['total'])
        self.assertEqual(piece['records'], everything['records'][1:3])

    async def test_refusals(self):
        with self.assertRaises(ValueError):
            await self.call('recorder_get_trace_info', os.path.join(self.root_dir, 'nope'))
        path, _ = await self.recorded()
        with self.assertRaises(ValueError):
            await self.call('recorder_get_frame', path, 10 ** 6)
        with self.assertRaises(ValueError):
            await self.call('recorder_get_records', path, ('sneeze',))
