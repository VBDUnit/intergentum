# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 6.23 (вердикты 3.2, 3.6; TRN-09/10): пределы памяти транспорта — строка текстового протокола не
длиннее потолка (настройка), очереди принятых единиц приёмопередатчика не длиннее предела — сверх него закрытие с
причиной, не рост без края; собеседник умер — приёмопередатчик закрыт с причиной `peer_dead`, а не только ошибка
ожидающему."""
from kernel.channels import PROTOCOL_TEXT
from kernel.transport import TransportClosedError, TransportProtocolError
from kernel.transport.errors import CLOSE_OVERFLOW, CLOSE_PEER_DEAD, CLOSE_PROTOCOL_ERROR
from tests._support.waiting import within
from tests.contract.kernel.transport_075._support import TransportAsyncContractCase, memory_channel_pair


class TextLineCeilingTest(TransportAsyncContractCase):
    async def test_line_longer_than_the_ceiling_is_a_protocol_error(self):
        protocol = self.text_protocol(max_line_bytes=1992)
        self.assertEqual(protocol.max_unit_bytes, 1992)
        decoder = protocol.decoder()
        decoder.feed(b'x' * 1000)
        with self.assertRaises(TransportProtocolError):
            decoder.feed(b'y' * 1000)                 # 2000 байт без перевода строки — больше потолка
        ok = protocol.decoder()
        self.assertEqual(len(ok.feed(b'z' * 1992 + b'\n')), 1, 'строка ровно в потолок — законна')

    async def test_kernel_builds_the_text_protocol_with_the_setting(self):
        from kernel.channels.node import make_protocol
        kernel = self.make_transport_kernel(transport_max_unit_bytes=905)
        self.assertEqual(make_protocol(kernel, PROTOCOL_TEXT).max_unit_bytes, 905)


class ReceiveQueueLimitTest(TransportAsyncContractCase):
    async def test_overflowing_receive_queue_closes_with_a_reason(self):
        kernel = self.make_transport_kernel(transport_receive_queue_units=3)
        ours, theirs = memory_channel_pair()
        link = self.transceiver(ours, self.text_protocol(kernel), kernel=kernel)
        await theirs.push_bytes_async(b'1\n9\n9\n2\n')       # четыре единицы, никто не читает
        await within(self.wait_closed(link))
        self.assertEqual(link.close_reason, CLOSE_OVERFLOW)
        codes = [n.code for n in kernel.notifications.ring_snapshot()]
        self.assertIn('transport.queue_overflow', codes)

    async def wait_closed(self, link):
        from tests._support.waiting import wait_until_async
        self.assertTrue(await wait_until_async(lambda: link.is_closed))


class PeerDeadClosesTest(TransportAsyncContractCase):
    async def test_dead_peer_closes_the_transceiver_with_its_reason(self):
        ours, _theirs = memory_channel_pair()
        alive = [True]
        link = self.transceiver(ours, self.text_protocol(), alive=lambda: alive[0])
        alive[0] = False
        with self.assertRaises(TransportClosedError) as caught:
            await within(link.pop_message_async())
        self.assertEqual(caught.exception.reason, CLOSE_PEER_DEAD)
        self.assertTrue(link.is_closed)
        self.assertEqual(link.close_reason, CLOSE_PEER_DEAD)
        self.assertNotEqual(CLOSE_PEER_DEAD, CLOSE_PROTOCOL_ERROR)
