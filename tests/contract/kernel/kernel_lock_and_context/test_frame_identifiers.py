# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кадр контекста действия несёт идентификаторы активности и комнаты самими `Identifier`, не текстом (второе
ревью, S-03; арх 040 §2.1: кадр — «имена и id»). Парсеров текста кадра в ядре нет: один тип — ноль разборов,
и агентная активность в кадре читается так же, как инструментальная."""
from kernel.action_context import ActionFrame, frame_scope
from kernel.entities.activity import AgentActivityParams
from kernel.entities.identifiers import RoomId, ToolActivityId
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module, text_message

TOOL_ID = ToolActivityId('tool_bell_0112300497_6br_earnest_bell')
ROOM_ID = RoomId('room_bell_0112300497_6br_earnest_bell')


class FrameIdentifiersTest(UnitsContractCase):
    def test_frame_takes_identifiers_and_refuses_text(self):
        frame = ActionFrame(kind='tool_body', module='files', activity=TOOL_ID, room=ROOM_ID, entity='read_file')
        self.assertIs(frame.activity, TOOL_ID)
        self.assertIs(frame.room, ROOM_ID)
        for field, value in (('activity', TOOL_ID.value), ('room', ROOM_ID.value), ('activity', 42)):
            with self.subTest(field=field, value=value):
                with self.assertRaises(TypeError):
                    ActionFrame(kind='tool_body', module='files', entity='read_file', **{field: value})

    def test_agent_activity_in_the_frame_is_read_without_parsing(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        with as_module('tester'):
            agent_id = acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        with frame_scope(ActionFrame(kind='tool_body', module='tester', activity=agent_id, room=room_id,
                                     entity='probe')):
            current = kernel.tools.kernel_get_current_activity_atomic()
            message_id = acts.kernel_add_message_atomic(root, text_message('from agent'))
        self.assertEqual(current.id, agent_id)
        self.assertEqual(acts.kernel_get_message_atomic(root, message_id).author, agent_id,
                         'автор по умолчанию — активность из кадра, какого бы вида она ни была')
