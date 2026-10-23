# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела актов `net.tcp.*` (арх net §10; ТЗ модуля net §6.5 «TCP»): сырые байты — подключиться, слушать, принимать,
читать порциями, писать, закрыть. Тело видит только аргументы, карантин и внешний мир (навык `acts` §8): числа
настроек и владельца приносит обёртка (`acts/owners.py`).

Сроки: у исходящего соединения `timeout` — подключение (с TLS) и молчание на каждую операцию после (умолчание —
`[client].request_timeout_sec`); у принятого — `[server].idle_timeout_sec` (0 — без срока). Отказы по смыслу
аргументов — `ActRefused*Error`; ответ мира — `OSError` и наследники."""
import socket
import ssl
import time

from kernel.acts.errors import ActRefusedTypeError, ActRefusedValueError
from modules.net.acts import resources
from modules.net.acts.server.bodies import STEP_DEADLINE, bind_socket
from modules.net.acts.tcp.core import SOCKET_QUANTUM, TcpConnection, TcpIterator, TcpListener
from sync.base import deadline_sanity
from sync.errors import WaitExhaustedError
from sync.threads import run_blocking

#: Секунды сверх срока сокета на шаг в пуле: сначала срабатывает сам сокет, дедлайн шага — страховка.
STEP_MARGIN = 9
#: Срез ожидания `accept.next`: ждём квантами слоя, между срезами перепроверяем «итератор жив».
WAIT_SLICE = 60.0


def _port(port):
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ActRefusedValueError(f'порт — целое 1…65535, получено {port!r}')
    return port


def _seconds(value, name):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ActRefusedValueError(f'{name} — секунды > 0, получено {value!r}')
    return float(value)


def _resolve(quarantine, talon, kinds, act):
    found = resources.lookup(quarantine, talon)
    if not isinstance(found, kinds):
        raise ActRefusedTypeError(f'{act}: талон не того вида')
    return found


# --- соединение ---

def _open(host, port, timeout, tls):
    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        if tls:
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
    except BaseException:
        sock.close()
        raise
    return sock


async def connect(host, port, timeout, tls, numbers, owner_module, owner_activity, *, quarantine):
    if not isinstance(host, str) or not host:
        raise ActRefusedValueError('хост — непустая строка')
    port = _port(port)
    limit = _seconds(timeout, 'timeout') or numbers['timeout']
    sock = await run_blocking(_open, host, port, limit, bool(tls),
                              sanity=deadline_sanity(3 * limit + STEP_MARGIN, time.monotonic))
    hub = resources.hub(quarantine)
    peer = sock.getpeername()
    connection = hub.add(TcpConnection(hub, sock, (peer[0], peer[1]), limit, owner_module, owner_activity))
    try:
        return quarantine.issue_talon(connection)
    except BaseException:
        connection.close()
        raise


# --- слушатель ---

async def listen(port, bind, max_connections, idle_timeout, numbers, default_bind, owner_module, owner_activity, *,
                 quarantine):
    port = _port(port)
    address = bind if bind else default_bind
    if not isinstance(address, str):
        raise ActRefusedTypeError(f'адрес — строка, получено {type(address).__name__}')
    limit = numbers['max_connections_per_listener']
    if max_connections is not None:
        if isinstance(max_connections, bool) or not isinstance(max_connections, int) or max_connections < 1:
            raise ActRefusedValueError(f'max_connections — целое ≥ 1, получено {max_connections!r}')
        limit = min(limit, max_connections)                 # аргумент только сужает настройку
    if idle_timeout is not None:
        if isinstance(idle_timeout, bool) or not isinstance(idle_timeout, (int, float)) or idle_timeout < 0:
            raise ActRefusedValueError(f'idle_timeout — секунды ≥ 0 (0 — без срока), получено {idle_timeout!r}')
        numbers = dict(numbers, idle_timeout=float(idle_timeout))   # у сырого TCP долгое молчание бывает протоколом
    sock = await run_blocking(bind_socket, address, port, sanity=deadline_sanity(STEP_DEADLINE, time.monotonic))
    hub = resources.hub(quarantine)
    listener = hub.add(TcpListener(hub, sock, address, port, numbers, limit, owner_module, owner_activity))
    listener.start()
    return quarantine.issue_talon(listener)


async def accept_begin(listener_talon, *, quarantine):
    listener = _resolve(quarantine, listener_talon, TcpListener, 'tcp.accept.begin')
    return quarantine.issue_talon(TcpIterator(listener))


async def accept_next(iterator_talon, *, quarantine):
    iterator = _resolve(quarantine, iterator_talon, TcpIterator, 'tcp.accept.next')
    listener = iterator.resource
    if not isinstance(listener, TcpListener):
        raise ActRefusedTypeError('tcp.accept.next: итератор не входящих')
    while True:
        took, connection = listener.incoming.try_take()
        if took:
            return {'connection': quarantine.issue_talon(connection),
                    'peer': {'address': connection.peer[0], 'port': connection.peer[1]}}
        if listener.closed:
            if listener.died is not None:
                raise ConnectionAbortedError(f'слушатель TCP {listener.address}:{listener.port} умер: '
                                             f'{listener.died}')
            return {'done': True}
        try:
            await listener.incoming.wait_async(lambda box: box.size() > 0 or listener.closed, iterator.alive,
                                               WAIT_SLICE)
        except WaitExhaustedError:
            if iterator.finished:
                return {'done': True}
            raise


async def accept_finish(iterator_talon, *, quarantine):
    iterator = _resolve(quarantine, iterator_talon, TcpIterator, 'tcp.accept.finish')
    iterator.finished = True
    quarantine.revoke_talon(iterator_talon)
    return None


# --- чтение и запись ---

async def read_begin(connection_talon, *, quarantine):
    connection = _resolve(quarantine, connection_talon, TcpConnection, 'tcp.read.begin')
    return quarantine.issue_talon(TcpIterator(connection))


def _read_sanity(connection):
    if connection.idle_timeout:
        return deadline_sanity(connection.idle_timeout + SOCKET_QUANTUM + STEP_MARGIN, time.monotonic)
    return connection.alive                                  # без срока: шаг живёт, пока живо соединение


async def _step(connection, fn, *args, sanity):
    """Шаг в пуле; соединение закрыли, пока шаг шёл (дедлайна нет — ждём, пока живо), — «закрыто», как у сокета."""
    try:
        return await run_blocking(fn, *args, sanity=sanity, quantum=resources.IDLE_QUANTUM)
    except WaitExhaustedError:
        if not connection.alive():
            raise ConnectionAbortedError('соединение закрыто, пока шёл шаг') from None
        raise


async def read_next(iterator_talon, *, quarantine):
    iterator = _resolve(quarantine, iterator_talon, TcpIterator, 'tcp.read.next')
    connection = iterator.resource
    if not isinstance(connection, TcpConnection):
        raise ActRefusedTypeError('tcp.read.next: итератор не чтения')
    data, done = await _step(connection, connection.read_piece, sanity=_read_sanity(connection))
    return {'data': data, 'done': done}


async def read_finish(iterator_talon, *, quarantine):
    iterator = _resolve(quarantine, iterator_talon, TcpIterator, 'tcp.read.finish')
    iterator.finished = True
    quarantine.revoke_talon(iterator_talon)
    return None


async def write(connection_talon, data, timeout=None, *, quarantine):
    connection = _resolve(quarantine, connection_talon, TcpConnection, 'tcp.write')
    if isinstance(data, str):
        raise ActRefusedTypeError('данные TCP — байты (кодировку текста выбирает вызывающий)')
    if not isinstance(data, (bytes, bytearray)):
        raise ActRefusedTypeError(f'данные TCP — байты, получено {type(data).__name__}')
    limit = _seconds(timeout, 'timeout')
    budget = limit or connection.idle_timeout
    sanity = deadline_sanity(budget + STEP_MARGIN, time.monotonic) if budget else connection.alive
    await _step(connection, connection.write, bytes(data), limit or 0, sanity=sanity)
    return None


# --- закрытие ---

async def close(talon, *, quarantine):
    found = resources.lookup(quarantine, talon)
    if isinstance(found, (TcpConnection, TcpListener)):
        found.close()
    elif isinstance(found, TcpIterator):
        found.finished = True
    else:
        raise ActRefusedTypeError('tcp.close: талон не того вида')
    quarantine.try_revoke_talon(talon)
    return None

