# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §1 п.28 (1.15д, часть А): оболочка процессной комнаты проходит три состояния — «заказана» → «соединяется с
телом» → «тело подключено»; переходы — атомарные операции под `KernelLock` родителя; присоединение канала мира к
коллекции и его исключение — атомарные операции менеджера каналов, закрытие канала — вне замка у вызывающего;
у локальной комнаты состояния нет."""
from kernel.entities.activity import SHELL_ATTACHED, SHELL_CONNECTING, SHELL_ORDERED, ToolLaunchParams
from kernel.launch_config import LaunchConfiguration
from tests._support import world
from tests.contract.kernel.process_rooms._support import ChannelsContractCase, as_module, memory_endpoint_pair
from tests.contract.kernel.tools_manager._support import A
from tests.contract.kernel.process_rooms._support import wait_until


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
        channel = kernel.channels.kernel_open_world_channel_non_atomic(name, kernel_side, source=room_id.value,
                                                                       room_id=room_id)
        self.assertEqual(room.shell_state, SHELL_ATTACHED)
        self.assertIn(channel, kernel.channels.world_channels(), 'подключённая оболочка — мир в переписи лока')
        detached = kernel.channels.kernel_detach_world_channel_atomic(name)
        self.assertIs(detached, channel)
        self.assertFalse(channel.is_closed, 'исключение из коллекции — под замком; закрытие — вне замка у вызывающего')
        self.assertNotIn(channel, kernel.channels.world_channels())
        channel.close()
        self.assertIsNone(kernel.channels.kernel_detach_world_channel_atomic(name), 'повторно — нечего')

    def test_threads_of_a_channel_attached_under_the_lock_are_not_under_the_lock(self):
        """Канал рождается в атомарной операции, а его потоки живут актами чтения и записи: контекст замка им не
        достаётся — иначе гейт З-10 убил бы их молча (стенд 1.15д: заказ ребёнку не уходил)."""
        from kernel.atomic import GATE_ACT, assert_allowed_here
        from kernel.entities.message import Message
        from kernel.entities.chunks import TextChunk
        from tests.contract.kernel.process_rooms._support import MemoryEndpoint, Peer

        class Gated(MemoryEndpoint):
            def read_step(self, timeout):
                assert_allowed_here(GATE_ACT)
                return super().read_step(timeout)

            def write_all(self, data):
                assert_allowed_here(GATE_ACT)
                return super().write_all(data)
        kernel, _ = self.make_channels_kernel()
        kernel_side, peer_side = Gated('gated-kernel'), MemoryEndpoint('gated-peer')
        kernel_side._peer, peer_side._peer = peer_side, kernel_side
        self.addCleanup(peer_side.close)
        channel = kernel.channels.kernel_open_world_channel_non_atomic('gated', kernel_side, source='gated')
        peer = Peer(kernel, peer_side)
        self.addCleanup(peer.close)
        data, _hold = channel.protocol.encode_message(Message((TextChunk('вниз'),)))
        channel.enqueue_service(data)
        self.assertIsNotNone(peer.next_unit(Peer.is_message), 'писатель канала жив и пишет актом')
        peer.send_message(Message((TextChunk('вверх'),)))
        self.assertTrue(wait_until(lambda: channel.messages_pending() == 1), 'читатель канала жив и читает актом')
        self.assertFalse(channel.is_closed)
        self.assert_no_warnings(kernel)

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
        channel = kernel.channels.kernel_open_world_channel_non_atomic('dup', first_side, source='dup')
        with self.assertRaises(ValueError):
            kernel.channels.kernel_open_world_channel_non_atomic('dup', second_side, source='dup')
        self.assertTrue(second_side._closed, 'отвергнутая конечная точка закрыта')
        self.assertFalse(channel.is_closed)

    def test_channel_threads_are_born_outside_the_kernel_lock(self):
        """ТЗ 1.15ж, пакет 2.9 (X-14, вердикт 2.4): канал с потоками строится до замка; под замком — только запись и
        переходы; потоки стартуют после присоединения."""
        kernel, _ = self.make_channels_kernel()
        seen = []
        original = kernel.channels.kernel_attach_world_channel_atomic

        def spy(channel, report=None):
            seen.append(channel._reader is None and channel._writer is None)
            return original(channel, report)
        kernel.channels.kernel_attach_world_channel_atomic = spy
        side, peer_side = memory_endpoint_pair('threads')
        self.addCleanup(peer_side.close)
        channel = kernel.channels.kernel_open_world_channel_non_atomic('threads', side, source='threads')
        self.assertEqual(seen, [True], 'под замком у канала ещё нет потоков')
        self.assertIsNotNone(channel._reader)

    def test_duplicate_name_with_an_act_endpoint_owning_its_talons_is_a_value_error_and_the_talons_are_closed(self):
        """ТЗ 1.15ж, пакет 2.9 (CH-13): отвергнутую точку, которая закрывается актами (`stdio.close`), закрывают вне
        замка — `ValueError`, а не ошибка гейта, и талоны погашены."""
        from kernel.acts import TalonError
        from kernel.acts import names as act_names
        from kernel.channels.endpoint import ActEndpoint
        kernel, _ = self.make_channels_kernel()
        first_side, first_peer = memory_endpoint_pair('dup-act-1')
        self.addCleanup(first_peer.close)
        kernel.channels.kernel_open_world_channel_non_atomic('dup-act', first_side, source='dup-act')
        get = kernel.acts.kernel_get_act_atomic
        argv = (world.PYTHON, '-c', 'import sys; sys.stdin.buffer.read()')
        handles = get(act_names.PROC_SPAWN_ACT_NAME).run(argv, None, None).value
        self.addCleanup(lambda: get(act_names.PROC_KILL_ACT_NAME).run(handles.process, False))
        endpoint = ActEndpoint(kernel, read_talon=handles.stdout, write_talon=handles.stdin, chunk_size=4096,
                               owns_talons=True, name='dup-act-2')
        with self.assertRaises(ValueError):
            kernel.channels.kernel_open_world_channel_non_atomic('dup-act', endpoint, source='dup-act')
        with self.assertRaises(TalonError):
            get(act_names.STDIO_WRITE_SYNC_ACT_NAME).run(handles.stdin, b'x')     # талон записи погашен

    def test_local_room_has_no_shell_state(self):
        kernel, _ = self.make_channels_kernel()
        room_id, _root = self.room(kernel)
        self.assertIsNone(kernel.activities.kernel_get_activity_atomic(room_id).shell_state)
