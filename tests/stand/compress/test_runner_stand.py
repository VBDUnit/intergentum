# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""С2 ТЗ `module_compress`: исполнитель политики над набором сообщений и публичные функции семейства `compress_*`
(концепт «Механика работы», «Фаза», «Действие сжатия», «Исключения», «Нештатные ситуации»; арх справки §5)."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from tests.stand.compress import samples
from tests.stand.compress._support import CompressStandCase, as_module, code

TEXT = {'assert': 'chunk.is_text_with_length_in_range', 'min': 0, 'max': 2147483647}
COUNT = {'analyzer': 'analyzer_any_constant', 'parameters': {'value': 1}, 'aggregator': {'kind': 'SUM'},
         'overflow_assertion': {'assert': 'num.greater_than', 'value': 1000}}


def _target(limit, analyzer='analyzer_text_length', assertion=None):
    return {'meta': {'name': 'chars'}, 'chunk_assertion': assertion or TEXT, 'analyzer': analyzer,
            'aggregator': {'kind': 'SUM'}, 'target_value': limit}


def _policy(actions, limit=10, *, max_iterations=3, max_useless=2, targets=None, on_missing=None):
    policy = {'meta': {'name': 'test'}, 'targets': targets if targets is not None else [_target(limit)],
              'phases': [{'meta': {'name': 'one'}, 'max_iterations': max_iterations,
                          'max_useless_iterations': max_useless, 'actions': actions}]}
    if on_missing is not None:
        policy['on_missing'] = on_missing
    return policy


def _action(kind, effector=None, **fields):
    action = {'kind': kind, 'chunk_assertion': TEXT, 'batch_limits': [COUNT]}
    if effector is not None:
        action['effector'] = effector
    action.update(fields)
    return action


def _texts(messages):
    return [''.join(chunk.text for chunk in message.chunks_non_atomic() if isinstance(chunk, TextChunk))
            for message in messages]


class RunnerStandCase(CompressStandCase):
    MODULES = ('compress',)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        samples.CALLS.clear()
        with as_module('tester'):
            for effector in (samples.llm(), samples.broken(), samples.grow(), samples.group_key()):
                self.kernel.multimodal.kernel_register_effector_atomic(effector)

    def message(self, text, *, disabled=None, meta=()):
        message = Message((TextChunk(text),))
        with as_module('tester'):
            if disabled is not None:
                message.meta.set(AREA_GLOBAL, 'compress.disable', disabled)
            for key, value in meta:
                message.meta.set(AREA_GLOBAL, key, value)
        return message

    async def compress(self, messages, policy, **kwargs):
        return await code('public.api').compress_messages(messages, policy, **kwargs)


