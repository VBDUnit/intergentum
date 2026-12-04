# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Починка `fetch` по трассе `clove` (ТЗ 06.11): большая страница извлекается целиком (скачивание отдаёт её вложением,
не обрезает), сжатое при передаче распаковывает эффектор модуля архивов, кодировка сервера доезжает до извлекателя,
HTML распознаётся по байтам, ленты RSS / Atom — списком записей, страница без текста — плашкой.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import gzip

from kernel.rules import CheckContext
from tests._support.frames import as_module
from tests.stand.download._support import brotli_stored
from tests.stand.universal_access._support import BARE, AccessStandCase

NO_EXTRACTOR = 'universal_access.no_extractor'
MENU = '<nav class="menu">' + ''.join(f'<a href="/section{n}">Раздел номер {n}</a> ' for n in range(900)) + '</nav>'


def _page(article, menu=MENU, charset='utf-8'):
    head = f'<!DOCTYPE html><html><head><meta charset="{charset}"><title>Новости</title></head>' if charset else \
        '<!DOCTYPE html><html><head><title>Новости</title></head>'
    return (head + '<body>' + menu + '<article><h1>Главная новость</h1>'
            + ''.join(f'<p>Абзац {n}: {article} — подробности дня, сказанные длинно, чтобы статья была статьёй.</p>'
                      for n in range(12))
            + '</article></body></html>')


RSS = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><rss version="2.0"><channel>
<title>"Wien Kultur" - Google News</title><link>https://news.google.com/</link>
<item><title>Albertina zeigt Franz West - Der Standard</title>
<link>https://news.google.com/rss/articles/CBMiAAA?oc=5</link><pubDate>Thu, 06 Nov 2026 10:00:00 GMT</pubDate>
<description>&lt;a href="https://news.google.com/rss/articles/CBMiAAA"&gt;Albertina zeigt Franz West&lt;/a&gt;&amp;nbsp;&amp;nbsp;&lt;font color="#6f6f6f"&gt;Der Standard&lt;/font&gt;</description>
<source url="https://www.derstandard.at">Der Standard</source></item>
<item><title><![CDATA[Burgtheater & Staatsoper: neue Saison]]></title><link>https://example.test/b</link>
<description><![CDATA[<p>Die <b>neue</b> Saison beginnt.</p>]]></description></item>
</channel></rss>'''

ATOM = '''<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Blog</title>
<entry><title>First post</title><link rel="alternate" href="https://example.test/1"/>
<updated>2026-11-05T12:00:00Z</updated><summary type="html">&lt;p&gt;Hello &amp;amp; welcome&lt;/p&gt;</summary></entry>
</feed>'''

RDF = '''<?xml version="1.0"?><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><title>Old feed</title></channel>
<item><title>Item one</title><link>https://example.test/one</link><dc:date>2026-11-01</dc:date></item></rdf:RDF>'''


