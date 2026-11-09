# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Страница проверки на робота — честный отказ (решения владельца 09.11; ТЗ `TZ_download_browser_like_2026-11-09`
В3): сайт вместо содержимого прислал проверку (капчу, «Just a moment…», страницу защиты) — агенту «сайт требует
проверку в браузере, защита X», а не «HTTP 403» и не страница проверки как содержимое. Капчу модуль не решает и
скрипты защиты не исполняет.

Признаки — не по сайтам, а по поставщикам защиты, ДАННЫМИ в настройках (`[protection.vendors.*]`, оператор
дополняет): заголовок ответа или подстрока начала тела, без учёта регистра. Проверяются **только** у ответов с кодами
`[protection].statuses` (401/403/429/503): у нормальной страницы слово «captcha» в коде — не проверка (на стенде у
Википедии с кодом 200 оно есть). Тело читается не дальше `[protection].probe_bytes` — распакованным, как отдаёт поток."""
from modules.download import state, texts

HEADER_SEPARATOR = ':'


def vendor(status, headers, body=b''):
    """Имя поставщика защиты по ответу или `None`. `headers` — словарь с именами в нижнем регистре (как отдаёт
    `net`); `body` — начало тела."""
    settings = state.SETTINGS.protection
    if status not in settings.statuses:
        return None
    text = bytes(body).decode('utf-8', errors='replace').lower()
    for item in settings.vendors.values():
        for rule in item.headers:
            name, _, part = rule.partition(HEADER_SEPARATOR)
            value = headers.get(name.strip().lower())
            if isinstance(value, str) and part.strip().lower() in value.lower():
                return item.title
        for marker in item.body:
            if marker and marker.lower() in text:
                return item.title
    return None


async def _start_of(stream, limit):
    """Начало тела ответа (до `limit` байт). Сеть оборвалась или сжатие битое — что успели: для признаков хватит."""
    out = bytearray()
    try:
        while len(out) < limit:
            data, done = await stream.next()
            out += data
            if done:
                break
    except OSError:
        pass        # тело ошибки дочитать не удалось — судим по заголовкам и тому, что пришло
    return bytes(out[:limit])


async def refusal(stream):
    """Текст отказа по ответу не 2xx: проверка на робота — с именем защиты; иначе — код HTTP. Поток читается (до
    потолка), закрывает его вызывающий."""
    settings = state.SETTINGS.protection
    found = None
    if stream.status in settings.statuses:
        found = vendor(stream.status, stream.head.raw, await _start_of(stream, settings.probe_bytes))
    if found is not None:
        return texts.text('bot_check', vendor=found, status=stream.status)
    return texts.text('http_status', status=stream.status)


def refusal_by_head(status, headers):
    """То же без тела (ответ на `HEAD`): судим по заголовкам."""
    found = vendor(status, headers)
    if found is not None:
        return texts.text('bot_check', vendor=found, status=status)
    return texts.text('http_status', status=status)
