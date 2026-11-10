# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""chromewire — HTTPS-клиент на чистом Python, соединение которого неотличимо от Chrome.

Библиотека сама в сеть не ходит: всё внешнее — через объект-«двери» (см. doors.Doors).
Ресурсную защиту ведёт вегетативный организм (см. veg): всю работу внутри сессии сторожит одно существо.

    with chromewire.Session(doors) as s:
        conn = s.connect('example.com')
        resp = conn.request('GET', '/', [('user-agent', '…'), ('accept', '*/*')])
        body = b''.join(iter(resp.read, b''))

Без сессии (`chromewire.connect(doors, …)`) каждый процесс — рукопожатие, запрос — рождает своё существо.
"""

import re
from typing import Sequence

from .brotli import BrotliDecompressor, BrotliError, brotli_decompress
from .errors import (CertificateError, ChromewireError, ConnectionClosedError, CortisolCeiling, ProtocolError,
                     UnsupportedError,
                     SerotoninExhausted, StreamResetError, TLSAlertError, VegetativePanic)
from .h2.connection import H2Connection
from .http1 import H1Connection
from .profile import PROFILE_CHROME, Profile, load_profile, profile_to_dict
from .tls.client import TLSClient
from .tls.ticket import TicketStore
from .veg import Creature, Limits, Process
from .x509.verify import parse_ip

__all__ = [
    'PROFILE_CHROME', 'Profile', 'load_profile', 'profile_to_dict', 'Session', 'connect', 'Connection', 'Response',
    'Creature', 'Limits', 'TicketStore',
    'brotli_decompress', 'BrotliDecompressor', 'BrotliError',
    'ChromewireError', 'TLSAlertError', 'CertificateError', 'ProtocolError', 'StreamResetError',
    'ConnectionClosedError', 'UnsupportedError', 'VegetativePanic', 'SerotoninExhausted', 'CortisolCeiling', '__version__',
]

__version__ = '1.4.0'

_METHOD = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_PATH = re.compile(r'^(?:/[\x21-\x7e]*|\*)$')
_DOOR_METHODS = ('connect', 'send', 'recv', 'close', 'random_bytes', 'now', 'trusted_roots')
_CREATURE_METHODS = ('stress', 'charge', 'release', 'descend', 'ascend')


class _GuardedDoors:
    """Двери вызывающего + текущий процесс: каждый приём и каждая отправка платят организму.

    Слои ниже видят обычные двери; процесс берут из атрибута proc. Необязательная дверь
    fetch_intermediate видна, только если она есть у вызывающего.
    """

    __slots__ = ('_d', 'proc')

    def __init__(self, doors):
        self._d = doors
        self.proc = None

    def connect(self, host, port, timeout):
        return self._d.connect(host, port, timeout)

    def send(self, handle, data, timeout):
        self.proc.network(len(data), 'отправка')        # пугаемся до действия
        self._d.send(handle, data, timeout)

    def recv(self, handle, max_bytes, timeout):
        data = self._d.recv(handle, max_bytes, timeout)
        if isinstance(data, (bytes, bytearray)):
            self.proc.network(len(data), 'приём')
        return data

    def close(self, handle):
        self._d.close(handle)

    def random_bytes(self, n):
        return self._d.random_bytes(n)

    def now(self):
        return self._d.now()

    def trusted_roots(self):
        return self._d.trusted_roots()

    def __getattr__(self, name):
        if name == 'fetch_intermediate':
            return getattr(self._d, name)
        raise AttributeError(name)


class _Transport:
    """Переходник «TLS → HTTP»: send/recv данных приложения + текущий процесс."""

    __slots__ = ('tls',)

    def __init__(self, tls):
        self.tls = tls

    @property
    def proc(self):
        return self.tls.doors.proc

    def send(self, data, timeout):
        self.tls.send(data, timeout)

    def recv(self, timeout):
        return self.tls.recv(timeout)


def _check_creature(creature):
    if creature is not None:
        for m in _CREATURE_METHODS:
            if not callable(getattr(creature, m, None)):
                raise TypeError(f'у организма нет метода {m}()')


def _check_mult(name, v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1000:
        raise ValueError(f'{name} — число от 0 до 1000, пришло {v!r}')


class Session:
    """Сессия работы с библиотекой: одно существо на всё внутри `with`.

    creature — организм вызывающего (например, тот же, что ведёт распаковку архивов); если не задан —
    рождается свой: Creature(limits, serotonin_mult, cortisol_mult). Множители — рычаг для честной, но
    ненормально тяжёлой работы (0…1000). При выходе из `with` все соединения сессии закрываются.

    tickets — хранилище билетов TLS 1.3 (TicketStore), общее для многих сессий и живущее дольше них: так
    «одно скачивание — одно существо», а повторный заход на сайт всё равно идёт по билету, как у Chrome.
    Переданное хранилище сессия при закрытии не чистит. Не передано — своё, умирает вместе с сессией.
    """

    def __init__(self, doors, *, creature=None, tickets: TicketStore | None = None, serotonin_mult: float = 1.0,
                 cortisol_mult: float = 1.0, limits: Limits | None = None):
        _check_doors(doors)
        _check_creature(creature)
        _check_mult('serotonin_mult', serotonin_mult)
        _check_mult('cortisol_mult', cortisol_mult)
        if limits is not None and not isinstance(limits, Limits):
            raise TypeError('limits — chromewire.Limits')
        if tickets is not None and not isinstance(tickets, TicketStore):
            raise TypeError('tickets — chromewire.TicketStore')
        self.doors = doors
        self.creature = creature if creature is not None else Creature(limits, serotonin_mult, cortisol_mult)
        self.closed = False
        self._conns = []
        # билеты TLS 1.3: переданное хранилище — общее и живёт дольше сессии; своё — умирает с ней
        self._own_tickets = tickets is None
        self._tickets = TicketStore() if tickets is None else tickets

    def connect(self, host: str, port: int = 443, *, profile: Profile = PROFILE_CHROME, timeout: float = 30.0,
                alpn: Sequence[str] | None = None) -> 'Connection':
        if self.closed:
            raise ValueError('сессия закрыта')
        conn = _connect(self.doors, host, port, profile, timeout, alpn, self)
        self._conns = [c for c in self._conns if not c._closed]
        self._conns.append(conn)
        return conn

    def close(self):
        if self.closed:
            return
        self.closed = True
        for c in self._conns:
            c.close()
        self._conns = []
        if self._own_tickets:
            self._tickets.clear()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Response:
    """Ответ сервера. Тело — read() порциями, как пришло (сжатое — сжатым)."""

    __slots__ = ('_r', '_conn', '_timeout', '_proc', 'status', 'headers', 'http_version')

    def __init__(self, inner, conn, timeout, proc):
        self._r = inner
        self._conn = conn
        self._timeout = timeout
        self._proc = proc
        self.status = inner.status
        self.headers = list(inner.headers)
        self.http_version = inner.http_version

    @property
    def trailers(self):
        """Трейлеры (список пар) — когда тело дочитано и сервер их прислал; иначе None."""
        return self._r.trailers

    def read(self, max_bytes: int = 65536) -> bytes:
        """Следующая порция тела (≥1 байт) или b'' — тело кончилось."""
        if not isinstance(max_bytes, int) or isinstance(max_bytes, bool):
            raise TypeError('max_bytes — целое')
        self._conn._live_check()
        self._proc.stress(1, 'чтение тела')
        self._conn._doors.proc = self._proc          # чтение тела — часть процесса этого запроса
        try:
            return self._r.read(max_bytes, self._timeout)
        except StreamResetError:
            raise
        except OSError:
            self._conn._broken = True
            raise

    def close(self) -> None:
        """Бросить остаток ответа."""
        self._conn._doors.proc = self._proc
        try:
            self._r.close()
        except OSError:
            self._conn._broken = True


class Connection:
    """Установленное соединение (TLS + h2 или http/1.1). Один поток на соединение (замков нет).

    Соединение — объект, у него нет своего существа: каждый запрос — отдельный процесс, существо берётся
    из сессии (или рождается своё, если соединение открыто без сессии).
    """

    def __init__(self, doors, handle, tls, host, port, http, protocol, timeout, session):
        self._doors = doors
        self._handle = handle
        self._tls = tls
        self._http = http
        self._session = session
        self._broken = False
        self._closed = False
        self.host = host
        self.port = port
        self.protocol = protocol
        self.tls_version = tls.version_name
        self.cipher = tls.cipher_name
        self.peer_certificate = tls.peer_certificate
        self.resumed = tls.resumed  # True — рукопожатие по билету (TLS 1.3 PSK), сертификат взят из билета
        self.timeout = timeout

    def _live_check(self):
        if self._session is not None and self._session.closed:
            raise ValueError('сессия этого соединения закрыта')

    def _authority(self) -> str:
        h = self.host
        if parse_ip(h) is not None and ':' in h and not h.startswith('['):
            h = f'[{h}]'
        elif parse_ip(h) is None:
            h = h.rstrip('.').encode('idna').decode('ascii').lower()
        return h if self.port == 443 else f'{h}:{self.port}'

    def request(self, method: str, url_path: str, headers: Sequence[tuple[str, str]], body: bytes = b'',
                *, timeout: float = 30.0) -> Response:
        self._live_check()
        if not isinstance(method, str) or not _METHOD.match(method):
            raise ValueError(f'недопустимый метод: {method!r}')
        if not isinstance(url_path, str) or not _PATH.match(url_path):
            raise ValueError(f'путь должен начинаться с «/» и не содержать пробелов и управляющих символов: '
                             f'{url_path!r}')
        if isinstance(headers, (str, bytes)):
            raise TypeError('headers — список пар (имя, значение)')
        hdrs = []
        for item in headers:
            if not isinstance(item, (tuple, list)) or len(item) != 2 or \
                    not all(isinstance(x, str) for x in item):
                raise TypeError(f'заголовок должен быть парой строк, пришло {item!r}')
            hdrs.append((item[0], item[1]))
        if not isinstance(body, (bytes, bytearray, memoryview)):
            raise TypeError('body — bytes')
        _check_timeout(timeout)
        if self._closed:
            raise ConnectionClosedError('соединение закрыто')
        if self._http.active is not None:
            raise ValueError('на соединении уже идёт запрос: дочитайте или закройте прошлый ответ')
        if self._broken:
            raise ConnectionClosedError('соединение больше нельзя использовать')
        proc = _process(self._session, self._doors, 'запрос')
        # заголовки и тело запроса — от вызывающего, но сторожим и их: число, длины
        proc.stress(len(hdrs), 'заголовки запроса')
        proc.stress(sum(len(n) + len(v) for n, v in hdrs) >> 10, 'заголовки запроса')
        self._doors.proc = proc
        try:
            inner = self._http.request(method, self._authority(), url_path, hdrs, bytes(body), timeout)
        except (StreamResetError, ValueError, TypeError):
            raise
        except OSError:
            self._broken = True
            raise
        return Response(inner, self, timeout, proc)

    @property
    def reusable(self) -> bool:
        return not (self._closed or self._broken or self._tls.closed or self._tls.eof) and self._http.reusable

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._doors.proc is None:
            self._doors.proc = _process(None, self._doors, 'закрытие')
        try:
            if isinstance(self._http, H2Connection):
                self._http.close()
            self._tls.close()
        except OSError:
            pass  # закрываем всё равно; ошибка вежливого закрытия не интересна
        finally:
            self._doors.close(self._handle)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _process(session, doors, name):
    """Новый процесс: существо сессии (или своё — самовооружённость), часы — дверь вызывающего."""
    creature = session.creature if session is not None else Creature()
    return Process(creature, doors.now, name)


def _check_timeout(timeout):
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not timeout > 0:
        raise ValueError(f'timeout — положительное число секунд, пришло {timeout!r}')


def _check_doors(doors):
    for m in _DOOR_METHODS:
        if not callable(getattr(doors, m, None)):
            raise TypeError(f'у объекта дверей нет метода {m}()')


def connect(doors, host: str, port: int = 443, *, profile: Profile = PROFILE_CHROME, timeout: float = 30.0,
            alpn: Sequence[str] | None = None) -> Connection:
    """TCP через дверь + рукопожатие TLS + (если сервер выбрал h2) преамбула HTTP/2.

    Без сессии: каждый процесс (это рукопожатие, каждый будущий запрос) рождает своё существо.
    """
    _check_doors(doors)
    return _connect(doors, host, port, profile, timeout, alpn, None)


def _connect(doors, host, port, profile, timeout, alpn, session):
    if not isinstance(host, str) or not host or any(c.isspace() for c in host) or '/' in host:
        raise ValueError(f'недопустимый хост: {host!r}')
    if host.startswith('[') and host.endswith(']'):
        host = host[1:-1]
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(f'недопустимый порт: {port!r}')
    if not isinstance(profile, Profile):
        raise TypeError('profile — Profile (см. load_profile)')
    _check_timeout(timeout)
    if alpn is None:
        alpn = list(profile.tls.alpn)
    else:
        if isinstance(alpn, str) or not all(isinstance(a, str) and a for a in alpn):
            raise TypeError('alpn — список строк')
        bad = [a for a in alpn if a not in ('h2', 'http/1.1')]
        if bad:
            raise ValueError(f'поддержаны только h2 и http/1.1, а не {bad}')
        alpn = list(alpn)
    if len(host) > 253 + 2:
        raise ValueError(f'имя хоста длиннее 253 символов: {len(host)}')
    if parse_ip(host) is None:
        try:
            host.encode('idna')
        except UnicodeError:
            raise ValueError(f'имя хоста не переводится в IDNA: {host!r}') from None
    gd = _GuardedDoors(doors)
    gd.proc = _process(session, doors, 'рукопожатие')
    handle = doors.connect(host, port, timeout)
    ok = False
    try:
        ticket = on_ticket = None
        if session is not None:
            key = (host.rstrip('.').lower(), port, profile.name)
            ticket = session._tickets.take(key, doors.now())
            store = session._tickets

            def on_ticket(t):
                store.put(key, t)
        tls = TLSClient(gd, handle, host, profile, alpn, timeout, ticket=ticket, on_ticket=on_ticket)
        tls.handshake()
        transport = _Transport(tls)
        if tls.alpn == 'h2':
            http = H2Connection(transport, profile.h2, timeout)
            http.start()
            protocol = 'h2'
        else:
            if tls.alpn is None and 'http/1.1' not in alpn:
                raise ProtocolError('сервер не выбрал ALPN, а http/1.1 не предлагался')
            http = H1Connection(transport, timeout)
            protocol = 'http/1.1'
        conn = Connection(gd, handle, tls, host, port, http, protocol, timeout, session)
        ok = True
        return conn
    finally:
        if not ok:
            doors.close(handle)
