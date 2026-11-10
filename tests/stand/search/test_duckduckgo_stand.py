# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Провайдер DuckDuckGo на записанных страницах выдачи (ТЗ §1.4, §4): разбор пунктов, раскрытие переадресаторов
`/l/?uddg=`, реклама мимо, пустая выдача — пустой список, заглушка «вы робот» и неузнанная страница — отказ с
причиной, переадресации HTTP — сами и не больше потолка, соединение «как Chrome» с заголовками браузера (решение
владельца 10.11) и обычное с User-Agent из настроек, сжатая выдача распаковывается, отказ без транспорта.

Живая сеть к DuckDuckGo из среды разработки закрыта прокси; страницы `data/` собраны вручную по структуре настоящей
HTML-выдачи (блоки `result`, `result__a`, `result__snippet`, `result__url`, реклама `result--ad`).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os

from tests._support.frames import as_module
from tests.stand.search._support import DATA, ENDPOINT, SearchStandCase


class DuckDuckGoStand(SearchStandCase):
    async def test_results_page_is_parsed(self):
        self.page('ddg_results.html')
        items = await self.search('python asyncio tutorial')
        self.assertEqual([item['url'] for item in items], [
            'https://docs.python.org/3/library/asyncio.html',
            'https://realpython.com/async-io-python/?utm=x&y=1',
            'https://ru.wikipedia.org/wiki/%D0%90%D1%81%D0%B8%D0%BD%D1%85%D1%80%D0%BE%D0%BD%D0%BD%D0%BE%D1%81%D1%82%D1%8C',
            'https://superfastpython.com/python-asyncio/',
        ])
        first = items[0]
        self.assertEqual(self.title(first), 'asyncio — Asynchronous I/O — Python 3.13 documentation')
        self.assertTrue(self.annotation(first).startswith('asyncio is a library to write concurrent code'))
        self.assertEqual([item['rank'] for item in items], [1, 2, 3, 4])
        self.assertIn("Python's approach to async IO & concurrency", self.annotation(items[1]))   # сущности HTML раскрыты
        self.assertEqual(self.title(items[2]), 'Асинхронность — Википедия')
        self.assertEqual(self.annotation(items[3]), '')                   # пункт без аннотации — только заголовок
        self.assert_no_warnings(self.kernel, allowed=('search.provider_invalid',))

    async def test_ads_and_duplicates_are_skipped(self):
        self.page('ddg_results.html')
        urls = [item['url'] for item in await self.search('python asyncio tutorial')]
        self.assertFalse(any('y.js' in url or 'example-ads' in url for url in urls))
        self.assertEqual(len(urls), len(set(urls)))

    async def test_request_shape(self):
        """GET на адрес из настроек; запрос — форма UTF-8; регион по языку и безопасный поиск — параметрами;
        соединение «как Chrome»: заголовки перехода Chrome в его порядке, места «кто я» пустые (их ставит net), язык —
        по запросу."""
        self.page('ddg_empty.html')
        await self.search({'chunks': (self.text_chunk('кот & мышь'),), 'params': {'lang': 'ru', 'safe': 'strict'}})
        method, url, headers = self.web.REQUESTS[-1]
        self.assertEqual(method, 'GET')
        self.assertEqual(url, ENDPOINT + '?q=%D0%BA%D0%BE%D1%82+%26+%D0%BC%D1%8B%D1%88%D1%8C&kl=ru-ru&kp=1')
        self.assertEqual(self.web.WIRES[-1], 'chrome')
        self.assertEqual(list(headers), ['sec-ch-ua', 'sec-ch-ua-mobile', 'sec-ch-ua-platform',
                                         'Upgrade-Insecure-Requests', 'User-Agent', 'Accept', 'Sec-Fetch-Site',
                                         'Sec-Fetch-Mode', 'Sec-Fetch-User', 'Sec-Fetch-Dest', 'Accept-Encoding',
                                         'Accept-Language'])
        self.assertEqual(headers['User-Agent'], '', 'место «кто я»: значение ставит net')
        self.assertEqual(headers['Accept-Language'], 'ru,en-US;q=0.9,en;q=0.8')
        self.assertEqual(headers['Accept-Encoding'], 'gzip, deflate')
        await self.search({'chunks': (self.text_chunk('q'),), 'params': {'lang': 'de-ch'}})
        self.assertTrue(self.web.REQUESTS[-1][1].endswith('?q=q&kl=de-ch'))
        self.assertEqual(self.web.REQUESTS[-1][2]['Accept-Language'], 'de-ch,de;q=0.9,en-US;q=0.8,en;q=0.7')
        await self.search({'chunks': (self.text_chunk('q'),), 'params': {'lang': 'xx'}})
        self.assertTrue(self.web.REQUESTS[-1][1].endswith('?q=q'))        # языка нет в таблице — без региона

    async def test_plain_wire_names_the_program(self):
        """`[providers.duckduckgo].wire = stdlib` — прежний путь: обычное соединение, User-Agent из `[http].user_agent`,
        тело без сжатия."""
        self.page('ddg_empty.html')
        self.state.SETTINGS.providers['duckduckgo']['wire'] = 'stdlib'
        await self.search('q')
        _method, _url, headers = self.web.REQUESTS[-1]
        self.assertEqual(self.web.WIRES[-1], 'stdlib')
        self.assertEqual(headers, {'User-Agent': self.state.SETTINGS.http.user_agent, 'Accept': 'text/html',
                                   'Accept-Encoding': 'identity'})

    async def test_compressed_results_are_unpacked(self):
        import gzip
        import zlib
        with open(os.path.join(DATA, 'ddg_results.html'), 'rb') as f:
            page = f.read()
        for name, packed in (('gzip', gzip.compress(page)), ('deflate', zlib.compress(page))):
            with self.subTest(encoding=name):
                self.web.page(ENDPOINT, packed, 200, {'content-type': 'text/html; charset=utf-8',
                                                      'content-encoding': name})
                items = await self.search('python asyncio tutorial')
                self.assertEqual(len(items), 4)
        self.web.page(ENDPOINT, b'\x1f\x8b broken', 200, {'content-type': 'text/html', 'content-encoding': 'gzip'})
        with self.assertRaises(RuntimeError) as caught:
            await self.search('python')
        self.assertIn('does not unpack', caught.exception.values['reason'])

    async def test_empty_results_are_an_empty_list(self):
        self.page('ddg_empty.html')
        self.assertEqual(await self.search('qwzxjvbnmkl plorptvsk'), [])
        self.assert_no_warnings(self.kernel, allowed=('search.provider_invalid',))

    async def test_bot_page_is_a_refusal_not_empty(self):
        self.page('ddg_bot.html')
        with self.assertRaises(RuntimeError) as caught:
            await self.search('python')
        self.assertEqual(caught.exception.key, 'provider_failed')
        self.assertIn('bot check', caught.exception.values['reason'])
        errors = self.notifications(self.kernel, code='search.provider_error')
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].payload['provider'], 'duckduckgo')
        self.assertNotIn('python', str(errors[0].payload))            # текст запроса в оповещения не идёт (§14а)

    async def test_bot_status_is_a_refusal(self):
        self.page('ddg_empty.html', status=202)
        with self.assertRaises(RuntimeError) as caught:
            await self.search('python')
        self.assertIn('bot check', caught.exception.values['reason'])

    async def test_unrecognized_page_is_a_refusal(self):
        self.page('ddg_unknown.html')
        with self.assertRaises(RuntimeError) as caught:
            await self.search('python')
        self.assertIn('not recognized', caught.exception.values['reason'])

    async def test_server_error_is_a_refusal(self):
        self.page('ddg_unknown.html', status=500)
        with self.assertRaises(RuntimeError) as caught:
            await self.search('python')
        self.assertIn('HTTP 500', caught.exception.values['reason'])

    async def test_redirects_are_followed(self):
        self.web.page(ENDPOINT, b'', 302, {'location': '/lite/'})
        self.page('ddg_results.html', url='https://html.duckduckgo.com/lite/')
        items = await self.search('python asyncio tutorial')
        self.assertEqual(len(items), 4)
        self.assertEqual([url for _m, url, _h in self.web.REQUESTS],
                         [ENDPOINT + '?q=python+asyncio+tutorial', 'https://html.duckduckgo.com/lite/'])

    async def test_redirect_limit(self):
        self.state.SETTINGS.http.max_redirects = 2
        self.web.page(ENDPOINT, b'', 301, {'location': ENDPOINT})
        with self.assertRaises(RuntimeError) as caught:
            await self.search('loop')
        self.assertIn('more than 2 redirects', caught.exception.values['reason'])
        self.assertEqual(len(self.web.REQUESTS), 3)                   # первый запрос + две переадресации

    async def test_redirect_outside_http_is_refused(self):
        self.web.page(ENDPOINT, b'', 307, {'location': 'ftp://example.com/'})
        with self.assertRaises(RuntimeError) as caught:
            await self.search('ftp')
        self.assertIn('outside http(s)', caught.exception.values['reason'])

    async def test_attachments_are_refused_by_accepts(self):
        """DuckDuckGo принимает только текст: бинарный чанк в запросе — отказ с перечнем принимаемого, до провайдера."""
        picture = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'\x00\x01binary', extension='bin')
        with self.assertRaises(ValueError) as caught:
            await self.search({'chunks': (self.text_chunk('what is it'), picture)})
        self.assertEqual(caught.exception.key, 'not_accepted')
        self.assertEqual(caught.exception.values['accepts'], 'text/plain')
        self.assertEqual(self.web.REQUESTS, [])

    async def test_without_transport_act_the_provider_fails_honestly(self):
        with as_module('net'):
            self.kernel.acts.kernel_delete_act_atomic('net.http_client.request')
        with self.assertRaises(RuntimeError) as caught:
            await self.search('python')
        self.assertIn('ActNotRegisteredError', caught.exception.values['reason'])

    @staticmethod
    def text_chunk(text):
        from kernel.entities.chunks import TextChunk
        return TextChunk(text)
