# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела серверных актов подставного `net` поверх «провода» (`wire`): имена, порядок аргументов и исходы — по канону
`net` §10 (v26.77–78) и ответам сессии `net` 23.10; все четыре серверных акта асинхронные. Живые объекты — в карантине
модуля под талонами, наружу — только талоны.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.acts import ASYNC, ActArgument
from modules.net import wire


class _Session:
    __slots__ = ('exchange',)

    def __init__(self, exchange):
        self.exchange = exchange


class _Iterator:
    __slots__ = ('listener',)

    def __init__(self, listener):
        self.listener = listener


class _Continuation:
    """Следующая порция тела: «сеть» читает её, только когда предыдущая забрана."""
    __slots__ = ('exchange', 'talon', 'index')

    def __init__(self, exchange, talon, index):
        self.exchange = exchange
        self.talon = talon
        self.index = index


def _always():
    return True


async def listen(port, bind, tls_cert, tls_key, max_connections, idle_timeout, inbound_idle_timeout,
                 outbound_idle_timeout, *, quarantine):
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(f'net.http_server.listen: порт 1–65535, получено {port!r}')
    options = {'tls': bool(tls_cert), 'max_connections': max_connections, 'idle_timeout': idle_timeout,
               'inbound_idle_timeout': inbound_idle_timeout, 'outbound_idle_timeout': outbound_idle_timeout}
    listener = wire.listen(port, bind or '127.0.0.1', options)
    return quarantine.issue_talon(listener)


async def accept_begin(listener, *, quarantine):
    return quarantine.issue_talon(_Iterator(quarantine.by_talon(listener)))


async def accept_next(iterator, *, quarantine):
    listener = quarantine.by_talon(iterator).listener
    while True:
        item = await listener.incoming.dequeue(_always)
        if item is wire.DONE:
            listener.incoming.enqueue(wire.DONE)       # другим ждущим итераторам того же слушателя
            return {'done': True}
        if isinstance(item, _Continuation):
            exchange = item.exchange
            if exchange.finished.is_set():
                continue                                # ответили до конца тела: остаток не приходит
            more = item.index + 1 < len(exchange.parts)
            if more:
                listener.incoming.enqueue(_Continuation(exchange, item.talon, item.index + 1))
            return {'session': item.talon, 'body': bytes(exchange.parts[item.index]), 'more': more}
        exchange = item
        talon = quarantine.issue_talon(_Session(exchange))
        more = len(exchange.parts) > 1
        if more:
            listener.incoming.enqueue(_Continuation(exchange, talon, 1))
        return {'session': talon, 'method': exchange.method, 'path': exchange.path, 'headers': dict(exchange.headers),
                'body': bytes(exchange.parts[0]), 'more': more, 'client': {'address': exchange.client[0], 'port': exchange.client[1]}}


async def accept_finish(iterator, *, quarantine):
    quarantine.revoke_talon(iterator)
    return None


async def send(session, status, headers, body, more, timeout, *, quarantine):
    exchange = quarantine.by_talon(session).exchange
    if exchange.stall:
        exchange.close()
        # Канон net §10 (v26.86): клиента нет — ушёл или сессию закрыл срок — `ConnectionError`.
        raise ConnectionError(f'net.http_server.send: срок записи {timeout} с вышел, сессия закрыта')
    pending = exchange.write(status, headers, body, more)
    if not more:
        quarantine.revoke_talon(session)
    return pending


async def close(talon, *, quarantine):
    target = quarantine.revoke_talon(talon)
    if isinstance(target, wire.Listener):
        target.close()
    else:
        target.exchange.close()
    return None


async def local_addresses():
    return [dict(item) for item in wire.ADDRESSES]


_T = ActArgument('talon', kind='talon')
CATEGORIES = ('network', 'external')
ACTS = (
    ('net.http_server.listen', listen, CATEGORIES,
     (ActArgument('port', kind='int'), ActArgument('bind'), ActArgument('tls_cert'), ActArgument('tls_key'),
      ActArgument('max_connections'), ActArgument('idle_timeout'), ActArgument('inbound_idle_timeout'),
      ActArgument('outbound_idle_timeout')), ASYNC, 'поднять HTTP-слушатель → талон'),
    ('net.http_server.accept.begin', accept_begin, CATEGORIES, (_T,), ASYNC, 'начать приём запросов слушателя'),
    ('net.http_server.accept.next', accept_next, CATEGORIES, (_T,), ASYNC, 'следующий запрос или порция тела'),
    ('net.http_server.accept.finish', accept_finish, CATEGORIES, (_T,), ASYNC, 'закончить приём'),
    ('net.http_server.send', send, CATEGORIES,
     (ActArgument('session', kind='talon'), ActArgument('status'), ActArgument('headers', secret=True),
      ActArgument('body'), ActArgument('more'), ActArgument('timeout')), ASYNC,
     'ответ в сессию порцией → байт ждёт в буфере'),
    ('net.http_server.close', close, CATEGORIES, (_T,), ASYNC, 'закрыть сессию или слушатель'),
    ('net.local.addresses', local_addresses, ('network', 'local'), (), ASYNC, 'сетевые адреса машины'),
)
