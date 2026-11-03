# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Путь запроса `search_web` (арх search §8, справблок §3; ТЗ §1.5): потолки числа пунктов и миниатюр, срок
провайдера секундомером, падение и отказ провайдера — оповещение и исключение (не пустой список), выдача не по форме,
сверка типов чанков с `accepts`, проверки запроса.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.entities.chunks import TextChunk
from tests._support.waiting import within
from tests.stand.search._support import SearchStandCase

ALLOWED = ('search.provider_invalid', 'search.provider_error')


class RunnerStand(SearchStandCase):
    async def test_max_results_and_cap(self):
        items = await self.search({'chunks': (TextChunk('many'),), 'params': {'max_results': 5}}, 'wiki_one: wiki')
        self.assertEqual(len(items), 5)
        items = await self.search('many', 'wiki_one: wiki')
        self.assertEqual(len(items), 50)                              # `[search].max_results_cap`
        self.state.SETTINGS.search.max_results_cap = 7
        items = await self.search({'chunks': (TextChunk('many'),), 'params': {'max_results': 20}}, 'wiki_one: wiki')
        self.assertEqual(len(items), 7)

    async def test_items_keep_provider_fields(self):
        items = await self.search('cats', 'wiki_one: wiki')
        self.assertEqual(self.title(items[0]), 'cats page 1')
        self.assertEqual(self.annotation(items[0]), 'about cats, part 1')
        self.assertEqual(items[0]['extra'], {'origin': 'wiki'})

    async def test_previews_over_limit_are_replaced_with_a_note(self):
        self.state.SETTINGS.limits.preview_max_bytes = 1024
        items = await self.search('thumbs', 'wiki_one: wiki')
        notes = [chunk.text for chunk in items[0]['chunks'][2:]]
        self.assertEqual(notes, ['[the preview exceeded the limit of 1024 bytes]'])
        self.state.SETTINGS.limits.preview_max_bytes = 4096
        items = await self.search('thumbs', 'wiki_one: wiki')
        self.assertEqual(len([c for c in items[0]['chunks'] if not hasattr(c, 'text')]), 1)            # в потолке — миниатюра остаётся

    async def test_slow_provider_times_out(self):
        self.state.SETTINGS.search.provider_timeout_s = 1
        with self.assertRaises(RuntimeError) as caught:
            await within(self.search('anything', 'slow'))
        self.assertEqual(caught.exception.key, 'provider_timeout')
        self.assertEqual(caught.exception.values['seconds'], 1)
        errors = self.notifications(self.kernel, code='search.provider_error')
        self.assertEqual([n.payload['provider'] for n in errors], ['slow'])
        items = await self.search('after', 'wiki_one: wiki')          # задача вызывающего жива и не отменена
        self.assertEqual(len(items), 3)

    async def test_world_refusal_is_reported_and_raised(self):
        with self.assertRaises(RuntimeError) as caught:
            await self.search('x', 'failing')
        self.assertEqual(caught.exception.key, 'provider_failed')
        self.assertIn('ConnectionRefusedError', caught.exception.values['reason'])
        errors = self.notifications(self.kernel, code='search.provider_error')
        self.assertEqual(len(errors), 1)
        # Текст чужого исключения может нести адрес со строкой запроса — оператору только класс (Redaction §14а).
        self.assertEqual(errors[0].payload, {'provider': 'failing', 'reason': 'ConnectionRefusedError'})

    async def test_provider_refusal_reason_reaches_the_caller(self):
        with self.assertRaises(RuntimeError) as caught:
            await self.search('x', 'refusing')
        self.assertEqual(caught.exception.values['reason'], 'daily quota is over')

    async def test_malformed_answer_is_a_failure(self):
        with self.assertRaises(RuntimeError) as caught:
            await self.search('x', 'badanswer')
        self.assertEqual(caught.exception.key, 'provider_bad_answer')

    async def test_accepts_without_route_refuses_with_the_list(self):
        with self.assertRaises(ValueError) as caught:
            await self.search('a text query', 'pictures')
        self.assertEqual(caught.exception.key, 'not_accepted')
        self.assertEqual(caught.exception.values['kinds'], 'text/plain')
        self.assertEqual(caught.exception.values['accepts'], 'image/png')
        self.assert_no_warnings(self.kernel, allowed=ALLOWED)

    async def test_query_checks(self):
        self.state.SETTINGS.limits.query_max_chars = 16
        with self.assertRaises(ValueError) as caught:
            await self.search('x' * 17, 'wiki_one: wiki')
        self.assertEqual(caught.exception.key, 'query_too_long')
        with self.assertRaises(ValueError) as caught:
            await self.search('   ', 'wiki_one: wiki')
        self.assertEqual(caught.exception.key, 'empty_query')
        with self.assertRaises(ValueError) as caught:
            await self.search({'chunks': (TextChunk('x'),), 'params': {'max_results': 0}}, 'wiki_one: wiki')
        self.assertEqual(caught.exception.key, 'bad_param')
        with self.assertRaises(ValueError) as caught:
            await self.search({'text': 'x'}, 'wiki_one: wiki')
        self.assertEqual(caught.exception.key, 'bad_query')
        with self.assertRaises(ValueError):
            await self.search(42, 'wiki_one: wiki')

    async def test_public_function_returns_plain_values(self):
        """Решение владельца 03.11: между модулями — простые значения; выдача — список словарей, чанки — живые."""
        items = await self.search('cats', 'wiki_one: wiki')
        self.assertIsInstance(items, list)
        self.assertEqual(set(items[0]), {'url', 'chunks', 'rank', 'extra'})
        self.assertEqual(items[0]['url'], 'https://wiki-one.local/1')
        self.assertEqual(items[0]['rank'], 1)
        self.assertTrue(all(isinstance(chunk, TextChunk) for chunk in items[0]['chunks']))
