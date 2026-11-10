# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Минимальный клиент HTTP/1.1 (RFC 9112) поверх установленного TLS (§19 ТЗ)."""

import re

from .errors import ConnectionClosedError, ProtocolError
from .veg import own_process

__all__ = ['H1Connection', 'H1Response', 'MAX_HEAD']

# Потолок головы ответа — поведение Chrome (net::ERR_RESPONSE_HEADERS_TOO_BIG при 256 КиБ), а не защита:
# защиту ведут страхи процесса (строки головы — 'hline', ответы 1xx — 'info').
MAX_HEAD = 256 * 1024
_TOKEN = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_BAD_VALUE = re.compile(r'[\x00\r\n]')
_DIGITS = re.compile(r'^[0-9]{1,18}$')
_STATUS = re.compile(rb'^HTTP/1\.([01]) ([0-9]{3})(?: (.*))?$')


class H1Response:
    http_version = 'http/1.1'

    def __init__(self, conn, status, headers, mode, length, keep_alive):
        self._c = conn
        self.status = status
        self.headers = headers
        self.trailers = None
        self._mode = mode          # 'none' | 'length' | 'chunked' | 'close'
        self._left = length        # для 'length' — сколько осталось; для 'chunked' — остаток куска
        self._keep = keep_alive
        self._closed = False
        self._chunk_done = False

    @property
    def done(self):
        return self._closed

    def read(self, max_bytes: int = 65536, timeout: float | None = None) -> bytes:
        if max_bytes <= 0:
            raise ValueError('max_bytes должен быть > 0')
        if self._closed:
            return b''
        t = self._c.timeout if timeout is None else timeout
        c = self._c
        if self._mode == 'none':
            self._finish(True)
            return b''
        if self._mode == 'length':
            if self._left == 0:
                self._finish(True)
                return b''
            data = c._read_some(min(max_bytes, self._left), t)
            if not data:
                c.broken = True
                raise ConnectionClosedError(f'соединение закрыто: не хватает {self._left} байт тела')
            self._left -= len(data)
            if self._left == 0:
                self._finish(True)
            return data
        if self._mode == 'close':
            data = c._read_some(max_bytes, t)
            if not data:
                self._finish(False)
            return data
        # chunked
        while True:
            if self._chunk_done:
                self._finish(True)
                return b''
            if self._left == 0:
                c._p().stress(1, 'кусок chunked')
                line = c._read_line(t, 4096)
                size_s = line.split(b';', 1)[0].strip()
                if not size_s or not re.fullmatch(rb'[0-9A-Fa-f]{1,15}', size_s):
                    raise ProtocolError(f'HTTP/1.1: неверный размер куска {line[:40]!r}')
                size = int(size_s, 16)
                if size == 0:
                    self.trailers = c._read_headers(t)
                    self._chunk_done = True
                    continue
                self._left = size
            data = c._read_some(min(max_bytes, self._left), t)
            if not data:
                c.broken = True
                raise ConnectionClosedError('соединение закрыто посреди куска chunked')
            self._left -= len(data)
            if self._left == 0:
                if c._read_exact(2, t) != b'\r\n':
                    raise ProtocolError('HTTP/1.1: после куска нет CRLF')
            return data

    def _finish(self, clean):
        if not self._closed:
            self._closed = True
            if not (clean and self._keep):
                self._c.broken = True
            self._c.active = None

    def close(self):
        if not self._closed:
            self._closed = True
            self._c.broken = True  # тело не дочитано — соединение больше не годится
            self._c.active = None


