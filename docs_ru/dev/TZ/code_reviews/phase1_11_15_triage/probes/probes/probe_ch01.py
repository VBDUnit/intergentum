# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Зонд CH-01: достраиваемая единица (тело по ссылке на файл) и сразу за ней EOF — дойдёт ли сообщение."""
import asyncio
import sys
sys.path.insert(0, '/home/user/intergentum')
from kernel.transport import TransportClosedError
from tests.contract.kernel.process_rooms.requests.test_body_refs import ReceiverTest, BODY


class ProbeCH01(ReceiverTest):
    async def test_ref_message_then_eof(self):
        encoded, message_id = await self._encoded_by_owner()
        receiver, up = await self._receiver()
        up.send_raw(encoded)
        up.close()                                     # EOF сразу за достраиваемой единицей
        try:
            received = await asyncio.wait_for(receiver.channels.uplink.pop_message_async(), 5.0)
            print('PROBE CH-01: сообщение дошло', received.id == message_id)
        except TransportClosedError as error:
            await asyncio.sleep(0.5)
            print('PROBE CH-01: ПОТЕРЯ — TransportClosedError', error.args[:1],
                  '; в очереди после закрытия:', receiver.channels.uplink.messages_pending())
            raise AssertionError('CH-01 воспроизведён') from error


for name in [n for n in dir(ReceiverTest) if n.startswith('test_')]:
    if hasattr(ProbeCH01, name) and name != 'test_ref_message_then_eof':
        setattr(ProbeCH01, name, None)

if __name__ == '__main__':
    import unittest
    suite = unittest.TestSuite([ProbeCH01('test_ref_message_then_eof')])
    unittest.TextTestRunner(verbosity=2).run(suite)
