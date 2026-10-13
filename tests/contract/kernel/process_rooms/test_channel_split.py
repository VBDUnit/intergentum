# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.1 (§1 п.5): разделение потоков канала по построению — сообщения потребителю, ядерные объекты ядру,
владельческие — владельцу, незнакомое — оповещение и сброс; у двери владельца нет отправки объектов."""
import asyncio

from kernel.channels import BROADCAST_ARRIVED, StdioHandleContext
from kernel.events import FORM_SYNC
from kernel.serialization.record import Record
from sync.atomic import Atomic
from sync.base import SpinWait
from sync.threads import spawn_thread
from tests._support.messages import token_bytes
from tests._support.waiting import QUANTUM, deadline_sanity
from tests.contract.kernel.process_rooms._support import (DEADLINE, PROTOCOL_TEXT, ChannelsAsyncContractCase, Finish,
                                                          LaunchParams, Peer, Wave, as_module, text,
                                                          wait_until_async)
from kernel.entities.activity import AgentActivityParams
from kernel.entities.identifiers import AgentActivityId, RoomId


def _launch():
    return LaunchParams(RoomId.generate(), AgentActivityId.generate(), AgentActivityParams())


def _wave(kind='test.ping', payload=None):
    return Wave(token_bytes(), kind, payload)


class SplitTest(ChannelsAsyncContractCase):
    def _arrivals(self, kernel):
        seen = []
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(BROADCAST_ARRIVED, lambda payload: seen.append(payload) and None,
                                                  FORM_SYNC)
        return seen

    async def test_mixed_stream_is_split_by_construction(self):
        kernel, _ = self.make_channels_kernel()
        seen = self._arrivals(kernel)
        channel, peer = self.world(kernel)
        launch, wave = _launch(), _wave(payload={'n': 1})
        peer.send_message(text('первое'))
        peer.send_object(wave)
        peer.send_object(launch)
        peer.send_object(Finish('снос'))
        peer.send_object({'чужое': 'значение'})                       # объект не из перечня видов канала
        peer.send_object(Record(0x7777, (1,)))                         # метка, которой нет в реестре видов
        peer.send_message(text('второе'))
        first = await asyncio.wait_for(channel.pop_message_async(), DEADLINE)
        second = await asyncio.wait_for(channel.pop_message_async(), DEADLINE)
        self.assertEqual([first.chunks_non_atomic()[0].text, second.chunks_non_atomic()[0].text], ['первое', 'второе'])
        owner_first = await asyncio.wait_for(channel.pop_owner_object_async(), DEADLINE)
        owner_second = await asyncio.wait_for(channel.pop_owner_object_async(), DEADLINE)
        self.assertIsInstance(owner_first, LaunchParams)
        self.assertEqual(owner_first.room_id, launch.room_id)
        self.assertIsInstance(owner_second, Finish)
        self.assertTrue(await wait_until_async(lambda: len(seen) == 1), 'волна ушла ядру и подняла локальное событие')
        self.assertEqual(seen[0].wave_id, wave.wave_id)
        self.assertEqual(seen[0].payload, {'n': 1})
        # Оповещения из потока читателя приходят задачами цикла (ТЗ 1.15 §1 п.29) — ждать их надо, отдавая цикл.
        self.assertTrue(await wait_until_async(lambda: len(self.notifications(kernel, 'channels.unknown_object')) == 2),
                        'чужой объект и незнакомая метка — оповещение и сброс, каждое')
        self.assertEqual(channel.messages_pending(), 0, 'волна не попала к потребителю сообщений')
        self.assertEqual(channel.owner_objects_pending(), 0, 'волна не попала к владельцу')

    async def test_text_protocol_never_yields_objects(self):
        kernel, _ = self.make_channels_kernel()
        seen = self._arrivals(kernel)
        native = Peer(kernel, None)
        data, _ = native.protocol.encode_object(_wave())
        text_channel, text_peer = self.world_text(kernel)
        text_peer.send_raw(data + b'\r\n')                             # байты рамки — для текстового канала это строка
        message = await asyncio.wait_for(text_channel.pop_message_async(), DEADLINE)
        self.assertIsNotNone(message)
        self.assertEqual(text_channel.owner_objects_pending(), 0)
        self.assertEqual(seen, [], 'строка, похожая на рамку, — сообщение, а не волна')

    def world_text(self, kernel):
        from tests.contract.kernel.process_rooms._support import memory_endpoint_pair
        kernel_side, peer_side = memory_endpoint_pair('text')
        channel = kernel.channels.kernel_open_world_channel_non_atomic('text', kernel_side, source='text', protocol=PROTOCOL_TEXT)
        peer = Peer(kernel, peer_side, PROTOCOL_TEXT)
        self.addCleanup(peer.close)
        return channel, peer

    async def test_owner_door_cannot_send_objects(self):
        names = [name for name in dir(StdioHandleContext) if not name.startswith('_')]
        self.assertIn('send_message_async', names)
        self.assertFalse([name for name in names if 'object' in name and ('send' in name or 'push' in name)],
                         'у двери владельца нет отправки объектов — волну через неё не положить')

    async def test_message_ids_survive_both_ways(self):
        kernel, _ = self.make_channels_kernel()
        channel, peer = self.world(kernel)
        original = text('туда')
        peer.send_message(original)
        got = await asyncio.wait_for(channel.pop_message_async(), DEADLINE)
        self.assertEqual(got.id, original.id)
        back = text('обратно')
        await channel.send_message_async(back)
        unit = await peer.next_unit_async(Peer.is_message)
        self.assertIsNotNone(unit)
        self.assertEqual(unit.value.id, back.id)
        self.assert_no_warnings(kernel)


class ChaosTest(ChannelsAsyncContractCase):
    async def test_garbage_closes_the_channel_honestly(self):
        from kernel.transport import TransportProtocolError
        kernel, _ = self.make_channels_kernel()
        channel, peer = self.world(kernel)
        peer.send_raw(b'\x00\x01 this is not a 078 block at all ' * 4)
        with self.assertRaises(TransportProtocolError):
            await asyncio.wait_for(channel.pop_message_async(), DEADLINE)
        self.assertTrue(channel.is_closed)
        self.assertEqual(channel.close_reason, 'protocol_error')
        self.assertTrue(await wait_until_async(lambda: self.notifications(kernel, 'channels.protocol_error')),
                        'оповещение читателя — задачей цикла (ТЗ 1.15 §1 п.29)')

    async def test_end_of_stream_is_a_closed_channel_after_the_last_units(self):
        from kernel.transport import TransportClosedError
        kernel, _ = self.make_channels_kernel()
        channel, peer = self.world(kernel)
        peer.send_message(text('последнее'))
        peer.close()
        message = await asyncio.wait_for(channel.pop_message_async(), DEADLINE)
        self.assertEqual(message.chunks_non_atomic()[0].text, 'последнее', 'принятое до конца потока отдаётся')
        with self.assertRaises(TransportClosedError) as caught:
            await asyncio.wait_for(channel.pop_message_async(), DEADLINE)
        self.assertEqual(caught.exception.reason, 'eof')


class EofRaceTest(ChannelsAsyncContractCase):
    """ТЗ 1.15ж, пакет 1.2 (CH-01б, CH-10(3)): последнее сообщение перед концом потока не теряется, когда читатель
    кладёт его и закрывает канал между выборкой потребителя и проверкой «закрыт»; причина закрытия видна вместе с
    признаком — по построению (одна атомарная ячейка), не по удаче."""

    async def test_last_message_before_eof_is_never_lost_under_real_threads(self):
        from kernel.transport import TransportClosedError
        kernel, _ = self.make_channels_kernel()
        for index in range(50):
            channel, peer = self.world(kernel, f'w{index}')
            data, _ = peer.protocol.encode_message(text(f'последнее {index}'))

            def burst(data=data, peer=peer):
                peer.send_raw(data)
                peer.close()                               # EOF вплотную за последним сообщением
            handle = spawn_thread(burst, sanity=deadline_sanity(), name=f'burst-{index}')
            message = await asyncio.wait_for(channel.pop_message_async(), DEADLINE)
            self.assertEqual(message.chunks_non_atomic()[0].text, f'последнее {index}')
            with self.assertRaises(TransportClosedError) as caught:
                await asyncio.wait_for(channel.pop_message_async(), DEADLINE)
            self.assertEqual(caught.exception.reason, 'eof')
            await handle.result_async(deadline_sanity(), QUANTUM)

    async def test_close_reason_is_visible_together_with_the_closed_flag(self):
        kernel, _ = self.make_channels_kernel()
        channel, peer = self.world(kernel)
        torn = Atomic(0)
        looked = Atomic(0)

        def watch():
            spin = SpinWait()
            sanity = deadline_sanity()
            while sanity():
                closed, reason = channel.is_closed, channel.close_reason
                looked.increment()
                if closed and reason is None:
                    torn.increment()
                if closed:
                    return
                spin.spin_once()
        watchers = [spawn_thread(watch, sanity=deadline_sanity(), name=f'watch-{index}') for index in range(5)]
        self.assertTrue(await wait_until_async(lambda: looked.get() >= 5))
        peer.close()
        for handle in watchers:
            await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(torn.get(), 0, 'признак «закрыт» без причины не виден никому')
        self.assertEqual(channel.close_reason, 'eof')


class DecodeDiagnosticsTest(ChannelsAsyncContractCase):
    """ТЗ 1.15ж, пакет 3.5 (CH-16): диагностики разбора единицы канала мира (например, байты не UTF-8 в текстовом
    протоколе) — WARNING, а не молча выброшенная подробность."""

    async def test_invalid_utf8_line_is_delivered_with_a_warning(self):
        from tests.contract.kernel.process_rooms._support import memory_endpoint_pair
        kernel, _ = self.make_channels_kernel()
        kernel_side, peer_side = memory_endpoint_pair('text-diag')
        channel = kernel.channels.kernel_open_world_channel_non_atomic('text-diag', kernel_side, source='text-diag',
                                                                      protocol=PROTOCOL_TEXT)
        peer = Peer(kernel, peer_side, PROTOCOL_TEXT)
        self.addCleanup(peer.close)
        peer.send_raw(b'\xff\xfe 1992\n')
        await asyncio.wait_for(channel.pop_message_async(), DEADLINE)
        self.assertTrue(await wait_until_async(lambda: self.notifications(kernel, 'channels.decode_diagnostic')),
                        'диагностика разбора доложена')
