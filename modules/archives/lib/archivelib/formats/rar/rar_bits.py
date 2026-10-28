# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.rar.rar_bits — битовый поток и канонический Хаффман для RAR.

Оба поколения RAR (3.x и 5.x) пишут биты старшими вперёд и кодируют символы
каноническим кодом Хаффмана длиной до 15 бит: коды назначаются по возрастанию
длины, внутри одной длины — по возрастанию номера символа.

Таблица декодирования здесь плоская: 2^15 ячеек, индекс — следующие 15 бит
потока, значение — (символ << 4) | длина кода. Строится один раз на блок и
даёт декодирование символа одной индексацией без ветвлений по длине.
Незанятые ячейки (неполный код) хранят -1: такой битовый узор в честном потоке
не встречается, и декодер отвечает на него CorruptArchive.
"""

import struct

from ...exceptions import CorruptArchive
from ...veg import own_creature

MAX_CODE_LEN = 15
LUT_BITS = 15
LUT_SIZE = 1 << LUT_BITS
LUT_MASK = LUT_SIZE - 1

_BITS_BE32 = struct.Struct(">I").unpack_from

# хвост нулей за концом данных: чтение «за край» в RAR штатно даёт нули
_BITS_PAD = 8


class BitReader:
    """Чтение битов старшими вперёд из байтов.

    Буфер `buf` держит `cnt` значимых младших бит; биты выше `cnt` — мусор,
    поэтому любое чтение маскирует результат, а подкачка обрезает буфер перед
    сдвигом (так число в `buf` не растёт). Позиция в битах: pos * 8 - cnt.
    За концом данных подставляются нули — так ведёт себя и сам формат; выход за
    край проверяет вызывающий по tell(). Горячие циклы декодеров копируют
    (buf, cnt, pos) в локальные переменные и возвращают их обратно.
    """

    __slots__ = ("data", "pos", "buf", "cnt", "size_bits", "limit")

    def __init__(self, data):
        self.data = bytes(data) + b"\0" * _BITS_PAD
        self.size_bits = (len(self.data) - _BITS_PAD) * 8
        self.limit = len(self.data) - 4
        self.pos = 0
        self.buf = 0
        self.cnt = 0

    def tell(self):
        return self.pos * 8 - self.cnt

    def overrun(self):
        """Ушли ли за конец данных дальше хвоста нулей."""
        return self.tell() > self.size_bits + 32

    def _fill(self):
        p = self.pos
        b = self.buf & ((1 << self.cnt) - 1)
        if p <= self.limit:
            self.buf = (b << 32) | _BITS_BE32(self.data, p)[0]
        else:
            self.buf = b << 32
        self.pos = p + 4
        self.cnt += 32

    def peek(self, n):
        """Следующие n бит (n <= 32) без продвижения."""
        if self.cnt < n:
            self._fill()
        return (self.buf >> (self.cnt - n)) & ((1 << n) - 1)

    def skip(self, n):
        while n > 32:
            self.skip(32)
            n -= 32
        if self.cnt < n:
            self._fill()
        self.cnt -= n

    def get(self, n):
        """Прочитать n бит (любое n >= 0)."""
        if n > 32:
            hi = self.get(n - 32)
            return (hi << 32) | self.get(32)
        if n == 0:
            return 0
        if self.cnt < n:
            self._fill()
        self.cnt -= n
        return (self.buf >> self.cnt) & ((1 << n) - 1)

    def align(self):
        """Дойти до границы байта."""
        self.skip(self.cnt & 7)

    def seek_bits(self, bitpos):
        """Встать на абсолютную битовую позицию."""
        if bitpos < 0:
            bitpos = 0
        self.pos = bitpos >> 3
        self.buf = 0
        self.cnt = 0
        rem = bitpos & 7
        if rem:
            self.skip(rem)

    def decode(self, lut):
        """Декодировать один символ по плоской таблице."""
        if self.cnt < LUT_BITS:
            self._fill()
        v = lut[(self.buf >> (self.cnt - LUT_BITS)) & LUT_MASK]
        if v < 0:
            raise CorruptArchive("RAR: invalid Huffman code in stream")
        self.cnt -= v & 15
        return v >> 4


def build_lut(lengths, creature=None, op="rar-huffman"):
    """Плоская таблица канонического кода по длинам (0 = символа нет).

    Переподписанный код (сумма Крафта > 1) честным упаковщиком не порождается —
    это битые данные, ответ CorruptArchive.
    """
    creature = own_creature(creature)
    creature.stress(1, op)
    creature.stress(LUT_SIZE >> 8, op)
    count = [0] * (MAX_CODE_LEN + 1)
    for ln in lengths:
        if ln:
            if ln > MAX_CODE_LEN:
                raise CorruptArchive("RAR: Huffman code length over 15")
            count[ln] += 1
    lut = [-1] * LUT_SIZE
    # первые коды каждой длины, выровненные к LUT_BITS
    code = 0
    start = [0] * (MAX_CODE_LEN + 2)
    for ln in range(1, MAX_CODE_LEN + 1):
        start[ln] = code
        code = (code + count[ln]) << 1
    nxt = start[:]
    for sym, ln in enumerate(lengths):
        if not ln:
            continue
        c = nxt[ln]
        nxt[ln] = c + 1
        if c >= (1 << ln):
            raise CorruptArchive("RAR: oversubscribed Huffman table")
        shift = LUT_BITS - ln
        a = c << shift
        b = a + (1 << shift)
        val = (sym << 4) | ln
        if b - a == 1:
            lut[a] = val
        else:
            lut[a:b] = [val] * (b - a)
    return lut


def read_bit_lengths20(br):
    """Длины 20 символов «кода длин» (общая для RAR3 и RAR5 запись).

    4 бита на длину; значение 15 — escape: следующий 4-битный счётчик Z, где
    Z = 0 означает настоящую длину 15, иначе подряд Z + 2 нуля.
    """
    out = [0] * 20
    i = 0
    while i < 20:
        ln = br.get(4)
        if ln == 15:
            z = br.get(4)
            if z == 0:
                out[i] = 15
                i += 1
            else:
                z += 2
                while z > 0 and i < 20:
                    out[i] = 0
                    i += 1
                    z -= 1
        else:
            out[i] = ln
            i += 1
    return out


def read_code_lengths(br, bd_lut, total, prev=None, op_check=None):
    """Прочитать `total` длин кодов через код длин bd_lut.

    Символы 0..15 — длина (в RAR3 — приращение к старой таблице по модулю 16,
    тогда передаётся `prev`); 16/17 — повтор предыдущей длины 3..10 / 11..138
    раз; 18/19 — нули 3..10 / 11..138 раз. Повтор в самом начале таблицы —
    битые данные.
    """
    table = [0] * total
    i = 0
    while i < total:
        if op_check is not None:
            op_check(br)
        n = br.decode(bd_lut)
        if n < 16:
            if prev is not None:
                table[i] = (n + prev[i]) & 15
            else:
                table[i] = n
            i += 1
        elif n < 18:
            rep = br.get(3) + 3 if n == 16 else br.get(7) + 11
            if i == 0:
                raise CorruptArchive("RAR: repeat code at table start")
            v = table[i - 1]
            while rep > 0 and i < total:
                table[i] = v
                i += 1
                rep -= 1
        else:
            rep = br.get(3) + 3 if n == 18 else br.get(7) + 11
            while rep > 0 and i < total:
                table[i] = 0
                i += 1
                rep -= 1
    return table


def copy_match(out, dist, length):
    """Дописать в out копию `length` байт с расстояния `dist` (перекрытие — повтор узора)."""
    start = len(out) - dist
    if dist <= 0 or start < 0:
        raise CorruptArchive("RAR: match distance before start of data")
    if dist >= length:
        out += out[start:start + length]
    else:
        chunk = out[start:]
        reps = length // dist + 1
        out += (chunk * reps)[:length]
