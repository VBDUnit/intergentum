# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разметка сообщений D-Bus (спецификация D-Bus, «Marshaling (Wire Format)» и «Message Format») — чистый алгоритм без
ввода-вывода (арх 040 §6.3): нужна приватным актам хранилища ключей Linux (Secret Service, ТЗ
`TZ_kernel_protected_settings` §2.4); сторонних либ в системе нет. Сокет и разговор — в теле акта.

Поддержано то, что нужно клиенту: базовые типы `y b n q i u x t d s o g`, массивы `a…`, структуры `(…)`, словари
`a{…}`, варианты `v`. Пишется little-endian; читается и `l`, и `B`. Выравнивание — от начала сообщения: `offset` —
позиция первого байта значения в сообщении. Значения Python: `b` — bool, целые — int, `d` — float, `s o g` — str,
`ay` — bytes, массив — список, словарь — dict, структура — кортеж, вариант — пара `(сигнатура, значение)`.

Дескрипторы файлов (`h`) не поддержаны — клиенту не нужны."""
import dataclasses
import struct

LITTLE = ord('l')
BIG = ord('B')
PROTOCOL_VERSION = 1
METHOD_CALL, METHOD_RETURN, ERROR, SIGNAL = 1, 2, 3, 4
FLAG_NO_REPLY_EXPECTED = 0x1
FIELD_PATH, FIELD_INTERFACE, FIELD_MEMBER, FIELD_ERROR_NAME, FIELD_REPLY_SERIAL, FIELD_DESTINATION, FIELD_SENDER, \
    FIELD_SIGNATURE = range(1, 9)
_FIELD_TYPES = {FIELD_PATH: 'o', FIELD_INTERFACE: 's', FIELD_MEMBER: 's', FIELD_ERROR_NAME: 's',
                FIELD_REPLY_SERIAL: 'u', FIELD_DESTINATION: 's', FIELD_SENDER: 's', FIELD_SIGNATURE: 'g'}
#: Предел длины сообщения по спецификации — 128 МиБ; больше — ошибка разметки, а не повод читать дальше.
MAX_MESSAGE = 128 * 1024 * 1024

_FIXED = {'y': ('B', 1), 'b': ('I', 4), 'n': ('h', 2), 'q': ('H', 2), 'i': ('i', 4), 'u': ('I', 4), 'x': ('q', 8),
          't': ('Q', 8), 'd': ('d', 8)}
_ALIGN = {'y': 1, 'b': 4, 'n': 2, 'q': 2, 'i': 4, 'u': 4, 'x': 8, 't': 8, 'd': 8, 's': 4, 'o': 4, 'g': 1, 'a': 4,
          '(': 8, '{': 8, 'v': 1}
_BASIC = frozenset('ybnqiuxtdsog')
_RANGES = {'y': (0, 0xFF), 'n': (-0x8000, 0x7FFF), 'q': (0, 0xFFFF), 'i': (-0x80000000, 0x7FFFFFFF),
           'u': (0, 0xFFFFFFFF), 'x': (-(1 << 63), (1 << 63) - 1), 't': (0, (1 << 64) - 1)}


class DBusWireError(ValueError):
    """Сигнатура, значение или байты не по спецификации D-Bus."""


# --- сигнатуры ---

def _complete(signature, start):
    """Конец полного типа, начинающегося в `start`."""
    if start >= len(signature):
        raise DBusWireError(f'сигнатура «{signature}» оборвана')
    code = signature[start]
    if code in _BASIC or code == 'v':
        return start + 1
    if code == 'a':
        if start + 1 < len(signature) and signature[start + 1] == '{':
            key_end = _complete(signature, start + 2)
            if signature[start + 2] not in _BASIC:
                raise DBusWireError(f'ключ словаря в «{signature}» — базовый тип')
            value_end = _complete(signature, key_end)
            if value_end >= len(signature) or signature[value_end] != '}':
                raise DBusWireError(f'словарь в «{signature}» не закрыт')
            return value_end + 1
        return _complete(signature, start + 1)
    if code == '(':
        position = start + 1
        while position < len(signature) and signature[position] != ')':
            position = _complete(signature, position)
        if position >= len(signature) or position == start + 1:
            raise DBusWireError(f'структура в «{signature}» не закрыта или пуста')
        return position + 1
    raise DBusWireError(f'тип «{code}» в сигнатуре «{signature}» не поддержан')


def split_signature(signature):
    """Сигнатура → список полных типов."""
    if not isinstance(signature, str):
        raise DBusWireError('сигнатура — строка')
    out, position = [], 0
    while position < len(signature):
        end = _complete(signature, position)
        out.append(signature[position:end])
        position = end
    return out


# --- запись ---

class _Writer:
    def __init__(self, offset):
        self.base = offset
        self.data = bytearray()

    @property
    def position(self):
        return self.base + len(self.data)

    def pad(self, alignment):
        self.data += b'\x00' * (-self.position % alignment)

    def put(self, code, value):
        fmt, size = _FIXED[code]
        self.pad(size)
        self.data += struct.pack('<' + fmt, value)

    def write(self, kind, value):
        code = kind[0]
        if code in _FIXED:
            if code == 'b':
                if not isinstance(value, bool):
                    raise DBusWireError(f'«b» — bool, получено {type(value).__name__}')
                self.put('b', int(value))
            elif code == 'd':
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise DBusWireError(f'«d» — число, получено {type(value).__name__}')
                self.put('d', float(value))
            else:
                if isinstance(value, bool) or not isinstance(value, int):
                    raise DBusWireError(f'«{code}» — целое, получено {type(value).__name__}')
                low, high = _RANGES[code]
                if not low <= value <= high:
                    raise DBusWireError(f'«{code}» — от {low} до {high}, получено {value}')
                self.put(code, value)
        elif code in 'so':
            if not isinstance(value, str):
                raise DBusWireError(f'«{code}» — строка, получено {type(value).__name__}')
            if code == 'o' and not value.startswith('/'):
                raise DBusWireError(f'путь объекта начинается с «/», получено «{value}»')
            raw = value.encode('utf-8')
            self.put('u', len(raw))
            self.data += raw + b'\x00'
        elif code == 'g':
            raw = value.encode('ascii') if isinstance(value, str) else None
            if raw is None or len(raw) > 255:
                raise DBusWireError('«g» — строка сигнатуры до 255 знаков')
            self.data += bytes((len(raw),)) + raw + b'\x00'
        elif code == 'v':
            if not (isinstance(value, tuple) and len(value) == 2):
                raise DBusWireError('«v» — пара (сигнатура, значение)')
            inner, item = value
            if len(split_signature(inner)) != 1:
                raise DBusWireError(f'сигнатура варианта — один полный тип, получено «{inner}»')
            self.write('g', inner)
            self.write(inner, item)
        elif code == '(':
            parts = split_signature(kind[1:-1])
            if not isinstance(value, (tuple, list)) or len(value) != len(parts):
                raise DBusWireError(f'структура «{kind}» — {len(parts)} полей')
            self.pad(8)
            for part, item in zip(parts, value):
                self.write(part, item)
        elif code == 'a':
            element = kind[1:]
            self.pad(4)
            length_at = len(self.data)
            self.data += b'\x00\x00\x00\x00'
            self.pad(_ALIGN[element[0]])
            start = len(self.data)
            if element == 'y':
                if not isinstance(value, (bytes, bytearray)):
                    raise DBusWireError(f'«ay» — bytes, получено {type(value).__name__}')
                self.data += bytes(value)
            elif element[0] == '{':
                if not isinstance(value, dict):
                    raise DBusWireError(f'«{kind}» — dict, получено {type(value).__name__}')
                key_kind, value_kind = split_signature(element[1:-1])
                for key, item in value.items():
                    self.pad(8)
                    self.write(key_kind, key)
                    self.write(value_kind, item)
            else:
                if not isinstance(value, (list, tuple)):
                    raise DBusWireError(f'«{kind}» — список, получено {type(value).__name__}')
                for item in value:
                    self.write(element, item)
            struct.pack_into('<I', self.data, length_at, len(self.data) - start)
        else:
            raise DBusWireError(f'тип «{code}» не поддержан')


def marshal(signature, values, offset=0):
    """Значения по сигнатуре → байты; выравнивание — от начала сообщения (`offset` — позиция первого байта)."""
    kinds = split_signature(signature)
    if len(kinds) != len(values):
        raise DBusWireError(f'сигнатура «{signature}» — {len(kinds)} значений, получено {len(values)}')
    writer = _Writer(offset)
    for kind, value in zip(kinds, values):
        writer.write(kind, value)
    return bytes(writer.data)


# --- чтение ---

class _Reader:
    def __init__(self, data, endian, offset):
        self.data = data
        self.endian = endian
        self.position = offset

    def need(self, size):
        if self.position + size > len(self.data):
            raise DBusWireError('байты оборваны')

    def pad(self, alignment):
        self.position += -self.position % alignment

    def get(self, code):
        fmt, size = _FIXED[code]
        self.pad(size)
        self.need(size)
        value = struct.unpack_from(self.endian + fmt, self.data, self.position)[0]
        self.position += size
        return value

    def read(self, kind):
        code = kind[0]
        if code == 'b':
            value = self.get('b')
            if value not in (0, 1):
                raise DBusWireError(f'«b» — 0 или 1, получено {value}')
            return bool(value)
        if code in _FIXED:
            return self.get(code)
        if code in 'so':
            size = self.get('u')
            self.need(size + 1)
            raw = self.data[self.position:self.position + size]
            self.position += size + 1
            return raw.decode('utf-8')
        if code == 'g':
            self.need(1)
            size = self.data[self.position]
            self.need(size + 2)
            raw = self.data[self.position + 1:self.position + 1 + size]
            self.position += size + 2
            return raw.decode('ascii')
        if code == 'v':
            inner = self.read('g')
            if len(split_signature(inner)) != 1:
                raise DBusWireError(f'сигнатура варианта — один полный тип, получено «{inner}»')
            return inner, self.read(inner)
        if code == '(':
            self.pad(8)
            return tuple(self.read(part) for part in split_signature(kind[1:-1]))
        if code == 'a':
            element = kind[1:]
            size = self.get('u')
            if size > MAX_MESSAGE:
                raise DBusWireError(f'массив {size} байт — больше предела сообщения')
            self.pad(_ALIGN[element[0]])
            end = self.position + size
            self.need(size)
            if element == 'y':
                value = bytes(self.data[self.position:end])
                self.position = end
                return value
            if element[0] == '{':
                key_kind, value_kind = split_signature(element[1:-1])
                out = {}
                while self.position < end:
                    self.pad(8)
                    key = self.read(key_kind)
                    out[key] = self.read(value_kind)
                return out
            out = []
            while self.position < end:
                out.append(self.read(element))
            return out
        raise DBusWireError(f'тип «{code}» не поддержан')


def unmarshal(signature, data, offset=0, *, endian='<'):
    """Байты от `offset` → `(список значений, позиция после)`; выравнивание — от начала `data`."""
    reader = _Reader(data, endian, offset)
    values = [reader.read(kind) for kind in split_signature(signature)]
    return values, reader.position


# --- сообщения ---

@dataclasses.dataclass(frozen=True)
class Message:
    type: int
    flags: int
    serial: int
    fields: dict
    body: list

    @property
    def path(self):
        return self.fields.get(FIELD_PATH)

    @property
    def interface(self):
        return self.fields.get(FIELD_INTERFACE)

    @property
    def member(self):
        return self.fields.get(FIELD_MEMBER)

    @property
    def error_name(self):
        return self.fields.get(FIELD_ERROR_NAME)

    @property
    def reply_serial(self):
        return self.fields.get(FIELD_REPLY_SERIAL)

    @property
    def sender(self):
        return self.fields.get(FIELD_SENDER)

    @property
    def signature(self):
        return self.fields.get(FIELD_SIGNATURE, '')


def build_message(kind, serial, fields, signature='', body=(), flags=0):
    """Сообщение целиком: заголовок, поля, выравнивание до 8, тело."""
    if not 0 < serial <= 0xFFFFFFFF:
        raise DBusWireError(f'номер сообщения — от 1 до 2³²−1, получено {serial}')
    fields = {code: value for code, value in fields.items() if value is not None}
    if signature:
        fields[FIELD_SIGNATURE] = signature
    body_bytes = marshal(signature, list(body)) if signature else b''
    header = struct.pack('<BBBBII', LITTLE, kind, flags, PROTOCOL_VERSION, len(body_bytes), serial)
    pairs = [(code, (_FIELD_TYPES[code], value)) for code, value in sorted(fields.items())]
    header += marshal('a(yv)', [pairs], offset=len(header))
    header += b'\x00' * (-len(header) % 8)
    return header + body_bytes


def method_call(serial, *, destination, path, interface, member, signature='', body=(), flags=0):
    return build_message(METHOD_CALL, serial, {FIELD_DESTINATION: destination, FIELD_PATH: path,
                                               FIELD_INTERFACE: interface, FIELD_MEMBER: member},
                         signature, body, flags)


def method_return(serial, *, reply_serial, destination, signature='', body=()):
    return build_message(METHOD_RETURN, serial, {FIELD_REPLY_SERIAL: reply_serial, FIELD_DESTINATION: destination},
                         signature, body, FLAG_NO_REPLY_EXPECTED)


def error_message(serial, *, reply_serial, destination, name, text):
    return build_message(ERROR, serial, {FIELD_REPLY_SERIAL: reply_serial, FIELD_DESTINATION: destination,
                                         FIELD_ERROR_NAME: name}, 's', [text], FLAG_NO_REPLY_EXPECTED)


def parse_message(data):
    """Первое сообщение из `data` → `(Message, сколько байт занято)`; байтов на целое сообщение мало — `None`."""
    if len(data) < 16:
        return None
    endian_byte = data[0]
    if endian_byte == LITTLE:
        endian = '<'
    elif endian_byte == BIG:
        endian = '>'
    else:
        raise DBusWireError(f'байт порядка «{chr(endian_byte)}» — не «l» и не «B»')
    kind, flags, version, body_length, serial, fields_length = struct.unpack_from(endian + 'BBBIII', data, 1)
    if version != PROTOCOL_VERSION:
        raise DBusWireError(f'версия протокола {version}, известна {PROTOCOL_VERSION}')
    header_end = 16 + fields_length
    body_start = header_end + (-header_end % 8)
    total = body_start + body_length
    if total > MAX_MESSAGE:
        raise DBusWireError(f'сообщение {total} байт — больше предела спецификации')
    if len(data) < total:
        return None
    [pairs], _ = unmarshal('a(yv)', data, 12, endian=endian)
    fields = {code: value for code, (_signature, value) in pairs}
    signature = fields.get(FIELD_SIGNATURE, '')
    body, end = unmarshal(signature, data[:total], body_start, endian=endian) if signature else ([], body_start)
    if end != total:
        raise DBusWireError('тело сообщения не совпало с длиной из заголовка')
    return Message(kind, flags, serial, fields, body), total


def auth_external(uid):
    """Строка авторизации `EXTERNAL`: uid процесса десятичным текстом в шестнадцатеричной записи байт."""
    return b'AUTH EXTERNAL ' + str(uid).encode('ascii').hex().encode('ascii') + b'\r\n'
