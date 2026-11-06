# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""io.zipc — свой ZIP поверх `zlib` (АРХ_IO §6, нужен 3MF): чтение по центральному каталогу
(методы 0 store и 8 deflate, проверка CRC) и запись (deflate). Враждебный вход: размер
распаковки — заряд ПО ЗАЯВЛЕННОМУ до распаковки, распаковка не выходит за заявленное, отношение
сжатия — страх (zip-бомба), ZIP64, шифрование и прочие методы — честный отказ."""
import struct
import zlib

from ..core.errors import MalformedError, UnsupportedError

_EOCD = b"PK\x05\x06"
_CEN = b"PK\x01\x02"
_LOC = b"PK\x03\x04"
_P_RATIO = 1000                # сжатие: норма ×3–×20, тяжело ×100 (текст) → ×10; предел deflate ≈ ×1030
_P_ENTRIES = 100_000           # записей: норма единицы-сотни, тяжело 10⁴ → ×10


def read_zip(data, h):
    """Байты ZIP → {имя: (метод, сжатый размер, размер, crc, смещение данных)} — без распаковки."""
    n = len(data)
    lo = max(0, n - 65557)
    p = data.rfind(_EOCD, lo)
    if p < 0 or p + 22 > n:
        raise MalformedError("ZIP: нет конца центрального каталога")
    (_sig, disk, cdisk, cnt_d, cnt, csize, coff, clen) = struct.unpack_from("<4sHHHHIIH", data, p)
    if disk or cdisk or cnt_d != cnt:
        raise UnsupportedError("ZIP: многотомный архив")
    if cnt == 0xFFFF or coff == 0xFFFFFFFF:
        raise UnsupportedError("ZIP64 не поддержан")
    h.strangeness(cnt, _P_ENTRIES)
    if coff + csize > p:
        raise MalformedError("ZIP: центральный каталог за концом")
    out = {}
    q = coff
    for _i in range(cnt):
        h.stress()
        if q + 46 > n or data[q:q + 4] != _CEN:
            raise MalformedError("ZIP: битая запись каталога")
        (flags, method, _t, _d, crc, comp, size, ln, le, lc, _dn, _ia, _ea, loff) = \
            struct.unpack_from("<8xHHHHIIIHHHHHII", data, q)
        name = data[q + 46:q + 46 + ln]
        q += 46 + ln + le + lc
        if q > n:
            raise MalformedError("ZIP: запись каталога за концом")
        if flags & 1:
            raise UnsupportedError("ZIP: зашифрованная запись")
        if comp == 0xFFFFFFFF or size == 0xFFFFFFFF:
            raise UnsupportedError("ZIP64 не поддержан")
        if loff + 30 > n or data[loff:loff + 4] != _LOC:
            raise MalformedError("ZIP: нет локального заголовка")
        lnl, lel = struct.unpack_from("<HH", data, loff + 26)
        dstart = loff + 30 + lnl + lel
        if dstart + comp > n:
            raise MalformedError("ZIP: данные записи за концом")
        nm = name.decode("utf-8" if flags & 0x800 else "cp437", "replace")
        out[nm] = (method, comp, size, crc, dstart)
    return out


def unpack(data, entry, h, who):
    """Распаковать запись (`read_zip`) — заряд по заявленному размеру ДО, не больше заявленного."""
    method, comp, size, crc, off = entry
    h.stress()
    h.stress_amount(size / 4096.0)
    if comp:
        h.strangeness(size // comp, _P_RATIO)
    elif size:
        raise MalformedError("ZIP: %s — пустые сжатые данные при размере %d" % (who, size))
    h.charge(size)
    raw = data[off:off + comp]
    if method == 0:
        if comp != size:
            raise MalformedError("ZIP: %s — store: размеры не равны" % who)
        out = bytes(raw)
    elif method == 8:
        d = zlib.decompressobj(-15)
        try:
            out = d.decompress(raw, size + 1)
        except zlib.error as e:
            raise MalformedError("ZIP: %s — битый deflate (%s)" % (who, e)) from None
        if len(out) != size:
            raise MalformedError("ZIP: %s — распаковано %d ≠ заявленным %d" % (who, len(out), size))
    else:
        raise UnsupportedError("ZIP: %s — метод сжатия %d" % (who, method))
    if zlib.crc32(out) & 0xFFFFFFFF != crc:
        raise MalformedError("ZIP: %s — CRC не сходится" % who)
    return out


def write_zip(files, h, level=6):
    """{имя: байты} → байты ZIP (deflate; UTF-8 имена)."""
    loc = bytearray()
    cen = bytearray()
    for name, data in files.items():
        h.stress()
        h.stress_amount(len(data) / 4096.0)
        h.charge(2 * len(data))
        nb = name.encode("utf-8")
        crc = zlib.crc32(data) & 0xFFFFFFFF
        c = zlib.compressobj(level, zlib.DEFLATED, -15)
        comp = c.compress(data) + c.flush()
        off = len(loc)
        loc += struct.pack("<4sHHHHHIIIHH", _LOC, 20, 0x800, 8, 0, 0x21, crc, len(comp), len(data), len(nb), 0)
        loc += nb + comp
        cen += struct.pack("<4sHHHHHHIIIHHHHHII", _CEN, 20, 20, 0x800, 8, 0, 0x21, crc, len(comp), len(data),
                           len(nb), 0, 0, 0, 0, 0, off)
        cen += nb
    end = struct.pack("<4sHHHHIIH", _EOCD, 0, 0, len(files), len(files), len(cen), len(loc), 0)
    return bytes(loc) + bytes(cen) + end
