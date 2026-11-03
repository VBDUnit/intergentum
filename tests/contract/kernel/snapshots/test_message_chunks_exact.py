# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Загрузка снимка восстанавливает сообщение ровно таким, каким оно было в момент снимка (решение владельца 03.11;
канон 090 §1.1: идентификаторы сохраняются): те же чанки, в том же порядке, с тем же текстом, подсказкой, расширением,
метой и идентификаторами — и через I-кадр, и через хвост P. Регрессия: ответ тула `calculate` — чанк значения с метой
`script_output`, следом чанк оформления без меты — после загрузки слипался в один чанк с метой первого."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase, as_module, world_view


def _tagged(text, value):
    chunk = TextChunk(text)
    chunk.meta.set(AREA_GLOBAL, 'script_output', value)
    return chunk


def _answer():
    """Сообщение формы ответа `calculate`: значение (мета), заголовок (без меты), вывод (мета), напоминание (без)."""
    return Message((_tagged('a\nb', 'value'), TextChunk('Вывод скрипта:'), _tagged('out', 'stdout'),
                    TextChunk('Напоминание.'), TextChunk('ещё')))


def _shape(kernel, activity_id, message_id):
    message = kernel.activities.kernel_get_message_atomic(activity_id, message_id)
    return [(chunk.id.value, chunk.text, chunk.type_hint, chunk.extension,
             tuple(sorted((key.area, key.name, key.owner, value) for key, value in chunk.meta.all_value_pairs_raw())))
            for chunk in message.chunks_non_atomic()]


class MessageChunksExactTest(SnapshotsAsyncContractCase):
    async def test_i_frame_keeps_every_chunk(self):
        kernel = self.make_snapshot_kernel()
        _room, root_id = self.room(kernel)
        with as_module('tester'):
            message_id = kernel.activities.kernel_add_message_atomic(root_id, _answer())
        before = _shape(kernel, root_id, message_id)
        self.assertEqual(len(before), 5)
        frame = self.snapshot_i(kernel)
        expected = world_view(frame)
        await self.load_world(kernel, frame)
        self.assertEqual(_shape(kernel, root_id, message_id), before)
        self.assertEqual(world_view(self.snapshot_i(kernel)), expected)
        self.assert_no_warnings(kernel)

    async def test_p_tail_keeps_every_chunk(self):
        kernel = self.make_snapshot_kernel()
        _room, root_id = self.room(kernel)
        first = self.add(kernel, root_id, 'раз')
        context = self.context(kernel, notifications=False)
        base = context.capture_frame()
        with as_module('tester'):
            added = kernel.activities.kernel_add_message_atomic(root_id, _answer())
            for chunk in (_tagged('x', 'value'), TextChunk('y')):
                kernel.activities.kernel_append_chunk_atomic(root_id, first, chunk)
        tail = context.try_capture_p_frame()
        self.release(kernel, context)
        before = (_shape(kernel, root_id, added), _shape(kernel, root_id, first))
        expected = world_view(self.snapshot_i(kernel))
        await self.load_world(kernel, base, (tail,))
        self.assertEqual((_shape(kernel, root_id, added), _shape(kernel, root_id, first)), before)
        self.assertEqual(world_view(self.snapshot_i(kernel)), expected)
        self.assert_no_warnings(kernel)
