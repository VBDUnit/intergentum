# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `web_search` (арх search §7; ТЗ §1.5) — обёртка публичной функции: вся логика поиска в `runner`.

Аргументы: `query` (текст запроса), `attachments` (вид `chunks` — вложения запроса резолвит распознаватель; решение
владельца 03.11), `max_results`, `provider` (умолчание — `[search].default_provider`), `fetch_previews`, `lang`.
Ответ — одно сообщение: на пункт текстовый чанк «номер. заголовок ⏎ адрес ⏎ аннотация» и бинарные
чанки пункта (миниатюры). Отказы по вине вызвавшего и отказы провайдера — текстом ответа, не исключением (навык tools
§8 п.5): провайдер, не справившийся с поиском, — ответ внешнего мира, а не поломка тела.

Меты (арх §7, §15; реестр 120): вызов — `export=web_search` (распознаватель ставит по `auto_export_mark`), ответ —
`import=web_search` и `source` = текст запроса (тип источника — в import/export, сам запрос — в source; адресов
в import/export нет — канал утечки через код проверки аргументов). Сжатие большого ответа — пометкой
`compress.result_prompt` по шаблону канона §7. Внешнее взаимодействие — да: провайдер зовёт акты. Снапшот-контракт —
РЕСТАРТ (`snapshot.py`): поиск без побочных эффектов, повтор безопасен."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.tools import ToolArgument
from modules.search import runner, texts
from modules.search.types import (PARAM_FETCH_PREVIEWS, PARAM_LANG, PARAM_MAX_RESULTS, SearchError, SearchQuery)

NAME = 'web_search'
#: Метка потока: тип источника — «поиск в сети» (реестр 120, `import`/`export`; категория актов 041 `web_search`).
MARK = 'web_search'
IMPORT_KEY = 'import'
SOURCE_KEY = 'source'
GROUP = 'web'
#: Шаблон сжатия — канон арх search §7 [v26.53-fd] дословно.
COMPRESS_PROMPT = ('Результаты поиска по запросу: {{query}}. Оставь пункты, релевантные запросу, с адресами; '
                   'остальное убери')
META = (('auto_export_mark', (MARK,)), ('auto_import_mark', (MARK,)), ('compress.result_prompt', COMPRESS_PROMPT))
#: Таймаут жизни — `APPENDIX_tool_timeouts.md` (`web_search` — 600 с: внешние источники).
DEFAULT_TIMEOUT = 600
_TRUE = ('true', 'yes', '1')
_FALSE = ('false', 'no', '0', '')

DESCRIPTION = {
    'ru': 'Поиск в интернете: запрос → список найденных страниц (заголовок, адрес, аннотация). Пользуйся, когда нужно '
          'найти, ГДЕ лежит ответ: свежие сведения, документацию, источники, адреса страниц. Вернёт пронумерованный '
          'список пунктов; содержимое страниц не скачивает — для этого открой найденный адрес. Пустой список — по '
          'запросу ничего нет; отказ провайдера (проверка «вы робот», сбой сети) придёт текстом с причиной. Не '
          'пользуйся для того, что уже есть в беседе или в файлах.',
    'en': 'Web search: a query → a list of found pages (title, address, annotation). Use it when you need to find '
          'WHERE the answer is: fresh facts, documentation, sources, page addresses. Returns a numbered list of '
          'items; it does not download page contents — open a found address for that. An empty list means nothing '
          'was found; a provider failure (a «are you a robot» check, a network error) comes as text with the reason. '
          'Do not use it for what is already in the conversation or in files.',
}


