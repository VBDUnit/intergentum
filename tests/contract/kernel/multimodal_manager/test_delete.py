# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §1 п.26: удаление эффектора во время работы — атомарное отказывает «занят», асинхронное сразу запрещает
новые запуски, дожидается работающих (открытый сеанс, задача в пуле) и снимает; удаление себя изнутри — отказ;
гонка «вход против удаления» без проскока."""
import asyncio

from kernel.multimodal import (EXECUTION_POOL_ONLY, EffectorExecutionError, EffectorInUseError,
                               EffectorRegistrationError, Field, Processor)
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module, within


class EffectorDeleteTest(MultimodalAsyncCase):
    async def test_atomic_delete_refuses_while_session_is_open(self):
        kernel = self.make_kernel()
        frames = self.register(kernel, Processor(name='processor_text_frames', session=samples.Frames,
                                                 types=('text/plain',), output_stream=True))
        with frames.session(self.text('3')):
            with as_module('demo'):
                with self.assertRaises(EffectorInUseError):
                    kernel.multimodal.kernel_delete_effector_atomic('processor_text_frames')
        with as_module('demo'):
            kernel.multimodal.kernel_delete_effector_atomic('processor_text_frames')

    async def test_async_delete_forbids_new_runs_and_waits_for_the_running(self):
        kernel = self.make_kernel()
        slow = self.register(kernel, self.analyzer('analyzer_test_slow', session=samples.Slow,
                                                   execution=EXECUTION_POOL_ONLY,
                                                   parameters=(Field('seconds', 'float'),)))
        raw = self.hot_chunk(kernel, b'x', type_hint='test/raw')
        running = asyncio.ensure_future(slow.invoke_async(raw, {'seconds': 0.8}))
        await asyncio.sleep(0.2)
        with as_module('demo'):
            deleting = asyncio.ensure_future(kernel.multimodal.kernel_delete_effector_async('analyzer_test_slow'))
        await asyncio.sleep(0.1)
        with self.assertRaises(EffectorExecutionError):
            await within(slow.invoke_async(raw, {'seconds': 0.1}))     # новые запуски запрещены сразу
        self.assertFalse(deleting.done(), 'ждёт работающего')
        await within(running)
        await within(deleting)
        self.assertFalse(kernel.multimodal.kernel_effector_exists_atomic('analyzer_test_slow'))

    async def test_deleting_itself_from_inside_is_refused(self):
        kernel = self.make_kernel()
        frames = self.register(kernel, Processor(name='processor_text_frames', session=samples.Frames,
                                                 types=('text/plain',), output_stream=True))
        with frames.session(self.text('3')):
            with as_module('demo'):
                from kernel.action_context import ActionFrame, FRAME_EFFECTOR, frame_scope
                with frame_scope(ActionFrame(kind=FRAME_EFFECTOR, module='demo', entity='processor_text_frames')):
                    with self.assertRaises(EffectorRegistrationError):
                        await within(kernel.multimodal.kernel_delete_effector_async('processor_text_frames'))

    async def test_race_between_entry_and_deletion(self):
        kernel = self.make_kernel()
        upper = self.register(kernel, self.processor())
        outcomes = []

        async def run_many():
            for _ in range(300):
                try:
                    await upper.invoke_async(self.text('a'))
                    outcomes.append('ok')
                except EffectorExecutionError:
                    outcomes.append('refused')
                await asyncio.sleep(0)

        runner = asyncio.ensure_future(run_many())
        await asyncio.sleep(0.01)
        with as_module('demo'):
            await within(kernel.multimodal.kernel_delete_effector_async('processor_text_upper'))
        await within(runner)
        self.assertIn('refused', outcomes)
        cut = outcomes.index('refused')
        self.assertNotIn('ok', outcomes[cut:], 'после удаления ни один запуск не проскочил')
