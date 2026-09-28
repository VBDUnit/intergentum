# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.10 §3 п.7: удаление активности с работающим телом (приложение §9): атомарное — «прямо сейчас», обвязка
молчит, событие «тело завершилось после удаления» и WARNING; асинхронное с отменой — «прервано» в ленте, событие
«завершила», удаление; без отмены — ожидание естественной смерти; агентная — немедленно; ждун комнаты — без
оповещения."""
import asyncio

from kernel.entities.activity import AgentActivityParams
from tests.contract.kernel.tools_manager._support import (keep, TOOL_BODY_FINISHED_AFTER_DELETE, TOOL_FINISHED,
                                                          ToolsAsyncContractCase, as_module)


class DeleteRunningActivityTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.room_id, self.root = self.room(self.kernel)
        self.gate = []
        self.cancelled = []

        async def waiting(**kwargs):
            try:
                while not self.gate:
                    await self.wait_for(lambda: self.gate, 0.05)
            except asyncio.CancelledError:
                self.cancelled.append(True)
                raise
            return 'released'

        self.register(self.kernel, 'waiting', waiting)

    async def test_atomic_delete_is_immediate_and_the_body_finishes_after(self):
        after = self.collect(self.kernel, TOOL_BODY_FINISHED_AFTER_DELETE)
        finished = self.collect(self.kernel, TOOL_FINISHED)
        activity_id = self.launch(self.kernel, self.root, 'waiting')
        await self.wait_for(lambda: any(r.stage == 'running' and r.tool_name == 'waiting'
                                        for r in self.kernel.tools.kernel_get_running_tools_atomic()))
        with as_module('tester'):
            self.kernel.activities.kernel_delete_activity_atomic(activity_id)
        self.assertFalse(self.kernel.activities.kernel_activity_exists_atomic(activity_id))
        await self.wait_for(lambda: after)
        self.assertEqual((after[0].activity_id, after[0].tool_name, after[0].outcome), (activity_id, 'waiting', 'stopped'))
        self.assertEqual(self.cancelled, [True])
        self.assertEqual(finished, [], 'событие «завершила исполнение» не выпускается: активности уже нет')
        self.assertEqual([r for r in self.kernel.tools.kernel_get_running_tools_atomic() if r.tool_name != 'room'], [])
        warnings = self.notifications(self.kernel, code='tools.body_finished_after_delete')
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0].severity, 'WARNING')

    async def test_async_delete_with_cancel_is_the_canonical_path(self):
        finished = self.collect(self.kernel, TOOL_FINISHED)
        texts = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: keep(texts, 'feed', self.texts(self.kernel, p.activity_id)))
        activity_id = self.launch(self.kernel, self.root, 'waiting')
        await self.wait_for(lambda: any(r.stage == 'running' and r.tool_name == 'waiting'
                                        for r in self.kernel.tools.kernel_get_running_tools_atomic()))
        with as_module('tester'):
            await self.kernel.activities.kernel_delete_activity_async(activity_id)
        self.assertFalse(self.kernel.activities.kernel_activity_exists_atomic(activity_id))
        self.assertEqual([(p.outcome, p.stop_reason) for p in finished], [('stopped', 'cancelled')])
        self.assertIn('interrupt', texts['feed'][-1].casefold())
        self.assertEqual(self.notifications(self.kernel, code='tools.body_finished_after_delete'), ())

    async def test_async_delete_without_cancel_waits_for_the_natural_end(self):
        activity_id = self.launch(self.kernel, self.root, 'waiting')
        with as_module('tester'):
            waiting = asyncio.ensure_future(self.kernel.activities.kernel_delete_activity_async(activity_id, cancel=False))
        await asyncio.sleep(0.05)
        self.assertFalse(waiting.done())
        self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(activity_id))
        self.gate.append(True)
        await waiting
        self.assertEqual(self.cancelled, [])
        self.assertFalse(self.kernel.activities.kernel_activity_exists_atomic(activity_id))

    async def test_agent_activity_is_deleted_immediately_whatever_cancel_says(self):
        agent = self.agent(self.kernel, self.room_id)
        with as_module('tester'):
            await self.kernel.activities.kernel_delete_activity_async(agent, cancel=False)
        self.assertFalse(self.kernel.activities.kernel_activity_exists_atomic(agent))

    async def test_room_teardown_cancels_the_waiter_silently(self):
        after = self.collect(self.kernel, TOOL_BODY_FINISHED_AFTER_DELETE)
        from kernel.entities.activity import RoomLaunchParams
        with as_module('tester'):
            nested = self.kernel.activities.kernel_try_create_room_atomic(self.root, RoomLaunchParams(AgentActivityParams()))
        await self.wait_for(lambda: any(r.activity_id == nested for r in self.kernel.tools.kernel_get_running_tools_atomic()))
        with as_module('tester'):
            self.kernel.activities.kernel_delete_room_long_atomic(nested)
        await self.wait_for(lambda: not any(r.activity_id == nested for r in self.kernel.tools.kernel_get_running_tools_atomic()))
        self.assertEqual(self.notifications(self.kernel, code='tools.body_finished_after_delete'), ())
        self.assertEqual([p.activity_id for p in after], [nested], 'событие есть, оповещения нет')
