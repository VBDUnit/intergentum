# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.sevenzip.primitives — низкоуровневое чтение структур 7z.

7z кодирует числа компактно (первый байт числом старших единичных бит задаёт
длину) и хранит битовые векторы («какие члены есть»). Здесь — механика чтения
над буфером заголовка и каталог идентификаторов свойств.

Заголовок сам может быть бомбой: каждое поле переменной длины оплачивается по
своей длине до разбора значения, поэтому огромное число или битовый вектор на
миллион членов выжигают серотонин при разборе, а не после.
"""

from ...exceptions import CorruptArchive


# property IDs (k7zid...) — коды секций в заголовке 7z
class PID:
    END = 0x00
    HEADER = 0x01
    ARCHIVE_PROPERTIES = 0x02
    ADDITIONAL_STREAMS_INFO = 0x03
    MAIN_STREAMS_INFO = 0x04
    FILES_INFO = 0x05
    PACK_INFO = 0x06
    UNPACK_INFO = 0x07
    SUBSTREAMS_INFO = 0x08
    SIZE = 0x09
    CRC = 0x0A
    FOLDER = 0x0B
    CODERS_UNPACK_SIZE = 0x0C
    NUM_UNPACK_STREAM = 0x0D
    EMPTY_STREAM = 0x0E
    EMPTY_FILE = 0x0F
    ANTI = 0x10
    NAMES = 0x11
    CTIME = 0x12
    ATIME = 0x13
    MTIME = 0x14
    WIN_ATTRIBUTES = 0x15
    ENCODED_HEADER = 0x17
    START_POS = 0x18
    DUMMY = 0x19


class ByteReader:
    """Курсор над bytes-буфером заголовка. Заряжает организм на разбор."""

    __slots__ = ("_buf", "_pos", "_creature")

    def __init__(self, buf, creature):
        self._buf = buf
        self._pos = 0
        self._creature = creature

    def eof(self):
        return self._pos >= len(self._buf)

    def read_byte(self):
        if self._pos >= len(self._buf):
            raise CorruptArchive("7z: read past end of header")
        b = self._buf[self._pos]
        self._pos += 1
        # каждый прочитанный структурный байт — операция
        self._creature.stress(1, "7z-hdr-byte")
        return b

    def read_bytes(self, n):
        if n < 0:
            raise CorruptArchive("7z: negative length")
        # заряд по длине до чтения
        self._creature.stress_field(n, "7z-hdr-bytes")
        if self._pos + n > len(self._buf):
            raise CorruptArchive("7z: read past end of header")
        data = self._buf[self._pos:self._pos + n]
        self._pos += n
        return data

    def read_number(self):
        """REAL_UINT64: первый байт — маска старших бит, задающая, сколько
        дополнительных байт (little-endian) читать, и остаток значения в младших
        битах первого байта."""
        first = self.read_byte()
        value = 0
        mask = 0x80
        for i in range(8):
            if not (first & mask):
                # младшие (7-i) бит первого байта — старшая часть значения
                high = first & (mask - 1)
                value |= high << (8 * i)
                return value
            b = self.read_byte()
            value |= b << (8 * i)
            mask >>= 1
        return value

    def read_uint32(self):
        data = self.read_bytes(4)
        return int.from_bytes(data, "little")

    def read_uint64(self):
        data = self.read_bytes(8)
        return int.from_bytes(data, "little")

    def read_bit_vector(self, count):
        """Битовый вектор длины count (MSB-first по байтам). Возвращает список bool.
        Заряжаем по числу бит: вектор на миллион членов выжжет серотонин."""
        self._creature.stress_field(count, "7z-bitvector")
        bits = []
        mask = 0
        b = 0
        for _ in range(count):
            if mask == 0:
                b = self.read_byte()
                mask = 0x80
            bits.append(bool(b & mask))
            mask >>= 1
        return bits

    def read_bool_vector_or_all(self, count):
        """Частый паттерн 7z: байт «все true» (1) → вектор из count True; иначе
        (0) читаем битовый вектор."""
        all_defined = self.read_byte()
        if all_defined != 0:
            # список на count элементов — материализация по числу ИЗ
            # ЗАГОЛОВКА. Ветка read_bit_vector заряжает по count, эта обязана тоже,
            # иначе «все true» — бесплатный путь к memory-бомбе.
            self._creature.stress_field(count, "7z-boolvector-all")
            self._creature.charge(count, "7z-boolvector-all")
            try:
                return [True] * count
            finally:
                self._creature.release(count)
        return self.read_bit_vector(count)
