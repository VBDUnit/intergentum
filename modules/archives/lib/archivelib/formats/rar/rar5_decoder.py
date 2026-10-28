# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.rar.rar5_decoder — распаковка сжатых данных RAR5.

Поток файла — последовательность блоков. Каждый блок начинается с границы
байта: флаги (u8), контрольный байт, размер блока (1..3 байта LE). Флаги:
биты 0-2 — число значимых бит в последнем байте блока минус один; биты 3-4 —
длина поля размера минус один; бит 6 — последний блок файла; бит 7 — в начале
блока лежат таблицы Хаффмана. Контрольный байт = 0x5A ^ флаги ^ три байта
размера.

Символы основного алфавита (306):
  0..255   — литерал;
  256      — фильтр (описание следует в потоке);
  257      — повтор последнего совпадения;
  258..261 — совпадение с одним из четырёх последних расстояний, длина из
             отдельного алфавита длин;
  262..305 — новое совпадение: слот длины, затем слот расстояния.
Расстояние: слоты 0..3 — сами расстояния 1..4; дальше база (2|младший бит
слота) << (слот/2 - 1) плюс дополнительные биты; при четырёх и более
дополнительных битах младшие 4 бита берутся отдельным алфавитом. Совпадения
дальше 256, 8 КБ и 256 КБ удлиняются на 1, 2 и 3 байта.

Фильтры (дельта по каналам, x86 E8 / E8E9, ARM BL) применяются к уже
распакованному участку в момент записи наружу; окно для последующих
совпадений хранит нефильтрованные байты.

