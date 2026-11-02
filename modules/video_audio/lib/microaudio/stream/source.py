# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Источник файла окнами: байты, объект с .size и .read(offset, n) или путь через дверь хоста.

Либа не держит файл целиком: читает только нужные окна (шапку, оглавление, кадры по ходу декода).
Окно кэшируется (по умолчанию 1 МиБ), так что мелкие чтения заголовков кадров не бьют в источник.

Контракт объекта источника (тот же, что у двери хоста file_open):
    size                  -- int >= 0, длина в байтах;
    read(offset, n)       -- bytes-подобное длины n, меньше -- только у конца файла;
    close()               -- (опц.) освободить; либа зовёт его только для источников, которые открыла
                             сама (по пути через дверь).
"""
from ..core.common import ArgumentError, MalformedError, UnsupportedError
from ..host import get_host

_SRC_WINDOW = 1 << 20


class _BytesSource:
    """Байты в памяти как источник (общий путь для старого API)."""
    __slots__ = ('_mv', 'size')

    def __init__(self, data):
        self._mv = memoryview(data).cast('B')
        self.size = len(self._mv)

    def read(self, offset, n):
        return bytes(self._mv[offset:offset + n])


def _src_is_bytes(x):
    return isinstance(x, (bytes, bytearray, memoryview))


def _src_open(source):
    """-> (объект источника, открыт_нами). Путь -- через дверь хоста file_open."""
    if _src_is_bytes(source):
        return _BytesSource(source), False
    if isinstance(source, str) or hasattr(source, '__fspath__'):
        path = source if isinstance(source, str) else source.__fspath__()
        if not isinstance(path, str):
            raise ArgumentError('source path must be str')
        door = get_host()
        opener = getattr(door, 'file_open', None)
        if not callable(opener):
            raise UnsupportedError('host door has no file_open: pass bytes or a source object instead of a path')
        try:
            obj = opener(path)
        except OSError as e:
            raise ArgumentError('cannot open source %r: %s' % (path, e)) from None
        _src_check(obj)
        return obj, True
    _src_check(source)
    return source, False


def _src_check(obj):
    size = getattr(obj, 'size', None)
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise ArgumentError('source.size must be an int >= 0')
    if not callable(getattr(obj, 'read', None)):
        raise ArgumentError('source must have read(offset, n)')


def _src_close(obj, owned):
    if owned:
        c = getattr(obj, 'close', None)
        if callable(c):
            try:
                c()
            except OSError:
                pass


class _Win:
    """Окно-кэш поверх источника. get(off, n) -> bytes (короче n только у конца файла).
    Кортизол окна заряжается при создании и снимается в close()."""
    __slots__ = ('src', 'size', 'h', 'cap', 'base', 'buf', '_charged')

    def __init__(self, src, h, cap=_SRC_WINDOW):
        self.src = src
        self.size = src.size
        h.fear_bits(self.size, 48, 'source.size')
        self.h = h
        self.cap = cap
        self.base = 0
        self.buf = b''
        h.charge(cap, 'source.window')
        self._charged = cap

    def _read(self, off, n):
        if off >= self.size or n <= 0:
            return b''
        n = min(n, self.size - off)
        self.h.stress(n, 'source.read')
        try:
            b = self.src.read(off, n)
        except OSError as e:
            raise MalformedError('source read failed at %d: %s' % (off, e)) from None
        if not isinstance(b, (bytes, bytearray, memoryview)):
            raise ArgumentError('source.read must return bytes')
        b = bytes(b)
        if len(b) > n:
            raise MalformedError('source.read returned %d bytes, asked %d' % (len(b), n))
        return b

    def get(self, off, n):
        if off < 0:
            raise MalformedError('negative source offset')
        b0 = self.base
        if b0 <= off and off + n <= b0 + len(self.buf):
            return self.buf[off - b0:off - b0 + n]
        if b0 <= off < b0 + len(self.buf) and b0 + len(self.buf) >= self.size:
            return self.buf[off - b0:off - b0 + n]          # хвост файла уже в окне
        if n > self.cap:
            return self._read(off, n)
        self.base = off
        self.buf = self._read(off, self.cap)
        return self.buf[:n]

    def close(self):
        if self._charged:
            self.h.release(self._charged)
            self._charged = 0
        self.buf = b''
