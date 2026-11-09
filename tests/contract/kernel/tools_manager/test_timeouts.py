# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.10 §3 п.6: таймаут жизни инструментальной активности (арх 044 §7б; приложение §1, §12): `0` — вечный;
`N` — прерван с замечанием в ленте, событием и удалением; пауза замораживает отсчёт; таймаут ребёнка независим от
родителя; переопределение оператора — только на новые вызовы."""
import asyncio

from tests.contract.kernel.tools_manager._support import keep, TICK, TOOL_FINISHED, ToolsAsyncContractCase


class TimeoutsTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.room_id, self.root = self.room(self.kernel)
        self.gate = []

        async def waiting(**kwargs):
            while not self.gate:
                await self.wait_for(lambda: self.gate, 0.05)
            return 'released'

        self.waiting = waiting

    async def test_zero_is_forever_and_n_seconds_kills_with_a_note(self):
        self.register(self.kernel, 'forever', self.waiting, default_timeout=0)
        self.register(self.kernel, 'short', self.waiting, default_timeout=1)
        texts = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: texts.__setitem__(p.tool_name, self.texts(self.kernel, p.activity_id)))
        forever_id = self.launch(self.kernel, self.root, 'forever')
        finished = self.collect(self.kernel, TOOL_FINISHED)
        short_id = self.launch(self.kernel, self.root, 'short')
        await self.wait_gone(self.kernel, short_id, seconds=5)
        payload = [p for p in finished if p.activity_id == short_id][0]
        self.assertEqual((payload.outcome, payload.stop_reason), ('stopped', 'timeout'))
        self.assertIn('timeout', texts['short'][-1].casefold())
        self.assertIn('1', texts['short'][-1])
        await asyncio.sleep(TICK * 10)
        self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(forever_id), 'вечный не прерывается')
        self.gate.append(True)
        await self.wait_gone(self.kernel, forever_id)

    async def test_custom_timeout_text_of_the_tool(self):
        self.register(self.kernel, 'custom', self.waiting, default_timeout=1,
                      timeout_text={'ru': 'слишком долго', 'en': 'took too long'})
        texts = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: keep(texts, 'feed', self.texts(self.kernel, p.activity_id)))
        activity_id = self.launch(self.kernel, self.root, 'custom')
        await self.wait_gone(self.kernel, activity_id, seconds=5)
        self.assertEqual(texts['feed'][-1], 'took too long')

    async def test_world_pause_freezes_the_countdown(self):
        self.register(self.kernel, 'short', self.waiting, default_timeout=1)
        self.kernel.globals.kernel_pause_world_atomic()
        activity_id = self.launch(self.kernel, self.root, 'short')
        await asyncio.sleep(1.3)
        self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(activity_id), 'на паузе счётчик стоит')
        self.kernel.globals.kernel_resume_world_atomic()
        await self.wait_gone(self.kernel, activity_id, seconds=5)

    async def test_child_timeout_is_independent_of_the_parent(self):
        async def parent(**kwargs):
            activity = self.kernel.tools.kernel_get_current_activity_atomic()
            self.launch(self.kernel, activity.id, 'child')
            return await self.waiting()

        self.register(self.kernel, 'parent', parent, default_timeout=1)
        self.register(self.kernel, 'child', self.waiting, default_timeout=0)
        finished = self.collect(self.kernel, TOOL_FINISHED)
        parent_id = self.launch(self.kernel, self.root, 'parent')
        await self.wait_gone(self.kernel, parent_id, seconds=5)
        self.assertEqual([p.stop_reason for p in finished if p.activity_id == parent_id], ['timeout'])
        children = [r for r in self.kernel.tools.kernel_get_running_tools_atomic() if r.tool_name == 'child']
        self.assertEqual(len(children), 1, 'ребёнок пережил смерть родителя по таймауту')
        self.gate.append(True)
        await self.wait_gone(self.kernel, children[0].activity_id)

    async def test_operator_override_applies_to_new_and_running_calls(self):
        """Решение архитектора 21.10 (ТЗ `TZ_kernel_settings_live` К4): переопределение оператора действует и на новые
        вызовы, и на уже работающие — срок пересчитывается, прошедшее время сохраняется."""
        self.register(self.kernel, 'short', self.waiting, default_timeout=0, module='m')
        first = self.launch(self.kernel, self.root, 'short')
        self.kernel.tools.set_module_timeout_overrides('m', {'short': 1})
        self.assertEqual(self.kernel.tools.kernel_get_tool_info_atomic('short').default_timeout, 0,
                         'объявление автора не меняется — переопределение лежит рядом')
        self.assertEqual(self.kernel.tools.kernel_get_tool_info_atomic('short').effective_timeout, 1)
        second = self.launch(self.kernel, self.root, 'short')
        await self.wait_gone(self.kernel, second, seconds=5)
        await self.wait_gone(self.kernel, first, seconds=5)

    async def test_the_launch_check_does_not_spend_the_timeout(self):
        """Решение владельца 09.11 (письмо сессии GUI): таймаут — время работы тела; проверка перед запуском (права,
        асинхронные утверждения — например, ответ человека) его не тратит."""
        async def slow_check():
            await asyncio.sleep(1.6)
            return True

        async def quick(**kwargs):
            return 'done'

        self.register(self.kernel, 'checked', quick, default_timeout=1)
        finished = self.collect(self.kernel, TOOL_FINISHED)
        activity_id = self.launch(self.kernel, self.root, 'checked', launch_check=slow_check)
        await self.wait_gone(self.kernel, activity_id, seconds=5)
        [payload] = [p for p in finished if p.activity_id == activity_id]
        self.assertIsNone(payload.stop_reason, 'тул не снят по таймауту, пока шла проверка')
        self.assertEqual(payload.outcome, 'result')

    async def test_the_body_still_has_its_timeout_after_a_long_check(self):
        async def slow_check():
            await asyncio.sleep(1.6)
            return True

        self.register(self.kernel, 'checked', self.waiting, default_timeout=1)
        finished = self.collect(self.kernel, TOOL_FINISHED)
        activity_id = self.launch(self.kernel, self.root, 'checked', launch_check=slow_check)
        await self.wait_gone(self.kernel, activity_id, seconds=6)
        [payload] = [p for p in finished if p.activity_id == activity_id]
        self.assertEqual(payload.stop_reason, 'timeout', 'тело само по себе снимается по таймауту')
