# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Клиент HTTP/2 (RFC 9113) с началом соединения как у Chrome (§18 ТЗ).

Один запрос на соединение одновременно, но соединение многоразовое (потоки 1, 3, 5 …).
Окна: WINDOW_UPDATE — когда вызывающий потребил больше доли окна (у Chrome — половины), прибавка = потреблённое.
"""

import re
import struct

from .._const import FrozenMap
from ..errors import ConnectionClosedError, ProtocolError, StreamResetError
from ..veg import own_process
from .hpack import Decoder, Encoder, HPACKError

__all__ = ['H2Connection', 'H2Response', 'PREFACE']

PREFACE = b'PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n'

DATA, HEADERS, PRIORITY, RST_STREAM, SETTINGS, PUSH_PROMISE, PING, GOAWAY, WINDOW_UPDATE, CONTINUATION = range(10)
FLAG_END_STREAM = 0x1
FLAG_ACK = 0x1
FLAG_END_HEADERS = 0x4
FLAG_PADDED = 0x8
FLAG_PRIORITY = 0x20

ERR_NO_ERROR = 0
ERR_PROTOCOL = 1
ERR_INTERNAL = 2
ERR_FLOW_CONTROL = 3
ERR_FRAME_SIZE = 6
ERR_REFUSED_STREAM = 7
ERR_CANCEL = 8
ERR_COMPRESSION = 9

S_HEADER_TABLE_SIZE = 1
S_ENABLE_PUSH = 2
S_MAX_CONCURRENT_STREAMS = 3
S_INITIAL_WINDOW_SIZE = 4
S_MAX_FRAME_SIZE = 5
S_MAX_HEADER_LIST_SIZE = 6

DEFAULT_WINDOW = 65535
MAX_WINDOW = (1 << 31) - 1
OUR_MAX_FRAME = 16384  # MAX_FRAME_SIZE мы не объявляем (как Chrome) — значит, 16384

CONNECTION_HEADERS = frozenset((b'connection', b'keep-alive', b'proxy-connection', b'transfer-encoding',
                                b'upgrade', b'host'))
_TOKEN = re.compile(rb"^[!#$%&'*+\-.^_`|~0-9a-z]+$")
_BAD_VALUE = re.compile(rb'[\x00\r\n]')
_DIGITS = re.compile(r'^[0-9]{1,18}$')
_URGENCY = re.compile(rb'(?:^|,)\s*u\s*=\s*([0-7])\s*(?:,|;|$)')


def frame(ftype: int, flags: int, stream: int, payload: bytes = b'') -> bytes:
    return len(payload).to_bytes(3, 'big') + bytes([ftype, flags]) + (stream & 0x7FFFFFFF).to_bytes(4, 'big') + payload


class _Stream:
    __slots__ = ('id', 'send_window', 'recv_window', 'unacked', 'headers', 'status', 'trailers', 'body', 'ended',
                 'reset', 'cancelled', 'received', 'expected_len', 'head', 'informational')

    def __init__(self, sid, send_window, recv_window):
        self.id = sid
        self.send_window = send_window
        self.recv_window = recv_window
        self.unacked = 0
        self.headers = None
        self.status = None
        self.trailers = None
        self.body = bytearray()
        self.ended = False
        self.reset = None
        self.cancelled = False
        self.received = 0
        self.expected_len = None
        self.head = False
        self.informational = []


class H2Response:
    """Ответ HTTP/2. Тело — read() порциями; close() — RST_STREAM(CANCEL), соединение живо."""

    http_version = 'h2'

    def __init__(self, conn, stream):
        self._conn = conn
        self._s = stream
        self.status = stream.status
        self.headers = stream.headers
        self.trailers = None
        self._closed = False

    @property
    def done(self) -> bool:
        return self._closed or (self._s.ended and not self._s.body)

    def read(self, max_bytes: int = 65536, timeout: float | None = None) -> bytes:
        if max_bytes <= 0:
            raise ValueError('max_bytes должен быть > 0')
        if self._closed:
            return b''
        s = self._s
        t = self._conn.timeout if timeout is None else timeout
        while not s.body and not s.ended:
            self._conn._read_one(t)
            if s.reset is not None:
                raise StreamResetError(s.reset)
        if not s.body:
            self.trailers = s.trailers
            self._finish()
            return b''
        out = bytes(s.body[:max_bytes])
        del s.body[:max_bytes]
        self._conn._p().release(len(out))
        self._conn._consumed(s, len(out), t)
        if s.ended and not s.body:
            self.trailers = s.trailers
        return out

    def _finish(self):
        if not self._closed:
            self._closed = True
            self._conn._release(self._s)

    def close(self):
        if self._closed:
            return
        s = self._s
        if not s.ended:
            self._conn._cancel(s)
        elif s.body:
            self._conn._p().release(len(s.body))   # дочитано сервером, но брошено нами — память отпускаем
            s.body = bytearray()
        self._closed = True
        self._conn._release(s)


class H2Connection:
    """HTTP/2 поверх транспорта (send(data, timeout) / recv(timeout) → bytes, b'' — закрыто)."""

    def __init__(self, transport, h2profile, timeout: float):
        self.t = transport
        self.p = h2profile
        self.timeout = timeout
        self.encoder = Encoder(h2profile.hpack_index_policy, h2profile.hpack_huffman)
        our = dict(h2profile.settings)
        self.our_initial_window = our.get(S_INITIAL_WINDOW_SIZE, DEFAULT_WINDOW)
        self.decoder = Decoder(our.get(S_HEADER_TABLE_SIZE, 4096), our.get(S_MAX_HEADER_LIST_SIZE, 1 << 20))
        self.decoder.table.resize(4096)  # до подтверждения наших SETTINGS сервер пользуется 4096
        self.peer_initial_window = DEFAULT_WINDOW
        self.peer_max_frame = 16384
        self.send_window = DEFAULT_WINDOW
        self.recv_window = DEFAULT_WINDOW + h2profile.connection_window_update
        self.conn_window_size = self.recv_window
        self.conn_unacked = 0
        self.next_stream = 1
        self.active = None
        self.goaway = None
        self.closed = False
        self._buf = bytearray()
        self._cont = None  # (поток, буфер, флаги) — пока ждём CONTINUATION
        self.streams = {}
        self._sending = False
        self._own_proc = None

    def _p(self):
        """Текущий процесс (из транспорта сессии) или свой — самовооружённость."""
        p = getattr(self.t, 'proc', None)
        if p is None:
            if self._own_proc is None:
                self._own_proc = own_process(None, 'HTTP/2')
            p = self._own_proc
        return p

    # --- запуск ---
    def start(self):
        settings = b''.join(struct.pack('>HI', k, v) for k, v in self.p.settings)
        out = PREFACE + frame(SETTINGS, 0, 0, settings)
        if self.p.connection_window_update:
            out += frame(WINDOW_UPDATE, 0, 0, struct.pack('>I', self.p.connection_window_update))
        self.t.send(out, self.timeout)

    @property
    def reusable(self) -> bool:
        return not self.closed and self.goaway is None and self.active is None and self.next_stream < (1 << 31) - 2

    # --- запрос ---
    def _header_block(self, method, authority, path, headers):
        pseudo = {'method': method.encode('ascii'), 'authority': authority.encode('ascii'),
                  'scheme': b'https', 'path': path.encode('ascii')}
        out = [(b':' + k.encode(), pseudo[k]) for k in self.p.pseudo_header_order]
        weight = self.p.default_weight
        for name, value in headers:
            n = name.encode('latin-1').lower() if isinstance(name, str) else bytes(name).lower()
            v = value.encode('latin-1') if isinstance(value, str) else bytes(value)
            if not _TOKEN.match(n):
                raise ValueError(f'недопустимое имя заголовка: {name!r}')
            if _BAD_VALUE.search(v):
                raise ValueError(f'в значении заголовка {name!r} есть CR, LF или NUL')
            if n in CONNECTION_HEADERS:
                continue
            if n == b'te' and v.strip().lower() != b'trailers':
                continue
            if n == b'priority':
                m = _URGENCY.search(v)
                if m:
                    weight = self.p.urgency_weights[int(m.group(1))]
            out.append((n, v))
        return out, weight

    def request(self, method, authority, path, headers, body, timeout):
        if self.active is not None:
            raise ValueError('на соединении уже идёт запрос: дочитайте или закройте прошлый ответ')
        if not self.reusable:
            raise ConnectionClosedError('соединение HTTP/2 больше нельзя использовать (GOAWAY или закрыто)')
        hdrs, weight = self._header_block(method, authority, path, headers)
        if body and not any(n == b'content-length' for n, _ in hdrs):
            hdrs.append((b'content-length', str(len(body)).encode()))
        sid = self.next_stream
        self.next_stream += 2
        s = _Stream(sid, self.peer_initial_window, self.our_initial_window)
        s.head = method.upper() == 'HEAD'
        self.streams[sid] = s
        self.active = s
        try:
            block = self.encoder.encode(hdrs)
        except UnicodeEncodeError:
            raise ValueError('заголовки должны быть в latin-1') from None
        flags = FLAG_PRIORITY | (0 if body else FLAG_END_STREAM)
        prio = struct.pack('>IB', (self.p.priority_depends_on & 0x7FFFFFFF) |
                           (0x80000000 if self.p.priority_exclusive else 0), weight - 1)
        first_room = self.peer_max_frame - len(prio)
        frames = []
        if len(block) <= first_room:
            frames.append(frame(HEADERS, flags | FLAG_END_HEADERS, sid, prio + block))
        else:
            frames.append(frame(HEADERS, flags, sid, prio + block[:first_room]))
            rest = block[first_room:]
            while rest:
                chunk, rest = rest[:self.peer_max_frame], rest[self.peer_max_frame:]
                frames.append(frame(CONTINUATION, FLAG_END_HEADERS if not rest else 0, sid, chunk))
        self.t.send(b''.join(frames), timeout)
        if body:
            self._send_body(s, body, timeout)
        # ждём заголовки ответа
        while s.status is None:
            if s.reset is not None:
                self._release(s)
                raise StreamResetError(s.reset)
            if s.ended:
                break
            self._read_one(timeout)
        if s.reset is not None and s.status is None:
            self._release(s)
            raise StreamResetError(s.reset)
        if s.status is None:
            self._release(s)
            raise ProtocolError('HTTP/2: поток закончился без заголовков ответа')
        return H2Response(self, s)

    def _send_body(self, s, body, timeout):
        self._sending = True
        try:
            self._send_body_inner(s, body, timeout)
        finally:
            self._sending = False

    def _send_body_inner(self, s, body, timeout):
        pos = 0
        while pos < len(body):
            if s.reset is not None:
                raise StreamResetError(s.reset)
            if s.ended:
                return  # сервер уже ответил целиком — дальше тело не нужно
            room = min(self.send_window, s.send_window, self.peer_max_frame)
            if room <= 0:
                self._read_one(timeout)
                continue
            chunk = body[pos:pos + room]
            pos += len(chunk)
            self.send_window -= len(chunk)
            s.send_window -= len(chunk)
            self.t.send(frame(DATA, FLAG_END_STREAM if pos >= len(body) else 0, s.id, chunk), timeout)

    # --- чтение кадров ---
    def _fill(self, n, timeout):
        while len(self._buf) < n:
            chunk = self.t.recv(timeout)
            if not chunk:
                self.closed = True
                raise ConnectionClosedError('сервер закрыл соединение HTTP/2'
                                            + (' (после GOAWAY)' if self.goaway is not None else ''))
            self._buf += chunk

    def _conn_error(self, code, msg):
        try:
            last = max(self.streams) if self.streams else 0
            self.t.send(frame(GOAWAY, 0, 0, struct.pack('>II', last, code)), self.timeout)
        except OSError:
            pass  # соединение уже рвётся — важнее сообщить причину
        self.closed = True
        raise ProtocolError(f'HTTP/2: {msg}')

    def _read_one(self, timeout):
        self._fill(9, timeout)
        ln = int.from_bytes(self._buf[:3], 'big')
        ftype, flags = self._buf[3], self._buf[4]
        sid = int.from_bytes(self._buf[5:9], 'big') & 0x7FFFFFFF
        if ln > OUR_MAX_FRAME:
            self._conn_error(ERR_FRAME_SIZE, f'кадр длиной {ln} больше {OUR_MAX_FRAME}')
        p = self._p()
        p.stress(1 + (ln >> 10), 'кадр HTTP/2')
        if ftype not in _HANDLERS:
            p.fear('chatter', 'неизвестный кадр HTTP/2')
        self._fill(9 + ln, timeout)
        payload = bytes(self._buf[9:9 + ln])
        del self._buf[:9 + ln]
        if self._cont is not None and ftype != CONTINUATION:
            self._conn_error(ERR_PROTOCOL, 'ожидался CONTINUATION')
        handler = _HANDLERS.get(ftype)
        if handler is not None:
            handler(self, flags, sid, payload, timeout)
        # неизвестные типы кадров пропускаем (RFC 9113 §5.5)

    def _on_settings(self, flags, sid, payload, timeout):
        if sid:
            self._conn_error(ERR_PROTOCOL, 'SETTINGS на потоке')
        if flags & FLAG_ACK:
            if payload:
                self._conn_error(ERR_FRAME_SIZE, 'SETTINGS ACK с содержимым')
            return
        self._p().fear('chatter', 'SETTINGS сервера')
        if len(payload) % 6:
            self._conn_error(ERR_FRAME_SIZE, 'SETTINGS неверной длины')
        for i in range(0, len(payload), 6):
            k, v = struct.unpack_from('>HI', payload, i)
            if k == S_HEADER_TABLE_SIZE:
                self.encoder.set_max_table_size(v)
            elif k == S_ENABLE_PUSH:
                if v > 1:
                    self._conn_error(ERR_PROTOCOL, f'ENABLE_PUSH={v}')
            elif k == S_INITIAL_WINDOW_SIZE:
                if v > MAX_WINDOW:
                    self._conn_error(ERR_FLOW_CONTROL, f'INITIAL_WINDOW_SIZE={v}')
                delta = v - self.peer_initial_window
                self.peer_initial_window = v
                for s in self.streams.values():
                    s.send_window += delta
            elif k == S_MAX_FRAME_SIZE:
                if not 16384 <= v <= (1 << 24) - 1:
                    self._conn_error(ERR_PROTOCOL, f'MAX_FRAME_SIZE={v}')
                self.peer_max_frame = v
        self.t.send(frame(SETTINGS, FLAG_ACK, 0), timeout)

    def _on_ping(self, flags, sid, payload, timeout):
        if sid or len(payload) != 8:
            self._conn_error(ERR_PROTOCOL if sid else ERR_FRAME_SIZE, 'неверный PING')
        self._p().fear('chatter', 'PING')
        if not flags & FLAG_ACK:
            self.t.send(frame(PING, FLAG_ACK, 0, payload), timeout)

    def _on_goaway(self, flags, sid, payload, timeout):
        if sid or len(payload) < 8:
            self._conn_error(ERR_PROTOCOL, 'неверный GOAWAY')
        last, code = struct.unpack_from('>II', payload)
        last &= 0x7FFFFFFF
        self.goaway = (last, code)
        a = self.active
        if a is not None and a.id > last and not a.ended:
            a.reset = code if code else ERR_REFUSED_STREAM
            self.closed = True
            raise ConnectionClosedError(f'сервер прислал GOAWAY (код {code}, последний поток {last}); '
                                        f'наш поток {a.id} не будет обработан')

    def _on_window_update(self, flags, sid, payload, timeout):
        if len(payload) != 4:
            self._conn_error(ERR_FRAME_SIZE, 'WINDOW_UPDATE неверной длины')
        inc = struct.unpack('>I', payload)[0] & 0x7FFFFFFF
        if not self._sending:
            self._p().fear('chatter', 'WINDOW_UPDATE без отправки')
        if sid == 0:
            if inc == 0:
                self._conn_error(ERR_PROTOCOL, 'WINDOW_UPDATE с нулём')
            self.send_window += inc
            if self.send_window > MAX_WINDOW:
                self._conn_error(ERR_FLOW_CONTROL, 'окно соединения переполнено')
            return
        s = self.streams.get(sid)
        if s is None:
            return
        if inc == 0:
            self._reset_stream(s, ERR_PROTOCOL, timeout)
            return
        s.send_window += inc
        if s.send_window > MAX_WINDOW:
            self._reset_stream(s, ERR_FLOW_CONTROL, timeout)

    def _on_rst(self, flags, sid, payload, timeout):
        if sid == 0 or len(payload) != 4:
            self._conn_error(ERR_PROTOCOL, 'неверный RST_STREAM')
        s = self.streams.get(sid)
        if s is None:
            if sid >= self.next_stream:
                self._conn_error(ERR_PROTOCOL, f'RST_STREAM для неоткрытого потока {sid}')
            self._p().fear('chatter', 'RST_STREAM для закрытого потока')
            return
        code = struct.unpack('>I', payload)[0]
        if s.ended and code == ERR_NO_ERROR:
            return  # ответ уже целиком получен: сервер лишь просит прекратить отправку тела
        s.reset = code
        s.ended = True

    def _on_push_promise(self, flags, sid, payload, timeout):
        self._conn_error(ERR_PROTOCOL, 'PUSH_PROMISE при ENABLE_PUSH=0')

    def _on_priority(self, flags, sid, payload, timeout):
        if len(payload) != 5:
            self._conn_error(ERR_FRAME_SIZE, 'PRIORITY неверной длины')
        self._p().fear('chatter', 'PRIORITY')

    def _strip_padding(self, flags, payload, what):
        if flags & FLAG_PADDED:
            if not payload:
                self._conn_error(ERR_PROTOCOL, f'{what}: нет длины выравнивания')
            pad = payload[0]
            if pad >= len(payload):
                self._conn_error(ERR_PROTOCOL, f'{what}: выравнивание длиннее кадра')
            return payload[1:len(payload) - pad]
        return payload

    def _on_data(self, flags, sid, payload, timeout):
        if sid == 0:
            self._conn_error(ERR_PROTOCOL, 'DATA на потоке 0')
        n = len(payload)
        self.recv_window -= n
        if self.recv_window < 0:
            self._conn_error(ERR_FLOW_CONTROL, 'сервер превысил окно соединения')
        s = self.streams.get(sid)
        data = self._strip_padding(flags, payload, 'DATA')
        if s is None or s.cancelled or s.ended:
            # поток закрыт или брошен: данные считаем потреблёнными сразу (окно соединения)
            self._p().fear('chatter', 'DATA для закрытого потока')
            self._ack_conn(n, timeout)
            if s is None and sid >= self.next_stream:
                self._conn_error(ERR_PROTOCOL, f'DATA для неоткрытого потока {sid}')
            return
        if s.status is None:
            self._conn_error(ERR_PROTOCOL, 'DATA до заголовков ответа')
        s.recv_window -= n
        if s.recv_window < 0:
            self._reset_stream(s, ERR_FLOW_CONTROL, timeout)
            return
        if not data and not flags & FLAG_END_STREAM:
            self._p().fear('chatter', 'пустой DATA')
        # выравнивание тоже входит в окно; его отдаём сразу
        if n - len(data):
            self._ack_conn(n - len(data), timeout)
            self._ack_stream(s, n - len(data), timeout)
        self._p().charge(len(data), 'тело ответа в буфере')    # кортизол: живёт, пока вызывающий не прочтёт
        s.body += data
        s.received += len(data)
        if flags & FLAG_END_STREAM:
            self._end_stream(s)

    def _end_stream(self, s):
        s.ended = True
        if s.expected_len is not None and s.received != s.expected_len and not s.head and \
                s.status not in (204, 304):
            s.reset = ERR_PROTOCOL
            raise ProtocolError(f'HTTP/2: content-length {s.expected_len}, а пришло {s.received} байт')

    def _on_headers(self, flags, sid, payload, timeout):
        if sid == 0:
            self._conn_error(ERR_PROTOCOL, 'HEADERS на потоке 0')
        p = self._strip_padding(flags, payload, 'HEADERS')
        if flags & FLAG_PRIORITY:
            if len(p) < 5:
                self._conn_error(ERR_FRAME_SIZE, 'HEADERS: короткий блок приоритета')
            p = p[5:]
        if flags & FLAG_END_HEADERS:
            self._header_block_done(sid, p, flags, timeout)
        else:
            self._p().charge(len(p), 'блок заголовков')
            self._cont = (sid, bytearray(p), flags)

    def _on_continuation(self, flags, sid, payload, timeout):
        if self._cont is None or self._cont[0] != sid:
            self._conn_error(ERR_PROTOCOL, 'CONTINUATION без HEADERS')
        self._p().charge(len(payload), 'блок заголовков')
        self._cont[1].extend(payload)
        if flags & FLAG_END_HEADERS:
            sid, block, hflags = self._cont
            self._cont = None
            self._p().release(len(block))
            self._header_block_done(sid, bytes(block), hflags, timeout)

    def _header_block_done(self, sid, block, flags, timeout):
        try:
            hdrs = self.decoder.decode(block, self._p().creature)  # обязательно: общая динамическая таблица
        except HPACKError as e:
            self._conn_error(ERR_COMPRESSION, str(e))
        s = self.streams.get(sid)
        if s is None or s.cancelled:
            if s is None and sid >= self.next_stream:
                self._conn_error(ERR_PROTOCOL, f'HEADERS для неоткрытого потока {sid}')
            return
        if s.status is None:
            status = None
            out = []
            for n, v in hdrs:
                if n == b':status':
                    if status is not None or out:
                        self._malformed(s, 'повтор :status или он не первым', timeout)
                        return
                    status = v
                elif n.startswith(b':'):
                    self._malformed(s, f'псевдозаголовок {n!r} в ответе', timeout)
                    return
                else:
                    if n != n.lower():
                        self._malformed(s, f'заглавные буквы в имени заголовка {n!r}', timeout)
                        return
                    out.append((n.decode('latin-1'), v.decode('latin-1')))
            if status is None or len(status) != 3 or not status.isdigit():
                self._malformed(s, f'нет или неверный :status {status!r}', timeout)
                return
            code = int(status)
            if 100 <= code < 200:
                if code == 101:
                    self._malformed(s, 'статус 101 в HTTP/2', timeout)
                    return
                if flags & FLAG_END_STREAM:
                    self._malformed(s, '1xx с END_STREAM', timeout)
                    return
                self._p().fear('info', 'ответ 1xx')
                if len(s.informational) < 8:
                    s.informational.append(code)   # для отладки храним первые; копить без конца незачем
                return
            s.status = code
            s.headers = out
            for n, v in out:
                if n == 'content-length':
                    if not _DIGITS.match(v) or (s.expected_len is not None and s.expected_len != int(v)):
                        self._malformed(s, f'неверный content-length {v!r}', timeout)
                        return
                    s.expected_len = int(v)
            if flags & FLAG_END_STREAM:
                self._end_stream(s)
        else:
            if not flags & FLAG_END_STREAM:
                self._malformed(s, 'трейлеры без END_STREAM', timeout)
                return
            s.trailers = [(n.decode('latin-1'), v.decode('latin-1')) for n, v in hdrs if not n.startswith(b':')]
            self._end_stream(s)

    def _malformed(self, s, msg, timeout):
        self._reset_stream(s, ERR_PROTOCOL, timeout)
        if s is self.active:
            raise ProtocolError(f'HTTP/2: неверный ответ: {msg}')

    # --- окна, сброс, освобождение ---
    def _ack_conn(self, n, timeout):
        self.conn_unacked += n
        if self.conn_unacked > self.conn_window_size * self.p.window_update_ratio:
            inc = self.conn_unacked
            self.conn_unacked = 0
            self.recv_window += inc
            self.t.send(frame(WINDOW_UPDATE, 0, 0, struct.pack('>I', inc)), timeout)

    def _ack_stream(self, s, n, timeout):
        if s.ended:
            return
        s.unacked += n
        if s.unacked > self.our_initial_window * self.p.window_update_ratio:
            inc = s.unacked
            s.unacked = 0
            s.recv_window += inc
            self.t.send(frame(WINDOW_UPDATE, 0, s.id, struct.pack('>I', inc)), timeout)

    def _consumed(self, s, n, timeout):
        self._ack_conn(n, timeout)
        self._ack_stream(s, n, timeout)

    def _reset_stream(self, s, code, timeout):
        if not s.ended or s.reset is None:
            try:
                self.t.send(frame(RST_STREAM, 0, s.id, struct.pack('>I', code)), timeout)
            except OSError:
                self.closed = True
        s.reset = code
        s.ended = True

    def _cancel(self, s):
        s.cancelled = True
        if s.body:
            # непрочитанное — потреблено (окно соединения), иначе сервер упрётся
            n = len(s.body)
            s.body = bytearray()
            self._p().release(n)
            self._ack_conn(n, self.timeout)
        self._reset_stream(s, ERR_CANCEL, self.timeout)

    def _release(self, s):
        if self.active is s:
            self.active = None
        if s.ended and not s.cancelled:
            self.streams.pop(s.id, None)
        # брошенные потоки держим, чтобы правильно учитывать их запоздалые DATA; старые чистим
        if len(self.streams) > 16:
            for k in sorted(self.streams)[:-8]:
                self.streams.pop(k, None)

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                last = 0
                self.t.send(frame(GOAWAY, 0, 0, struct.pack('>II', last, ERR_NO_ERROR)), self.timeout)
            except OSError:
                pass  # закрываем всё равно


_HANDLERS = FrozenMap({
    DATA: H2Connection._on_data, HEADERS: H2Connection._on_headers, PRIORITY: H2Connection._on_priority,
    RST_STREAM: H2Connection._on_rst, SETTINGS: H2Connection._on_settings,
    PUSH_PROMISE: H2Connection._on_push_promise, PING: H2Connection._on_ping, GOAWAY: H2Connection._on_goaway,
    WINDOW_UPDATE: H2Connection._on_window_update, CONTINUATION: H2Connection._on_continuation,
})
