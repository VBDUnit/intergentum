# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.rar.rar3_decoder — распаковка сжатых данных RAR 3.x
(версия алгоритма 29, WinRAR 2.9–4.x).

Поток файла чередует блоки двух видов: LZ с кодами Хаффмана и PPM (модель
PPMd var.H). Каждый блок начинается с таблиц на границе байта; старший бит
первых двух байт выбирает PPM, следующий — сохранять ли старую таблицу длин
(длины LZ кодируются приращением к ней по модулю 16).

Алфавит LZ (299 символов):
  0..255   — литерал;
  256      — конец блока: дальше новые таблицы или конец файла;
  257      — описание фильтра;
  258      — повтор последнего совпадения;
  259..262 — одно из четырёх последних расстояний, длина отдельным алфавитом;
  263..270 — короткое совпадение длины 2;
  271..298 — совпадение: слот длины, затем слот расстояния; при слоте больше 9
             младшие 4 бита расстояния идут своим алфавитом, причём значение 16
             означает «повторить прошлые младшие биты ещё 16 раз».
Совпадения дальше 8 КБ и 256 КБ удлиняются на 1 и 2 байта.

В блоке PPM служебный символ (по умолчанию 2) открывает команду: 0 — новые
таблицы, 2 — конец файла, 3 — фильтр, 4 — совпадение (3 байта расстояния и
байт длины), 5 — повтор предыдущего байта; иначе служебный символ — литерал.