class BigPages(AccessStandCase):
    async def test_article_after_a_long_menu_is_extracted(self):
        page = _page('Венский музей открыл выставку')
        self.assertGreater(len(page.encode()), 50000, 'меню длиннее прежней обрезки в 16 КиБ')
        self.serve('https://example.test/news', data=page.encode(), type='text/html; charset=utf-8', piece=8192)
        answer = await self.fetch(self.agent(), 'https://example.test/news')
        self.assertIn('Абзац 11: Венский музей открыл выставку', answer.text)
        self.assertNotIn('<p>', answer.text)
        self.assertNotIn('given whole as the attachment', answer.text, 'вложение разобрано — плашки о нём нет')
        self.assertEqual(self.codes(NO_EXTRACTOR), [])
        self.assert_no_warnings(self.kernel)

    async def test_gzip_page_is_unpacked_by_the_download_module(self):
        page = _page('Сжатая новость')
        self.serve('https://example.test/gz', data=gzip.compress(page.encode()), type='text/html; charset=utf-8',
                   headers={'content-encoding': 'gzip'}, piece=4096)
        answer = await self.fetch(self.agent(), 'https://example.test/gz')
        self.assertIn('Абзац 11: Сжатая новость', answer.text)
        self.assertNotIn('�', answer.text, 'двоичные байты не показаны текстом')
        self.assert_no_warnings(self.kernel)

    async def test_gzip_bomb_is_stopped_by_the_download_ceiling(self):
        import zlib
        packer = zlib.compressobj(9, zlib.DEFLATED, 31)
        block = b'\0' * (1 << 20)
        bomb = b''.join(packer.compress(block) for _ in range(512)) + packer.flush()     # 512 МиБ нулей
        self.assertLess(len(bomb), 1 << 20)
        self.serve('https://example.test/bomb', data=bomb, type='text/html', headers={'content-encoding': 'gzip'},
                   piece=65536)
        answer = await self.fetch(self.agent(), 'https://example.test/bomb')
        self.assertLess(len(answer.text), 1 << 20, 'бомба не развернулась в ответ')
        # решения владельца 09.11: gzip снимает модуль скачивания потоком — бомба упирается в его потолок max_bytes
        self.assertIn('the content is cut', answer.text)
        self.assertFalse(self.notifications(self.kernel, 'errors.reported'), 'вина входа — не доклад оператору')
        self.assert_no_warnings(self.kernel)

    async def test_unrequested_zstd_page_cannot_be_unpacked_and_says_so(self):
        self.serve('https://example.test/zstd', data=b'\x28\xb5\x2f\xfd\x00zstd', type='text/html',
                   headers={'content-encoding': 'zstd'})
        answer = await self.fetch(self.agent(), 'https://example.test/zstd')
        self.assertIn('nothing to unpack it with', answer.text)
        self.assertNotIn('�', answer.text)

    async def test_brotli_page_is_unpacked_by_the_download_module(self):
        """Решение владельца 10.11 В6: `br` просит и снимает модуль скачивания (копия распаковщика либы microbrowsing)."""
        self.serve('https://example.test/br', data=brotli_stored(_page('Сжато brotli').encode()),
                   type='text/html; charset=utf-8', headers={'content-encoding': 'br'})
        answer = await self.fetch(self.agent(), 'https://example.test/br')
        self.assertIn('Абзац 11: Сжато brotli', answer.text)

    async def test_charset_only_in_the_header_reaches_the_extractor(self):
        page = _page('Кириллица в windows-1251', charset='')
        self.serve('https://example.test/cp', data=page.encode('cp1251'), type='text/html; charset=windows-1251',
                   piece=8192)
        answer = await self.fetch(self.agent(), 'https://example.test/cp')
        self.assertIn('Абзац 11: Кириллица в windows-1251', answer.text)

    async def test_long_plain_text_comes_as_text(self):
        text = 'строка обычного текста\n' * 2000
        self.serve('https://example.test/t.txt', data=text.encode('utf-8'), type='text/plain; charset=utf-8')
        answer = await self.fetch(self.agent(), 'https://example.test/t.txt', max_tokens_each='100000')
        self.assertGreater(answer.text.count('строка обычного текста'), 1500)


class LocalPages(AccessStandCase):
    async def test_local_html_file_becomes_markdown(self):
        self.write(_page('Локальный файл').encode(), 'saved', 'page.html')
        answer = await self.open(self.agent(), './saved/page.html')
        self.assertIn('Абзац 11: Локальный файл', answer.text)
        self.assertNotIn('<p>', answer.text)

    async def test_html_without_extension_is_recognized_by_bytes(self):
        self.write(('﻿<!-- saved -->\n' + _page('Без расширения', menu='')).encode(), 'saved', 'page')
        answer = await self.open(self.agent(), './saved/page')
        self.assertIn('Абзац 11: Без расширения', answer.text)
        self.assertNotIn('<p>', answer.text)

    async def test_page_without_text_says_so(self):
        page = '<!doctype html><html><head><script>window.App && App.start()</script></head><body>' \
               '<script>' + 'var a = 1;' * 3000 + '</script></body></html>'
        self.serve('https://example.test/js', data=page.encode(), type='text/html; charset=utf-8')
        answer = await self.fetch(self.agent(), 'https://example.test/js')
        self.assertIn('no text: nothing was extracted', answer.text)
        self.assertNotIn('given whole as the attachment', answer.text, 'вложение разобрано — плашки о нём нет')


