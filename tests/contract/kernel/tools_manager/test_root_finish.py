# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 2.4 часть I: смерть корневой — буквально смерть комнаты. Финал корневой — одна атомарная операция в порядке:
снос содержимого комнаты при живой корневой → финальное сообщение корневой → события «завершила исполнение»
корневой и комнаты → удаление корневой → удаление комнаты. Ни одного наблюдаемого состояния «корневой нет, комната
есть»; ответ корневой — последнее сообщение общей ленты (арх 030 §1); ждун комнаты содержимое не сносит.

Пересылки (модуль) в ядре нет: доставку последнего сообщения умирающей ближайшему живому предку имитирует
синхронный обработчик «перед удалением» (стенд ядра модулей не знает)."""
import asyncio

from kernel.entities.activity import ToolLaunchParams
from tests._support.messages import text
from tests.contract.kernel.tools_manager._support import (TOOL_FINISHED, ToolsAsyncContractCase, as_module, keep)

BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
AFTER_DELETE = 'after_kernel_delete_activity_atomic'


class RootFinishTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.acts = self.kernel.activities
        self.tools = self.kernel.tools
        self.outer_room, self.outer_root = self.room(self.kernel)
        self.register_tool_room(self.kernel, 'tool_room', ())
        self.gate = []
        self.worker_ids = []

        async def worker():
            activity = self.tools.kernel_get_current_activity_atomic()
            self.worker_ids.append(activity.id)
            activity.feed.add_message_atomic(text('partial result'))
            while not self.gate:                     # «run_in_background»: живёт, пока его не снесут
                await self.wait_for(lambda: self.gate, 0.05)
            return 'never'

        async def answer():
            me = self.tools.kernel_get_current_activity_atomic()
            self.acts.kernel_create_tool_activity_atomic(me.id, ToolLaunchParams('worker'))
            await self.wait_for(lambda: self.worker_ids and len(self.texts(self.kernel, self.worker_ids[0])) == 2)
            return 'ANSWER'

        async def waiting():
            while not self.gate:
                await self.wait_for(lambda: self.gate, 0.05)
            return 'released'

        self.register(self.kernel, 'worker', worker)
        self.register(self.kernel, 'answer', answer)
        self.register(self.kernel, 'waiting', waiting)
        # Имитация пересылки: последнее сообщение умирающей — ближайшему живому предку (корневая и комната — свою
        # ленту не пересылают: у комнаты она общая с корневой, наружу её несёт смерть самой комнаты).
        self.deliveries = []

        def deliver(payload):
            if payload.is_root:
                return None
            target = self.acts.kernel_find_live_emitter_atomic(payload.activity_id)
            if target is None:
                return None
            last = self.texts(self.kernel, payload.activity_id)[-1]
            self.deliveries.append((payload.activity_id, target, last))
            self.acts.kernel_add_message_atomic(target, text(last))
            return None
        self.subscribe(self.kernel, BEFORE_DELETE, deliver, module='forwarding_stub')

    def launch_room(self):
        return self.launch(self.kernel, self.outer_root, 'tool_room', (('tool', ToolLaunchParams('answer')),))

    async def test_answer_of_the_root_is_the_last_message_of_the_shared_feed(self):
        finished = self.collect(self.kernel, TOOL_FINISHED)
        feeds = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: keep(feeds, p.activity_id, self.texts(self.kernel, p.activity_id)))
        room_id = self.launch_room()
        root_id = self.acts.kernel_get_activity_atomic(room_id).root_id
        await self.wait_gone(self.kernel, room_id)
        self.assertFalse(self.acts.kernel_activity_exists_atomic(root_id))
        self.assertEqual(self.worker_ids and self.acts.kernel_activity_exists_atomic(self.worker_ids[0]), False,
                         'сирота снесена вместе с комнатой')
        shared = feeds[room_id]
        self.assertEqual(shared[-1], 'ANSWER', 'ответ корневой — последнее сообщение общей ленты')
        self.assertIn('partial result', shared[:-1], 'результат сироты дотёк в общую ленту ДО ответа корневой')
        self.assertEqual([(p.tool_name, p.outcome) for p in finished if p.activity_id in (root_id, room_id)],
                         [('answer', 'result'), ('tool_room', 'void')])
        self.assertEqual(self.texts(self.kernel, self.outer_root)[-1], 'ANSWER', 'наружу ушёл ответ корневой')
        self.assertEqual(self.deliveries[0][1], root_id, 'сирота умерла при живой корневой — предок найден ею')

    async def test_there_is_no_state_where_the_room_lives_without_its_root(self):
        observed = []
        deletions = []

        def before(payload):
            room = payload.room_id if not payload.is_root and payload.kind != 'room' else None
            if room is not None:
                observed.append(('before', self.acts.kernel_activity_exists_atomic(
                    self.acts.kernel_get_activity_atomic(room).root_id)))
            return None
        self.subscribe(self.kernel, BEFORE_DELETE, before, module='watcher_before')
        self.subscribe(self.kernel, AFTER_DELETE, lambda p: deletions.append((p.kind, p.is_root)), module='watcher_after')
        room_id = self.launch_room()
        root_id = self.acts.kernel_get_activity_atomic(room_id).root_id
        states = set()

        async def poll():
            while self.acts.kernel_activity_exists_atomic(room_id) or self.acts.kernel_activity_exists_atomic(root_id):
                states.add((self.acts.kernel_activity_exists_atomic(root_id), self.acts.kernel_activity_exists_atomic(room_id)))
                await asyncio.sleep(0)
        poller = asyncio.ensure_future(poll())
        await self.wait_gone(self.kernel, room_id)
        await poller
        self.assertNotIn((False, True), states, 'извне никогда не видно «корневой нет, комната есть»')
        self.assertNotIn((True, False), states)
        self.assertEqual(observed, [('before', True)], 'сирота умирает при живой корневой')
        self.assertEqual(deletions[-3:], [('tool', False), ('tool', True), ('room', False)],
                         'порядок внутри операции: сирота, корневая, комната')

    async def test_waiter_record_goes_with_the_room_and_nothing_finishes_after_delete(self):
        after = self.collect(self.kernel, 'tool_body_finished_after_delete_atomic')
        room_id = self.launch_room()
        await self.wait_gone(self.kernel, room_id)
        self.assertEqual([r.activity_id for r in self.tools.kernel_get_running_tools_atomic() if r.activity_id == room_id],
                         [], 'записи ждуна нет сразу после смерти комнаты, без ожидания кванта')
        await asyncio.sleep(0.1)                 # ждуну дать проснуться: его финал обязан быть немым
        self.assertEqual([p.activity_id for p in after], self.worker_ids,
                         '«тело завершилось после удаления» — только у снесённой сироты; у ждуна финала нет')
        self.assertEqual([n for n in self.notifications(self.kernel, code='tools.body_finished_after_delete')
                          if room_id.value in str(n.payload)], [], 'оповещения о ждуне нет')

    async def test_cancelled_root_takes_the_room_with_it_in_the_same_operation(self):
        finished = self.collect(self.kernel, TOOL_FINISHED)
        feeds = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: keep(feeds, p.activity_id, self.texts(self.kernel, p.activity_id)))
        room_id = self.launch(self.kernel, self.outer_root, 'tool_room', (('tool', ToolLaunchParams('waiting')),))
        root_id = self.acts.kernel_get_activity_atomic(room_id).root_id
        await self.wait_for(lambda: any(r.stage == 'running' and r.activity_id == root_id
                                        for r in self.tools.kernel_get_running_tools_atomic()))
        with as_module('tester'):
            await self.acts.kernel_delete_activity_async(root_id, cancel=True)
        self.assertFalse(self.acts.kernel_activity_exists_atomic(root_id))
        self.assertFalse(self.acts.kernel_activity_exists_atomic(room_id), 'комната ушла той же операцией')
        self.assertEqual([(p.activity_id, p.outcome, p.stop_reason) for p in finished if p.activity_id in (root_id, room_id)],
                         [(root_id, 'stopped', 'cancelled'), (room_id, 'void', None)])
        self.assertIn('interrupt', feeds[room_id][-1].casefold(), 'сообщение «прервано» — последнее в общей ленте')
        self.assertEqual(self.texts(self.kernel, self.outer_root)[-1], feeds[room_id][-1])

    async def test_external_room_demolition_is_unchanged(self):
        room_id = self.launch(self.kernel, self.outer_root, 'tool_room', (('tool', ToolLaunchParams('waiting')),))
        root_id = self.acts.kernel_get_activity_atomic(room_id).root_id
        await self.wait_for(lambda: any(r.activity_id == root_id for r in self.tools.kernel_get_running_tools_atomic()))
        with as_module('tester'):
            self.acts.kernel_delete_room_long_atomic(room_id)
        self.assertFalse(self.acts.kernel_activity_exists_atomic(root_id))
        self.assertFalse(self.acts.kernel_activity_exists_atomic(room_id))
        await self.wait_for(lambda: not any(r.activity_id in (room_id, root_id)
                                            for r in self.tools.kernel_get_running_tools_atomic()))
