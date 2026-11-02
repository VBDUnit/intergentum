# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microvideo: источник данных — байты или файл, чтение ПО КУСКАМ.

Фильм в MP4 весит гигабайты: читать его в память целиком нельзя — кортизол
справедливо не даст. Распаковщик читает таблицы и отсчёты по
смещениям; файлом владеет сессия и закрывает его вместе с собой.

Защита:
  * каждое чтение — операция: пол-в-единицу и упорство;
  * байты — атомы, пачкой одним налогом за чтение;
  * размер и смещение — биты ДО арифметики: длины приходят из
    недоверенного файла;
  * чтение за конец — обрезанный или лживый файл: MalformedError, а не тихий
    короткий ответ, который потом собрался бы в мусор.
"""
from .host import get_host
from .mv_types import MalformedError, ContainerError, ArgumentError


class Source:
    """База источника. size — полный размер в байтах."""
    size = 0

    def __init__(self, being, limits):
        self.being = being
        self.limits = limits

    def read(self, offset, n, where="read"):
        """n байт с offset. Всё заявленное входом — недоверенное."""
        h = self.being
        h.touch(where)
        h.fear_bits(offset, where=where)
        h.fear_bits(n, where=where)
        offset = int(offset)
        n = int(n)
        if offset < 0 or n < 0 or offset + n > self.size:
            raise MalformedError("%s: read [%d, +%d) outside the source (%d bytes): truncated file or false lengths" % (where, offset, n, self.size))
        if n:
            h.tax(n, self.limits.byte_tax, where + "-bytes")
        return self._read(offset, n)

    def _read(self, offset, n):
        raise NotImplementedError

    def close(self):
        pass


class BytesSource(Source):
    """Байты в памяти: чтение — вид без копии."""

    def __init__(self, data, being, limits):
        Source.__init__(self, being, limits)
        self._mv = memoryview(data)
        self.size = len(self._mv)

    def _read(self, offset, n):
        return self._mv[offset:offset + n]

    def close(self):
        self._mv = None


class FileSource(Source):
    """Файл через дверь хоста: чтение с позиции. Файлом владеет источник."""

    def __init__(self, path, being, limits):
        Source.__init__(self, being, limits)
        being.touch("open-file")
        try:
            self._f = get_host().file_open(path)
        except OSError as e:
            raise ContainerError("cannot open %r: %s" % (path, e)) from e
        self.size = int(self._f.size)

    def _read(self, offset, n):
        try:
            b = self._f.read(offset, n)
        except OSError as e:
            raise ContainerError("read failed at %d (+%d): %s" % (offset, n, e)) from e
        if len(b) != n:                       # файл изменился под нами / обрезан
            raise MalformedError("read: got %d bytes of %d" % (len(b), n))
        return b

    def close(self):
        f, self._f = getattr(self, "_f", None), None
        if f is not None:
            f.close()


def open_source(source, being, limits):
    if isinstance(source, (bytes, bytearray, memoryview)):
        return BytesSource(source, being, limits)
    if not isinstance(source, str) and not hasattr(source, "__fspath__"):
        raise ArgumentError("source must be bytes or a path, got %s" % type(source).__name__)
    return FileSource(source, being, limits)
