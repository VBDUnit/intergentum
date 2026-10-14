# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §4, chaos: мусор от внешнего кода эффектора в stdout воркера. Воркер переносит stdout в stderr первым
действием и отдаёт протоколу сохранённый дескриптор (ТЗ 1.11в), поэтому шум не входит в канал протокола: задача
отвечает как обычно, а если воркер после шума умер — шум в хвосте stderr в тексте ошибки, виновник назван. Пул жив
в обоих случаях и обслуживает следующие вызовы."""
from kernel.multimodal import EXECUTION_POOL_ONLY, EffectorExecutionError
from tests._support import world
from tests.chaos.multimodal import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, within


class StdoutNoiseChaosTest(MultimodalAsyncCase):
    def _raw(self, kernel):
        return self.hot_chunk(kernel, b'x', type_hint='test/raw')

    async def test_noise_in_worker_stdout_does_not_break_the_protocol_and_the_answer_arrives(self):
        kernel = self.make_kernel()
        noisy = self.register(kernel, self.analyzer('analyzer_test_noisy', session=samples.Noisy,
                                                    execution=EXECUTION_POOL_ONLY))
        raw = self._raw(kernel)
        first = await within(noisy.invoke_async(raw))
        self.assertNotEqual(first['value'], world.getpid(), 'исполнял воркер, не процесс системы')
        second = await within(noisy.invoke_async(raw))
        self.assertEqual(second['value'], first['value'], 'тот же воркер после шума: протокол цел, воркер не списан')
        self.assert_no_warnings(kernel)

    async def test_noise_then_death_is_a_diagnosed_error_with_the_noise_in_the_stderr_tail(self):
        kernel = self.make_kernel()
        crashing = self.register(kernel, self.analyzer('analyzer_test_noisy_crash', session=samples.NoisyThenCrash,
                                                       execution=EXECUTION_POOL_ONLY))
        plain = self.register(kernel, self.analyzer('analyzer_test_plain', session=samples.Plain,
                                                    execution=EXECUTION_POOL_ONLY))
        raw = self._raw(kernel)
        with self.assertRaises(EffectorExecutionError) as caught:
            await within(crashing.invoke_async(raw))
        text = str(caught.exception)
        self.assertIn('код выхода 9', text, 'смерть названа кодом выхода')
        self.assertIn(samples.NOISE_MARK, text, 'шум внешнего кода не пропал: он в хвосте stderr воркера')
        self.assertIn('analyzer_test_noisy_crash', text, 'виновник-эффектор назван')
        self.assertNotEqual((await within(plain.invoke_async(raw)))['value'], world.getpid(),
                            'пул жив: следующий вызов исполнил новый воркер')
