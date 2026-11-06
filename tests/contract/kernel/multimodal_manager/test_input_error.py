# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Штатный отказ эффектора по вине входа — `EffectorInputError` (письмо сессии модулей 05.11, решение владельца 06.11):
тело бросает его, когда вход негодный (битый файл, нет камеры, неверный пароль). Граница тела не докладывает его как
поломку `effector_error`; из пула и из цепочки он доезжает своим видом с чистым текстом тела — без префиксов и трассы
воркера; оповещения нет. Прочие исключения тела — поломка, как были."""
from kernel.errors import ErrorKind
from kernel.events import FORM_SYNC
from kernel.multimodal import (EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY, UNIVERSAL_BINARY, Analyzer,
                               EffectorExecutionError, EffectorInputError, Processor)
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module, within

TEXT = ('text/plain',)
CLEAN = 'в сцене нет камеры «0x7c8»'


class InputErrorCase(MultimodalAsyncCase):
    def make_kernel(self, **overrides):
        overrides.setdefault('strict_errors', False)
        kernel = super().make_kernel(**overrides)
        self.reports = []
        with as_module('error_watch'):
            for event in ('error_reported_atomic', 'error_reported_non_atomic'):
                kernel.events.kernel_subscribe_atomic(event, lambda payload: self.reports.append(payload.report),
                                                      FORM_SYNC, 0)
        return kernel

    def bad(self, kernel, execution, name='analyzer_test_bad_input'):
        return self.register(kernel, self.analyzer(name, session=samples.BadInput, input_types=TEXT,
                                                   execution=execution), module='content')

    def effector_errors(self):
        return [report for report in self.reports if report.kind == ErrorKind.EFFECTOR_ERROR]

    def assert_clean(self, error):
        self.assertIsInstance(error, EffectorInputError)
        self.assertIsInstance(error, EffectorExecutionError, 'кто ловит общую ошибку исполнения — ловит и эту')
        self.assertEqual(error.text, CLEAN, 'текст тела — как есть')
        self.assertNotIn('воркер', str(error))
        self.assertNotIn('Traceback', str(error))


class InProcessTest(InputErrorCase):
    async def test_in_process_input_error_reaches_the_caller_and_is_not_a_breakage(self):
        kernel = self.make_kernel()
        bad = self.bad(kernel, EXECUTION_IN_PROCESS_ONLY)
        with as_module('caller'), self.assertRaises(EffectorInputError) as caught:
            await within(bad.invoke_async(self.text('x')))
        self.assert_clean(caught.exception)
        self.assertEqual(self.effector_errors(), [], 'вход плохой — эффектор цел, доклада нет')

    async def test_sync_attempt_too(self):
        kernel = self.make_kernel()
        bad = self.bad(kernel, EXECUTION_IN_PROCESS_ONLY)
        with as_module('caller'), self.assertRaises(EffectorInputError) as caught:
            bad.try_invoke(self.text('x'))
        self.assert_clean(caught.exception)
        self.assertEqual(self.effector_errors(), [])

    async def test_other_exceptions_are_still_a_breakage(self):
        """Страж: поломка тела докладывается, как была."""
        kernel = self.make_kernel()
        failing = self.register(kernel, self.analyzer('analyzer_test_failing', session=samples.Failing,
                                                      input_types=TEXT, execution=EXECUTION_IN_PROCESS_ONLY),
                                module='content')
        with as_module('caller'), self.assertRaises(ValueError):
            await within(failing.invoke_async(self.text('x')))
        self.assertEqual(len(self.effector_errors()), 1)


class PoolTest(InputErrorCase):
    async def test_pool_input_error_arrives_as_itself_with_the_clean_text(self):
        kernel = self.make_kernel()
        bad = self.bad(kernel, EXECUTION_POOL_ONLY)
        with as_module('caller'), self.assertRaises(EffectorInputError) as caught:
            await within(bad.invoke_async(self.text('x')))
        self.assert_clean(caught.exception)
        self.assertIn('analyzer_test_bad_input', ' '.join(getattr(caught.exception, '__notes__', ())),
                      'имя эффектора — заметкой, не в тексте')
        self.assertEqual(self.effector_errors(), [])

    async def test_pool_breakage_is_still_reported(self):
        """Страж: поломка тела в пуле — доклад, как был."""
        kernel = self.make_kernel()
        failing = self.register(kernel, self.analyzer('analyzer_test_failing', session=samples.Failing,
                                                      input_types=TEXT, execution=EXECUTION_POOL_ONLY),
                                module='content')
        with as_module('caller'), self.assertRaises(EffectorExecutionError) as caught:
            await within(failing.invoke_async(self.text('x')))
        self.assertNotIsInstance(caught.exception, EffectorInputError)
        self.assertEqual(len(self.effector_errors()), 1)


class ChainTest(InputErrorCase):
    async def test_chain_link_input_error_fused_and_unfused(self):
        kernel = self.make_kernel()
        self.register(kernel, Processor(name='processor_text_upper', session=samples.Upper, types=TEXT,
                                        execution=EXECUTION_POOL_ONLY, max_duration=9.05,
                                        parameters=self.processor().parameters))
        self.bad(kernel, EXECUTION_POOL_ONLY, name='analyzer_text_bad_input')
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_text_upper', 'analyzer_text_bad_input'))
        for fuse in (True, False):
            with self.subTest(fuse=fuse):
                self.reports.clear()
                with as_module('caller'), self.assertRaises(EffectorInputError) as caught:
                    await within(chain.run_async(self.text('x'), fuse=fuse))
                self.assert_clean(caught.exception)
                self.assertEqual(self.effector_errors(), [])

    async def test_in_process_chain_link(self):
        kernel = self.make_kernel()
        self.register(kernel, self.processor())
        self.bad(kernel, EXECUTION_IN_PROCESS_ONLY, name='analyzer_text_bad_input')
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_text_upper', 'analyzer_text_bad_input'))
        with as_module('caller'), self.assertRaises(EffectorInputError) as caught:
            await within(chain.run_async(self.text('x')))
        self.assert_clean(caught.exception)
        self.assertEqual(self.effector_errors(), [])


class DetectionTest(InputErrorCase):
    async def test_a_recognizer_refusing_its_input_is_a_quiet_refusal(self):
        """Распознаватель типа, сказавший «вход не мой и битый» исключением входа, — отказ без доклада."""
        kernel = self.make_kernel()
        with as_module('content'):
            kernel.multimodal.kernel_register_effector_atomic(Analyzer(
                name='analyzer_bad_is_content', session=samples.BadInput, universality=UNIVERSAL_BINARY,
                execution=EXECUTION_IN_PROCESS_ONLY, max_duration=9.05))
        with as_module('caller'):
            binary = self.hot_chunk(kernel, b'\x89PNG0x7c8')
            result = await within(kernel.multimodal.kernel_detect_content_type_or_ambiguity_async(binary))
        self.assertIsNone(result.content_type)
        self.assertEqual(self.effector_errors(), [])
