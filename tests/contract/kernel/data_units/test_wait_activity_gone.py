# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Примитив «дождаться смерти активности» у менеджера активностей (вердикт архитектора по F-26 ревизии 1.1–1.10;
арх 030 §1 ждун комнаты): ожидание по Правилу 3, побудка — удалением у владельца реестра, не квантом."""
import asyncio
import time

from kernel.entities.activity import AgentActivityParams
from tests.contract.kernel.data_units._support import UnitsAsyncContractCase, as_activity, as_module
from tests.contract.sync._support import DEADLINE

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
        started = time.monotonic()
        with as_module('tester'):
            acts.kernel_delete_activity_atomic(child)
        await asyncio.wait_for(waiter, DEADLINE)
        self.assertLess(time.monotonic() - started, 1.0, 'побудка удалением, не истечение кванта')

    async def test_returns_at_once_when_activity_is_already_gone(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        with as_module('tester'):
            tool_id = self.tool(kernel, root)
            acts.kernel_delete_activity_atomic(tool_id)
        await asyncio.wait_for(acts.kernel_wait_activity_gone_async(tool_id, quantum=HUGE_QUANTUM), 1.0)

    async def test_room_waiter_uses_the_primitive(self):
        import inspect
        from kernel.tools import manager
        source = inspect.getsource(manager.KernelToolManager._room_waiter_async)
        self.assertIn('kernel_wait_activity_gone_async', source)
        self.assertNotIn('_changes.try_wait_for', source)
