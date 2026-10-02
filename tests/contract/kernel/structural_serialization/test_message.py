# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11а §3.9: сообщение — идентификатор, автор, время (микросекунды, `datetime`), поколение, мета и чанки в
порядке следования — round-trip точный; сообщение вне ленты — без времени; без режима сохранения — новые
идентификаторы."""
import datetime

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.message import Message, ServiceAuthor
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.structural import LABEL_MESSAGE, KernelUnpackContext, PackContext
from tests.contract.kernel.structural_serialization._support import (StructuralAsyncContractCase, as_module, modes,
                                                                     payload)


class MessageTest(StructuralAsyncContractCase):
    async def test_message_in_a_feed_round_trips_exactly(self):
        kernel = self.make_kernel_for_structures()
        _, root = self.room(kernel)
        hot = self.hot_chunk(kernel, payload(100, 40), type_hint='image/png')
        cold = await self.cold_chunk(kernel, seed=41)
        with as_module('mod_m'):
            message_id = kernel.activities.kernel_add_message_atomic(
                root, Message((TextChunk('a'), hot, TextChunk('b'), cold), author=ServiceAuthor.STDIN))
            message = kernel.activities.kernel_get_message_atomic(root, message_id)
            message.meta.set(AREA_SEMILOCAL, 'mod_m.kind', 'note')
        generation = message.change_counter
        context = PackContext(modes(dedup_bodies=True), kernel=kernel)
        record = await context.pack_message_async(message)
        result = context.finish_non_atomic()
        self.assertEqual(record.label, LABEL_MESSAGE)
        values, _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic(result.bodies + (record,)))
        unpack = KernelUnpackContext(kernel)
        for body in values[:-1]:
            unpack.feed_body_non_atomic(body)
        restored = unpack.unpack_non_atomic(values[-1])
        self.assertIsInstance(restored, Message)
        self.assertEqual(restored.id, message.id)
        self.assertEqual(restored.author, ServiceAuthor.STDIN)
        self.assertIsInstance(restored.time, datetime.datetime)
        self.assertEqual(restored.time, message.time)
        self.assertEqual(restored.meta.all_pairs_raw(), message.meta.all_pairs_raw())
        chunks = restored.chunks_non_atomic()
        self.assertEqual([type(c).__name__ for c in chunks], ['TextChunk', 'BinaryChunk', 'TextChunk', 'BinaryChunk'])
        self.assertEqual([c.id for c in chunks], [c.id for c in message.chunks_non_atomic()])
        self.assertEqual(chunks[0].text, 'a')
        self.assertEqual(bytes(chunks[1].try_read_all_atomic()), payload(100, 40))
        self.assertEqual(bytes(await chunks[3].read_all_async()), payload(1000, 41))
        self.assertIsNone(restored.activity_id, 'восстановленное сообщение не лежит ни в какой ленте')
        self.assertEqual(record.fields[record.fields.index(generation)], generation, 'поколение едет данными')
        self.assert_no_warnings(kernel)

    async def test_message_outside_a_feed_has_no_time_and_activity_author_is_an_identifier(self):
        kernel = self.make_kernel_for_structures()
        _, root = self.room(kernel)
        message = Message((TextChunk('x'),), author=root)
        context = PackContext(modes(), kernel=kernel)
        record = await context.pack_message_async(message)
        restored = KernelUnpackContext(kernel).unpack_non_atomic(record)
        self.assertIsNone(restored.time)
        self.assertEqual(restored.author, root)
        self.assertIs(type(restored.author), type(root))
        none_author = KernelUnpackContext(kernel).unpack_non_atomic(
            await PackContext(modes(), kernel=kernel).pack_message_async(Message((TextChunk('y'),))))
        self.assertIsNone(none_author.author)

    async def test_without_keep_ids_message_and_chunks_get_fresh_identifiers(self):
        kernel = self.make_kernel_for_structures()
        hot = self.hot_chunk(kernel, b'body')
        message = Message((TextChunk('t'), hot))
        context = PackContext(modes(keep_ids=False), kernel=kernel)
        record = await context.pack_message_async(message)
        values, _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic(context.finish_non_atomic().bodies + (record,)))
        unpack = KernelUnpackContext(kernel)
        for body in values[:-1]:
            unpack.feed_body_non_atomic(body)
        restored = unpack.unpack_non_atomic(values[-1])
        self.assertNotEqual(restored.id, message.id)
        self.assertNotEqual(restored.chunks_non_atomic()[1].id, hot.id)
        self.assertIsInstance(restored.chunks_non_atomic()[1], BinaryChunk)
        self.assertEqual(bytes(restored.chunks_non_atomic()[1].try_read_all_atomic()), b'body')
