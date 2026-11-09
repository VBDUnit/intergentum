# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общая обвязка тел тулов скачивания: отказ текстом, акты по имени, проверка ссылки, отметка `tool_state` в своей
ленте и её поиск, мета сообщений.

Отказ по вине вызвавшего (кривая ссылка, неверный аргумент) и ответ мира (сеть, диск, сервер ответил ошибкой) — текст
ответа агенту, не исключение (навык tools §8 п.5, §15); исключение — только баг тела."""
import functools

from kernel.acts.errors import ActNotRegisteredError
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from modules.download import state, texts, urls

MODULE = 'download'
#: Метка сообщения состояния тула в собственной ленте (реестр 120, полулокальная, владелец — модуль).
TOOL_STATE_KEY = 'tool_state'
#: Конкретный адрес источника (реестр 120: пишут тулы скачивания, глобальная).
SOURCE_KEY = 'source'
#: Домен актов модуля сетевых протоколов (поставщик транспорта, арх §10).
NET_PREFIX = 'net.'


class Refusal(Exception):
    """Отказ или ответ мира: текст для агента."""


def refusing(body):
    """Обёртка тела тула: `Refusal` — текстом ответа."""
    @functools.wraps(body)
    async def wrapped(**arguments):
        try:
            return await body(**arguments)
        except Refusal as refusal:
            return str(refusal)
    return wrapped


def act(name):
    """Акт по имени. Сетевой акт не зарегистрирован (модуль `net` выгружен) — отказ текстом «сети нет»; акты `fs.*`
    регистрирует ядро с порога — их отсутствие не ответ мира, а поломка, и оно пролетает."""
    try:
        return state.CTX.kernel_get_act_atomic(name)
    except ActNotRegisteredError:
        if name.startswith(NET_PREFIX):
            raise Refusal(texts.text('no_net')) from None
        raise


def checked_url(url):
    """Ссылка агента → она же без пробелов по краям; не `http(s)://сервер…` или длиннее рамки — отказ."""
    url = url.strip() if isinstance(url, str) else ''
    limit = state.SETTINGS.limits.url_max_chars
    if len(url) > limit:
        raise Refusal(texts.text('url_too_long', limit=limit))
    if not urls.is_web(url):
        raise Refusal(texts.text('bad_url', url=url[:200]))
    return url


#: Язык запроса агента: тег (`en`, `en-GB`) или готовое значение `Accept-Language` — без переводов строк и прочего.
LANGUAGE_CHARS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_,;=. *')
LANGUAGE_MAX = 200


def browsing_of(referer, language):
    """Аргументы агента о запросе → `browser.Browsing`: `referer` — адрес страницы, с которой пришли (http(s), в
    рамке длины); `language` — язык (тег или значение заголовка). Негодное — отказ текстом."""
    from modules.download import browser
    referer = (referer or '').strip() if isinstance(referer, str) else ''
    if referer:
        if len(referer) > state.SETTINGS.limits.url_max_chars or not urls.is_web(referer):
            raise Refusal(texts.text('bad_referer', url=referer[:200]))
        referer = referer.split('#', 1)[0]      # фрагмент серверу не уходит (как у браузера)
    language = (language or '').strip() if isinstance(language, str) else ''
    if language and (len(language) > LANGUAGE_MAX or not set(language) <= LANGUAGE_CHARS):
        raise Refusal(texts.text('bad_language', value=language[:LANGUAGE_MAX]))
    return browser.Browsing(referer, language)


def me():
    """Своя инструментальная активность (живой объект ядра)."""
    return state.CTX.kernel_get_current_activity_atomic()


def state_message(chunks, author, source=None):
    """Сообщение состояния тула для собственной ленты: `tool_state=true` (полулокально, владелец — модуль) и, если
    дан, `source` — адрес источника."""
    message = Message(tuple(chunks), author=author)
    message.meta.set(AREA_SEMILOCAL, TOOL_STATE_KEY, True)
    if source is not None:
        message.meta.set(AREA_GLOBAL, SOURCE_KEY, source)
    return message


def text_message(text, author):
    return Message((TextChunk(text),), author=author)


def answer(activity, url, text):
    """Ответ тула — сообщение с адресом источника в мете (`source`, реестр 120); `import=network` ставит пересылка по
    метке тула `auto_import_mark`."""
    message = text_message(text, activity.id)
    message.meta.set(AREA_GLOBAL, SOURCE_KEY, url)
    return message


def own_states(activity):
    """Сообщения состояния модуля в собственной ленте (снимками, по порядку ленты); чужой владелец метки не в счёт."""
    out = []
    for snapshot in activity.feed.snapshot_non_atomic().messages:
        for key, value in snapshot.meta:
            if key.name == TOOL_STATE_KEY and key.area == AREA_SEMILOCAL and key.owner == MODULE and value is True:
                out.append(snapshot)
                break
    return out


def meta_value(snapshot, name):
    """Значение ключа меты снимка сообщения по видимому имени (снимок несёт пары «ключ, значение»)."""
    for key, value in snapshot.meta:
        if key.name == name:
            return value
    return None


def text_of(message):
    """Текст сообщения (живого или снимка): текстовые чанки подряд."""
    chunks = message.chunks if not hasattr(message, 'chunks_non_atomic') else message.chunks_non_atomic()
    return ''.join(chunk.text for chunk in chunks if isinstance(chunk, TextChunk))
