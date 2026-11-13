# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.rar.rar3_file — разбор файлового заголовка RAR 3.x (тип 0x74).

Поля после общих 7 байт заголовка блока:
  PACK_SIZE u32 | UNP_SIZE u32 | HOST_OS u8 | FILE_CRC u32 | FTIME u32 |
  UNP_VER u8 | METHOD u8 | NAME_SIZE u16 | ATTR u32 |
  [HIGH_PACK u32, HIGH_UNP u32 — флаг 0x100] | NAME | [SALT 8 — флаг 0x400] |
  [расширенное время — флаг 0x1000]
Имя с флагом 0x200: если в поле есть нулевой байт — до него «узкое» имя, после
него сжатая запись UTF-16 (см. _decode_wide_name); без нуля — UTF-8.
Каталог: биты 5-7 флагов (размер словаря) все установлены.
"""

import struct

from ...exceptions import CorruptArchive
from ..dostime import dos_packed_to_unix
from .rar3_blocks import (
    FILE_FLAG_SPLIT_BEFORE, FILE_FLAG_SPLIT_AFTER, FILE_FLAG_ENCRYPTED,
    FILE_FLAG_SOLID, FILE_FLAG_LARGE, FILE_FLAG_UNICODE, FILE_FLAG_SALT,
)

_FIXED = struct.Struct("<IIBIIBBHI")      # 25 байт после заголовка блока
_DIR_MASK = 0xE0
_HOSTS_WITH_BACKSLASH = (0, 1, 2)         # MS-DOS, OS/2, Windows


class Rar3FileEntry:
    """Разобранный член RAR 3.x."""
    __slots__ = ("name", "pack_size", "unp_size", "crc", "method", "unp_ver",
                 "flags", "host_os", "attr", "salt", "data_offset", "mtime",
                 "is_dir", "encrypted", "solid", "split_before", "split_after",
                 "_enc_data_off", "segments")   # _enc_data_off: соль заголовка -hp

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


def _decode_wide_name(field, zero):
    """Сжатая запись UTF-16 после нулевого байта.

    Первый байт — общий старший байт. Дальше по два бита на команду (старшие
    биты байта флагов первыми):
      0 — младший байт, старший ноль;   1 — младший байт, старший общий;
      2 — оба байта явно (LE);
      3 — серия из «узкого» имени той же позиции: длина L; при L & 0x80 ещё
          байт поправки C, и серия ((L & 0x7F) + 2) символов (узкий + C) со
          старшим общим; иначе L + 2 символов «узкого» имени как есть.
    """
    enc = field[zero + 1:]
    if not enc:
        return None
    high = enc[0]
    ep = 1
    units = []
    flags = 0
    nbits = 0
    # имя ограничено самим полем: команды 0–2 расходуют байты записи, серии
    # (команда 3) не выходят за длину «узкого» имени
    limit = len(field)
    while ep < len(enc):
        if nbits == 0:
            flags = enc[ep]
            ep += 1
            nbits = 8
        cmd = flags >> 6
        if cmd == 0:
            if ep >= len(enc):
                break
            units.append(enc[ep])
            ep += 1
        elif cmd == 1:
            if ep >= len(enc):
                break
            units.append(enc[ep] | (high << 8))
            ep += 1
        elif cmd == 2:
            if ep + 1 >= len(enc):
                break
            units.append(enc[ep] | (enc[ep + 1] << 8))
            ep += 2
        else:
            if ep >= len(enc):
                break
            ln = enc[ep]
            ep += 1
            if ln & 0x80:
                if ep >= len(enc):
                    break
                corr = enc[ep]
                ep += 1
                for _ in range((ln & 0x7F) + 2):
                    pos = len(units)
                    if pos >= limit:
                        break
                    units.append(((field[pos] + corr) & 0xFF) | (high << 8))
            else:
                for _ in range(ln + 2):
                    pos = len(units)
                    if pos >= limit:
                        break
                    units.append(field[pos])
        flags = (flags << 2) & 0xFF
        nbits -= 2
    raw = b"".join(u.to_bytes(2, "little") for u in units)
    return raw.decode("utf-16-le", errors="replace")


def _decode_name(field, flags):
    if flags & FILE_FLAG_UNICODE:
        zero = field.find(0)
        if zero < 0:
            return field.decode("utf-8", errors="replace")
        wide = _decode_wide_name(field, zero)
        if wide is not None:
            return wide
        field = field[:zero]
    try:
        return field.decode("ascii")
    except UnicodeDecodeError:
        return field.decode("latin-1")


def parse_file_header(block, creature):
    """Разобрать FILE-блок (Rar3Block) в Rar3FileEntry."""
    creature.stress(1, "rar3-file-header")
    raw = block.raw
    if len(raw) < 7 + _FIXED.size:
        raise CorruptArchive("RAR3: file header too short")
    (pack_lo, unp_lo, host_os, crc, ftime, unp_ver, method, name_size,
     attr) = _FIXED.unpack_from(raw, 7)
    flags = block.flags
    p = 7 + _FIXED.size
    pack_hi = unp_hi = 0
    if flags & FILE_FLAG_LARGE:
        if len(raw) < p + 8:
            raise CorruptArchive("RAR3: file header too short")
        pack_hi, unp_hi = struct.unpack_from("<II", raw, p)
        p += 8
    creature.stress(1 + (name_size >> 4), "rar3-name")
    if len(raw) < p + name_size:
        raise CorruptArchive("RAR3: file name truncated")
    field = bytes(raw[p:p + name_size])
    p += name_size
    salt = None
    if flags & FILE_FLAG_SALT:
        if len(raw) < p + 8:
            raise CorruptArchive("RAR3: salt truncated")
        salt = bytes(raw[p:p + 8])
        p += 8
    name = _decode_name(field, flags)
    if host_os in _HOSTS_WITH_BACKSLASH:
        name = name.replace("\\", "/")
    is_dir = (flags & _DIR_MASK) == _DIR_MASK
    if is_dir and not name.endswith("/"):
        name += "/"
    return Rar3FileEntry(
        name=name,
        pack_size=pack_lo | (pack_hi << 32),
        unp_size=unp_lo | (unp_hi << 32),
        crc=crc, method=method, unp_ver=unp_ver, flags=flags,
        host_os=host_os, attr=attr, salt=salt,
        data_offset=block.data_offset, mtime=dos_packed_to_unix(ftime),
        is_dir=is_dir,
        encrypted=bool(flags & FILE_FLAG_ENCRYPTED),
        solid=bool(flags & FILE_FLAG_SOLID),
        split_before=bool(flags & FILE_FLAG_SPLIT_BEFORE),
        split_after=bool(flags & FILE_FLAG_SPLIT_AFTER),
        _enc_data_off=None, segments=None)
