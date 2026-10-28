# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.formats.rar.rar3_vm — фильтры RAR 3.x.

Фильтр в RAR 3.x передаётся как программа для виртуальной машины RarVM. На
практике упаковщик пользуется шестью стандартными программами, и распаковщику
достаточно узнать программу (по длине и CRC32 её кода) и выполнить
соответствующее преобразование напрямую. Произвольный байт-код виртуальной
машины не исполняется: такой фильтр — UnsupportedFeature.

Память машины — 256 КБ (+4 байта хвоста); блок данных копируется в её начало.
Регистры R0..R6 задаёт описание фильтра; R4 — длина блока, R6 — сколько байт
файла уже записано до блока. Фильтры E8/E8E9/Itanium правят блок на месте;
дельта, RGB и аудио пишут результат во вторую половину памяти (за входом).
"""

import zlib

from ...exceptions import CorruptArchive, UnsupportedFeature
from .rar_bits import BitReader

VM_MEMSIZE = 0x40000
VM_MEMMASK = VM_MEMSIZE - 1

F_NONE = 0
F_E8 = 1
F_E8E9 = 2
F_ITANIUM = 3
F_DELTA = 4
F_RGB = 5
F_AUDIO = 6

# (длина кода, CRC32 кода) → тип стандартной программы
_STANDARD = {
    (53, 0xAD576887): F_E8,
    (57, 0x3CD7E57E): F_E8E9,
    (120, 0x3769893F): F_ITANIUM,
    (29, 0x0E06077D): F_DELTA,
    (149, 0x1C2C5DC8): F_RGB,
    (216, 0xBC85E701): F_AUDIO,
}

_ITANIUM_MASKS = (4, 4, 6, 6, 0, 0, 7, 7, 4, 4, 0, 0, 4, 4, 0, 0)


def identify_program(code):
    """Тип стандартной программы по её байт-коду (F_NONE — не стандартная).

    Первый байт кода — XOR всех остальных; не сошёлся — код битый.
    """
    x = 0
    for b in code[1:]:
        x ^= b
    if not code or x != code[0]:
        return F_NONE
    return _STANDARD.get((len(code), zlib.crc32(code) & 0xFFFFFFFF), F_NONE)


def read_vm_number(br):
    """Число в кодировке RarVM: 2 бита формата, затем 4, 8, 16 или 32 бита."""
    v = br.peek(16)
    kind = v & 0xC000
    if kind == 0:
        br.skip(6)
        return (v >> 10) & 0xF
    if kind == 0x4000:
        if (v & 0x3C00) == 0:
            br.skip(14)
            return 0xFFFFFF00 | ((v >> 2) & 0xFF)
        br.skip(10)
        return (v >> 6) & 0xFF
    br.skip(2)
    if kind == 0x8000:
        return br.get(16)
    hi = br.get(16)
    return (hi << 16) | br.get(16)


def _itanium_get(data, pos, count):
    a = pos >> 3
    v = data[a] | (data[a + 1] << 8) | (data[a + 2] << 16) | (data[a + 3] << 24)
    return (v >> (pos & 7)) & (0xFFFFFFFF >> (32 - count))


def _itanium_set(data, value, pos, count):
    a = pos >> 3
    sh = pos & 7
    and_mask = (~((0xFFFFFFFF >> (32 - count)) << sh)) & 0xFFFFFFFF
    value = (value << sh) & 0xFFFFFFFF
    for i in range(4):
        data[a + i] = (data[a + i] & and_mask & 0xFF) | (value & 0xFF)
        and_mask = (and_mask >> 8) | 0xFF000000
        value >>= 8


def _e8(mem, size, file_offset, e9):
    if size > VM_MEMSIZE or size < 4:
        return False
    i = 0
    lim = size - 4
    while i < lim:
        b = mem[i]
        i += 1
        if b == 0xE8 or (e9 and b == 0xE9):
            offset = (i + file_offset) & 0xFFFFFFFF
            addr = int.from_bytes(mem[i:i + 4], "little")
            if addr & 0x80000000:
                if ((addr + offset) & 0x80000000) == 0:
                    mem[i:i + 4] = ((addr + 0x1000000) & 0xFFFFFFFF).to_bytes(4, "little")
            elif ((addr - 0x1000000) & 0x80000000) != 0:
                mem[i:i + 4] = ((addr - offset) & 0xFFFFFFFF).to_bytes(4, "little")
            i += 4
    return True


def _itanium(mem, size, file_offset):
    if size > VM_MEMSIZE or size < 21:
        return False
    pos = 0
    file_offset >>= 4
    while pos < size - 21:
        b = (mem[pos] & 0x1F) - 0x10
        if b >= 0:
            cmd = _ITANIUM_MASKS[b]
            if cmd:
                for i in range(3):
                    if cmd & (1 << i):
                        start = i * 41 + 5
                        bits = pos * 8
                        if _itanium_get(mem, bits + start + 37, 4) == 5:
                            off = _itanium_get(mem, bits + start + 13, 20)
                            _itanium_set(mem, (off - file_offset) & 0xFFFFF,
                                         bits + start + 13, 20)
        pos += 16
        file_offset += 1
    return True


def _delta(mem, size, channels):
    if size > VM_MEMSIZE // 2 or channels == 0:
        return False
    # канал с номером не меньше size не получает ни одного байта: обходить
    # его незачем, результат тот же
    src = 0
    for c in range(min(channels, size)):
        prev = 0
        for d in range(size + c, size * 2, channels):
            prev = (prev - mem[src]) & 0xFF
            mem[d] = prev
            src += 1
    return True


def _rgb(mem, size, r0, pos_r):
    width = (r0 - 3) & 0xFFFFFFFF
    if size > VM_MEMSIZE // 2 or size < 3 or width > size or pos_r > 2:
        return False
    src = 0
    dst = size
    for ch in range(3):
        prev = 0
        for i in range(ch, size, 3):
            if i >= width + 3:
                up = mem[dst + i - width]
                up_left = mem[dst + i - width - 3]
                pred = prev + up - up_left
                pa = abs(pred - prev)
                pb = abs(pred - up)
                pc = abs(pred - up_left)
                if pa <= pb and pa <= pc:
                    pred = prev
                elif pb <= pc:
                    pred = up
                else:
                    pred = up_left
            else:
                pred = prev
            prev = (pred - mem[src]) & 0xFF
            src += 1
            mem[dst + i] = prev
    for i in range(pos_r, size - 2, 3):
        g = mem[dst + i + 1]
        mem[dst + i] = (mem[dst + i] + g) & 0xFF
        mem[dst + i + 2] = (mem[dst + i + 2] + g) & 0xFF
    return True


def _audio(mem, size, channels):
    if size > VM_MEMSIZE // 2 or channels == 0:
        return False
    src = 0
    dst = size
    for ch in range(min(channels, size)):     # пустые каналы не обходим
        prev_byte = 0
        prev_delta = 0
        dif = [0] * 7
        d1 = d2 = d3 = 0
        k1 = k2 = k3 = 0
        count = 0
        for i in range(ch, size, channels):
            d3 = d2
            d2 = prev_delta - d1
            d1 = prev_delta
            pred = ((8 * prev_byte + k1 * d1 + k2 * d2 + k3 * d3) >> 3) & 0xFF
            cur = mem[src]
            src += 1
            pred = (pred - cur) & 0xFF
            mem[dst + i] = pred
            pd = (pred - prev_byte) & 0xFF
            prev_delta = pd - 256 if pd >= 128 else pd
            prev_byte = pred
            d = (cur - 256 if cur >= 128 else cur) * 8
            dif[0] += abs(d)
            dif[1] += abs(d - d1)
            dif[2] += abs(d + d1)
            dif[3] += abs(d - d2)
            dif[4] += abs(d + d2)
            dif[5] += abs(d - d3)
            dif[6] += abs(d + d3)
            if (count & 0x1F) == 0:
                best = dif[0]
                idx = 0
                dif[0] = 0
                for j in range(1, 7):
                    if dif[j] < best:
                        best = dif[j]
                        idx = j
                    dif[j] = 0
                if idx == 1:
                    if k1 >= -16:
                        k1 -= 1
                elif idx == 2:
                    if k1 < 16:
                        k1 += 1
                elif idx == 3:
                    if k2 >= -16:
                        k2 -= 1
                elif idx == 4:
                    if k2 < 16:
                        k2 += 1
                elif idx == 5:
                    if k3 >= -16:
                        k3 -= 1
                elif idx == 6:
                    if k3 < 16:
                        k3 += 1
            count += 1
    return True


def run_filter(ftype, regs, mem, block, creature):
    """Выполнить стандартную программу над блоком. Вернуть отфильтрованные байты.

    regs — R0..R6; mem — память машины (bytearray, живёт между фильтрами).
    """
    if ftype == F_NONE:
        raise UnsupportedFeature("RAR3: non-standard RarVM filter program")
    creature.stress(1, "rar3-filter")
    creature.stress(len(block) >> 12, "rar3-filter")
    n = min(len(block), VM_MEMSIZE)
    mem[0:n] = block[:n]
    size = regs[4]
    file_offset = regs[6]
    if ftype == F_E8 or ftype == F_E8E9:
        _e8(mem, size, file_offset, ftype == F_E8E9)
        in_place = True
    elif ftype == F_ITANIUM:
        _itanium(mem, size, file_offset)
        in_place = True
    elif ftype == F_DELTA:
        ok = _delta(mem, size, regs[0])
        in_place = False
    elif ftype == F_RGB:
        ok = _rgb(mem, size, regs[0], regs[1])
        in_place = False
    elif ftype == F_AUDIO:
        ok = _audio(mem, size, regs[0])
        in_place = False
    else:
        raise CorruptArchive("RAR3: unknown filter type")
    out_size = size & VM_MEMMASK
    if in_place or not ok or 2 * out_size > VM_MEMSIZE:
        return bytes(mem[0:out_size])
    return bytes(mem[out_size:2 * out_size])


class FilterDef:
    """Определение фильтра (программа), переживающее блоки и файлы solid-потока."""
    __slots__ = ("type",)

    def __init__(self):
        self.type = F_NONE


class FilterUse:
    """Применение фильтра к конкретному блоку вывода (стек ожидающих)."""
    __slots__ = ("type", "start", "length", "regs")

    def __init__(self, ftype, start, length, regs):
        self.type = ftype
        self.start = start
        self.length = length
        self.regs = regs


# живая память одной записи фильтра (определения или применения), байт — оценка
# сверху; записи платят кортизолом, их число ничем, кроме гормонов, не ограничено
_FILTER_COST = 128


def parse_filter(st, stack, first, code, out_pos):
    """Разобрать описание фильтра (байт флагов + код) и поставить в стек.

    st — состояние распаковщика (filters, old_lens, last_filter); out_pos —
    текущая абсолютная позиция вывода. Вернуть False для битого описания.
    """
    br = BitReader(code)
    if first & 0x80:
        num = read_vm_number(br)
        if num == 0:
            st.filters = []
            st.old_lens = []
            st.last_filter = 0
            stack.clear()
            st.creature.release(st.def_mem + st.use_mem)
            st.def_mem = 0
            st.use_mem = 0
        else:
            num -= 1
    else:
        num = st.last_filter
    if num > len(st.filters) or num > len(st.old_lens):
        return False
    st.last_filter = num
    new = num == len(st.filters)
    if new:
        st.creature.stress(1, "rar3-filter-def")
        st.creature.charge(_FILTER_COST, "rar3-filter-def")
        st.def_mem += _FILTER_COST
        st.filters.append(FilterDef())
        st.old_lens.append(0)
    fdef = st.filters[num]
    start = read_vm_number(br)
    if first & 0x40:
        start += 258
    if first & 0x20:
        length = read_vm_number(br)
        st.old_lens[num] = length
    else:
        length = st.old_lens[num] if num < len(st.old_lens) else 0
    regs = [0] * 7
    regs[4] = length
    if first & 0x10:
        mask = br.get(7)
        for i in range(7):
            if mask & (1 << i):
                regs[i] = read_vm_number(br)
    if new:
        size = read_vm_number(br)
        if size >= 0x10000 or size == 0 or (br.tell() >> 3) + size > len(code):
            return False
        prog = bytes(br.get(8) for _ in range(size))
        fdef.type = identify_program(prog)
    st.creature.charge(_FILTER_COST, "rar3-filter-use")
    st.use_mem += _FILTER_COST
    stack.append(FilterUse(fdef.type, out_pos + start, length, regs))
    return True
