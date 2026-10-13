# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §1 п.29, §2.8: утверждения пользуются менеджером мультимодальности через `ctx` (эффекторы, функции
токенов) — «ширина в диапазоне» и «токены в диапазоне» — частные случаи одной механики. Токен-утверждения:
готовый кеш — мгновенный синхронный ответ; нет кеша — синхронно `AsyncAssertionInSyncCheckError`, асинхронно — полная
проверка; «не посчитано» — провал с причиной."""
from kernel.entities.message import Message, ServiceAuthor
from kernel.lib.tokens import CharClassTokenEstimator
from kernel.multimodal import Analyzer
from kernel.rules import AsyncAssertionInSyncCheckError
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module


def has_digit_body(argument, ctx, **params):
    analyzer = ctx.multimodal.kernel_find_effectors_atomic('analyzer_text_digit')[0]
    return analyzer.try_invoke(argument)[1]['value'] is True


class AssertionsUseManagerTest(MultimodalAsyncCase):
    def parse(self, kernel, spec):
        return kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure')

    async def test_module_assertion_calls_an_analyzer_through_ctx(self):
        kernel = self.make_kernel()
        self.register(kernel, Analyzer(name='analyzer_text_digit', session=samples.HasDigit, input_types=('text/plain',),
                                       max_duration=9.05))
        prose = {'ru': lambda params: 'есть цифра', 'en': lambda params: 'has a digit'}
        with as_module('demo'):
            kernel.rules.kernel_register_assertion_atomic('demo.text_has_digit', has_digit_body, (), True,
                                                          'текст содержит цифру', prose=prose)
        tree = self.parse(kernel, {'assert': 'demo.text_has_digit'})
        self.assertIs(tree.check(self.text('a1')), True)
        self.assertIsNot(tree.check(self.text('ab')), True)

    async def test_chunk_tokens_sync_only_from_cache_async_always(self):
        kernel = self.make_kernel()
        tree = self.parse(kernel, {'assert': 'chunk.token_count_in_range', 'min': 1, 'max': 50})
        text = self.text('немного текста для оценки')
        with self.assertRaises(AsyncAssertionInSyncCheckError):
            tree.check(text)
        self.assertIs(await tree.check_async(text), True)
        self.assertIs(tree.check(text), True, 'после подсчёта токены в кеше чанка — синхронный ответ мгновенный')
        narrow = self.parse(kernel, {'assert': 'chunk.token_count_in_range', 'min': 0, 'max': 1})
        self.assertIsNot(narrow.check(text), True)

    async def test_uncounted_is_a_failure_with_reason(self):
        kernel = self.make_kernel()
        tree = self.parse(kernel, {'assert': 'chunk.token_count_in_range', 'min': 0, 'max': 10})
        lost = self.hot_chunk(kernel, b'x', type_hint='test/lost')
        result = await tree.check_async(lost)
        self.assertIsInstance(result, str)
        self.assertIn('test/lost', result)

    async def test_message_total(self):
        kernel = self.make_kernel()
        message = Message((self.text('один два'), self.text('три')), author=ServiceAuthor.STDIN)
        expected = CharClassTokenEstimator().estimate('один два') + CharClassTokenEstimator().estimate('три')
        exact = self.parse(kernel, {'assert': 'msg.total_token_count_in_range', 'min': expected, 'max': expected,
                                    'kind': 'text'})
        self.assertIs(await exact.check_async(message), True)
        self.assertIs(exact.check(message), True, 'все чанки в кеше — синхронно')

    async def test_string_tokens_sync_and_async(self):
        kernel = self.make_kernel()
        tree = self.parse(kernel, {'assert': 'str.token_count_in_range', 'min': 1, 'max': 20})
        self.assertIs(await tree.check_async('короткий текст'), True)
        self.assertIs(tree.check('короткий текст'), True,
                      'оценка строки — арифметика по символам: синхронно (вердикт архитектора 1.11г)')
        self.assertIsNot(self.parse(kernel, {'assert': 'str.token_count_in_range', 'min': 0, 'max': 1})
                         .check('много много много слов тут'), True)
        self.assertIsNot(await self.parse(kernel, {'assert': 'str.token_count_in_range', 'min': 0, 'max': 1})
                         .check_async('много много много слов тут'), True)
