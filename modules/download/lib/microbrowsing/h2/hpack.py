# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""HPACK — сжатие заголовков HTTP/2 (RFC 7541): кодировщик и декодер."""

from .._const import FrozenMap
from ..errors import ProtocolError
from ..veg import own_creature
from .hpack_tables import HUFFMAN_CODES, STATIC_TABLE

__all__ = ['Encoder', 'Decoder', 'huffman_encode', 'huffman_decode', 'HPACKError']

ENTRY_OVERHEAD = 32  # RFC 7541 §4.1


class HPACKError(ProtocolError):
    """Ошибка сжатия заголовков (COMPRESSION_ERROR в HTTP/2)."""


# --- Хаффман ------------------------------------------------------------------------------------

def _build_huffman_fsm():
    """Автомат декодирования по 4 бита: (узел, полубайт) → (следующий узел, символ или -1, ошибка).

    Узлы — внутренние вершины дерева кодов; 0 — корень. Строится один раз при импорте, дальше не меняется.
    """
    children = [[-1, -1]]  # внутренние узлы: [левый, правый]; лист кодируется как -(символ+2)
    for sym, (code, length) in enumerate(HUFFMAN_CODES):
        node = 0
        for i in range(length - 1, -1, -1):
            bit = (code >> i) & 1
            if i == 0:
                children[node][bit] = -(sym + 2)
            else:
                nxt = children[node][bit]
                if nxt == -1:
                    children.append([-1, -1])
                    nxt = len(children) - 1
                    children[node][bit] = nxt
                node = nxt
    # Узлы, в которых можно закончить строку: путь от корня — одни единицы, глубина < 8.
    accept = [False] * len(children)
    node, depth = 0, 0
    while node >= 0 and depth < 8:
        accept[node] = True
        node = children[node][1]
        depth += 1
    table = []
    for node in range(len(children)):
        row = []
        for nib in range(16):
            cur, sym, bad = node, -1, False
            for i in range(3, -1, -1):
                nxt = children[cur][(nib >> i) & 1]
                if nxt < -1:
                    s = -nxt - 2
                    if s == 256:
                        bad = True
                        break
                    sym = s
                    cur = 0
                else:
                    cur = nxt
            row.append((cur, sym, bad))
        table.append(tuple(row))
    return tuple(table), tuple(accept)


_FSM, _ACCEPT = _build_huffman_fsm()


def huffman_decode(data: bytes) -> bytes:
    """Раскодировать строку Хаффмана; мусор, EOS или неверное дополнение — HPACKError."""
    out = bytearray()
    node = 0
    fsm = _FSM
    for byte in data:
        node, sym, bad = fsm[node][byte >> 4]
        if bad:
            raise HPACKError('HPACK: символ EOS внутри строки Хаффмана')
        if sym >= 0:
            out.append(sym)
        node, sym, bad = fsm[node][byte & 15]
        if bad:
            raise HPACKError('HPACK: символ EOS внутри строки Хаффмана')
        if sym >= 0:
            out.append(sym)
    if not _ACCEPT[node]:
        raise HPACKError('HPACK: неверное дополнение строки Хаффмана')
    return bytes(out)


def huffman_length(data: bytes) -> int:
    bits = 0
    for b in data:
        bits += HUFFMAN_CODES[b][1]
    return (bits + 7) >> 3


