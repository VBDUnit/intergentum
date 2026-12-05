# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела актов `net.http_client.*` (арх net §10; ТЗ модуля net §6.5 «HTTP-клиент»). Тело видит только аргументы,
карантин и внешний мир (навык `acts` §8): числа настроек, строку прокси настроек и владельца приносит обёртка
(`acts/owners.py`).

Код ответа — данные, не ошибка: клиент общий, решает вызывающий; редиректы — тоже данные. Заголовки ответа — имена в
нижнем регистре. Тело `request` целиком — не больше `[limits].max_body_mb` (больше — `ResponseTooLargeError`, это
`OSError`; нужно больше — потоком). Отказы по смыслу аргументов — `ActRefused*Error`; ответ мира — `OSError` и
наследники (`ConnectionError` — обрыв, `TimeoutError` — срок, `ssl.SSLError` — TLS).

Прокси: аргумент акта сильнее настройки `[client].proxy`; оба пусты (`None` / `""` в настройке) — окружение процесса
(`HTTPS_PROXY` / `HTTP_PROXY`, исключения `NO_PROXY`); аргумент `""` — без прокси. HTTP идёт к прокси полным адресом в
строке запроса, HTTPS — туннелем `CONNECT`, TLS — до самого поставщика. Пользователь и пароль в адресе прокси — поле
`Proxy-Authorization: Basic`.

