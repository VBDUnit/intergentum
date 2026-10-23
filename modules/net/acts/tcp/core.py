# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обвязка сокетов TCP (арх net §10 «net.tcp.*»; ТЗ модуля net §6.5 «TCP»): сырые байты без протокола — соединение
(исходящее или принятое), слушатель с потоком приёма, итераторы входящих и чтения.

Модель — как у HTTP (ТЗ §6.2): блокирующие сокеты stdlib; поток приёма слушателя — поток слоя `sync/`; чтение и
запись соединения — шаги в пуле (`run_blocking`) от тела акта. Вечного ожидания нет: сокет ждёт квантами
`SOCKET_QUANTUM` и между квантами проверяет «соединение живо» и срок молчания. Закрыть из другого потока —
`shutdown`: читающий просыпается сразу. Сроки — по часам ОС: это сроки внешнего мира (арх net §8б)."""
import socket
import time

from kernel.acts.errors import ActRefusedValueError
from modules.net.acts.resources import IDLE_QUANTUM
from sync.atomic import Atomic
from sync.base import holders_alive_sanity
from sync.locks import Lock
from sync.mailbox import Mailbox
from sync.threads import spawn_thread

#: Квант ожидания сокета, с: между квантами — проверка «живо» и срока; полсекунды — закрытие замечается быстро, а
#: простой почти не стоит процессора.
SOCKET_QUANTUM = 0.5
#: Порция чтения: 64 КБ — окно чтения сокета без лишних копий.
PIECE = 0x10000


def _shutdown(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass                                             # уже разорван — будить некого
    try:
        sock.close()
    except OSError:
        pass


class TcpConnection:
    """Соединение: чтение порциями, запись целиком, закрытие из любого потока. `idle_timeout` — срок молчания на
    операцию (0 — без срока: ожидание квантами, пока соединение живо)."""

    kind = 'tcp'

    def __init__(self, hub, sock, peer, idle_timeout, owner_module, owner_activity, listener=None):
        self.hub = hub
        self.id = hub.next_id('tcp')
        self.sock = sock
        self.peer = peer
        self.idle_timeout = idle_timeout
        self.owner_module = owner_module
        self.owner_activity = owner_activity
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
            started = time.monotonic()
            self.sock.settimeout(SOCKET_QUANTUM)
            while True:
                try:
                    data = self.sock.recv(PIECE)
                except (TimeoutError, socket.timeout):
                    if self.closed:
                        raise ConnectionAbortedError('соединение закрыто, пока шло чтение') from None
                    if self.idle_timeout and time.monotonic() - started > self.idle_timeout:
                        raise TimeoutError(f'собеседник молчит дольше {self.idle_timeout} с') from None
                    continue
                except OSError:
                    if self.closed:
                        raise ConnectionAbortedError('соединение закрыто, пока шло чтение') from None
                    raise
                if not data:
                    if self.closed:
                        # Закрыли мы сами: `shutdown` своего сокета будит чтение «концом» — это не конец передачи.
                        raise ConnectionAbortedError('соединение закрыто, пока шло чтение')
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
        _shutdown(self.sock)
        self.hub.remove(self)
        if self.listener is not None:
            self.listener.forget(self)

    force_close = close


class TcpListener:
    """Слушатель: сокет, поток приёма, очередь принятых соединений потребителю."""

    kind = 'tcp'

    def __init__(self, hub, sock, address, port, numbers, max_connections, owner_module, owner_activity):
        self.hub = hub
        self.id = hub.next_id('tcp-listener')
        self.sock = sock
        self.address = address
        self.port = port
        self.numbers = numbers
        self.max_connections = max_connections
        self.owner_module = owner_module
        self.owner_activity = owner_activity
        self.tls = None
        self.incoming = Mailbox(f'net.tcp.{self.id}.incoming', quantum=IDLE_QUANTUM)
        self.connections = {}
        self._connections_lock = Lock(f'net.tcp.{self.id}.connections', floor_check=False)
        self.closed = False
        self.died = None
        self.limit_total = Atomic(0)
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
        self.sock.settimeout(SOCKET_QUANTUM)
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
            _shutdown(client)                            # сверх потолка — закрыть сразу (протокола нет, ответить нечем)
            return
        connection = TcpConnection(self.hub, client, (peer[0], peer[1]), self.numbers['idle_timeout'],
                                   self.owner_module, self.owner_activity, listener=self)
        with self._held():
            self.connections[connection.id] = connection
        self.hub.add(connection)
        self.incoming.post(connection)

    def close(self):
        """Перестать принимать; принятые и отданные соединения живут дальше (их владелец — тот же, сторож утечек
        закроет их с ним); принятые, но никому не отданные — закрываются."""
        self.closed = True
        _shutdown(self.sock)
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
