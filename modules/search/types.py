# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Классы модуля поиска (арх search, справблок §1; ТЗ §1.2) и его ошибки.

- `SearchQuery(chunks, params)` — объект запроса: `chunks` — кортеж чанков (простейший — один текстовый), `params` —
  параметры (`max_results`, `lang`, `fetch_previews`, `safe`, провайдер-специфика).
- `SearchResultItem(url, chunks, rank, extra)` — пункт выдачи. Конвенция чанков пункта: ПЕРВЫЙ текстовый чанк —
  заголовок, остальные текстовые — аннотация; бинарные (миниатюры) — в любом месте, порядок сохраняется. Поле
  `continuation` (пагинация) зарезервировано каноном (арх §18) и не заведено.

Ошибки поиска наследуют встроенные классы (`LookupError`, `ValueError`, `RuntimeError`): модуль-клиент ловит их по
встроенному классу, не импортируя этот модуль (прямой импорт чужого модуля запрещён, 060). Текст исключения —
английский (для оператора и кода); `key` и `values` — для текста агенту на языке системы (`texts.py`)."""
import dataclasses

from kernel.entities.chunks import Chunk, TextChunk

#: Типы чанков запроса, которые провайдер принимает, если не объявил свои (`accepts`; арх §4 [v26.53-dn]).
DEFAULT_ACCEPTS = ('text/plain',)
#: Тип текстового чанка в перечне `accepts` — тип вида MIME, как у маршрутизатора 043 (решение владельца 03.11);
#: у бинарного — тип по байтам.
TEXT_KIND = 'text/plain'
#: Ключи `params`, которые знает сам модуль (арх справблок §1); прочие — провайдер-специфика, едут как есть.
PARAM_MAX_RESULTS = 'max_results'
PARAM_LANG = 'lang'
PARAM_FETCH_PREVIEWS = 'fetch_previews'
PARAM_SAFE = 'safe'


@dataclasses.dataclass(frozen=True)
class SearchQuery:
    chunks: tuple
    params: dict = dataclasses.field(default_factory=dict)

    def text(self):
        """Текстовая часть запроса: тексты текстовых чанков через пробел."""
        return ' '.join(chunk.text for chunk in self.chunks if isinstance(chunk, TextChunk)).strip()

    def binary_chunks(self):
        return tuple(chunk for chunk in self.chunks if not isinstance(chunk, TextChunk))


@dataclasses.dataclass(frozen=True)
class SearchResultItem:
    url: str
    chunks: tuple = ()
    rank: int | None = None
    extra: dict = dataclasses.field(default_factory=dict)

    def title(self):
        """Заголовок — первый текстовый чанк (конвенция пункта, шапка файла)."""
        texts = self.text_chunks()
        return texts[0].text if texts else ''

    def annotation(self):
        """Аннотация — остальные текстовые чанки, строками."""
        return '\n'.join(chunk.text for chunk in self.text_chunks()[1:])

    def text_chunks(self):
        return tuple(chunk for chunk in self.chunks if isinstance(chunk, TextChunk))

    def binary_chunks(self):
        return tuple(chunk for chunk in self.chunks if not isinstance(chunk, TextChunk))


def query_of(value):
    """Запрос из того, что дал вызывающий: `SearchQuery`; строка — один текстовый чанк (так зовёт универсальный
    доступ: «поисковый источник — строка», арх universal_access §8); словарь `{chunks, params}` — для модуля-клиента,
    которому класс недоступен без импорта чужого модуля."""
    if isinstance(value, SearchQuery):
        query = value
    elif isinstance(value, str):
        query = SearchQuery((TextChunk(value),), {})
    elif isinstance(value, dict):
        unknown = set(value) - {'chunks', 'params'}
        if unknown:
            reason = f'unknown keys {sorted(unknown)}'
            raise QueryRejectedError('bad_query', f'search query dictionary: {reason}', reason=reason)
        query = SearchQuery(tuple(value.get('chunks') or ()), dict(value.get('params') or {}))
    else:
        reason = f'must be SearchQuery, str or dict, got {type(value).__name__}'
        raise QueryRejectedError('bad_query', f'search query {reason}', reason=reason)
    if not isinstance(query.chunks, tuple) or not all(isinstance(chunk, Chunk) for chunk in query.chunks):
        raise QueryRejectedError('bad_query', 'search query chunks must be a tuple of chunks',
                                 reason='chunks must be a tuple of chunks')
    if not isinstance(query.params, dict):
        raise QueryRejectedError('bad_query', 'search query params must be a dictionary',
                                 reason='params must be a dictionary')
    return query


class SearchError(Exception):
    """База ошибок поиска: `key` и `values` — текст агенту (`texts.py`), сообщение — английский текст для кода."""

    def __init__(self, key, message, **values):
        super().__init__(message)
        self.key = key
        self.values = values


class ProviderNotFoundError(SearchError, LookupError):
    """Провайдера с таким именем нет (или имя неоднозначно без квалификации)."""


class QueryRejectedError(SearchError, ValueError):
    """Запрос не годится: пуст, длиннее потолка, чанки не принимаются провайдером, параметр не того вида."""


class ProviderFailedError(SearchError, RuntimeError):
    """Провайдер упал, отказал или не ответил в срок; `provider` — его имя."""

    def __init__(self, key, message, *, provider, **values):
        super().__init__(key, message, provider=provider, **values)
        self.provider = provider


class ProviderTimeoutError(ProviderFailedError):
    """Провайдер не ответил за `[search].provider_timeout_s`."""


class ProviderRefusedError(Exception):
    """Отказ провайдера с понятной причиной (капча, блокировка, страница не узнана): провайдер поднимает его через
    `ctx.refused(причина)`. Модуль превращает его в `ProviderFailedError` с этой причиной."""
