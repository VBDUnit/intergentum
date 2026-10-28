# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
archivelib.codec.ppmd — контекстная модель PPMd, вариант H (Шкарин), только
декодирование.

Модель одна и та же в 7z (метод PPMD) и в RAR 3.x (блоки PPM); различаются
только арифметические декодеры и обвязка:
  * RangeDecoder7z  — классический range coder 7z (первый байт потока — ноль);
  * RangeDecoderRar — «бесперенсный» (carryless) range coder RAR 3.x.

Модель обязана совпадать с кодировщиком бит в бит, включая момент, когда
кончается память и модель перезапускается. Поэтому память устроена так же, как
в формате: куча фиксированного размера, юниты по 12 байт, свободные блоки по 38
классам размеров, склейка свободных блоков при нехватке. Куча — настоящий
bytearray с представлениями на 16 и 32 бита.

Раскладка в куче (все поля little-endian через нативные представления):
  контекст (12 байт): NumStats u16 | SummFreq u16 | Stats u32 | Suffix u32;
    при NumStats == 1 вместо SummFreq+Stats лежит единственное состояние
    (OneState) со смещения +2;
  состояние (6 байт): Symbol u8 | Freq u8 | Successor u32 (две половины u16);
  свободный узел (12 байт): Stamp u16 | NU u16 | ... (служебное при склейке).
