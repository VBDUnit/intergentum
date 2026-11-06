# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Извлекатель лент новостей RSS / Atom (ТЗ починки `fetch` 06.11; решение владельца 06.11): лента → markdown списком
записей. Имена — по конвенции извлекателей (`converter_<тип>_extract`, v26.139): свои типы лент (`application/rss+xml`,
`application/atom+xml`, `application/rdf+xml` — RSS 1.0) и простой XML (`application/xml`, `text/xml`): Google News и
многие сайты отдают ленту как просто XML. Немаршрутизируемые — их зовёт по имени `open`/`fetch`.

Лента ли это — по корневому элементу: `rss` (RSS 0.9x/2.0), `feed` (Atom), `rdf:RDF` (RSS 1.0). Лента → один чанк
`text/markdown`: заголовок ленты, затем записи — заголовок, дата, ссылка, источник (`<source url>`: у Google News это
сайт статьи, а ссылка записи — переадресация), описание без HTML (либа модуля `html_to_md`). Записей — не больше
`max_entries`, описание — не длиннее `max_description_chars`. Не лента (любой другой XML) → тот же текст `text/plain`:
его агент читает сам.

Разбор терпимый, на `html.parser` из stdlib (так же разбирает `html_to_md`): ленты бывают кривыми (голые `&`, CDATA,
незакрытые элементы). DTD и внешние сущности не раскрываются — разбор их не знает, в сеть не ходит. Кодировка байтов —
`charset` сервера (параметр `encoding`, заголовок `Content-Type` целиком), иначе объявление `<?xml encoding=…?>`, иначе
BOM, иначе UTF-8 с заменой битого.

Исполнение — только в пуле воркеров: чужая лента — недоверенный вход."""
import codecs
import email.message
import html.parser
import re

from kernel.entities.chunks import TextChunk
from kernel.multimodal import EXECUTION_POOL_ONLY, AsyncSingleShotSession, Converter, Field

FEED_HINTS = ('application/rss+xml', 'application/atom+xml', 'application/rdf+xml', 'application/xml', 'text/xml')
MARKDOWN = 'text/markdown'
PLAIN = 'text/plain'
#: Предел времени в худшем случае: лента на десятки мегабайт чистым Python.
EXTRACT_DURATION = 60.0
ROOTS = ('rss', 'feed', 'rdf:rdf')
ENTRIES = ('item', 'entry')
#: Поля записи: имя тега (как его отдаёт `html.parser` — в нижнем регистре, с префиксом) → поле.
FIELDS = {'title': 'title', 'link': 'link', 'pubdate': 'date', 'dc:date': 'date', 'published': 'date',
          'updated': 'date', 'description': 'description', 'summary': 'description', 'content': 'content',
          'content:encoded': 'content', 'source': 'source'}
#: Объявление XML в начале: `<?xml version="1.0" encoding="windows-1251"?>` (статичный шаблон кода).
_DECLARED = re.compile(rb'<\?xml[^>]*encoding\s*=\s*["\']([A-Za-z0-9._\-]+)["\']')
_SPACES = re.compile(r'\s+')
_CDATA = re.compile(r'<!\[CDATA\[(.*?)\]\]>', re.DOTALL)
_BOMS = ((codecs.BOM_UTF8, 'utf-8'), (codecs.BOM_UTF16_LE, 'utf-16'), (codecs.BOM_UTF16_BE, 'utf-16'))


def _codec(name):
    try:
        return codecs.lookup(name).name if name else None
    except LookupError:
        return None


def _decode(data, server_type):
    """Байты ленты → текст: кодировка сервера, объявление XML, BOM, UTF-8."""
    if server_type:
        message = email.message.Message()
        message['content-type'] = server_type
        codec = _codec(message.get_content_charset())
        if codec:
            return data.decode(codec, errors='replace')
    for bom, codec in _BOMS:
        if data.startswith(bom):
            return data.decode(codec, errors='replace').lstrip('﻿')
    found = _DECLARED.search(data[:512])
    codec = _codec(found.group(1).decode('ascii')) if found else None
    return data.decode(codec or 'utf-8', errors='replace')


class _FeedParser(html.parser.HTMLParser):
    """Терпимый разбор ленты: корень, заголовок ленты, записи с полями."""

    def __init__(self, max_entries):
        super().__init__(convert_charrefs=True)
        self.max_entries = max_entries
        self.root = None
        self.title = []
        self.entries = []
        self.skipped = 0
        self.entry = None
        self.field = None
        self.depth = 0
        self.field_depth = None

    # CDATA (`<![CDATA[ … ]]>`) парсер HTML отдаёт объявлением — внутри текст как есть.
    def unknown_decl(self, data):
        if data.startswith('CDATA['):
            self._text(data[len('CDATA['):])

    def handle_starttag(self, tag, attrs):
        self.depth += 1
        if self.root is None:
            self.root = tag
            return
        attributes = dict(attrs)
        if tag in ENTRIES:
            if len(self.entries) >= self.max_entries:
                self.skipped += 1
                self.entry = None
            else:
                self.entry = {'title': [], 'link': '', 'date': [], 'description': [], 'content': [], 'source': [],
                              'source_url': ''}
                self.entries.append(self.entry)
            self.field = None
            return
        if self.field is not None:
            return                                   # вложенная разметка внутри поля — текст поля
        if self.entry is not None and tag in FIELDS:
            name = FIELDS[tag]
            if name == 'link' and attributes.get('href'):
                if not self.entry['link'] and attributes.get('rel', 'alternate') == 'alternate':
                    self.entry['link'] = attributes['href'].strip()
                return
            if name == 'source':
                self.entry['source_url'] = (attributes.get('url') or attributes.get('href') or '').strip()
            self.field, self.field_depth = name, self.depth
        elif self.entry is None and not self.entries and tag == 'title' and not self.title:
            self.field, self.field_depth = 'feed_title', self.depth

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.field is not None and self.depth == self.field_depth:
            self.field = self.field_depth = None
        elif tag in ENTRIES:
            self.entry, self.field = None, None
        self.depth = max(0, self.depth - 1)

    def handle_data(self, data):
        self._text(data)

    def _text(self, data):
        if self.field == 'feed_title':
            self.title.append(data)
        elif self.field is not None and self.entry is not None:
            if self.field == 'link':
                self.entry['link'] += data.strip()
            else:
                self.entry[self.field].append(data)


class _TextOnly(html.parser.HTMLParser):
    """Текст фрагмента HTML без разметки — запасной путь, когда либа сочла короткий фрагмент пустым."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def _uncdata(text):
    """Обёртки CDATA, которые парсер оставил текстом (в `<title>` разметка не разбирается — RCDATA)."""
    return _CDATA.sub(lambda found: found.group(1), text)


