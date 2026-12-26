# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui: правка и удаление сообщения из окна (решение владельца 12.11; `server/edits.py`).

Окно печатает вызов `edit_message_interroom` / `delete_message_interroom` лентой GUI-активности; права — из
`.gui/rights/messages.yaml` модуля gui. Проверяется: новое содержимое по порядку частей (текст — вложение — текст —
новая загрузка); текст наследует мету исходного чанка (размышление остаётся размышлением); вложение — тот же блок
байт; число чанков не то — «сообщение изменилось», вызова нет; сообщения нет — отказ; тул отказал (защищённая мета) —
`refused` с текстом тула; удаление; повтор одного вложения — разные видимые имена в вызове."""
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.entities.message import Message
from tests.stand.gui._support import as_module
from tests.stand.gui.test_uploads_stand import UploadsCase

THINKING_OWNER = 'tester'


class EditCase(UploadsCase):
    def put(self, *chunks, meta=()):
        """Сообщение агента в его ленту → id сообщения."""
        message = Message(tuple(chunks), author=self.agent_id)
        with as_module('tester'):
            for area, name, value in meta:
                message.meta.set(area, name, value)
            return self.kernel.activities.kernel_add_message_atomic(self.agent_id, message)

    def message(self, mid):
        return self.kernel.activities.kernel_get_message_atomic(self.agent_id, mid)

    async def edit(self, mid, chunks, count=None):
        args = dict(activity=self.agent_id.value, message=mid.value, chunks=chunks)
        if count is not None:
            args['count'] = count
        return await self.result_of('edit_message', **args)


class EditTest(EditCase):
    async def test_new_content_in_order_with_inherited_meta(self):
        thinking = TextChunk('думаю')
        with as_module(THINKING_OWNER):
            thinking.meta.set(AREA_SEMILOCAL, 'inference.field', 'thinking')
        picture = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'\x89PNG..', type_hint='image/png',
                                                                                      extension='png')
        mid = self.put(thinking, TextChunk('ответ'), picture)
        upload = await self.upload(b'new bytes', name='new.bin', hint=None, parts=1)
        result = await self.edit(mid, [
            {'kind': 'text', 'text': 'думаю иначе', 'from': 0},
            {'kind': 'text', 'text': 'до картинки', 'from': 1},
            {'kind': 'chunk', 'index': 2, 'id': picture.id.value},
            {'kind': 'text', 'text': 'после'},
            {'kind': 'upload', 'upload': upload},
        ], count=3)
        self.assertEqual((result['status'], result['reason']), ('done', None), result)
        self.assertEqual(self.calls()[-1].chunks[0].text.split('\n')[0], 'tool: edit_message_interroom')
        chunks = self.message(mid).chunks_non_atomic()
        self.assertEqual([type(chunk).__name__ for chunk in chunks],
                         ['TextChunk', 'TextChunk', 'BinaryChunk', 'TextChunk', 'BinaryChunk'])
        self.assertEqual([chunk.text for chunk in chunks if isinstance(chunk, TextChunk)],
                         ['думаю иначе', 'до картинки', 'после'])
        self.assertEqual(chunks[0].meta.find_visible('inference.field'), (True, 'thinking'),
                         'размышление остаётся размышлением: мета переехала копией')
        self.assertEqual(chunks[2].visible_name, picture.visible_name, 'вложение — с прежним именем')
        self.assertEqual(bytes(await chunks[2].read_all_async()), b'\x89PNG..')
        self.assertEqual(bytes(await chunks[4].read_all_async()), b'new bytes')

    async def test_repeated_attachment_keeps_identity_in_the_call(self):
        picture = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'abc', extension='bin')
        mid = self.put(TextChunk('x'), picture)
        result = await self.edit(mid, [{'kind': 'chunk', 'index': 1}, {'kind': 'chunk', 'index': 1}], count=2)
        self.assertEqual(result['status'], 'done', result)
        call = self.calls()[-1]
        for chunks in (call.chunks, self.message(mid).chunks_non_atomic()):
            pictures = [c for c in chunks if isinstance(c, BinaryChunk)]
            self.assertEqual(len(pictures), 2)
            for repeated in pictures:
                self.assertIs(repeated, picture)

    async def test_changed_message_is_refused_before_the_call(self):
        mid = self.put(TextChunk('a'), TextChunk('b'))
        before = len(self.calls())
        result = await self.edit(mid, [{'kind': 'text', 'text': 'z', 'from': 0}], count=1)
        self.assertEqual((result['status'], result['reason']), ('refused', 'message_changed'), result)
        self.assertEqual(len(self.calls()), before, 'вызова не было')
        self.assertEqual([c.text for c in self.message(mid).chunks_non_atomic()], ['a', 'b'])

    async def test_missing_message_and_empty_edit(self):
        mid = self.put(TextChunk('a'))
        self.assertEqual((await self.intent('edit_message', activity=self.agent_id.value, message=mid.value,
                                            chunks=[]))[:2], ('refused', 'empty_message'))
        await self.result_of('delete_message', activity=self.agent_id.value, message=mid.value)
        result = await self.edit(mid, [{'kind': 'text', 'text': 'z'}])
        self.assertEqual((result['status'], result['reason']), ('refused', 'message_gone'), result)

    async def test_tool_refusal_is_a_refusal_with_its_text(self):
        mid = self.put(TextChunk('right'), meta=((AREA_GLOBAL, 'pinned_here', 'x'),))
        basic = __import__('modules.basic_tools.state', fromlist=['PROTECTED'])
        saved = basic.PROTECTED
        basic.PROTECTED = (('pinned_here', False),)   # защищённые ключи — настройка базовых тулов
        try:
            result = await self.edit(mid, [{'kind': 'text', 'text': 'z', 'from': 0}])
        finally:
            basic.PROTECTED = saved
        self.assertEqual((result['status'], result['reason']), ('refused', 'edit_refused'), result)
        self.assertTrue(result['text'], 'текст отказа тула')
        self.assertEqual([c.text for c in self.message(mid).chunks_non_atomic()], ['right'])


class DeleteTest(EditCase):
    async def test_delete_removes_the_message(self):
        mid = self.put(TextChunk('прощай'))
        result = await self.result_of('delete_message', activity=self.agent_id.value, message=mid.value)
        self.assertEqual((result['status'], result['reason']), ('done', None), result)
        self.assertEqual(self.calls()[-1].chunks[0].text.split('\n')[0], 'tool: delete_message_interroom')
        self.assertNotIn('прощай', self.bodies(self.kernel, self.agent_id))
