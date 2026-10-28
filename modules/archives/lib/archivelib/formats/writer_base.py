# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.writer_base — общее для писателей архивов.

Писатель держит организм процесса упаковки и выход: путь (открывается дверью
хоста), файловый объект или память. Общий интерфейс:
  add_file(name, data, mtime=None)          — член из bytes;
  add_stream(name, chunks, size=None, mtime=None) — член из итератора кусков;
  add_dir(name, mtime=None)                 — каталог;
  add_path(path, arcname=None)              — файл или дерево через дверь хоста;
  close(), getvalue() — дописать архив; байты, если писали в память.

Время: библиотека на часы не смотрит, mtime — секунды unix от вызывающего; без
него пишется наименьшее время, которое формат умеет хранить.

Организм и при упаковке: единица за каждого члена и каждый кусок, единица за
КиБ упакованного, упорство копится; кусок в работе держится под кортизолом.
Имена членов проходят path_policy — в архив нельзя положить `../evil`.

Выход во внешнем сжатии (tar.gz и одиночные gz/bz2/xz) — через _CompressSink:
поток кодека, который пишет сжатые байты сразу, не держа архив в памяти.
"""

import bz2
import io as _io
import lzma
import os
import struct
import zlib

from ..safety import ExtractionPolicy
from ..safety.path_policy import scan_name
from ..exceptions import ArchiveError, UnsupportedFeature
from ..host import get_host
from ..veg import KIB_SHIFT


class _RawSink:
    """Выход без преобразования: считает записанное."""

    def __init__(self, fp):
        self._fp = fp
        self.written = 0

    def write(self, b):
        if b:
            self._fp.write(b)
            self.written += len(b)

    def finish(self):
        pass


class _CompressSink:
    """Выход через кодек сжатия (gzip, bzip2, xz). gzip пишется по RFC 1952
    сам: заголовок с именем и временем, сырой deflate, хвост CRC32 и длина."""

    def __init__(self, fp, codec, level, gzip_name=None, gzip_mtime=0):
        self._raw = _RawSink(fp)
        self._codec = codec
        self.written = 0                     # несжатых байт принято
        if codec == "gzip":
            self._c = zlib.compressobj(level, zlib.DEFLATED, -zlib.MAX_WBITS)
            self._crc = 0
            flg = 0x08 if gzip_name else 0
            mtime = gzip_mtime if 0 <= gzip_mtime <= 0xFFFFFFFF else 0
            xfl = 2 if level == 9 else (4 if level == 1 else 0)
            head = b"\x1f\x8b\x08" + bytes([flg]) + struct.pack("<I", mtime) + bytes([xfl, 255])
            if gzip_name:
                head += gzip_name + b"\x00"
            self._raw.write(head)
        elif codec == "bzip2":
            self._c = bz2.BZ2Compressor(max(1, min(level, 9)))
        elif codec == "xz":
            self._c = lzma.LZMACompressor(format=lzma.FORMAT_XZ, preset=max(0, min(level, 9)))
        else:
            raise UnsupportedFeature("compression {0!r} is not supported for writing".format(codec))

    def write(self, b):
        if not b:
            return
        if self._codec == "gzip":
            self._crc = zlib.crc32(b, self._crc)
        self.written += len(b)
        self._raw.write(self._c.compress(b))

    def finish(self):
        self._raw.write(self._c.flush())
        if self._codec == "gzip":
            self._raw.write(struct.pack("<II", self._crc & 0xFFFFFFFF,
                                        self.written & 0xFFFFFFFF))


def as_bytes(data, what="data"):
    """Принять bytes-подобное; иначе TypeError (ошибка использования API)."""
    if isinstance(data, (bytes, bytearray, memoryview)):
        return bytes(data)
    raise TypeError("{0}: expected bytes, got {1}".format(what, type(data).__name__))


class WriterBase:
    """Сессия записи архива: организм, выход, имена, add_path через дверь."""

    def __init__(self, dest, creature, policy=None):
        # dest: путь, файловый объект или None (тогда в память, .getvalue())
        self._own = False
        self._to_memory = dest is None
        if dest is None:
            self._fp = _io.BytesIO()
            self._own = True
        elif hasattr(dest, "write"):
            self._fp = dest
        else:
            self._fp = get_host().open_write(dest)
            self._own = True
        self._creature = creature
        self._policy = policy
        self._names = set()
        self._closed = False

    # ---- организм упаковки ----
    def _charge_chunk(self, n, op):
        """Кусок упаковки: единица и вес по КиБ; кусок в работе — кортизол.
        Вернуть сколько кортизола поднято (отпустить после записи куска)."""
        self._creature.stress(1, op)
        self._creature.stress(n >> KIB_SHIFT, op)
        self._creature.charge(n, op)
        return n

    def _chunks(self, chunks, op):
        """Обойти куски вызывающего, проверяя тип и платя за каждый."""
        for chunk in chunks:
            chunk = as_bytes(chunk, "chunk")
            held = self._charge_chunk(len(chunk), op)
            try:
                yield chunk
            finally:
                self._creature.release(held)

    # ---- имена ----
    def _safe_name(self, name):
        """Прогнать имя через path_policy: безопасные имена и при упаковке."""
        return scan_name(name, self._policy if self._policy is not None else ExtractionPolicy())

    def _claim(self, name):
        if name in self._names:
            raise ArchiveError("duplicate member name: {0!r}".format(name))
        self._names.add(name)

    # ---- add_path через дверь хоста ----
    def add_path(self, path, arcname=None, recursive=True):
        """Добавить файл или дерево с диска (через дверь хоста). Имена в архиве —
        безопасные; обход каталогов — по алфавиту, ссылки на каталоги не
        отслеживаются отдельно: петлю гасит экспонента глубины организма.
        Файл читается потоком, кусками."""
        self._ensure_open()
        host = get_host()
        base = arcname or os.path.basename(path.rstrip("/\\"))
        if host.is_dir(path):
            self.add_dir(base)
            if recursive:
                self._add_tree(host, path, base)
        else:
            self._add_host_file(host, path, base)

    def _add_tree(self, host, path, arc):
        self._creature.descend("add-tree")
        try:
            names = sorted(host.list_dir(path))
            self._creature.stress(1, "add-tree")
            self._creature.stress(len(names), "add-tree")
            for name in names:
                full = os.path.join(path, name)
                sub = arc + "/" + name
                if host.is_dir(full):
                    self.add_dir(sub)
                    self._add_tree(host, full, sub)
                else:
                    self._add_host_file(host, full, sub)
        finally:
            self._creature.ascend()

    def _add_host_file(self, host, path, arc):
        """Добавить файл через дверь хоста потоком, кусками по 1 МиБ."""
        f = host.open_read(path)
        try:
            f.seek(0, 2)
            size = f.tell()
            f.seek(0)

            def pieces():
                while True:
                    b = f.read(1 << 20)
                    if not b:
                        return
                    yield b

            self.add_stream(arc, pieces(), size=size)
        finally:
            f.close()

    # ---- общий финал ----
    def _finish_output(self):
        if self._own and not self._to_memory:
            self._fp.close()

    def getvalue(self):
        """Если писали в память (dest=None) — вернуть готовый архив как bytes.
        Требует предварительного close()."""
        if not self._to_memory:
            raise ArchiveError("getvalue() is available only when writing to memory")
        return self._fp.getvalue()

    def _ensure_open(self):
        if self._closed:
            raise ArchiveError("writer is closed")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False
