# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обвязка сокета веб-сокета (арх net §10 «net.ws.*»; ТЗ модуля net §6.5 «Веб-сокеты»): одна и та же для клиента
(`net.ws.connect`) и сервера (`net.http_server.upgrade_ws` — сокет передаёт поток соединения HTTP после ответа 101).
Протокол — `httpwire.ws`; здесь только ввод-вывод и состояние.

Чтение — один поток за раз (шаг в пуле от `recv.next`), квантами `SOCKET_QUANTUM` с проверкой «живо»: у веб-сокета
долгое молчание — норма (чат, поток событий), срока молчания на чтение нет. `ping` собеседника — `pong` сразу, из
читающего шага; `pong` — молча. Запись — под замком записи (кадр не рвётся чужим кадром): данные потребителя и ответы
на `ping`. Закрытие собеседником — ответный кадр закрытия и конец; нарушение протокола или сообщение сверх потолка —
наш кадр закрытия с кодом (1002 / 1007 / 1009) и конец. Сроки — по часам ОС (арх net §8б)."""
import collections
import os
import socket
import time

from kernel.acts.errors import ActRefusedValueError
from modules.net.acts.resources import IDLE_QUANTUM
from modules.net.lib import httpwire
from sync.base import deadline_sanity, holders_alive_sanity
from sync.locks import Lock
from sync.mailbox import Mailbox

#: Квант ожидания сокета, с: закрытие замечается быстро, простой почти не стоит процессора.
SOCKET_QUANTUM = 0.5
PIECE = 0x10000
#: Срок записи служебного кадра (pong, закрытие), с: кадр до 127 байт — секунды с большим запасом.
CONTROL_DEADLINE = 5.0
#: Секунды сверх срока записи на ожидание замка записи и шаг: сначала срабатывает сам сокет.
STEP_MARGIN = 9
ABNORMAL = 1006                  # только наружу: соединение оборвано без кадра закрытия (RFC 6455 §7.1.5)

KIND_TEXT = 'text'
KIND_BINARY = 'binary'


class WebSocket:
    """Открытый веб-сокет; `role` — `client` (кадры маскирует) или `server` (ждёт маскированные)."""

    kind = 'ws'

    def __init__(self, hub, role, max_message, owner_module, owner_activity, connection=None):
        self.hub = hub
        self.id = hub.next_id('ws')
        self.role = role
        self.owner_module = owner_module
        self.owner_activity = owner_activity
        self.connection = connection             # соединение HTTP-сервера, отдавшее сокет (для счёта потолка)
        self.sock = None
        self.attached = Mailbox(f'net.ws.{self.id}.attached', quantum=IDLE_QUANTUM)
        self.closed = False
        self.close_sent = False
        self.reading = False
        self._initial = b''
        self._reader = httpwire.ws.MessageReader(expect_masked=role == 'server', max_message=max_message)
        self._events = collections.deque()
        self._lock = Lock(f'net.ws.{self.id}', floor_check=False)
        self._write_lock = Lock(f'net.ws.{self.id}.write', floor_check=False)

    def alive(self):
        return not self.closed

    def is_attached(self):
        return self.sock is not None

    def _held(self):
        return self._lock.held(holders_alive_sanity(self._lock))

    def attach(self, sock, initial=b''):
        """Сокет готов (рукопожатие прошло); `initial` — байты, пришедшие вслед за рукопожатием."""
        self.sock = sock
        self._initial = bytes(initial)
        self.attached.wake()

    def fail(self):
        """Сокет не достался (соединение умерло до ответа 101)."""
        self.closed = True
        self.attached.wake()
        self.hub.remove(self)

    # --- запись ---

    def _write(self, opcode, payload, timeout):
        mask = os.urandom(4) if self.role == 'client' else None
        frame = httpwire.ws.build_frame(opcode, payload, mask_key=mask)
        sanity = deadline_sanity(timeout + STEP_MARGIN, time.monotonic) if timeout else self.alive
        with self._write_lock.held(sanity):
            self.sock.settimeout(timeout or None)
            self.sock.sendall(frame)

    def send(self, data, kind, timeout):
        if self.closed or self.close_sent:
            raise ConnectionAbortedError('веб-сокет закрыт')
        if kind == KIND_TEXT:
            if not isinstance(data, str):
                raise ActRefusedValueError('текстовое сообщение — строка')
            opcode, payload = httpwire.ws.OP_TEXT, data.encode('utf-8')
        elif kind == KIND_BINARY:
            if not isinstance(data, (bytes, bytearray)):
                raise ActRefusedValueError('двоичное сообщение — байты')
            opcode, payload = httpwire.ws.OP_BINARY, bytes(data)
        else:
            raise ActRefusedValueError(f'вид сообщения — text / binary, получено {kind!r}')
        try:
            self._write(opcode, payload, timeout)
        except OSError:
            if self.closed:
                raise ConnectionAbortedError('веб-сокет закрыт, пока шла запись') from None
            raise

    def _send_close(self, code, reason):
        """Наш кадр закрытия, если ещё не слали; ошибка записи — собеседника уже нет, закрываемся всё равно."""
        with self._held():
            if self.close_sent:
                return
            self.close_sent = True
        payload = httpwire.ws.close_payload(code, reason) if code != httpwire.ws.CLOSE_NO_STATUS else b''
        try:
            self._write(httpwire.ws.OP_CLOSE, payload, CONTROL_DEADLINE)
        except OSError:
            pass                                 # собеседника уже нет — закрываемся без вежливости

    # --- чтение ---

    def receive(self):
        """Следующее сообщение → `{kind, data, done}`; конец — `{kind: None, data: b'', done: True, code, reason}`."""
        with self._held():
            if self.closed:
                raise ConnectionAbortedError('веб-сокет закрыт')
            if self.reading:
                raise ActRefusedValueError('веб-сокет уже читается другим вызовом next')
            self.reading = True
        try:
            return self._receive()
        except OSError:
            if self.closed:
                raise ConnectionAbortedError('веб-сокет закрыт, пока шло чтение') from None
            raise
        finally:
            with self._held():
                self.reading = False

    def _receive(self):
        while True:
            while self._events:
                event = self._events.popleft()
                kind = event[0]
                if kind == 'ping':
                    self._write(httpwire.ws.OP_PONG, event[1], CONTROL_DEADLINE)
                elif kind in (KIND_TEXT, KIND_BINARY):
                    return {'kind': kind, 'data': event[1], 'done': False}
                elif kind == 'close':
                    _kind, code, reason = event
                    self._send_close(code if code != httpwire.ws.CLOSE_NO_STATUS else httpwire.ws.CLOSE_NORMAL,
                                     '')
                    self._shutdown()
                    return self._end(code, reason)
            data = self._initial
            self._initial = b''
            if not data:
                data = self._recv()
                if not data:
                    if self.closed:
                        # Закрыли мы сами: `shutdown` своего сокета будит чтение «концом» — это не обрыв собеседником.
                        raise ConnectionAbortedError('веб-сокет закрыт, пока шло чтение')
                    self._shutdown()
                    return self._end(ABNORMAL, 'соединение оборвано без кадра закрытия')
            try:
                self._events.extend(self._reader.feed(data))
            except httpwire.ws.WsError as error:
                self._send_close(error.code, error.detail[:40])
                self._shutdown()
                return self._end(error.code, error.detail)

    def _recv(self):
        self.sock.settimeout(SOCKET_QUANTUM)
        while True:
            try:
                return self.sock.recv(PIECE)
            except (TimeoutError, socket.timeout):
                if self.closed:
                    raise ConnectionAbortedError('веб-сокет закрыт, пока шло чтение') from None

    @staticmethod
    def _end(code, reason):
        return {'kind': None, 'data': b'', 'done': True, 'code': code, 'reason': reason}

    # --- закрытие ---

    def _shutdown(self):
        with self._held():
            if self.closed:
                return
            self.closed = True
        sock = self.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass                             # уже разорван — будить некого
            try:
                sock.close()
            except OSError:
                pass
        self.attached.wake()
        self.hub.remove(self)
        if self.connection is not None:
            self.connection.listener.forget(self.connection)

    def close(self, code=httpwire.ws.CLOSE_NORMAL, reason=''):
        """Вежливо: наш кадр закрытия и конец (ответного кадра не ждём — читающий шаг, если есть, просыпается)."""
        if self.sock is not None and not self.closed:
            self._send_close(code, reason)
        self._shutdown()

    def force_close(self):
        self._shutdown()


class WsIterator:
    """Итератор приёма сообщений веб-сокета."""

    def __init__(self, ws):
        self.ws = ws
        self.finished = False

    def alive(self):
        return not self.finished
