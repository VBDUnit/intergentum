# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Транспорт тел актов инференса (ТЗ 2.2 §2.1; ТЗ модуля net §7): HTTP/1.1 поверх копии общей либы `httpwire`
(протокол без ввода-вывода; оригинал — у модуля `net`) и сокетов stdlib. Открыть запрос, прочитать ответ строками
(поток SSE), кусками или целиком, закрыть или вернуть соединение в пул. Все функции блокирующие — тело акта зовёт их в
пуле потоков слоя (`run_blocking`), ожидание держит дедлайн; вечного чтения нет: у сокета срок подключения на
подключение и срок чтения на каждую операцию после (движку нужно время на разбор промпта до первых заголовков ответа).
Закрытие из другого потока (`abort`, «достаточно» провайдеру) — `shutdown` сокета: читающий просыпается сразу.

Ответ мира — `OSError`: отказ соединения, сброс, срок; битый ответ (`httpwire.ProtocolError`) — `ConnectionError`,
для политики ретрая это обрыв сети.

Прокси (вердикт 6 (б) к отчёту второй половины 2.2): адрес — прокси провайдера, иначе окружение процесса
(`HTTPS_PROXY` / `HTTP_PROXY`, исключения `NO_PROXY`). HTTP идёт к прокси с полным адресом в строке запроса, HTTPS —
туннелем `CONNECT` (TLS — до самого поставщика); пользователь и пароль в адресе прокси — `Proxy-Authorization: Basic`.

Пул (ТЗ модуля net §7 п.2): простаивающие соединения к провайдеру по правилам `httpwire.pool` — в карантине модуля;
дочитанный ответ возвращает соединение, соединение из пула, закрытое сервером до первого байта ответа, — повтор на
новом. Выгрузка модуля закрывает пул приватным актом `inference.transport.release`."""
import os
import select
import socket
import ssl
import time
import urllib.parse

from modules.inference.lib import httpwire
from sync.base import holders_alive_sanity
from sync.locks import Lock

SCHEMES = {'http': 80, 'https': 443}
#: Кусок чтения сокета: 64 КБ — окно чтения без лишних копий.
PIECE = 0x10000
#: Потолки головы ответа: строка статуса и поля — как у стоковых серверов (8 и 64 КБ); больше — битый ответ.
MAX_STATUS_LINE = 8 * 1024
MAX_HEADER = 64 * 1024
#: Ключ пула в карантине модуля.
POOL_KEY = 'inference.transport.pool'
#: Простаивающих соединений на провайдера: генерации одного агента идут по одной, параллельно — агенты; четыре
#: соединения в запасе покрывают типовую комнату, остальные открываются заново.
POOL_MAX_IDLE = 4
#: Простой в пуле, с: меньше типовых 60 с keep-alive серверов (nginx — 75, облака — 60), чтобы не взять соединение,
#: которое сервер вот-вот закроет.
POOL_IDLE_SECONDS = 50.0
#: Повтор на несвежем соединении из пула — один: сервер, закрывший простаивающее, запрос не обрабатывал.
STALE_RETRIES = 1


class ResponseTooLargeError(OSError):
    """Ответ мира больше потолка в память (тело целиком или строка потока): отказ, не усечение (`general-coding`
    §4.2). Для вызывающего — сбой ответа мира, как обрыв."""


class ProxyTunnelError(ConnectionError):
    """Прокси не открыл туннель `CONNECT` (код — в тексте): сбой сети, не «сервер не запущен»."""


class _StaleError(ConnectionResetError):
    """Собеседник закрыл соединение, не прислав ни байта ответа."""


class Pool:
    """Простаивающие соединения по ключу (схема, хост, порт, прокси). Замок держится микросекунды — только над
    словарём; сокеты закрываются вне замка."""

    def __init__(self):
        self._idle = {}
        self._lock = Lock('inference.transport.pool', floor_check=False)

    def _held(self):
        return self._lock.held(holders_alive_sanity(self._lock))

    def take(self, key):
        now = time.monotonic()
        dead = []
        found = None
        with self._held():
            sockets = self._idle.get(key, [])
            while sockets and found is None:
                sock, since = sockets.pop()
                if httpwire.pool.fresh(since, now, POOL_IDLE_SECONDS) and _idle_alive(sock):
                    found = sock
                else:
                    dead.append(sock)
            if not sockets:
                self._idle.pop(key, None)
        for sock in dead:
            _close(sock)
        return found

    def put(self, key, sock):
        extra = []
        with self._held():
            sockets = self._idle.setdefault(key, [])
            sockets.append((sock, time.monotonic()))
            while len(sockets) > POOL_MAX_IDLE:
                extra.append(sockets.pop(0)[0])
        for sock in extra:
            _close(sock)

    def clear(self):
        with self._held():
            sockets = [sock for group in self._idle.values() for sock, _since in group]
            self._idle.clear()
        for sock in sockets:
            _close(sock)
        return len(sockets)


def pool_of(quarantine):
    """Пул модуля из карантина (заводится при первом обращении)."""
    return quarantine.get_or_add(POOL_KEY, Pool)


def _idle_alive(sock):
    """Простаивающий сокет годен: не читаем (читаемый простаивающий — закрыт собеседником или прислал лишнее)."""
    if isinstance(sock, ssl.SSLSocket) and sock.pending():
        return False
    try:
        readable, _writable, _broken = select.select([sock], [], [], 0)
    except (OSError, ValueError):
        return False
    return not readable


def _close(sock):
    """Закрыть из любого потока: `shutdown` будит того, кто читает; повтор — без эффекта."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass                                             # уже закрыт или разорван — будить некого
    sock.close()