def huffman_encode(data: bytes) -> bytes:
    acc = 0
    bits = 0
    for b in data:
        code, length = HUFFMAN_CODES[b]
        acc = (acc << length) | code
        bits += length
    pad = (-bits) % 8
    acc = (acc << pad) | ((1 << pad) - 1)
    bits += pad
    return acc.to_bytes(bits // 8, 'big')


# --- Целые и строки -----------------------------------------------------------------------------

def encode_int(value: int, prefix_bits: int, first_byte: int) -> bytes:
    limit = (1 << prefix_bits) - 1
    if value < limit:
        return bytes([first_byte | value])
    out = bytearray([first_byte | limit])
    value -= limit
    while value >= 128:
        out.append((value & 127) | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def decode_int(data, pos: int, prefix_bits: int):
    if pos >= len(data):
        raise HPACKError('HPACK: блок заголовков оборван посреди числа')
    limit = (1 << prefix_bits) - 1
    value = data[pos] & limit
    pos += 1
    if value < limit:
        return value, pos
    shift = 0
    while True:
        if pos >= len(data):
            raise HPACKError('HPACK: блок заголовков оборван посреди числа')
        b = data[pos]
        pos += 1
        value += (b & 127) << shift
        shift += 7
        if not b & 128:
            break
        if shift > 28:
            raise HPACKError('HPACK: слишком большое число')
    return value, pos


def encode_str(data: bytes, huffman: bool | None = None) -> bytes:
    """huffman=None — Хаффман, если строго короче (как делает Chrome)."""
    if huffman is None:
        hl = huffman_length(data)
        huffman = hl < len(data)
    if huffman:
        enc = huffman_encode(data)
        return encode_int(len(enc), 7, 0x80) + enc
    return encode_int(len(data), 7, 0) + data


def decode_str(data, pos: int, limit: int, creature=None):
    huff = pos < len(data) and bool(data[pos] & 0x80)
    n, pos = decode_int(data, pos, 7)
    if pos + n > len(data):
        raise HPACKError('HPACK: строка выходит за край блока заголовков')
    if n > limit:
        raise HPACKError(f'HPACK: строка длиной {n} больше допустимого {limit}')
    if creature is not None:
        creature.stress(1 + (n >> 8), 'строка HPACK')
    raw = bytes(data[pos:pos + n])
    pos += n
    return (huffman_decode(raw) if huff else raw), pos, huff


# --- Динамическая таблица -----------------------------------------------------------------------

class _Table:
    __slots__ = ('entries', 'size', 'max_size')

    def __init__(self, max_size: int):
        self.entries = []  # новые — в начале
        self.size = 0
        self.max_size = max_size

    def _evict(self):
        while self.size > self.max_size and self.entries:
            n, v = self.entries.pop()
            self.size -= ENTRY_OVERHEAD + len(n) + len(v)

    def resize(self, max_size: int):
        self.max_size = max_size
        self._evict()

    def add(self, name: bytes, value: bytes):
        sz = ENTRY_OVERHEAD + len(name) + len(value)
        if sz > self.max_size:
            self.entries.clear()
            self.size = 0
            return
        self.entries.insert(0, (name, value))
        self.size += sz
        self._evict()

    def get(self, index: int):
        if index <= 0:
            raise HPACKError('HPACK: индекс 0')
        if index <= len(STATIC_TABLE):
            n, v = STATIC_TABLE[index - 1]
            return n.encode(), v.encode()
        i = index - len(STATIC_TABLE) - 1
        if i >= len(self.entries):
            raise HPACKError(f'HPACK: индекс {index} вне таблицы')
        return self.entries[i]


def _static_maps():
    full, by_name = {}, {}
    for i, (n, v) in enumerate(STATIC_TABLE, 1):
        full.setdefault((n.encode(), v.encode()), i)
        by_name.setdefault(n.encode(), i)
    return FrozenMap(full), FrozenMap(by_name)


_STATIC_FULL, _STATIC_NAME = _static_maps()


class Decoder:
    """Декодер блока заголовков. Состояние — динамическая таблица соединения."""

    def __init__(self, max_table_size: int = 4096, max_header_list_size: int = 262144):
        self.table = _Table(max_table_size)
        self.settings_max = max_table_size  # что мы объявили в SETTINGS_HEADER_TABLE_SIZE
        self.max_header_list_size = max_header_list_size
        self.trace = None  # для инструментов: список описаний представлений

    def decode(self, block: bytes, creature=None) -> list:
        """Блок → список (имя, значение) в bytes. creature — организм процесса (не задан — свой)."""
        c = own_creature(creature)
        c.stress(1 + (len(block) >> 8), 'блок заголовков HPACK')
        out = []
        total = 0
        pos = 0
        n = len(block)
        allow_size_update = True
        trace = self.trace
        limit = self.max_header_list_size
        while pos < n:
            c.stress(1, 'поле HPACK')
            b = block[pos]
            if b & 0x80:  # индексированное поле
                idx, pos = decode_int(block, pos, 7)
                name, value = self.table.get(idx)
                if trace is not None:
                    trace.append(('indexed', idx))
            elif b & 0xE0 == 0x20:  # обновление размера
                if not allow_size_update:
                    raise HPACKError('HPACK: обновление размера таблицы не в начале блока')
                size, pos = decode_int(block, pos, 5)
                if size > self.settings_max:
                    raise HPACKError(f'HPACK: размер таблицы {size} больше объявленного {self.settings_max}')
                self.table.resize(size)
                if trace is not None:
                    trace.append(('size_update', size))
                continue
            else:
                if b & 0xC0 == 0x40:
                    kind, pbits = 'incremental', 6
                elif b & 0xF0 == 0x10:
                    kind, pbits = 'never', 4
                else:
                    kind, pbits = 'without', 4
                idx, pos = decode_int(block, pos, pbits)
                nh = None
                if idx:
                    name = self.table.get(idx)[0]
                else:
                    name, pos, nh = decode_str(block, pos, limit, c)
                value, pos, vh = decode_str(block, pos, limit, c)
                if kind == 'incremental':
                    self.table.add(name, value)
                if trace is not None:
                    trace.append((kind, idx, nh, vh))
            allow_size_update = False
            total += len(name) + len(value) + ENTRY_OVERHEAD
            if total > limit:
                raise HPACKError(f'HPACK: список заголовков больше {limit} байт')
            out.append((name, value))
        return out


class Encoder:
    """Кодировщик блока заголовков в манере Chrome (факты — по снимку, см. отчёт).

    Политика индексирования (index_policy): 'chrome' — индексировать всё, кроме псевдозаголовков,
    но :authority индексировать; Хаффман — когда короче.
    """

    def __init__(self, index_policy: str = 'chrome', huffman: str = 'shorter'):
        self.table = _Table(4096)
        self.index_policy = index_policy
        self.huffman = huffman
        self._min_since = None
        self._final = None

    def set_max_table_size(self, size: int):
        """Сервер прислал SETTINGS_HEADER_TABLE_SIZE; обновление уйдёт в начале следующего блока (RFC 7541 §4.2)."""
        size = int(size)
        if self._final is None and size == self.table.max_size:
            return
        self._min_since = size if self._min_since is None else min(self._min_since, size)
        self._final = size
        self.table.resize(size)

    def _should_index(self, name: bytes) -> bool:
        if self.index_policy == 'none':
            return False
        if name.startswith(b':'):
            return name == b':authority'
        return True

    def _huff(self):
        return None if self.huffman == 'shorter' else (self.huffman == 'always')

    def encode(self, headers) -> bytes:
        out = bytearray()
        if self._final is not None:
            if self._min_since < self._final:
                out += encode_int(self._min_since, 5, 0x20)
            out += encode_int(self._final, 5, 0x20)
            self._min_since = self._final = None
        hf = self._huff()
        for name, value in headers:
            if isinstance(name, str):
                name = name.encode('latin-1')
            if isinstance(value, str):
                value = value.encode('latin-1')
            full = _STATIC_FULL.get((name, value))
            if full is None:
                for i, e in enumerate(self.table.entries):
                    if e == (name, value):
                        full = len(STATIC_TABLE) + 1 + i
                        break
            if full is not None:
                out += encode_int(full, 7, 0x80)
                continue
            name_idx = _STATIC_NAME.get(name)
            if name_idx is None:
                for i, e in enumerate(self.table.entries):
                    if e[0] == name:
                        name_idx = len(STATIC_TABLE) + 1 + i
                        break
            if self._should_index(name):
                if name_idx:
                    out += encode_int(name_idx, 6, 0x40)
                else:
                    out += b'\x40' + encode_str(name, hf)
                self.table.add(name, value)
            else:
                if name_idx:
                    out += encode_int(name_idx, 4, 0x00)
                else:
                    out += b'\x00' + encode_str(name, hf)
            out += encode_str(value, hf)
        return bytes(out)
