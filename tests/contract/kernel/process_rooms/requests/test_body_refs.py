# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15е §3 п.9 (§2.9; вердикт §8 В3): тела между процессами одной машины — файл по ссылке с удержанием.
Отправитель: сосед на этой машине и тело из собственного файла не меньше порога → ссылка на файл, скоупы держатся до
запроса `bodies.adopted` или дедлайна (WARNING `channels.body_hold_expired`); контейнер, байты до доклада, тело
меньше порога — байтами. Получатель с ядром достраивает единицу задачей цикла в порядке прихода, блок рождается
копией в свой своп, владельцу уходит `bodies.adopted`; файл изменился — чанк ошибочный с WARNING, сообщение не
теряется. Режимы укладки: ссылка на собственный файл адресату с ядром — только под удержанием с подтверждением."""
import asyncio
from unittest import mock

from kernel.blocks import PLACEMENT_OWN_FILE
from kernel.channels.node import BODIES_ADOPTED_REQUEST, KEY_MESSAGE
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.message import Message
from kernel.serialization.structural import (BODY_FILE_REF, KernelUnpackContext, PackModes, PackModesError,
                                             RECIPIENT_DURABLE_STORAGE, RECIPIENT_PROCESS_WITH_KERNEL)
from kernel.transport import NativeTransportProtocol, TransportClosedError
from tests._support import world
from tests._support.frames import as_module
from tests._support.waiting import DEADLINE
from tests.contract.kernel.block_manager._support import payload
from tests.contract.kernel.process_rooms._support import memory_endpoint_pair
from tests.contract.kernel.process_rooms.requests._support import (PROTOCOL_NATIVE, Peer, RequestsAsyncContractCase,
                                                                   SCOPE_WORLD, identity, is_request, report, request,
                                                                   wait_until_async)

BODY = payload(3000, seed=19)
SMALL = payload(200, seed=92)
#: Порог ссылки в тестах: маленькое тело (200) — байтами, большое (3000) — ссылкой.
REF_THRESHOLD = 512
HOLD_DEADLINE = 0.4
PARENT = identity(101)
A = identity(201)


class _BodyRefsMixin:
    def _kernel(self, uplink=None, **overrides):
        values = dict(channel_body_file_ref_threshold=REF_THRESHOLD, channel_body_hold_deadline=HOLD_DEADLINE,
                      request_deadline=1.5)
        values.update(overrides)
        return self.make_requests_kernel(uplink=uplink, **values)

    async def _cold_message(self, kernel, data=BODY):
        with as_module('tester'):
            chunk = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, extension='bin', want_cold=True)
        self.assertTrue(await wait_until_async(lambda: not chunk._block.is_hot), 'тело в свопе')
        return Message((chunk,))

    @staticmethod
    def _held(kernel):
        return kernel.blocks.kernel_get_swap_state_atomic().held

    def _file_ref_encoder(self, kernel):
        """Укладчик «как сосед на этой машине»: ссылки на собственные файлы под удержанием с подтверждением."""
        modes = PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL, own_file_body=BODY_FILE_REF,
                          file_ref_threshold=REF_THRESHOLD, hold_until_adopted=True)
        return NativeTransportProtocol(pack_modes=modes, unpack_context=KernelUnpackContext(kernel), kernel=kernel)


class PackModesTest(_BodyRefsMixin, RequestsAsyncContractCase):
    def test_own_file_ref_to_a_kernel_needs_hold_until_adopted(self):
        with self.assertRaises(PackModesError):
            PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL, own_file_body=BODY_FILE_REF)
        modes = PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL, own_file_body=BODY_FILE_REF, hold_until_adopted=True)
        self.assertTrue(modes.hold_until_adopted)
        with self.assertRaises(PackModesError, msg='файл снимка переживает удержание — хранилищу только байтами'):
            PackModes(recipient=RECIPIENT_DURABLE_STORAGE, own_file_body=BODY_FILE_REF, hold_until_adopted=True)


class SenderTest(_BodyRefsMixin, RequestsAsyncContractCase):
    async def test_large_cold_body_to_a_neighbour_on_this_machine_goes_as_a_held_file_ref(self):
        kernel, _ = self._kernel()
        channel, peer_a = self.world(kernel, 'a')
        peer_a.send_object(report(A))
        self.assertTrue(await wait_until_async(lambda: channel.peer_identity == A))
        message = await self._cold_message(kernel)
        await channel.send_message_async(message)
        unit = await peer_a.next_unit_async(Peer.is_message)
        self.assertTrue(unit.is_pending, 'тело уехало ссылкой на файл — единица достраивается получателем')
        self.assertEqual(self._held(kernel), 1, 'скоуп тела держится до подтверждения')
        self.assertEqual(kernel.channels.debug_snapshot()['body_holds'], 1)
        peer_a.send_object(request(BODIES_ADOPTED_REQUEST, scope=SCOPE_WORLD, target=kernel.channels.world_identity,
                                   payload={KEY_MESSAGE: message.id.value}, initiator=A))
        self.assertTrue(await wait_until_async(lambda: self._held(kernel) == 0), 'подтверждение отпускает скоуп')
        self.assertEqual(kernel.channels.debug_snapshot()['body_holds'], 0)
        self.assert_no_warnings(kernel)

    async def test_small_body_goes_as_bytes(self):
        kernel, _ = self._kernel()
        channel, peer_a = self.world(kernel, 'a')
        message = await self._cold_message(kernel, SMALL)
        await channel.send_message_async(message)
        unit = await peer_a.next_unit_async(Peer.is_message)
        self.assertFalse(unit.is_pending, 'меньше порога — скопировать дешевле, чем держать')
        self.assertEqual(self._held(kernel), 0)

    async def test_neighbour_on_another_machine_gets_bytes(self):
        kernel, _ = self._kernel()
        kernel_side, peer_side = memory_endpoint_pair('far')
        channel = kernel.channels.kernel_open_world_channel_non_atomic('far', kernel_side, source='far',
                                                                     same_machine=False)
        peer = Peer(kernel, peer_side)
        self.addCleanup(peer.close)
        self.assertFalse(channel.same_machine)
        message = await self._cold_message(kernel)
        await channel.send_message_async(message)
        unit = await peer.next_unit_async(Peer.is_message)
        self.assertFalse(unit.is_pending, 'через стенку контейнера файл не виден — байтами')
        self.assertEqual(self._held(kernel), 0)

    async def test_child_sends_bytes_up_until_the_parent_reports_the_same_machine(self):
        kernel, up = self._kernel(uplink=PROTOCOL_NATIVE)
        uplink = kernel.channels.uplink
        message = await self._cold_message(kernel)
        await uplink.send_message_async(message)
        unit = await up.next_unit_async(Peer.is_message)
        self.assertFalse(unit.is_pending, 'до доклада родителя — байтами')
        up.send_object(report(PARENT, same_machine=True))
        self.assertTrue(await wait_until_async(lambda: uplink.same_machine))
        second = await self._cold_message(kernel)
        await uplink.send_message_async(second)
        unit = await up.next_unit_async(Peer.is_message)
        self.assertTrue(unit.is_pending, 'после доклада «та же машина» — ссылкой')

    async def _sent_by_reference_up(self, **overrides):
        """Ядро с каналом вверх, родитель доложил «та же машина», одно сообщение ушло ссылкой: `(ядро, собеседник, id)`."""
        kernel, up = self._kernel(uplink=PROTOCOL_NATIVE, **overrides)
        up.send_object(report(PARENT, same_machine=True))
        self.assertTrue(await wait_until_async(lambda: kernel.channels.uplink.same_machine))
        message = await self._cold_message(kernel)
        await kernel.channels.uplink.send_message_async(message)
        unit = await up.next_unit_async(Peer.is_message)
        self.assertTrue(unit.is_pending)
        self.assertEqual(self._held(kernel), 1)
        return kernel, up, message.id

    async def test_shutdown_waits_for_the_adoption_of_bodies_sent_by_reference(self):
        """ТЗ 1.15ж, пакет 1.2: остановка не закрывает канал вверх, пока получатель не подтвердил усыновление тел,
        уехавших ссылками, — иначе файлы уйдут вместе с процессом посреди копии у получателя."""
        kernel, up, message_id = await self._sent_by_reference_up(channel_body_hold_deadline=60.0)
        shutdown = asyncio.ensure_future(kernel.kernel_shutdown_async())
        self.assertTrue(await wait_until_async(kernel.is_shutting_down))
        self.assertFalse(await wait_until_async(lambda: kernel.channels.uplink.is_closed, 0.5),
                         'канал вверх открыт, пока подтверждения нет')
        up.send_object(request(BODIES_ADOPTED_REQUEST, scope=SCOPE_WORLD, target=kernel.channels.world_identity,
                               payload={KEY_MESSAGE: message_id.value}, initiator=PARENT))
        await asyncio.wait_for(shutdown, DEADLINE)
        self.assertEqual(self.notifications(kernel, 'channels.body_hold_expired'), (), 'скоупы отпустило подтверждение')

    async def test_shutdown_without_confirmation_waits_out_the_hold_deadline(self):
        kernel, _up, _message_id = await self._sent_by_reference_up()      # HOLD_DEADLINE = 0.4 с
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        self.assertTrue(self.notifications(kernel, 'channels.body_hold_expired', 'WARNING'),
                        'остановка дождалась дедлайна удержания, а не отпустила скоупы молча')

    async def test_shutdown_does_not_wait_when_the_parent_has_already_left(self):
        kernel, up, _message_id = await self._sent_by_reference_up(channel_body_hold_deadline=60.0)
        up.close()                                                       # родитель ушёл: подтверждать некому
        self.assertTrue(await wait_until_async(lambda: kernel.channels.uplink.is_closed))
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)   # 20 с < 60 с дедлайна удержания

    async def test_unconfirmed_hold_expires_with_a_warning(self):
        kernel, _ = self._kernel()
        channel, peer_a = self.world(kernel, 'a')
        message = await self._cold_message(kernel)
        await channel.send_message_async(message)
        unit = await peer_a.next_unit_async(Peer.is_message)
        self.assertTrue(unit.is_pending)
        self.assertEqual(self._held(kernel), 1)
        self.assertTrue(await wait_until_async(lambda: self.notifications(kernel, 'channels.body_hold_expired', 'WARNING')))
        self.assertEqual(self._held(kernel), 0, 'дедлайн истёк — скоуп отпущен, потеря честная')
        self.assertEqual(kernel.channels.debug_snapshot()['body_holds'], 0)
        self.assertIn(message.id.value, self.notifications(kernel, 'channels.body_hold_expired')[0].payload)

    async def test_late_adoption_after_expiry_is_not_an_error(self):
        kernel, _ = self._kernel()
        _channel, peer_a = self.world(kernel, 'a')
        peer_a.send_object(report(A))
        req = request(BODIES_ADOPTED_REQUEST, scope=SCOPE_WORLD, target=kernel.channels.world_identity,
                      payload={KEY_MESSAGE: 'message_nobody_1992'}, initiator=A)
        peer_a.send_object(req)
        from tests.contract.kernel.process_rooms.requests._support import is_reply
        answer = (await peer_a.next_unit_async(lambda u: is_reply(u, req.request_id))).value
        self.assertIsNone(answer.error, answer.error)
        self.assertFalse(answer.result, 'удержания уже нет — честное «нет», не ошибка')


class ReceiverTest(_BodyRefsMixin, RequestsAsyncContractCase):
    """Получатель — ядро с каналом вверх; родителя изображает собеседник. Единицы со ссылками укладывает ядро-владелец,
    которое затем гасится (ядро в процессе одно): его своп-файлы остаются на диске, как у живого соседа под
    удержанием; второго живого ядра в процессе не бывает — обмен двух настоящих миров проверяет стенд на процессах."""

    async def _encoded_by_owner(self, data=BODY, tamper=False):
        # Окно владельца — 1 МиБ, не 1 КиБ опоры: толстое тело (4 МиБ) уходит в своп четырьмя окнами, а не четырьмя
        # тысячами — под нагрузкой машины ожидание «тело в свопе» не упирается в срок (найдено прогоном пакета 4.11).
        owner, _ = self._kernel(block_chunk_size=1 << 20)
        message = await self._cold_message(owner, data)
        encoded, holds = await self._file_ref_encoder(owner).encode_message_async(message)
        self.assertEqual(len(holds), 1)
        path = message.chunks_non_atomic()[0].body_location().path
        for hold in holds:
            hold.release()
        await asyncio.wait_for(owner.kernel_shutdown_async(), 20.0)
        if tamper:
            world.append_bytes(path, b'\x19\x92')  # тест: файл владельца подменён у получателя под носом
        return encoded, message.id

    async def _receiver(self, **overrides):
        # Дедлайн удержания у получателя — общий срок ожидания тестов, не 0,4 с отправительских тестов: владелец
        # здесь уже остановлен, его файлы лежат, а достройка на холодном нагруженном процессе дольше 0,4 с выбрасывала
        # единицу, и следующее сообщение приходило вместо неё (найдено прогоном пакета 4.11). Тест дедлайна получателя
        # задаёт свой.
        receiver, up = self._kernel(uplink=PROTOCOL_NATIVE, **{'channel_body_hold_deadline': DEADLINE, **overrides})
        up.send_object(report(PARENT, same_machine=True))
        self.assertTrue(await wait_until_async(lambda: receiver.channels.uplink.same_machine))
        return receiver, up

    async def test_file_ref_message_is_resolved_into_an_own_copy_and_adopted(self):
        encoded, message_id = await self._encoded_by_owner()
        receiver, up = await self._receiver()
        up.send_raw(encoded)
        received = await asyncio.wait_for(receiver.channels.uplink.pop_message_async(), 5.0)
        self.assertEqual(received.id, message_id)
        chunk = received.chunks_non_atomic()[0]
        self.assertIsInstance(chunk, BinaryChunk)
        self.assertFalse(chunk.is_corrupted, chunk.corruption_reason)
        self.assertEqual(bytes(await chunk.read_async(0, len(BODY))), BODY)
        location = chunk.body_location()
        self.assertEqual(location.placement, PLACEMENT_OWN_FILE, 'копия в свой своп, не ссылка на чужой')
        self.assertTrue(location.path.startswith(receiver.settings.block_swap_dir))
        adopted = (await up.next_unit_async(lambda u: is_request(u, BODIES_ADOPTED_REQUEST))).value
        self.assertEqual(adopted.payload[KEY_MESSAGE], message_id.value)
        self.assertEqual((adopted.scope, adopted.target, adopted.reply), (SCOPE_WORLD, PARENT, False))
        self.assert_no_warnings(receiver)

    async def _encoded_many_by_owner(self, count):
        """Несколько единиц со ссылками от одного владельца (ядро в процессе одно — владелец гасится до получателя)."""
        owner, _ = self._kernel()
        encoder = self._file_ref_encoder(owner)
        encoded, messages, holds = [], [], []
        for seed in range(count):
            message = await self._cold_message(owner, payload(len(BODY), seed=seed))
            data, held = await encoder.encode_message_async(message)
            encoded.append(data)
            messages.append(message)                    # отправитель держит сообщения живыми до усыновления
            holds.extend(held)
        for hold in holds:
            hold.release()
        await asyncio.wait_for(owner.kernel_shutdown_async(), 20.0)
        return encoded, messages

    async def test_reader_thread_keeps_decoding_while_the_loop_task_resolves_a_pending_unit(self):
        """ТЗ 1.15ж, пакет 1.1 (TRN-01 в канале миров): поток читателя декодирует следующие единицы с телами того же
        размера и номера, пока задача цикла копирует файл достраиваемой единицы; у каждой единицы своё тело."""
        rounds, per_round = 9, 20
        encoded, messages = await self._encoded_many_by_owner(rounds)
        receiver, up = await self._receiver()
        uplink = receiver.channels.uplink
        for round_index in range(rounds):
            burst = encoded[round_index]
            expected = [(messages[round_index].id, payload(len(BODY), seed=round_index))]
            for index in range(per_round):
                body = payload(len(BODY), seed=1000 + round_index * per_round + index)
                with as_module('tester'):
                    chunk = receiver.activities.kernel_create_binary_chunk_from_bytes_atomic(body, extension='bin')
                message = Message((chunk, TextChunk(f'{round_index}:{index}')))
                burst += up.protocol.encode_message(message)[0]
                expected.append((message.id, body))
            up.send_raw(burst)                                   # одной порцией: читатель декодирует всё подряд
            for message_id, body in expected:
                received = await asyncio.wait_for(uplink.pop_message_async(), 5.0)
                self.assertEqual(received.id, message_id, 'порядок прихода сохранён')
                chunk = received.chunks_non_atomic()[0]
                self.assertFalse(chunk.is_corrupted, chunk.corruption_reason)
                self.assertEqual(bytes(await chunk.read_async(0, len(body))), body, 'у единицы своё тело')
        self.assert_no_warnings(receiver)

    async def test_pending_unit_right_before_eof_is_delivered_and_only_then_the_channel_is_closed(self):
        """ТЗ 1.15ж, пакет 1.2 (CH-01, зонд probe_ch01): конец потока сразу за достраиваемой единицей — сообщение
        дойдёт, «закрыт» потребитель услышит после финального опустошения; подтверждение усыновления некому слать —
        WARNING, а не упавшая задача."""
        from kernel.transport import TransportClosedError
        encoded, message_id = await self._encoded_by_owner()
        receiver, up = await self._receiver()
        uplink = receiver.channels.uplink
        up.send_raw(encoded)
        up.close()                                             # EOF сразу за достраиваемой единицей
        received = await asyncio.wait_for(uplink.pop_message_async(), 5.0)
        self.assertEqual(received.id, message_id, 'достраиваемое сообщение не потеряно за концом потока')
        self.assertEqual(bytes(await received.chunks_non_atomic()[0].read_async(0, len(BODY))), BODY)
        with self.assertRaises(TransportClosedError) as caught:
            await asyncio.wait_for(uplink.pop_message_async(), 5.0)
        self.assertEqual(caught.exception.reason, 'eof')
        self.assertEqual(uplink.messages_pending(), 0, 'после «закрыт» в очереди ничего не лежит')
        self.assertTrue(await wait_until_async(lambda: self.notifications(receiver, 'channels.body_adopt_failed')),
                        'подтвердить усыновление некому — честное предупреждение')
        self.assertEqual((self.notifications(receiver, 'kernel.task_failed') + self.notifications(receiver, 'errors.reported')), (), 'задача достройки не упала')
        self.assert_no_warnings(receiver, allowed=('channels.body_adopt_failed',))

    async def test_owner_object_behind_a_pending_unit_survives_eof(self):
        """Пакет 1.2: владельческий объект, пришедший за достраиваемой единицей, тоже идёт цепочкой — и тоже
        отдаётся до «закрыт»."""
        from kernel.channels.kinds import Finish
        from kernel.transport import TransportClosedError
        encoded, message_id = await self._encoded_by_owner()
        receiver, up = await self._receiver()
        uplink = receiver.channels.uplink
        up.send_raw(encoded)
        up.send_object(Finish('после толстого'))
        up.close()
        received = await asyncio.wait_for(uplink.pop_message_async(), 5.0)
        self.assertEqual(received.id, message_id)
        finish = await asyncio.wait_for(uplink.pop_owner_object_async(), 5.0)
        self.assertEqual(finish, Finish('после толстого'))
        for pop in (uplink.pop_message_async, uplink.pop_owner_object_async):
            with self.assertRaises(TransportClosedError) as caught:
                await asyncio.wait_for(pop(), 5.0)
            self.assertEqual(caught.exception.reason, 'eof')

    async def test_resolution_longer_than_the_hold_deadline_drops_the_unit_with_a_warning(self):
        """Пакет 1.2: достройка не длится дольше дедлайна удержания отправителя — после него файла у владельца всё
        равно нет; единица выброшена с WARNING, цепочка идёт дальше. Физика: копия 4 МиБ окнами через акты за 1 мс
        невозможна (это 4 ГБ/с через тысячи вызовов актов)."""
        fat = payload(4 * 1024 * 1024, seed=1992)
        encoded, _message_id = await self._encoded_by_owner(fat)
        receiver, up = await self._receiver(channel_body_hold_deadline=0.001)
        uplink = receiver.channels.uplink
        up.send_raw(encoded)
        up.send_message(Message((TextChunk('после'),)))
        received = await asyncio.wait_for(uplink.pop_message_async(), 10.0)
        self.assertEqual(received.chunks_non_atomic()[0].text, 'после', 'цепочка после выброса идёт дальше')
        warnings = self.notifications(receiver, 'channels.body_adopt_failed', 'WARNING')
        self.assertTrue(warnings, 'выброс по дедлайну достройки — громкий')
        self.assertIn('дедлайн', warnings[0].payload)
        self.assert_no_warnings(receiver, allowed=('channels.body_adopt_failed',))

    async def _gated_resolution(self, finale):
        """Достройка, придержанная воротами теста до их открытия, затем `finale(исход оригинала)` — что вернуть или
        поднять. Дедлайн получателя короче любого ожидания ворот: единица выброшена по нему, а сама достройка —
        задача ядра — обязана дожить до ворот (ТЗ 1.15и §2.1, вердикт (а) к вопросу 2: без отмены)."""
        gate = asyncio.Event()
        fate = []
        original = KernelUnpackContext.unpack_async

        depth = [0]

        async def gated(context, record):
            # Сообщение восстанавливает свои чанки тем же `unpack_async` — ворота и учёт только у внешнего вызова.
            depth[0] += 1
            try:
                if depth[0] > 1:
                    return await original(context, record)
                try:
                    await gate.wait()
                    outcome = await original(context, record)
                except asyncio.CancelledError:
                    fate.append('cancelled')
                    raise
                fate.append('finished')
                return finale(outcome)
            finally:
                depth[0] -= 1

        encoded, _message_id = await self._encoded_by_owner()
        receiver, up = await self._receiver(channel_body_hold_deadline=0.05)
        uplink = receiver.channels.uplink
        patcher = mock.patch.object(KernelUnpackContext, 'unpack_async', gated)
        patcher.start()
        self.addCleanup(patcher.stop)
        up.send_raw(encoded)
        up.send_message(Message((TextChunk('после'),)))
        received = await asyncio.wait_for(uplink.pop_message_async(), 10.0)
        self.assertEqual(received.chunks_non_atomic()[0].text, 'после', 'цепочка после выброса идёт дальше')
        self.assertIn('дедлайн', self.notifications(receiver, 'channels.body_adopt_failed', 'WARNING')[0].payload)
        self.assertEqual(fate, [], 'достройка ещё у ворот — выброс единицы её не отменил')
        gate.set()
        self.assertTrue(await wait_until_async(lambda: fate), 'достройка дожила до ворот')
        self.assertEqual(fate, ['finished'], 'задача достройки не отменена')
        return receiver, uplink

    async def test_resolution_past_the_deadline_is_not_cancelled_and_its_late_result_is_dropped(self):
        receiver, uplink = await self._gated_resolution(lambda message: message)
        await asyncio.sleep(0)                          # тест: один оборот цикла — поздний исход разобран
        self.assertEqual(uplink.messages_pending(), 0, 'поздно достроенная единица уже выброшена и не отдаётся')
        self.assertEqual(self.notifications(receiver, 'kernel.task_failed') + self.notifications(receiver, 'errors.reported'),
                         (), 'поздний удачный исход — не падение')
        self.assert_no_warnings(receiver, allowed=('channels.body_adopt_failed',))

    async def test_late_failure_of_an_abandoned_resolution_is_reported_not_silent(self):
        from kernel.serialization.structural import StructureError

        def fail(_message):
            raise StructureError('тело не восстановилось после ворот')

        receiver, _uplink = await self._gated_resolution(fail)
        self.assertTrue(await wait_until_async(lambda: any(
            'после дедлайна' in note.payload
            for note in self.notifications(receiver, 'channels.body_adopt_failed', 'WARNING'))),
            'поздняя ошибка выброшенной единицы — громкая, не молчаливая')
        self.assert_no_warnings(receiver, allowed=('channels.body_adopt_failed',))

    async def test_order_of_messages_survives_an_asynchronous_resolution(self):
        encoded, message_id = await self._encoded_by_owner()
        receiver, up = await self._receiver()
        up.send_raw(encoded)
        up.send_message(Message((TextChunk('после'),)))
        first = await asyncio.wait_for(receiver.channels.uplink.pop_message_async(), 5.0)
        self.assertEqual(first.id, message_id, 'сообщение байтами не обгоняет достраиваемое')
        second = await asyncio.wait_for(receiver.channels.uplink.pop_message_async(), 5.0)
        self.assertEqual(second.chunks_non_atomic()[0].text, 'после')

    async def test_an_edit_right_behind_a_pending_unit_waits_for_it_in_the_chain(self):
        """ТЗ 1.15и §1.3: «добавить A (тело по ссылке, в достройке)» → «изменить A» — изменение ленты стоит в цепочке
        за достраиваемой единицей и отдаётся после неё, а не обгоняет её."""
        from kernel.activities.model import FEED_EDITED, FeedChange
        encoded, message_id = await self._encoded_by_owner()
        receiver, up = await self._receiver()
        uplink = receiver.channels.uplink
        up.send_raw(encoded)
        up.send_object(FeedChange(FEED_EDITED, message_id, Message((TextChunk('правка вслед'),), identifier=message_id)))
        first = await asyncio.wait_for(uplink.pop_feed_unit_async(), 5.0)
        self.assertIsInstance(first, Message, 'первым — достроенное сообщение')
        self.assertEqual(first.id, message_id)
        second = await asyncio.wait_for(uplink.pop_feed_unit_async(), 5.0)
        self.assertEqual((type(second), second.kind, second.message_id), (FeedChange, FEED_EDITED, message_id))

    async def test_changed_file_gives_a_corrupted_chunk_not_a_lost_message(self):
        encoded, message_id = await self._encoded_by_owner(tamper=True)
        receiver, up = await self._receiver()
        up.send_raw(encoded)
        received = await asyncio.wait_for(receiver.channels.uplink.pop_message_async(), 5.0)
        self.assertEqual(received.id, message_id, 'сообщение дошло')
        chunk = received.chunks_non_atomic()[0]
        self.assertTrue(chunk.is_corrupted, 'отпечаток не сошёлся — чанк ошибочный')
        self.assertIn('не усыновлено', chunk.corruption_reason)
        self.assertTrue(self.notifications(receiver, 'channels.body_adopt_failed', 'WARNING'))
        adopted = (await up.next_unit_async(lambda u: is_request(u, BODIES_ADOPTED_REQUEST))).value
        self.assertEqual(adopted.payload[KEY_MESSAGE], message_id.value, 'владельцу отвечают и при неудаче')

    async def test_an_unexpected_resolution_error_is_an_internal_kernel_error_not_a_frozen_chain(self):
        """Незнакомая ошибка достройки (не структура, не блок, не ОС) — ошибка кода ядра: её не глотает ни цепочка, ни
        задача достройки; ядро докладывает её внутренней ошибкой ядра, политика для критического виновника — останов,
        и канал закрывается — потребитель получает «закрыт», а не ждёт цепочку, которая больше не пойдёт."""
        original = KernelUnpackContext.unpack_async
        depth = [0]

        async def broken(context, record):
            depth[0] += 1
            try:
                if depth[0] > 1:
                    return await original(context, record)
                raise RuntimeError('ошибка, которой достройка не ждёт')
            finally:
                depth[0] -= 1

        encoded, _ = await self._encoded_by_owner()
        receiver, up = await self._receiver()
        patcher = mock.patch.object(KernelUnpackContext, 'unpack_async', broken)
        patcher.start()
        self.addCleanup(patcher.stop)
        up.send_raw(encoded)
        up.send_message(Message((TextChunk('после'),)))
        with self.assertRaises(TransportClosedError):
            await asyncio.wait_for(receiver.channels.uplink.pop_message_async(), 10.0)
        reported = [note.payload for note in self.notifications(receiver, 'errors.reported')]
        self.assertEqual([(p['kind'], p['error_type'], p['action']) for p in reported],
                         [('internal_kernel_error', 'RuntimeError', 'shutdown')])