class Opened:
    """Открытый ответ: статус, заголовки, чтение строками / кусками / целиком, закрытие из любого потока."""

    __slots__ = ('_sock', '_key', '_buffer', '_decoder', '_framing', '_response', '_lines', '_closed', 'done',
                 'status', 'headers')

    def __init__(self, sock, key, buffer, response, framing, decoder):
        self._sock = sock
        self._key = key
        self._buffer = buffer
        self._response = response
        self._framing = framing
        self._decoder = decoder
        self._lines = None
        self._closed = False
        self.done = framing == 'none' or (framing == 'length' and decoder.done)
        self.status = response.status
        self.headers = dict(response.headers)

    def read_piece(self, size=PIECE):
        """Следующий кусок тела (как пришёл, не больше куска чтения сокета); пустые байты — тело кончилось."""
        while not self.done:
            if self._buffer:
                data = bytes(self._buffer)
                self._buffer.clear()
            else:
                data = self._sock.recv(PIECE)
                if not data:
                    if self._framing == 'close':
                        self.done = True
                        return b''
                    raise httpwire.ProtocolError('соединение закрыто посреди тела ответа')
            if self._framing == 'close':
                return data
            out, rest, finished = self._decoder.feed(data)
            if rest:
                self._buffer[:0] = rest
            self.done = finished
            if out:
                return bytes(out)
        return b''

    def read_line(self, limit):
        """Строка потока без перевода строки; `None` — поток кончился; длиннее `limit` байт — отказ."""
        if self._lines is None:
            self._lines = ([], httpwire.LineSplitter(limit))
        ready, splitter = self._lines
        try:
            while not ready:
                piece = self.read_piece()
                if not piece:
                    tail = splitter.finish()
                    return None if tail is None else tail.decode('utf-8', errors='replace')
                ready.extend(splitter.feed(piece))
        except httpwire.LineTooLongError as error:
            raise ResponseTooLargeError(str(error)) from None
        return ready.pop(0).decode('utf-8', errors='replace')

    def read_head(self, size):
        """Не больше `size` байт тела — начало ответа с кодом ошибки (не данные: усечение здесь законно)."""
        out = bytearray()
        try:
            while len(out) < size:
                piece = self.read_piece()
                if not piece:
                    break
                out += piece
        except OSError:
            pass                                         # сервер оборвал тело ошибки — код уже сказал главное
        return bytes(out[:size])

    def read_all(self, limit):
        """Тело целиком; больше потолка `limit` байт — отказ (усечения нет)."""
        out = bytearray()
        while True:
            piece = self.read_piece()
            if not piece:
                return bytes(out)
            out += piece
            if len(out) > limit:
                raise ResponseTooLargeError(f'тело ответа больше потолка {limit} байт')

    def release(self, pool):
        """Ответ дочитан и сервер держит соединение — в пул; иначе закрыть."""
        if self._closed:
            return
        self._closed = True
        if (self.done and not self._buffer and httpwire.pool.reusable(self._response, self._framing, True)
                and not (self._lines is not None and self._lines[0])):
            pool.put(self._key, self._sock)
        else:
            _close(self._sock)

    def close(self):
        """Закрыть из любого потока: `shutdown` будит того, кто читает; повтор — без эффекта."""
        if self._closed:
            return
        self._closed = True
        _close(self._sock)


def close_quietly(opened):
    """`release` для `run_blocking_acquire`: ожидание открытия прервали — открытый ответ не ждёт сборщика."""
    opened.close()


def proxy_for(url, explicit):
    """Адрес прокси для запроса: прокси провайдера, иначе окружение по схеме адреса; хост в `NO_PROXY` — без прокси."""
    if explicit:
        return explicit
    parts = urllib.parse.urlsplit(url)
    environ = dict(os.environ)
    found = httpwire.proxy.environment_proxy(parts.scheme, environ)
    if not found:
        return None
    port = parts.port or SCHEMES.get(parts.scheme, 80)
    if httpwire.proxy.bypass(parts.hostname or '', port, httpwire.proxy.bypass_list(environ)):
        return None
    return found