class H1Connection:
    def __init__(self, transport, timeout):
        self.t = transport
        self.timeout = timeout
        self._buf = bytearray()
        self.active = None
        self.broken = False
        self.closed = False
        self._own_proc = None

    def _p(self):
        p = getattr(self.t, 'proc', None)
        if p is None:
            if self._own_proc is None:
                self._own_proc = own_process(None, 'HTTP/1.1')
            p = self._own_proc
        return p

    @property
    def reusable(self):
        return not (self.broken or self.closed) and self.active is None

    def _recv(self, timeout):
        chunk = self.t.recv(timeout)
        if not chunk:
            return False
        self._buf += chunk
        return True

    def _read_some(self, n, timeout):
        if not self._buf and not self._recv(timeout):
            return b''
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _read_exact(self, n, timeout):
        while len(self._buf) < n:
            if not self._recv(timeout):
                raise ConnectionClosedError('соединение закрыто посреди ответа HTTP/1.1')
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _read_line(self, timeout, limit):
        while True:
            i = self._buf.find(b'\n')
            if i >= 0:
                line = bytes(self._buf[:i + 1])
                del self._buf[:i + 1]
                return line.rstrip(b'\r\n')
            if len(self._buf) > limit:
                raise ProtocolError(f'HTTP/1.1: строка длиннее {limit} байт')
            if not self._recv(timeout):
                raise ConnectionClosedError('соединение закрыто посреди строки ответа HTTP/1.1')

    def _read_headers(self, timeout):
        hdrs = []
        total = 0
        while True:
            line = self._read_line(timeout, MAX_HEAD)
            total += len(line) + 2
            if total > MAX_HEAD:
                raise ProtocolError(f'HTTP/1.1: голова ответа больше {MAX_HEAD} байт')
            if not line:
                return hdrs
            self._p().fear('hline', 'строка головы HTTP/1.1')
            if line[:1] in (b' ', b'\t'):
                # obs-fold (RFC 9112 §5.2): агент пользователя обязан заменить перенос пробелом — как Chrome
                if not hdrs:
                    raise ProtocolError('HTTP/1.1: пробел перед первым заголовком')
                name, value = hdrs[-1]
                more = line.strip(b' \t').decode('latin-1')
                hdrs[-1] = (name, f'{value} {more}' if value and more else value + more)
                continue
            name, sep, value = line.partition(b':')
            if not sep or not name or name != name.strip():
                raise ProtocolError(f'HTTP/1.1: неверная строка заголовка {line[:60]!r}')
            hdrs.append((name.decode('latin-1').lower(), value.strip(b' \t').decode('latin-1')))

    def request(self, method, authority, path, headers, body, timeout):
        if self.active is not None:
            raise ValueError('на соединении уже идёт запрос: дочитайте или закройте прошлый ответ')
        if not self.reusable:
            raise ConnectionClosedError('соединение HTTP/1.1 больше нельзя использовать')
        host = authority
        lines = []
        for name, value in headers:
            if not _TOKEN.match(name):
                raise ValueError(f'недопустимое имя заголовка: {name!r}')
            if _BAD_VALUE.search(value):
                raise ValueError(f'в значении заголовка {name!r} есть CR, LF или NUL')
            ln = name.lower()
            if ln == 'host':
                host = value
                continue
            if ln == 'content-length' and body:
                continue
            lines.append(f'{name}: {value}')
        if body or method.upper() in ('POST', 'PUT', 'PATCH'):
            lines.append(f'Content-Length: {len(body)}')
        head = f'{method} {path} HTTP/1.1\r\nHost: {host}\r\n' + ''.join(x + '\r\n' for x in lines) + '\r\n'
        try:
            data = head.encode('latin-1') + body
        except UnicodeEncodeError:
            raise ValueError('заголовки HTTP/1.1 должны быть в latin-1') from None
        self.t.send(data, timeout)
        while True:
            line = self._read_line(timeout, MAX_HEAD)
            m = _STATUS.match(line)
            if not m:
                self.broken = True
                raise ProtocolError(f'HTTP/1.1: неверная строка статуса {line[:60]!r}')
            minor, status = m.group(1), int(m.group(2))
            hdrs = self._read_headers(timeout)
            if 100 <= status < 200:
                if status == 101:
                    self.broken = True
                    raise ProtocolError('HTTP/1.1: 101 Switching Protocols не поддерживается')
                self._p().fear('info', 'ответ 1xx')
                continue
            break
        conn_tokens = {t.strip().lower() for n, v in hdrs if n == 'connection' for t in v.split(',')}
        keep = minor == b'1' and 'close' not in conn_tokens
        te = [v for n, v in hdrs if n == 'transfer-encoding']
        cl = [v for n, v in hdrs if n == 'content-length']
        if method.upper() == 'HEAD' or status in (204, 304):
            mode, length = 'none', 0
        elif te:
            codings = [t.strip().lower() for v in te for t in v.split(',')]
            if codings[-1] != 'chunked':
                mode, length, keep = 'close', None, False
            else:
                mode, length = 'chunked', 0
            keep = keep and not cl
        elif cl:
            vals = {v.strip() for v in ','.join(cl).split(',')}
            if len(vals) != 1 or not _DIGITS.match(next(iter(vals))):
                self.broken = True
                raise ProtocolError(f'HTTP/1.1: неверный Content-Length {cl!r}')
            mode, length = 'length', int(next(iter(vals)))
        else:
            mode, length, keep = 'close', None, False
        resp = H1Response(self, status, hdrs, mode, length, keep)
        self.active = resp
        if mode == 'none' or (mode == 'length' and length == 0):
            resp._finish(True)
        return resp

    def close(self):
        self.closed = True
