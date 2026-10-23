# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела актов `net.http_server.*` (арх net §10; контракт с gui — ТЗ модуля net §6.5). Тело видит только аргументы,
карантин и внешний мир (навык `acts` §8): числа настроек и владельца приносит обёртка (`acts/owners.py`).

Отказы по смыслу аргументов — `ActRefused*Error` (честный отказ, не поломка); ответ мира — `OSError` и наследники
(`ConnectionError` — клиента нет, `TimeoutError` — срок записи вышел)."""
import socket
import ssl
import time

from kernel.acts.errors import ActRefusedError, ActRefusedTypeError, ActRefusedValueError, TalonError
from modules.net.acts import resources
from modules.net.acts.server.core import AcceptIterator, CLOSE_GRACE, HIGH_WATER, Listener, Session
from modules.net.lib import httpwire
from sync.base import deadline_sanity
from sync.errors import WaitExhaustedError
from sync.threads import run_blocking

#: Очередь соединений, ждущих `accept` в ядре ОС: 128 — умолчание Linux `somaxconn` старых ядер; поток приёма
#: разбирает её быстрее, чем она наполняется, глубже держать незачем.
BACKLOG = 128
#: Срок блокирующего шага в пуле (bind, чтение пары TLS): локальные операции ОС, секунды — с запасом.
STEP_DEADLINE = 30.0
#: Срез ожидания `accept.next`: ждём квантами слоя, а между срезами перепроверяем «итератор жив».
WAIT_SLICE = 60.0
#: Заголовки, которые ставит только `net` (длина и способ передачи — его забота, ТЗ §6.5).
RESERVED_HEADERS = frozenset(('transfer-encoding', 'connection'))


class TlsConfigError(OSError):
    """Пара TLS не поднялась (нет файла, битый ключ, не та пара): ответ мира с причиной."""


class GoneTalonError(TalonError, ActRefusedError):
    """Талон неизвестен или погашен (сессия завершена, слушатель закрыт потребителем): для вызывающего — `TalonError`,
    для воронки ошибок — отказ по делу, а не поломка модуля `net` (вызывающий предъявил погашенное)."""


# --- listen ---

def _number(value, name, *, minimum, integer):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or (integer and not isinstance(value, int)):
        raise ActRefusedTypeError(f'{name} — {"целое" if integer else "число"}, получено {type(value).__name__}')
    if value < minimum:
        raise ActRefusedValueError(f'{name} — не меньше {minimum}, получено {value}')
    return value


def _bind(address, port):
    """Сокет слушателя: на Windows — эксклюзивный адрес (`SO_REUSEADDR` там отдаёт порт чужому), на прочих —
    повторное использование адреса после рестарта (иначе порт занят минуты в TIME_WAIT)."""
    family = socket.AF_INET6 if ':' in address else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((address, port))
        sock.listen(BACKLOG)
    except BaseException:
        sock.close()
        raise
    return sock


def _tls_context(cert_path, key_path):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    try:
        context.load_cert_chain(cert_path, key_path)
    except (OSError, ssl.SSLError) as error:
        raise TlsConfigError(f'пара TLS не поднялась: {type(error).__name__}: {error}') from None
    return context


def _step_sanity():
    return deadline_sanity(STEP_DEADLINE, time.monotonic)


async def listen(port, bind, tls_cert, tls_key, max_connections, idle_timeout, inbound_idle_timeout,
                 outbound_idle_timeout, numbers, default_bind, owner_module, owner_activity, *, quarantine):
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ActRefusedValueError(f'порт — целое 1…65535, получено {port!r}')
    address = bind if bind else default_bind
    if not isinstance(address, str):
        raise ActRefusedTypeError(f'адрес — строка, получено {type(address).__name__}')
    if bool(tls_cert) != bool(tls_key):
        raise ActRefusedValueError('TLS — парой путей: сертификат и ключ задаются вместе')
    limit = _number(max_connections, 'max_connections', minimum=1, integer=True)
    per_listener = numbers['max_connections_per_listener']
    limit = per_listener if limit is None else min(limit, per_listener)     # аргумент только сужает настройку
    numbers = dict(numbers)
    for key, value in (('idle_timeout', idle_timeout), ('inbound_idle_timeout', inbound_idle_timeout),
                       ('outbound_idle_timeout', outbound_idle_timeout)):
        value = _number(value, key, minimum=0, integer=False)
        if value is not None:
            numbers[key] = float(value)
    tls = None
    if tls_cert:
        tls = await run_blocking(_tls_context, tls_cert, tls_key, sanity=_step_sanity())
    sock = await run_blocking(_bind, address, port, sanity=_step_sanity())
    hub = resources.hub(quarantine)
    listener = hub.add(Listener(hub, sock, address, port, numbers, limit, owner_module, owner_activity, tls))
    listener.start()
    return quarantine.issue_talon(listener)


# --- accept ---

def _lookup(quarantine, talon):
    try:
        return quarantine.by_talon(talon)
    except TalonError as error:
        raise GoneTalonError(*error.args) from None


def _resolve(quarantine, talon, kinds, what):
    found = _lookup(quarantine, talon)
    if not isinstance(found, kinds):
        raise ActRefusedTypeError(f'{what}: талон не того вида')
    return found


async def accept_begin(listener_talon, *, quarantine):
    listener = _resolve(quarantine, listener_talon, Listener, 'accept.begin')
    return quarantine.issue_talon(AcceptIterator(listener))


async def accept_next(iterator_talon, *, quarantine):
    iterator = _resolve(quarantine, iterator_talon, AcceptIterator, 'accept.next')
    listener = iterator.listener
    while True:
        took, item = listener.incoming.try_take()
        if took:
            return _deliver(quarantine, listener, item)
        if listener.closed:
            if listener.died is not None:
                raise ConnectionAbortedError(f'слушатель {listener.address}:{listener.port} умер: {listener.died}')
            return {'done': True, '_notices': _notices(listener)}
        try:
            await listener.incoming.wait_async(lambda box: box.size() > 0 or listener.closed, iterator.alive,
                                               WAIT_SLICE)
        except WaitExhaustedError:
            if iterator.finished:
                return {'done': True, '_notices': _notices(listener)}      # итератор закрыли, пока ждали
            raise


def _notices(listener):
    """Внутренние сведения для обёртки (оповещения оператору): сколько входящих отвергнуто потолком."""
    return {'limit_hits': listener.limit_hits.exchange(0), 'address': listener.address, 'port': listener.port}


def _deliver(quarantine, listener, item):
    session = item.session
    if item.kind == 'request':
        session.talon = quarantine.issue_talon(session)
        request = session.request
        connection = session.connection
        result = {'session': session.talon, 'method': request.method, 'path': request.target,
                  'headers': dict(request.headers), 'body': item.body, 'more': item.more,
                  'client': {'address': connection.peer[0], 'port': connection.peer[1]}}
    else:
        result = {'session': session.talon, 'body': item.body, 'more': item.more}
    session.taken.set()
    result['_notices'] = _notices(listener)
    return result


async def accept_finish(iterator_talon, *, quarantine):
    iterator = _resolve(quarantine, iterator_talon, AcceptIterator, 'accept.finish')
    iterator.finished = True
    quarantine.revoke_talon(iterator_talon)
    return None


# --- send ---

def _headers(headers):
    if headers is None:
        return {}
    if not isinstance(headers, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items()):
        raise ActRefusedTypeError('заголовки — словарь «строка → строка»')
    out = {}
    for name, value in headers.items():
        if name.lower() in RESERVED_HEADERS:
            raise ActRefusedValueError(f'заголовок {name!r} ставит net сам (длина и способ передачи — его забота)')
        out[name] = value
    return out


def _head(session, status, headers, body, more):
    """Голова ответа: длина или chunked — по первому `send`; `Connection: close`, если соединение не продолжится."""
    if isinstance(status, bool) or not isinstance(status, int) or not 200 <= status <= 599:
        raise ActRefusedValueError(f'статус первого ответа — целое 200…599, получено {status!r}')
    pairs = _headers(headers)
    length = next((value for name, value in pairs.items() if name.lower() == 'content-length'), None)
    bodiless = status in (204, 304) or session.request.method == 'HEAD'
    if length is not None:
        if not length.strip().isdigit():
            raise ActRefusedValueError(f'Content-Length — неотрицательное целое, получено {length!r}')
        session.expected_length = int(length)
    elif not more:
        if status not in (204, 304):
            pairs['Content-Length'] = str(len(body))
        session.expected_length = len(body)
    elif not bodiless:
        pairs['Transfer-Encoding'] = 'chunked'
        session.chunked = True
    if not session.keep_alive or not session.body_done:
        pairs['Connection'] = 'close'
        session.keep_alive = False
    try:
        return httpwire.build_response_head(status, pairs, reason_text=httpwire.reason(status))
    except ValueError as error:
        raise ActRefusedValueError(str(error)) from None


def _frame(session, body, more):
    """Байты порции: chunked — кусками; по длине — как есть, с проверкой суммы."""
    if session.request.method == 'HEAD':
        return b''
    if session.chunked:
        return httpwire.encode_chunk(body) + (b'' if more else httpwire.last_chunk())
    session.sent_length += len(body)
    if session.expected_length is not None:
        if session.sent_length > session.expected_length or (not more and session.sent_length != session.expected_length):
            session.abort()
            raise ActRefusedValueError(f'тело ответа {session.sent_length} байт не совпало с Content-Length '
                                       f'{session.expected_length}: соединение закрыто')
    return bytes(body)


async def send(session_talon, status=None, headers=None, body=b'', more=False, timeout=None, *, quarantine):
    session = _resolve(quarantine, session_talon, Session, 'send')
    body = b'' if body is None else body
    if not isinstance(body, (bytes, bytearray)):
        raise ActRefusedTypeError(f'порция тела — байты, получено {type(body).__name__}')
    more = bool(more)
    limit = _number(timeout, 'timeout', minimum=0, integer=False)
    data = b''
    if not session.started:
        data = _head(session, status, headers, body, more)
    elif status is not None or headers is not None:
        raise ActRefusedValueError('статус и заголовки — только в первом send сессии')
    data += _frame(session, body, more)
    try:
        queued = session.enqueue(data, final=not more)
    except ConnectionError:
        quarantine.try_revoke_talon(session_talon)     # сессии больше нет: талон гасится, ответ мира — вызывающему
        raise
    if not more:
        quarantine.revoke_talon(session_talon)
    if queued > HIGH_WATER:
        limit = session.connection.listener.numbers['outbound_idle_timeout'] if limit is None else limit
        drained = await session.drained.wait_async(
            lambda _box: session.queued.get() <= HIGH_WATER or not session.alive(), session.connection.alive,
            limit if limit else WAIT_SLICE * 60)
        if not drained:
            session.abort()
            raise TimeoutError(f'клиент не принял {session.queued.get()} байт за {limit} с: сессия закрыта')
    if not session.alive() and session.queued.get():
        raise ConnectionResetError('клиента нет: соединение закрыто посреди ответа')
    return session.queued.get()


# --- close ---

async def close(talon, *, quarantine):
    found = _lookup(quarantine, talon)
    if isinstance(found, Listener):
        found.close()
        await found.gone.wait_async(lambda _box: found.connection_count() == 0,
                                    deadline_sanity(CLOSE_GRACE + 1, time.monotonic), CLOSE_GRACE)
        found.force_close()
    elif isinstance(found, Session):
        found.abort()
    elif isinstance(found, AcceptIterator):
        found.finished = True
    else:
        raise ActRefusedTypeError('close: талон не того вида')
    quarantine.try_revoke_talon(talon)
    return None


# --- служебное (приватное) ---

async def release(owner_kind, owner, *, quarantine):
    """Закрыть ресурсы владельца (сторож утечек; выгрузка). Вежливость не нужна: владелец умер."""
    if owner_kind not in (resources.OWNER_ACTIVITY, resources.OWNER_MODULE, resources.OWNER_ALL):
        raise ActRefusedValueError(f'вид владельца — activity / module / all, получено {owner_kind!r}')
    closed = 0
    for resource in resources.hub(quarantine).owned_by(owner_kind, owner):
        resource.close()
        resource.force_close()
        closed += 1
    return closed