class PhasesTest(RunnerStandCase):
    async def test_already_reached_changes_nothing(self):
        messages = (self.message('abc'), self.message('de'))
        out, report = await self.compress(messages, _policy([_action('DELETE')], limit=100))
        self.assertTrue(report['success'])
        self.assertTrue(all(a is b for a, b in zip(out, messages)), 'те же объекты')
        self.assertEqual(report['phases'], [], 'ни одной фазы не понадобилось')

    async def test_merge_digest_takes_the_place_of_the_first_and_protected_stay(self):
        protected = self.message('слот тула', disabled=1)
        messages = (self.message('a' * 200), protected, self.message('b' * 200), self.message('c' * 200))
        policy = _policy([_action('MERGE_TO_ONE', 'converter_any_llm',
                                  result_caption_template='[digest of {{chunk.names}}]')], limit=400)
        out, report = await self.compress(messages, policy)
        self.assertTrue(report['success'], report)
        self.assertEqual(len(out), 2)
        self.assertIs(out[1], protected, 'несжимаемое — тот же объект и стоит после дайджеста')
        digest = out[0]
        self.assertTrue(digest.chunks_non_atomic()[0].text.startswith('summary of 3'))
        self.assertIn('.txt', digest.chunks_non_atomic()[1].text, 'подпись с видимыми именами слитых чанков')
        self.assertIsNone(digest.author)
        self.assertEqual(digest.meta.keys(), (), 'результат слияния — без меты')
        self.assertEqual(report['excluded'], 1)

    async def test_protected_text_is_not_measured(self):
        out, report = await self.compress((self.message('x' * 500, disabled=True), self.message('ok')),
                                          _policy([_action('DELETE')], limit=10))
        self.assertTrue(report['success'], '`true` руками — как 1; несжимаемое в метрики не входит')
        self.assertEqual(len(out), 2)

    async def test_replace_each_keeps_order_and_builds_new_message_without_meta(self):
        tool_answer = self.message('t' * 100, meta=(('answer', True),))
        short = self.message('ok')
        out, report = await self.compress((tool_answer, short), _policy([_action(
            'REPLACE_EACH', 'converter_any_llm', chunk_assertion={'assert': 'chunk.is_text_with_length_in_range',
                                                                  'min': 50, 'max': 10 ** 6})], limit=40))
        self.assertTrue(report['success'], report)
        self.assertEqual(_texts(out), ['summary of 1 chunk(s)', 'ok'])
        self.assertIsNot(out[0], tool_answer)
        self.assertIs(out[1], short)
        self.assertEqual(out[0].meta.keys(), (), 'вне ленты меты в новые сообщения не переносится')

    async def test_delete_with_placeholder_and_keep_if_meta(self):
        marked = self.message('m' * 50, meta=(('source', 'mail'),))
        plain = self.message('p' * 50)
        out, report = await self.compress((marked, plain), _policy([_action(
            'DELETE', keep_if_meta=True, keep_if_meta_template='[выгружено]')], limit=20))
        self.assertTrue(report['success'], report)
        self.assertEqual(_texts(out), ['[выгружено]'], 'с метой — плашка, без меты — удалено')

    async def test_batches_follow_triplets(self):
        two = dict(COUNT, overflow_assertion={'assert': 'num.greater_than', 'value': 2})
        messages = tuple(self.message('z' * 30) for _ in range(5))
        out, report = await self.compress(messages, _policy([_action('MERGE_TO_ONE', 'converter_any_llm',
                                                                     batch_limits=[two])], limit=100))
        self.assertTrue(report['success'], report)
        self.assertEqual([calls for calls, _ in samples.CALLS], [2, 2, 1], 'пачки по два чанка')
        self.assertEqual(len(out), 3)

    async def test_useless_iterations_fail_the_phase_then_the_policy(self):
        messages = (self.message('g' * 50),)
        out, report = await self.compress(messages, _policy([_action('REPLACE_EACH', 'processor_test_grow')],
                                                            limit=10, max_iterations=10, max_useless=3))
        self.assertFalse(report['success'])
        self.assertEqual(report['outcome'], 'phases_exhausted')
        self.assertEqual(report['phases'][0]['iterations'], 3)
        self.assertEqual(report['phases'][0]['outcome'], 'failed')
        self.assertIs(out[0], messages[0], 'провал — исходный набор как был')

    async def test_once_per_phase_action_does_not_retry_when_other_actions_can_repeat(self):
        action = _action('MERGE_TO_ONE', 'converter_any_llm', once_per_phase=True)
        messages = (self.message('word ' * 200),)
        out, report = await self.compress(messages, _policy([action], limit=1, max_iterations=2))
        self.assertEqual(report['outcome'], 'phases_exhausted')
        self.assertEqual(report['phases'][0]['iterations'], 2)
        self.assertEqual(samples.CALLS, [(1, None)])
        self.assertIs(out[0], messages[0])

    async def test_model_selector_of_the_call_overrides_the_policy(self):
        policy = _policy([_action('MERGE_TO_ONE', 'converter_any_llm', model_selector='same_as_target')], limit=10)
        await self.compress((self.message('q' * 40),), policy, model_selector={'model': 'cheap'})
        self.assertEqual(samples.CALLS[0][1], {'model': 'cheap'})


