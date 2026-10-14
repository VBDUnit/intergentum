# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11б §4.3–§4.5: нативный протокол — одна единица равна одному блоку 078 (род, записи тел, нагрузка);
сообщение едет целиком с метой, идентификаторами, подсказками и расширениями; объект любой формы 11а с памятью
объектов; поток режется по конверту 078 при любой нарезке; порча — ошибка протокола без ресинхронизации, потолок
размера — по заголовку до выделения памяти."""
import tracemalloc

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.entities.identifiers import MessageId
from kernel.entities.message import Message, ServiceAuthor
from kernel.entities.meta import AREA_GLOBAL, AREA_LOCAL, AREA_SEMILOCAL
from kernel.serialization import format as fmt
from kernel.serialization import kernel_deserialize_non_atomic
from kernel.serialization.record import Record
from kernel.serialization.structural import (BODY_FILE_REF, LABEL_BODY, LABEL_MESSAGE, RECIPIENT_PROCESS_WITHOUT_KERNEL,
                                             DetachedUnpackContext)
from kernel.transport import UNIT_MESSAGE, UNIT_OBJECT, TransportProtocolError
from tests._support import world
from tests.contract.kernel.transport_075._support import (COLD_SIZE, LINK_SIZE, WHEN, TransportAsyncContractCase,
                                                          TransportContractCase, as_module, payload, text_only)


def _meta_pairs(entity):
    return sorted((key.area, key.name, key.owner, value) for key, value in entity.meta.all_pairs_raw())


class NativeRoundTripTest(TransportAsyncContractCase):
    async def test_message_travels_whole(self):
        kernel = self.make_transport_kernel()
        hot = self.hot_chunk(kernel, payload(300, 1), type_hint='image/png', extension='png')
        cold = await self.cold_chunk(kernel, seed=2, extension='bin')
        message = Message((TextChunk('a', type_hint='text/markdown', extension='md'), hot, cold, TextChunk('b')),
                          author=ServiceAuthor.STDIN, time=WHEN)
        with as_module('mod_m'):
            message.meta.set(AREA_SEMILOCAL, 'mod_m.kind', 'note')
            message.meta.set(AREA_LOCAL, 'mod_m.local', 1)
            hot.meta.set(AREA_SEMILOCAL, 'mod_m.tag', 'v')
        kernel.activities  # ядро живо
        with as_module('kernel'):
            message.meta.set(AREA_GLOBAL, 'kernel_flag', True)
        protocol = self.native_protocol(kernel)
        data, holds = await protocol.encode_message_async(message)
        self.assertEqual(holds, (), 'адресату с ядром тела едут байтами — держать нечего')
        values, _ = kernel_deserialize_non_atomic(data)
        self.assertEqual(values[0], UNIT_MESSAGE)
        self.assertTrue(all(isinstance(v, Record) and v.label == LABEL_BODY for v in values[1:-1]))
        self.assertEqual(values[-1].label, LABEL_MESSAGE)

        units = self.feed_all(protocol.decoder(), data)
        self.assertEqual(len(units), 1)
        restored = await units[0].resolve_async()
        self.assertEqual(units[0].kind, 'message')
        self.assertEqual(restored.id, message.id)
        self.assertEqual(restored.author, ServiceAuthor.STDIN)
        self.assertEqual(restored.time, WHEN)
        self.assertEqual(_meta_pairs(restored), _meta_pairs(message))
        chunks = restored.chunks_non_atomic()
        self.assertEqual([type(c).__name__ for c in chunks], ['TextChunk', 'BinaryChunk', 'BinaryChunk', 'TextChunk'])
        self.assertEqual([c.id for c in chunks], [c.id for c in message.chunks_non_atomic()])
        self.assertEqual((chunks[0].type_hint, chunks[0].extension), ('text/markdown', 'md'))
        self.assertEqual((chunks[1].type_hint, chunks[1].extension), ('image/png', 'png'))
        self.assertEqual(_meta_pairs(chunks[1]), _meta_pairs(hot))
        self.assertEqual(bytes(chunks[1].try_read_all()), payload(300, 1))
        self.assertEqual(bytes(await chunks[2].read_all_async()), payload(COLD_SIZE, 2))

    async def test_object_of_any_shape_with_identity(self):
        kernel = self.make_transport_kernel()
        chunk = self.hot_chunk(kernel, payload(50, 3))
        inner = text_only('внутри')
        ring = ['ring']
        ring.append(ring)
        value = {'n': 1, 'pair': (chunk, chunk), 'msg': inner, 'ring': ring, 'set': frozenset({1, 2})}
        protocol = self.native_protocol(kernel)
        data, holds = protocol.encode_object(value)
        self.assertEqual(holds, ())
        self.assertEqual(kernel_deserialize_non_atomic(data)[0][0], UNIT_OBJECT)
        units = self.feed_all(protocol.decoder(), data)
        self.assertEqual(units[0].kind, 'object', 'сообщение внутри объекта — объект, не сообщение')
        back = await units[0].resolve_async()
        self.assertEqual(back['n'], 1)
        self.assertIs(back['pair'][0], back['pair'][1], 'повтор восстановлен одним объектом')
        self.assertIsInstance(back['pair'][0], BinaryChunk)
        self.assertEqual(back['pair'][0].id, chunk.id)
        self.assertIsInstance(back['msg'], Message)
        self.assertEqual(back['msg'].chunks_non_atomic()[0].text, 'внутри')
        self.assertIs(back['ring'][1], back['ring'])
        self.assertEqual(back['set'], frozenset({1, 2}))

    async def test_bodies_are_deduplicated_within_a_unit(self):
        kernel = self.make_transport_kernel()
        chunk = self.hot_chunk(kernel, payload(400, 4))
        protocol = self.native_protocol(kernel, dedup_bodies=True)
        data, _ = protocol.encode_object([chunk, chunk, chunk])
        values, _ = kernel_deserialize_non_atomic(data)
        self.assertEqual(sum(1 for v in values[1:-1] if v.label == LABEL_BODY), 1)

    async def test_hold_is_returned_for_own_file_reference_to_kernelless_peer(self):
        kernel = self.make_transport_kernel()
        cold = await self.cold_chunk(kernel, seed=5)
        protocol = self.native_protocol(kernel, detached=True, own_file_body=BODY_FILE_REF, file_ref_threshold=0)
        data, holds = await protocol.encode_object_async({'c': cold})
        self.assertEqual(len(holds), 1, 'ссылка на собственный файл — под скоупом тела')
        self.assertEqual(holds[0].path, cold.body_location_atomic().path)
        for hold in holds:
            hold.release()
        receiver = self.native_protocol(None, detached=True)
        back = await self.feed_all(receiver.decoder(), data)[0].resolve_async()
        self.assertIsInstance(back['c'], DetachedBinaryChunk)
        self.assertEqual(bytes(await back['c'].read_all_async()), payload(COLD_SIZE, 5))
        data, holds = protocol.encode_object({'hot': self.hot_chunk(kernel, b'xyz')})
        self.assertEqual(holds, (), 'без ссылок на файлы скоупов нет')

    async def test_capabilities(self):
        caps = self.native_protocol(self.make_transport_kernel()).capabilities
        self.assertTrue(all((caps.encode_text_chunks, caps.encode_binary_chunks, caps.encode_meta_and_ids,
                             caps.encode_objects, caps.decode_text_chunks, caps.decode_binary_chunks,
                             caps.decode_meta_and_ids, caps.decode_objects)))
        self.assertFalse(caps.lossy)


class NativeStreamTest(TransportContractCase):
    def _blocks(self, kernel):
        protocol = self.native_protocol(kernel)
        first, _ = protocol.encode_message(text_only('один', identifier=MessageId.generate(), time=WHEN))
        second, _ = protocol.encode_object({'k': [1, 2, 3]})
        third, _ = protocol.encode_message(Message((), time=WHEN))
        return protocol, bytes(first) + bytes(second) + bytes(third)

    def _kinds(self, units):
        return [(u.kind, u.value.chunks_non_atomic()[0].text if u.kind == 'message' and u.value.chunks_non_atomic()
                 else u.value if u.kind == 'object' else None) for u in units]

    def test_any_slicing_gives_the_same_units(self):
        kernel = self.make_transport_kernel()
        protocol, stream = self._blocks(kernel)
        expected = [('message', 'один'), ('object', {'k': [1, 2, 3]}), ('message', None)]
        self.assertEqual(self._kinds(self.feed_all(protocol.decoder(), stream)), expected)
        self.assertEqual(self._kinds(self.feed_all(protocol.decoder(), stream, step=1)), expected)
        rnd = world.seeded_random(11)
        for _ in range(20):
            decoder, units, position = protocol.decoder(), [], 0
            while position < len(stream):
                step = rnd.randint(1, 13)
                units.extend(decoder.feed(stream[position:position + step]))
                position += step
            units.extend(decoder.finish())
            self.assertEqual(self._kinds(units), expected)

    def test_garbage_and_empty_magic_are_protocol_errors(self):
        protocol = self.native_protocol(self.make_transport_kernel())
        decoder = protocol.decoder()
        with self.assertRaises(TransportProtocolError) as caught:
            decoder.feed(b'hello world\r\n')
        self.assertEqual(caught.exception.position, 0)
        self.assertTrue(caught.exception.tail.startswith(b'hello'))
        with self.assertRaises(TransportProtocolError):
            decoder.feed(b'')  # после ошибки декодер непригоден
        with self.assertRaises(TransportProtocolError):
            protocol.decoder().feed(fmt.EMPTY_MAGIC)

    def test_oversize_is_refused_by_header_before_body(self):
        protocol = self.native_protocol(self.make_transport_kernel())
        protocol_small = type(protocol)
        head = bytearray(fmt.START_MAGIC + fmt.pack_u32(fmt.VERSION) + fmt.pack_u16(0))
        fmt.write_vint(10 * 1024 ** 4, head)
        tracemalloc.start()
        try:
            tracemalloc.reset_peak()
            before, _ = tracemalloc.get_traced_memory()
            with self.assertRaises(TransportProtocolError) as caught:
                protocol.decoder().feed(bytes(head) + b'\x00' * 1024)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertIn('превышает', str(caught.exception))
        self.assertLess(peak - before, 1024 * 1024, 'память под тело не выделялась')
        self.assertIs(protocol_small, type(protocol))

    def test_truncated_block_at_finish_and_corrupted_checksum(self):
        kernel = self.make_transport_kernel()
        protocol, stream = self._blocks(kernel)
        decoder = protocol.decoder()
        decoder.feed(stream[:len(stream) // 2])
        with self.assertRaises(TransportProtocolError) as caught:
            decoder.finish()
        self.assertIn('усеч', str(caught.exception))
        corrupted = bytearray(stream)
        corrupted[20] ^= 0xFF              # внутри тела первого блока: длина цела, свёртка не сойдётся
        with self.assertRaises(TransportProtocolError):
            self.feed_all(protocol.decoder(), bytes(corrupted))

    def test_body_records_precede_payload_and_unit_kind_is_first(self):
        kernel = self.make_transport_kernel()
        chunk = self.hot_chunk(kernel, payload(64, 9))
        data, _ = self.native_protocol(kernel).encode_message(Message((chunk,), time=WHEN))
        values, _ = kernel_deserialize_non_atomic(data)
        self.assertEqual(values[0], UNIT_MESSAGE)
        self.assertEqual(values[1].label, LABEL_BODY)
        self.assertEqual(values[-1].label, LABEL_MESSAGE)


class UnitStateTest(TransportAsyncContractCase):
    """ТЗ 1.15ж, пакет 1.1 (TRN-01, SER-07): состояние восстановления — записи тел, знаки, обход — принадлежит
    единице, не протоколу. Номера тел начинаются с 1 в каждой единице, поэтому единица, которая собирается не сразу
    (тело в файле), обязана дочитываться из своей таблицы, а не из таблицы следующей единицы."""

    async def _two_deferred_units(self, sizes):
        """Две единицы с телами в чужих файлах (ссылка на чужой файл адресату с ядром — восстановление асинхронно)."""
        kernel = self.make_transport_kernel()
        protocol = self.native_protocol(kernel, foreign_file_body=BODY_FILE_REF, file_ref_threshold=0)
        data, holds = b'', []
        for seed, size in enumerate(sizes, start=1):
            link = await self.link_chunk(kernel, self.link_file(f'link-{seed}.bin', seed=seed, size=size))
            encoded, held = await protocol.encode_object_async({'c': link})
            holds.extend(held)                          # скоупы тел — вызывающему; держим до конца теста
            data += encoded
        self.addCleanup(lambda: [hold.release() for hold in holds])
        units = self.feed_all(protocol.decoder(), data)
        self.assertEqual([unit.is_pending for unit in units], [True, True], 'тела по ссылке — единицы достраиваются')
        return [await unit.resolve_async() for unit in units]

    async def test_two_deferred_units_of_equal_size_in_one_feed_keep_their_own_bodies(self):
        back = await self._two_deferred_units((LINK_SIZE, LINK_SIZE))
        self.assertEqual(bytes(await back[0]['c'].read_all_async()), payload(LINK_SIZE, 1))
        self.assertEqual(bytes(await back[1]['c'].read_all_async()), payload(LINK_SIZE, 2))

    async def test_two_deferred_units_of_different_size_in_one_feed_both_resolve(self):
        back = await self._two_deferred_units((LINK_SIZE, LINK_SIZE + 92))
        self.assertEqual(bytes(await back[0]['c'].read_all_async()), payload(LINK_SIZE, 1))
        self.assertEqual(bytes(await back[1]['c'].read_all_async()), payload(LINK_SIZE + 92, 2))

    async def test_bodies_of_a_unit_are_not_visible_to_the_next_unit(self):
        from kernel.serialization import kernel_serialize_non_atomic
        kernel = self.make_transport_kernel()
        protocol = self.native_protocol(kernel)
        data, _ = protocol.encode_object([self.hot_chunk(kernel, payload(300, 9))])
        values, _ = kernel_deserialize_non_atomic(data)
        self.assertEqual(values[1].label, LABEL_BODY)
        orphan = kernel_serialize_non_atomic((values[0], values[-1]))          # та же нагрузка без своей записи тела
        units = self.feed_all(protocol.decoder(), data + orphan)
        self.assertEqual([unit.kind for unit in units], ['object', 'error'])
        self.assertIn('запись тела №1', str(units[1].value), 'ссылка на тело предыдущей единицы — висячая')

    def test_the_protocol_context_is_a_template_and_every_unit_gets_a_fresh_one(self):
        from kernel.serialization.structural import DanglingBodyError
        kernel = self.make_transport_kernel()
        protocol = self.native_protocol(kernel)
        data, _ = protocol.encode_object([self.hot_chunk(kernel, payload(64, 1))])
        self.feed_all(protocol.decoder(), data)
        with self.assertRaises(DanglingBodyError):
            protocol.unpack_context.body(1, 'probe')


class EncodeFailureTest(TransportAsyncContractCase):
    """ТЗ 1.15ж, пакет 1.3 (TRN-03, TRN-06): укладка единицы, которая не состоялась, — чужой тип посреди значения
    или единица больше потолка — не оставляет открытых скоупов тел; потолок проверяется по ходу записи, а не после
    сборки целого блока."""

    def _ref_protocol(self, kernel, **overrides):
        return self.native_protocol(kernel, detached=True, own_file_body=BODY_FILE_REF, file_ref_threshold=0,
                                    **overrides)

    async def test_unsupported_value_on_the_third_chunk_releases_the_holds_of_the_first_two(self):
        from kernel.serialization.structural import UnsupportedValueError
        kernel = self.make_transport_kernel()
        first, second = await self.cold_chunk(kernel, seed=1), await self.cold_chunk(kernel, seed=2)
        protocol = self._ref_protocol(kernel)
        with self.assertRaises(UnsupportedValueError):
            await protocol.encode_object_async([first, second, object()])
        self.assertEqual(self.swap_state(kernel).held, 0, 'скоупы первых двух тел закрыты вместе с отказом')
        with self.assertRaises(UnsupportedValueError):
            protocol.encode_object([first, second, object()])
        self.assertEqual(self.swap_state(kernel).held, 0)

    async def test_oversize_unit_is_refused_while_writing_and_releases_holds(self):
        from kernel.transport import NativeTransportProtocol
        from tests.contract.kernel.transport_075._support import modes
        kernel = self.make_transport_kernel()
        cold = await self.cold_chunk(kernel, seed=3)
        ceiling = 1024 * 1024
        pack = modes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL, own_file_body=BODY_FILE_REF, file_ref_threshold=0)
        protocol = NativeTransportProtocol(pack_modes=pack, unpack_context=DetachedUnpackContext(), kernel=kernel,
                                           max_unit_bytes=ceiling)
        fat = b'\x19\x92' * (32 * 1024 * 1024 // 2)
        tracemalloc.start()
        try:
            tracemalloc.reset_peak()
            before, _ = tracemalloc.get_traced_memory()
            with self.assertRaises(TransportProtocolError):
                protocol.encode_object({'c': cold, 'fat': fat})
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(self.swap_state(kernel).held, 0, 'отказ по потолку закрыл скоуп тела')
        self.assertLess(peak - before, len(fat) // 2, 'блок больше потолка не собирается целиком в памяти')
