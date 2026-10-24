# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обвязка сокетов HTTP-сервера (арх net §10): слушатель с потоком приёма, поток на соединение, сессия = один
запрос. Протокол — либа `httpwire`; здесь только ввод-вывод и состояние.

Модель (ТЗ модуля net §6.2): блокирующие сокеты stdlib, поток слоя `sync/` на соединение; соединение проходит фазы
«читаю запрос → отдаю потребителю → пишу ответ → (keep-alive) снова читаю», конвейеризации запросов нет. Поток
соединения и пишет: в фазе ответа он не читает, `send` кладёт порцию в исходящую очередь сессии — отсюда честный
отчёт «сколько байт ждёт». Все ожидания — квантами `SOCKET_QUANTUM` с проверкой «ресурс жив» и сроков простоя: при
сроках 0 («без срока») поток всё равно просыпается каждый квант, вечного ожидания нет.

Сроки — по часам ОС (`time.monotonic`): это сроки внешнего мира, паузе мира не подчинены (арх net §8б)."""
import socket
import time

from modules.net.acts.resources import IDLE_QUANTUM
from modules.net.lib import httpwire
from sync.atomic import Atomic
from sync.base import holders_alive_sanity
from sync.locks import Lock
from sync.mailbox import Mailbox
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread

#: Квант блокирующих операций сокета и ожиданий потоков: 0,5 с — реакция на закрытие и сроки быстрее, чем человек
#: заметит, а простаивающее соединение просыпается дважды в секунду — копейки (принцип фоновой экономности 110 §0а).
SOCKET_QUANTUM = 0.5
#: Кусок чтения и порция тела, отдаваемая потребителю: 64 КБ — окно чтения сокета без лишних копий.
PIECE = 0x10000
#: Верхняя отметка исходящей очереди сессии: 1 МБ ≈ окно TCP быстрой сети ×8 — дальше копить незачем, `send` ждёт.
HIGH_WATER = 1 << 20
#: Потолок трейлеров `chunked` во входящем запросе — тот же порядок, что потолок заголовков (их дают числа слушателя).
#: Срок «вежливого» закрытия слушателя: живым ответам 5 с дописать текущую порцию, дальше — принудительно.
CLOSE_GRACE = 5.0

PHASE_READING = 'reading'
PHASE_BODY = 'body'
PHASE_ANSWERING = 'answering'


def _quick_response(status):
    """Ответ, который сервер шлёт сам (400 / 414 / 431 / 501 / 503 / 505): без тела, соединение закрывается."""
    return httpwire.build_response_head(status, (('Content-Length', '0'), ('Connection', 'close')),
                                        reason_text=httpwire.reason(status))


class _AnswerStarted(Exception):
    """Внутренний сигнал потока соединения: потребитель начал отвечать, пока читалось тело — тело дальше не читаем."""


class Item:
    """Элемент очереди слушателя: новый запрос (`request`) или порция тела (`body`) сессии."""

    __slots__ = ('kind', 'session', 'body', 'more')

    def __init__(self, kind, session, body, more):
        self.kind = kind
        self.session = session
        self.body = body
        self.more = more


class Session:
    """Один запрос и ответ на него. Между потоком соединения и телами актов — замок сессии (микросекунды)."""

    def __init__(self, connection, request, keep_alive):
        self.connection = connection
        self.request = request
        self.keep_alive = keep_alive
        self.talon = None
        self.taken = ManualResetEvent(f'net.session.{connection.id}.taken')
        self.outbox = Mailbox(f'net.session.{connection.id}.outbox', quantum=IDLE_QUANTUM)
        self.drained = Mailbox(f'net.session.{connection.id}.drained', quantum=IDLE_QUANTUM)
        self.queued = Atomic(0)
        self._lock = Lock(f'net.session.{connection.id}', floor_check=False)
        self.started = False             # голова ответа поставлена
        self.finished = False            # последняя порция поставлена
        self.chunked = False
        self.expected_length = None      # Content-Length ответа, если задан
        self.sent_length = 0
        self.body_done = False           # тело запроса дочитано
        self.closed = False
        self.ws = None                   # веб-сокет, которому отойдёт сокет после ответа 101 (`upgrade_ws`)

    def alive(self):
        return not self.closed and self.connection.alive()

    def enqueue(self, data, final):
        """Положить байты ответа в исходящую очередь; закрытая сессия — `BrokenPipeError` (ответ мира)."""
        with self._lock.held(holders_alive_sanity(self._lock)):
            if self.closed or not self.connection.alive():
                raise BrokenPipeError('клиента нет: сессия закрыта')
            if self.finished:
                raise BrokenPipeError('ответ уже завершён')
            self.started = True
            self.finished = final
            queued = self.queued.add(len(data)) + len(data) if data else self.queued.get()     # add — прежнее
        # Постановка — после замка сессии: у очереди свой замок, внешний по иерархии слоя (замок сессии — внутренний).
        # Порядок порций одной сессии — порядок дожданных `send` (контракт): два одновременных `send` не упорядочены.
        self.outbox.post((data, final))
        return queued

    def abort(self):
        """Закрыть сессию вместе с соединением (потребитель закрыл, срок записи вышел)."""
        self.closed = True
        self.connection.shutdown()
        self.drained.wake()


class Connection:
    """Принятое соединение и его поток."""

    def __init__(self, listener, sock, peer, connection_id):
        self.listener = listener
        self.sock = sock
        self.peer = peer
        self.id = connection_id
        self.phase = PHASE_READING
        self.session = None
        self.bytes_in = Atomic(0)
        self.bytes_out = Atomic(0)
        self._closing = False            # вежливое закрытие: дописать текущий ответ и уйти
        self._dead = False
        self._buffer = b''
        self.thread = None
        self.ws = None                   # сокет отдан веб-сокету: поток соединения ушёл, сокет живёт у него

    def alive(self):
        return not self._dead

    def request_close(self):
        """Вежливое закрытие: в фазе чтения — сразу; в фазе ответа — после последней порции; сокет отдан
        веб-сокету — закрыть его (ответа, после которого закрываться, у веб-сокета нет)."""
        if self.ws is not None:
            self.ws.force_close()
            return
        self._closing = True
        if self.phase != PHASE_ANSWERING:
            self.shutdown()
        elif self.session is not None:
            self.session.outbox.wake()

    def shutdown(self):
        """Разбудить поток соединения из любого потока: `shutdown` сокета — читающий и пишущий просыпаются сразу."""
        self._closing = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass                                # уже закрыт или разорван — будить некого

    # --- поток соединения ---

    def run(self):
        try:
            if self.listener.tls is not None:
                self._handshake()
            self._serve()
        except OSError:
            pass                                # обрыв, срок или закрытие — соединение кончилось, это ответ мира
        finally:
            self._dead = True
            session = self.session
            if session is not None:
                session.closed = True
                session.drained.wake()
                session.taken.set()
                if session.ws is not None and self.ws is None:
                    session.ws.fail()               # ответ 101 не ушёл — сокета веб-сокету не будет
            if self.ws is None:
                try:
                    self.sock.close()
                except OSError:
                    pass
                self.listener.forget(self)          # отданное веб-сокету соединение забудет он сам, закрываясь

    def _handshake(self):
        """TLS-рукопожатие в потоке соединения со сроком (не в потоке приёма: медленный клиент не держит приём
        остальных); битое — `OSError`, соединение закрывается."""
        self.sock.settimeout(self.listener.numbers['handshake_timeout'] or None)
        self.sock = self.listener.tls.wrap_socket(self.sock, server_side=True)

    def _serve(self):
        numbers = self.listener.numbers
        first = True
        while not self._closing and not self.listener.closed:
            request = self._read_head(numbers, first)
            first = False
            if request is None:
                return
            if not self._serve_request(request, numbers):
                return

    def _deadline(self, *seconds):
        limits = [value for value in seconds if value]
        return min(limits) if limits else None

    def _recv(self, idle):
        """Кусок от клиента; молчание дольше `idle` секунд (None — без срока) — `TimeoutError`; конец — b''."""
        self.sock.settimeout(SOCKET_QUANTUM)
        started = time.monotonic()
        while True:
            if self._closing and self.phase != PHASE_BODY:
                return b''
            try:
                data = self.sock.recv(PIECE)
            except (TimeoutError, socket.timeout):
                if self.phase == PHASE_BODY and self.session is not None and self.session.started:
                    raise _AnswerStarted() from None
                if idle is not None and time.monotonic() - started >= idle:
                    raise TimeoutError('клиент молчит дольше срока') from None
                continue
            self.bytes_in.add(len(data))
            return data

    def _send_all(self, data, idle):
        """Записать всё; ни байта к клиенту дольше `idle` секунд — `TimeoutError`."""
        self.sock.settimeout(SOCKET_QUANTUM)
        view = memoryview(data)
        last = time.monotonic()
        while view:
            try:
                sent = self.sock.send(view)
            except (TimeoutError, socket.timeout):
                if idle is not None and time.monotonic() - last >= idle:
                    raise TimeoutError('клиент не принимает дольше срока') from None
                continue
            self.bytes_out.add(sent)
            view = view[sent:]
            last = time.monotonic()

    def _read_head(self, numbers, first):
        self.phase = PHASE_READING
        idle = self._deadline(numbers['handshake_timeout'] if first else 0, numbers['inbound_idle_timeout'],
                              numbers['idle_timeout'])
        limit = numbers['max_request_line'] + numbers['max_header'] + 4
        while True:
            found = httpwire.find_head_end(self._buffer)
            if found is not None:
                end, size = found
                head, self._buffer = self._buffer[:end], self._buffer[end + size:]
                break
            if len(self._buffer) > limit:
                status = 414 if b'\n' not in self._buffer[:numbers['max_request_line'] + 2] else 431
                self._send_all(_quick_response(status), numbers['outbound_idle_timeout'] or None)
                return None
            data = self._recv(idle)
            if not data:
                return None
            self._buffer += data
        try:
            request = httpwire.parse_request_head(head, max_line=numbers['max_request_line'],
                                                  max_headers=numbers['max_header'])
            framing = httpwire.request_body_framing(request)
        except httpwire.RequestError as error:
            self._send_all(_quick_response(error.status), numbers['outbound_idle_timeout'] or None)
            return None
        return request, framing

    def _decoder(self, framing, numbers):
        kind, length = framing
        if kind == 'chunked':
            return httpwire.ChunkedDecoder(max_trailers=numbers['max_header'])
        return httpwire.LengthDecoder(length or 0)

    def _next_portion(self, decoder, idle):
        """Следующая порция тела (≤ PIECE) и признак «будет ещё»: что уже пришло — сразу, сокет читается не больше
        одного раза (потребитель не ждёт, пока наберётся полная порция)."""
        body = bytearray()
        while not decoder.done and len(body) < PIECE:
            if not self._buffer:
                if body:
                    break                            # уже есть что отдать — не ждать сокет
                data = self._recv(idle)
                if not data:
                    raise ConnectionResetError('клиент закрыл соединение посреди тела запроса')
                self._buffer = data
            piece, self._buffer = self._buffer[:PIECE - len(body)], self._buffer[PIECE - len(body):]
            out, rest, _done = decoder.feed(piece)
            body += out
            self._buffer = rest + self._buffer
        return bytes(body), not decoder.done

    def _serve_request(self, parsed, numbers):
        """Один запрос: отдать потребителю голову с первой порцией тела, порции по требованию, записать ответ.
        Возврат — можно ли читать следующий запрос по этому соединению."""
        request, framing = parsed
        decoder = self._decoder(framing, numbers)
        session = Session(self, request, httpwire.keep_alive(request) and not self._closing)
        self.session = session
        inbound = self._deadline(numbers['inbound_idle_timeout'], numbers['idle_timeout'])
        expect = request.headers.get('expect', '').strip().lower() == '100-continue'
        if decoder.done:
            first, more = b'', False
        elif expect and not self._buffer:
            first, more = b'', True                  # 100-continue: тело придёт, когда потребитель его попросит
        else:
            self.phase = PHASE_BODY
            first, more = self._next_portion(decoder, inbound)
        session.body_done = not more
        self.listener.post(Item('request', session, first, more))
        while more and not session.started and self.alive():
            if not self._wait_taken(session, numbers):
                return False
            if session.started:
                break                                # ответили раньше конца тела: тело дальше не читаем
            if expect:
                self._send_all(b'HTTP/1.1 100 Continue\r\n\r\n', numbers['outbound_idle_timeout'] or None)
                expect = False
            self.phase = PHASE_BODY
            try:
                portion, more = self._next_portion(decoder, inbound)
            except _AnswerStarted:
                break                                # ответ начат посреди тела: соединение закроется после него
            session.body_done = not more
            self.listener.post(Item('body', session, portion, more))
        self.phase = PHASE_ANSWERING
        if not self._write_answer(session, numbers):
            return False
        if session.ws is not None:
            self.ws = session.ws                     # ответ 101 записан: сокет и пришедшие следом байты — веб-сокету
            self.ws.attach(self.sock, self._buffer)
            self._buffer = b''
            return False
        self.session = None
        return session.keep_alive and session.body_done and not self._closing

    def _wait_taken(self, session, numbers):
        """Ждать, пока потребитель заберёт порцию (давление назад); молчание потребителя — срок к клиенту."""
        idle = self._deadline(numbers['outbound_idle_timeout'], numbers['idle_timeout'])
        started = time.monotonic()
        while self.alive() and not session.closed:
            if session.taken.try_wait_for(SOCKET_QUANTUM):
                session.taken.clear()
                return True
            if session.started:
                return True
            if idle is not None and time.monotonic() - started >= idle:
                return False
        return False

    def _write_answer(self, session, numbers):
        idle = self._deadline(numbers['outbound_idle_timeout'], numbers['idle_timeout'])
        last = time.monotonic()
        while True:
            took, item = session.outbox.try_take()
            if not took:
                if session.closed or not self.alive():
                    return False
                if self._closing and not session.started:
                    return False
                session.outbox.wait(lambda box: box.size() > 0 or session.closed, self.alive, SOCKET_QUANTUM)
                if idle is not None and time.monotonic() - last >= idle and session.outbox.size() == 0:
                    return False                     # ни байта к клиенту дольше срока
                continue
            data, final = item
            if data:
                self._send_all(data, idle)
                session.queued.add(-len(data))
                session.drained.wake()
            last = time.monotonic()
            if final:
                return True


class Listener:
    """Слушатель: сокет, поток приёма, очередь запросов потребителю, живые соединения."""

    def __init__(self, hub, sock, address, port, numbers, max_connections, owner_module, owner_activity, tls):
        self.hub = hub
        self.id = hub.next_id('http-listener')
        self.kind = 'http_server'
        self.sock = sock
        self.address = address
        self.port = port
        self.numbers = numbers
        self.max_connections = max_connections
        self.owner_module = owner_module
        self.owner_activity = owner_activity
        self.tls = tls
        self.incoming = Mailbox(f'net.listener.{self.id}.incoming', quantum=IDLE_QUANTUM)
        self.gone = Mailbox(f'net.listener.{self.id}.gone', quantum=IDLE_QUANTUM)
        self.connections = {}
        self._connections_lock = Lock(f'net.listener.{self.id}.connections', floor_check=False)
        self.closed = False
        self.died = None                 # ошибка сокета, убившая приём (не `close`)
        self.limit_hits = Atomic(0)      # с прошлого оповещения (обнуляет обёртка `accept.next`)
        self.limit_total = Atomic(0)     # за жизнь слушателя (статус для диагностики)
        self._sequence = Atomic(0)
        self.thread = None

    def alive(self):
        return not self.closed

    def start(self):
        self.thread = spawn_thread(self._accept_loop, sanity=self.alive, name=f'net-accept-{self.port}')

    def post(self, item):
        self.incoming.post(item)

    def forget(self, connection):
        with self._connections_lock.held(holders_alive_sanity(self._connections_lock)):
            if self.connections.pop(connection.id, None) is not None:
                self.hub.connections.decrement()
        self.gone.wake()

    def connection_count(self):
        with self._connections_lock.held(holders_alive_sanity(self._connections_lock)):
            return len(self.connections)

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
            self.limit_hits.increment()
            self.limit_total.increment()
            try:
                client.settimeout(SOCKET_QUANTUM)
                client.sendall(_quick_response(503))
            except OSError:
                pass
            client.close()
            return
        connection = Connection(self, client, (peer[0], peer[1]), f'{self.id}.{self._sequence.increment()}')
        with self._connections_lock.held(holders_alive_sanity(self._connections_lock)):
            self.connections[connection.id] = connection
        connection.thread = spawn_thread(connection.run, sanity=connection.alive, name=f'net-conn-{connection.id}')

    def close(self):
        """Перестать принимать: сокет слушателя закрыт, ждущие `accept.next` просыпаются с `done`."""
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)       # будит `accept` потока приёма сразу (Linux), порт свободен
        except OSError:
            pass                                      # не слушает или уже закрыт — будить некого
        try:
            self.sock.close()
        except OSError:
            pass
        self.incoming.wake()
        self.hub.remove(self)
        for _took, item in iter(self.incoming.try_take, (False, None)):
            item.session.abort()                     # запрос, никому не отданный, — закрыть
        with self._connections_lock.held(holders_alive_sanity(self._connections_lock)):
            connections = list(self.connections.values())
        for connection in connections:
            connection.request_close()

    def force_close(self):
        with self._connections_lock.held(holders_alive_sanity(self._connections_lock)):
            connections = list(self.connections.values())
        for connection in connections:
            connection.shutdown()


class AcceptIterator:
    """Итератор входящих: ссылка на слушатель (несколько итераторов делят одну очередь)."""

    def __init__(self, listener):
        self.listener = listener
        self.finished = False

    def alive(self):
        return not self.finished