Соединение (`wire`; ТЗ встройки microbrowsing 10.11 §2.3): `"stdlib"` — TLS и HTTP/1.1 стандартной библиотеки, как было;
`"chrome"` — соединение «как Chrome» (`chrome.py`: TLS и HTTP/2 с отпечатком Chrome). Аргумент `None` — настройка
`[client].wire`. Отпечаток бывает только у TLS: адрес `http://` идёт обычным путём при любом `wire`. Заголовки запроса
— как дал вызывающий, в его порядке: что говорить сайту, решает потребитель (`download`), `net` — как. Исключение —
заголовки «кто я» (`User-Agent`, `sec-ch-ua*`, `identity.py`): при `wire = "chrome"` их значения — профиля соединения
(и у `http://`, и на запасном пути), место — вызывающего. Соединение «как Chrome» не смогло из-за пробела либы
(`UnsupportedError`: ключ сертификата, алгоритм подписи, …) — тот же запрос обычным соединением, оператору —
оповещение (решение владельца 10.11 В7); отказ по существу (сертификат, алерт сервера) не повторяется."""
import functools
import math
import os
import time
import urllib.parse

from kernel.acts.errors import ActRefusedTypeError, ActRefusedValueError
from modules.net.acts import owners, resources
from modules.net.acts.resource import IDLE_QUANTUM
from modules.net.acts.client import chrome, identity
from modules.net.acts.client.core import Exchange, ResponseTooLargeError, Target, classify_failure
from modules.net.lib import httpwire
from sync.base import deadline_sanity
from sync.errors import WaitExhaustedError
from sync.threads import run_blocking

METHODS = ('GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS')
#: Тело без `Content-Length` у этих методов сервер вправе счесть ошибкой (RFC 9110 §8.6): длина — и при пустом теле.
_LENGTH_ALWAYS = ('POST', 'PUT', 'PATCH')
#: Заголовки, которые ставит только `net`: способ передачи и судьба соединения — его забота (пул).
RESERVED_HEADERS = frozenset(('transfer-encoding', 'connection'))
_DEFAULT_PORTS = {'http': 80, 'https': 443}
#: Секунды сверх срока сокета на шаг в пуле: сначала срабатывает сам сокет, дедлайн шага — страховка.
STEP_MARGIN = 9
#: Способы соединения (аргумент `wire`, настройка `[client].wire`).
WIRES = ('stdlib', 'chrome')


def seconds(value, name):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ActRefusedValueError(f'{name} — секунды > 0, получено {value!r}')
    return float(value)


def proxy_of(scheme, host, port, argument, setting):
    """`(хост, порт, авторизация | None)` прокси запроса или `None`."""
    if argument is not None and not isinstance(argument, str):
        raise ActRefusedTypeError(f'proxy — строка, получено {type(argument).__name__}')
    chosen = httpwire.proxy.choose(argument, setting)
    if chosen is None:
        environ = dict(os.environ)
        chosen = httpwire.proxy.environment_proxy(scheme, environ)
        if chosen and httpwire.proxy.bypass(host, port, httpwire.proxy.bypass_list(environ)):
            chosen = None
    if not chosen:
        return None
    parts = urllib.parse.urlsplit(chosen if '://' in chosen else f'http://{chosen}')
    if parts.scheme != 'http' or not parts.hostname:
        raise ActRefusedValueError(f'прокси — http://[пользователь:пароль@]хост:порт, получено {_masked(chosen)}')
    authorization = None
    if parts.username is not None:
        try:
            authorization = httpwire.proxy.basic_authorization(urllib.parse.unquote(parts.username),
                                                               urllib.parse.unquote(parts.password or ''))
        except ValueError as error:
            raise ActRefusedValueError(str(error)) from None
    return parts.hostname, parts.port or 80, authorization


def _masked(address):
    """Адрес прокси для текста ошибки — без пароля."""
    head, at, tail = address.rpartition('@')
    return f'…@{tail}' if at else address


def _target(url, proxy_argument, proxy_setting):
    if not isinstance(url, str) or not url:
        raise ActRefusedValueError('адрес — непустая строка http(s)://…')
    parts = urllib.parse.urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        raise ActRefusedValueError(f'битый порт в адресе {parts.netloc!r}') from None
    if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
        raise ActRefusedValueError(f'адрес запроса — http(s)://хост/…, получено схема {parts.scheme!r}')
    if parts.username is not None:
        raise ActRefusedValueError('пользователь и пароль в адресе не передаются: авторизация — заголовком')
    host = parts.hostname
    port = port or _DEFAULT_PORTS[parts.scheme]
    shown_host = f'[{host}]' if ':' in host else host
    authority = shown_host if port == _DEFAULT_PORTS[parts.scheme] else f'{shown_host}:{port}'
    proxy = proxy_of(parts.scheme, host, port, proxy_argument, proxy_setting)
    path = (parts.path or '/') + (f'?{parts.query}' if parts.query else '')
    if proxy is not None and parts.scheme == 'http':
        path = f'http://{authority}{path}'               # HTTP через прокси — полный адрес в строке запроса
    return Target(parts.scheme, host, port, path, authority, proxy)


def wire_of(argument, numbers):
    """Способ соединения: аргумент сильнее настройки."""
    chosen = numbers['wire'] if argument is None else argument
    if chosen not in WIRES:
        raise ActRefusedValueError(f'wire — одно из {WIRES}, получено {chosen!r}')
    return chosen


def _prepare(method, url, headers, body, timeout, connect_timeout, proxy, wire, numbers, proxy_setting):
    if not isinstance(method, str) or method.upper() not in METHODS:
        raise ActRefusedValueError(f'метод HTTP — одно из {METHODS}, получено {method!r}')
    method = method.upper()
    if headers is None:
        headers = {}
    if not isinstance(headers, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items()):
        raise ActRefusedTypeError('заголовки — словарь «строка → строка»')
    body = b'' if body is None else body
    if isinstance(body, str):
        body = body.encode('utf-8')
    if not isinstance(body, (bytes, bytearray)):
        raise ActRefusedTypeError(f'тело — байты или строка, получено {type(body).__name__}')
    numbers = dict(numbers)
    wire = wire_of(wire, numbers)
    for key, value in (('timeout', timeout), ('connect_timeout', connect_timeout)):
        value = seconds(value, key)
        if value is not None:
            numbers[key] = value
    target = _target(url, proxy, proxy_setting)
    fields = {}
    for name, value in headers.items():
        lowered = name.lower()
        if lowered in RESERVED_HEADERS:
            raise ActRefusedValueError(f'заголовок {name!r} ставит net сам (способ передачи и соединение — его забота)')
        if lowered == 'content-length':
            if value.strip() != str(len(body)):
                raise ActRefusedValueError(f'Content-Length {value!r} не совпал с телом {len(body)} байт')
            continue
        fields[lowered] = (name, value)
    if wire == 'chrome':
        fields = identity.rewrite(fields)
    pairs = [('Host', target.authority)] if 'host' not in fields else []
    pairs += list(fields.values())
    if body or method in _LENGTH_ALWAYS:
        pairs.append(('Content-Length', str(len(body))))
    if target.proxy is not None and target.proxy[2] and target.scheme == 'http':
        pairs.append(('Proxy-Authorization', target.proxy[2]))
    try:
        head = httpwire.build_request_head(method, target.target, pairs)
    except ValueError as error:
        raise ActRefusedValueError(str(error)) from None
    return method, target, head, bytes(body), numbers, list(fields.values()), wire


def _perform_sanity(numbers):
    """Дедлайн шага «подключиться, отправить, получить голову»: подключение — до трёх сроков подключения (TCP,
    `CONNECT`, TLS), обмен — срок молчания; столько раз, сколько попыток разрешают повторы."""
    attempt = 3 * numbers['connect_timeout'] + numbers['timeout']
    return deadline_sanity(attempt * (numbers['stale_retries'] + 1) + STEP_MARGIN, time.monotonic)


def _read_sanity(numbers):
    return deadline_sanity(numbers['timeout'] + STEP_MARGIN, time.monotonic)


def _exchange_for(quarantine, hub, wire, method, target, numbers, pairs, proxy, proxy_setting, owner_module=None,
                  owner_execution=None):
    """Обмен нужного способа; «как Chrome» — только для `https://` (у открытого HTTP отпечатка нет)."""
    if wire == 'chrome' and target.scheme == 'https':
        doors = chrome.ChromeDoors(hub, target, numbers, chrome.roots(quarantine),
                                   functools.partial(_target, proxy_argument=proxy, proxy_setting=proxy_setting))
        return chrome.ChromeExchange(hub, method, target, numbers, pairs, doors, chrome.tickets(quarantine),
                                     owner_module, owner_execution)
    return Exchange(hub, method, target, numbers, owner_module, owner_execution)


async def _stream_step(numbers, sanity, fn, *args):
    """Apply the transfer deadline also while awaiting a blocking step, including name resolution."""
    end = numbers.get('deadline')
    if end is None:
        return await run_blocking(fn, *args, sanity=sanity, quantum=IDLE_QUANTUM)
    left = end - time.monotonic()
    if left <= 0:
        raise TimeoutError('HTTP transfer deadline expired')
    try:
        result = await run_blocking(fn, *args, sanity=deadline_sanity(left, time.monotonic, alive=sanity),
                                    quantum=min(left, IDLE_QUANTUM))
    except WaitExhaustedError:
        if time.monotonic() < end:
            raise
        raise TimeoutError('HTTP transfer deadline expired') from None
    if time.monotonic() >= end:
        raise TimeoutError('HTTP transfer deadline expired')
    return result


async def _open(hub, exchange, head, body, numbers):
    hub.add(exchange)
    try:
        await _stream_step(numbers, _perform_sanity(numbers), exchange.perform, head, body, hub.pool)
    except BaseException as error:
        exchange.close()
        hub.remove(exchange)
        if isinstance(error, OSError):
            classify_failure(error)
        raise
    return exchange


def _noticed(result, exchange):
    fallback = getattr(exchange, 'fallback', None)
    if fallback is not None:
        result[owners.CHROME_FALLBACK] = {'host': exchange.target.host, 'port': exchange.target.port, 'what': fallback}
    return result


def _headers_of(response):
    return dict(response.headers)


async def request(method, url, headers=None, body=b'', timeout=None, connect_timeout=None, proxy=None, wire=None,
                  numbers=None, proxy_setting='', *, quarantine):
    """Запрос-ответ → `{status, headers, body}` (тело — байты, целиком)."""
    method, target, head, body, numbers, pairs, wire = _prepare(method, url, headers, body, timeout, connect_timeout,
                                                                proxy, wire, numbers, proxy_setting)
    hub = resources.hub(quarantine)
    exchange = await _open(hub, _exchange_for(quarantine, hub, wire, method, target, numbers, pairs, proxy,
                                              proxy_setting), head, body, numbers)
    try:
        data = b''
        while not exchange.done:
            piece, _done = await run_blocking(exchange.read_piece, sanity=_read_sanity(numbers),
                                              quantum=IDLE_QUANTUM)
            data += piece
            if len(data) > numbers['max_body']:
                raise ResponseTooLargeError(f'тело ответа больше потолка {numbers["max_body"]} байт: нужно больше — '
                                            f'потоком (stream.*)')
    except BaseException:
        exchange.close()
        raise
    finally:
        hub.remove(exchange)
    exchange.finish(hub.pool)
    return _noticed({'status': exchange.response.status, 'headers': _headers_of(exchange.response), 'body': data},
                    exchange)


async def stream_begin(method, url, headers=None, body=b'', timeout=None, connect_timeout=None, proxy=None,
                       wire=None, include_heads=None, deadline=None, connect_deadline=None, numbers=None, proxy_setting='',
                       owner_module=None, owner_execution=None, *, quarantine):
    """Открыть ответ для чтения порциями → `{talon, status, headers}`."""
    method, target, head, body, numbers, pairs, wire = _prepare(method, url, headers, body, timeout, connect_timeout,
                                                                proxy, wire, numbers, proxy_setting)
    hub = resources.hub(quarantine)
    if include_heads is not None and not isinstance(include_heads, bool):
        raise ActRefusedTypeError('include_heads must be a boolean')
    if include_heads and wire != 'stdlib':
        raise ActRefusedValueError('Wire response headers require the stdlib HTTP transport')
    for name, end in (('deadline', deadline), ('connect_deadline', connect_deadline)):
        if end is None:
            continue
        if wire != 'stdlib':
            raise ActRefusedValueError('Absolute HTTP deadlines require the stdlib transport')
        if isinstance(end, bool) or not isinstance(end, (float, int)) or not math.isfinite(end):
            raise ActRefusedValueError(f'{name} must be a finite monotonic timestamp')
        if time.monotonic() >= end:
            raise TimeoutError('HTTP deadline expired')
        numbers[name] = end
    exchange = _exchange_for(quarantine, hub, wire, method, target, numbers, pairs, proxy,
                             proxy_setting, owner_module, owner_execution)
    if include_heads:
        exchange.head_bytes = bytearray()
    await _open(hub, exchange, head, body, numbers)
    try:
        talon = quarantine.issue_talon(exchange)
    except BaseException:
        exchange.close()
        hub.remove(exchange)
        raise
    result = {'talon': talon, 'status': exchange.response.status, 'headers': _headers_of(exchange.response)}
    if include_heads:
        result['head_bytes'] = bytes(exchange.head_bytes)
        exchange.head_bytes = None
    return _noticed(result, exchange)


def _exchange(quarantine, talon, act):
    found = resources.lookup(quarantine, talon)
    if not isinstance(found, Exchange):
        raise ActRefusedTypeError(f'{act}: талон не того вида')
    return found


async def stream_next(talon, *, quarantine):
    """Следующая порция тела → `{data, done}`; `done` — тело кончилось (порция при этом может нести последние байты;
    талон жив до `finish`)."""
    exchange = _exchange(quarantine, talon, 'stream.next')
    try:
        data, done = await _stream_step(exchange.numbers, _read_sanity(exchange.numbers), exchange.read_piece)
    except OSError as error:
        classify_failure(error)
        raise
    return {'data': data, 'done': done}


async def stream_finish(talon, *, quarantine):
    """Закрыть ответ: дочитан и соединение можно держать — в пул, иначе закрыть; висящий `next` просыпается сразу."""
    exchange = _exchange(quarantine, talon, 'stream.finish')
    quarantine.try_revoke_talon(talon)
    hub = resources.hub(quarantine)
    hub.remove(exchange)
    exchange.finish(hub.pool)
    return None