class Redirects(AccessStandCase):
    """Адрес переадресации страницы (`html_to_md` 0.5.0, `Result.redirect_url`) — агенту плашкой."""

    async def test_meta_refresh_page_points_to_the_target(self):
        self.serve('https://example.test/r', type='text/html; charset=utf-8',
                   data=b'<html><head><meta http-equiv="refresh" content="0; url=/article/42"></head><body></body></html>')
        answer = await self.fetch(self.agent(), 'https://example.test/r')
        self.assertIn('the page redirects to https://example.test/article/42', answer.text)
        self.assertNotIn('no text: nothing was extracted', answer.text)
        self.assert_no_warnings(self.kernel)

    async def test_script_redirect_on_an_empty_page(self):
        self.serve('https://example.test/js', type='text/html; charset=utf-8',
                   data=b'<!doctype html><html><head><script>location.replace("https://news.example.org/a")</script>'
                        b'</head><body></body></html>')
        answer = await self.fetch(self.agent(), 'https://example.test/js')
        self.assertIn('the page redirects to https://news.example.org/a', answer.text)

    async def test_page_with_text_and_refresh_keeps_the_text(self):
        self.serve('https://example.test/t', type='text/html; charset=utf-8',
                   data=_page('Текст со ссылкой дальше', menu='').replace(
                       '<title>', '<meta http-equiv="refresh" content="30; url=https://example.test/next"><title>').encode())
        answer = await self.fetch(self.agent(), 'https://example.test/t')
        self.assertIn('Абзац 11: Текст со ссылкой дальше', answer.text)
        self.assertIn('the page redirects to https://example.test/next', answer.text)


class Feeds(AccessStandCase):
    async def test_google_news_rss_as_plain_xml(self):
        self.serve('https://example.test/rss', data=RSS.encode(), type='application/xml; charset=utf-8')
        answer = await self.fetch(self.agent(), 'https://example.test/rss')
        self.assertIn('# "Wien Kultur" - Google News', answer.text)
        self.assertIn('1. **Albertina zeigt Franz West - Der Standard** — Thu, 06 Nov 2026', answer.text)
        self.assertIn('Source: Der Standard (https://www.derstandard.at)', answer.text)
        self.assertIn('2. **Burgtheater & Staatsoper: neue Saison**', answer.text)
        self.assertIn('Die **neue** Saison beginnt.', answer.text)
        self.assertNotIn('&lt;', answer.text)
        self.assertEqual(self.codes(NO_EXTRACTOR), [])
        self.assert_no_warnings(self.kernel)

    async def test_atom_and_rss1(self):
        self.serve('https://example.test/atom', data=ATOM.encode(), type='application/atom+xml')
        self.serve('https://example.test/rdf', data=RDF.encode(), type='text/xml')
        answer = await self.fetch(self.agent(), 'https://example.test/atom; https://example.test/rdf')
        self.assertIn('1. **First post** — 2026-11-05T12:00:00Z', answer.text)
        self.assertIn('https://example.test/1', answer.text)
        self.assertIn('Hello & welcome', answer.text)
        self.assertIn('# Old feed', answer.text)
        self.assertIn('1. **Item one** — 2026-11-01', answer.text)

    async def test_entries_are_capped(self):
        items = ''.join(f'<item><title>T{n}</title></item>' for n in range(150))
        self.serve('https://example.test/many', data=f'<rss><channel><title>Many</title>{items}</channel></rss>'.encode(),
                   type='application/rss+xml')
        answer = await self.fetch(self.agent(), 'https://example.test/many')
        self.assertIn('100. **T99**', answer.text)
        self.assertNotIn('**T100**', answer.text)
        self.assertIn('(+50 more entries not shown)', answer.text)

    async def test_xml_that_is_not_a_feed_comes_as_text(self):
        self.serve('https://example.test/x', data=b'<config><a>1</a></config>', type='application/xml')
        answer = await self.fetch(self.agent(), 'https://example.test/x')
        self.assertIn('<config><a>1</a></config>', answer.text)
        self.assertEqual(self.codes(NO_EXTRACTOR), [])


