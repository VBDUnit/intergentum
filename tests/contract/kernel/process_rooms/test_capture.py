# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.2 (§1 п.3): захват канала вверх модулем — только из `init`, эксклюзивно; кто держит; канала нет;
выгрузка снимает захват; режим «без владельца» после «все модули загружены»; сообщения до захвата доходят."""
import asyncio

from kernel.channels import BROADCAST_ARRIVED, StdioCaptureError, StdioHandleClosedError, StdioHandleContext
from kernel.events import FORM_SYNC
from tests._support.messages import token_bytes
from tests.contract.kernel.process_rooms._support import (DEADLINE, PROTOCOL_NATIVE, ChannelsAsyncContractCase, Peer,
                                                          Wave, as_module, module_state, set_dir, text, wait_until, wait_until_async)


class CaptureTest(ChannelsAsyncContractCase):
    def _load(self, kernel, name='capture'):
        return kernel.modules.kernel_load_modules_non_atomic(set_dir(name), {})

    async def test_first_init_wins_second_gets_none_outside_init_is_an_error(self):
        kernel, peer = self.make_channels_kernel(uplink=PROTOCOL_NATIVE)
        self.assertTrue(kernel.channels.kernel_has_stdio_handle_atomic())
        self.assertIsNone(kernel.channels.kernel_check_stdio_handle_is_captured_atomic())
        self._load(kernel)
        self.assertIsInstance(module_state('cap_a').HANDLE, StdioHandleContext)
        self.assertIsNone(module_state('cap_b').HANDLE, 'второй претендент — None, не исключение')
        self.assertEqual(kernel.channels.kernel_check_stdio_handle_is_captured_atomic(), 'cap_a')
        self.assertEqual(module_state('cap_late').ERRORS, ['StdioCaptureError'],
                         'захват вне init — диагностируемая ошибка, а не None')
        with self.assertRaises(StdioCaptureError):
            module_state('cap_b').CTX.kernel_try_capture_stdio_handle_atomic()
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)

    async def test_without_uplink_there_is_nothing_to_capture(self):
        kernel, _ = self.make_channels_kernel()
        self.assertFalse(kernel.channels.kernel_has_stdio_handle_atomic())
        self._load(kernel)
        self.assertIsNone(module_state('cap_a').HANDLE)
        self.assertIsNone(kernel.channels.kernel_check_stdio_handle_is_captured_atomic())
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)

    async def test_owner_reads_messages_that_came_before_the_capture(self):
        kernel, peer = self.make_channels_kernel(uplink=PROTOCOL_NATIVE)
        peer.send_message(text('до захвата'))
        self._load(kernel)
        handle = module_state('cap_a').HANDLE
        message = await asyncio.wait_for(handle.pop_message_async(), DEADLINE)
        self.assertEqual(message.chunks_non_atomic()[0].text, 'до захвата')
        await handle.send_message_async(text('ответ'))
        self.assertIsNotNone(await peer.next_unit_async(Peer.is_message), 'отправка владельца дошла собеседнику')
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)

    async def test_unload_releases_the_capture_and_kills_the_door(self):
        kernel, peer = self.make_channels_kernel(uplink=PROTOCOL_NATIVE)
        self._load(kernel)
        handle = module_state('cap_a').HANDLE
        await asyncio.wait_for(kernel.modules.unload_all_async(), DEADLINE)
        self.assertIsNone(kernel.channels.kernel_check_stdio_handle_is_captured_atomic())
        self.assertTrue(handle.is_closed)
        with self.assertRaises(StdioHandleClosedError):
            await handle.send_message_async(text('после выгрузки'))
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)

    async def test_no_owner_mode_drops_messages_once_loud_and_keeps_waves(self):
        kernel, peer = self.make_channels_kernel(uplink=PROTOCOL_NATIVE)
        seen = []
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(BROADCAST_ARRIVED, lambda payload: seen.append(payload) and None,
                                                  FORM_SYNC)
        peer.send_message(text('копилось'))
        self._load(kernel, 'nobody')
        for index in range(5):
            peer.send_message(text(f'никому {index}'))
        peer.send_object(Wave(token_bytes(), 'test.after', None))
        self.assertTrue(await wait_until_async(lambda: len(seen) == 1), 'волны ходят и без владельца')
        self.assertTrue(wait_until(lambda: kernel.channels.uplink.messages_pending() == 0))
        self.assertEqual(len(self.notifications(kernel, 'channels.no_owner')), 1, 'одно оповещение на режим')
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
