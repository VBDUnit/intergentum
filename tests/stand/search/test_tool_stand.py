# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `web_search` (арх search §7; ТЗ §1.5): ответ — одно сообщение (на пункт «номер. заголовок ⏎ адрес ⏎
аннотация», бинарные чанки пункта), меты `import=web_search` и `source` = текст запроса; отказы — текстом ответа.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from tests.stand.search._support import SearchStandCase

ALLOWED = ('search.provider_invalid', 'search.provider_error')


class ToolStand(SearchStandCase):
    async def test_answer_lists_items(self):
        self.page('ddg_results.html')
        message = await self.call(query='python asyncio tutorial', max_results='2')
        text = self.text_of(message)
        self.assertTrue(text.startswith('1. asyncio — Asynchronous I/O — Python 3.13 documentation\n'
                                        'https://docs.python.org/3/library/asyncio.html\nasyncio is a library'), text)
        self.assertIn('2. Async IO in Python', text)
        self.assertNotIn('3. ', text)
        self.assertEqual(self.meta_of(message, 'import'), 'web_search')
        self.assertEqual(self.meta_of(message, 'source'), 'python asyncio tutorial')
        self.assert_no_warnings(self.kernel, allowed=ALLOWED)

    async def test_thumbnails_follow_their_item(self):
        message = await self.call(query='thumbs', provider='wiki_one: wiki')
        kinds = ['text' if hasattr(chunk, 'text') else 'binary' for chunk in message.chunks]
        self.assertEqual(kinds, ['text', 'binary', 'text', 'binary', 'text', 'binary'])

    async def test_nothing_found(self):
        self.page('ddg_empty.html')
        message = await self.call(query='qwzxjvbnmkl')
        self.assertEqual(self.text_of(message), 'Nothing found for «qwzxjvbnmkl» (provider duckduckgo).')
        self.assertEqual(self.meta_of(message, 'source'), 'qwzxjvbnmkl')

    async def test_refusals_are_text(self):
        self.assertIn('max_results must be a whole number', self.text_of(await self.call(query='q', max_results='lots')))
        self.assertIn('fetch_previews must be true or false',
                      self.text_of(await self.call(query='q', fetch_previews='maybe')))
        self.assertIn('there is no search provider «altavista»',
                      self.text_of(await self.call(query='q', provider='altavista')))
        self.page('ddg_bot.html')
        self.assertIn('the provider «duckduckgo» failed: DuckDuckGo answered with a bot check page',
                      self.text_of(await self.call(query='q')))

    async def test_binary_attachment_is_refused_for_text_provider(self):
        picture = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'\x00\x01binary', extension='bin')
        text = self.text_of(await self.call(query='what is it', attachments=(picture,)))
        self.assertIn('does not accept this', text)
        self.assertIn('it accepts: text/plain', text)
        self.assertEqual(self.web.REQUESTS, [])

    async def test_previews_flag_reaches_the_provider(self):
        self.page('ddg_results.html')
        await self.call(query='python asyncio tutorial', fetch_previews='true', lang='en')
        self.assertTrue(self.web.REQUESTS[-1][1].endswith('&kl=us-en'))
