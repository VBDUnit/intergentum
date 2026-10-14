# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Выгрузка и завершение системы на паузе мира (ТЗ 1.15з §2.6; вердикт 5): выгрузка — дело движка, она прерывает
замершую работу мира, а не ждёт её до срока. Тул, удержанный до снятия, отменяется; шаг эффектора, ждущий снятия,
получает отказ «эффектор снят»; публичная функция модуля, ждущая снятия через свой контекст, получает
`ModuleUnloadingError`. Завершение на паузе укладывается в доли срока выгрузки и не пишет ложных «не дождались»."""
import asyncio

from kernel.entities.activity import ToolLaunchParams
from kernel.modules import FUNCTION_ASYNC, ModuleUnloadingError
from kernel.multimodal import EffectorExecutionError, Processor
from kernel.notifications import SEVERITY_WARNING
from kernel.tools.model import STAGE_WAITING_RESUME
from tests._support import world
from tests.contract.kernel.modules_manager._support import ModulesAsyncContractCase, as_module, module_state
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.sync._support import DEADLINE

#: Срок выгрузки в тесте: завершение на паузе обязано уложиться в малую долю его.
TIMEOUT = 9.05


class PauseUnloadTest(ModulesAsyncContractCase):
    async def test_shutdown_on_pause_interrupts_frozen_world_work(self):
        kernel = self.make_modules_kernel(modules_unload_timeout=TIMEOUT, globals_pause_poll_period=0.05)
        self.load(kernel, 'tooled')
        room_id, root_id = self.room(kernel)
        ctx = module_state('tooled').CTX
        outcomes = []

        async def wait_resumed():
            try:
                await ctx.kernel_wait_world_resumed_async()
            except ModuleUnloadingError:
                outcomes.append('unloading')
                raise
            outcomes.append('resumed')

        ctx.kernel_register_public_function_atomic('wait_resumed', wait_resumed, 'ждёт снятия паузы', FUNCTION_ASYNC)
        with as_module('tooled'):
            frames = kernel.multimodal.kernel_register_effector_atomic(Processor(
                name='processor_text_frames', session=samples.Frames, types=('text/plain',), output_stream=True,
                max_duration=9.05))
        seen = []

        async def consume():
            from kernel.entities.chunks import TextChunk
            async with frames.session_async(TextChunk('3', type_hint='text/plain')) as session:
                async for item in session:
                    seen.append(item.text)
                    if len(seen) == 1:
                        kernel.globals.kernel_pause_world_atomic()      # следующий шаг — уже на паузе

        consumer = asyncio.ensure_future(consume())
        await asyncio.sleep(0.2)
        self.assertEqual(seen, ['кадр 0'], 'шаг сеанса замер на паузе')
        with as_module('tooled'):
            held = kernel.activities.kernel_create_tool_activity_atomic(root_id, ToolLaunchParams('sleeper', ()))
        call = asyncio.ensure_future(kernel.modules.kernel_call_module_function_async('tooled', 'wait_resumed'))
        await asyncio.sleep(0.2)
        self.assertFalse(call.done(), 'публичная функция ждёт снятия паузы')
        stages = {r.activity_id: r.stage for r in kernel.tools.kernel_get_running_tools_atomic()}
        self.assertEqual(stages[held], STAGE_WAITING_RESUME, 'тул, родившийся на паузе, удержан')
        started = world.monotonic()
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        self.assertLess(world.monotonic() - started, TIMEOUT / 3, 'завершение на паузе не ждёт замершую работу')
        for code in ('modules.unload_timeout', 'modules.unload_busy'):
            self.assertFalse(self.notifications(kernel, code, SEVERITY_WARNING), f'ложное «не дождались»: {code}')
        self.assertEqual(outcomes, ['unloading'])
        with self.assertRaises(ModuleUnloadingError):
            await asyncio.wait_for(call, DEADLINE)
        with self.assertRaises(EffectorExecutionError):
            await asyncio.wait_for(consumer, DEADLINE)
