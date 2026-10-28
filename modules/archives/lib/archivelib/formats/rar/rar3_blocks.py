# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.rar.rar3_blocks — разбор блочной структуры RAR3 (RAR 2.9/3.x).

RAR3-архив = последовательность блоков. Каждый блок:
  head_crc(2, LE)   — CRC16 заголовка (не проверяем строго, но читаем)
  head_type(1)      — тип блока (0x72..0x7b)
  head_flags(2, LE) — флаги
  head_size(2, LE)  — размер заголовка (весь блок-заголовок вместе с доп. полями)
  [add_size(4, LE)] — если flags & 0x8000: за заголовком идут данные такого размера

Типы блоков:
  0x72 MARKER   — сигнатура Rar!\x1a\x07\x00
  0x73 ARCHIVE  — главный заголовок архива (volume/comment/lock/solid флаги)
  0x74 FILE     — файл (данные + метаданные)
  0x75 COMMENT, 0x76 AV, 0x77 SUB, 0x78 PROTECT, 0x79 SIGN, 0x7a NEWSUB, 0x7b END

Каждый разобранный блок — единица работы организма; объявленные размеры
проверяются кортизолом до чтения тела.
"""

import struct

from ...exceptions import CorruptArchive


RAR3_SIGNATURE = b"Rar!\x1a\x07\x00"   # 7 байт (RAR5 = ...\x07\x01\x00, 8 байт)

# типы блоков
BLOCK_MARKER = 0x72
BLOCK_ARCHIVE = 0x73
BLOCK_FILE = 0x74
BLOCK_COMMENT = 0x75
BLOCK_AV = 0x76
BLOCK_SUB = 0x77
BLOCK_PROTECT = 0x78
BLOCK_SIGN = 0x79
BLOCK_NEWSUB = 0x7A
BLOCK_END = 0x7B

# общий флаг: за заголовком следуют данные (add_size)
FLAG_ADD_SIZE = 0x8000
# флаги FILE-блока
FILE_FLAG_SPLIT_BEFORE = 0x0001
FILE_FLAG_SPLIT_AFTER = 0x0002
FILE_FLAG_ENCRYPTED = 0x0004
FILE_FLAG_COMMENT = 0x0008
FILE_FLAG_SOLID = 0x0010
FILE_FLAG_LARGE = 0x0100          # 64-битные размеры (high dword)
FILE_FLAG_UNICODE = 0x0200        # имя в UTF-8/специальном кодировании
FILE_FLAG_SALT = 0x0400           # 8 байт соли для шифрования
FILE_FLAG_EXTTIME = 0x1000

# методы сжатия (байт method в FILE-блоке)
M_STORE = 0x30
M_FASTEST = 0x31
M_FAST = 0x32
M_NORMAL = 0x33
M_GOOD = 0x34
M_BEST = 0x35


class Rar3Block:
    """Разобранный заголовок блока RAR3."""
    __slots__ = ("crc", "type", "flags", "head_size", "data_size",
                 "header_offset", "data_offset", "raw")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    @property
    def has_data(self):
        return bool(self.flags & FLAG_ADD_SIZE) or (self.data_size or 0) > 0


def read_block_header(stream, offset, creature):
    """Прочитать заголовок блока по смещению. Вернуть Rar3Block или None (EOF).

    Заряжает организм: единица за блок, объявленный data_size — через кортизол."""
    stream.seek(offset)
    base = stream.read(7)
    if len(base) < 7:
        return None   # конец архива

    crc, btype, flags, head_size = struct.unpack("<HBHH", base)
    creature.stress(1, "rar3-block")

    if head_size < 7:
        raise CorruptArchive(
            "RAR3: block header size {0} is less than 7".format(head_size))

    data_size = 0
    consumed = 7
    if flags & FLAG_ADD_SIZE:
        add = stream.read(4)
        if len(add) < 4:
            raise CorruptArchive("RAR3: truncated block data size")
        data_size = struct.unpack("<I", add)[0]
        consumed = 11
        # объявленный размер данных проверяется кортизолом до чтения
        creature.charge(data_size, "rar3-block-data")
        creature.release(data_size)

    # остаток заголовка (поля конкретного типа блока) — под лимитом
    rest_len = head_size - consumed
    if rest_len < 0:
        raise CorruptArchive("RAR3: block header size smaller than its fields")
    creature.charge(rest_len, "rar3-header-rest")
    rest = stream.read(rest_len)
    creature.release(rest_len)
    if len(rest) < rest_len:
        raise CorruptArchive("RAR3: truncated block header")

    raw = base + (add if flags & FLAG_ADD_SIZE else b"") + rest
    return Rar3Block(
        crc=crc, type=btype, flags=flags, head_size=head_size,
        data_size=data_size, header_offset=offset,
        data_offset=offset + head_size, raw=raw)