class Recognition(AccessStandCase):
    def detect(self, data, extension='bin'):
        acts = self.kernel.activities
        with as_module('tester'):
            chunk = acts.kernel_create_binary_chunk_from_bytes_atomic(data, extension=extension)
        return self.kernel.multimodal.kernel_detect_content_type_or_ambiguity_non_atomic(chunk).content_type

    def test_pages_are_html_and_lookalikes_are_not(self):
        for data in (b'<!DOCTYPE html><p>', b'\xef\xbb\xbf  <!-- c -->\n<html lang="ru">', b'<HTML>',
                     '<!doctype html>'.encode('utf-16')):
            self.assertEqual(self.detect(data), 'text/html', data)
        for data in (b'<?xml version="1.0"?><rss/>', b'<svg xmlns="x"/>', b'hello <html> world', b'<htmlx>'):
            self.assertNotEqual(self.detect(data), 'text/html', data)

    def test_saved_files_support_an_omitted_html_tag_and_long_prologue(self):
        long_prologue = b'<!--' + b'A' * 2048 + b'--><!DOCTYPE html>'
        for data in (b'<head><meta charset="utf-8"></head>', b'<body><p>Saved page</p>', long_prologue):
            self.assertEqual(self.detect(data, 'html'), 'text/html')
            self.assertNotEqual(self.detect(data), 'text/html')
        for data in (b'<header>', b'<metadata>', b'<?xml version="1.0"?><rss/>', b'plain words'):
            self.assertNotEqual(self.detect(data, 'html'), 'text/html')

    def test_assertion_and_tokens(self):
        rules = self.kernel.rules
        acts = self.kernel.activities
        with as_module('tester'):
            page = acts.kernel_create_binary_chunk_from_bytes_atomic(b'<!doctype html><p>x', type_hint='text/html',
                                                                     extension='html')
            other = acts.kernel_create_binary_chunk_from_bytes_atomic(b'plain words', extension='txt')
            tree = rules.kernel_parse_assertion_tree_non_atomic({'assert': 'html.is_content'}, format='structure',
                                                                 strict=True)
            self.assertIs(tree.check(page, CheckContext(reason_depth=-1, language='en')), True)
            self.assertIn('is not a web page', str(tree.check(other, CheckContext(reason_depth=-1, language='en'))))
        self.assertEqual(self.kernel.multimodal.kernel_get_chunk_tokens_non_atomic(page), 40)


class WithoutArchives(AccessStandCase):
    COPIES = BARE + ('download', 'search')

    async def test_gzip_page_without_the_archives_module(self):
        self.serve('https://example.test/gz', data=gzip.compress(_page('Без архивов').encode()),
                   type='text/html; charset=utf-8', headers={'content-encoding': 'gzip'})
        answer = await self.fetch(self.agent(), 'https://example.test/gz')
        self.assertIn('Абзац 11: Без архивов', answer.text, 'gzip снял модуль скачивания — архивы не нужны')

    async def test_unrequested_encoding_without_the_archives_module(self):
        self.serve('https://example.test/zstd', data=b'\x28\xb5\x2f\xfd\x00zstd', type='text/html',
                   headers={'content-encoding': 'zstd'})
        answer = await self.fetch(self.agent(), 'https://example.test/zstd')
        self.assertIn('nothing to unpack it with', answer.text)


class Language(AccessStandCase):
    """Решения владельца 09.11: агент просит язык страницы аргументом `language` — он уходит `download_inline`."""

    async def test_language_reaches_the_download(self):
        self.serve('https://example.test/l', data=_page('Язык').encode(), type='text/html; charset=utf-8')
        await self.fetch(self.agent(), 'https://example.test/l', language='en')
        await self.fetch(self.agent(), 'https://example.test/l')
        sent = [headers.get('Accept-Language') for method, url, headers in self.net.LOG
                if method == 'GET' and url == 'https://example.test/l']
        self.assertEqual(sent[0], 'en-US,en;q=0.9')
        self.assertEqual(len(sent), 2)
        self.assert_no_warnings(self.kernel)
