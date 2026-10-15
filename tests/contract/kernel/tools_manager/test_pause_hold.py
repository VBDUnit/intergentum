# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запуск тела на паузе мира (ТЗ 1.15з §2.4; вердикты 3 и 8; канон 020 «строгая пауза»): тул, родившийся на паузе,
не начинает работать до снятия — ни функция-проверка, ни тело; стадия записи — «ждёт снятия паузы», таймаут не идёт.
Отмена и снос во время удержания проходят сквозь паузу: финал «остановлен», тело так и не начиналось. Удаление тула
с ожиданием на паузе снимает его удержанные, ещё не начавшие работу тела и не ждёт снятия (вердикт к пункту 2 разбора
дедлоков: одно правило с шагом эффектора, ждущим снятия). Держатся только тела модулей: тело ядра (ждун комнаты) идёт
сразу."""
import asyncio

from kernel.tools import OUTCOME_STOPPED
from kernel.tools.model import STAGE_WAITING_RESUME
from tests.contract.kernel.tools_manager._support import TICK, TOOL_FINISHED, ToolsAsyncContractCase, as_module

def configure_room(agent, **arguments):
    """Функция настройки корневой-агента: принять как есть (корень — агент, тела модуля у комнаты нет)."""
    return True


#: Сколько тест стоит на паузе, убеждаясь, что тело не началось: десятки тактов тикера и периодов опроса.
HOLD = 0.4


class PauseHoldTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel(globals_pause_poll_period=0.05)
        self.room_id, self.root = self.room(self.kernel)
        self.started = []
        self.checked = []

        async def body(**kwargs):
            self.started.append(True)
            return 'done'

        async def check():
            self.checked.append(True)
            return True

        self.body = body
        self.check = check

    def stage_of(self, activity_id):
        records = {r.activity_id: r for r in self.kernel.tools.kernel_get_running_tools_atomic()}
        return records[activity_id].stage if activity_id in records else None

    async def test_a_tool_born_on_pause_starts_only_after_resume(self):
        self.register(self.kernel, 'held', self.body)
        self.kernel.globals.kernel_pause_world_atomic()
        activity_id = self.launch(self.kernel, self.root, 'held', launch_check=self.check)
        await asyncio.sleep(HOLD)
        self.assertEqual((self.started, self.checked), ([], []), 'на паузе ни проверка, ни тело не начинаются')
        self.assertEqual(self.stage_of(activity_id), STAGE_WAITING_RESUME)
        self.kernel.globals.kernel_resume_world_atomic()
        await self.wait_gone(self.kernel, activity_id)
        self.assertEqual((self.started, self.checked), ([True], [True]))

    async def test_the_timeout_does_not_run_while_the_start_is_held(self):
        self.register(self.kernel, 'short', self.body, default_timeout=1)
        finished = self.collect(self.kernel, TOOL_FINISHED)
        self.kernel.globals.kernel_pause_world_atomic()
        activity_id = self.launch(self.kernel, self.root, 'short')
        await asyncio.sleep(1.3)
        self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(activity_id), 'таймаут на паузе не идёт')
        self.kernel.globals.kernel_resume_world_atomic()
        await self.wait_gone(self.kernel, activity_id)
        self.assertEqual([(p.outcome, p.stop_reason) for p in finished if p.activity_id == activity_id],
                         [('result', None)], 'после снятия тело отработало штатно, не по таймауту')

    async def test_deletion_during_the_hold_passes_through_the_pause(self):
        self.register(self.kernel, 'held', self.body)
        finished = self.collect(self.kernel, TOOL_FINISHED)
        self.kernel.globals.kernel_pause_world_atomic()
        try:
            activity_id = self.launch(self.kernel, self.root, 'held')
            await asyncio.sleep(TICK * 5)
            with as_module('tester'):
                await asyncio.wait_for(self.kernel.activities.kernel_delete_activity_async(activity_id), 2.0)
            self.assertFalse(self.kernel.activities.kernel_activity_exists_atomic(activity_id))
            self.assertEqual([p.outcome for p in finished if p.activity_id == activity_id], [OUTCOME_STOPPED])
            self.assertEqual(self.started, [], 'тело так и не начиналось')
            self.assertTrue(self.kernel.globals.kernel_is_world_paused_atomic(), 'снос паузу не снимает')
        finally:
            self.kernel.globals.kernel_resume_world_atomic()

    async def test_deleting_the_tool_on_pause_stops_its_held_bodies_without_waiting_for_resume(self):
        self.register(self.kernel, 'held', self.body)
        finished = self.collect(self.kernel, TOOL_FINISHED)
        self.kernel.globals.kernel_pause_world_atomic()
        try:
            activity_id = self.launch(self.kernel, self.root, 'held')
            await self.wait_for(lambda: self.stage_of(activity_id) == STAGE_WAITING_RESUME)
            with as_module('tester'):
                await asyncio.wait_for(self.kernel.tools.kernel_delete_tool_async('held'), 2.0)
            self.assertFalse(self.kernel.tools.kernel_tool_exists_atomic('held'), 'удаление дошло на паузе')
            self.assertEqual([p.outcome for p in finished if p.activity_id == activity_id], [OUTCOME_STOPPED])
            self.assertEqual((self.started, self.checked), ([], []), 'тело так и не начиналось')
            self.assertTrue(self.kernel.globals.kernel_is_world_paused_atomic(), 'удаление паузу не снимает')
        finally:
            self.kernel.globals.kernel_resume_world_atomic()

    async def test_a_room_waiter_is_a_kernel_body_and_is_not_held(self):
        self.register_agent_room(self.kernel, 'agent_room', configure_room)
        self.kernel.globals.kernel_pause_world_atomic()
        try:
            room_id = self.launch(self.kernel, self.root, 'agent_room')
            await asyncio.sleep(HOLD)
            self.assertNotEqual(self.stage_of(room_id), STAGE_WAITING_RESUME, 'ждун комнаты — тело ядра: идёт сразу')
            self.assertIsNotNone(self.stage_of(room_id), 'комната жива')
        finally:
            self.kernel.globals.kernel_resume_world_atomic()
