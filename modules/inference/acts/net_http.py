# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Временные акты HTTP-клиента модуля `net` (арх net §10; ТЗ 2.2 §1.1 п.7; вердикты Н1, Н5): `net.http_client.request`
и тройка `net.http_client.stream.begin/next/finish`. Инференс их регистрирует, пока поставщика `net` нет, и снимет,
когда он появится, — под теми же именами, потребители не заметят. Сам инференс ими не пользуется: генерация идёт своими
актами `inference.generation.*` (надзор по категории `inference`), тела обоих стоят на одном транспорте `acts/http_sse/`.

Заголовки — секретный аргумент (могут нести токены). Код ответа — данные, не ошибка: клиент общий, решает вызывающий.
Тело ответа целиком — не больше потолка `[limits].max_body_mb` модуля `net` (больше — стримом или отказ)."""
import time

from kernel.acts.errors import ActRefusedValueError
from modules.inference.acts.http_sse import transport
from sync.base import deadline_sanity
from sync.threads import run_blocking, run_blocking_acquire

# Числа ниже — умолчания настроек модуля `net` (арх net §13), не инференса: аргументами их передаёт потребитель `net`, а
# у временного поставщика своих настроек нет. Модуль `net` заберёт их в свой `settings.toml` вместе с актами
# (`docs_ru/dev/TZ/TZ_phase2/notes.md`, запись `[net]`).
#: Срок клиентского запроса — `[client].request_timeout_sec` (аргумент акта может переопределить).
REQUEST_TIMEOUT = 120
#: Потолок тела в память — `[limits].max_body_mb` (64 МБ); больше — стримом.
MAX_BODY = 64 * 1024 * 1024
#: Кусок чтения потока «как есть» (`stream.next`): 64 КБ — размер окна чтения сокета без лишних копий.
PIECE = 0x10000
#: Секунды сверх срока сокета на шаг в пуле: сначала срабатывает сам сокет.
STEP_MARGIN = 9
METHODS = ('GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS')


def _check(method, url, headers, body, timeout):
    if not isinstance(method, str) or method.upper() not in METHODS:
        raise ActRefusedValueError(f'метод HTTP — одно из {METHODS}, получено {method!r}')
    if not isinstance(url, str) or not url:
        raise ActRefusedValueError('адрес — непустая строка')
    if not isinstance(headers, dict):
        raise ActRefusedValueError('заголовки — словарь «имя → значение»')
    if not isinstance(body, (bytes, str)):
        raise ActRefusedValueError('тело — байты или строка')
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0):
        raise ActRefusedValueError(f'срок — секунды > 0, получено {timeout!r}')
    return (method.upper(), url, {str(k): str(v) for k, v in headers.items()},
            body.encode('utf-8') if isinstance(body, str) else body, float(timeout or REQUEST_TIMEOUT))


def _sanity(seconds):
    """Дедлайн шага в пуле по часам ОС: срок внешней среды."""
    return deadline_sanity(seconds + STEP_MARGIN, time.monotonic)


async def _open(method, url, headers, body, timeout):
    return await run_blocking_acquire(transport.open_response, method, url, headers, body, timeout, timeout,
                                      release=transport.close_quietly, sanity=_sanity(timeout * 2),
                                      release_sanity=_sanity(timeout * 2))


async def request(method, url, headers, body=b'', timeout=None):
    """Запрос-ответ → `{status, headers, body}` (тело — байты, целиком)."""
    method, url, headers, body, timeout = _check(method, url, headers, body, timeout)
    opened = await _open(method, url, headers, body, timeout)
    try:
        data = await run_blocking(opened.read_all, MAX_BODY, sanity=_sanity(timeout))
    finally:
        opened.close()
    return {'status': opened.status, 'headers': opened.headers, 'body': data}


async def stream_begin(method, url, headers, body=b'', timeout=None, *, quarantine):
    """Открыть ответ для чтения кусками → `{talon, status, headers}`."""
    method, url, headers, body, timeout = _check(method, url, headers, body, timeout)
    opened = await _open(method, url, headers, body, timeout)
    return {'talon': quarantine.issue_talon((opened, timeout)), 'status': opened.status, 'headers': opened.headers}


async def stream_next(talon, *, quarantine):
    """Следующий кусок тела → `{data, done}`; `done` — тело кончилось (талон ещё жив — закрыть `finish`)."""
    opened, timeout = quarantine.by_talon(talon)
    data = await run_blocking(opened.read_piece, PIECE, sanity=_sanity(timeout))
    return {'data': data, 'done': not data}


async def stream_finish(talon, *, quarantine):
    """Закрыть ответ и погасить талон (читающий шаг, если он есть, просыпается сразу)."""
    opened, _timeout = quarantine.revoke_talon(talon)
    opened.close()
    return None
