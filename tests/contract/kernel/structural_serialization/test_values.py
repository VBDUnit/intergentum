# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11а §3.13: структурный слой универсален — укладывает и восстанавливает ЛЮБУЮ форму значения любой
вложенности (словари, списки, кортежи, множества, записи с сущностями внутри — чанками, сообщениями, метой),
сохраняя форму; кольцо ссылок (`a.Field1 = a; a.Field2 = b; b.Field = a`) — диагностируемая ошибка с путём, не
бесконечная рекурсия; общая ветка без кольца — законна; чужой тип — ошибка с путём; глубина ограничена."""
import datetime
import decimal

from kernel.entities.chunks import BinaryChunk, DetachedBinaryChunk, TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL, Meta
from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.record import Record
from kernel.serialization.structural import (LABEL_BINARY_CHUNK_BODY_REF, LABEL_BINARY_CHUNK_INLINE, LABEL_MESSAGE,
                                             LABEL_META, LABEL_TEXT_CHUNK, DetachedUnpackContext, KernelUnpackContext,
                                             PackContext, PackNeedsAsyncError, StructureError, UnsupportedValueError,
                                             ValueCycleError)
from tests.contract.kernel.structural_serialization._support import (COLD_SIZE, StructuralAsyncContractCase,
                                                                     StructuralContractCase, as_module, modes,
                                                                     payload)

UNREGISTERED_LABEL = 0x7F00


class _Foreign:
    """Чужой объект: не значение базового слоя и не сущность с зарегистрированным видом."""


class ValueShapesTest(StructuralContractCase):
    def test_nested_value_keeps_its_shape_and_entities_become_records(self):
        kernel = self.make_kernel_for_structures()
        first = self.hot_chunk(kernel, payload(300, 1), type_hint='image/png')
        second = self.hot_chunk(kernel, payload(200, 2))
        text = TextChunk('подпись')
        meta = Meta()
        with as_module('mod_x'):
            meta.set(AREA_SEMILOCAL, 'mod_x.tag', 'v')
        value = {'quality': 90, 'frames': [first, second], 'tags': ('a', text), 'meta': meta,
                 'misc': {('k', 1): decimal.Decimal('1.5'), 'when': datetime.datetime(2026, 1, 2, 3, 4, 5, 6)},
                 'set': frozenset({1, 2}), 'none': None, 'raw': Record(UNREGISTERED_LABEL, (1, [first]))}
        context = PackContext(modes(dedup_bodies=False), kernel=kernel)
        packed = context.pack_value_non_atomic(value)
        result = context.finish_non_atomic()
        # Форма та же; сущности — записи своих видов; элементарные значения — как есть.
        self.assertIs(type(packed), dict)
        self.assertEqual(packed['quality'], 90)
        self.assertIs(type(packed['frames']), list)
        self.assertEqual([r.label for r in packed['frames']], [LABEL_BINARY_CHUNK_INLINE, LABEL_BINARY_CHUNK_INLINE])
        self.assertIs(type(packed['tags']), tuple)
        self.assertEqual(packed['tags'][0], 'a')
        self.assertEqual(packed['tags'][1].label, LABEL_TEXT_CHUNK)
        self.assertEqual(packed['meta'].label, LABEL_META)
        self.assertEqual(packed['misc'], value['misc'])
        self.assertIs(type(packed['set']), frozenset)
        self.assertIsNone(packed['none'])
        self.assertEqual(packed['raw'].label, UNREGISTERED_LABEL, 'незарегистрированная запись — данные, остаётся записью')
        self.assertEqual(packed['raw'].fields[1][0].label, LABEL_BINARY_CHUNK_INLINE, 'а поля её обходятся')
        self.assertEqual(len(result.bodies), 0, 'без дедупликации тела — внутри записей')
        # Исходное значение не тронуто.
        self.assertIs(value['frames'][0], first)
        # Базовый слой принимает результат целиком; восстановление возвращает ту же форму с живыми сущностями.
        restored_values, _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((packed,)))
        restored = KernelUnpackContext(kernel).unpack_value_non_atomic(restored_values[0])
        self.assertIs(type(restored), dict)
        self.assertEqual(restored['quality'], 90)
        self.assertEqual([type(c) for c in restored['frames']], [BinaryChunk, BinaryChunk])
        self.assertEqual(bytes(restored['frames'][0].try_read_all_atomic(limit=300)), payload(300, 1))
        self.assertEqual(restored['frames'][0].type_hint, 'image/png')
        self.assertEqual(restored['frames'][0].id, first.id)
        self.assertIs(type(restored['tags']), tuple)
        self.assertIsInstance(restored['tags'][1], TextChunk)
        self.assertEqual(restored['tags'][1].text, 'подпись')
        self.assertIsInstance(restored['meta'], Meta)
        self.assertEqual(sorted((k.area, k.name, k.owner, v) for k, v in restored['meta'].all_pairs_raw()),
                         [(AREA_SEMILOCAL, 'mod_x.tag', 'mod_x', 'v')])
        self.assertEqual(restored['misc'], value['misc'])
        self.assertEqual(restored['set'], frozenset({1, 2}))
        self.assertIsInstance(restored['raw'], Record)
        self.assertIsInstance(restored['raw'].fields[1][0], BinaryChunk)
        self.assert_no_warnings(kernel)

    def test_elementary_value_passes_through_and_entity_at_root_is_a_record(self):
        kernel = self.make_kernel_for_structures()
        context = PackContext(modes(), kernel=kernel)
        self.assertEqual(context.pack_value_non_atomic(42), 42)
        self.assertEqual(context.pack_value_non_atomic([1, 'x', b'y']), [1, 'x', b'y'])
        self.assertEqual(context.pack_value_non_atomic(TextChunk('t')).label, LABEL_TEXT_CHUNK)
        unpack = KernelUnpackContext(kernel)
        self.assertEqual(unpack.unpack_value_non_atomic((1, {'a': {2, 3}})), (1, {'a': {2, 3}}))

    def test_message_inside_a_tuple_and_a_list_of_messages(self):
        kernel = self.make_kernel_for_structures()
        chunk = self.hot_chunk(kernel, payload(100, 3))
        messages = [Message((TextChunk('один'), chunk)), Message((TextChunk('два'),))]
        value = ('batch', messages, {'reply_to': messages[0]})
        context = PackContext(modes(dedup_bodies=False), kernel=kernel)
        packed = context.pack_value_non_atomic(value)
        context.finish_non_atomic()
        self.assertEqual([r.label for r in packed[1]], [LABEL_MESSAGE, LABEL_MESSAGE])
        self.assertEqual(packed[2]['reply_to'].label, LABEL_MESSAGE)
        restored = KernelUnpackContext(kernel).unpack_value_non_atomic(packed)
        self.assertEqual(restored[0], 'batch')
        self.assertEqual([type(m) for m in restored[1]], [Message, Message])
        self.assertEqual([c.text for c in restored[1][1].chunks_non_atomic()], ['два'])
        self.assertEqual(restored[2]['reply_to'].id, messages[0].id)
        self.assertEqual(restored[1][0].id, messages[0].id)
        self.assertEqual(bytes(restored[1][0].chunks_non_atomic()[1].try_read_all_atomic(limit=100)), payload(100, 3))

    def test_detached_receiver_restores_the_same_shape(self):
        kernel = self.make_kernel_for_structures()
        chunk = self.hot_chunk(kernel, payload(64, 4))
        context = PackContext(modes(), kernel=kernel)
        packed = context.pack_value_non_atomic({'frames': [chunk, chunk], 'n': (1, 2)})
        result = context.finish_non_atomic()
        unpack = DetachedUnpackContext()
        for body in result.bodies:
            unpack.feed_body_non_atomic(body)
        restored = unpack.unpack_value_non_atomic(packed)
        self.assertEqual(restored['n'], (1, 2))
        self.assertEqual([type(c) for c in restored['frames']], [DetachedBinaryChunk, DetachedBinaryChunk])
        self.assertEqual(bytes(restored['frames'][1].try_read_all_atomic(limit=64)), payload(64, 4))


class ValueCyclesTest(StructuralContractCase):
    def test_self_reference_is_a_diagnosable_error_with_a_path(self):
        kernel = self.make_kernel_for_structures()
        a = []
        a.append(a)
        context = PackContext(modes(), kernel=kernel)
        with self.assertRaises(ValueCycleError) as caught:
            context.pack_value_non_atomic({'x': a})
        self.assertIsInstance(caught.exception, StructureError)
        self.assertIn("['x'][0]", str(caught.exception))
        self.assertIn('кольцо', str(caught.exception))

    def test_architects_graph_a_a_b_a_is_refused_not_recursed(self):
        """a.Field1 = a; a.Field2 = b; b.Field = a — словарями."""
        kernel = self.make_kernel_for_structures()
        a, b = {}, {}
        a['Field1'] = a
        a['Field2'] = b
        b['Field'] = a
        context = PackContext(modes(), kernel=kernel)
        with self.assertRaises(ValueCycleError) as caught:
            context.pack_value_non_atomic(a)
        self.assertIn("['Field1']", str(caught.exception))
        with self.assertRaises(ValueCycleError) as caught:
            context.pack_value_non_atomic(b)
        self.assertIn("['Field']['Field1']", str(caught.exception), 'путь ведёт к месту замыкания кольца')
        # То же — через список и кортеж внутри.
        ring = [None]
        ring[0] = ({'k': ring},)
        with self.assertRaises(ValueCycleError):
            context.pack_value_non_atomic(ring)
        # Восстановитель — та же защита.
        with self.assertRaises(ValueCycleError):
            KernelUnpackContext(kernel).unpack_value_non_atomic(a)
        with self.assertRaises(ValueCycleError):
            DetachedUnpackContext().unpack_value_non_atomic(ring)

    def test_shared_branch_without_a_ring_is_legal_and_deduplicated(self):
        kernel = self.make_kernel_for_structures()
        chunk = self.hot_chunk(kernel, payload(80, 5))
        shared = [chunk, 'x']
        value = {'left': shared, 'right': shared, 'again': [shared, (shared,)]}
        context = PackContext(modes(), kernel=kernel)
        packed = context.pack_value_non_atomic(value)
        result = context.finish_non_atomic()
        records = (packed['left'][0], packed['right'][0], packed['again'][0][0], packed['again'][1][0][0])
        self.assertEqual([r.label for r in records], [LABEL_BINARY_CHUNK_BODY_REF] * 4, 'дедупликация: тело — записью тела')
        self.assertEqual({r.fields[5] for r in records}, {1}, 'все четыре вхождения — одна запись тела')
        self.assertEqual(len(result.bodies), 1)
        unpack = KernelUnpackContext(kernel)
        for body in result.bodies:
            unpack.feed_body_non_atomic(body)
        restored = unpack.unpack_value_non_atomic(packed)
        self.assertEqual(bytes(restored['again'][1][0][0].try_read_all_atomic(limit=80)), payload(80, 5))

    def test_depth_beyond_the_limit_is_an_error_not_a_crash(self):
        kernel = self.make_kernel_for_structures()
        deep = 'leaf'
        for _ in range(200):
            deep = [deep]
        context = PackContext(modes(), kernel=kernel)
        with self.assertRaises(StructureError) as caught:
            context.pack_value_non_atomic(deep)
        self.assertNotIsInstance(caught.exception, ValueCycleError)
        self.assertIn('глубже предела', str(caught.exception))
        with self.assertRaises(StructureError):
            KernelUnpackContext(kernel).unpack_value_non_atomic(deep)


class ValueForeignTypesTest(StructuralContractCase):
    def test_foreign_object_is_refused_with_its_path_and_type(self):
        kernel = self.make_kernel_for_structures()
        context = PackContext(modes(), kernel=kernel)
        with self.assertRaises(UnsupportedValueError) as caught:
            context.pack_value_non_atomic({'job': [1, {'arg': _Foreign()}]})
        self.assertIsInstance(caught.exception, StructureError)
        self.assertIn("['job'][1]['arg']", str(caught.exception))
        self.assertIn('_Foreign', str(caught.exception))
        with self.assertRaises(UnsupportedValueError) as caught:
            KernelUnpackContext(kernel).unpack_value_non_atomic([_Foreign()])
        self.assertIn('[0]', str(caught.exception))
        # Запись с меткой, которой нет в реестре, — данные для обоих направлений, не ошибка.
        plain = Record(UNREGISTERED_LABEL, (1, 'x'))
        self.assertEqual(context.pack_value_non_atomic([plain]), [plain])
        self.assertEqual(KernelUnpackContext(kernel).unpack_value_non_atomic([plain]), [plain])

    def test_closed_context_refuses_values(self):
        kernel = self.make_kernel_for_structures()
        context = PackContext(modes(), kernel=kernel)
        context.finish_non_atomic()
        with self.assertRaises(StructureError):
            context.pack_value_non_atomic([1])


class ValueAsyncTest(StructuralAsyncContractCase):
    async def test_cold_body_inside_a_value_needs_the_async_walk(self):
        kernel = self.make_kernel_for_structures()
        cold = await self.cold_chunk(kernel, seed=6)
        hot = self.hot_chunk(kernel, payload(50, 7))
        value = {'frames': [hot, cold], 'msg': Message((cold,))}
        context = PackContext(modes(), kernel=kernel)
        with self.assertRaises(PackNeedsAsyncError):
            context.pack_value_non_atomic(value)
        packed = await context.pack_value_async(value)
        result = context.finish_non_atomic()
        cold_records = (packed['frames'][1], packed['msg'].fields[-1][0])
        self.assertEqual([r.label for r in cold_records], [LABEL_BINARY_CHUNK_BODY_REF] * 2)
        self.assertEqual(cold_records[0].fields[5], cold_records[1].fields[5], 'тело холодного уехало один раз')
        self.assertEqual(len(result.bodies), 2, 'горячее и холодное — по записи тела')
        unpack = KernelUnpackContext(kernel)
        for body in result.bodies:
            unpack.feed_body_non_atomic(body)
        restored = await unpack.unpack_value_async(packed)
        self.assertEqual(bytes(await restored['frames'][1].read_all_async()), payload(COLD_SIZE, 6))
        self.assertEqual(bytes(await restored['msg'].chunks_non_atomic()[0].read_all_async()), payload(COLD_SIZE, 6))
        a = [1]
        a.append({'me': a})
        with self.assertRaises(ValueCycleError):
            await context.__class__(modes(), kernel=kernel).pack_value_async(a)
        with self.assertRaises(ValueCycleError):
            await unpack.unpack_value_async(a)
        self.assert_no_warnings(kernel)
