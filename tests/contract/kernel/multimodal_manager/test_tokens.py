# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §1 п.28, §2.7; арх 043 §7: функции токенов менеджера — текст оценщиком, бинарный — анализатором
`get_<нормализованная подсказка>_tokens`, «не посчитано» — маркер; наборы — кортеж с непосчитанными; улучшенные
формы добирают лямбдой; подсчитанное кладётся в кеш чанка; профиль оценщика и верхняя граница."""
from kernel.entities.message import Message, ServiceAuthor
from kernel.lib.tokens import O200K, CharClassTokenEstimator, TokenProfile
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module


class TokenFunctionsTest(MultimodalAsyncCase):
    def setUp(self):
        super().setUp()
        samples.TOKEN_CALLS.clear()

    def with_raw_tokens(self, kernel):
        self.register(kernel, self.analyzer('get_test_raw_tokens', session=samples.RawTokens))

    async def test_text_and_binary_and_marker(self):
        kernel = self.make_kernel()
        self.with_raw_tokens(kernel)
        multimodal = kernel.multimodal
        text = self.text('Привет, как дела у тебя сегодня?')
        self.assertEqual(multimodal.kernel_get_chunk_tokens_non_atomic(text),
                         CharClassTokenEstimator().estimate(text.text))
        raw = self.hot_chunk(kernel, b'x' * 100, type_hint='TEST/RAW')
        self.assertEqual(multimodal.kernel_get_chunk_tokens_non_atomic(raw), 10, 'имя — нормализованная подсказка')
        unknown = self.hot_chunk(kernel, b'x' * 100, type_hint='test/unknown')
        self.assertEqual(multimodal.kernel_get_chunk_tokens_non_atomic(unknown), -1)
        self.assertEqual(multimodal.kernel_get_chunk_tokens_non_atomic(unknown, -7), -7)
        nohint = self.hot_chunk(kernel, b'x' * 100)
        self.assertEqual(multimodal.kernel_get_chunk_tokens_non_atomic(nohint), -1)

    async def test_cache_of_the_chunk(self):
        kernel = self.make_kernel()
        self.with_raw_tokens(kernel)
        raw = self.hot_chunk(kernel, b'x' * 100, type_hint='test/raw')
        multimodal = kernel.multimodal
        self.assertIsNone(multimodal.cached_chunk_tokens(raw))
        multimodal.kernel_get_chunk_tokens_non_atomic(raw)
        multimodal.kernel_get_chunk_tokens_non_atomic(raw)
        self.assertEqual(samples.TOKEN_CALLS, [100], 'второй раз — из кеша чанка')
        self.assertEqual(multimodal.cached_chunk_tokens(raw), 10)
        text = self.text('abc')
        multimodal.kernel_get_chunk_tokens_non_atomic(text)
        self.assertEqual(multimodal.cached_chunk_tokens(text), CharClassTokenEstimator().estimate('abc'))

    async def test_sets_messages_and_fallback(self):
        kernel = self.make_kernel()
        self.with_raw_tokens(kernel)
        multimodal = kernel.multimodal
        a, b = self.text('one two'), self.text('three')
        raw = self.hot_chunk(kernel, b'x' * 50, type_hint='test/raw')
        lost = self.hot_chunk(kernel, b'y', type_hint='test/lost')
        expected = (CharClassTokenEstimator().estimate('one two') + CharClassTokenEstimator().estimate('three') + 5)
        total, uncounted = multimodal.kernel_get_chunks_tokens_non_atomic(iter([a, b, raw, lost]))
        self.assertEqual((total, uncounted), (expected, (lost,)))
        self.assertEqual(multimodal.kernel_get_chunks_tokens_non_atomic([a, b, raw, lost], lambda chunk: 1000),
                         (expected + 1000, ()))
        first = Message((a, raw), author=ServiceAuthor.STDIN)
        second = Message((b, lost), author=ServiceAuthor.STDIN)
        self.assertEqual(multimodal.kernel_get_message_tokens_non_atomic(second), (CharClassTokenEstimator().estimate(
            'three'), (lost,)))
        self.assertEqual(multimodal.kernel_get_messages_tokens_non_atomic([first, second]), (expected, (lost,)))
        self.assertEqual(multimodal.kernel_get_messages_tokens_non_atomic([first, second], lambda chunk: 1),
                         (expected + 1, ()))
        self.assertEqual(multimodal.kernel_get_message_tokens_non_atomic(second, lambda chunk: 2),
                         (CharClassTokenEstimator().estimate('three') + 2, ()))

    async def test_profile_and_upper_bound(self):
        kernel = self.make_kernel()
        multimodal = kernel.multimodal
        text = self.text('Проверка профиля и верхней границы оценки токенов в тексте')
        plain = multimodal.kernel_get_chunk_tokens_non_atomic(text)
        heavy = CharClassTokenEstimator(TokenProfile.derive(O200K, name='heavy', cyrillic=0.6))
        self.assertGreater(multimodal.kernel_get_chunk_tokens_non_atomic(text, estimator=heavy), plain)
        self.assertGreaterEqual(multimodal.kernel_get_chunk_tokens_non_atomic(text, upper_bound=True), plain)
        self.assertEqual(multimodal.kernel_get_chunk_tokens_non_atomic(text), plain, 'кеш различает оценщик и режим')


class EstimatorIdentityTest(MultimodalAsyncCase):
    """ТЗ 1.15ж, пакет 4.13 (MM-09а, MM-11): ключ кеша различает оценщика по профилю целиком, не по имени профиля;
    стоковый анализатор текста и функции токенов менеджера считают одним оценщиком по умолчанию."""

    async def test_two_profiles_with_one_name_do_not_share_the_cache(self):
        kernel = self.make_kernel()
        multimodal = kernel.multimodal
        text = self.text('Проверка ключа кеша: одно имя профиля, разные коэффициенты')
        light = CharClassTokenEstimator(TokenProfile.derive(O200K, name='o200k', cyrillic=0.1))
        heavy = CharClassTokenEstimator(TokenProfile.derive(O200K, name='o200k', cyrillic=0.9))
        first = multimodal.kernel_get_chunk_tokens_non_atomic(text, estimator=light)
        second = multimodal.kernel_get_chunk_tokens_non_atomic(text, estimator=heavy)
        self.assertEqual((first, second), (light.estimate(text.text), heavy.estimate(text.text)))
        self.assertNotEqual(first, second)

    async def test_equal_profiles_share_the_cache(self):
        kernel = self.make_kernel()
        multimodal = kernel.multimodal
        text = self.text('abc')
        multimodal.kernel_get_chunk_tokens_non_atomic(text, estimator=CharClassTokenEstimator())
        self.assertEqual(multimodal.cached_chunk_tokens(text), CharClassTokenEstimator().estimate('abc'),
                         'оценщик по умолчанию и равный ему — один ключ')

    async def test_stock_analyzer_and_manager_count_with_one_default_estimator(self):
        from kernel.lib.tokens import DEFAULT_ESTIMATOR
        kernel = self.make_kernel()
        multimodal = kernel.multimodal
        self.assertIs(multimodal.tokens.estimator, DEFAULT_ESTIMATOR)
        text = self.text('Один оценщик на систему: стоковый анализатор и функции токенов')
        analyzer = multimodal.kernel_get_effector_atomic('analyzer_text_tokens')
        ok, structure = analyzer.try_invoke(text)
        self.assertTrue(ok)
        self.assertEqual(structure['value'], multimodal.kernel_get_chunk_tokens_non_atomic(text))


class BinaryCacheGenerationTest(MultimodalAsyncCase):
    """ТЗ 1.15ж, пакет 2.2 (MM-09б, вердикт 4.4): ключ кеша токенов бинарного чанка несёт поколение реестра
    эффекторов — снятие или замена анализатора делает кешированное число недействительным."""

    async def test_removed_analyzer_invalidates_the_cached_number(self):
        kernel = self.make_kernel()
        multimodal = kernel.multimodal
        self.register(kernel, self.analyzer('get_test_raw_tokens', session=samples.RawTokens))
        raw = self.hot_chunk(kernel, b'x' * 100, type_hint='test/raw')
        self.assertEqual(multimodal.kernel_get_chunk_tokens_non_atomic(raw), 10)
        with as_module('demo'):
            multimodal.kernel_delete_effector_atomic('get_test_raw_tokens')
        self.assertIsNone(multimodal.cached_chunk_tokens(raw))
        self.assertEqual(multimodal.kernel_get_chunk_tokens_non_atomic(raw), -1, 'анализатора нет — маркер, не кеш')
        self.register(kernel, self.analyzer('get_test_raw_tokens', session=samples.Tenfold))
        self.assertEqual(multimodal.kernel_get_chunk_tokens_non_atomic(raw), 1000, 'новый анализатор — новое число')