Нулевая ссылка — «нет»; поэтому текст начинается не с нуля, а со смещения
выравнивания (1..4 байта).
"""

from ..exceptions import CorruptArchive
from ..veg import own_creature

UNIT = 12
MAX_FREQ = 124
INT_BITS = 7
PERIOD_BITS = 7
BIN_SCALE = 1 << (INT_BITS + PERIOD_BITS)
INTERVAL = 1 << INT_BITS
MAX_ORDER = 64
NUM_INDEXES = 38

_INIT_BIN_ESC = (0x3CDD, 0x1F3F, 0x59BF, 0x48F3, 0x64A1, 0x5ABC, 0x6632, 0x6051)
_EXP_ESCAPE = (25, 14, 9, 7, 5, 5, 4, 4, 4, 3, 3, 3, 2, 2, 2, 2)


def _build_unit_tables():
    """Классы размеров блоков: 1,2,3,4 | 6,8,10,12 | 15,18,21,24 | 28,32,...,128."""
    i2u = []
    u2i = []
    k = 0
    for i in range(NUM_INDEXES):
        step = 4 if i >= 12 else (i >> 2) + 1
        for _ in range(step):
            u2i.append(i)
            k += 1
        i2u.append(k)
    return tuple(i2u), tuple(u2i)


I2U, U2I = _build_unit_tables()      # U2I индексируется числом юнитов минус один


def _build_ns_tables():
    ns2bs = [0, 2] + [4] * 9 + [6] * (256 - 11)
    ns2i = [0, 1, 2]
    m, k = 3, 1
    for _ in range(3, 256):
        ns2i.append(m)
        k -= 1
        if k == 0:
            m += 1
            k = m - 2
    hb2 = [0] * 0x40 + [8] * (0x100 - 0x40)
    return tuple(ns2bs), tuple(ns2i), tuple(hb2)


NS2BS, NS2I, HB2FLAG = _build_ns_tables()

_PPMD_M32 = 0xFFFFFFFF
_RC_TOP = 1 << 24
_RC_BOT = 1 << 15


class RangeDecoder7z:
    """Range decoder метода PPMD в 7z."""

    __slots__ = ("data", "pos", "code", "range")

    def __init__(self, data):
        self.data = data
        if len(data) < 5 or data[0] != 0:
            raise CorruptArchive("PPMd: bad range coder header")
        self.code = int.from_bytes(data[1:5], "big")
        self.range = _PPMD_M32
        self.pos = 5
        if self.code == _PPMD_M32:
            raise CorruptArchive("PPMd: bad range coder header")

    def _byte(self):
        # упаковщик дописывает в конец сброс кодера, честному потоку чтение за
        # край не нужно: это обрыв данных
        p = self.pos
        self.pos = p + 1
        d = self.data
        if p >= len(d):
            raise CorruptArchive("PPMd: compressed stream truncated")
        return d[p]

    def threshold(self, total):
        r = self.range // total
        if r == 0:
            raise CorruptArchive("PPMd: range underflow")
        self.range = r
        return self.code // r

    def decode(self, start, size):
        self.code = (self.code - start * self.range) & _PPMD_M32
        r = (self.range * size) & _PPMD_M32
        c = self.code
        if r < _RC_TOP:
            c = ((c << 8) | self._byte()) & _PPMD_M32
            r = (r << 8) & _PPMD_M32
            if r < _RC_TOP:
                c = ((c << 8) | self._byte()) & _PPMD_M32
                r = (r << 8) & _PPMD_M32
        self.code = c
        self.range = r

    def decode_bit(self, size0, total):
        nb = (self.range // total) * size0
        c = self.code
        if c < nb:
            r = nb
            bit = 0
        else:
            c -= nb
            r = self.range - nb
            bit = 1
        if r < _RC_TOP:
            c = ((c << 8) | self._byte()) & _PPMD_M32
            r = (r << 8) & _PPMD_M32
            if r < _RC_TOP:
                c = ((c << 8) | self._byte()) & _PPMD_M32
                r = (r << 8) & _PPMD_M32
        self.code = c
        self.range = r
        return bit


class RangeDecoderRar:
    """Бесперенсный range decoder RAR 3.x. Байты берёт из `read_byte()`."""

    __slots__ = ("read_byte", "low", "code", "range")

    def __init__(self, read_byte):
        self.read_byte = read_byte
        self.low = 0
        self.range = _PPMD_M32
        c = 0
        for _ in range(4):
            c = (c << 8) | read_byte()
        self.code = c & _PPMD_M32

    def threshold(self, total):
        r = self.range // total
        if r == 0:
            raise CorruptArchive("PPMd: range underflow")
        self.range = r
        return ((self.code - self.low) & _PPMD_M32) // r

    def decode(self, start, size):
        low = (self.low + start * self.range) & _PPMD_M32
        r = (self.range * size) & _PPMD_M32
        c = self.code
        rb = self.read_byte
        while True:
            if (low ^ ((low + r) & _PPMD_M32)) >= _RC_TOP:
                if r >= _RC_BOT:
                    break
                r = (-low) & (_RC_BOT - 1)
            c = ((c << 8) | rb()) & _PPMD_M32
            r = (r << 8) & _PPMD_M32
            low = (low << 8) & _PPMD_M32
        self.low = low
        self.range = r
        self.code = c

    def decode_bit(self, size0, total):
        if self.threshold(total) < size0:
            self.decode(0, size0)
            return 0
        self.decode(size0, total - size0)
        return 1


class PpmdModel:
    """Модель PPMd var.H с собственной кучей фиксированного размера."""

    __slots__ = (
        "heap", "H", "W", "size", "align", "text", "units_start", "lo_unit",
        "hi_unit", "glue_count", "free", "max_order", "order_fall",
        "run_length", "init_rl", "init_esc", "prev_success", "hi_bits_flag",
        "min_ctx", "max_ctx", "found", "bin_summ", "see_summ", "see_shift",
        "see_count", "creature",
    )

    def __init__(self, mem_size, max_order, creature=None):
        if max_order < 2 or max_order > MAX_ORDER:
            raise CorruptArchive("PPMd: model order out of range")
        if mem_size < (1 << 11):
            raise CorruptArchive("PPMd: model memory too small")
        self.creature = creature
        self.size = mem_size
        self.align = 4 - (mem_size & 3)
        total = self.align + mem_size + UNIT * 2
        total += (-total) & 3
        creature = own_creature(creature)
        creature.stress(1, "ppmd-model")
        creature.charge(total, "ppmd-model-memory")
        self.heap = bytearray(total)
        self.H = memoryview(self.heap).cast("H")
        self.W = memoryview(self.heap).cast("I")
        self.max_order = max_order
        # SEE: 25 x 16 контекстов + отдельный «пустой» на индексе 400
        self.see_summ = [0] * 401
        self.see_shift = [0] * 401
        self.see_count = [0] * 401
        self.see_shift[400] = PERIOD_BITS
        self.see_summ[400] = 0
        self.see_count[400] = 64
        self.bin_summ = [[0] * 64 for _ in range(128)]
        self.free = [[] for _ in range(NUM_INDEXES)]
        self._restart()

    def release(self):
        """Отпустить память модели в организме (куча уходит вместе с объектом)."""
        if self.creature is not None:
            self.creature.release(len(self.heap))
            self.creature = None

    # ---------------- поля в куче ----------------

    def _succ(self, s):
        H = self.H
        i = s >> 1
        return H[i + 1] | (H[i + 2] << 16)

    def _set_succ(self, s, v):
        H = self.H
        i = s >> 1
        H[i + 1] = v & 0xFFFF
        H[i + 2] = (v >> 16) & 0xFFFF

    # ---------------- распределитель ----------------

    def _restart(self):
        for fl in self.free:
            fl.clear()
        self.text = self.align
        self.hi_unit = self.text + self.size
        self.lo_unit = self.units_start = (
            self.hi_unit - self.size // 8 // UNIT * 7 * UNIT)
        self.glue_count = 0
        self.order_fall = self.max_order
        self.run_length = self.init_rl = -(self.max_order if self.max_order < 12 else 12) - 1
        self.prev_success = 0
        self.init_esc = 0
        self.hi_bits_flag = 0

        heap, H, W = self.heap, self.H, self.W
        self.hi_unit -= UNIT
        c = self.hi_unit
        self.min_ctx = self.max_ctx = c
        W[(c >> 2) + 2] = 0              # Suffix
        H[c >> 1] = 256                  # NumStats
        H[(c >> 1) + 1] = 257            # SummFreq
        st = self.lo_unit
        self.found = st
        self.lo_unit += (256 // 2) * UNIT
        W[(c >> 2) + 1] = st             # Stats
        for i in range(256):
            s = st + i * 6
            heap[s] = i
            heap[s + 1] = 1
            H[(s >> 1) + 1] = 0
            H[(s >> 1) + 2] = 0

        for i in range(128):
            row = self.bin_summ[i]
            for k in range(8):
                val = BIN_SCALE - _INIT_BIN_ESC[k] // (i + 2)
                for m in range(0, 64, 8):
                    row[k + m] = val
        for i in range(25):
            for k in range(16):
                j = i * 16 + k
                self.see_shift[j] = PERIOD_BITS - 4
                self.see_summ[j] = ((5 * i + 10) << (PERIOD_BITS - 4)) & 0xFFFF
                self.see_count[j] = 4

    def _insert_node(self, node, indx):
        self.free[indx].append(node)

    def _split_block(self, ptr, old_i, new_i):
        nu = I2U[old_i] - I2U[new_i]
        ptr += I2U[new_i] * UNIT
        i = U2I[nu - 1]
        if I2U[i] != nu:
            i -= 1
            k = I2U[i]
            self._insert_node(ptr + k * UNIT, nu - k - 1)
        self._insert_node(ptr, i)

    def _glue(self):
        """Склейка соседних свободных блоков в крупные (порядок обхода важен)."""
        H = self.H
        free = self.free
        self.glue_count = 255
        order = []
        for i in range(NUM_INDEXES):
            nu = I2U[i]
            fl = free[i]
            for node in reversed(fl):
                order.append(node)
                H[node >> 1] = 0             # Stamp
                H[(node >> 1) + 1] = nu      # NU
            fl.clear()
        self.creature.stress(1, "ppmd-glue")
        self.creature.stress(len(order) >> 6, "ppmd-glue")
        head = self.align + self.size
        H[head >> 1] = 1
        if self.lo_unit != self.hi_unit:
            H[self.lo_unit >> 1] = 1
        order.reverse()                       # обход идёт от последнего к первому
        removed = set()
        for n in order:
            if n in removed:
                continue
            nu = H[(n >> 1) + 1]
            while True:
                n2 = n + nu * UNIT
                nu += H[(n2 >> 1) + 1]
                if H[n2 >> 1] != 0 or nu >= 0x10000:
                    break
                removed.add(n2)
                H[(n >> 1) + 1] = nu
        for n in order:
            if n in removed:
                continue
            nu = H[(n >> 1) + 1]
            node = n
            while nu > 128:
                self._insert_node(node, NUM_INDEXES - 1)
                nu -= 128
                node += 128 * UNIT
            i = U2I[nu - 1]
            if I2U[i] != nu:
                i -= 1
                k = I2U[i]
                self._insert_node(node + k * UNIT, nu - k - 1)
            self._insert_node(node, i)

    def _alloc_units_rare(self, indx):
        if self.glue_count == 0:
            self._glue()
            if self.free[indx]:
                return self.free[indx].pop()
        i = indx
        while True:
            i += 1
            if i == NUM_INDEXES:
                num_bytes = I2U[indx] * UNIT
                self.glue_count -= 1
                if self.units_start - self.text > num_bytes:
                    self.units_start -= num_bytes
                    return self.units_start
                return 0
            if self.free[i]:
                break
        ptr = self.free[i].pop()
        self._split_block(ptr, i, indx)
        return ptr

    def _alloc_units(self, indx):
        fl = self.free[indx]
        if fl:
            return fl.pop()
        num_bytes = I2U[indx] * UNIT
        if num_bytes <= self.hi_unit - self.lo_unit:
            p = self.lo_unit
            self.lo_unit += num_bytes
            return p
        return self._alloc_units_rare(indx)

    def _alloc_context(self):
        if self.hi_unit != self.lo_unit:
            self.hi_unit -= UNIT
            return self.hi_unit
        fl = self.free[0]
        if fl:
            return fl.pop()
        return self._alloc_units_rare(0)

    def _shrink_units(self, old_ptr, old_nu, new_nu):
        i0 = U2I[old_nu - 1]
        i1 = U2I[new_nu - 1]
        if i0 == i1:
            return old_ptr
        if self.free[i1]:
            ptr = self.free[i1].pop()
            n = new_nu * UNIT
            self.heap[ptr:ptr + n] = self.heap[old_ptr:old_ptr + n]
            self._insert_node(old_ptr, i0)
            return ptr
        self._split_block(old_ptr, i0, i1)
        return old_ptr

    # ---------------- обновление модели ----------------

    def _swap_states(self, a, b):
        heap = self.heap
        heap[a:a + 6], heap[b:b + 6] = heap[b:b + 6], heap[a:a + 6]

    def _rescale(self):
        heap, H, W = self.heap, self.H, self.W
        mc = self.min_ctx
        stats = W[(mc >> 2) + 1]
        s = self.found
        # найденное состояние — в начало списка
        if s != stats:
            tmp = bytes(heap[s:s + 6])
            heap[stats + 6:s + 6] = heap[stats:s]
            heap[stats:stats + 6] = tmp
            s = stats
        ns = H[mc >> 1]
        esc = H[(mc >> 1) + 1] - heap[s + 1]
        adder = 1 if self.order_fall != 0 else 0
        f = (heap[s + 1] + 4 + adder) >> 1
        heap[s + 1] = f & 0xFF
        sum_freq = f
        for k in range(1, ns):
            s = stats + k * 6
            fr = heap[s + 1]
            esc -= fr
            fr = (fr + adder) >> 1
            heap[s + 1] = fr
            sum_freq += fr
            if fr > heap[s - 5]:
                # вставка внутрь упорядоченного по убыванию частот префикса
                tmp = bytes(heap[s:s + 6])
                s1 = s
                while s1 != stats and fr > heap[s1 - 5]:
                    s1 -= 6
                heap[s1 + 6:s + 6] = heap[s1:s]
                heap[s1:s1 + 6] = tmp
        s = stats + (ns - 1) * 6
        if heap[s + 1] == 0:
            i = 0
            while True:
                i += 1
                s -= 6
                if heap[s + 1] != 0:
                    break
            esc += i
            num_stats = ns
            ns -= i
            H[mc >> 1] = ns
            if ns == 1:
                sym = heap[stats]
                fr = heap[stats + 1]
                succ = self._succ(stats)
                while True:
                    fr -= fr >> 1
                    esc >>= 1
                    if esc <= 1:
                        break
                self._insert_node(stats, U2I[((num_stats + 1) >> 1) - 1])
                one = mc + 2
                heap[one] = sym
                heap[one + 1] = fr
                self._set_succ(one, succ)
                self.found = one
                return
            n0 = (num_stats + 1) >> 1
            n1 = (ns + 1) >> 1
            if n0 != n1:
                W[(mc >> 2) + 1] = self._shrink_units(stats, n0, n1)
        H[(mc >> 1) + 1] = (sum_freq + esc - (esc >> 1)) & 0xFFFF
        self.found = W[(mc >> 2) + 1]

    def _find_state(self, c, sym):
        """Состояние символа sym в многосимвольном контексте c."""
        heap = self.heap
        s = self.W[(c >> 2) + 1]
        for _ in range(self.H[c >> 1]):
            if heap[s] == sym:
                return s
            s += 6
        raise CorruptArchive("PPMd: model inconsistency")

    def _create_successors(self, skip):
        heap, H, W = self.heap, self.H, self.W
        c = self.min_ctx
        fs = self.found
        fsym = heap[fs]
        up_branch = self._succ(fs)
        ps = []
        if not skip:
            ps.append(fs)
        while W[(c >> 2) + 2]:
            c = W[(c >> 2) + 2]
            if H[c >> 1] != 1:
                s = self._find_state(c, fsym)
            else:
                s = c + 2
            succ = self._succ(s)
            if succ != up_branch:
                c = succ
                if not ps:
                    return c
                break
            ps.append(s)
            if len(ps) > MAX_ORDER:
                raise CorruptArchive("PPMd: context chain too deep")
        up_sym = heap[up_branch]
        up_succ = up_branch + 1
        if H[c >> 1] == 1:
            up_freq = heap[c + 3]
        else:
            s = self._find_state(c, up_sym)
            cf = heap[s + 1] - 1
            s0 = H[(c >> 1) + 1] - H[c >> 1] - cf
            if 2 * cf <= s0:
                up_freq = 1 + (1 if 5 * cf > s0 else 0)
            else:
                up_freq = 1 + (2 * cf + 3 * s0 - 1) // (2 * s0)
        up_freq &= 0xFF
        while ps:
            c1 = self._alloc_context()
            if not c1:
                return 0
            H[c1 >> 1] = 1
            one = c1 + 2
            heap[one] = up_sym
            heap[one + 1] = up_freq
            self._set_succ(one, up_succ)
            W[(c1 >> 2) + 2] = c
            self._set_succ(ps.pop(), c1)
            c = c1
        return c

    def _update_model(self):
        heap, H, W = self.heap, self.H, self.W
        fs = self.found
        fsym = heap[fs]
        ffreq = heap[fs + 1]
        f_succ = self._succ(fs)
        mc = self.min_ctx

        if ffreq < MAX_FREQ // 4 and W[(mc >> 2) + 2]:
            c = W[(mc >> 2) + 2]
            if H[c >> 1] == 1:
                s = c + 2
                if heap[s + 1] < 32:
                    heap[s + 1] += 1
            else:
                s = W[(c >> 2) + 1]
                if heap[s] != fsym:
                    s = self._find_state(c, fsym)
                    if heap[s + 1] >= heap[s - 5]:
                        self._swap_states(s, s - 6)
                        s -= 6
                if heap[s + 1] < MAX_FREQ - 9:
                    heap[s + 1] += 2
                    H[(c >> 1) + 1] = (H[(c >> 1) + 1] + 2) & 0xFFFF

        if self.order_fall == 0:
            c = self._create_successors(True)
            self.min_ctx = self.max_ctx = c
            if not c:
                self._restart()
                return
            self._set_succ(self.found, c)
            return

        heap[self.text] = fsym
        self.text += 1
        successor = self.text
        if self.text >= self.units_start:
            self._restart()
            return

        if f_succ:
            if f_succ <= successor:
                cs = self._create_successors(False)
                if not cs:
                    self._restart()
                    return
                f_succ = cs
            self.order_fall -= 1
            if self.order_fall == 0:
                successor = f_succ
                if self.max_ctx != self.min_ctx:
                    self.text -= 1
        else:
            self._set_succ(fs, successor)
            f_succ = self.min_ctx

        mc = self.min_ctx
        ns = H[mc >> 1]
        ffreq = heap[fs + 1]
        s0 = H[(mc >> 1) + 1] - ns - (ffreq - 1)

        c = self.max_ctx
        while c != mc:
            ns1 = H[c >> 1]
            if ns1 != 1:
                if (ns1 & 1) == 0:
                    old_nu = ns1 >> 1
                    i = U2I[old_nu - 1]
                    if i != U2I[old_nu]:
                        ptr = self._alloc_units(i + 1)
                        if not ptr:
                            self._restart()
                            return
                        old = W[(c >> 2) + 1]
                        n = old_nu * UNIT
                        heap[ptr:ptr + n] = heap[old:old + n]
                        self._insert_node(old, i)
                        W[(c >> 2) + 1] = ptr
                sf = H[(c >> 1) + 1]
                sf += (1 if 2 * ns1 < ns else 0) + 2 * (
                    1 if (4 * ns1 <= ns and sf <= 8 * ns1) else 0)
                H[(c >> 1) + 1] = sf & 0xFFFF
            else:
                s = self._alloc_units(0)
                if not s:
                    self._restart()
                    return
                one = c + 2
                heap[s:s + 6] = heap[one:one + 6]
                W[(c >> 2) + 1] = s
                fr = heap[s + 1]
                if fr < MAX_FREQ // 4 - 1:
                    fr <<= 1
                else:
                    fr = MAX_FREQ - 4
                heap[s + 1] = fr
                H[(c >> 1) + 1] = (fr + self.init_esc + (1 if ns > 3 else 0)) & 0xFFFF
            summ = H[(c >> 1) + 1]
            cf = 2 * ffreq * (summ + 6)
            sf = s0 + summ
            if cf < 6 * sf:
                cf = 1 + (1 if cf > sf else 0) + (1 if cf >= 4 * sf else 0)
                summ += 3
            else:
                cf = 4 + (1 if cf >= 9 * sf else 0) + (1 if cf >= 12 * sf else 0) + (
                    1 if cf >= 15 * sf else 0)
                summ += cf
            H[(c >> 1) + 1] = summ & 0xFFFF
            s = W[(c >> 2) + 1] + ns1 * 6
            self._set_succ(s, successor)
            heap[s] = fsym
            heap[s + 1] = cf
            H[c >> 1] = ns1 + 1
            c = W[(c >> 2) + 2]
        self.max_ctx = self.min_ctx = f_succ

    def _next_context(self):
        c = self._succ(self.found)
        if self.order_fall == 0 and c > self.text:
            self.min_ctx = self.max_ctx = c
        else:
            self._update_model()

    # ---------------- декодирование символа ----------------

    def decode_symbol(self, rc):
        """Следующий символ (0..255); -1 — штатный конец потока, -2 — битые данные."""
        heap, H, W = self.heap, self.H, self.W
        mc = self.min_ctx
        ns = H[mc >> 1]
        if ns != 1:
            s = W[(mc >> 2) + 1]
            summ = H[(mc >> 1) + 1]
            count = rc.threshold(summ)
            hi = heap[s + 1]
            if count < hi:
                rc.decode(0, hi)
                self.found = s
                sym = heap[s]
                # обновление для первого символа контекста
                self.prev_success = 1 if 2 * hi > summ else 0
                self.run_length += self.prev_success
                H[(mc >> 1) + 1] = (summ + 4) & 0xFFFF
                hi += 4
                heap[s + 1] = hi & 0xFF
                if hi > MAX_FREQ:
                    self._rescale()
                self._next_context()
                return sym
            self.prev_success = 0
            for _ in range(ns - 1):
                s += 6
                fr = heap[s + 1]
                hi += fr
                if hi > count:
                    rc.decode(hi - fr, fr)
                    self.found = s
                    sym = heap[s]
                    fr += 4
                    heap[s + 1] = fr & 0xFF
                    H[(mc >> 1) + 1] = (H[(mc >> 1) + 1] + 4) & 0xFFFF
                    if fr > heap[s - 5]:
                        self._swap_states(s, s - 6)
                        s -= 6
                        self.found = s
                        if fr > MAX_FREQ:
                            self._rescale()
                    self._next_context()
                    return sym
            if count >= summ:
                return -2
            self.hi_bits_flag = HB2FLAG[heap[self.found]]
            rc.decode(hi, summ - hi)
            mask = bytearray(b"\xff" * 256)
            st = W[(mc >> 2) + 1]
            for k in range(ns):
                mask[heap[st + k * 6]] = 0
        else:
            one = mc + 2
            sfx = W[(mc >> 2) + 2]
            hbf = HB2FLAG[heap[self.found]]
            self.hi_bits_flag = hbf
            row = self.bin_summ[heap[one + 1] - 1]
            idx = (self.prev_success + NS2BS[H[sfx >> 1] - 1] + hbf
                   + 2 * HB2FLAG[heap[one]] + ((self.run_length >> 26) & 0x20))
            prob = row[idx]
            if rc.decode_bit(prob, BIN_SCALE) == 0:
                row[idx] = (prob + INTERVAL - ((prob + 32) >> 7)) & 0xFFFF
                self.found = one
                sym = heap[one]
                fr = heap[one + 1]
                if fr < 128:
                    heap[one + 1] = fr + 1
                self.prev_success = 1
                self.run_length += 1
                self._next_context()
                return sym
            prob = (prob - ((prob + 32) >> 7)) & 0xFFFF
            row[idx] = prob
            self.init_esc = _EXP_ESCAPE[prob >> 10]
            mask = bytearray(b"\xff" * 256)
            mask[heap[one]] = 0
            self.prev_success = 0

        while True:
            num_masked = H[mc >> 1]
            while True:
                self.order_fall += 1
                sfx = W[(mc >> 2) + 2]
                if not sfx:
                    return -1
                mc = sfx
                if H[mc >> 1] != num_masked:
                    break
            self.min_ctx = mc
            ns = H[mc >> 1]
            s = W[(mc >> 2) + 1]
            hi = 0
            ps = []
            want = ns - num_masked
            for _ in range(ns):
                if mask[heap[s]]:
                    hi += heap[s + 1]
                    ps.append(s)
                    if len(ps) == want:
                        break
                s += 6
            # оценка вероятности ухода (SEE)
            if ns != 256:
                non_masked = ns - num_masked
                sfx = W[(mc >> 2) + 2]
                j = NS2I[non_masked - 1] * 16
                j += 1 if non_masked < ((H[sfx >> 1] - ns) & _PPMD_M32) else 0
                j += 2 if H[(mc >> 1) + 1] < 11 * ns else 0
                j += 4 if num_masked > non_masked else 0
                j += self.hi_bits_flag
                ssum = self.see_summ[j]
                r = ssum >> self.see_shift[j]
                self.see_summ[j] = (ssum - r) & 0xFFFF
                esc = r + (1 if r == 0 else 0)
            else:
                j = 400
                esc = 1
            freq_sum = esc + hi
            count = rc.threshold(freq_sum)
            if count < hi:
                acc = 0
                for s in ps:
                    acc += heap[s + 1]
                    if acc > count:
                        break
                fr = heap[s + 1]
                rc.decode(acc - fr, fr)
                # обновление SEE после удачи
                sh = self.see_shift[j]
                if sh < PERIOD_BITS:
                    cnt = self.see_count[j] - 1
                    if cnt == 0:
                        self.see_summ[j] = (self.see_summ[j] << 1) & 0xFFFF
                        self.see_count[j] = (3 << sh) & 0xFF
                        self.see_shift[j] = sh + 1
                    else:
                        self.see_count[j] = cnt
                self.found = s
                sym = heap[s]
                fr += 4
                heap[s + 1] = fr & 0xFF
                H[(mc >> 1) + 1] = (H[(mc >> 1) + 1] + 4) & 0xFFFF
                if fr > MAX_FREQ:
                    self._rescale()
                self.run_length = self.init_rl
                self._update_model()
                return sym
            if count >= freq_sum:
                return -2
            rc.decode(hi, freq_sum - hi)
            self.see_summ[j] = (self.see_summ[j] + freq_sum) & 0xFFFF
            for s in ps:
                mask[heap[s]] = 0


def ppmd7z_decompress(data, props, out_size, creature=None):
    """Распаковать поток метода PPMD из 7z. props: порядок (1 байт) + память (u32 LE)."""
    if len(props) < 5:
        raise CorruptArchive("PPMd: properties too short")
    order = props[0]
    mem = int.from_bytes(bytes(props[1:5]), "little")
    creature = own_creature(creature)
    creature.stress(1, "ppmd7z")
    creature.charge(out_size, "ppmd7z-out")
    model = PpmdModel(mem, order, creature)
    try:
        rc = RangeDecoder7z(bytes(data))
        out = bytearray()
        append = out.append
        decode = model.decode_symbol
        batch = 4096
        done = 0
        while done < out_size:
            creature.stress(1, "ppmd7z-batch")
            creature.stress(batch >> 4, "ppmd7z-batch")
            n = min(batch, out_size - done)
            for _ in range(n):
                sym = decode(rc)
                if sym < 0:
                    raise CorruptArchive("PPMd: stream ended before declared size")
                append(sym)
            done += n
        return bytes(out)
    finally:
        model.release()
        creature.release(out_size)
