# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Примитив «дождаться смерти активности» у менеджера активностей (вердикт архитектора по F-26 ревизии 1.1–1.10;
арх 030 §1 ждун комнаты): ожидание по Правилу 3, побудка — удалением у владельца реестра, не квантом."""
import asyncio

from kernel.entities.activity import AgentActivityParams
from sync.threads import spawn_thread
from tests._support import world
from tests.contract.kernel.data_units._support import UnitsAsyncContractCase, as_activity, as_module
from tests.contract.sync._support import DEADLINE, QUANTUM, deadline_sanity

#: Квант нарочно огромный: вернуться вовремя можно только по побудке, не по опросу.
HUGE_QUANTUM = 30.0


class WaitActivityGoneTest(UnitsAsyncContractCase):
    async def test_waiter_wakes_on_deletion_not_on_quantum(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        tool_id = self.tool(kernel, root)
        with as_activity('tester', tool_id, room_id):
            child = acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        waiter = asyncio.ensure_future(acts.kernel_wait_activity_gone_async(child, quantum=HUGE_QUANTUM))
        await asyncio.sleep(0.05)
        self.assertFalse(waiter.done())
        started = world.monotonic()
        with as_module('tester'):
            acts.kernel_delete_activity_atomic(child)
        await asyncio.wait_for(waiter, DEADLINE)
        self.assertLess(world.monotonic() - started, 1.0, 'побудка удалением, не истечение кванта')

    async def test_each_waiter_wakes_on_its_own_death_only(self):
        """Второе ревью, R-05: N ждунов — смерть одной активности будит ровно её ждуна, остальные спят дальше."""
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        tool_id = self.tool(kernel, root)
        with as_activity('tester', tool_id, room_id):
            children = [acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams()) for _ in range(3)]
        waiters = [asyncio.ensure_future(acts.kernel_wait_activity_gone_async(child, quantum=HUGE_QUANTUM))
                   for child in children]
        await asyncio.sleep(0.05)
        started = world.monotonic()
        with as_module('tester'):
            acts.kernel_delete_activity_atomic(children[1])
        await asyncio.wait_for(waiters[1], DEADLINE)
        self.assertLess(world.monotonic() - started, 1.0)
        await asyncio.sleep(0.05)
        self.assertFalse(waiters[0].done())
        self.assertFalse(waiters[2].done())
        with as_module('tester'):
            acts.kernel_delete_activity_atomic(children[0])
            acts.kernel_delete_activity_atomic(children[2])
        await asyncio.wait_for(asyncio.gather(waiters[0], waiters[2]), DEADLINE)

    async def test_death_from_a_foreign_thread_wakes_the_waiter(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        tool_id = self.tool(kernel, root)
        with as_activity('tester', tool_id, room_id):
            child = acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        waiter = asyncio.ensure_future(acts.kernel_wait_activity_gone_async(child, quantum=HUGE_QUANTUM))
        await asyncio.sleep(0.05)

        def killer():
            with as_module('tester'):
                acts.kernel_delete_activity_atomic(child)
        started = world.monotonic()
        handle = spawn_thread(killer, sanity=deadline_sanity(), name='killer')
        await asyncio.wait_for(waiter, DEADLINE)
        self.assertLess(world.monotonic() - started, 1.0, 'побудка из чужого потока — не квант')
        await handle.result_async(deadline_sanity(), QUANTUM)

    async def test_returns_at_once_when_activity_is_already_gone(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        with as_module('tester'):
            tool_id = self.tool(kernel, root)
            acts.kernel_delete_activity_atomic(tool_id)
        await asyncio.wait_for(acts.kernel_wait_activity_gone_async(tool_id, quantum=HUGE_QUANTUM), 1.0)

    async def test_room_waiter_is_woken_by_the_root_death_not_by_the_quantum(self):
        """Ждун комнаты (арх 030 §1) стоит на этом примитиве: при огромном кванте тулов содержимое комнаты
        сносится сразу после смерти корневой."""
        kernel = self.make_units_kernel(tools_wait_quantum=HUGE_QUANTUM)
        acts = kernel.activities
        room_id, root = self.room(kernel)
        with as_module('tester'):
            child = acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        await asyncio.sleep(0.05)
        started = world.monotonic()
        acts.kernel_finish_activity_atomic(root)
        gone = acts.kernel_wait_activity_gone_async(child, quantum=HUGE_QUANTUM)
        await asyncio.wait_for(gone, DEADLINE)
        self.assertLess(world.monotonic() - started, 2.0, 'снос содержимого — по побудке, не по кванту')


class WaitersOfTwoLoopsTest(UnitsAsyncContractCase):
    """ТЗ 1.15ж, пакет 2.12 (старые-13): ждуны одной активности из двух циклов событий процесса — у каждого цикла своё
    событие; смерть будит обоих побудкой, а не квантом."""

    async def test_a_waiter_in_a_second_loop_wakes_on_deletion_too(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        tool_id = self.tool(kernel, root)
        with as_activity('tester', tool_id, room_id):
            child = acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        mine = asyncio.ensure_future(acts.kernel_wait_activity_gone_async(child, quantum=HUGE_QUANTUM))
        await asyncio.sleep(0.05)
        elapsed = []

        def other_loop():
            async def wait():
                started = world.monotonic()
                await acts.kernel_wait_activity_gone_async(child, quantum=HUGE_QUANTUM)
                elapsed.append(world.monotonic() - started)
            asyncio.run(wait())
        handle = spawn_thread(other_loop, sanity=deadline_sanity(), name='second-loop-1992')
        await asyncio.sleep(0.2)                                        # второй цикл встал в ждуны
        with as_module('tester'):
            acts.kernel_delete_activity_atomic(child)
        await asyncio.wait_for(mine, DEADLINE)
        await handle.result_async(deadline_sanity())
        self.assertEqual(len(elapsed), 1)
        self.assertLess(elapsed[0], 2.0, 'ждун второго цикла разбужен своим событием, не истечением кванта')