def _gateway(proxy):
    """`(хост, порт, авторизация | None)` прокси."""
    gateway = urllib.parse.urlsplit(proxy if '://' in proxy else f'http://{proxy}')
    if not gateway.hostname:
        raise ValueError(f'адрес прокси — http://хост:порт, получено {gateway.netloc!r}')
    authorization = None
    if gateway.username is not None:
        authorization = httpwire.proxy.basic_authorization(urllib.parse.unquote(gateway.username),
                                                           urllib.parse.unquote(gateway.password or ''))
    return gateway.hostname, gateway.port or 80, authorization


def _read_head(sock, buffer, fresh):
    """Голова ответа из буфера и сокета → разобранный ответ; остаток — в буфере."""
    while True:
        found = httpwire.find_head_end(buffer)
        if found is not None:
            end, size = found
            head = bytes(buffer[:end])
            del buffer[:end + size]
            return httpwire.parse_response_head(head, max_line=MAX_STATUS_LINE, max_headers=MAX_HEADER)
        if len(buffer) > MAX_STATUS_LINE + MAX_HEADER:
            raise httpwire.ProtocolError('голова ответа больше потолка')
        data = sock.recv(PIECE)
        if not data:
            if fresh[0]:
                raise _StaleError('сервер закрыл соединение, не ответив')
            raise httpwire.ProtocolError('соединение закрыто посреди головы ответа')
        fresh[0] = False
        buffer += data


def _connect(parts, host, port, gateway, connect_timeout):
    """Новое соединение к поставщику или к прокси; у HTTPS через прокси — туннель до поставщика."""
    address = (gateway[0], gateway[1]) if gateway else (host, port)
    sock = socket.create_connection(address, timeout=connect_timeout)
    try:
        if gateway and parts.scheme == 'https':
            sock.sendall(httpwire.proxy.connect_request(host, port, gateway[2]))
            buffer = bytearray()
            response = _read_head(sock, buffer, [False])
            if not 200 <= response.status < 300:
                raise ProxyTunnelError(f'прокси {address[0]}:{address[1]} не открыл туннель: {response.status} '
                                       f'{response.reason}')
            if buffer:
                raise httpwire.ProtocolError('прокси прислал данные до начала туннеля')
        if parts.scheme == 'https':
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
    except BaseException:
        _close(sock)
        raise
    return sock


def open_response(method, url, headers, body, connect_timeout, read_timeout, proxy=None, pool=None):
    """Отправить запрос и получить заголовки ответа → `Opened` (любой статус — решает вызывающий). `proxy` — адрес
    прокси провайдера (`None` — окружение процесса); `pool` — пул модуля (`None` — без пула)."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in SCHEMES or not parts.hostname:
        raise ValueError(f'адрес запроса — http(s)://хост/…, получено {url!r}')
    host = parts.hostname
    port = parts.port or SCHEMES[parts.scheme]
    shown = f'[{host}]' if ':' in host else host
    authority = shown if port == SCHEMES[parts.scheme] else f'{shown}:{port}'
    chosen = proxy_for(url, proxy)
    gateway = _gateway(chosen) if chosen else None
    target = (parts.path or '/') + (f'?{parts.query}' if parts.query else '')
    if gateway is not None and parts.scheme == 'http':
        target = f'http://{authority}{target}'
    fields = {name.lower(): (name, value) for name, value in (headers or {}).items()}
    pairs = [('Host', authority)] if 'host' not in fields else []
    pairs += list(fields.values())
    if body or method in ('POST', 'PUT', 'PATCH'):
        pairs.append(('Content-Length', str(len(body or b''))))
    if gateway is not None and gateway[2] and parts.scheme == 'http':
        pairs.append(('Proxy-Authorization', gateway[2]))
    request = httpwire.build_request_head(method, target, pairs) + (body or b'')
    key = httpwire.pool.pool_key(parts.scheme, host, port, chosen or '')
    retries = STALE_RETRIES
    sock = pool.take(key) if pool is not None else None
    while True:
        reused = sock is not None
        if sock is None:
            sock = _connect(parts, host, port, gateway, connect_timeout)
        fresh = [True]
        buffer = bytearray()
        try:
            sock.settimeout(read_timeout)
            sock.sendall(request)
            response = _read_head(sock, buffer, fresh)
            while 100 <= response.status < 200 and response.status != 101:
                response = _read_head(sock, buffer, fresh)          # промежуточный ответ — ждём окончательный
            framing, length = httpwire.response_body_framing(method, response)
        except (_StaleError, BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            _close(sock)
            if reused and fresh[0] and retries > 0:
                retries -= 1
                sock = None
                continue
            raise
        except BaseException:
            _close(sock)
            raise
        break
    decoder = None
    if framing == 'length':
        decoder = httpwire.LengthDecoder(length)
    elif framing == 'chunked':
        decoder = httpwire.ChunkedDecoder(max_trailers=MAX_HEADER)
    return Opened(sock, key, buffer, response, framing, decoder)


def error_body(opened, size):
    """Начало тела ответа с кодом ошибки — не больше `size` байт, текстом (тело провайдера токенов не несёт; печатается
    только начало)."""
    return opened.read_head(size).decode('utf-8', errors='replace')
