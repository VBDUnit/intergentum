# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.9 (§1 п.11–13; записка §4.4): «добавить, если такого id в ленте нет» — общий кирпич обеих перекачек;
заказанная родителем комната у ребёнка — с данными идентификаторами, локальная, без эмиттера; комнатный тул
настраивает корневую там, где она живёт; аргумент изоляции у ребёнка не действует."""
from kernel.activities import ActivityParamsError
from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
from kernel.entities.identifiers import AgentActivityId, RoomId, ToolActivityId
from kernel.events import FORM_SYNC
from kernel.tools import RoomAgentRootCreateParameters
from tests.contract.kernel.data_units._support import as_activity
from tests.contract.kernel.process_rooms._support import ChannelsContractCase, LaunchParams, as_module, text
from tests.contract.kernel.tools_manager._support import A, DESCRIPTION


def configure_with_task(agent, **arguments):
    """Функция настройки корневой: кладёт задачу из аргументов вызова сообщением."""
    from kernel.entities.chunks import TextChunk
    from kernel.entities.message import Message
    agent.feed.add_message_atomic(Message((TextChunk(f'задача: {arguments["task"]}'),)))
    return True


class AddIfAbsentTest(ChannelsContractCase):
    def test_second_add_of_the_same_id_changes_nothing_and_is_silent(self):
        kernel, _ = self.make_channels_kernel()
        room_id, _root = self.room(kernel)
        added = []
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic('after_kernel_add_message_if_absent_atomic',
                                                  lambda payload: added.append(payload.message_id) and None, FORM_SYNC)
        message = text('один раз')
        with as_module('pump'):
            self.assertTrue(kernel.activities.kernel_add_message_if_absent_atomic(room_id, message))
            self.assertFalse(kernel.activities.kernel_add_message_if_absent_atomic(room_id, message))
            copy = text('та же личность', identifier=message.id)
            self.assertFalse(kernel.activities.kernel_add_message_if_absent_atomic(room_id, copy))
        self.assertEqual(kernel.activities.kernel_get_feed_length_atomic(room_id), 1)
        self.assertEqual(added, [message.id], 'события — только у настоящего добавления')


class MirroredTimeTest(ChannelsContractCase):
    def test_mirrored_message_keeps_the_time_of_the_child(self):
        """ТЗ 1.15ж, пакет 6.24 (вердикт 8.1, старые-10): зеркало хранит время сообщения ребёнка — порядок ленты
        ребёнка истина; сообщение без времени штампуется при укладке, как прежде."""
        import datetime
        from kernel.entities.chunks import TextChunk
        from kernel.entities.message import Message
        kernel, _ = self.make_channels_kernel()
        room_id, _root = self.room(kernel)
        child_time = datetime.datetime(1992, 9, 5, 19, 9, tzinfo=datetime.timezone.utc)
        with as_module('pump'):
            kernel.activities.kernel_add_message_if_absent_atomic(room_id, Message((TextChunk('у ребёнка'),),
                                                                                    time=child_time))
            kernel.activities.kernel_add_message_if_absent_atomic(room_id, text('без времени'))
        feed = kernel.activities.kernel_get_activity_atomic(room_id).feed.snapshot_non_atomic().messages
        self.assertEqual(feed[0].time, child_time)
        self.assertIsNotNone(feed[1].time)


class LaunchedRoomTest(ChannelsContractCase):
    def _launch(self, kernel, request, root_kind=AgentActivityId, meta=()):
        launch = LaunchParams(RoomId.generate(), root_kind.generate(), request, meta)
        with as_module('boot'):
            room_id = kernel.activities.kernel_create_launched_room_atomic(launch)
        return launch, room_id

    def test_agent_root_with_parent_given_ids(self):
        kernel, _ = self.make_channels_kernel()
        launch, room_id = self._launch(kernel, AgentActivityParams(start_messages=(text('старт'),)))
        self.assertEqual(room_id, launch.room_id)
        room = kernel.activities.kernel_get_activity_atomic(room_id)
        self.assertEqual(room.isolation, 'local')
        self.assertEqual(room.root_id, launch.root_id)
        self.assertIsNone(kernel.activities.kernel_get_emitter_atomic(room_id))
        root = kernel.activities.kernel_get_activity_atomic(launch.root_id)
        self.assertEqual(root.room_id, room_id)
        self.assertEqual(kernel.activities.kernel_get_feed_length_atomic(room_id), 1)

    def test_tool_root(self):
        kernel, _ = self.make_channels_kernel()
        from tests.contract.kernel.data_units._support import _ensure_tool
        _ensure_tool(kernel, 'child_tool', (('x', 'значение'),), 'tester')
        launch, room_id = self._launch(kernel, ToolLaunchParams('child_tool', (('x', 'значение'),)), ToolActivityId)
        self.assertEqual(kernel.activities.kernel_get_activity_atomic(room_id).root_id, launch.root_id)
        self.assertTrue(kernel.activities.kernel_activity_exists_atomic(launch.root_id))

    def test_room_tool_configures_here_and_ignores_the_isolation_argument(self):
        kernel, _ = self.make_channels_kernel()
        root = RoomAgentRootCreateParameters(configure_with_task, isolation_argument='isolation', allow_local=True,
                                             allow_process=True)
        with as_module('rooms_owner'):
            kernel.tools.kernel_register_agent_room_tool_atomic(
                'agent_room', DESCRIPTION, (A('isolation', optional=True), A('task')), root, default_timeout=0)
        launch, room_id = self._launch(kernel, ToolLaunchParams('agent_room', (('isolation', 'process'),
                                                                                ('task', 'посчитать'))))
        room = kernel.activities.kernel_get_activity_atomic(room_id)
        self.assertEqual(room.isolation, 'local', 'у ребёнка комната своя, локальная')
        self.assertEqual(room.tool_name, 'agent_room')
        first = kernel.activities.kernel_get_message_at_atomic(room_id, 0)
        self.assertEqual(first.chunks_non_atomic()[0].text, 'задача: посчитать', 'функция настройки — у ребёнка')

    def test_only_from_module_code(self):
        kernel, _ = self.make_channels_kernel()
        room_id, root_id = self.room(kernel)
        launch = LaunchParams(RoomId.generate(), AgentActivityId.generate(), AgentActivityParams())
        with as_activity('tester', root_id, room_id), self.assertRaises(ActivityParamsError):
            kernel.activities.kernel_create_launched_room_atomic(launch)
