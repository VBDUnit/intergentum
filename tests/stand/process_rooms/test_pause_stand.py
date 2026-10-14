# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пауза мира на настоящих процессах (ТЗ 1.15з §2.4, §2.6; вердикты 3, 5, 8; канон bootstrap §8б): пауза корня —
ребёнок процессной комнаты видит её флагом общего сегмента.

- Пуск ребёнка — движок: на паузе процесс поднимается, заказ корневой доставляется, корневая рождается, но её тело
  стоит до снятия; после снятия ребёнок отвечает и выходит штатно.
- Снос процессной комнаты на паузе (операция оператора) — ребёнок завершается на паузе в срок и сам, а не добит.
- Конец входа у ребёнка на паузе («сирота») — реакция по `[eof]` как всегда: отмена корня проходит сквозь паузу."""
import asyncio

from kernel.entities.activity import ToolLaunchParams
from tests.stand.process_rooms._support import CHILD_DEADLINE, ProcessRoomStandCase, as_module, wait_until_async

#: Период опроса флага паузы у родителя (ребёнок берёт свой из настроек набора — умолчание).
POLL = 0.05
#: Сколько стенд ждёт на паузе после того, как ребёнок поднял корень: тело корня за это время ответило бы.
HOLD = 1.5


class PauseStandTest(ProcessRoomStandCase):
    async def paused_room(self, tool_name, arguments=()):
        """Родитель на паузе; процессная комната с корнем-тулом; дождаться, пока ребёнок поднимет корень (первое
        сообщение корневой — запись вызова — пришло в зеркало)."""
        kernel = await self.parent_kernel(globals_pause_poll_period=POLL)
        logs = self.mirror_log(kernel)
        kernel.globals.kernel_pause_world_atomic()
        self.addCleanup(lambda: kernel.globals.kernel_resume_world_atomic() if kernel.is_alive() else None)
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(
                None, ToolLaunchParams(tool_name, tuple(arguments)), 'process')
        log = logs[room_id]
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.child_process_of(room_id) is not None,
                                               CHILD_DEADLINE), 'пуск ребёнка — движок: на паузе он идёт')
        self.assertTrue(await wait_until_async(lambda: len(log) >= 1, CHILD_DEADLINE),
                        'ребёнок получил заказ и поднял корневую: запись вызова пришла в зеркало')
        return kernel, room_id, log

    async def test_on_pause_the_child_is_launched_but_its_root_waits_for_the_resume(self):
        kernel, room_id, log = await self.paused_room('stand_answer', (('text', 'вопрос'),))
        await asyncio.sleep(HOLD)
        self.assertNotIn('ответ: вопрос', log, 'тело корневой ребёнка на паузе не начиналось')
        kernel.globals.kernel_resume_world_atomic()
        await self.gone(kernel, room_id)
        self.assertIn('ответ: вопрос', log, 'после снятия ребёнок ответил')
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0)

    async def test_deleting_a_process_room_on_pause_lets_the_child_exit_by_itself(self):
        kernel, room_id, _log = await self.paused_room('stand_hang')
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(room_id)
        self.assertTrue(await wait_until_async(lambda: kernel.rooms.exit_code_of(room_id) is not None, CHILD_DEADLINE))
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0, 'ребёнок завершился на паузе сам, не добит')
        self.assertTrue(kernel.globals.kernel_is_world_paused_atomic(), 'снос комнаты паузу не снимает')

    async def test_end_of_input_on_pause_cancels_the_root_through_the_pause(self):
        kernel, room_id, _log = await self.paused_room('stand_hang')
        kernel.rooms.channel_of(room_id).close_write()        # родителя «нет»: у ребёнка конец входа
        await self.gone(kernel, room_id)
        self.assertEqual(kernel.rooms.exit_code_of(room_id), 0, 'реакция [eof] на паузе — как всегда: сирота вышел сам')
