# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля поиска (арх search §8; ТЗ §1.5): `search_web` — асинхронная, `search_list_providers` —
атомарно-быстрая (читает перечень, собранный по «все модули загружены»: ничего не ждёт и не зовёт).

Между модулями — только простые значения и живые объекты ядра (решение владельца 03.11): выдача — список словарей
`{url, chunks, rank, extra}` (чанки — живые чанки ядра; конвенция: первый текстовый — заголовок, остальные текстовые —
аннотация, бинарные — миниатюры); запрос — строка или словарь `{chunks, params}`. Основной канал для других модулей —
тул `web_search` (печать вызова в ленту); функция — для доверенного кода."""
from modules.search import registry, runner


async def search_web(query, provider=None):
    """Запрос (строка или `{chunks, params}`) → список `{url, chunks, rank, extra}`; `provider` — имя
    (`None` — `[search].default_provider`)."""
    items = await runner.search_web(query, provider)
    return [{'url': item.url, 'chunks': item.chunks, 'rank': item.rank, 'extra': dict(item.extra)} for item in items]


def search_list_providers():
    """Перечень провайдеров: `[(имя для адресации, модуль, путь к файлу)]`; до сбора перечня — пустой."""
    return registry.listing()


FUNCTIONS = (
    ('search_web', search_web,
     'Search: query (a string or {chunks, params}) and optional provider name -> list of dictionaries '
     '{url, chunks, rank, extra}; chunks: first text chunk is the title, other text chunks the annotation, binary '
     'chunks thumbnails. Failures: LookupError (no provider), '
     'ValueError (query rejected), RuntimeError (provider failed or timed out).', 'async'),
    ('search_list_providers', search_list_providers,
     'Search providers: list of (name to address it, module that brought it, file path).', 'atomic'),
)
