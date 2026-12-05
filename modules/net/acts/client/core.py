# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обвязка сокетов HTTP-клиента (арх net §10; ТЗ модуля net §6.5 «HTTP-клиент»): подключение (напрямую, через прокси
HTTP, туннелем `CONNECT`, TLS), обмен «запрос → голова ответа», чтение тела порциями, пул простаивающих соединений.
Протокол — либа `httpwire`; здесь только ввод-вывод и состояние.

Все функции блокирующие: тело акта зовёт их в пуле потоков слоя (`run_blocking`) с дедлайном. Вечного чтения нет: у
сокета срок подключения на подключение (TCP, `CONNECT`, рукопожатие TLS) и срок молчания сети на каждую операцию после.
Закрыть из другого потока (`finish` при висящем `next`, сторож утечек) — `shutdown` сокета: читающий просыпается сразу.

Сроки — по часам ОС (`time.monotonic`): это сроки внешнего мира, паузе мира не подчинены (арх net §8б)."""
import select
import socket
import ssl
import time

from kernel.acts.errors import ActRefusedValueError
from modules.net.acts import sockets
from modules.net.acts.resource import ROLE_RESPONSE, Resource
from modules.net.acts.sockets import PIECE
from modules.net.lib import httpwire
from sync.base import holders_alive_sanity
from sync.locks import Lock



class ResponseTooLargeError(OSError):
    """Тело ответа больше потолка в память: отказ, не усечение (`general-coding` §4.2) — ответ мира, как обрыв."""


class ProxyRefusedError(ConnectionRefusedError):
    """Прокси не открыл туннель `CONNECT` (код ответа — в тексте)."""


class StaleConnectionError(ConnectionResetError):
    """Соединение закрыто собеседником до первого байта ответа. У соединения из пула это «сервер закрыл простаивающее»
    — запрос он не обрабатывал, и повтор на новом соединении законен (ТЗ модуля net Р13)."""


def classify_failure(error):
    """Attach the portable HTTP failure category while preserving the original OSError and errno."""
    for category, error_type in (
        ('certificate', ssl.SSLCertVerificationError), ('tls', ssl.SSLError),
        ('dns', socket.gaierror), ('size', ResponseTooLargeError),
    ):
        if isinstance(error, error_type):
            error.net_http_failure = category
            return


class Target:
    """Куда идёт запрос: схема, хост, порт, цель в строке запроса, поле `Host`, прокси `(хост, порт, авторизация)`;
    `tunnel` — через прокси только туннелем `CONNECT` и для открытого HTTP (веб-сокет: прокси не видит кадров)."""

    __slots__ = ('scheme', 'host', 'port', 'target', 'authority', 'proxy', 'key', 'tunnel')

    def __init__(self, scheme, host, port, target, authority, proxy, tunnel=False):
        self.tunnel = tunnel
        self.scheme = scheme
        self.host = host
        self.port = port
        self.target = target
        self.authority = authority
        self.proxy = proxy
        proxy_name = f'{proxy[0]}:{proxy[1]}' if proxy else ''
        self.key = httpwire.pool.pool_key(scheme, host, port, proxy_name)


def socket_timeout(idle, deadline):
    """Bound each socket operation by both its idle timeout and the transfer deadline."""
    if deadline is None:
        return idle
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError('HTTP transfer deadline expired')
    return min(idle, left) if idle else left


class Wire:
    """Сокет с буфером принятого. `received` — пришёл ли хоть байт ответа на текущий запрос."""

    __slots__ = ('sock', 'key', 'buffer', 'idle_since', 'received', '_closed', 'deadline', 'idle_timeout')

    def __init__(self, sock, key):
        self.sock = sock
        self.deadline = self.idle_timeout = None
        self.key = key
        self.buffer = bytearray()
        self.idle_since = 0.0
        self.received = False
        self._closed = False

    def limit_operation(self):
        if self.deadline is not None:
            self.sock.settimeout(socket_timeout(self.idle_timeout, self.deadline))

    def send_all(self, data):
        self.limit_operation()
        self.sock.sendall(data)

    def fill(self):
        """Дочитать в буфер, что пришло; `False` — собеседник закрыл соединение."""
        self.limit_operation()
        data = self.sock.recv(PIECE)
        if not data:
            return False
        self.received = True
        self.buffer += data
        return True

    def take(self):
        data = bytes(self.buffer)
        self.buffer.clear()
        return data

    def idle_alive(self):
        """Простаивающее соединение годно: сокет не читаем (читаемый простаивающий — закрыт собеседником или прислал
        лишнее) и в буфере ничего не осталось."""
        if self._closed or self.buffer:
            return False
        if isinstance(self.sock, ssl.SSLSocket) and self.sock.pending():
            return False
        try:
            readable, _writable, _broken = select.select([self.sock], [], [], 0)
        except (OSError, ValueError):
            return False
        return not readable

    def close(self):
        """Закрыть из любого потока: `shutdown` будит того, кто читает; повтор — без эффекта."""
        if self._closed:
            return
        self._closed = True
        sockets.close(self.sock)


def _read_head(wire, *, max_line, max_header, collected=None):
    """Голова ответа из буфера и сокета → байты головы без пустой строки; остаток — в буфере."""
    ceiling = max_line + max_header + 4
    while True:
        found = httpwire.find_head_end(wire.buffer)
        if found is not None:
            end, size = found
            if collected is not None:
                if len(collected) + end + size > ceiling:
                    raise ResponseTooLargeError('Response header blocks exceed the configured limit')
                collected.extend(memoryview(wire.buffer)[:end + size])
            head = bytes(wire.buffer[:end])
            del wire.buffer[:end + size]
            return head
        if len(wire.buffer) > ceiling:
            raise httpwire.ProtocolError(f'голова ответа больше {ceiling} байт')
        if not wire.fill():
            if not wire.received:
                raise StaleConnectionError('собеседник закрыл соединение, не ответив')
            raise httpwire.ProtocolError('соединение закрыто посреди головы ответа')


def read_response_head(wire, numbers, collected=None):
    """Голова ответа из соединения (промежуточные 1xx, кроме 101, пропускаются) → разобранный ответ."""
    while True:
        head = _read_head(wire, max_line=numbers['max_line'], max_header=numbers['max_header'], collected=collected)
        response = httpwire.parse_response_head(head, max_line=numbers['max_line'], max_headers=numbers['max_header'])
        if not (100 <= response.status < 200) or response.status == 101:
            return response


def tls_context(numbers):
    """Контекст TLS клиента: проверка сертификата и имени — как `ssl.create_default_context`; шифры TLS 1.2 и
    ALPN — из настроек (`[client].tls_ciphers`, `tls_alpn`; решения владельца 09.11: говорить, как браузер). Строка
    шифров, из которой OpenSSL ничего не выбрал, — `ssl.SSLError` с именем настройки (ответ мира `OSError`: оператор
    увидит его в отказе запроса)."""
    context = ssl.create_default_context()
    ciphers = numbers.get('tls_ciphers') or ''
    if ciphers:
        try:
            context.set_ciphers(ciphers)
        except ssl.SSLError as error:
            raise ssl.SSLError(f'настройка net [client].tls_ciphers не дала ни одного шифра: {ciphers[:200]!r}') \
                from error
    alpn = list(numbers.get('tls_alpn') or ())
    if alpn:
        context.set_alpn_protocols(alpn)
    return context


def open_socket(target, numbers):
    """Сокет до поставщика без TLS: напрямую или туннелем `CONNECT` через прокси (HTTPS и `tunnel`) → `Wire`. Общий
    для TLS stdlib (`connect`) и TLS «как Chrome» (`chrome.py`): прокси видит только хост и порт."""
    address = (target.proxy[0], target.proxy[1]) if target.proxy else (target.host, target.port)
    deadline = numbers.get('deadline')
    timeout = numbers['connect_timeout']
    phase_end = numbers.get('connect_deadline')
    if phase_end is not None:
        deadline = min(deadline, phase_end) if deadline is not None else phase_end
    sock = socket.create_connection(address, timeout=socket_timeout(timeout, deadline))
    wire = Wire(sock, target.key)
    wire.deadline, wire.idle_timeout = deadline, timeout
    try:
        if target.proxy and (target.scheme == 'https' or target.tunnel):
            wire.send_all(httpwire.proxy.connect_request(target.host, target.port, target.proxy[2]))
            head = _read_head(wire, max_line=numbers['max_line'], max_header=numbers['max_header'])
            response = httpwire.parse_response_head(head, max_line=numbers['max_line'],
                                                    max_headers=numbers['max_header'])
            if not 200 <= response.status < 300:
                raise ProxyRefusedError(f'прокси {address[0]}:{address[1]} не открыл туннель: {response.status} '
                                        f'{response.reason}')
            if wire.buffer:
                raise httpwire.ProtocolError('прокси прислал данные до начала туннеля')
            wire.received = False
    except BaseException:
        wire.close()
        raise
    return wire


def connect(target, numbers):
    """Новое соединение к поставщику: напрямую или через прокси; HTTPS через прокси — туннель `CONNECT`, TLS — до
    самого поставщика (прокси видит только хост и порт)."""
    wire = open_socket(target, numbers)
    try:
        if target.scheme == 'https':
            wire.limit_operation()
            wire.sock = tls_context(numbers).wrap_socket(wire.sock, server_hostname=target.host)
    except BaseException:
        wire.close()
        raise
    return wire


class Pool:
    """Простаивающие соединения по ключу (схема, хост, порт, прокси). Правила — `httpwire.pool`; здесь хранилище.
    Замок держится микросекунды — только над словарём; сокеты закрываются вне замка."""

    def __init__(self):
        self._idle = {}
        self._lock = Lock('net.client.pool', floor_check=False)

    def _held(self):
        return self._lock.held(holders_alive_sanity(self._lock))

    def take(self, key, idle_seconds):
        """Свежее живое соединение из пула или `None`; несвежие и мёртвые по пути закрываются."""
        now = time.monotonic()
        dead = []
        found = None
        with self._held():
            wires = self._idle.get(key, [])
            while wires and found is None:
                wire = wires.pop()                   # последнее положенное — самое свежее
                if httpwire.pool.fresh(wire.idle_since, now, idle_seconds) and wire.idle_alive():
                    found = wire
                else:
                    dead.append(wire)
            if not wires:
                self._idle.pop(key, None)
        for wire in dead:
            wire.close()
        return found

    def put(self, wire, max_idle):
        """Вернуть соединение; сверх `max_idle` на ключ — закрыть самое старое."""
        wire.idle_since = time.monotonic()
        wire.received = False
        extra = []
        with self._held():
            wires = self._idle.setdefault(wire.key, [])
            wires.append(wire)
            while len(wires) > max_idle:
                extra.append(wires.pop(0))
        for old in extra:
            old.close()

    def size(self):
        with self._held():
            return sum(len(wires) for wires in self._idle.values())

    def clear(self):
        with self._held():
            wires = [wire for group in self._idle.values() for wire in group]
            self._idle.clear()
        for wire in wires:
            wire.close()
        return len(wires)


class Exchange(Resource):
    """Обмен «запрос → ответ» и чтение тела: живой ресурс `net` (владелец — вызывающий `stream.begin`).

    Состояние меняется под замком на микросекунды; ввод-вывод — вне замка. Читает один поток за раз (второй `next` при
    висящем первом — отказ); `finish`/`close` из другого потока закрывает сокет и будит читающего."""

    domain = 'http_client'
    role = ROLE_RESPONSE

    def __init__(self, hub, method, target, numbers, owner_module=None, owner_execution=None):
        super().__init__(hub, 'http-client', owner_module, owner_execution)
        self.method = method
        self.target = target
        self.numbers = numbers
        self.wire = None
        self.response = None
        self.head_bytes = None
        self.framing = None
        self.decoder = None
        self.done = False
        self.reading = False
        self.closed = False
        self._lock = Lock(f'net.client.{self.id}', floor_check=False)

    def _held(self):
        return self._lock.held(holders_alive_sanity(self._lock))

    # --- запрос ---

    def perform(self, head, body, pool):
        """Отправить запрос и прочитать голову ответа (промежуточные 1xx пропускаются). Соединение — из пула или новое;
        соединение из пула, закрытое сервером до первого байта ответа, — повтор на новом, до `stale_retries` раз."""
        numbers = self.numbers
        retries = numbers['stale_retries']
        wire = pool.take(self.target.key, numbers['pool_idle'])
        while True:
            reused = wire is not None
            if wire is None:
                wire = connect(self.target, numbers)
            self._attach(wire)
            try:
                wire.deadline, wire.idle_timeout = numbers.get('deadline'), numbers['timeout']
                wire.sock.settimeout(socket_timeout(wire.idle_timeout, wire.deadline))
                wire.send_all(head + body)
                response = self._read_final_head(wire)
            except (StaleConnectionError, BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                stale = not wire.received
                wire.close()
                if self.closed:
                    raise ConnectionAbortedError('обмен закрыт, пока шёл запрос') from None
                if reused and stale and retries > 0:
                    retries -= 1
                    wire = None
                    continue
                raise
            except BaseException:
                wire.close()
                raise
            break
        framing, length = httpwire.response_body_framing(self.method, response)
        self.response = response
        self.framing = framing
        if framing == 'length':
            self.decoder = httpwire.LengthDecoder(length)
            self.done = length == 0
        elif framing == 'chunked':
            self.decoder = httpwire.ChunkedDecoder(max_trailers=numbers['max_header'])
        elif framing == 'none':
            self.done = True
        return response

    def _attach(self, wire):
        with self._held():
            closed = self.closed
            if not closed:
                self.wire = wire
        if closed:
            wire.close()
            raise ConnectionAbortedError('обмен закрыт до отправки запроса')

    def _read_final_head(self, wire):
        return read_response_head(wire, self.numbers, self.head_bytes)

    # --- тело ---

    def read_piece(self):
        """Следующая порция тела → `(данные, конец)`; данные — как пришли, не больше куска чтения."""
        with self._held():
            if self.closed:
                raise ConnectionAbortedError('ответ закрыт')
            if self.reading:
                raise ActRefusedValueError('тело ответа уже читается другим вызовом next')
            self.reading = True
        try:
            return self._read_piece()
        except OSError:
            if self.closed:
                raise ConnectionAbortedError('ответ закрыт, пока шло чтение') from None
            raise
        finally:
            with self._held():
                self.reading = False

    def _read_piece(self):
        wire = self.wire
        while not self.done:
            data = wire.take()
            if not data:
                if not wire.fill():
                    if self.framing == 'close':
                        self.done = True
                        return b'', True
                    raise httpwire.ProtocolError('соединение закрыто посреди тела ответа')
                data = wire.take()
            if self.framing == 'close':
                return data, False
            out, rest, finished = self.decoder.feed(data)
            if rest:
                wire.buffer[:0] = rest
            if finished:
                self.done = True
            if out or finished:
                return bytes(out), self.done
        return b'', True

    # --- конец ---

    def finish(self, pool):
        """Ответ дочитан и соединение можно держать — в пул; иначе закрыть. → вернулось ли в пул."""
        with self._held():
            if self.closed:
                return False
            self.closed = True
            wire = self.wire
            keep = (wire is not None and not self.reading and self.response is not None
                    and httpwire.pool.reusable(self.response, self.framing, self.done) and not wire.buffer)
        if wire is None:
            return False
        if keep:
            pool.put(wire, self.numbers['pool_max_idle'])
            return True
        wire.close()
        return False

    def close(self):
        """Закрыть из любого потока (сторож утечек, отмена): соединение не возвращается в пул."""
        with self._held():
            self.closed = True
            wire = self.wire
        if wire is not None:
            wire.close()

    force_close = close
