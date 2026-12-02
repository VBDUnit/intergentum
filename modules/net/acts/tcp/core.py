# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обвязка сокетов TCP (арх net §10 «net.tcp.*»; ТЗ модуля net §6.5 «TCP»): сырые байты без протокола — соединение
(исходящее или принятое), слушатель с потоком приёма, итераторы входящих и чтения.

Модель и обвязка сокета — общие для доменов (`acts/sockets.py`): поток приёма слушателя — поток слоя `sync/`;
чтение и запись соединения — шаги в пуле (`run_blocking`) от тела акта."""
import socket

from kernel.acts.errors import ActRefusedValueError
from modules.net.acts import sockets
from modules.net.acts.resource import (IDLE_QUANTUM, ROLE_INCOMING, ROLE_OUTGOING, ListenerResource,
                                       Resource)
from sync.base import holders_alive_sanity
from sync.locks import Lock
from sync.mailbox import Mailbox
from sync.threads import spawn_thread

class TcpConnection(Resource):
    """Соединение: чтение порциями, запись целиком, закрытие из любого потока. `idle_timeout` — срок молчания на
    операцию (0 — без срока: ожидание квантами, пока соединение живо)."""

    domain = 'tcp'

    def __init__(self, hub, sock, peer, idle_timeout, owner_module, owner_execution, listener=None):
        super().__init__(hub, 'tcp', owner_module, owner_execution)
        self.role = ROLE_INCOMING if listener is not None else ROLE_OUTGOING
        self.sock = sock
        self.peer = peer
        self.idle_timeout = idle_timeout
        self.listener = listener
        self.closed = False
        self.reading = False
        self.eof = False
        self._lock = Lock(f'net.tcp.{self.id}', floor_check=False)

    def alive(self):
        return not self.closed

    def _held(self):
        return self._lock.held(holders_alive_sanity(self._lock))

    def read_piece(self):
        """Следующая порция байт как пришла → `(данные, конец)`; конец — собеседник закрыл передачу."""
        with self._held():
            if self.closed:
                raise ConnectionAbortedError('соединение закрыто')
            if self.reading:
                raise ActRefusedValueError('соединение уже читается другим вызовом next')
            self.reading = True
        try:
            if self.eof:
                return b'', True
            data = sockets.receive(self.sock, closed=lambda: self.closed, idle_timeout=self.idle_timeout)
            if not data:
                self.eof = True
                return b'', True
            return data, False
        finally:
            with self._held():
                self.reading = False

    def write(self, data, timeout):
        """Записать все байты; срок `timeout` (0 — срок молчания соединения) на всю запись."""
        if self.closed:
            raise ConnectionAbortedError('соединение закрыто')
        limit = timeout or self.idle_timeout or None
        self.sock.settimeout(limit)
        try:
            self.sock.sendall(data)
        except OSError:
            if self.closed:
                raise ConnectionAbortedError('соединение закрыто, пока шла запись') from None
            raise

    def close(self):
        with self._held():
            if self.closed:
                return
            self.closed = True
        sockets.close(self.sock)
        self.hub.remove(self)
        if self.listener is not None:
            self.listener.forget(self)

    force_close = close


class TcpListener(ListenerResource):
    """Слушатель: сокет, поток приёма, очередь принятых соединений потребителю."""

    domain = 'tcp'

    def __init__(self, hub, sock, address, port, numbers, max_connections, owner_module, owner_execution):
        super().__init__(hub, 'tcp-listener', address, port, owner_module, owner_execution)
        self.sock = sock
        self.numbers = numbers
        self.max_connections = max_connections
        self.incoming = Mailbox(f'net.tcp.{self.id}.incoming', quantum=IDLE_QUANTUM)
        self.connections = {}
        self._connections_lock = Lock(f'net.tcp.{self.id}.connections', floor_check=False)
        self.died = None
        self.thread = None

    def alive(self):
        return not self.closed

    def start(self):
        self.thread = spawn_thread(self._accept_loop, sanity=self.alive, name=f'net-tcp-accept-{self.port}')

    def _held(self):
        return self._connections_lock.held(holders_alive_sanity(self._connections_lock))

    def connection_count(self):
        with self._held():
            return len(self.connections)

    def forget(self, connection):
        with self._held():
            if self.connections.pop(connection.id, None) is not None:
                self.hub.connections.decrement()

    def _accept_loop(self):
        self.sock.settimeout(sockets.SOCKET_QUANTUM)
        while not self.closed:
            try:
                client, peer = self.sock.accept()
            except (TimeoutError, socket.timeout):
                continue
            except OSError as error:
                if not self.closed:
                    self.died = error
                    self.closed = True
                    self.incoming.wake()
                return
            self._admit(client, peer)

    def _admit(self, client, peer):
        over = self.hub.connections.increment() + 1 > self.numbers['max_connections'] or (
            self.connection_count() >= self.max_connections)
        if over:
            self.hub.connections.decrement()
            self.limit_total.increment()
            sockets.close(client)                    # сверх потолка — закрыть сразу (протокола нет, ответить нечем)
            return
        connection = TcpConnection(self.hub, client, (peer[0], peer[1]), self.numbers['idle_timeout'],
                                   self.owner_module, self.owner_execution, listener=self)
        with self._held():
            self.connections[connection.id] = connection
        self.hub.add(connection)
        if self.closed:
            connection.close()
            return
        self.incoming.post(connection)

    def close(self):
        """Перестать принимать; принятые и отданные соединения живут дальше (их владелец — тот же, сторож утечек
        закроет их с ним); принятые, но никому не отданные — закрываются."""
        self.closed = True
        sockets.close(self.sock)
        self.incoming.wake()
        self.hub.remove(self)
        for _took, connection in iter(self.incoming.try_take, (False, None)):
            connection.close()

    def force_close(self):
        self.close()


class TcpIterator:
    """Итератор (входящих у слушателя или чтения у соединения): ссылка на ресурс и признак «закрыт»."""

    def __init__(self, resource):
        self.resource = resource
        self.finished = False

    def alive(self):
        return not self.finished
