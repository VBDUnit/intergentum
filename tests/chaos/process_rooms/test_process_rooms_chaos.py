# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.13: мусор в канале ребёнка — канал закрывается, комната умирает честно, жнецов не остаётся;
краш ребёнка посреди потока сообщений вниз — смерть тула-комнаты с ошибкой, родитель жив и рожает следующую комнату.
Обрыв канала (сирота) и переполнение очереди записи — в стенде и contract-тестах захода."""
from kernel.entities.activity import ToolLaunchParams
from kernel.tools.model import OUTCOME_VOID
from tests.stand.process_rooms._support import (CHILD_DEADLINE, OUTCOME_ERROR, ProcessRoomStandCase, as_module, text,
                                                wait_until_async)

#: Сообщений вниз во время краша: хватает, чтобы отправитель был занят в момент смерти ребёнка.
FLOOD = 300


class ProcessRoomChaosTest(ProcessRoomStandCase):
    async def _hanging_room(self, kernel):
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('stand_hang'), 'process')
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.channel_of(room_id) is not None, CHILD_DEADLINE))
        return room_id

    async def test_garbage_into_the_child_closes_its_channel_and_the_room_dies_honestly(self):
        kernel = await self.parent_kernel()
        outcomes = self.finished(kernel)
        room_id = await self._hanging_room(kernel)
        kernel.rooms.channel_of(room_id).endpoint.write_all(b'\x00\xffnot a frame at all\xfe' * 64)
        await self.gone(kernel, room_id)
        self.assertIn(room_id, outcomes, 'комната закончилась исходом, а не повисла')
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.reapers_pending() == 0, CHILD_DEADLINE))
        self.assertIsNotNone(kernel.rooms.exit_code_of(room_id), 'процесс ребёнка вышел и подобран')

    async def test_crash_during_downstream_flood_is_an_error_and_the_parent_lives_on(self):
        kernel = await self.parent_kernel()
        outcomes = self.finished(kernel)
        room_id = await self._hanging_room(kernel)
        child = kernel.rooms.child_process_of(room_id)
        with as_module('neighbour'):
            for index in range(FLOOD):
                kernel.activities.kernel_add_message_atomic(room_id, text(f'поток {index}'))
        await child.kill_async(tree=True)
        await self.gone(kernel, room_id)
        self.assertEqual(outcomes[room_id][0], OUTCOME_ERROR)
        self.assertIn('код выхода', outcomes[room_id][1])
        with as_module('tester'):
            next_id = kernel.activities.kernel_create_tool_room_atomic(
                None, ToolLaunchParams('stand_answer', (('text', 'после краша'),)), 'process')
        await self.gone(kernel, next_id)
        self.assertEqual(outcomes[next_id][0], OUTCOME_VOID, 'родитель после краша соседа рожает комнаты штатно')
