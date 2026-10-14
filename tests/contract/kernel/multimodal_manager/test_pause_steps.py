# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эффекторы на паузе мира (ТЗ 1.15з §2.5–2.6; вердикты 4, 5, 7): идущий шаг доедает, следующий не начинается до
снятия — разовый асинхронный запуск, шаг сеанса, шаг объединённого сегмента цепочки. Шаг, ждущий снятия, получает
отказ «эффектор снят», когда эффектор удаляют или снимают выгрузкой владельца: выгрузка на паузе не ждёт замершую
работу. Сроки работы мира (дедлайн цепочки, простой аренды воркера) на паузе стоят — рабочие часы. Синхронный запуск
на паузе работает: он часть чужого шага."""
import asyncio

from kernel import system_acts
from kernel.multimodal import EXECUTION_POOL_ONLY, EffectorExecutionError, Field, Processor
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module, within

TEXT = ('text/plain',)
#: Период опроса флага паузы в тестах.
POLL = 0.05
#: Сколько тест стоит на паузе, убеждаясь, что шаг не начался.
HOLD = 0.4


class PauseStepsTest(MultimodalAsyncCase):
    def kernel(self, **overrides):
        overrides.setdefault('globals_pause_poll_period', POLL)
        return self.make_kernel(**overrides)

    def upper(self, kernel, **kwargs):
        kwargs.setdefault('max_duration', 9.05)
        return self.register(kernel, Processor(name='processor_text_upper', session=samples.Upper, types=TEXT,
                                               parameters=(Field('suffix', 'str', default=''),), **kwargs))

    def frames(self, kernel, **kwargs):
        kwargs.setdefault('max_duration', 9.05)
        return self.register(kernel, Processor(name='processor_text_frames', session=samples.Frames, types=TEXT,
                                               output_stream=True, **kwargs))

    def pause(self, kernel):
        kernel.globals.kernel_pause_world_atomic()
        self.addCleanup(kernel.globals.kernel_resume_world_atomic)

    async def test_a_run_started_on_pause_waits_for_the_resume(self):
        kernel = self.kernel()
        upper = self.upper(kernel)
        self.pause(kernel)
        run = asyncio.ensure_future(upper.invoke_async(self.text('a')))
        await asyncio.sleep(HOLD)
        self.assertFalse(run.done(), 'на паузе новый запуск не начинается')
        kernel.globals.kernel_resume_world_atomic()
        self.assertEqual((await within(run)).text, 'A')

    async def test_an_iterating_session_freezes_between_steps(self):
        kernel = self.kernel()
        frames = self.frames(kernel)
        async with frames.session_async(self.text('3')) as session:
            first = await within(session.__anext__())
            self.pause(kernel)
            step = asyncio.ensure_future(session.__anext__())
            await asyncio.sleep(HOLD)
            self.assertFalse(step.done(), 'следующий шаг на паузе не начинается')
            kernel.globals.kernel_resume_world_atomic()
            second = await within(step)
        self.assertEqual((first.text, second.text), ('кадр 0', 'кадр 1'))

    async def test_a_sync_run_works_on_pause(self):
        kernel = self.kernel()
        upper = self.upper(kernel)
        self.pause(kernel)
        done, value = upper.try_invoke(self.text('b'))
        self.assertTrue(done, 'синхронный запуск на паузе работает: он часть чужого шага')
        self.assertEqual(value.text, 'B')

    async def test_a_step_waiting_on_pause_is_refused_when_the_effector_is_deleted(self):
        kernel = self.kernel()
        upper = self.upper(kernel)
        self.pause(kernel)
        run = asyncio.ensure_future(upper.invoke_async(self.text('a')))
        await asyncio.sleep(POLL * 3)
        with as_module('demo'):
            await within(kernel.multimodal.kernel_delete_effector_async('processor_text_upper'))
        with self.assertRaises(EffectorExecutionError):
            await within(run)
        self.assertFalse(kernel.multimodal.kernel_effector_exists_atomic('processor_text_upper'))
        self.assertTrue(kernel.globals.kernel_is_world_paused_atomic(), 'снятие эффектора паузу не снимает')

    async def test_retiring_the_owner_on_pause_does_not_wait_for_frozen_steps(self):
        kernel = self.kernel()
        frames = self.frames(kernel)
        seen = []

        async def consume():
            async with frames.session_async(self.text('3')) as session:
                async for item in session:
                    seen.append(item.text)
                    if len(seen) == 1:
                        kernel.globals.kernel_pause_world_atomic()       # следующий шаг — уже на паузе

        consumer = asyncio.ensure_future(consume())
        self.addCleanup(kernel.globals.kernel_resume_world_atomic)
        await asyncio.sleep(HOLD)
        self.assertEqual(seen, ['кадр 0'])
        drained = await within(kernel.multimodal.kernel_retire_effectors_of_async(
            'demo', deadline=system_acts.monotonic() + 5.0))
        self.assertTrue(drained, 'выгрузка на паузе дождалась: замерший шаг получил отказ, а не держит её до срока')
        with self.assertRaises(EffectorExecutionError):
            await within(consumer)

    async def test_a_chain_frozen_on_pause_keeps_its_lease_and_its_deadline(self):
        """Цепочка на аренде воркера встала на границе шага дольше и дедлайна цепочки, и простоя аренды: после снятия
        она доходит до конца — оба срока меряются рабочими часами."""
        kernel = self.kernel(workers_lease_idle_timeout=0.3, multimodal_chain_deadline_factor=1.0,
                             multimodal_chain_deadline_extra=0.3)
        self.frames(kernel, execution=EXECUTION_POOL_ONLY, max_duration=0.1)
        self.upper(kernel, execution=EXECUTION_POOL_ONLY, max_duration=0.1)
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_text_frames', 'processor_text_upper'))
        self.assertLess(chain.deadline, 1.0)
        out = []
        items = chain.iterate_async(self.text('3'))
        try:
            out.append((await within(items.__anext__())).text)
            self.pause(kernel)
            step = asyncio.ensure_future(items.__anext__())
            await asyncio.sleep(1.0)                      # дольше дедлайна цепочки и простоя аренды
            self.assertFalse(step.done(), 'шаг цепочки на паузе стоит')
            kernel.globals.kernel_resume_world_atomic()
            out.append((await within(step)).text)
            async for item in items:
                out.append(item.text)
        finally:
            await items.aclose()
        self.assertEqual(out, ['КАДР 0', 'КАДР 1', 'КАДР 2'])
