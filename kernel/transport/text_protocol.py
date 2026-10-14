# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Текстовый протокол (ТЗ 1.11б §2.5): одна строка на сообщение — для чужих программ и человека.

Кодирование: текстовые чанки склеиваются; бинарный чанк — заглушка в видимой форме чанка (канон 010 §6) либо
data-URI, если тело не больше `inline_binary_limit` (по умолчанию -1: всегда заглушка); мета, идентификаторы,
автор, время не едут (паспорт честен: `lossy`); переносы: сначала живой `\\v` → `\\v\\v`, затем `\\n` → `\\v`;
терминатор `\\r\\n`. Декодирование: конец сообщения — `\\n`, `\\r` перед ним съедается; UTF-8 с заменой и
диагностикой; `\\v\\v` → `\\v`, одиночный `\\v` → `\\n`; хвост без терминатора при конце потока — сообщение.
Объектов нет. `str.splitlines()` здесь запрещён (рвёт по `\\v`).

Модуль — лист в части ядра (сущности и слой 11а импортируются, ядро — нет).
"""
import base64

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.entities.message import Message
from kernel.serialization import format as fmt
from kernel.transport.errors import TransportProtocolError
from kernel.serialization.structural import PackNeedsAsyncError
from kernel.transport.protocol import (KIND_MESSAGE, DecodedUnit, Diagnostic, TransportCapabilities, TransportDecoder,
                                       TransportProtocol)

CAPABILITIES = TransportCapabilities(encode_text_chunks=True, encode_binary_chunks=True, encode_meta_and_ids=False,
                                     encode_objects=False, decode_text_chunks=True, decode_binary_chunks=False,
                                     decode_meta_and_ids=False, decode_objects=False, lossy=True)
TERMINATOR = b'\r\n'
VT = '\v'
DEFAULT_BINARY_TYPE = 'application/octet-stream'
#: Код диагностики невалидного UTF-8.
DIAGNOSTIC_INVALID_UTF8 = 'invalid_utf8'
_BINARY = (BinaryChunk, DetachedBinaryChunk)


def encode_line_breaks(text):
    """Сначала экран живого `\\v`, затем перенос — порядок строг (иначе закодированный перенос неотличим от экрана)."""
    return text.replace(VT, VT + VT).replace('\n', VT)


def decode_line_breaks(text):
    """Слева направо: `\\v\\v` → `\\v`, одиночный `\\v` → `\\n` — автомат на два состояния."""
    if VT not in text:
        return text
    out = []
    pending = False
    for char in text:
        if char == VT:
            if pending:
                out.append(VT)
                pending = False
            else:
                pending = True
            continue
        if pending:
            out.append('\n')
            pending = False
        out.append(char)
    if pending:
        out.append('\n')
    return ''.join(out)


def _join(parts):
    out = []
    last_stub = False
    for text, is_stub in parts:
        if not text:
            continue
        if out and (is_stub or last_stub) and not out[-1][-1].isspace() and not text[0].isspace():
            out.append(' ')
        out.append(text)
        last_stub = is_stub
    return ''.join(out)


class TextTransportProtocol(TransportProtocol):
    def __init__(self, *, unpack_context, inline_binary_limit=-1, max_line_bytes=fmt.DEFAULT_MAX_BLOCK_BYTES):
        if unpack_context is None:
            raise TypeError('TextTransportProtocol: нужен контекст восстановления 11а (с ядром или без)')
        if not isinstance(inline_binary_limit, int) or isinstance(inline_binary_limit, bool):
            raise TypeError(f'inline_binary_limit — целое число байт (-1: всегда заглушка), получено {inline_binary_limit!r}')
        if not isinstance(max_line_bytes, int) or isinstance(max_line_bytes, bool) or max_line_bytes < 1:
            raise ValueError(f'max_line_bytes — целое ≥ 1, получено {max_line_bytes!r}')
        self._context = unpack_context
        self._inline_limit = inline_binary_limit
        self._max_line = max_line_bytes

    @property
    def capabilities(self):
        return CAPABILITIES

    @property
    def max_unit_bytes(self):
        """Потолок строки — единицы текстового протокола (ТЗ 1.15ж, пакет 6.23: TRN-09/10)."""
        return self._max_line

    @property
    def inline_binary_limit(self):
        return self._inline_limit

    def _data_uri(self, chunk, body):
        return f'data:{chunk.type_hint or DEFAULT_BINARY_TYPE};base64,' + base64.b64encode(bytes(body)).decode('ascii')

    def _parts(self, message, bodies):
        parts = []
        for chunk in message.chunks_non_atomic():
            if isinstance(chunk, TextChunk):
                parts.append((chunk.text, False))
            elif isinstance(chunk, _BINARY):
                body = bodies.get(id(chunk))
                parts.append((self._data_uri(chunk, body) if body is not None else chunk.visible_name, True))
            else:
                raise TypeError(f'текстовый протокол: чанк {type(chunk).__name__} не поддержан')
        return parts

    def _wants_inline(self, chunk):
        return isinstance(chunk, _BINARY) and 0 <= chunk.size <= self._inline_limit

    def _finish(self, message, bodies):
        line = encode_line_breaks(_join(self._parts(message, bodies)))
        return line.encode('utf-8') + TERMINATOR, None

    def encode_message(self, message, modes=None):
        if not isinstance(message, Message):
            raise TypeError(f'сообщение — Message, получено {type(message).__name__}')
        bodies = {}
        for chunk in message.chunks_non_atomic():
            if self._wants_inline(chunk):
                body = chunk.try_read_all(limit=chunk.size)
                if body is None:
                    raise PackNeedsAsyncError(f'чанк {chunk.visible_name}: тело холодное — кодируй асинхронно')
                bodies[id(chunk)] = body
        return self._finish(message, bodies)

    async def encode_message_async(self, message, modes=None):
        if not isinstance(message, Message):
            raise TypeError(f'сообщение — Message, получено {type(message).__name__}')
        bodies = {}
        for chunk in message.chunks_non_atomic():
            if self._wants_inline(chunk):
                bodies[id(chunk)] = await chunk.read_all_async(limit=chunk.size)
        return self._finish(message, bodies)

    def encode_object(self, value):
        self._refuse_objects()

    async def encode_object_async(self, value):
        self._refuse_objects()

    def decoder(self):
        return _TextDecoder(self._context, self._max_line)


class _TextDecoder(TransportDecoder):
    def __init__(self, context, max_line):
        self._context = context
        self._max_line = max_line
        # Хвост незаконченной строки — порциями, как пришёл, и его длина: склейка одна, на переводе строки. Рост
        # одного `bytearray` порциями по килобайту копировал бы буфер при каждом расширении, и цена шагала бы за
        # размером кучи (ТЗ 1.15ж, пакет 4.6: TRN-09; найдено полным прогоном). Каждая порция просматривается один раз.
        self._parts = []
        self._pending = 0
        self._position = 0

    def _message(self, raw):
        diagnostics = ()
        try:
            text = raw.decode('utf-8')
        except UnicodeDecodeError as error:
            text = raw.decode('utf-8', errors='replace')
            diagnostics = (Diagnostic(DIAGNOSTIC_INVALID_UTF8,
                                      f'невалидный UTF-8 в голом тексте (байт {self._position + error.start}) заменён U+FFFD',
                                      self._position + error.start),)
        text = decode_line_breaks(text)
        chunks = () if not text else (self._context.make_text_chunk(text, None, 'txt', None),)
        message = self._context.make_message(chunks, None, None, None)
        return DecodedUnit(KIND_MESSAGE, message, diagnostics)

    def feed(self, data):
        if type(data) is not bytes:
            data = bytes(data)
        parts = self._parts
        units = []
        start = 0                                  # начало ещё не разобранной части порции
        while True:
            cut = data.find(b'\n', start)
            if cut < 0:
                rest = len(data) - start
                if rest:
                    if self._pending + rest > self._max_line:
                        # Строка без конца длиннее потолка: хвост не растёт без края (ТЗ 1.15ж, пакет 6.23: TRN-10).
                        raise TransportProtocolError(f'строка текстового протокола длиннее потолка {self._max_line} '
                                                     f'байт (transport_max_unit_bytes) без перевода строки',
                                                     position=self._position, tail=self._head(data[start:]))
                    parts.append(data[start:] if start else data)
                    self._pending += rest
                break
            length = self._pending + cut - start
            if length > self._max_line + 1:
                raise TransportProtocolError(f'строка текстового протокола {length} байт длиннее потолка '
                                             f'{self._max_line}', position=self._position,
                                             tail=self._head(data[start:cut]))
            if parts:
                parts.append(data[start:cut])
                raw = b''.join(parts)
                parts.clear()
                self._pending = 0
            else:
                raw = data[start:cut]
            if raw.endswith(b'\r'):
                raw = raw[:-1]
            units.append(self._message(raw))
            self._position += length + 1
            start = cut + 1
        return tuple(units)

    def _head(self, piece):
        """Первые байты строки для диагностики отказа."""
        return bytes((self._parts[0] if self._parts else piece)[:32])

    def finish(self):
        if not self._parts:
            return ()
        raw = b''.join(self._parts)
        self._parts.clear()
        self._pending = 0
        unit = self._message(raw)
        self._position += len(raw)
        return (unit,)
