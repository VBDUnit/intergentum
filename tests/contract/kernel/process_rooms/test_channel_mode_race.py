# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 2.4 (CH-10): режим потребителя канала и счётчик сброшенного без потребителя — атомарные; читатель
перепроверяет режим после постановки. Настоящие потоки слоя: один кладёт сообщения, как поток читателя, другой
переключает режим buffer/discard — ни одно сообщение не теряется из учёта и не застревает в очереди режима discard."""
from kernel.channels.node import MODE_BUFFER, MODE_DISCARD
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from sync.collections_concurrent import ConcurrentQueue
from sync.threads import spawn_thread
from tests.contract.kernel.process_rooms._support import ChannelsAsyncContractCase
from tests.contract.sync._support import deadline_sanity

#: Сообщений от «читателя» и переключений режима: достаточно, чтобы смены попадали между проверкой и постановкой.
SENT = 1992
SWITCHES = 509


class _QueueWithTrip(ConcurrentQueue):
    """Очередь потребителя с подножкой: перед первой постановкой цикл переключает канал в discard — ровно окно
    «читатель проверил режим buffer, потребитель ушёл, читатель положил»."""

    def __init__(self, name, trip):
        super().__init__(name)
        self._trip = trip

    def enqueue(self, item):
        trip, self._trip = self._trip, None
        if trip is not None:
            trip()
        super().enqueue(item)


class ChannelModeRaceTest(ChannelsAsyncContractCase):
    async def test_switch_to_discard_between_the_check_and_the_enqueue_leaves_nothing_behind(self):
        kernel, _ = self.make_channels_kernel()
        channel, _peer = self.world(kernel)
        channel._messages = _QueueWithTrip('test.messages', lambda: channel.set_mode(MODE_DISCARD))
        channel._accept_message(Message((TextChunk('x'),)))
        self.assertEqual(channel.messages_pending(), 0, 'сообщение не застряло в очереди режима discard')
        self.assertEqual(channel.dropped_without_owner, 1, 'и учтено как сброшенное')

    async def test_dropped_plus_buffered_equals_sent_and_discard_leaves_the_buffer_empty(self):
        kernel, _ = self.make_channels_kernel(channel_owner_buffer_messages=SENT * 2)
        channel, _peer = self.world(kernel)
        message = Message((TextChunk('x'),))

        def reader():
            for _ in range(SENT):
                channel._accept_message(message)

        def switcher():
            for index in range(SWITCHES):
                channel.set_mode(MODE_DISCARD if index % 2 == 0 else MODE_BUFFER)
            channel.set_mode(MODE_DISCARD)
        handles = [spawn_thread(reader, sanity=deadline_sanity(), name='mode-race-reader'),
                   spawn_thread(switcher, sanity=deadline_sanity(), name='mode-race-switcher')]
        for handle in handles:
            await handle.result_async(deadline_sanity())
        channel.set_mode(MODE_DISCARD)
        self.assertEqual(channel.messages_pending(), 0, 'в режиме discard очередь пуста')
        self.assertEqual(channel.dropped_without_owner, SENT, 'каждое сообщение учтено ровно раз')
        channel.set_mode(MODE_BUFFER)
        channel._accept_message(message)
        self.assertEqual(channel.messages_pending(), 1)