def arguments(settings):
    return (
        ToolArgument('query', 'text', {'ru': 'текст поискового запроса', 'en': 'the search query text'}),
        ToolArgument('attachments', 'chunks', {
            'ru': 'вложения запроса (видимые имена чанков беседы, по одному на строку) — например, картинка для '
                  'поиска по картинке; принимает ли их провайдер, решает провайдер (DuckDuckGo — только текст)',
            'en': 'query attachments (full binary IDs from attachment id= lines, one per line) — e.g. a picture for a '
                  'search by picture; whether the provider accepts them is up to the provider (DuckDuckGo — text '
                  'only)'}, optional=True),
        ToolArgument('max_results', 'text', {
            'ru': 'сколько пунктов вернуть, целое ≥ 1 (не больше потолка модуля)',
            'en': 'how many items to return, a whole number ≥ 1 (no more than the module cap)'}, optional=True),
        ToolArgument('provider', 'text', {
            'ru': 'имя провайдера поиска; при совпадении имён — «модуль: имя»',
            'en': 'search provider name; when names coincide — «module: name»'},
            optional=True, default=settings.search.default_provider),
        ToolArgument('fetch_previews', 'text', {
            'ru': 'true — тянуть миниатюры (если провайдер умеет); по умолчанию false',
            'en': 'true — fetch thumbnails (if the provider can); false by default'}, optional=True),
        ToolArgument('lang', 'text', {
            'ru': 'язык или регион поиска: «ru», «en», «de-de»…',
            'en': 'search language or region: «ru», «en», «de-de»…'}, optional=True),
    )


def descriptor(settings):
    return dict(name=NAME, description=DESCRIPTION, arguments=arguments(settings), group=GROUP, external=True,
                meta=META, required=False, default_timeout=DEFAULT_TIMEOUT)


class _Refusal(Exception):
    """Отказ по вине вызвавшего — текстом ответа."""


def _number(value):
    text = (value or '').strip()
    try:
        number = int(text)
    except ValueError:
        raise _Refusal(texts.text('bad_number', value=value)) from None
    if number < 1:
        raise _Refusal(texts.text('bad_number', value=value))
    return number


def _flag(name, value):
    text = (value or '').strip().casefold()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise _Refusal(texts.text('bad_flag', name=name, value=value))


def _query(query, attachments, max_results, fetch_previews, lang):
    params = {}
    if max_results is not None and max_results.strip():
        params[PARAM_MAX_RESULTS] = _number(max_results)
    if fetch_previews is not None:
        params[PARAM_FETCH_PREVIEWS] = _flag('fetch_previews', fetch_previews)
    if lang is not None and lang.strip():
        params[PARAM_LANG] = lang.strip()
    chunks = ((TextChunk(query),) if query and query.strip() else ()) + tuple(attachments or ())
    return SearchQuery(chunks, params)


def _answer(query, chunks):
    message = Message(tuple(TextChunk(part) if isinstance(part, str) else part for part in chunks))
    message.meta.set(AREA_GLOBAL, IMPORT_KEY, MARK)
    message.meta.set(AREA_GLOBAL, SOURCE_KEY, query)
    return message


def render(query, provider, items):
    """Пункты → части ответа: на пункт «номер. заголовок ⏎ адрес ⏎ аннотация» и его бинарные чанки (ТЗ §1.5)."""
    if not items:
        return [texts.text('nothing_found', query=query, provider=provider)]
    parts = []
    for number, item in enumerate(items, 1):
        lines = texts.text('item', number=number, title=item.title() or texts.text('untitled'), url=item.url)
        annotation = item.annotation()
        parts.append(f'{lines}\n{annotation}' if annotation else lines)
        parts.extend(item.binary_chunks())
    return parts


async def web_search(query, attachments=(), max_results=None, provider=None, fetch_previews=None, lang=None):
    try:
        search_query = _query(query, attachments, max_results, fetch_previews, lang)
        entry = await runner.resolve_async(provider)
        items = await runner.search_with(entry, search_query)
    except _Refusal as refusal:
        return _answer(query, [str(refusal)])
    except SearchError as error:
        return _answer(query, [texts.text(error.key, **error.values)])
    return _answer(query, render(query, entry.address, items))


TOOLS = ((descriptor, web_search),)
