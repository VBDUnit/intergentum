# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Флаг тула `pause_aware` (арх 044 §7г; решение владельца 30.10): тул сам соблюдает паузу — ядро не задерживает старт
его тела на паузе мира. Флаг — строго `bool`, только у полной регистрации, после регистрации не меняется. Не меняется
остальное: функция-проверка запуска держится, вложенные вызовы — рождения и держатся, таймаут на паузе стоит,
удаление тула ждёт работающее тело как у всех."""
import asyncio

from kernel.tools import OUTCOME_STOPPED, ToolChanges, ToolRegistrationError
from kernel.tools.model import STAGE_RUNNING, STAGE_WAITING_RESUME
from tests.contract.kernel.tools_manager._support import (DESCRIPTION, TICK, TOOL_FINISHED, ToolsAsyncContractCase,
                                                          as_module)

#: Сколько тест стоит на паузе, убеждаясь, что удержанное тело не началось.
HOLD = 0.4


async def aware_forever(**kwargs):
    """Тело с флагом: на паузе стартует и живёт, пока его не остановят."""
    while True:
        await asyncio.sleep(0.02)


class PauseAwareRegistrationTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel(globals_pause_poll_period=0.05)

    async def test_the_flag_is_off_by_default(self):
        info = self.register(self.kernel, 'plain', aware_forever)
        self.assertIs(info.pause_aware, False)

    async def test_the_flag_is_seen_in_the_descriptor(self):
        info = self.register(self.kernel, 'aware', aware_forever, pause_aware=True)
        self.assertIs(info.pause_aware, True)
        with as_module('tester'):
            self.assertIs(self.kernel.tools.kernel_get_tool_info_atomic('aware').pause_aware, True)

    async def test_the_flag_is_strictly_bool(self):
        for value in (1, 'yes', None, 0):
            with self.subTest(value=value):
                with self.assertRaises(ToolRegistrationError) as caught:
                    self.register(self.kernel, f'bad_{type(value).__name__}', aware_forever, pause_aware=value)
                self.assertIn('pause_aware', str(caught.exception))

    async def test_an_update_keeps_the_flag(self):
        self.register(self.kernel, 'aware', aware_forever, pause_aware=True)
        with as_module('tester'):
            info = self.kernel.tools.kernel_update_tool_atomic('aware', ToolChanges(
                description={'ru': 'новое', 'en': 'new'}, default_timeout=5))
        self.assertIs(info.pause_aware, True, 'изменение тула флаг не теряет')

    async def test_room_and_simple_registrations_do_not_take_the_flag(self):
        with self.assertRaises(TypeError):
            self.register_tool_room(self.kernel, 'room_tool', pause_aware=True)
        with as_module('tester'):
            with self.assertRaises(TypeError):
                self.kernel.tools.kernel_register_simple_tool_atomic(
                    'simple', aware_forever, DESCRIPTION, (), (), external=False, default_timeout=0,
                    pause_aware=True)


class PauseAwareStartTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel(globals_pause_poll_period=0.05)
        self.room_id, self.root = self.room(self.kernel)
        self.addCleanup(self.kernel.globals.kernel_resume_world_atomic)

    def stage_of(self, activity_id):
        records = {r.activity_id: r for r in self.kernel.tools.kernel_get_running_tools_atomic()}
        return records[activity_id].stage if activity_id in records else None

    async def test_a_flagged_tool_born_on_pause_starts_at_once(self):
        started = []

        async def body(**kwargs):
            started.append(True)
            await asyncio.sleep(3600)
        self.register(self.kernel, 'aware', body, pause_aware=True)
        self.kernel.globals.kernel_pause_world_atomic()
        activity_id = self.launch(self.kernel, self.root, 'aware')
        self.assertTrue(await self.wait_for(lambda: started, 2.0), 'тело с флагом стартовало на паузе')
        self.assertEqual(self.stage_of(activity_id), STAGE_RUNNING)

    async def test_the_launch_check_of_a_flagged_tool_is_still_held(self):
        started, checked = [], []

        async def body(**kwargs):
            started.append(True)

        async def check():
            checked.append(True)
            return True
        self.register(self.kernel, 'aware', body, pause_aware=True)
        self.kernel.globals.kernel_pause_world_atomic()
        activity_id = self.launch(self.kernel, self.root, 'aware', launch_check=check)
        await asyncio.sleep(HOLD)
        self.assertEqual((started, checked), ([], []), 'функция-проверка — код вызывающего: держится')
        self.assertEqual(self.stage_of(activity_id), STAGE_WAITING_RESUME)
        self.kernel.globals.kernel_resume_world_atomic()
        await self.wait_gone(self.kernel, activity_id)
        self.assertEqual((started, checked), ([True], [True]))

    async def test_a_nested_call_from_a_flagged_body_is_held(self):
        nested = []
        launched = []

        async def child(**kwargs):
            nested.append(True)

        async def parent(**kwargs):
            current = self.kernel.tools.kernel_get_current_activity_atomic()
            launched.append(self.launch(self.kernel, current.id, 'child'))
            await asyncio.sleep(3600)
        self.register(self.kernel, 'child', child)
        self.register(self.kernel, 'aware', parent, pause_aware=True)
        self.kernel.globals.kernel_pause_world_atomic()
        self.launch(self.kernel, self.root, 'aware')
        self.assertTrue(await self.wait_for(lambda: launched, 2.0), 'родитель с флагом работает на паузе')
        await asyncio.sleep(HOLD)
        self.assertEqual(nested, [], 'вложенный тул без флага — рождение: держится')
        self.assertEqual(self.stage_of(launched[0]), STAGE_WAITING_RESUME)
        self.kernel.globals.kernel_resume_world_atomic()
        self.assertTrue(await self.wait_for(lambda: nested, 2.0))

    async def test_the_timeout_of_a_flagged_body_stands_on_pause(self):
        self.register(self.kernel, 'aware', aware_forever, pause_aware=True, default_timeout=1)
        finished = self.collect(self.kernel, TOOL_FINISHED)
        self.kernel.globals.kernel_pause_world_atomic()
        activity_id = self.launch(self.kernel, self.root, 'aware')
        await self.wait_for(lambda: self.stage_of(activity_id) == STAGE_RUNNING, 2.0)
        await asyncio.sleep(1.3)
        self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(activity_id), 'таймаут на паузе стоит')
        self.kernel.globals.kernel_resume_world_atomic()
        await self.wait_gone(self.kernel, activity_id)
        self.assertEqual([p.stop_reason for p in finished if p.activity_id == activity_id], ['timeout'],
                         'после снятия таймаут пошёл')

    async def test_deleting_a_flagged_tool_on_pause_waits_for_its_running_body(self):
        release = asyncio.Event()

        async def body(**kwargs):
            await release.wait()
            return 'done'
        self.register(self.kernel, 'aware', body, pause_aware=True)
        finished = self.collect(self.kernel, TOOL_FINISHED)
        self.kernel.globals.kernel_pause_world_atomic()
        activity_id = self.launch(self.kernel, self.root, 'aware')
        await self.wait_for(lambda: self.stage_of(activity_id) == STAGE_RUNNING, 2.0)
        with as_module('tester'):
            deleting = asyncio.ensure_future(self.kernel.tools.kernel_delete_tool_async('aware'))
        await asyncio.sleep(TICK * 5)
        self.assertFalse(deleting.done(), 'работающее тело — удаление ждёт его, как у всех')
        release.set()
        await asyncio.wait_for(deleting, 2.0)
        self.assertFalse(self.kernel.tools.kernel_tool_exists_atomic('aware'), 'удаление дошло на паузе')
        self.assertEqual([p.outcome for p in finished if p.activity_id == activity_id], ['result'])
        self.assertNotIn(OUTCOME_STOPPED, [p.outcome for p in finished if p.activity_id == activity_id])
        self.assertTrue(self.kernel.globals.kernel_is_world_paused_atomic(), 'удаление паузу не снимает')
