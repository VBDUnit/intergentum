# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 6.4 (вердикт 4.7; арх 043 «Предел времени»): предел времени эффектора в худшем случае —
обязательное поле паспорта; дедлайн цепочки = Σ пределов × multimodal_chain_deadline_factor +
multimodal_chain_deadline_extra; аренда воркера под цепочку живёт до дедлайна, затем пул убивает воркер, цепочка падает
ошибкой с именем звена из метки хода. Снимает MM-13."""
from kernel.multimodal import (EXECUTION_POOL_ONLY, Analyzer, EffectorExecutionError, EffectorRegistrationError, Field,
                               Processor)
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, within

TEXT = ('text/plain',)


class MaxDurationGateTest(MultimodalAsyncCase):
    async def test_passport_without_a_limit_is_refused(self):
        kernel = self.make_kernel()
        for bad in (None, 0, -1, True, '5', float('inf'), float('nan')):
            with self.subTest(value=bad), self.assertRaises(EffectorRegistrationError):
                self.register(kernel, Processor(name='processor_text_upper', session=samples.Upper, types=TEXT,
                                                max_duration=bad))
        effector = self.register(kernel, Processor(name='processor_text_upper', session=samples.Upper, types=TEXT,
                                                   max_duration=9.05))
        self.assertEqual(effector.max_duration, 9.05)

    async def test_worker_task_timeout_must_be_positive_and_finite(self):
        kernel = self.make_kernel()
        for bad in (0, -1, True, '5', float('inf'), float('nan')):
            with self.subTest(value=bad), self.assertRaisesRegex(EffectorRegistrationError, 'worker_task_timeout'):
                self.register(kernel, Processor(name='processor_text_upper', session=samples.Upper, types=TEXT,
                                                max_duration=9.05, worker_task_timeout=bad))


class ChainDeadlineTest(MultimodalAsyncCase):
    def links(self, kernel, slow_limit=0.1, worker_task_timeout=None):
        self.register(kernel, Processor(name='processor_text_upper', session=samples.Upper, types=TEXT,
                                        parameters=(Field('suffix', 'str', default=''),),
                                        execution=EXECUTION_POOL_ONLY, max_duration=0.1))
        self.register(kernel, Analyzer(name='analyzer_text_slow', session=samples.Slow, input_types=TEXT,
                                       parameters=(Field('seconds', 'float'),), execution=EXECUTION_POOL_ONLY,
                                       max_duration=slow_limit, worker_task_timeout=worker_task_timeout))
        return kernel.multimodal.kernel_build_chain_atomic(('processor_text_upper', 'analyzer_text_slow'))

    async def test_deadline_is_sum_of_limits_times_factor_plus_extra(self):
        kernel = self.make_kernel(multimodal_chain_deadline_factor=1.5, multimodal_chain_deadline_extra=0.5)
        chain = self.links(kernel, slow_limit=0.9)
        self.assertAlmostEqual(chain.deadline, (0.1 + 0.9) * 1.5 + 0.5)

    async def test_defaults(self):
        settings = self.make_kernel().settings
        self.assertEqual((settings.multimodal_chain_deadline_factor, settings.multimodal_chain_deadline_extra),
                         (1.2, 10.0))

    async def test_link_past_the_chain_deadline_is_killed_and_named(self):
        kernel = self.make_kernel(multimodal_chain_deadline_factor=1.0, multimodal_chain_deadline_extra=0.5)
        chain = self.links(kernel)
        with self.assertRaises(EffectorExecutionError) as caught:
            await within(chain.run_async(self.text('1992'), {'analyzer_text_slow': {'seconds': 19.92}}))
        text = str(caught.exception) + ' '.join(getattr(caught.exception, '__notes__', ()))
        self.assertIn('analyzer_text_slow', text, 'ошибка называет звено по метке хода')
        self.assertIn('дедлайн', text)

    async def test_chain_within_its_deadline_runs(self):
        kernel = self.make_kernel(multimodal_chain_deadline_factor=1.0, multimodal_chain_deadline_extra=9.05)
        chain = self.links(kernel)
        result = await within(chain.run_async(self.text('0905'), {'analyzer_text_slow': {'seconds': 0.0}}))
        self.assertEqual(len(result['value']), 2)

    async def test_worker_timeout_in_direct_call_session_and_chain(self):
        kernel = self.make_kernel(multimodal_pool_task_timeout=0.4)
        chain = self.links(kernel, slow_limit=5, worker_task_timeout=3)
        slow = kernel.multimodal.kernel_get_effector_atomic('analyzer_text_slow')
        item, params = self.text('test'), {'seconds': 0.7}
        self.assertIn('value', await within(slow.invoke_async(item, params)))
        async with slow.session_async(item, params) as session:
            self.assertIn('value', await within(anext(session)))
        self.assertIn('value', await within(chain.run_async(item, {slow.name: params})))

    async def test_worker_timeout_cannot_extend_the_chain_deadline(self):
        kernel = self.make_kernel(multimodal_chain_deadline_factor=1.0, multimodal_chain_deadline_extra=0.5)
        chain = self.links(kernel, worker_task_timeout=5)
        with self.assertRaisesRegex(EffectorExecutionError, 'дедлайн'):
            await within(chain.run_async(self.text('test'), {'analyzer_text_slow': {'seconds': 3.0}}))
