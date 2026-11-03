# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Шестёрка сведений по ссылке (арх §7): `get_info` — всё разом, `get_size` / `get_type` / `get_creation_date` /
`get_change_date` / `get_hash` — по одному полю поверх одной функции (`info.describe`). Снапшот-контракт — РЕСТАРТ
(чистый повторный запрос)."""
from modules.download import info
from modules.download.common import refusing
from modules.download.texts import both
from modules.download.tools.common import TIMEOUT_INFO, URL, descriptor


@refusing
async def get_info(url):
    return await info.describe(url, 'all')


@refusing
async def get_size(url):
    return await info.describe(url, 'size')


@refusing
async def get_type(url):
    return await info.describe(url, 'type')


@refusing
async def get_creation_date(url):
    return info.creation_date(url)


@refusing
async def get_change_date(url):
    return await info.describe(url, 'modified')


@refusing
async def get_hash(url):
    return await info.describe(url, 'hash')


def _one(name, ru, en, body):
    return descriptor(name, both(ru, en), (URL,), timeout=TIMEOUT_INFO), body


def tools(settings):
    return (
        _one('get_info', 'Сведения об объекте по ссылке без скачивания: адрес после переадресаций, размер, тип, дата '
             'изменения, версия, хеш, умеет ли сервер докачку, имя файла. Чего сервер не сообщает — того нет.',
             'Information about an object by link without downloading it: the address after redirects, size, type, '
             'modification date, version, hash, whether the server supports resume, file name. What the server does '
             'not report is absent.', get_info),
        _one('get_size', 'Размер объекта по ссылке в байтах, без скачивания (если сервер сообщает).',
             'The size of an object by link in bytes, without downloading it (if the server reports it).', get_size),
        _one('get_type', 'Тип содержимого по ссылке (Content-Type), без скачивания.',
             'The content type by link (Content-Type), without downloading.', get_type),
        _one('get_creation_date', 'Дата создания объекта по ссылке. В HTTP её не бывает — ответ всегда честное «не '
             'сообщает»; дата изменения — get_change_date.',
             'The creation date of an object by link. HTTP has none — the answer is always an honest «not reported»; '
             'the modification date is get_change_date.', get_creation_date),
        _one('get_change_date', 'Дата последнего изменения объекта по ссылке (Last-Modified), без скачивания.',
             'The last modification date of an object by link (Last-Modified), without downloading.',
             get_change_date),
        _one('get_hash', 'Хеш объекта по ссылке, если сервер его объявляет (Content-MD5, Digest, Repr-Digest); '
             'большинство серверов не объявляет.',
             'The hash of an object by link if the server declares it (Content-MD5, Digest, Repr-Digest); most '
             'servers do not.', get_hash),
    )