Окно плоское (как в rar5_decoder). Фильтры копятся в стеке и применяются при
сборке вывода файла; окно хранит нефильтрованные байты.
"""

import struct

from ...exceptions import CorruptArchive
from ...codec.ppmd import PpmdModel, RangeDecoderRar
from .rar_bits import (
    BitReader, build_lut, read_bit_lengths20, read_code_lengths, copy_match,
    LUT_BITS, LUT_MASK,
)
from .rar3_vm import parse_filter, run_filter, VM_MEMSIZE

NC3 = 299
DC3 = 60
LDC3 = 17
RC3 = 28
TABLE_SIZE3 = NC3 + DC3 + LDC3 + RC3

_LEN_BASE3 = (0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 14, 16, 20, 24, 28, 32, 40, 48,
             56, 64, 80, 96, 112, 128, 160, 192, 224)
_LEN_BITS3 = (0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4,
             4, 4, 5, 5, 5, 5)
_SHORT_BASE3 = (0, 4, 8, 16, 32, 64, 128, 192)
_SHORT_BITS3 = (2, 2, 3, 4, 5, 6, 6, 6)


def _dist_tables3():
    """Базы и доп. биты 60 слотов расстояния: 4 слота по 0 бит, по два слота на
    1..15 бит, 14 слотов по 16 бит, 12 слотов по 18 бит."""
    counts = (4,) + (2,) * 15 + (14, 0, 12)
    base, bits = [], []
    dist = 0
    for nbits, cnt in enumerate(counts):
        for _ in range(cnt):
            base.append(dist)
            bits.append(nbits)
            dist += 1 << nbits
    return tuple(base), tuple(bits)


_DIST_BASE3, _DIST_BITS3 = _dist_tables3()

_BE32_R3 = struct.Struct(">I").unpack_from
_BATCH3 = 16384
_LOW_DIST_REPEAT3 = 16


class _Rar3State:
    """Состояние распаковщика, переживающее файлы solid-потока."""

    __slots__ = (
        "out", "old_dist", "last_len", "prev_low", "low_rep", "luts",
        "old_table", "tables_read", "ppm_mode", "ppm", "rc", "esc",
        "filters", "old_lens", "last_filter", "vm_mem", "creature", "br",
        "def_mem", "use_mem",
    )

    def __init__(self, creature):
        self.out = bytearray()
        self.old_dist = [0, 0, 0, 0]
        self.last_len = 0
        self.prev_low = 0
        self.low_rep = 0
        self.luts = None
        self.old_table = [0] * TABLE_SIZE3
        self.tables_read = False
        self.ppm_mode = False
        self.ppm = None
        self.rc = None
        self.esc = 2
        self.filters = []
        self.old_lens = []
        self.last_filter = 0
        self.creature = creature
        # память RarVM — до выделения под кортизолом; отпускается вместе с окном
        creature.charge(VM_MEMSIZE + 4, "rar3-vm-memory")
        self.vm_mem = bytearray(VM_MEMSIZE + 4)
        self.br = None
        # кортизол под записями фильтров: определения живут через файлы
        # solid-потока, применения — до выдачи своего файла
        self.def_mem = 0
        self.use_mem = 0

    def drop_ppm(self):
        if self.ppm is not None:
            self.ppm.release()
        self.ppm = None
        self.rc = None


def _ppm_init3(st, br):
    """Начало блока PPM. Вернуть False, если блок невозможен (как у упаковщика)."""
    flags = br.get(8)
    reset = bool(flags & 0x20)
    max_mb = br.get(8) if reset else 0
    if not reset and st.ppm is None:
        return False
    if flags & 0x40:
        st.esc = br.get(8)

    def read_byte():
        # декодер диапазона читает из потока ТЕКУЩЕГО файла (в solid он меняется)
        return st.br.get(8)

    if reset:
        order = (flags & 0x1F) + 1
        if order > 16:
            order = 16 + (order - 16) * 3
        if order == 1:
            st.drop_ppm()
            return False
        st.drop_ppm()
        st.creature.stress(1, "rar3-ppm-init")
        st.ppm = PpmdModel((max_mb + 1) << 20, order, st.creature)
    st.rc = RangeDecoderRar(read_byte)
    return True


def _read_tables3(st, br):
    """Таблицы блока (LZ) или начало блока PPM. Вернуть False при отказе."""
    creature = st.creature
    creature.stress(1, "rar3-tables")
    br.align()
    head = br.peek(16)
    if head & 0x8000:
        st.ppm_mode = True
        return _ppm_init3(st, br)
    st.ppm_mode = False
    st.prev_low = 0
    st.low_rep = 0
    if not head & 0x4000:
        st.old_table = [0] * TABLE_SIZE3
    br.skip(2)
    bl = read_bit_lengths20(br)
    bd = build_lut(bl, creature, "rar3-tables")
    table = read_code_lengths(br, bd, TABLE_SIZE3, prev=st.old_table)
    if br.overrun():
        return False
    st.tables_read = True
    st.luts = (
        build_lut(table[0:NC3], creature, "rar3-tables"),
        build_lut(table[NC3:NC3 + DC3], creature, "rar3-tables"),
        build_lut(table[NC3 + DC3:NC3 + DC3 + LDC3], creature, "rar3-tables"),
        build_lut(table[NC3 + DC3 + LDC3:], creature, "rar3-tables"),
    )
    st.old_table = table
    return True


def _read_vm_code3(br):
    first = br.get(8)
    length = (first & 7) + 1
    if length == 7:
        length = br.get(8) + 7
    elif length == 8:
        length = br.get(16)
    if length == 0:
        return None
    code = bytes(br.get(8) for _ in range(length))
    return first, code


def _decode_lz3(st, br, target, stack):
    """LZ-блоки до конца файла, смены на PPM или исчерпания входа.

    Вернуть 'eof' (конец файла), 'ppm' (дальше блок PPM) или 'stop'.
    """
    creature = st.creature
    out = st.out
    append = out.append
    old = st.old_dist
    last_len = st.last_len
    prev_low = st.prev_low
    low_rep = st.low_rep
    ld, dd, ldd, rd = st.luts
    data = br.data
    limit = br.limit
    end_guard = br.size_bits + 64
    buf, cnt, p = br.buf, br.cnt, br.pos
    batch_left = 0
    prev_len = len(out)
    result = "stop"

    while True:
        if batch_left <= 0:
            creature.stress(1, "rar3-batch")
            creature.stress(_BATCH3 >> 6, "rar3-batch")
            grown = len(out) - prev_len
            prev_len = len(out)
            creature.stress(grown >> 16, "rar3-output")
            if len(out) > target or (p << 3) - cnt > end_guard:
                break
            batch_left = _BATCH3
        batch_left -= 1

        if cnt < 32:
            buf &= (1 << cnt) - 1
            buf = (buf << 32) | (_BE32_R3(data, p)[0] if p <= limit else 0)
            p += 4
            cnt += 32
        v = ld[(buf >> (cnt - LUT_BITS)) & LUT_MASK]
        if v < 0:
            raise CorruptArchive("RAR3: invalid Huffman code in stream")
        cnt -= v & 15
        sym = v >> 4

        if sym < 256:
            append(sym)
            continue

        if sym >= 271:
            sym -= 271
            length = _LEN_BASE3[sym] + 3
            lb = _LEN_BITS3[sym]
            if cnt < 32:
                buf &= (1 << cnt) - 1
                buf = (buf << 32) | (_BE32_R3(data, p)[0] if p <= limit else 0)
                p += 4
                cnt += 32
            if lb:
                cnt -= lb
                length += (buf >> cnt) & ((1 << lb) - 1)
            if cnt < 32:
                buf &= (1 << cnt) - 1
                buf = (buf << 32) | (_BE32_R3(data, p)[0] if p <= limit else 0)
                p += 4
                cnt += 32
            v = dd[(buf >> (cnt - LUT_BITS)) & LUT_MASK]
            if v < 0:
                raise CorruptArchive("RAR3: invalid Huffman code in stream")
            cnt -= v & 15
            ds = v >> 4
            dist = _DIST_BASE3[ds] + 1
            db = _DIST_BITS3[ds]
            if db:
                if ds > 9:
                    if cnt < 32:
                        buf &= (1 << cnt) - 1
                        buf = (buf << 32) | (_BE32_R3(data, p)[0] if p <= limit else 0)
                        p += 4
                        cnt += 32
                    if db > 4:
                        cnt -= db - 4
                        dist += ((buf >> cnt) & ((1 << (db - 4)) - 1)) << 4
                    if low_rep > 0:
                        low_rep -= 1
                        dist += prev_low
                    else:
                        if cnt < 32:
                            buf &= (1 << cnt) - 1
                            buf = (buf << 32) | (_BE32_R3(data, p)[0] if p <= limit else 0)
                            p += 4
                            cnt += 32
                        v = ldd[(buf >> (cnt - LUT_BITS)) & LUT_MASK]
                        if v < 0:
                            raise CorruptArchive("RAR3: invalid Huffman code in stream")
                        cnt -= v & 15
                        low = v >> 4
                        if low == 16:
                            low_rep = _LOW_DIST_REPEAT3 - 1
                            dist += prev_low
                        else:
                            dist += low
                            prev_low = low
                else:
                    if cnt < 32:
                        buf &= (1 << cnt) - 1
                        buf = (buf << 32) | (_BE32_R3(data, p)[0] if p <= limit else 0)
                        p += 4
                        cnt += 32
                    cnt -= db
                    dist += (buf >> cnt) & ((1 << db) - 1)
            if dist >= 0x2000:
                length += 1
                if dist >= 0x40000:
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
            st.last_len, st.prev_low, st.low_rep = last_len, prev_low, low_rep
            head = br.peek(16)
            if head & 0x8000:
                new_table = True
                new_file = False
                br.skip(1)
            else:
                new_file = True
                new_table = bool(head & 0x4000)
                br.skip(2)
            st.tables_read = not new_table
            if new_file:
                result = "eof"
                buf, cnt, p = br.buf, br.cnt, br.pos
                break
            if not _read_tables3(st, br):
                buf, cnt, p = br.buf, br.cnt, br.pos
                break
            buf, cnt, p = br.buf, br.cnt, br.pos
            last_len, prev_low, low_rep = st.last_len, st.prev_low, st.low_rep
            if st.ppm_mode:
                result = "ppm"
                break
            ld, dd, ldd, rd = st.luts
            continue

        if sym == 257:
            br.buf, br.cnt, br.pos = buf, cnt, p
            vm = _read_vm_code3(br)
            buf, cnt, p = br.buf, br.cnt, br.pos
            creature.stress(1, "rar3-filter")
            if vm is None or not parse_filter(st, stack, vm[0], vm[1], len(out)):
                break
            continue

        if sym == 258:
            if last_len:
                copy_match(out, old[0], last_len)
            continue

        if sym < 263:
            idx = sym - 259
            dist = old[idx]
            while idx > 0:
                old[idx] = old[idx - 1]
                idx -= 1
            old[0] = dist
            if cnt < 32:
                buf &= (1 << cnt) - 1
                buf = (buf << 32) | (_BE32_R3(data, p)[0] if p <= limit else 0)
                p += 4
                cnt += 32
            v = rd[(buf >> (cnt - LUT_BITS)) & LUT_MASK]
            if v < 0:
                raise CorruptArchive("RAR3: invalid Huffman code in stream")
            cnt -= v & 15
            ls = v >> 4
            length = _LEN_BASE3[ls] + 2
            lb = _LEN_BITS3[ls]
            if lb:
                if cnt < 32:
                    buf &= (1 << cnt) - 1
                    buf = (buf << 32) | (_BE32_R3(data, p)[0] if p <= limit else 0)
                    p += 4
                    cnt += 32
                cnt -= lb
                length += (buf >> cnt) & ((1 << lb) - 1)
            last_len = length
            copy_match(out, dist, length)
            continue

        # 263..270: короткое совпадение длины 2
        sym -= 263
        dist = _SHORT_BASE3[sym] + 1
        sb = _SHORT_BITS3[sym]
        if cnt < 32:
            buf &= (1 << cnt) - 1
            buf = (buf << 32) | (_BE32_R3(data, p)[0] if p <= limit else 0)
            p += 4
            cnt += 32
        cnt -= sb
        dist += (buf >> cnt) & ((1 << sb) - 1)
        old[3] = old[2]
        old[2] = old[1]
        old[1] = old[0]
        old[0] = dist
        last_len = 2
        copy_match(out, dist, 2)

    br.buf, br.cnt, br.pos = buf, cnt, p
    st.last_len, st.prev_low, st.low_rep = last_len, prev_low, low_rep
    return result


def _decode_ppm3(st, br, target, stack):
    """PPM-блоки до конца файла или перехода на LZ. Вернуть 'eof', 'lz' или 'stop'."""
    creature = st.creature
    out = st.out
    append = out.append
    model = st.ppm
    rc = st.rc
    esc = st.esc
    count = 0

    def symbol():
        s = model.decode_symbol(rc)
        if s < 0:
            st.drop_ppm()
            st.ppm_mode = False
            return -1
        return s

    while True:
        if count <= 0:
            creature.stress(1, "rar3-ppm-batch")
            creature.stress(4096 >> 4, "rar3-ppm-batch")
            if len(out) > target or br.overrun():
                return "stop"
            count = 4096
        count -= 1
        ch = symbol()
        if ch < 0:
            return "stop"
        if ch == esc:
            nxt = symbol()
            if nxt < 0:
                return "stop"
            if nxt == 0:
                if not _read_tables3(st, br):
                    return "stop"
                if not st.ppm_mode:
                    return "lz"
                model = st.ppm
                rc = st.rc
                esc = st.esc
                continue
            if nxt == 2:
                return "eof"
            if nxt == 3:
                first = symbol()
                if first < 0:
                    return "stop"
                length = (first & 7) + 1
                if length == 7:
                    b1 = symbol()
                    if b1 < 0:
                        return "stop"
                    length = b1 + 7
                elif length == 8:
                    b1 = symbol()
                    b2 = symbol() if b1 >= 0 else -1
                    if b2 < 0:
                        return "stop"
                    length = b1 * 256 + b2
                if length == 0:
                    return "stop"
                code = bytearray()
                for _ in range(length):
                    c = symbol()
                    if c < 0:
                        return "stop"
                    code.append(c)
                creature.stress(1, "rar3-filter")
                if not parse_filter(st, stack, first, bytes(code), len(out)):
                    return "stop"
                continue
            if nxt == 4:
                dist = 0
                length = 0
                for i in range(4):
                    c = symbol()
                    if c < 0:
                        return "stop"
                    if i == 3:
                        length = c
                    else:
                        dist = (dist << 8) + c
                copy_match(out, dist + 2, length + 32)
                continue
            if nxt == 5:
                c = symbol()
                if c < 0:
                    return "stop"
                copy_match(out, 1, c + 4)
                continue
        append(ch)


def _decode_file3(st, br, unp_size, stack):
    file_start = len(st.out)
    target = file_start + unp_size
    # флаг «таблицы прочитаны» ставит только LZ-ветка: поток с PPM начинает
    # каждый файл заново заголовком блока (и переинициализирует декодер диапазона)
    if not st.tables_read:
        if not _read_tables3(st, br):
            return file_start
    while True:
        if st.ppm_mode:
            if st.ppm is None:
                break
            r = _decode_ppm3(st, br, target, stack)
            if r == "lz":
                continue
            break
        if st.luts is None:
            break
        r = _decode_lz3(st, br, target, stack)
        if r == "ppm":
            continue
        break
    return file_start


def _emit_file3(st, file_start, unp_size, stack):
    """Вывод файла: сырые участки окна и отфильтрованные блоки по порядку стека."""
    out = st.out
    end = len(out)
    if not stack:
        return bytes(out[file_start:file_start + unp_size])
    parts = []
    border = file_start
    written = 0
    i = 0
    n = len(stack)
    while i < n:
        f = stack[i]
        if f is None or not (border <= f.start < end):
            i += 1
            continue
        if border != f.start:
            parts.append(out[border:f.start])
            written += f.start - border
            border = f.start
        if f.length > end - border:
            end = border
            break
        f.regs[6] = written & 0xFFFFFFFF
        data = run_filter(f.type, f.regs, st.vm_mem,
                          bytes(out[f.start:f.start + f.length]), st.creature)
        stack[i] = None
        while i + 1 < n:
            g = stack[i + 1]
            if g is None or g.start != f.start or g.length != len(data):
                break
            g.regs[6] = written & 0xFFFFFFFF
            data = run_filter(g.type, g.regs, st.vm_mem, data, st.creature)
            i += 1
            stack[i] = None
        parts.append(data)
        written += len(data)
        border = f.start + f.length
        i += 1
    if border < end:
        parts.append(out[border:end])
    return b"".join(parts)[:unp_size]


def rar3_decompress(packed, unp_size, creature):
    """Распаковать один (не solid) файл RAR 3.x."""
    return rar3_decompress_solid([packed], [unp_size], creature)


def rar3_decompress_solid(packed_list, sizes, creature):
    """Распаковать файлы solid-группы общим окном. Вернуть склейку их содержимого."""
    creature.stress(1, "rar3-unpack")
    total = 0
    for s in sizes:
        creature.stress_field(s.bit_length() >> 3, "rar3-unp-size")
        total += s
    reserve = total * 2 + 8192
    creature.charge(reserve, "rar3-window")
    try:
        st = _Rar3State(creature)
    except BaseException:
        creature.release(reserve)
        raise
    try:
        parts = []
        for packed, size in zip(packed_list, sizes):
            creature.stress(1, "rar3-file")
            creature.stress(len(packed) >> 12, "rar3-file-input")
            br = BitReader(packed)
            st.br = br
            stack = []
            file_start = _decode_file3(st, br, size, stack)
            if len(st.out) - file_start < size:
                raise CorruptArchive("RAR3: unpacked data shorter than declared")
            parts.append(_emit_file3(st, file_start, size, stack))
            creature.release(st.use_mem)
            st.use_mem = 0
        return b"".join(parts)
    finally:
        st.drop_ppm()
        creature.release(reserve + VM_MEMSIZE + 4 + st.def_mem + st.use_mem)