class ExceptLatestTest(RunnerStandCase):
    """Вторая ступень отбора `except_latest_by` (решение владельца 05.11): из отобранных утверждением — кроме последнего
    по положению в каждой группе; ключ группы даёт анализатор."""

    def versions(self):
        return tuple(self.message(f'{key} ' + 'v' * 58) for key in ('A', 'B', 'A', 'A', 'B'))

    async def test_every_group_keeps_its_latest(self):
        out, report = await self.compress(self.versions(), _policy([_action(
            'REPLACE_EACH', 'converter_any_llm', except_latest_by={'analyzer': 'analyzer_test_group_key'})],
            limit=200))
        self.assertTrue(report['success'], report)
        texts = _texts(out)
        self.assertEqual(texts[:3], ['summary of 1 chunk(s)'] * 3)
        self.assertEqual([text[0] for text in texts[3:]], ['A', 'B'], 'последние в группах A и B не тронуты')

    async def test_latest_stay_even_when_the_target_is_not_reached(self):
        out, report = await self.compress(self.versions(), _policy([_action(
            'DELETE', except_latest_by={'analyzer': 'analyzer_test_group_key'})], limit=10))
        self.assertFalse(report['success'], 'последних удалить нельзя — цель недостижима, лента как была')
        self.assertEqual(len(out), 5)

    async def test_missing_key_analyzer_is_one_group(self):
        out, report = await self.compress(self.versions(), _policy([_action(
            'REPLACE_EACH', 'converter_any_llm', except_latest_by={'analyzer': 'analyzer_nobody'})], limit=200))
        self.assertTrue(report['success'], report)
        self.assertEqual(_texts(out)[-1][0], 'B', 'нетронутым остаётся последний в наборе')
        self.assertEqual(_texts(out)[:4], ['summary of 1 chunk(s)'] * 4)

    async def test_bad_field_is_a_policy_error(self):
        policy = code('policy')
        with self.assertRaises(policy.PolicyError):
            policy.parse_policy(_policy([_action('DELETE', except_latest_by={'analyser': 'x'})]))
        parsed = policy.parse_policy(_policy([_action('DELETE', except_latest_by={'analyzer': 'x',
                                                                                  'parameters': {'k': 1}})]))
        key = parsed.phases[0].actions[0].except_latest_by
        self.assertEqual((key.analyzer, key.parameters), ('x', {'k': 1}))


class MissingTest(RunnerStandCase):
    async def test_missing_processor_skip_action_falls_through_to_next(self):
        policy = _policy([_action('MERGE_TO_ONE', 'processor_none', on_missing={'processor': 'skip_action'}),
                          _action('DELETE')], limit=5)
        out, report = await self.compress((self.message('x' * 40),), policy)
        self.assertTrue(report['success'])
        self.assertEqual(out, ())
        self.assertEqual(report['missing'][0][:2], ['processor', 'processor_none'])
        self.assertEqual(len(self.notices('compress.missing_entity')), 1)

    async def test_missing_processor_stub_replaces_the_chunks(self):
        policy = _policy([_action('REPLACE_EACH', 'processor_none')], limit=60,
                         on_missing={'stub_template': '[нет обработчика для {{chunk.type_help}}]'})
        out, report = await self.compress((self.message('x' * 100),), policy)
        self.assertTrue(report['success'], report)
        self.assertEqual(_texts(out), ['[нет обработчика для ]'])

    async def test_missing_processor_fail_policy(self):
        policy = _policy([_action('REPLACE_EACH', 'processor_none', on_missing={'processor': 'fail_policy'})],
                         limit=5)
        messages = (self.message('x' * 40),)
        out, report = await self.compress(messages, policy)
        self.assertEqual(report['outcome'], 'fail_policy')
        self.assertIs(out[0], messages[0])

    async def test_missing_assertion_assume_false_makes_the_action_idle(self):
        policy = _policy([_action('DELETE', chunk_assertion={'assert': 'no.such_assertion'})], limit=5,
                         max_useless=1)
        out, report = await self.compress((self.message('x' * 40),), policy)
        self.assertFalse(report['success'])
        self.assertEqual(report['missing'][0][0], 'assertion')

    async def test_missing_analyzer_of_a_target_counts_as_zero(self):
        policy = _policy([_action('DELETE')], targets=[_target(0, analyzer='analyzer_none')])
        out, report = await self.compress((self.message('x' * 40),), policy)
        self.assertTrue(report['success'], 'удалённый тип — цель достигнута тривиально')
        self.assertEqual(len(out), 1)

    async def test_broken_effector_body_is_loud(self):
        """Падение тела эффектора — баг эффектора: ядро его докладывает, сжатие не глотает (плашка п.8)."""
        policy = _policy([_action('REPLACE_EACH', 'processor_test_broken')], limit=5, max_useless=1)
        with self.assertRaises(ValueError):
            await self.compress((self.message('x' * 40),), policy)

    async def test_refused_execution_keeps_the_chunk_and_warns_once(self):
        """Отказ исполнения ядром (параметры не по паспорту) — штатный исход: чанк как был, одно предупреждение."""
        messages = (self.message('x' * 40), self.message('y' * 40))
        policy = _policy([_action('REPLACE_EACH', 'processor_test_grow', parameters={'unknown': 1})], limit=5,
                         max_useless=1)
        out, report = await self.compress(messages, policy)
        self.assertFalse(report['success'])
        self.assertEqual(len(report['effector_errors']), 2)
        self.assertEqual(len(self.notices('compress.effector_failed')), 1, 'одно предупреждение на место')


