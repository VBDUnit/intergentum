# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §1 п.28 (1.15д, часть А): оболочка процессной комнаты проходит три состояния — «заказана» → «соединяется с
телом» → «тело подключено»; переходы — атомарные операции под `KernelLock` родителя; присоединение канала мира к
коллекции и его исключение — атомарные операции менеджера каналов, закрытие канала — вне замка у вызывающего;
у локальной комнаты состояния нет."""
from kernel.entities.activity import SHELL_ATTACHED, SHELL_CONNECTING, SHELL_ORDERED, ToolLaunchParams
from kernel.launch_config import LaunchConfiguration
from tests.contract.kernel.process_rooms._support import ChannelsContractCase, as_module, memory_endpoint_pair
from tests.contract.kernel.tools_manager._support import A


class ShellStatesTest(ChannelsContractCase):
    def _parent(self):
        kernel, _ = self.make_channels_kernel(launch=LaunchConfiguration.parse(['--root_room=channel']))
        self.register(kernel, 'child_root', arguments=(A('x', optional=True),))
        return kernel

    def _remote_room(self, kernel):
        with as_module('tester'):
            return kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('child_root', ()), 'process')

    def test_shell_walks_ordered_connecting_attached(self):
        kernel = self._parent()
        room_id = self._remote_room(kernel)
        room = kernel.activities.kernel_get_activity_atomic(room_id)
        self.assertEqual(room.shell_state, SHELL_ORDERED)
        kernel.rooms.begin(room_id)                              # тело стартовало: процесс запускается, канала нет
        self.assertEqual(room.shell_state, SHELL_CONNECTING)
        kernel_side, peer_side = memory_endpoint_pair('shell')
        self.addCleanup(peer_side.close)
        name = f'room:{room_id.value}'
        channel = kernel.channels.kernel_attach_world_channel_atomic(name, kernel_side, source=room_id.value)
        self.assertEqual(room.shell_state, SHELL_ATTACHED)
        self.assertIn(channel, kernel.channels.world_channels(), 'подключённая оболочка — мир в переписи лока')
        detached = kernel.channels.kernel_detach_world_channel_atomic(name)
        self.assertIs(detached, channel)
        self.assertFalse(channel.is_closed, 'исключение из коллекции — под замком; закрытие — вне замка у вызывающего')
        self.assertNotIn(channel, kernel.channels.world_channels())
        channel.close()
        self.assertIsNone(kernel.channels.kernel_detach_world_channel_atomic(name), 'повторно — нечего')

    def test_attach_and_detach_are_atomic_operations_and_the_only_doors(self):
        from kernel.channels.manager import KernelChannelManager
        for door in (KernelChannelManager.kernel_attach_world_channel_atomic,
                     KernelChannelManager.kernel_detach_world_channel_atomic):
            self.assertEqual(getattr(door, '__fmaos_operation__', None), 'atomic', door.__name__)
        self.assertFalse(hasattr(KernelChannelManager, 'attach_world_channel'))
        self.assertFalse(hasattr(KernelChannelManager, 'detach_world_channel'))

    def test_duplicate_channel_name_is_refused_without_a_leak(self):
        kernel, _ = self.make_channels_kernel()
        first_side, first_peer = memory_endpoint_pair('dup-1')
        second_side, second_peer = memory_endpoint_pair('dup-2')
        self.addCleanup(first_peer.close)
        self.addCleanup(second_peer.close)
        channel = kernel.channels.kernel_attach_world_channel_atomic('dup', first_side, source='dup')
        with self.assertRaises(ValueError):
            kernel.channels.kernel_attach_world_channel_atomic('dup', second_side, source='dup')
        self.assertTrue(second_side._closed, 'отвергнутая конечная точка закрыта')
        self.assertFalse(channel.is_closed)

    def test_local_room_has_no_shell_state(self):
        kernel, _ = self.make_channels_kernel()
        room_id, _root = self.room(kernel)
        self.assertIsNone(kernel.activities.kernel_get_activity_atomic(room_id).shell_state)
