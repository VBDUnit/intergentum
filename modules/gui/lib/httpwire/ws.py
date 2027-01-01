# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Веб-сокеты (RFC 6455) без ввода-вывода: рукопожатие (`Sec-WebSocket-Key` / `Sec-WebSocket-Accept`), кадры
(сборка с маской и без), разбор потока кадров в сообщения с потолком, управляющие кадры, коды закрытия.

Расширений (сжатие, RFC 7692) нет: их биты RSV в кадре — нарушение протокола. Маску клиента и ключ рукопожатия даёт
вызывающий (случайные байты — внешний мир, либа их не берёт). Нарушение — `WsError` с кодом закрытия, которым
сторона, заметившая нарушение, закрывает соединение (RFC 6455 §7.4.1)."""
import base64
import hashlib

from .errors import ProtocolError
from .head import tokens

#: RFC 6455 §1.3: константа, приклеиваемая к ключу клиента перед SHA-1.
GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
VERSION = '13'

OP_CONTINUATION = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA
_DATA = (OP_TEXT, OP_BINARY)
_CONTROL = (OP_CLOSE, OP_PING, OP_PONG)

CLOSE_NORMAL = 1000
CLOSE_GOING_AWAY = 1001
CLOSE_PROTOCOL = 1002
CLOSE_NO_STATUS = 1005           # только наружу: кадр закрытия без кода (в кадре не встречается)
CLOSE_INVALID_DATA = 1007
CLOSE_TOO_BIG = 1009
#: Коды, которые можно слать в кадре (RFC 6455 §7.4.1–§7.4.2): стандартные и зона приложений.
_SENDABLE = frozenset((1000, 1001, 1002, 1003, 1007, 1008, 1009, 1010, 1011)) | frozenset(range(3000, 5000))
#: Потолок полезной нагрузки управляющего кадра (RFC 6455 §5.5).
MAX_CONTROL = 125


class WsError(ProtocolError):
    """Нарушение протокола веб-сокета: `code` — код закрытия, `detail` — что не так."""

    def __init__(self, code, detail):
        self.code = code
        self.detail = detail
        super().__init__(f'веб-сокет {code}: {detail}')


class HandshakeError(ValueError):
    """Запрос или ответ рукопожатия не по RFC 6455 §4: что не так."""


# --- рукопожатие ---

def client_key(nonce):
    """Ключ клиента из 16 случайных байт вызывающего (RFC 6455 §4.1)."""
    if len(nonce) != 16:
        raise ValueError('ключ веб-сокета — ровно 16 случайных байт')
    return base64.b64encode(nonce).decode('ascii')


def accept_for(key):
    """Ответ сервера на ключ клиента: base64(SHA-1(ключ + GUID)) (RFC 6455 §4.2.2)."""
    return base64.b64encode(hashlib.sha1((key + GUID).encode('ascii')).digest()).decode('ascii')


def check_client_request(method, version, headers):
    """Запрос клиента на веб-сокет (RFC 6455 §4.2.1) → ключ клиента; не тот запрос — `HandshakeError`."""
    if method != 'GET' or version != 'HTTP/1.1':
        raise HandshakeError('веб-сокет открывается запросом GET по HTTP/1.1')
    if 'websocket' not in tokens(headers.get('upgrade', '')):
        raise HandshakeError('нет «Upgrade: websocket»')
    if 'upgrade' not in tokens(headers.get('connection', '')):
        raise HandshakeError('нет «Connection: Upgrade»')
    if headers.get('sec-websocket-version', '').strip() != VERSION:
        raise HandshakeError(f'версия протокола веб-сокета — {VERSION}')
    key = headers.get('sec-websocket-key', '').strip()
    try:
        raw = base64.b64decode(key, validate=True)
    except ValueError:
        raw = b''
    if len(raw) != 16:
        raise HandshakeError('Sec-WebSocket-Key — base64 от 16 байт')
    return key


def server_headers(key):
    """Поля ответа 101 на ключ клиента (без строки статуса)."""
    return (('Upgrade', 'websocket'), ('Connection', 'Upgrade'), ('Sec-WebSocket-Accept', accept_for(key)))


def client_headers(key):
    """Поля запроса клиента на веб-сокет (без `Host` и строки запроса)."""
    return (('Upgrade', 'websocket'), ('Connection', 'Upgrade'), ('Sec-WebSocket-Key', key),
            ('Sec-WebSocket-Version', VERSION))


def check_server_response(response, key):
    """Ответ сервера на рукопожатие (RFC 6455 §4.1, шаг клиента); не тот — `HandshakeError`."""
    if response.status != 101:
        raise HandshakeError(f'сервер не перешёл на веб-сокет: {response.status} {response.reason}')
    if 'websocket' not in tokens(response.headers.get('upgrade', '')):
        raise HandshakeError('в ответе нет «Upgrade: websocket»')
    if 'upgrade' not in tokens(response.headers.get('connection', '')):
        raise HandshakeError('в ответе нет «Connection: Upgrade»')
    if response.headers.get('sec-websocket-accept', '').strip() != accept_for(key):
        raise HandshakeError('Sec-WebSocket-Accept не совпал с ключом')
    if response.headers.get('sec-websocket-extensions'):
        raise HandshakeError('сервер включил расширение, которого клиент не просил')


# --- кадры ---

def _mask(payload, key):
    """XOR полезной нагрузки с 4-байтовой маской: целым числом — без цикла по байтам."""
    if not payload:
        return b''
    repeated = (key * (len(payload) // 4 + 1))[:len(payload)]
    return (int.from_bytes(payload, 'big') ^ int.from_bytes(repeated, 'big')).to_bytes(len(payload), 'big')


def build_frame(opcode, payload, *, fin=True, mask_key=None):
    """Кадр: опкод, полезная нагрузка, конец сообщения; `mask_key` — 4 байта маски (кадры клиента маскируются)."""
    if opcode in _CONTROL and (len(payload) > MAX_CONTROL or not fin):
        raise ValueError('управляющий кадр — до 125 байт и не дробится')
    head = bytes(((0x80 if fin else 0) | opcode,))
    mask_bit = 0x80 if mask_key is not None else 0
    size = len(payload)
    if size < 126:
        head += bytes((mask_bit | size,))
    elif size < 1 << 16:
        head += bytes((mask_bit | 126,)) + size.to_bytes(2, 'big')
    else:
        head += bytes((mask_bit | 127,)) + size.to_bytes(8, 'big')
    if mask_key is None:
        return head + bytes(payload)
    if len(mask_key) != 4:
        raise ValueError('маска кадра — ровно 4 байта')
    return head + mask_key + _mask(bytes(payload), mask_key)


def close_payload(code=CLOSE_NORMAL, reason=''):
    """Полезная нагрузка кадра закрытия: код и причина (UTF-8, вместе — до 125 байт)."""
    if code not in _SENDABLE:
        raise ValueError(f'код закрытия {code} нельзя слать (RFC 6455 §7.4)')
    encoded = reason.encode('utf-8')
    if len(encoded) > MAX_CONTROL - 2:
        raise ValueError('причина закрытия — до 123 байт UTF-8')
    return code.to_bytes(2, 'big') + encoded


def parse_close_payload(payload):
    """→ `(код, причина)`; пусто — `(1005, '')`; битый — `WsError`."""
    if not payload:
        return CLOSE_NO_STATUS, ''
    if len(payload) == 1:
        raise WsError(CLOSE_PROTOCOL, 'кадр закрытия из одного байта')
    code = int.from_bytes(payload[:2], 'big')
    if code not in _SENDABLE:
        raise WsError(CLOSE_PROTOCOL, f'код закрытия {code} недопустим')
    try:
        reason = payload[2:].decode('utf-8')
    except UnicodeDecodeError:
        raise WsError(CLOSE_INVALID_DATA, 'причина закрытия — не UTF-8') from None
    return code, reason


class MessageReader:
    """Поток байт → события: `('text', str)`, `('binary', bytes)`, `('ping', bytes)`, `('pong', bytes)`,
    `('close', код, причина)`. `expect_masked` — кадры собеседника обязаны быть маскированы (сервер читает клиента);
    `max_message` — потолок сообщения в байтах (больше — `WsError(1009)` по объявленной длине, до чтения тела)."""

    def __init__(self, *, expect_masked, max_message):
        self._expect_masked = expect_masked
        self._max_message = max_message
        self._buffer = bytearray()
        self._parts = []
        self._size = 0
        self._opcode = None

    def feed(self, data):
        self._buffer += data
        events = []
        while True:
            frame = self._frame()
            if frame is None:
                return events
            event = self._event(*frame)
            if event is not None:
                events.append(event)
                if event[0] == 'close':
                    return events

    def _frame(self):
        buffer = self._buffer
        if len(buffer) < 2:
            return None
        first, second = buffer[0], buffer[1]
        fin, opcode = bool(first & 0x80), first & 0x0F
        if first & 0x70:
            raise WsError(CLOSE_PROTOCOL, 'биты расширений (RSV) без согласованного расширения')
        if opcode not in _DATA + _CONTROL + (OP_CONTINUATION,):
            raise WsError(CLOSE_PROTOCOL, f'неизвестный опкод {opcode:#x}')
        masked, size, at = bool(second & 0x80), second & 0x7F, 2
        if masked != self._expect_masked:
            raise WsError(CLOSE_PROTOCOL, 'кадр клиента без маски' if self._expect_masked else 'кадр сервера с маской')
        if size == 126:
            if len(buffer) < 4:
                return None
            size, at = int.from_bytes(buffer[2:4], 'big'), 4
        elif size == 127:
            if len(buffer) < 10:
                return None
            size, at = int.from_bytes(buffer[2:10], 'big'), 10
            if size >> 63:
                raise WsError(CLOSE_PROTOCOL, 'длина кадра со старшим битом')
        if opcode in _CONTROL and (size > MAX_CONTROL or not fin):
            raise WsError(CLOSE_PROTOCOL, 'управляющий кадр длиннее 125 байт или раздроблен')
        if opcode not in _CONTROL and self._size + size > self._max_message:
            raise WsError(CLOSE_TOO_BIG, f'сообщение больше потолка {self._max_message} байт')
        key = b''
        if masked:
            if len(buffer) < at + 4:
                return None
            key, at = bytes(buffer[at:at + 4]), at + 4
        if len(buffer) < at + size:
            return None
        payload = bytes(buffer[at:at + size])
        del buffer[:at + size]
        return fin, opcode, _mask(payload, key) if masked else payload

    def _event(self, fin, opcode, payload):
        if opcode == OP_CLOSE:
            return ('close',) + parse_close_payload(payload)
        if opcode == OP_PING:
            return 'ping', payload
        if opcode == OP_PONG:
            return 'pong', payload
        if opcode == OP_CONTINUATION:
            if self._opcode is None:
                raise WsError(CLOSE_PROTOCOL, 'продолжение без начала сообщения')
        elif self._opcode is not None:
            raise WsError(CLOSE_PROTOCOL, 'новое сообщение посреди раздробленного')
        else:
            self._opcode = opcode
        self._parts.append(payload)
        self._size += len(payload)
        if not fin:
            return None
        data = b''.join(self._parts)
        opcode, self._opcode, self._parts, self._size = self._opcode, None, [], 0
        if opcode == OP_TEXT:
            try:
                return 'text', data.decode('utf-8')
            except UnicodeDecodeError:
                raise WsError(CLOSE_INVALID_DATA, 'текстовое сообщение — не UTF-8') from None
        return 'binary', data