class PublicFunctionsTest(RunnerStandCase):
    async def test_called_by_the_mandatory_procedure(self):
        modules = self.kernel.modules
        with as_module('tester'):
            self.assertTrue(modules.kernel_module_exists_atomic('compress'))
            names = {item.name for item in modules.kernel_get_module_public_functions_atomic('compress')}
            self.assertTrue({'compress_messages', 'compress_chunks', 'compress_chunk', 'compress_text'} <= names)
            text, report = await modules.kernel_call_module_function_async(
                'compress', 'compress_text', 'w' * 100, _policy([_action('MERGE_TO_ONE', 'converter_any_llm')],
                                                                limit=50))
        self.assertEqual(text, 'summary of 1 chunk(s)')
        self.assertTrue(report['success'])

    async def test_compress_chunks_merges_them_together(self):
        chunks = (TextChunk('a' * 40), TextChunk('b' * 40))
        out, report = await code('public.api').compress_chunks(
            chunks, _policy([_action('MERGE_TO_ONE', 'converter_any_llm')], limit=50))
        self.assertEqual([chunk.text for chunk in out], ['summary of 2 chunk(s)'])

    async def test_context_meta_is_visible_to_templates(self):
        policy = _policy([_action('REPLACE_EACH', 'converter_any_llm',
                                  per_chunk_caption_template='[{{chunk.meta.purpose}}]')], limit=60)
        out, _report = await code('public.api').compress_chunk(TextChunk('q' * 100), policy, {'purpose': 'найти ошибку'})
        self.assertEqual([chunk.text for chunk in out], ['summary of 1 chunk(s)', '[найти ошибку]'])

    async def test_stock_policy_groups_long_texts_in_one_digest(self):
        text = ' '.join(f'word{index}' for index in range(40000))
        protected = self.message('protected ' * 10000, disabled=True)
        messages = (self.message(text), self.message('Second part'), protected)
        out, report = await self.compress(messages, None)
        self.assertTrue(report['success'], report)
        self.assertEqual(samples.CALLS, [(2, 'same_as_target')])
        self.assertIn('summary of 2 chunk(s)', _texts(out)[0])
        self.assertIs(out[-1], protected)
        _name, before, limit = report['metrics_before'][0]
        self.assertEqual(limit, min(16384, max(2048, before // 8)))
        self.assertEqual(report['metrics_after'][0][2], limit)

    async def test_input_share_uses_both_bounds_and_skips_already_small_inputs(self):
        for words, expected_limit in ((100, 2048), (80000, None), (240000, 16384)):
            with self.subTest(words=words):
                samples.CALLS.clear()
                _out, report = await self.compress((self.message('word ' * words),), None)
                self.assertTrue(report['success'], report)
                _name, before, limit = report['metrics_before'][0]
                self.assertEqual(limit, expected_limit if expected_limit is not None else before // 8)
                self.assertEqual(len(samples.CALLS), int(before > limit))


class NoLlmTest(CompressStandCase):
    MODULES = ('compress',)

    async def test_stock_policy_without_llm_cuts_by_algorithm(self):
        text = ' '.join(f'word{index}' for index in range(40000))
        out, report = await code('public.api').compress_text(text)
        self.assertTrue(report['success'], report)
        self.assertLess(len(out), len(text))
        self.assertIn('removed by context compression', out)
        self.assertEqual({item[1] for item in report['missing']}, {'converter_any_llm'})
        self.assertEqual({item[3] for item in report['missing']}, {'skip_action'})


class ImagesTest(CompressStandCase):
    """Настоящая мультимодальность: тактика картинок приезжает дополнением `.compress` модуля изображений, политика
    о картинках не знает ничего, кроме цели."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from tests._support.waiting import within
        self.addAsyncCleanup(lambda: within(self.kernel.multimodal.shutdown_pool_async(emergency=True)))
        import importlib
        self.lib = importlib.import_module('modules.images.lib.microimg')

    def png(self, width, height):
        frame = self.lib.make_frame(width, height, 'bgra8', bytes((10, 20, 200, 255)) * (width * height))
        return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            self.lib.encode_png(frame), type_hint='image/png', extension='png')

    async def test_tokens_target_takes_pictures_in_through_the_kernel_door(self):
        """Цель «токены любого чанка» (дверь ядра) видит картинки через их `get_*_tokens`: одни картинки — уже повод
        сжимать, хотя политика о картинках не знает ничего."""
        message = Message((self.png(2000, 1500),))
        before = self.kernel.multimodal.kernel_get_chunk_tokens_non_atomic(message.chunks_non_atomic()[0])
        self.assertGreater(before, 0)
        policy = {'meta': {'name': 'tokens'}, 'extensible': True, 'targets': [{
            'chunk_assertion': 'const.true', 'tokens': True, 'aggregator': {'kind': 'SUM'},
            'target_value': before - 1}],
            'phases': [{'max_iterations': 3, 'actions': []}]}
        out, report = await code('public.api').compress_messages((message,), policy)
        self.assertTrue(report['success'], report)
        after = self.kernel.multimodal.kernel_get_chunk_tokens_non_atomic(out[0].chunks_non_atomic()[0])
        self.assertLess(after, before)
        self.assertEqual(report['missing'], [])

    async def test_share_of_the_window_without_an_agent_takes_the_default_window(self):
        """Решение архитектора 29.10: вне ленты агента доля — от условного окна `[limits].default_context_window`."""
        policy = {'meta': {'name': 'share'}, 'targets': [{
            'meta': {'name': 'tokens'}, 'chunk_assertion': 'const.true', 'tokens': True, 'aggregator': {'kind': 'SUM'},
            'target_value': {'of_context_window': 0.001}}], 'phases': [{'max_iterations': 1, 'actions': []}]}
        _out, report = await code('public.api').compress_messages((Message((TextChunk('слово'),)),), policy)
        self.assertTrue(report['success'], report)
        self.assertEqual(report['metrics_before'][0][2], 128, '0.001 от 128000')

    async def test_context_window_without_an_agent_is_the_default_one(self):
        self.assertEqual(code('public.api').compress_get_context_window(None), (128000, False))

    async def test_type_without_a_tokens_analyzer_is_a_missing_analyzer(self):
        chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'\x00\x01' * 10, extension='bin')
        policy = {'meta': {'name': 'tokens'}, 'on_missing': {'analyzer': 'assume_zero'}, 'targets': [{
            'chunk_assertion': 'const.true', 'tokens': True, 'aggregator': {'kind': 'SUM'}, 'target_value': 0}],
            'phases': [{'max_iterations': 1, 'actions': []}]}
        _out, report = await code('public.api').compress_messages((Message((chunk,)),), policy)
        self.assertTrue(report['success'], 'не посчитать — ноль по инструкции')
        self.assertEqual([item[:2] for item in report['missing']],
                         [['analyzer', 'kernel_get_chunk_tokens_non_atomic']])
        self.assertTrue(self.notices('compress.missing_entity'))

    async def test_big_picture_shrinks_by_the_images_addition(self):
        policy = {'meta': {'name': 'pictures'}, 'extensible': True, 'targets': [{
            'chunk_assertion': {'assert': 'image.is_raster'}, 'analyzer': 'analyzer_image_area',
            'aggregator': {'kind': 'SUM'}, 'target_value': 1000000}],
            'phases': [{'max_iterations': 3, 'actions': []}, {'max_iterations': 2, 'actions': []}]}
        message = Message((TextChunk('смотри'), self.png(2000, 1500)))
        out, report = await code('public.api').compress_messages((message,), policy)
        self.assertTrue(report['success'], report)
        self.assertEqual([item['source'] for item in report['composition']], ['images'])
        picture = out[0].chunks_non_atomic()[1]
        area = await self.kernel.multimodal.kernel_get_effector_atomic('analyzer_image_area').invoke_async(picture)
        self.assertLessEqual(area['value'], 1000000)
        self.assertEqual(out[0].chunks_non_atomic()[0].text, 'смотри', 'текст не тронут')
