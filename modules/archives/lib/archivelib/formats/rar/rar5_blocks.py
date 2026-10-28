# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.rar.rar5_blocks — разбор блочной структуры RAR5.

RAR5 (с 2013, WinRAR 5+). Архив: сигнатура(8) + последовательность блоков.
Блок:
  crc32(4, LE)          — CRC заголовка
  header_size(vint)     — размер заголовка ОТ поля type до конца заголовка
  header_type(vint)     — 1 MAIN, 2 FILE, 3 SERVICE, 4 ENCRYPTION, 5 ENDARC
  header_flags(vint)    — общие флаги (0x01 extra, 0x02 data, ...)
  [extra_size(vint)]    — если flags&0x01: размер extra-области в конце заголовка
  [data_size(vint)]     — если flags&0x02: размер данных ЗА заголовком
  ...специфика типа...
  [extra(extra_size)]   — extra-записи

vint — целое переменной длины: 7 бит на байт, старший бит = продолжение (LE-порядок).

Вегетативно: блок = единица работы; объявленные data_size/extra_size
заряжают кортизол ДО чтения; чтение полей под лимитом.
"""

import struct

from ...exceptions import CorruptArchive


RAR5_SIGNATURE = b"Rar!\x1a\x07\x01\x00"   # 8 байт

# типы блоков
H_MAIN = 1
H_FILE = 2
H_SERVICE = 3
H_ENCRYPTION = 4
H_ENDARC = 5

# общие флаги заголовка блока
HFLAG_EXTRA = 0x0001        # есть extra-область
HFLAG_DATA = 0x0002         # за заголовком есть данные
HFLAG_SKIP_UNKNOWN = 0x0004
HFLAG_SPLIT_BEFORE = 0x0008
HFLAG_SPLIT_AFTER = 0x0010

# лимит на один vint (защита от бесконечного/абсурдного): 10 байт = 70 бит хватает на u64
_VINT_MAX_BYTES = 10


def read_vint(data, pos):
    """Прочитать vint из bytes начиная с pos. Вернуть (value, new_pos).

    Ограничен _VINT_MAX_BYTES (антизавис на мусоре)."""
    val = 0
    shift = 0
    start = pos
    while pos < len(data):
        b = data[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
        if pos - start >= _VINT_MAX_BYTES:
            raise CorruptArchive("RAR5: variable-length integer too long")
    raise CorruptArchive("RAR5: variable-length integer truncated")


class Rar5Block:
    """Разобранный заголовок блока RAR5."""
    __slots__ = ("crc", "header_size", "type", "flags", "extra_size", "data_size",
                 "header_offset", "header_data_start", "data_offset", "raw", "fields_pos")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    def next_offset(self):
        """Смещение следующего блока: конец заголовка + данные."""
        return self.header_data_start + self.header_size + (self.data_size or 0)


def read_block(stream, offset, creature):
    """Прочитать заголовок блока по смещению. Вернуть Rar5Block или None (EOF).

    Читает весь заголовок в память (он мал), разбирает общие поля. Специфику типа
    (FILE/MAIN) разбирает вызывающий из raw начиная с fields_pos."""
    stream.seek(offset)
    head4 = stream.read(4)
    if len(head4) < 4:
        return None
    crc = struct.unpack("<I", head4)[0]

    # header_size — vint сразу после crc. Читаем небольшими порциями: сначала
    # достаточно байт, чтобы разобрать header_size, потом дочитываем весь заголовок.
    peek = stream.read(_VINT_MAX_BYTES)
    if not peek:
        raise CorruptArchive("RAR5: data ends after block CRC")
    header_size, hs_len = read_vint(peek, 0)
    creature.stress(1, "rar5-block")

    if header_size == 0:
        raise CorruptArchive("RAR5: zero header size")
    # не кап, а страх. Честный заголовок — сотни байт, тяжёлый (много
    # extra/длинное имя) — десятки КБ. Заявленное только повышает страх: платим
    # за объявленный размер ДО чтения (единица за 16 байт, как имена у прочих
    # форматов), абсурдный съедает бюджет сам; память — кортизол ниже.
    creature.stress(1 + (header_size >> 4), "rar5-header-size")

    # header_data_start = позиция сразу ПОСЛЕ vint(header_size).
    header_data_start = offset + 4 + hs_len
    # весь заголовок (header_size байт от header_data_start) + запас, уже прочитанный в peek
    creature.charge(header_size, "rar5-header")
    creature.release(header_size)
    stream.seek(header_data_start)
    hdr = stream.read(header_size)
    if len(hdr) < header_size:
        raise CorruptArchive("RAR5: truncated block header")

    # разбор общих полей из hdr
    htype, p = read_vint(hdr, 0)
    hflags, p = read_vint(hdr, p)
    extra_size = 0
    data_size = 0
    if hflags & HFLAG_EXTRA:
        extra_size, p = read_vint(hdr, p)
    if hflags & HFLAG_DATA:
        data_size, p = read_vint(hdr, p)
        creature.charge(data_size, "rar5-block-data")
        creature.release(data_size)

    return Rar5Block(
        crc=crc, header_size=header_size, type=htype, flags=hflags,
        extra_size=extra_size, data_size=data_size,
        header_offset=offset, header_data_start=header_data_start,
        data_offset=header_data_start + header_size,
        raw=hdr, fields_pos=p)