Окно здесь плоское: весь поток (при solid — поток всей группы) лежит в одном
bytearray, позиции абсолютные. Размер результата заявлен заголовком и
оплачивается кортизолом до распаковки.
"""

import re
import struct
from itertools import accumulate

from ...exceptions import CorruptArchive
from .rar_bits import (
    BitReader, build_lut, read_bit_lengths20, read_code_lengths, copy_match,
    LUT_BITS, LUT_MASK,
)

NC5 = 306
DC5 = 64
DCX5 = 80          # расширенный алфавит расстояний (алгоритм версии 1)
LDC5 = 16
RC5 = 44

FILTER_DELTA = 0
FILTER_E8 = 1
FILTER_E8E9 = 2
FILTER_ARM = 3

_MAX_FILTER_BLOCK5 = 0x400000   # предел блока фильтра по формату: длиннее — фильтр не применяется
_FILTER_COST5 = 128             # живая память одной записи фильтра, байт (оценка сверху)
_BATCH5 = 16384            # символов между проверками организма

_BE32_R5 = struct.Struct(">I").unpack_from
_LE32_R5 = struct.Struct("<I")
_E8_PAT = re.compile(b"\xe8")
_E8E9_PAT = re.compile(b"[\xe8\xe9]")


class _Rar5Filter:
    __slots__ = ("start", "length", "type", "channels", "done")

    def __init__(self, start, length, ftype, channels):
        self.start = start
        self.length = length
        self.type = ftype
        self.channels = channels
        self.done = False


class _Rar5State:
    """Состояние распаковщика, переживающее границы файлов solid-группы."""

    __slots__ = ("out", "old_dist", "last_len", "luts", "tables_read", "dc", "filter_mem")

    def __init__(self, extended):
        self.out = bytearray()
        self.old_dist = [0, 0, 0, 0]
        self.last_len = 0
        self.luts = None
        self.tables_read = False
        self.dc = DCX5 if extended else DC5
        self.filter_mem = 0     # кортизол под записями фильтров текущего файла


def _read_block_header5(br):
    br.align()
    flags = br.get(8)
    nbytes = ((flags >> 3) & 3) + 1
    if nbytes == 4:
        raise CorruptArchive("RAR5: bad block header")
    bit_size = (flags & 7) + 1
    check = br.get(8)
    size = 0
    for i in range(nbytes):
        size |= br.get(8) << (8 * i)
    if (0x5A ^ flags ^ size ^ (size >> 8) ^ (size >> 16)) & 0xFF != check:
        raise CorruptArchive("RAR5: block header checksum mismatch")
    start = br.tell() >> 3
    end_bits = (start + size - 1) * 8 + bit_size
    return end_bits, bool(flags & 0x40), bool(flags & 0x80)


def _read_tables5(br, st, creature):
    creature.stress(1, "rar5-tables")
    bl = read_bit_lengths20(br)
    bd = build_lut(bl, creature, "rar5-tables")
    dc = st.dc
    table = read_code_lengths(br, bd, NC5 + dc + LDC5 + RC5)
    if br.overrun():
        raise CorruptArchive("RAR5: truncated Huffman tables")
    st.luts = (
        build_lut(table[0:NC5], creature, "rar5-tables"),
        build_lut(table[NC5:NC5 + dc], creature, "rar5-tables"),
        build_lut(table[NC5 + dc:NC5 + dc + LDC5], creature, "rar5-tables"),
        build_lut(table[NC5 + dc + LDC5:], creature, "rar5-tables"),
    )
    st.tables_read = True


def _read_filter_number5(br):
    n = br.get(2) + 1
    v = 0
    for i in range(n):
        v |= br.get(8) << (8 * i)
    return v


def _decode_file5(st, br, unp_size, creature):
    """Распаковать один файл в общее окно. Вернуть (начало, фильтры)."""
    file_start = len(st.out)
    target = file_start + unp_size
    filters = []

    block_end, last_block, has_tables = _read_block_header5(br)
    if has_tables:
        _read_tables5(br, st, creature)
    if not st.tables_read:
        raise CorruptArchive("RAR5: no Huffman tables before data")

    out = st.out
    append = out.append
    old = st.old_dist
    last_len = st.last_len
    ld, dd, ldd, rd = st.luts
    data = br.data
    limit = br.limit
    end_guard = br.size_bits + 64
    buf, cnt, p = br.buf, br.cnt, br.pos
    batch_left = 0
    prev_len = len(out)

    while True:
        # граница блока: следующий блок или конец файла
        if (p << 3) - cnt >= block_end:
            br.buf, br.cnt, br.pos = buf, cnt, p
            done = False
            while br.tell() >= block_end:
                if last_block:
                    done = True
                    break
                block_end, last_block, has_tables = _read_block_header5(br)
                if has_tables:
                    _read_tables5(br, st, creature)
                    ld, dd, ldd, rd = st.luts
            if done:
                break
            buf, cnt, p = br.buf, br.cnt, br.pos

        if batch_left <= 0:
            creature.stress(1, "rar5-batch")
            creature.stress(_BATCH5 >> 6, "rar5-batch")
            grown = len(out) - prev_len
            prev_len = len(out)
            creature.stress(grown >> 16, "rar5-output")
            if len(out) > target:
                break
            if (p << 3) - cnt > end_guard:
                raise CorruptArchive("RAR5: compressed data ended unexpectedly")
            batch_left = _BATCH5
        batch_left -= 1

        if cnt < 32:
            buf &= (1 << cnt) - 1
            buf = (buf << 32) | (_BE32_R5(data, p)[0] if p <= limit else 0)
            p += 4
            cnt += 32
        v = ld[(buf >> (cnt - LUT_BITS)) & LUT_MASK]
        if v < 0:
            raise CorruptArchive("RAR5: invalid Huffman code in stream")
        cnt -= v & 15
        sym = v >> 4

        if sym < 256:
            append(sym)
            continue

        if sym >= 262:
            slot = sym - 262
            if cnt < 32:
                buf &= (1 << cnt) - 1
                buf = (buf << 32) | (_BE32_R5(data, p)[0] if p <= limit else 0)
                p += 4
                cnt += 32
            if slot < 8:
                length = 2 + slot
            else:
                lb = (slot >> 2) - 1
                cnt -= lb
                length = 2 + ((4 | (slot & 3)) << lb) + ((buf >> cnt) & ((1 << lb) - 1))
            if cnt < 32:
                buf &= (1 << cnt) - 1
                buf = (buf << 32) | (_BE32_R5(data, p)[0] if p <= limit else 0)
                p += 4
                cnt += 32
            v = dd[(buf >> (cnt - LUT_BITS)) & LUT_MASK]
            if v < 0:
                raise CorruptArchive("RAR5: invalid Huffman code in stream")
            cnt -= v & 15
            ds = v >> 4
            if ds < 4:
                dist = 1 + ds
            else:
                db = (ds >> 1) - 1
                dist = 1 + ((2 | (ds & 1)) << db)
                if db >= 4:
                    if db > 4:
                        need = db - 4
                        while need > 0:
                            if cnt < 32:
                                buf &= (1 << cnt) - 1
                                buf = (buf << 32) | (_BE32_R5(data, p)[0] if p <= limit else 0)
                                p += 4
                                cnt += 32
                            take = need if need <= 24 else 24
                            cnt -= take
                            need -= take
                            dist += ((buf >> cnt) & ((1 << take) - 1)) << (4 + need)
                    if cnt < 32:
                        buf &= (1 << cnt) - 1
                        buf = (buf << 32) | (_BE32_R5(data, p)[0] if p <= limit else 0)
                        p += 4
                        cnt += 32
                    v = ldd[(buf >> (cnt - LUT_BITS)) & LUT_MASK]
                    if v < 0:
                        raise CorruptArchive("RAR5: invalid Huffman code in stream")
                    cnt -= v & 15
                    dist += v >> 4
                else:
                    if cnt < 32:
                        buf &= (1 << cnt) - 1
                        buf = (buf << 32) | (_BE32_R5(data, p)[0] if p <= limit else 0)
                        p += 4
                        cnt += 32
                    cnt -= db
                    dist += (buf >> cnt) & ((1 << db) - 1)
            if dist > 0x100:
                length += 1
                if dist > 0x2000:
                    length += 1
                    if dist > 0x40000:
                        length += 1
            old[3] = old[2]
            old[2] = old[1]
            old[1] = old[0]
            old[0] = dist
            last_len = length
            copy_match(out, dist, length)
            continue

        if sym == 256:
            br.buf, br.cnt, br.pos = buf, cnt, p
            start = _read_filter_number5(br)
            length = _read_filter_number5(br)
            if length > _MAX_FILTER_BLOCK5:
                length = 0
            ftype = br.get(3)
            channels = br.get(5) + 1 if ftype == FILTER_DELTA else 0
            buf, cnt, p = br.buf, br.cnt, br.pos
            creature.stress(1, "rar5-filter")
            # запись фильтра живёт до выдачи файла — это память, платим кортизолом;
            # отпускает её rar5_decompress_solid после выдачи
            creature.charge(_FILTER_COST5, "rar5-filter")
            st.filter_mem += _FILTER_COST5
            filters.append(_Rar5Filter(len(out) + start, length, ftype, channels))
            continue

        if sym == 257:
            if last_len:
                copy_match(out, old[0], last_len)
            continue

        # 258..261: одно из четырёх последних расстояний
        idx = sym - 258
        dist = old[idx]
        while idx > 0:
            old[idx] = old[idx - 1]
            idx -= 1
        old[0] = dist
        if cnt < 32:
            buf &= (1 << cnt) - 1
            buf = (buf << 32) | (_BE32_R5(data, p)[0] if p <= limit else 0)
            p += 4
            cnt += 32
        v = rd[(buf >> (cnt - LUT_BITS)) & LUT_MASK]
        if v < 0:
            raise CorruptArchive("RAR5: invalid Huffman code in stream")
        cnt -= v & 15
        slot = v >> 4
        if slot < 8:
            length = 2 + slot
        else:
            lb = (slot >> 2) - 1
            if cnt < 32:
                buf &= (1 << cnt) - 1
                buf = (buf << 32) | (_BE32_R5(data, p)[0] if p <= limit else 0)
                p += 4
                cnt += 32
            cnt -= lb
            length = 2 + ((4 | (slot & 3)) << lb) + ((buf >> cnt) & ((1 << lb) - 1))
        last_len = length
        copy_match(out, dist, length)

    br.buf, br.cnt, br.pos = buf, cnt, p
    st.last_len = last_len
    return file_start, filters


def _apply_filter5(flt, block, file_offset, creature):
    """Применить фильтр к копии участка. Вернуть отфильтрованные байты."""
    creature.stress(1, "rar5-filter-apply")
    creature.stress(len(block) >> 12, "rar5-filter-apply")
    n = len(block)
    t = flt.type
    if t == FILTER_E8 or t == FILTER_E8E9:
        data = bytearray(block)
        pat = _E8E9_PAT if t == FILTER_E8E9 else _E8_PAT
        pack = _LE32_R5.pack_into
        unpack = _LE32_R5.unpack_from
        i = 0
        while True:
            m = pat.search(data, i, n - 4)
            if m is None:
                break
            i = m.start()
            offset = (i + 1 + file_offset) % 0x1000000
            addr = unpack(data, i + 1)[0]
            if addr & 0x80000000:
                if ((addr + offset) & 0x80000000) == 0:
                    pack(data, i + 1, (addr + 0x1000000) & 0xFFFFFFFF)
            elif ((addr - 0x1000000) & 0x80000000) != 0:
                pack(data, i + 1, (addr - offset) & 0xFFFFFFFF)
            i += 5
        return bytes(data)
    if t == FILTER_ARM:
        data = bytearray(block)
        for cur in range(0, n - 3, 4):
            if data[cur + 3] == 0xEB:
                off = data[cur] | (data[cur + 1] << 8) | (data[cur + 2] << 16)
                off = (off - ((file_offset + cur) >> 2)) & 0xFFFFFF
                data[cur] = off & 0xFF
                data[cur + 1] = (off >> 8) & 0xFF
                data[cur + 2] = off >> 16
        return bytes(data)
    if t == FILTER_DELTA:
        return delta_decode(block, flt.channels)
    return None


def _sub_byte5(a, b):
    return (a - b) & 0xFF


def delta_decode(block, channels):
    """Обратная дельта: байты каждого канала лежат подряд, на выходе — вперемешку.

    Значение канала = предыдущее значение минус очередной байт входа (по модулю 256).
    """
    n = len(block)
    dst = bytearray(n)
    src = 0
    for c in range(channels):
        cnt = len(range(c, n, channels))
        if cnt == 0:
            continue
        seg = block[src:src + cnt]
        src += cnt
        vals = list(accumulate(seg, _sub_byte5, initial=0))
        dst[c:n:channels] = bytes(vals[1:])
    return bytes(dst)


def _emit_file5(st, file_start, unp_size, filters, creature):
    """Собрать выход файла: сырые участки окна + отфильтрованные блоки по порядку."""
    out = st.out
    end = len(out)
    if not filters:
        return bytes(out[file_start:file_start + unp_size])
    parts = []
    border = file_start
    written = 0
    for flt in filters:
        if flt.done:
            continue
        if not (border <= flt.start < end):
            continue
        if border != flt.start:
            parts.append(out[border:flt.start])
            written += flt.start - border
            border = flt.start
        if flt.length <= end - border:
            if flt.length > 0:
                block = bytes(out[flt.start:flt.start + flt.length])
                res = _apply_filter5(flt, block, written, creature)
                if res is not None:
                    parts.append(res)
                written += flt.length
                border = flt.start + flt.length
                flt.done = True
        else:
            # блок фильтра не дораспакован: остаток файла не пишется
            end = border
            break
    if border < end:
        parts.append(out[border:end])
    data = b"".join(parts)
    return data[:unp_size]


def rar5_decompress(packed, unp_size, window_size, creature, extended=False):
    """Распаковать один (не solid) файл RAR5."""
    return rar5_decompress_solid([packed], [unp_size], window_size, creature, extended)


def rar5_decompress_solid(packed_list, sizes, window_size, creature, extended=False):
    """Распаковать группу файлов общим окном. Вернуть склейку их содержимого."""
    creature.stress(1, "rar5-unpack")
    total = 0
    for s in sizes:
        creature.stress_field(s.bit_length() >> 3, "rar5-unp-size")
        total += s
    # окно + собранный выход живут одновременно
    reserve = total * 2 + 8192
    creature.charge(reserve, "rar5-window")
    st = _Rar5State(extended)
    try:
        parts = []
        for packed, size in zip(packed_list, sizes):
            creature.stress(1, "rar5-file")
            creature.stress(len(packed) >> 12, "rar5-file-input")
            br = BitReader(packed)
            st.filter_mem = 0
            file_start, filters = _decode_file5(st, br, size, creature)
            produced = len(st.out) - file_start
            if produced < size:
                raise CorruptArchive("RAR5: unpacked data shorter than declared")
            parts.append(_emit_file5(st, file_start, size, filters, creature))
            creature.release(st.filter_mem)
            st.filter_mem = 0
        return b"".join(parts)
    finally:
        creature.release(reserve + st.filter_mem)
