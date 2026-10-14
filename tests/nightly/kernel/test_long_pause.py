# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ночной прогон длинной паузы мира (ТЗ 1.15з §4 п.6): пауза в полчаса посреди работы — ни одного ложного «время
вышло». Тул с таймаутом в секунды, начатый до паузы, переживает её и доходит до конца; цепочка эффекторов на аренде
воркера, вставшая на границе шага, — тоже, хотя пауза в сотни раз дольше и дедлайна цепочки, и простоя аренды;
рабочие часы отстают от монотонных ровно на паузу (с точностью до периода опроса)."""
import asyncio

from kernel.multimodal import EXECUTION_POOL_ONLY, Field, Processor
from tests._support import world
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, within
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, ToolsAsyncContractCase

#: Длина паузы: 1992 с — больше получаса; сроки внутри — секунды.
LONG = 1992.0
POLL = 0.1992


def work(kernel):
    return kernel.acts.kernel_get_act_atomic('sys.time.work').run().value


class LongPauseToolTest(ToolsAsyncContractCase):
    async def test_a_tool_with_a_timeout_of_seconds_survives_a_half_hour_pause(self):
        kernel = self.make_tools_kernel(globals_pause_poll_period=POLL)
        _room, root = self.room(kernel)
        gate = []

        async def body(**kwargs):
            while not gate:
                await self.wait_for(lambda: gate, 0.05)
            return 'дожил'

        self.register(kernel, 'patient', body, default_timeout=5)
        finished = self.collect(kernel, TOOL_FINISHED)
        activity_id = self.launch(kernel, root, 'patient')
        await asyncio.sleep(1.0)
        work_before, mono_before = work(kernel), world.monotonic()
        kernel.globals.kernel_pause_world_atomic()
        await asyncio.sleep(LONG)
        kernel.globals.kernel_resume_world_atomic()
        lag = (world.monotonic() - mono_before) - (work(kernel) - work_before)
        self.assertAlmostEqual(lag, LONG, delta=2 * POLL + 1.0, msg='рабочие часы отстали ровно на паузу')
        self.assertTrue(kernel.activities.kernel_activity_exists_atomic(activity_id), 'таймаут на паузе не шёл')
        gate.append(True)
        await self.wait_gone(kernel, activity_id)
        self.assertEqual([(p.outcome, p.stop_reason) for p in finished if p.activity_id == activity_id],
                         [('result', None)])


class LongPauseChainTest(MultimodalAsyncCase):
    async def test_a_chain_frozen_at_a_step_survives_a_half_hour_pause(self):
        kernel = self.make_kernel(globals_pause_poll_period=POLL, workers_lease_idle_timeout=9.05,
                                  multimodal_chain_deadline_factor=1.0, multimodal_chain_deadline_extra=1.992)
        self.register(kernel, Processor(name='processor_text_frames', session=samples.Frames, types=('text/plain',),
                                        output_stream=True, execution=EXECUTION_POOL_ONLY, max_duration=0.5))
        self.register(kernel, Processor(name='processor_text_upper', session=samples.Upper, types=('text/plain',),
                                        parameters=(Field('suffix', 'str', default=''),),
                                        execution=EXECUTION_POOL_ONLY, max_duration=0.5))
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_text_frames', 'processor_text_upper'))
        items = chain.iterate_async(self.text('3'))
        out = []
        try:
            out.append((await within(items.__anext__())).text)
            kernel.globals.kernel_pause_world_atomic()
            step = asyncio.ensure_future(items.__anext__())
            await asyncio.sleep(LONG)
            self.assertFalse(step.done(), 'шаг цепочки всю паузу стоит')
            kernel.globals.kernel_resume_world_atomic()
            out.append((await within(step)).text)
            async for item in items:
                out.append(item.text)
        finally:
            await items.aclose()
        self.assertEqual(out, ['КАДР 0', 'КАДР 1', 'КАДР 2'])
