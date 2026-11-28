# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui, этап Э6 (ТЗ gui §14, §17): мешок загрузок — части по порядку, отказ по размеру, чужая сессия,
выброс по сроку у ушедшего окна, вложение в сообщении агенту (чанк за текстом вызова, имя — значением аргумента)."""
import asyncio

from kernel.entities.chunks import BinaryChunk
from tests.stand.gui.test_actions_stand import ActionsCase


class UploadsCase(ActionsCase):
    async def upload(self, data, name='photo.png', hint='image/png', parts=2):
        upload = (await self.done('upload_start', name=name, hint=hint, size=len(data)))['upload']
        step = max(1, -(-len(data) // parts))
        for offset in range(0, len(data), step):
            await self.done('upload_part', upload=upload, offset=offset, bytes=data[offset:offset + step])
        return upload

    def received_binaries(self, activity_id):
        feed = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(activity_id).messages
        return [chunk for message in feed for chunk in message.chunks if isinstance(chunk, BinaryChunk)]

    async def last_body(self, activity_id):
        message = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(activity_id).messages[-1]
        return [bytes(await chunk.read_all_async()) if isinstance(chunk, BinaryChunk) else chunk.text
                for chunk in message.chunks]


class PartsTest(UploadsCase):
    async def test_images_keep_their_places_between_text_parts(self):
        previous = self.state.SETTINGS.actions.send_message
        try:
            for mode in ('plain', 'interroom'):
                self.state.SETTINGS.actions.send_message = mode
                for position in (0, 1, 2):
                    with self.subTest(mode=mode, image_at=position):
                        data = b'\x89PNG' + bytes([position])
                        upload = await self.upload(data)
                        parts = [{'kind': 'text', 'text': 'Абзац один'}, {'kind': 'text', 'text': 'Абзац два'}]
                        parts.insert(position, {'kind': 'upload', 'upload': upload})
                        result = await self.result_of('send_message', activity=self.agent_id.value, chunks=parts)
                        self.assertEqual((result['status'], result['reason']), ('done', None), result)
                        expected = [part.get('text', data) for part in parts]
                        self.assertEqual(await self.last_body(self.agent_id), expected)
        finally:
            self.state.SETTINGS.actions.send_message = previous

    async def test_broadcast_preserves_order_and_rotates_imported_parts_with_the_call(self):
        other = self.agent()
        targets = [self.agent_id, other]
        upload = await self.upload(b'\x89PNG')
        parts = [{'kind': 'text', 'text': 'до'}, {'kind': 'upload', 'upload': upload},
                 {'kind': 'text', 'text': 'после'}]
        keep = self.state.SETTINGS.feed.keep_last
        self.state.SETTINGS.feed.keep_last = 1
        try:
            result = await self.result_of('message_all', targets=[target.value for target in targets], chunks=parts)
            self.assertEqual(result['value'], {'sent': [target.value for target in targets], 'refused': {}}, result)
            for target in targets:
                self.assertEqual(await self.last_body(target), ['до', b'\x89PNG', 'после'])

            imported, = [message for message in self.gui_feed() if self.meta(message).get('import') == 'gui']
            self.assertIs(self.meta(imported).get('no_forward'), True)
            call, = self.calls()
            self.assertEqual(len(call.chunks), 1)
            self.assertIn(imported.chunks[-1].visible_name, call.chunks[0].text)
            result = await self.result_of('send_message', activity=self.agent_id.value,
                                          chunks=[{'kind': 'text', 'text': 'готово'}])
            self.assertEqual(result['status'], 'done', result)
            self.assertFalse(any(self.meta(message).get('import') == 'gui' for message in self.gui_feed()))
            self.assertEqual(await self.last_body(other), ['до', b'\x89PNG', 'после'])
        finally:
            self.state.SETTINGS.feed.keep_last = keep

    async def test_parts_in_order_become_one_attachment_for_the_agent(self):
        data = b'\x89PNG' + bytes(range(256)) * 40
        upload = await self.upload(data, parts=3)
        result = await self.result_of('send_message', activity=self.agent_id.value,
                                      chunks=[{'kind': 'text', 'text': 'смотри'}, {'kind': 'upload', 'upload': upload}])
        self.assertEqual((result['status'], result['reason']), ('done', None), result)
        call = self.calls()[-1]
        self.assertIsInstance(call.chunks[1], BinaryChunk, 'чанк — за текстом вызова')
        self.assertIn(f'chunks: {call.chunks[1].visible_name}', call.chunks[0].text)
        got = self.received_binaries(self.agent_id)
        self.assertEqual(len(got), 1)
        self.assertEqual((bytes(await got[0].read_all_async()), got[0].type_hint), (data, 'image/png'))
        self.assertTrue(got[0].visible_name.endswith('.png'))
        self.assertIn('смотри', self.bodies(self.kernel, self.agent_id))
        self.assertEqual((await self.intent('upload_part', upload=upload, offset=0, bytes=b'x'))[:2],
                         ('refused', 'upload_missing'), 'забранная загрузка уходит из мешка')

    async def test_only_attachment_without_text_is_a_message(self):
        upload = await self.upload(b'just bytes', name='notes', hint=None, parts=1)
        result = await self.result_of('send_message', activity=self.agent_id.value,
                                      chunks=[{'kind': 'upload', 'upload': upload}])
        self.assertEqual(result['status'], 'done', result)
        self.assertTrue(self.received_binaries(self.agent_id)[0].visible_name.endswith('.bin'))

    async def test_wrong_offset_and_overflow(self):
        upload = (await self.done('upload_start', name='a.txt', hint='text/plain', size=4))['upload']
        status, reason, text, _ = await self.intent('upload_part', upload=upload, offset=2, bytes=b'ab')
        self.assertEqual((status, reason, text), ('refused', 'upload_offset', '0'), 'ждём с нуля')
        await self.done('upload_part', upload=upload, offset=0, bytes=b'ab')
        self.assertEqual((await self.intent('upload_part', upload=upload, offset=2, bytes=b'abc'))[:2],
                         ('refused', 'upload_too_large'))
        self.assertEqual((await self.intent('upload_part', upload=upload, offset=2, bytes=b'cd'))[:2],
                         ('refused', 'upload_missing'), 'переполненная загрузка выброшена')

    async def test_too_large_is_refused_at_start_with_a_warning(self):
        ceiling = self.server.uploads._ceiling
        self.assertEqual((await self.intent('upload_start', name='big.iso', hint=None, size=ceiling + 1))[:2],
                         ('refused', 'upload_too_large'))
        self.assertTrue(self.notifications(self.kernel, code='gui.chunk_upload_rejected'))

    async def test_window_total_is_limited(self):
        self.server.uploads._window_max = 10
        await self.done('upload_start', name='a', hint=None, size=6)
        self.assertEqual((await self.intent('upload_start', name='b', hint=None, size=5))[:3],
                         ('refused', 'upload_too_large', 'window'))
        await self.done('upload_start', name='c', hint=None, size=4)

    async def test_bad_arguments(self):
        self.assertEqual((await self.intent('upload_start', name='a', hint=None, size='10'))[:2],
                         ('refused', 'bad_command'))


class SessionsTest(UploadsCase):
    async def other_session(self):
        exchange = await self.open_stream()
        return exchange, self.hello_of(exchange)['session']

    async def test_foreign_session_does_not_see_the_upload(self):
        upload = (await self.done('upload_start', name='a.txt', hint=None, size=3))['upload']
        _, other = await self.other_session()
        mine = self.session
        self.session = other
        try:
            self.assertEqual((await self.intent('upload_part', upload=upload, offset=0, bytes=b'abc'))[:2],
                             ('refused', 'upload_missing'))
            self.assertEqual((await self.intent('send_message', activity=self.agent_id.value,
                                                chunks=[{'kind': 'upload', 'upload': upload}]))[:2],
                             ('refused', 'upload_missing'))
            await self.done('upload_discard', upload=upload)              # чужой выброс — тишина, загрузка жива
        finally:
            self.session = mine
        await self.done('upload_part', upload=upload, offset=0, bytes=b'abc')

    async def test_orphan_uploads_are_dropped_after_keep(self):
        upload = (await self.done('upload_start', name='a.txt', hint=None, size=3))['upload']
        session = self.broadcaster.sessions.try_get(self.session)[1]
        self.broadcaster.detach(session, session.outbox)                  # окно ушло: потока у сессии нет
        self.state.SETTINGS.uploads.keep_s = 1
        try:
            self.server.uploads.sweep()                                   # замечено сиротство
            self.server.uploads.sweep()
            self.assertEqual(self.server.uploads._uploads.size(), 1, 'срок ещё не вышел')
            await asyncio.sleep(1.1)
            self.server.uploads.sweep()
            self.assertEqual(self.server.uploads._uploads.size(), 0)
        finally:
            self.state.SETTINGS.uploads.keep_s = 300

    async def test_unfinished_upload_is_waited_then_refused(self):
        upload = (await self.done('upload_start', name='a.txt', hint=None, size=4))['upload']
        await self.done('upload_part', upload=upload, offset=0, bytes=b'ab')
        self.state.SETTINGS.uploads.wait_s = 1
        try:
            result = await self.result_of('send_message', activity=self.agent_id.value,
                                          chunks=[{'kind': 'upload', 'upload': upload}])
        finally:
            self.state.SETTINGS.uploads.wait_s = 60
        self.assertEqual((result['status'], result['reason']), ('refused', 'upload_incomplete'), result)

    async def test_message_waits_for_the_last_part(self):
        upload = (await self.done('upload_start', name='a.txt', hint='text/plain', size=4))['upload']
        await self.done('upload_part', upload=upload, offset=0, bytes=b'ab')
        status, reason, _, _ = await self.intent('send_message', activity=self.agent_id.value,
                                                 chunks=[{'kind': 'upload', 'upload': upload}])
        self.assertEqual((status, reason), ('accepted', None))
        request = self.counter
        await self.done('upload_part', upload=upload, offset=2, bytes=b'cd')
        for _ in range(200):
            await self.broadcaster.tick()
            if request in self.results():
                break
            await self.wait_for(lambda: request in self.results(), 0.02)
        self.assertEqual(self.results()[request]['status'], 'done', self.results().get(request))
        self.assertEqual(len(self.received_binaries(self.agent_id)), 1)
