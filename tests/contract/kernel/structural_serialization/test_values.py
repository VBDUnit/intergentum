# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11а §3.13: структурный слой универсален — укладывает и восстанавливает ЛЮБУЮ форму значения любой
вложенности (словари, списки, кортежи, множества, записи с сущностями внутри — чанками, сообщениями, метой),
сохраняя форму и ИДЕНТИЧНОСТЬ: объект, встреченный дважды, едет один раз и ссылкой, а восстанавливается одним
объектом; кольца ссылок любой топологии (`a.Field1 = a; a.Field2 = b; b.Field = a`, кольцо через кортеж и
список) восстанавливаются как есть; чужой тип — ошибка с путём; глубина ограничена; значение без повторов
укладывается байт-в-байт как прежде."""
import datetime
import decimal

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.entities.message import Message
from kernel.entities.meta import DOOR_DETACHED, AREA_SEMILOCAL, Meta
from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.record import Record
from kernel.serialization.structural import (LABEL_BINARY_CHUNK_BODY_REF, LABEL_BINARY_CHUNK_INLINE, LABEL_MESSAGE,
                                             LABEL_META, LABEL_OBJECT_LINK, LABEL_SHARED_OBJECT, LABEL_TEXT_CHUNK,
                                             DetachedUnpackContext, KernelUnpackContext, PackContext,
                                             PackNeedsAsyncError, StructureError, UnsupportedValueError,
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
        meta = Meta(DOOR_DETACHED)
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
        self.assertEqual(packed['frames'][0].label, LABEL_SHARED_OBJECT, 'первый чанк встречается дважды — общий объект')
        self.assertEqual(packed['frames'][0].fields[2].label, LABEL_BINARY_CHUNK_INLINE)
        self.assertEqual(packed['frames'][1].label, LABEL_BINARY_CHUNK_INLINE)
        self.assertIs(type(packed['tags']), tuple)
        self.assertEqual(packed['tags'][0], 'a')
        self.assertEqual(packed['tags'][1].label, LABEL_TEXT_CHUNK)
        self.assertEqual(packed['meta'].label, LABEL_META)
        self.assertEqual(packed['misc'], value['misc'])
        self.assertIs(type(packed['set']), frozenset)
        self.assertIsNone(packed['none'])
        self.assertEqual(packed['raw'].label, UNREGISTERED_LABEL, 'незарегистрированная запись — данные, остаётся записью')
        self.assertEqual(packed['raw'].fields[1][0].label, LABEL_OBJECT_LINK, 'а поля её обходятся: тот же чанк — ссылка')
        self.assertEqual(len(result.bodies), 0, 'без дедупликации тела — внутри записей')
        # Исходное значение не тронуто.
        self.assertIs(value['frames'][0], first)
        # Базовый слой принимает результат целиком; восстановление возвращает ту же форму с живыми сущностями.
        restored_values, _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((packed,)))
        restored = KernelUnpackContext(kernel).unpack_value_non_atomic(restored_values[0])
        self.assertIs(type(restored), dict)
        self.assertEqual(restored['quality'], 90)
        self.assertEqual([type(c) for c in restored['frames']], [BinaryChunk, BinaryChunk])
        self.assertEqual(bytes(restored['frames'][0].try_read_all(limit=300)), payload(300, 1))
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
        self.assertIs(restored['raw'].fields[1][0], restored['frames'][0], 'один чанк — один объект')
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
        self.assertEqual([r.label for r in packed[1]], [LABEL_SHARED_OBJECT, LABEL_MESSAGE])
        self.assertEqual(packed[1][0].fields[2].label, LABEL_MESSAGE)
        self.assertEqual(packed[2]['reply_to'].label, LABEL_OBJECT_LINK)
        restored = KernelUnpackContext(kernel).unpack_value_non_atomic(packed)
        self.assertEqual(restored[0], 'batch')
        self.assertEqual([type(m) for m in restored[1]], [Message, Message])
        self.assertEqual([c.text for c in restored[1][1].chunks_non_atomic()], ['два'])
        self.assertIs(restored[2]['reply_to'], restored[1][0], 'одно сообщение — один объект')
        self.assertEqual(restored[1][0].id, messages[0].id)
        self.assertEqual(bytes(restored[1][0].chunks_non_atomic()[1].try_read_all(limit=100)), payload(100, 3))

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
        self.assertEqual(bytes(restored['frames'][1].try_read_all(limit=64)), payload(64, 4))


class ValueIdentityAndCyclesTest(StructuralContractCase):
    def test_self_reference_round_trips_as_the_same_object(self):
        kernel = self.make_kernel_for_structures()
        a = []
        a.append(a)
        context = PackContext(modes(), kernel=kernel)
        packed = context.pack_value_non_atomic({'x': a})
        self.assertEqual(packed['x'].label, LABEL_SHARED_OBJECT, 'первое вхождение — общий объект с номером')
        self.assertEqual(packed['x'].fields[2][0].label, LABEL_OBJECT_LINK, 'повтор — ссылка на номер')
        self.assertEqual(packed['x'].fields[1], packed['x'].fields[2][0].fields[1], 'ссылка указывает на тот же номер')
        restored_values, _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((packed,)))
        restored = KernelUnpackContext(kernel).unpack_value_non_atomic(restored_values[0])
        self.assertIs(type(restored['x']), list)
        self.assertIs(restored['x'][0], restored['x'])

    def test_architects_graph_a_a_b_a_round_trips_with_identity(self):
        """a.Field1 = a; a.Field2 = b; b.Field = a — словарями; с обеих точек входа."""
        kernel = self.make_kernel_for_structures()
        a, b = {'name': 'a'}, {'name': 'b'}
        a['Field1'] = a
        a['Field2'] = b
        b['Field'] = a
        for root, check in ((a, lambda r: (r['Field1'] is r, r['Field2']['Field'] is r, r['Field2']['name'] == 'b')),
                            (b, lambda r: (r['Field']['Field2'] is r, r['Field']['Field1'] is r['Field'],
                                           r['Field']['name'] == 'a'))):
            for unpack in (KernelUnpackContext(kernel), DetachedUnpackContext()):
                context = PackContext(modes(), kernel=kernel)
                packed = context.pack_value_non_atomic(root)
                restored_values, _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((packed,)))
                restored = unpack.unpack_value_non_atomic(restored_values[0])
                self.assertEqual(check(restored), (True, True, True))
        # Исходный граф не тронут.
        self.assertIs(a['Field1'], a)
        self.assertIs(b['Field'], a)

    def test_rings_through_immutable_containers_round_trip(self):
        """Кольца, которые Python собрать может, собирает и получатель: кортеж → список → кортеж → …"""
        kernel = self.make_kernel_for_structures()
        # ring = [({'k': ring},)]
        ring = [None]
        ring[0] = ({'k': ring},)
        # T = (M,), M = [C], C = (T,) — вход с неизменяемого, назад через неизменяемый.
        m = []
        t = (m,)
        c = (t, 'c')
        m.append(c)
        # Запись пользователя в кольце: rec = Record(L, (l,)), l = [rec].
        l = []
        rec = Record(UNREGISTERED_LABEL, (l, 7))
        l.append(rec)
        for root, check in ((ring, lambda r: r[0][0]['k'] is r),
                            (t, lambda r: r[0][0][0] is r and r[0][0][1] == 'c' and type(r[0][0]) is tuple),
                            (m, lambda r: r[0][0][0] is r),
                            (rec, lambda r: isinstance(r, Record) and r.fields[0][0] is r and r.fields[1] == 7),
                            ({'t': t, 'm': m}, lambda r: r['t'][0] is r['m'] and r['m'][0][0] is r['t'])):
            context = PackContext(modes(), kernel=kernel)
            packed = context.pack_value_non_atomic(root)
            restored_values, _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((packed,)))
            restored = KernelUnpackContext(kernel).unpack_value_non_atomic(restored_values[0])
            self.assertTrue(check(restored), f'топология не восстановилась: {root!r:.80}')

    def test_shared_branch_stays_shared_and_entities_restore_once(self):
        kernel = self.make_kernel_for_structures()
        chunk = self.hot_chunk(kernel, payload(80, 5))
        other = self.hot_chunk(kernel, payload(80, 5))        # другой объект на равном теле
        shared = [chunk, 'x']
        message = Message((chunk, TextChunk('m')))
        value = {'left': shared, 'right': shared, 'again': [shared, (shared,)], 'solo': chunk, 'twin': other,
                 'msg': message, 'msg2': message}
        context = PackContext(modes(), kernel=kernel)
        packed = context.pack_value_non_atomic(value)
        result = context.finish_non_atomic()
        self.assertEqual(packed['left'].label, LABEL_SHARED_OBJECT)
        self.assertEqual(packed['right'].label, LABEL_OBJECT_LINK)
        self.assertEqual(packed['left'].fields[2][0].label, LABEL_SHARED_OBJECT, 'чанк внутри общего списка — общий')
        self.assertEqual(packed['solo'].label, LABEL_OBJECT_LINK, 'тот же чанк снаружи — ссылка')
        self.assertEqual(packed['twin'].label, LABEL_BINARY_CHUNK_BODY_REF, 'другой объект — своя запись')
        self.assertEqual(packed['msg'].label, LABEL_SHARED_OBJECT)
        self.assertEqual(packed['msg'].fields[2].label, LABEL_MESSAGE)
        self.assertEqual(packed['msg'].fields[2].fields[-1][0].label, LABEL_OBJECT_LINK, 'чанк в сообщении — та же ссылка')
        self.assertEqual(packed['msg2'].label, LABEL_OBJECT_LINK)
        self.assertEqual(len(result.bodies), 2, 'дедупликация тел — по знаку тела: у двух чанков с равными байтами тела разные')
        unpack = KernelUnpackContext(kernel)
        for body in result.bodies:
            unpack.feed_body_non_atomic(body)
        restored_values, _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((packed,)))
        restored = unpack.unpack_value_non_atomic(restored_values[0])
        self.assertIs(restored['left'], restored['right'])
        self.assertIs(restored['again'][1][0], restored['left'])
        self.assertIs(restored['left'][0], restored['solo'])
        self.assertIsNot(restored['twin'], restored['solo'])
        self.assertIs(restored['msg'], restored['msg2'])
        self.assertIs(restored['msg'].chunks_non_atomic()[0], restored['solo'], 'один чанк — один объект, один id')
        self.assertEqual(restored['solo'].id, chunk.id)
        self.assertEqual(bytes(restored['again'][1][0][0].try_read_all(limit=80)), payload(80, 5))
        self.assert_no_warnings(kernel)

    def test_value_without_repeats_packs_as_before_and_deterministically(self):
        kernel = self.make_kernel_for_structures()
        text = TextChunk('t')
        value = {'a': [1, 2, (3, 4)], 'b': text, 'c': {'d': frozenset({5})}}
        first = PackContext(modes(), kernel=kernel).pack_value_non_atomic(value)
        second = PackContext(modes(), kernel=kernel).pack_value_non_atomic(value)
        self.assertEqual(kernel_serialize_non_atomic((first,)), kernel_serialize_non_atomic((second,)))
        self.assertEqual(first['b'].label, LABEL_TEXT_CHUNK, 'без повторов служебных записей нет')
        self.assertEqual(first['a'], [1, 2, (3, 4)])

    def test_unbuildable_ring_from_hand_made_records_is_a_diagnosable_error(self):
        """Кольцо целиком из неизменяемых контейнеров Python собрать не может — такое приходит только из чужих
        данных; получатель даёт `ValueCycleError` с путём, не падает."""
        kernel = self.make_kernel_for_structures()
        link = Record(LABEL_OBJECT_LINK, (1, 0))
        shared = Record(LABEL_SHARED_OBJECT, (1, 0, (link,)))
        with self.assertRaises(ValueCycleError) as caught:
            KernelUnpackContext(kernel).unpack_value_non_atomic({'x': shared})
        self.assertIsInstance(caught.exception, StructureError)
        self.assertIn("['x']", str(caught.exception))
        with self.assertRaises(StructureError):
            DetachedUnpackContext().unpack_value_non_atomic([Record(LABEL_OBJECT_LINK, (1, 9))])   # ссылка в никуда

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
        self.assertEqual(packed['frames'][1].label, LABEL_SHARED_OBJECT, 'холодный чанк встречается дважды')
        self.assertEqual(packed['frames'][1].fields[2].label, LABEL_BINARY_CHUNK_BODY_REF)
        self.assertEqual(packed['msg'].fields[-1][0].label, LABEL_OBJECT_LINK, 'в сообщении — ссылка на тот же объект')
        self.assertEqual(len(result.bodies), 2, 'горячее и холодное — по записи тела, холодное читалось один раз')
        unpack = KernelUnpackContext(kernel)
        for body in result.bodies:
            unpack.feed_body_non_atomic(body)
        restored = await unpack.unpack_value_async(packed)
        self.assertEqual(bytes(await restored['frames'][1].read_all_async()), payload(COLD_SIZE, 6))
        self.assertEqual(bytes(await restored['msg'].chunks_non_atomic()[0].read_all_async()), payload(COLD_SIZE, 6))
        self.assertIs(restored['frames'][1], restored['msg'].chunks_non_atomic()[0], 'один холодный чанк — один объект')
        a = [1]
        a.append({'me': a, 'cold': cold})
        again = PackContext(modes(), kernel=kernel)
        packed = await again.pack_value_async(a)
        bodies = again.finish_non_atomic().bodies
        unpack = KernelUnpackContext(kernel)
        for body in bodies:
            unpack.feed_body_non_atomic(body)
        restored = await unpack.unpack_value_async(packed)
        self.assertIs(restored[1]['me'], restored)
        self.assertEqual(bytes(await restored[1]['cold'].read_all_async()), payload(COLD_SIZE, 6))
        self.assert_no_warnings(kernel)


class ValueWalkEdgesTest(StructuralAsyncContractCase):
    """ТЗ 1.15ж, пакет 4.5 (SER-01, SER-04, SER-06, SER-09): общий кортеж или frozenset в позиции ключа словаря и
    элемента множества едет телом, не служебной записью (запись ключом быть не может); подклассы контейнеров —
    чужой тип, не «не собирается»; представление памяти не байтового формата — байтами по `nbytes`; слепок
    глобальных — только кортеж пар."""

    @staticmethod
    def _round_trip(value):
        from kernel.serialization.structural import RECIPIENT_PROCESS_WITHOUT_KERNEL
        context = PackContext(modes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL))
        packed = context.pack_value_non_atomic(value)
        context.finish_non_atomic()
        (block,), _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((packed,)))
        return DetachedUnpackContext().unpack_value_non_atomic(block)

    def test_shared_hashable_containers_as_keys_and_set_elements(self):
        k = ('a', 1)
        nested = (k, frozenset({k}))
        for value in ({k: k}, {k: 1, 'x': [k]}, [{k}, k], {(): 1, 'e': ()}, {nested: nested, 'n': [nested]},
                      {frozenset({k}): k, 'f': frozenset({k})}):
            with self.subTest(value=value):
                self.assertEqual(self._round_trip(value), value)
        back = self._round_trip([k, {k: 'v'}, k])
        self.assertIs(back[0], back[2], 'вне позиции ключа идентичность общего кортежа сохраняется')

    def test_container_subclasses_are_foreign_types(self):
        import collections
        from kernel.serialization.structural import UnsupportedValueError
        point = collections.namedtuple('Point', 'x y')
        for value in (point(19, 92), [point(9, 5)], {'p': point(1, 2)}):
            with self.subTest(value=value):
                with self.assertRaises(UnsupportedValueError) as caught:
                    self._round_trip(value)
                self.assertIn('Point', str(caught.exception))

    def test_memoryview_of_any_format_travels_as_its_bytes(self):
        import array
        for count in (10, 20000):
            with self.subTest(count=count):
                view = memoryview(array.array('i', range(count)))
                (back,), _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((view,)))
                self.assertEqual(back, view.tobytes())
        grid = memoryview(bytes(range(12))).cast('B', (3, 4))
        (back,), _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((grid,)))
        self.assertEqual(back, bytes(range(12)))
        strided = memoryview(bytes(range(20)))[::2]
        (back,), _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((strided,)))
        self.assertEqual(back, bytes(range(0, 20, 2)))

    def test_globals_snapshot_takes_only_a_tuple_of_pairs(self):
        from kernel.channels.kinds import GlobalsSnapshot
        self.assertEqual(GlobalsSnapshot((('a', 1),)).pairs, (('a', 1),))
        with self.assertRaises(TypeError):
            GlobalsSnapshot([('a', 1)])
