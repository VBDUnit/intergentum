# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 1.12 (M-01, M-08): один монотонный дедлайн `modules_unload_timeout` на три фазы выгрузки — тулы,
эффекторы, публичные вызовы. Тулы не уложились в дедлайн → эффекторы всё равно закрыты (новые запуски отвергнуты),
WARNING `modules.unload_timeout` один; тул + эффектор + живой публичный вызов → выгрузка не дольше одного дедлайна."""
import asyncio

from kernel.entities.activity import ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.modules import FUNCTION_ASYNC
from kernel.multimodal import Analyzer, AsyncSingleShotSession
from kernel.multimodal.errors import EffectorExecutionError
from kernel.notifications import SEVERITY_WARNING
from tests._support import world
from tests.contract.kernel.modules_manager._support import ModulesAsyncContractCase, as_module, module_state
from tests.contract.sync._support import DEADLINE

TIMEOUT = 0.5


class Hanging(AsyncSingleShotSession):
    """Сеанс, живущий до сигнала теста (в процессе, цикл не блокирует)."""

    gate = None

    async def process(self, input, parameters):
        await Hanging.gate.wait()
        return {'value': 1992}


class UnloadDeadlineTest(ModulesAsyncContractCase):
    async def _module_with_hanging_tool_and_effector(self):
        kernel = self.make_modules_kernel(modules_unload_timeout=TIMEOUT)
        self.load(kernel, 'tooled')
        room_id, root_id = self.room(kernel)
        Hanging.gate = asyncio.Event()
        self.addCleanup(Hanging.gate.set)
        with as_module('tooled'):
            kernel.activities.kernel_create_tool_activity_atomic(root_id, ToolLaunchParams('stubborn', ()))
            effector = kernel.multimodal.kernel_register_effector_atomic(
                Analyzer(name='analyzer_hanging', session=Hanging, input_types=('text/plain',), max_duration=9.05))
            run = asyncio.ensure_future(effector.invoke_async(TextChunk('x', type_hint='text/plain')))
        for _ in range(100):
            if kernel.multimodal._running(effector) == 1:
                break
            await asyncio.sleep(0.01)
        self.assertEqual(kernel.multimodal._running(effector), 1, 'сеанс эффектора работает')
        return kernel, effector, run

    async def _finish(self, run):
        Hanging.gate.set()
        try:
            await asyncio.wait_for(run, DEADLINE)
        except Exception:
            pass                                       # сеанс добежал на снятом эффекторе — исход не важен

    async def test_tools_past_the_deadline_still_retire_the_effectors_with_one_warning(self):
        kernel, effector, run = await self._module_with_hanging_tool_and_effector()
        started = world.monotonic()
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        elapsed = world.monotonic() - started
        self.assertEqual(len(self.notifications(kernel, 'modules.unload_timeout', SEVERITY_WARNING)), 1,
                         'дедлайн один на фазы — и предупреждение одно')
        self.assertTrue(effector._state.retired, 'эффекторы закрыты и после того, как дедлайн съели тулы')
        with self.assertRaises(EffectorExecutionError):
            await effector.invoke_async(TextChunk('y', type_hint='text/plain'))
        self.assertLess(elapsed, TIMEOUT * 1.8, 'ожидание тулов и эффекторов — в одном дедлайне')
        self.assertTrue(module_state('tooled').UNLOADED)
        await self._finish(run)

    async def test_three_phases_share_one_deadline(self):
        kernel, effector, run = await self._module_with_hanging_tool_and_effector()
        gate, entered = asyncio.Event(), asyncio.Event()
        self.addCleanup(gate.set)

        async def wait_gate():
            entered.set()
            await gate.wait()
            return 'done'
        module_state('tooled').CTX.kernel_register_public_function_atomic('wait_gate', wait_gate, 'ждёт', FUNCTION_ASYNC)
        call = asyncio.ensure_future(kernel.modules.kernel_call_module_function_async('tooled', 'wait_gate'))
        await asyncio.wait_for(entered.wait(), DEADLINE)
        started = world.monotonic()
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        elapsed = world.monotonic() - started
        self.assertLess(elapsed, TIMEOUT * 1.8, 'публичные вызовы не получают второго полного дедлайна')
        self.assertEqual(len(self.notifications(kernel, 'modules.unload_timeout', SEVERITY_WARNING)), 1)
        self.assertEqual(len(self.notifications(kernel, 'modules.unload_busy', SEVERITY_WARNING)), 1)
        gate.set()
        self.assertEqual(await asyncio.wait_for(call, DEADLINE), 'done')
        await self._finish(run)