def _plain(text):
    return _SPACES.sub(' ', _uncdata(text)).strip()


def _description(parts, limit):
    """Описание записи → текст без HTML (у лент описание — экранированный HTML), не длиннее `limit` символов."""
    from modules.universal_access.lib import html_to_md
    raw = _uncdata(''.join(parts)).strip()
    if not raw:
        return ''
    if '<' in raw:
        options = html_to_md.ExtractOptions(images_mode='drop', extract_main=False, include_title=False)
        markdown = html_to_md.extract(raw, options=options).markdown
        if not markdown.strip():
            stripper = _TextOnly()
            stripper.feed(raw)
            stripper.close()
            markdown = ''.join(stripper.parts)
        raw = markdown
    text = _plain(raw)
    return text if len(text) <= limit else text[:limit].rstrip() + '…'


def _markdown(parser, limit):
    lines = [f'# {_plain("".join(parser.title)) or "Feed"}', '']
    for number, entry in enumerate(parser.entries, 1):
        title = _plain(''.join(entry['title'])) or '(untitled)'
        date = _plain(''.join(entry['date']))
        lines.append(f'{number}. **{title}**' + (f' — {date}' if date else ''))
        if entry['link']:
            lines.append(f'   {entry["link"]}')
        source = _plain(''.join(entry['source']))
        if source or entry['source_url']:
            lines.append('   Source: ' + ' '.join(part for part in (source, f'({entry["source_url"]})'
                                                                    if entry['source_url'] else '') if part))
        description = _description(entry['description'] or entry['content'], limit)
        if description:
            lines.append(f'   {description}')
        lines.append('')
    if parser.skipped:
        lines.append(f'(+{parser.skipped} more entries not shown)')
    return '\n'.join(lines).rstrip() + '\n'


class FeedExtractSession(AsyncSingleShotSession):
    """Лента → markdown записей; не лента → тот же текст простым текстом."""

    async def process(self, input, parameters):
        if isinstance(input, TextChunk):
            text = input.text
        else:
            text = _decode(bytes(await input.read_all_async()), parameters['encoding'])
        parser = _FeedParser(max(1, int(parameters['max_entries'])))
        parser.feed(text)
        parser.close()
        if parser.root not in ROOTS:
            return [TextChunk(text, type_hint=PLAIN)]
        return [TextChunk(_markdown(parser, max(16, int(parameters['max_description_chars']))), type_hint=MARKDOWN)]


def effectors(normalize, max_entries, max_description_chars):
    """Паспорта: по извлекателю на тип ленты и простой XML; параметры — по конвенции извлекателей и свои потолки."""
    parameters = (Field('with_images', 'bool', default=False), Field('max_images', 'int', default=0),
                  Field('encoding', 'str', default=''), Field('max_entries', 'int', default=int(max_entries)),
                  Field('max_description_chars', 'int', default=int(max_description_chars)))
    return [Converter(name=f'converter_{normalize(hint)}_extract', session=FeedExtractSession,
                      pairs=((hint, MARKDOWN), (hint, PLAIN)), parameters=parameters, lossy=True, routable=False,
                      execution=EXECUTION_POOL_ONLY, cost=100, max_duration=EXTRACT_DURATION)
            for hint in FEED_HINTS]
