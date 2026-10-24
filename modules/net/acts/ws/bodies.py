# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела актов веб-сокетов (арх net §10 «net.ws.*»; ТЗ модуля net §6.5 «Веб-сокеты»): `net.ws.connect`,
`net.http_server.upgrade_ws`, `net.ws.recv.begin / next / finish`, `net.ws.send`, `net.ws.close`. Тело видит только
аргументы, карантин и внешний мир (навык `acts` §8): числа настроек и владельца приносит обёртка (`acts/owners.py`).

Сообщение — `{kind: 'text' | 'binary', data, done}` (`text` — строка, `binary` — байты); конец — `{kind: None,
data: b'', done: True, code, reason}`: код закрытия собеседника, наш (1002 / 1007 / 1009 — нарушение протокола или
сообщение сверх `[limits].max_ws_message_mb`) или 1006 — соединение оборвано без кадра закрытия. `ping` / `pong` —
забота `net`; расширений (сжатие) нет."""
import os
import time
import urllib.parse

from kernel.acts.errors import ActRefusedTypeError, ActRefusedValueError
from modules.net.acts import resources
from modules.net.acts.client import bodies as client_bodies
from modules.net.acts.client import core as client_core
from modules.net.acts.server.core import Session
from modules.net.acts.ws.core import KIND_TEXT, STEP_MARGIN, WebSocket, WsIterator
from modules.net.lib import httpwire
from sync.base import deadline_sanity
from sync.errors import WaitExhaustedError
from sync.threads import run_blocking

_SCHEMES = {'ws': ('http', 80), 'wss': ('https', 443)}
#: Заголовки рукопожатия ставит только `net`: их смысл — сам протокол.
RESERVED_HEADERS = frozenset(('upgrade', 'connection', 'sec-websocket-key', 'sec-websocket-version',
                              'sec-websocket-accept', 'sec-websocket-extensions', 'host', 'content-length',
                              'transfer-encoding'))
#: Срез ожидания передачи сокета от соединения HTTP-сервера после ответа 101.
WAIT_SLICE = 1.0


def _headers(headers):
    if headers is None:
        return []
    if not isinstance(headers, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items()):
        raise ActRefusedTypeError('заголовки — словарь «строка → строка»')
    for name in headers:
        if name.lower() in RESERVED_HEADERS:
            raise ActRefusedValueError(f'заголовок {name!r} ставит net сам (рукопожатие веб-сокета)')
    return list(headers.items())


def _resolve(quarantine, talon, kinds, act):
    found = resources.lookup(quarantine, talon)
    if not isinstance(found, kinds):
        raise ActRefusedTypeError(f'{act}: талон не того вида')
    return found


# --- клиент ---

def _target(url, proxy, proxy_setting):
    if not isinstance(url, str) or not url:
        raise ActRefusedValueError('адрес — непустая строка ws(s)://…')
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in _SCHEMES or not parts.hostname:
        raise ActRefusedValueError(f'адрес веб-сокета — ws(s)://хост/…, получено схема {parts.scheme!r}')
    if parts.username is not None:
        raise ActRefusedValueError('пользователь и пароль в адресе не передаются: авторизация — заголовком')
    scheme, default_port = _SCHEMES[parts.scheme]
    try:
        port = parts.port or default_port
    except ValueError:
        raise ActRefusedValueError(f'битый порт в адресе {parts.netloc!r}') from None
    host = parts.hostname
    shown = f'[{host}]' if ':' in host else host
    authority = shown if port == default_port else f'{shown}:{port}'
    gateway = client_bodies.proxy_of(scheme, host, port, proxy, proxy_setting)
    path = (parts.path or '/') + (f'?{parts.query}' if parts.query else '')
    return client_core.Target(scheme, host, port, path, authority, gateway, tunnel=True)


def _handshake(target, head, key, numbers):
    """Подключиться, отправить запрос рукопожатия, дождаться 101 → `(сокет, байты после головы)`."""
    wire = client_core.connect(target, numbers)
    try:
        wire.sock.settimeout(numbers['timeout'])
        wire.send_all(head)
        response = client_core.read_response_head(wire, numbers)
        httpwire.ws.check_server_response(response, key)
    except httpwire.ws.HandshakeError as error:
        wire.close()
        raise ConnectionRefusedError(str(error)) from None
    except BaseException:
        wire.close()
        raise
    return wire.sock, wire.take()


async def connect(url, headers, timeout, proxy, numbers, proxy_setting, owner_module, owner_activity, *,
                  quarantine):
    if proxy is not None and not isinstance(proxy, str):
        raise ActRefusedTypeError(f'proxy — строка, получено {type(proxy).__name__}')
    numbers = dict(numbers)
    limit = client_bodies.seconds(timeout, 'timeout')
    if limit is not None:
        numbers['timeout'] = numbers['connect_timeout'] = limit
    target = _target(url, proxy, proxy_setting)
    key = httpwire.ws.client_key(os.urandom(16))
    pairs = [('Host', target.authority)] + list(httpwire.ws.client_headers(key)) + _headers(headers)
    try:
        head = httpwire.build_request_head('GET', target.target, pairs)
    except ValueError as error:
        raise ActRefusedValueError(str(error)) from None
    hub = resources.hub(quarantine)
    ws = hub.add(WebSocket(hub, 'client', numbers['max_ws_message'], owner_module, owner_activity))
    try:
        sock, rest = await run_blocking(_handshake, target, head, key, numbers,
                                        sanity=deadline_sanity(3 * numbers['connect_timeout'] + numbers['timeout']
                                                               + STEP_MARGIN, time.monotonic))
        ws.attach(sock, rest)
        return quarantine.issue_talon(ws)
    except BaseException:
        ws.force_close()
        raise


# --- сервер ---

async def upgrade_ws(session_talon, headers, numbers, *, quarantine):
    """Ответить 101 и забрать сокет сессии под веб-сокет → талон веб-сокета (владелец — владелец слушателя)."""
    session = _resolve(quarantine, session_talon, Session, 'upgrade_ws')
    if session.started:
        raise ActRefusedValueError('upgrade_ws: ответ сессии уже начат')
    request = session.request
    try:
        key = httpwire.ws.check_client_request(request.method, request.version, request.headers)
    except httpwire.ws.HandshakeError as error:
        raise ActRefusedValueError(f'upgrade_ws: запрос — не рукопожатие веб-сокета: {error}') from None
    extra = _headers(headers)
    listener = session.connection.listener
    try:
        head = httpwire.build_response_head(101, list(httpwire.ws.server_headers(key)) + extra,
                                            reason_text='Switching Protocols')
    except ValueError as error:
        raise ActRefusedValueError(str(error)) from None
    hub = resources.hub(quarantine)
    ws = hub.add(WebSocket(hub, 'server', numbers['max_ws_message'], listener.owner_module, listener.owner_activity,
                           connection=session.connection))
    session.ws = ws
    try:
        session.enqueue(head, final=True)
    except ConnectionError:
        ws.fail()
        quarantine.try_revoke_talon(session_talon)
        raise
    quarantine.revoke_talon(session_talon)
    # Ответ 101 пишет поток соединения; он же, записав, отдаёт сокет (`attach`) или, умерев, гасит веб-сокет (`fail`).
    # Срок внешней среды (клиент принимает ответ 101), паузе мира не подчинён (арх net §8б).
    in_time = deadline_sanity((listener.numbers['outbound_idle_timeout'] or listener.numbers['idle_timeout'] or 60.0)
                              + STEP_MARGIN, time.monotonic)
    while not ws.is_attached():
        if not ws.alive():
            raise ConnectionResetError('клиент ушёл до ответа 101: веб-сокет не открыт')
        if not in_time():
            ws.force_close()
            raise TimeoutError('ответ 101 не ушёл клиенту в срок: веб-сокет не открыт')
        try:
            await ws.attached.wait_async(lambda _box: ws.is_attached() or not ws.alive(), ws.alive, WAIT_SLICE)
        except WaitExhaustedError:
            continue                                    # веб-сокет погас, пока ждали: причину скажет проверка выше
    return quarantine.issue_talon(ws)


# --- сообщения ---

async def recv_begin(ws_talon, *, quarantine):
    ws = _resolve(quarantine, ws_talon, WebSocket, 'ws.recv.begin')
    return quarantine.issue_talon(WsIterator(ws))


async def _step(ws, fn, *args, sanity):
    """Шаг в пуле; веб-сокет закрыли, пока шаг шёл (дедлайна нет — ждём, пока живо), — «закрыт», как у сокета."""
    try:
        return await run_blocking(fn, *args, sanity=sanity, quantum=resources.IDLE_QUANTUM)
    except WaitExhaustedError:
        if not ws.alive():
            raise ConnectionAbortedError('веб-сокет закрыт, пока шёл шаг') from None
        raise


async def recv_next(iterator_talon, *, quarantine):
    iterator = _resolve(quarantine, iterator_talon, WsIterator, 'ws.recv.next')
    ws = iterator.ws
    return await _step(ws, ws.receive, sanity=ws.alive)


async def recv_finish(iterator_talon, *, quarantine):
    iterator = _resolve(quarantine, iterator_talon, WsIterator, 'ws.recv.finish')
    iterator.finished = True
    quarantine.revoke_talon(iterator_talon)
    return None


async def send(ws_talon, data, kind=KIND_TEXT, timeout=None, *, quarantine):
    ws = _resolve(quarantine, ws_talon, WebSocket, 'ws.send')
    limit = client_bodies.seconds(timeout, 'timeout') or 0
    await _step(ws, ws.send, data, kind or KIND_TEXT, limit,
                sanity=deadline_sanity(limit + STEP_MARGIN, time.monotonic) if limit else ws.alive)
    return None


async def close(ws_talon, code=1000, reason='', *, quarantine):
    found = resources.lookup(quarantine, ws_talon)
    if isinstance(found, WsIterator):
        found.finished = True
        quarantine.try_revoke_talon(ws_talon)
        return None
    if not isinstance(found, WebSocket):
        raise ActRefusedTypeError('ws.close: талон не того вида')
    code = 1000 if code is None else code
    reason = '' if reason is None else reason
    if isinstance(code, bool) or not isinstance(code, int) or not isinstance(reason, str):
        raise ActRefusedTypeError('код закрытия — целое, причина — строка')
    try:
        httpwire.ws.close_payload(code, reason)
    except ValueError as error:
        raise ActRefusedValueError(str(error)) from None
    await run_blocking(found.close, code, reason, sanity=deadline_sanity(2 * STEP_MARGIN, time.monotonic))
    quarantine.try_revoke_talon(ws_talon)
    return None
