# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.3–4 (§1 п.6–7): буфер владельца с потолком — сброс с оповещением, чтение не встаёт; служебный объект
ядра обгоняет очередь сообщений; переполнение очереди записи — ошибка отправителю; читатель — поток, живой при
заблокированном цикле событий."""
import asyncio

from kernel.channels import BROADCAST_ARRIVED, ChannelOverflowError
from kernel.events import FORM_SYNC
from tests._support.messages import token_bytes
from tests.contract.kernel.process_rooms._support import (DEADLINE, ChannelsAsyncContractCase, Peer, Wave, as_module,
                                                          text, wait_until, wait_until_async)


class BuffersTest(ChannelsAsyncContractCase):
    async def test_owner_buffer_overflow_drops_new_loudly_and_reading_goes_on(self):
        kernel, _ = self.make_channels_kernel(channel_owner_buffer_messages=5)
        seen = []
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(BROADCAST_ARRIVED, lambda payload: seen.append(payload) and None,
                                                  FORM_SYNC)
        channel, peer = self.world(kernel)
        for index in range(10):
            peer.send_message(text(f'№{index}'))
        peer.send_object(Wave(token_bytes(), 'test.after_overflow', None))
        self.assertTrue(await wait_until_async(lambda: len(seen) == 1), 'волна после переполнения дошла — чтение не встало')
        self.assertEqual(len(self.notifications(kernel, 'channels.owner_buffer_overflow')), 1,
                         'одно оповещение на серию переполнения')
        got = [(await channel.pop_message_async()).chunks_non_atomic()[0].text for _ in range(5)]
        self.assertEqual(got, [f'№{index}' for index in range(5)], 'старые целы, сброшены новые')
        self.assertEqual(channel.messages_pending(), 0)

    async def test_kernel_service_object_overtakes_queued_messages(self):
        kernel, _ = self.make_channels_kernel()
        channel, peer = self.world(kernel)
        await peer.next_unit_async(lambda unit: not Peer.is_message(unit))   # доклад о поддереве при присоединении
        channel.endpoint.write_gate = False                       # писатель застрял на первой единице
        for index in range(3):
            await channel.send_message_async(text(f'м{index}'))
        self.assertTrue(wait_until(lambda: channel.writes_in_flight() == 1))
        kernel.channels.kernel_broadcast_atomic('test.urgent', None)
        channel.endpoint.write_gate = True
        order = []
        for _ in range(4):
            unit = await peer.next_unit_async()
            self.assertIsNotNone(unit)
            order.append('волна' if Peer.is_wave(unit) else unit.value.chunks_non_atomic()[0].text)
        self.assertEqual(order, ['м0', 'волна', 'м1', 'м2'], 'единица в полёте не прерывается, служебная — впереди')

    async def test_write_queue_overflow_is_an_error_to_the_sender(self):
        kernel, _ = self.make_channels_kernel(channel_write_queue_messages=2)
        channel, peer = self.world(kernel)
        await peer.next_unit_async(lambda unit: not Peer.is_message(unit))   # доклад о поддереве при присоединении
        channel.endpoint.write_gate = False
        await channel.send_message_async(text('в полёте'))
        self.assertTrue(wait_until(lambda: channel.writes_in_flight() == 1))
        await channel.send_message_async(text('в очереди 1'))
        await channel.send_message_async(text('в очереди 2'))
        with self.assertRaises(ChannelOverflowError):
            await channel.send_message_async(text('лишнее'))
        self.assertTrue(self.notifications(kernel, 'channels.write_queue_overflow'))
        channel.endpoint.write_gate = True


class ReaderThreadTest(ChannelsAsyncContractCase):
    async def test_reader_and_relay_work_while_the_event_loop_is_blocked(self):
        kernel, _ = self.make_channels_kernel()
        first, first_peer = self.world(kernel, 'first')
        second, _second_peer = self.world(kernel, 'second')
        wave = Wave(token_bytes(), 'test.loop_blocked', {'k': 1})
        first_peer.send_object(wave)
        # Поток цикла занят синхронно (как при мировом локе): если бы читатель или пересылка жили в цикле, ничего бы
        # не произошло, пока цикл не освободится.
        relayed = wait_until(lambda: second.endpoint.written.size() >= 2, DEADLINE)   # доклад при присоединении + волна
        seen = kernel.channels.dedup.contains(wave.wave_id)
        self.assertTrue(relayed, 'пересылка шла, пока цикл стоял')
        self.assertTrue(seen, 'окно дедупа пополнено потоком читателя')
        await asyncio.sleep(0)
