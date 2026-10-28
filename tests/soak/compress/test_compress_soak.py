# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Нагрузка модуля сжатия (ТЗ `module_compress` С4, soak) — только под `--slow`: сотни прогонов машины политик над
наборами по сотне сообщений без утечек в состоянии модуля; большая лента (тысячи сообщений) жмётся и вливается одной
операцией в пределах потолка. Пороги — с запасом над замером 27.10 на машине разработки."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from sync.async_floor import AsyncManualResetEvent
from tests._support import world
from tests.stand.compress import samples
from tests.stand.compress._support import CompressStandCase, as_module, code

RUNS = 300
SET_SIZE = 100
FEED_SIZE = 3000
#: Потолки, с: прогоны машины (алгоритмом, без LLM) и одна большая лента (слияние пачками + вливание).
RUNS_CEILING = 120.0
FEED_CEILING = 120.0

CUT = {'meta': {'name': 'cut'}, 'targets': [{
    'chunk_assertion': {'assert': 'chunk.is_text_with_length_in_range', 'min': 0, 'max': 2147483647},
    'analyzer': 'analyzer_text_length', 'aggregator': {'kind': 'SUM'}, 'target_value': 20000}],
    'phases': [{'max_iterations': 10, 'max_useless_iterations': 3, 'actions': [{
        'kind': 'REPLACE_EACH', 'effector': 'processor_text_truncate',
        'parameters': {'percent': 50, 'mode': 'middle', 'placeholder': '[…]'},
        'chunk_assertion': {'assert': 'chunk.is_text_with_length_in_range', 'min': 100, 'max': 2147483647},
        'batch_limits': [{'analyzer': 'analyzer_any_constant', 'parameters': {'value': 1},
                          'aggregator': {'kind': 'SUM'},
                          'overflow_assertion': {'assert': 'num.greater_than', 'value': 50}}]}]}]}
DIGEST = {'meta': {'name': 'digest'}, 'targets': [{
    'chunk_assertion': {'assert': 'chunk.is_text_with_length_in_range', 'min': 0, 'max': 2147483647},
    'analyzer': 'analyzer_text_length', 'aggregator': {'kind': 'SUM'}, 'target_value': 5000}],
    'phases': [{'max_iterations': 3, 'actions': [{
        'kind': 'MERGE_TO_ONE', 'effector': 'processor_any_llm',
        'chunk_assertion': {'assert': 'chunk.is_text_with_length_in_range', 'min': 0, 'max': 2147483647},
        'batch_limits': [{'analyzer': 'analyzer_any_constant', 'parameters': {'value': 1},
                          'aggregator': {'kind': 'SUM'},
                          'overflow_assertion': {'assert': 'num.greater_than', 'value': 100}}]}]}]}


class CompressSoakTest(CompressStandCase):
    MODULES = ('compress',)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        samples.GATE.clear()
        samples.GATE['open'] = AsyncManualResetEvent(name='soak.compress.gate')
        samples.GATE['open'].set()
        with as_module('tester'):
            self.kernel.multimodal.kernel_register_effector_atomic(samples.gated_llm())

    async def test_many_runs_leave_no_traces(self):
        api, state = code('public.api'), code('state')
        started = world.monotonic()
        for run in range(RUNS):
            messages = tuple(Message((TextChunk(f'{run}-{index} ' * 60),)) for index in range(SET_SIZE))
            _out, report = await api.compress_messages(messages, CUT)
            self.assertTrue(report['success'], report)
        spent = world.monotonic() - started
        self.assertLess(spent, RUNS_CEILING, f'{RUNS} прогонов — {spent:.1f} с')
        self.assertEqual(state.RUNNING.snapshot(), (), 'идущих сжатий не осталось')
        self.assertEqual(len(state.WARNED.snapshot()), 0, 'предупреждений о дополнениях не копится')

    async def test_big_feed_is_compressed_in_one_commit(self):
        _room, root = self.room(self.kernel)
        acts = self.kernel.activities
        with as_module('tester'):
            for index in range(FEED_SIZE):
                acts.kernel_add_message_atomic(root, Message((TextChunk(f'message {index} ' * 10),)))
        replaced = self.collect(self.kernel, 'after_kernel_cas_replace_feed_range_atomic')
        started = world.monotonic()
        report = await code('feed').compress_feed(root, policy=DIGEST)
        spent = world.monotonic() - started
        self.assertTrue(report['success'], report)
        self.assertLess(spent, FEED_CEILING, f'лента {FEED_SIZE} сообщений — {spent:.1f} с')
        self.assertEqual(len(replaced), 1, 'вливание — одна операция')
        self.assertEqual(acts.kernel_get_feed_length_atomic(root), FEED_SIZE // 100)
