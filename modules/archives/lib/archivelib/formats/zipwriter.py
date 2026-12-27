# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.zipwriter — запись ZIP.

Для каждого члена — [локальный заголовок + сжатые данные], затем central
directory и EOCD. Zip64 включается сам, когда размер, смещение или число членов
не помещаются в 32 бита.

Методы: store и deflate.

add_file знает данные целиком: CRC и размеры стоят в локальном заголовке.
add_stream получает куски по одному и пишет их сразу: CRC и размеры
становятся известны в конце, поэтому идут в дескриптор данных после члена
(бит 3 флагов). Если размер не заявлен или не меньше 4 ГиБ, член сразу пишется
как Zip64 с 8-байтовыми размерами в дескрипторе: так гигабайтный член проходит
без буфера на весь член и без перемотки выхода.

Время: DOS-дата и время без пояса, пишутся как UTC; без mtime — 1980-01-01,
наименьшее, что умеет DOS-время.

close() дописывает индекс; без него архив недописан (удобно через `with`).
"""

import struct
import zlib
from contextlib import contextmanager

from ..codec.deflate import make_deflator
from ..exceptions import ArchiveError
from .dostime import unix_to_dos
from .writer_base import ArchiveWriter, _RawSink, as_bytes

_W_SIG_LFH = b"PK\x03\x04"
_W_SIG_CD = b"PK\x01\x02"
_W_SIG_DD = b"PK\x07\x08"
_W_SIG_EOCD = b"PK\x05\x06"
_W_SIG_EOCD64 = b"PK\x06\x06"
_W_SIG_EOCD64_LOC = b"PK\x06\x07"

_VERSION = 20          # версия, нужная для deflate
_VERSION_ZIP64 = 45
_U32 = 0xFFFFFFFF
_U16 = 0xFFFF
_FLAG_UTF8 = 0x0800    # бит 11: имя в UTF-8
_FLAG_DD = 0x0008      # бит 3: CRC и размеры — в дескрипторе после данных
_DOS_MIN = (33, 0)     # 1980-01-01 00:00:00


class _CDEntry:
    __slots__ = ("name", "method", "crc", "comp_size", "uncomp_size",
                 "lfh_offset", "is_dir", "needs_zip64", "flag", "dos_date",
                 "dos_time")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


def _dos(mtime):
    return _DOS_MIN if mtime is None else unix_to_dos(mtime)


class ZipWriter(ArchiveWriter):
    """Сессия записи ZIP. Держит Creature и выход. add_file / add_stream /
    add_dir пишут члены сразу; close() дописывает central directory и EOCD."""

    def __init__(self, dest, creature, policy=None, method="deflate", level=6):
        super().__init__(dest, creature, policy)
        self._sink = _RawSink(self._fp)
        self._method = method
        self._level = level
        self._cd = []               # список _CDEntry

    @property
    def _offset(self):
        return self._sink.written

    # ---- публичный интерфейс ----
    def add_file(self, name, data, method=None, mtime=None):
        """Добавить член name с содержимым data (bytes). mtime — секунды unix."""
        self._ensure_open()
        data = as_bytes(data)
        safe = self._safe_name(name)
        self._claim(safe)
        self._creature.stress(1, "zip-add-file")
        # кусок данных и его сжатая копия живут одновременно
        held = self._charge_chunk(len(data), "zip-add-bytes")
        with self._member():
            try:
                self._write_whole(safe, data, method or self._method, False, mtime)
            finally:
                self._creature.release(held)

    def add_stream(self, name, chunks, size=None, mtime=None, method=None):
        """Добавить член name из итератора кусков bytes, не держа его целиком.

        size — ожидаемый размер, если известен: в ZIP он решает только, нужен ли
        Zip64 (не заявлен или не меньше 4 ГиБ — Zip64 сразу). Если заявлено
        меньше 4 ГиБ, а куски принесли больше — ArchiveError: 32-битный
        дескриптор такой член не опишет.
        """
        with self.stream(name, size=size, mtime=mtime, method=method) as write:
            for chunk in chunks:
                write(chunk)

    @contextmanager
    def stream(self, name, size=None, mtime=None, method=None):
        """Открыть один член ZIP и вернуть функцию записи порции. Следующий член открывают после выхода."""
        self._ensure_open()
        safe = self._safe_name(name)
        self._claim(safe)
        self._creature.stress(1, "zip-add-stream")
        method = method or self._method
        deflator = make_deflator(method, **({"level": self._level} if method == "deflate" else {}))
        zip64 = size is None or size >= _U32
        name_b = safe.encode("utf-8")
        dos_date, dos_time = _dos(mtime)
        flag = _FLAG_UTF8 | _FLAG_DD
        lfh_offset = self._offset
        extra = struct.pack("<HHQQ", 0x0001, 16, 0, 0) if zip64 else b""
        sizes = _U32 if zip64 else 0
        with self._member():
            self._sink.write(_W_SIG_LFH + struct.pack(
                "<HHHHHIIIHH", _VERSION_ZIP64 if zip64 else _VERSION, flag,
                deflator.method, dos_time, dos_date, 0, sizes, sizes,
                len(name_b), len(extra)))
            self._sink.write(name_b)
            self._sink.write(extra)

            crc = 0
            uncomp = 0
            comp = 0
            def write(chunk):
                nonlocal crc, uncomp, comp
                if not active or self._broken:
                    raise ArchiveError("archive member is no longer writable")
                chunk = as_bytes(chunk, "chunk")
                held = self._charge_chunk(len(chunk), "zip-stream-chunk")
                # The caller can catch an exception *inside* the with block.
                # A partially advanced codec, count or output cannot be rolled back.
                self._broken = True
                try:
                    crc = zlib.crc32(chunk, crc)
                    uncomp += len(chunk)
                    out = deflator.compress(chunk)
                    comp += len(out)
                    self._sink.write(out)
                    self._broken = False
                finally:
                    self._creature.release(held)

            active = True
            try:
                yield write
            finally:
                active = False
            if self._broken:
                raise ArchiveError("failed write inside archive member")
            out = deflator.flush()
            comp += len(out)
            self._sink.write(out)
            crc &= _U32

            if not zip64 and (uncomp >= _U32 or comp >= _U32):
                raise ArchiveError(
                    "member {0!r} grew to {1} bytes past the declared size {2}; "
                    "declare size=None for members of 4 GiB and more".format(safe, uncomp, size))
            if zip64:
                self._sink.write(_W_SIG_DD + struct.pack("<IQQ", crc, comp, uncomp))
            else:
                self._sink.write(_W_SIG_DD + struct.pack("<III", crc, comp, uncomp))
            self._cd.append(_CDEntry(
                name=name_b, method=deflator.method, crc=crc, comp_size=comp,
                uncomp_size=uncomp, lfh_offset=lfh_offset, is_dir=False,
                needs_zip64=zip64 or lfh_offset >= _U32, flag=flag,
                dos_date=dos_date, dos_time=dos_time))

    def add_dir(self, name, mtime=None):
        """Добавить пустой каталог (имя оканчивается '/')."""
        self._ensure_open()
        safe = self._safe_name(name.rstrip("/")) + "/"
        if safe in self._names:
            return
        self._names.add(safe)
        self._creature.stress(1, "zip-add-dir")
        with self._member():
            self._write_whole(safe, b"", "store", True, mtime)

    # ---- запись члена, известного целиком ----
    def _write_whole(self, name, data, method, is_dir, mtime):
        deflator = make_deflator("store" if is_dir else method,
                                 **({"level": self._level}
                                    if method == "deflate" and not is_dir else {}))
        name_b = name.encode("utf-8")
        crc = zlib.crc32(data) & _U32
        uncomp = len(data)
        comp = deflator.compress(data) + deflator.flush()
        comp_size = len(comp)
        real_method = deflator.method
        dos_date, dos_time = _dos(mtime)

        needs_zip64 = (uncomp >= _U32 or comp_size >= _U32 or self._offset >= _U32)
        lfh_offset = self._offset

        extra = b""
        lfh_uncomp = uncomp
        lfh_comp = comp_size
        if needs_zip64:
            # zip64 extra в LFH: uncomp + comp (8+8), поля LFH ставим 0xFFFFFFFF
            extra = struct.pack("<HHQQ", 0x0001, 16, uncomp, comp_size)
            lfh_uncomp = _U32
            lfh_comp = _U32
        version = _VERSION_ZIP64 if needs_zip64 else _VERSION
        self._sink.write(_W_SIG_LFH + struct.pack(
            "<HHHHHIIIHH", version, _FLAG_UTF8, real_method, dos_time, dos_date, crc,
            lfh_comp, lfh_uncomp, len(name_b), len(extra)))
        self._sink.write(name_b)
        self._sink.write(extra)
        self._sink.write(comp)

        self._cd.append(_CDEntry(
            name=name_b, method=real_method, crc=crc, comp_size=comp_size,
            uncomp_size=uncomp, lfh_offset=lfh_offset, is_dir=is_dir,
            needs_zip64=needs_zip64, flag=_FLAG_UTF8,
            dos_date=dos_date, dos_time=dos_time))

    # ---- финализация: central directory + EOCD ----
    _end_workspace = 1024

    def _minimum_tail(self):
        # Fixed part of a CD entry and the shortest possible EOCD.
        return 46 * len(self._cd) + 22

    def _finish_archive(self, sink):
        cd_offset = sink.written
        for e in self._cd:
            self._creature.stress(1, "zip-cd-write")
            extra = b""
            cd_uncomp = e.uncomp_size
            cd_comp = e.comp_size
            cd_lfh = e.lfh_offset
            if e.needs_zip64:
                parts = [e.uncomp_size, e.comp_size, e.lfh_offset]
                extra = struct.pack("<HH", 0x0001, 24) + struct.pack(
                    "<QQQ", *parts)
                cd_uncomp = _U32
                cd_comp = _U32
                cd_lfh = _U32
            version = _VERSION_ZIP64 if e.needs_zip64 else _VERSION
            ext_attr = 0x10 if e.is_dir else 0
            rec = _W_SIG_CD + struct.pack(
                "<HHHHHHIIIHHHHHII",
                version, version, e.flag, e.method, e.dos_time, e.dos_date, e.crc,
                cd_comp, cd_uncomp, len(e.name), len(extra), 0, 0, 0,
                ext_attr, cd_lfh)
            sink.write(rec)
            sink.write(e.name)
            sink.write(extra)

        cd_size = sink.written - cd_offset
        count = len(self._cd)
        self._write_eocd(sink, cd_offset, cd_size, count)

    def _write_eocd(self, sink, cd_offset, cd_size, count):
        need_zip64 = (count > _U16 or cd_offset > _U32 or cd_size > _U32)
        if need_zip64:
            # zip64 EOCD + locator
            eocd64_off = sink.written
            rec = _W_SIG_EOCD64 + struct.pack(
                "<QHHIIQQQQ", 44, _VERSION_ZIP64, _VERSION_ZIP64, 0, 0,
                count, count, cd_size, cd_offset)
            sink.write(rec)
            loc = _W_SIG_EOCD64_LOC + struct.pack("<IQI", 0, eocd64_off, 1)
            sink.write(loc)
            eocd = _W_SIG_EOCD + struct.pack(
                "<HHHHIIH", _U16, _U16, _U16, _U16, _U32, _U32, 0)
            sink.write(eocd)
        else:
            eocd = _W_SIG_EOCD + struct.pack(
                "<HHHHIIH", 0, 0, count, count, cd_size, cd_offset, 0)
            sink.write(eocd)
