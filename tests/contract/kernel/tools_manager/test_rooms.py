# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.10 §3 п.11: комнаты (арх 030 §1–§2; приложение §4): иерархия `RoomActivity`, `kernel_try_create_room_atomic`
/ `kernel_create_room_async`, стартовые сообщения корневой, тело-ждун: корневая-тул вернулась → комната завершилась
штатно, лента цела, ответ комнаты — ответ корневой; удалённые — заход 1.14."""
from kernel.activities import IsolationNotSupportedError
from kernel.entities.activity import (ISOLATION_CONTAINER, ISOLATION_PROCESS, AgentActivityParams, LocalRoomActivity,
                                      RemoteContainerRoomActivity, RemoteProcessRoomActivity, RemoteRoomActivity,
                                      RoomActivity, RoomLaunchParams, ToolActivity, ToolLaunchParams)
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, ToolsAsyncContractCase, as_module


class RoomsTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.acts = self.kernel.activities

    def test_hierarchy_and_local_creation(self):
        with as_module('tester'):
            room_id = self.acts.kernel_try_create_room_atomic(None, RoomLaunchParams(AgentActivityParams()))
        room = self.acts.kernel_get_activity_atomic(room_id)
        self.assertIsInstance(room, LocalRoomActivity)
        self.assertIsInstance(room, RoomActivity)
        self.assertIsInstance(room, ToolActivity)
        self.assertEqual(room.tool_name, 'room')
        self.assertTrue(issubclass(RemoteProcessRoomActivity, RemoteRoomActivity))
        self.assertTrue(issubclass(RemoteContainerRoomActivity, RemoteRoomActivity))
        self.assertTrue(issubclass(RemoteRoomActivity, RoomActivity))
        for cls in (RoomActivity, RemoteRoomActivity):
            with self.assertRaises(TypeError):
                cls(None, None, None, None, None, None, (), 'kernel', None)

    def test_try_create_returns_none_for_remote_rooms(self):
        with as_module('tester'):
            for isolation in (ISOLATION_PROCESS, ISOLATION_CONTAINER):
                self.assertIsNone(self.acts.kernel_try_create_room_atomic(
                    None, RoomLaunchParams(AgentActivityParams(), isolation=isolation)))

    async def test_async_creation_delegates_locally_and_refuses_remote_until_1_14(self):
        with as_module('tester'):
            room_id = await self.acts.kernel_create_room_async(None, RoomLaunchParams(AgentActivityParams()))
            self.assertIsInstance(self.acts.kernel_get_activity_atomic(room_id), LocalRoomActivity)
            with self.assertRaises(IsolationNotSupportedError):
                await self.acts.kernel_create_room_async(None, RoomLaunchParams(AgentActivityParams(),
                                                                                 isolation=ISOLATION_PROCESS))

    def test_start_messages_land_in_the_root_feed(self):
        start = (Message((TextChunk('role: helper'),)), Message((TextChunk('task: summarize'),)))
        with as_module('tester'):
            room_id = self.acts.kernel_try_create_room_atomic(None, RoomLaunchParams(AgentActivityParams(start_messages=start)))
        root = self.acts.kernel_get_activity_info_atomic(room_id).root_activity_id
        self.assertEqual(self.texts(self.kernel, root), ['role: helper', 'task: summarize'])
        self.assertEqual(self.acts.kernel_get_message_at_atomic(root, 0).author, root, 'автор по умолчанию — корневая')
        self.register(self.kernel, 'noop')
        with as_module('tester'):
            room_id = self.acts.kernel_try_create_room_atomic(
                None, RoomLaunchParams(ToolLaunchParams('noop', start_messages=(Message((TextChunk('hint'),)),))))
        root = self.acts.kernel_get_activity_info_atomic(room_id).root_activity_id
        texts = self.texts(self.kernel, root)
        self.assertEqual(len(texts), 2)
        self.assertTrue(texts[0].startswith('# '), 'первое — аргументы от ядра')
        self.assertEqual(texts[1], 'hint')

    async def test_waiter_ends_the_room_when_the_tool_root_returns(self):
        async def answer(**kwargs):
            return 'the answer'

        self.register(self.kernel, 'answer', answer)
        finished = self.collect(self.kernel, TOOL_FINISHED)
        outer_room, outer_root = self.room(self.kernel)
        texts = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: texts.__setitem__(p.activity_id, self.texts(self.kernel, p.activity_id)))
        with as_module('tester'):
            room_id = self.acts.kernel_try_create_room_atomic(outer_root, RoomLaunchParams(ToolLaunchParams('answer')))
        root = self.acts.kernel_get_activity_info_atomic(room_id).root_activity_id
        await self.wait_gone(self.kernel, room_id)
        self.assertFalse(self.acts.kernel_activity_exists_atomic(root))
        order = [(p.tool_name, p.outcome) for p in finished]
        self.assertEqual(order, [('answer', 'result'), ('room', 'void')], 'сначала корневая, потом комната')
        self.assertEqual(texts[room_id][-1], 'the answer', 'ответ комнаты — ответ корневой; финал ждуна не пишется')
        self.assertEqual(self.acts.kernel_get_child_activities_atomic(outer_root), ())

    async def test_waiter_is_in_the_running_registry_and_owned_by_the_kernel(self):
        with as_module('tester'):
            room_id = self.acts.kernel_try_create_room_atomic(None, RoomLaunchParams(AgentActivityParams()))
        await self.wait_for(lambda: any(r.activity_id == room_id for r in self.kernel.tools.kernel_get_running_tools_atomic()))
        record = [r for r in self.kernel.tools.kernel_get_running_tools_atomic() if r.activity_id == room_id][0]
        self.assertEqual((record.tool_name, record.owner), ('room', 'kernel'))
        self.assertFalse(self.kernel.tools.kernel_tool_exists_atomic('room'), 'тул room ядро не регистрирует')
        with as_module('tester'):
            self.acts.kernel_delete_room_long_atomic(room_id)
        await self.wait_for(lambda: not any(r.activity_id == room_id for r in self.kernel.tools.kernel_get_running_tools_atomic()))
