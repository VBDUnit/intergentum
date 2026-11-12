# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""image.jpeg — декодер JPEG (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §22.5).

Алгоритмы — порт из microimg (2D-либа Дмитрия, `imgcodec/_jpeg.py`; его код, перенос разрешён), под
вегетативку micro3d и модель `image.model.Image`: baseline и progressive, 8 бит, Хаффман, 1 или 3
компоненты (серый, YCbCr, RGB по Adobe), любое прореживание цвета, рестарт-маркеры. Отличие от
исходника: и baseline, и progressive сводятся к ОДНОМУ буферу коэффициентов и одному проходу
обратного DCT и сборки (без двух копий сборки); цветоразностные плоскости при прореживании 2×
растягиваются треугольным фильтром (веса 3/4 и 1/4 — сглаженное растяжение), иначе — повтором.
Арифметическое кодирование, lossless, иерархический, 12 бит, CMYK/YCCK — `UnsupportedError`.
Масштабированный декод (1/2, 1/4, 1/8) не нужен: уменьшение текстур — мипы (`image.mip`).
"""
import array as _array
import math as _math
import re as _re

from ..core.errors import MalformedError, UnsupportedError
from .model import Image

_RST0, _RST7 = 0xD0, 0xD7
_SOI, _EOI, _TEM = 0xD8, 0xD9, 0x01
_SOS, _DQT, _DHT, _DRI, _APP14 = 0xDA, 0xDB, 0xC4, 0xDD, 0xEE
#: кадры: маркер → (вид, семейство)
_SOF = {0xC0: "baseline", 0xC1: "extended", 0xC2: "progressive", 0xC3: "lossless",
        0xC5: "differential", 0xC6: "differential", 0xC7: "differential",
        0xC9: "arithmetic", 0xCA: "arithmetic", 0xCB: "arithmetic", 0xCD: "arithmetic",
        0xCE: "arithmetic", 0xCF: "arithmetic"}

#: k-й коэффициент зигзага → индекс в естественном порядке 8×8
_ZIGZAG = (0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34,
           27, 20, 13, 6, 7, 14, 21, 28, 35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44,
           51, 58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63)
#: обратный DCT 8×8: M[x][u] = c(u)/2 · cos((2x + 1)uπ/16) (разделимый, строки затем столбцы)
_IDCT = tuple(tuple(0.5 * ((1.0 / _math.sqrt(2.0)) if u == 0 else 1.0)
                    * _math.cos((2 * x + 1) * u * _math.pi / 16.0) for u in range(8))
              for x in range(8))
#: YCbCr → RGB (JFIF, полный диапазон), таблицы по значению цветоразности
_CRR = tuple(int(_math.floor(1.402 * (i - 128) + 0.5)) for i in range(256))
_CBB = tuple(int(_math.floor(1.772 * (i - 128) + 0.5)) for i in range(256))
_CBG = tuple(int(_math.floor(-0.344136 * (i - 128) * 65536 + 0.5)) for i in range(256))
_CRG = tuple(int(_math.floor(-0.714136 * (i - 128) * 65536 + 0.5)) for i in range(256))
#: зажим в байт: индекс = значение + 256
_CLAMP = bytes(0 if v < 0 else (255 if v > 255 else v) for v in range(-256, 768))
_MASK = tuple((1 << i) - 1 for i in range(33))
_I32 = (-2147483648, 2147483647)


def sniff_jpeg(data):
    return len(data) >= 2 and data[0] == 0xFF and data[1] == _SOI


# ─────────────────────────────────────────────────────────────────────────────
# энтропийный слой
# ─────────────────────────────────────────────────────────────────────────────

class _Bits:
    """Чтение битов старшим вперёд из очищенных от вставок байтов; за концом — единицы (так
    принято в JPEG), чуть короткий хвост не роняет."""
    __slots__ = ("data", "pos", "n", "bits", "nbits")

    def __init__(self, data):
        self.data = data; self.pos = 0; self.n = len(data); self.bits = 0; self.nbits = 0

    def _fill(self):
        while self.nbits <= 24 and self.pos < self.n:
            self.bits = (self.bits << 8) | self.data[self.pos]
            self.pos += 1
            self.nbits += 8

    def receive(self, count):
        if count == 0:
            return 0
        if self.nbits < count:
            self._fill()
            if self.nbits < count:
                pad = count - self.nbits
                v = (self.bits << pad) | _MASK[pad]
                self.bits = 0; self.nbits = 0
                return v & _MASK[count]
        self.nbits -= count
        v = (self.bits >> self.nbits) & _MASK[count]
        self.bits &= _MASK[self.nbits]
        return v

    def huff(self, t):
        if self.nbits < 16:
            self._fill()
        if self.nbits >= 8:
            look = (self.bits >> (self.nbits - 8)) & 0xFF
        else:
            look = (self.bits << (8 - self.nbits)) & 0xFF
        ln = t.fast_len[look]
        if ln and ln <= self.nbits:
            self.nbits -= ln
            self.bits &= _MASK[self.nbits]
            return t.fast_sym[look]
        code = 0
        for length in range(1, 17):
            code = (code << 1) | self.receive(1)
            mx = t.maxcode[length]
            if mx >= 0 and code <= mx:
                return t.huffval[t.valptr[length] + code - t.mincode[length]]
        raise MalformedError("JPEG: invalid Huffman code")


class _Huff:
    """Каноническая таблица Хаффмана + быстрый поиск по 8 битам."""
    __slots__ = ("huffval", "mincode", "maxcode", "valptr", "fast_sym", "fast_len")

    def __init__(self, counts, huffval):
        total = sum(counts)
        if total != len(huffval) or total > 256:
            raise MalformedError("JPEG: the Huffman table does not add up")
        acc = 0
        for length in range(1, 17):                   # префиксный код не переполнен
            acc = (acc << 1) + counts[length - 1]
            if acc > (1 << length):
                raise MalformedError("JPEG: the Huffman table overflows")
        sizes = [length for length in range(1, 17) for _ in range(counts[length - 1])]
        codes = []
        code = 0
        si = sizes[0] if sizes else 0
        p = 0
        while p < len(sizes):
            while p < len(sizes) and sizes[p] == si:
                codes.append(code); code += 1; p += 1
            code <<= 1
            si += 1
        self.huffval = huffval
        self.mincode = [0] * 17; self.maxcode = [-1] * 17; self.valptr = [0] * 17
        p = 0
        for length in range(1, 17):
            if counts[length - 1]:
                self.valptr[length] = p
                self.mincode[length] = codes[p]
                p += counts[length - 1]
                self.maxcode[length] = codes[p - 1]
        self.fast_sym = [0] * 256; self.fast_len = [0] * 256
        p = 0
        for length in range(1, 9):
            for _ in range(counts[length - 1]):
                left = codes[p] << (8 - length)
                for f in range(1 << (8 - length)):
                    self.fast_sym[left + f] = huffval[p]
                    self.fast_len[left + f] = length
                p += 1


def _extend(v, s):
    return v if v >= (1 << (s - 1)) else v - (1 << s) + 1


def _w32(v):
    """Коэффициент в пределах int32 (array 'i'): на испорченных данных — зажим, не падение."""
    return _I32[0] if v < _I32[0] else (_I32[1] if v > _I32[1] else v)


# ─────────────────────────────────────────────────────────────────────────────
# сегменты
# ─────────────────────────────────────────────────────────────────────────────

def _segments(data, h):
    """(маркер, начало данных, длина, конец) сегментов от SOI; после SOS вызывающий сам ищет
    конец энтропийных данных и продолжает с него (`_segments_from`)."""
    return _segments_from(data, 2, h)


def _segments_from(data, i, h):
    n = len(data)
    while i < n:
        h.stress()
        if data[i] != 0xFF:
            raise MalformedError("JPEG: expected a marker at byte %d" % i)
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            raise MalformedError("JPEG: truncated marker")
        marker = data[i]
        i += 1
        if marker == _TEM or _RST0 <= marker <= _RST7:
            continue
        if marker == _EOI:
            return
        if marker == 0x00:
            raise MalformedError("JPEG: FF00 outside entropy data")
        if i + 2 > n:
            raise MalformedError("JPEG: truncated segment length")
        seg = (data[i] << 8) | data[i + 1]
        if seg < 2 or i + seg > n:
            raise MalformedError("JPEG: segment length outside the file")
        yield marker, i + 2, seg - 2, i + seg
        i += seg


def _parse_sof(data, start, length, marker):
    if length < 6:
        raise MalformedError("JPEG: SOF too short")
    prec = data[start]
    height = (data[start + 1] << 8) | data[start + 2]
    width = (data[start + 3] << 8) | data[start + 4]
    nc = data[start + 5]
    if nc == 0 or length < 6 + 3 * nc:
        raise MalformedError("JPEG: SOF component list truncated")
    comps = []
    for k in range(nc):
        o = start + 6 + 3 * k
        hs = data[o + 1] >> 4; vs = data[o + 1] & 15
        if not (1 <= hs <= 4 and 1 <= vs <= 4):
            raise MalformedError("JPEG: invalid subsampling %d×%d" % (hs, vs))
        comps.append((data[o], hs, vs, data[o + 2]))
    return {"kind": _SOF[marker], "precision": prec, "width": width, "height": height,
            "comps": comps}


def _parse_dqt(data, start, length, qt):
    o = start; end = start + length
    while o < end:
        pq = data[o] >> 4; tq = data[o] & 15
        o += 1
        if tq > 3 or pq > 1:
            raise MalformedError("JPEG: bad quantization table")
        need = 64 if pq == 0 else 128
        if o + need > end:
            raise MalformedError("JPEG: quantization table past the segment")
        t = [0] * 64
        for k in range(64):
            t[_ZIGZAG[k]] = data[o + k] if pq == 0 else (data[o + 2 * k] << 8) | data[o + 2 * k + 1]
        qt[tq] = t
        o += need


def _parse_dht(data, start, length, dc, ac):
    o = start; end = start + length
    while o < end:
        tc = data[o] >> 4; th = data[o] & 15
        o += 1
        if tc > 1 or th > 3 or o + 16 > end:
            raise MalformedError("JPEG: bad Huffman table")
        counts = list(data[o:o + 16])
        o += 16
        total = sum(counts)
        if o + total > end:
            raise MalformedError("JPEG: Huffman table past the segment")
        (dc if tc == 0 else ac)[th] = _Huff(counts, list(data[o:o + total]))
        o += total


def _parse_sos(data, start, length):
    if length < 1:
        raise MalformedError("JPEG: scan header too short")
    ns = data[start]
    if not 1 <= ns <= 4 or length < 1 + 2 * ns + 3:
        raise MalformedError("JPEG: scan header is corrupt")
    comps = []
    o = start + 1
    for _ in range(ns):
        comps.append((data[o], data[o + 1] >> 4, data[o + 1] & 15))
        o += 2
    ss = data[o]; se = data[o + 1]; ah = data[o + 2] >> 4; al = data[o + 2] & 15
    if ss > 63 or se > 63 or ss > se:
        raise MalformedError("JPEG: bad spectral selection of the scan")
    return comps, ss, se, ah, al


def _entropy(data, pos, h):
    """Энтропийные данные скана от `pos` → (интервалы между RST без вставок FF00, конец)."""
    n = len(data)
    end = n
    p = pos
    while True:
        ff = data.find(b"\xff", p)
        if ff == -1 or ff + 1 >= n:
            end = n
            break
        b = data[ff + 1]
        if b == 0x00 or _RST0 <= b <= _RST7:
            p = ff + 2
            continue
        if b == 0xFF:
            p = ff + 1
            continue
        end = ff
        break
    parts = _re.split(rb"\xff[\xd0-\xd7]", bytes(data[pos:end]))
    h.stress()
    h.stress_amount(len(parts) / 8.0)                 # флуд RST-маркеров гаснет здесь
    h.charge(len(parts) * 64)
    return [p.replace(b"\xff\x00", b"\xff") for p in parts], end


# ─────────────────────────────────────────────────────────────────────────────
# сканы → коэффициенты (зигзаг-порядок, блок = 64 подряд)
# ─────────────────────────────────────────────────────────────────────────────

class _Frame:
    """Геометрия кадра: MCU, блоки компонент, буферы коэффициентов."""
    __slots__ = ("W", "H", "comps", "hmax", "vmax", "mcu_w", "mcu_h", "bw", "bh", "cw", "ch",
                 "coef")

    def __init__(self, sof, h):
        self.W = sof["width"]; self.H = sof["height"]
        self.comps = sof["comps"]
        self.hmax = max(c[1] for c in self.comps); self.vmax = max(c[2] for c in self.comps)
        self.mcu_w = (self.W + 8 * self.hmax - 1) // (8 * self.hmax)
        self.mcu_h = (self.H + 8 * self.vmax - 1) // (8 * self.vmax)
        self.bw = [self.mcu_w * c[1] for c in self.comps]      # блоков по x с дополнением MCU
        self.bh = [self.mcu_h * c[2] for c in self.comps]
        self.cw = [(self.W * c[1] + 8 * self.hmax - 1) // (8 * self.hmax) for c in self.comps]
        self.ch = [(self.H * c[2] + 8 * self.vmax - 1) // (8 * self.vmax) for c in self.comps]
        self.coef = [h.alloc_array("i", self.bw[i] * self.bh[i] * 64, 0)
                     for i in range(len(self.comps))]


def _decode_scan(fr, intervals, scomps, ss, se, ah, al, ri, dc, ac, sequential, h):
    """Один скан. `sequential` — baseline: DC и AC блока подряд в одном скане."""
    inter = len(scomps) > 1
    for ci, td, ta in scomps:
        if (ss == 0 and td not in dc) or ((ss > 0 or sequential) and ta not in ac):
            raise MalformedError("JPEG: the scan refers to a missing Huffman table")
    units = fr.mcu_w * fr.mcu_h if inter else fr.cw[scomps[0][0]] * fr.ch[scomps[0][0]]
    h.stress()
    h.stress_amount(units * (sum(fr.comps[ci][1] * fr.comps[ci][2] for ci, _d, _a in scomps)
                             if inter else 1) / 4.0)
    if not intervals:
        return
    step = ri if ri > 0 else units
    k_int = 0
    br = _Bits(intervals[0])
    pred = [0] * len(fr.comps)
    eob = [0]

    def block(ci, td, ta, off):
        cf = fr.coef[ci]
        if sequential:
            t = br.huff(dc[td])
            if t > 15:
                raise MalformedError("JPEG: DC category out of range")
            pred[ci] = _w32(pred[ci] + (_extend(br.receive(t), t) if t else 0))
            cf[off] = pred[ci]
            k = 1
            at = ac[ta]
            while k < 64:
                rs = br.huff(at)
                r = rs >> 4; s = rs & 15
                if s == 0:
                    if r != 15:
                        break
                    k += 16
                    continue
                k += r
                if k > 63:
                    break
                cf[off + k] = _w32(_extend(br.receive(s), s))
                k += 1
            return
        if ss == 0:
            if ah == 0:
                t = br.huff(dc[td])
                if t > 15:
                    raise MalformedError("JPEG: DC category out of range")
                pred[ci] = _w32(pred[ci] + (_extend(br.receive(t), t) if t else 0))
                cf[off] = _w32(pred[ci] << al)
            elif br.receive(1):
                cf[off] |= (1 << al)
            return
        if ah == 0:
            eob[0] = _ac_first(br, cf, off, ss, se, al, ac[ta], eob[0])
        else:
            eob[0] = _ac_refine(br, cf, off, ss, se, al, ac[ta], eob[0])

    for unit in range(units):
        if ri > 0 and unit > 0 and unit % step == 0:
            k_int += 1
            if k_int >= len(intervals):
                raise MalformedError("JPEG: restart interval is short")
            br = _Bits(intervals[k_int])
            pred = [0] * len(fr.comps)
            eob[0] = 0
        if inter:
            mx = unit % fr.mcu_w; my = unit // fr.mcu_w
            for ci, td, ta in scomps:
                _cid, hc, vc, _q = fr.comps[ci]
                pw = fr.bw[ci]
                for by in range(vc):
                    for bx in range(hc):
                        block(ci, td, ta, ((my * vc + by) * pw + mx * hc + bx) * 64)
        else:
            ci, td, ta = scomps[0]
            bw = fr.cw[ci]
            block(ci, td, ta, ((unit // bw) * fr.bw[ci] + unit % bw) * 64)


def _ac_first(br, cf, off, ss, se, al, at, eob):
    if eob > 0:
        return eob - 1
    k = ss
    while k <= se:
        rs = br.huff(at)
        r = rs >> 4; s = rs & 15
        if s == 0:
            if r != 15:
                e = (1 << r) - 1
                if r:
                    e += br.receive(r)
                return e
            k += 16
        else:
            k += r
            if k > se:
                break
            cf[off + k] = _w32(_extend(br.receive(s), s) << al)
            k += 1
    return 0


def _ac_refine(br, cf, off, ss, se, al, at, eob):
    p1 = 1 << al
    m1 = (-1) << al
    k = ss
    if eob == 0:
        while k <= se:
            rs = br.huff(at)
            r = rs >> 4; s = rs & 15
            if s == 0:
                if r != 15:
                    eob = 1 << r
                    if r:
                        eob += br.receive(r)
                    break
            else:
                s = p1 if br.receive(1) else m1
            while k <= se:
                c = cf[off + k]
                if c != 0:
                    if br.receive(1) and (c & p1) == 0:
                        cf[off + k] = _w32(c + (p1 if c > 0 else m1))
                else:
                    if r == 0:
                        break
                    r -= 1
                k += 1
            if s:
                cf[off + k] = s
            k += 1
    if eob > 0:
        while k <= se:
            c = cf[off + k]
            if c != 0 and br.receive(1) and (c & p1) == 0:
                cf[off + k] = _w32(c + (p1 if c > 0 else m1))
            k += 1
        eob -= 1
    return eob


# ─────────────────────────────────────────────────────────────────────────────
# коэффициенты → плоскости → RGB
# ─────────────────────────────────────────────────────────────────────────────

def _idct(cf, off, qt, out, ow, x0, y0):
    """Блок коэффициентов (зигзаг, деквантование здесь) → 8×8 отсчётов в плоскость `out`."""
    c = [0.0] * 64
    nz_ac = False
    for k in range(64):
        v = cf[off + k]
        if v:
            pos = _ZIGZAG[k]
            c[pos] = v * qt[pos]
            if k:
                nz_ac = True
    if not nz_ac:
        v = int(c[0] * 0.125 + 128.5)
        v = 0 if v < 0 else (255 if v > 255 else v)
        row = bytes((v,)) * 8
        for y in range(8):
            o = (y0 + y) * ow + x0
            out[o:o + 8] = row
        return
    M = _IDCT
    t = [0.0] * 64
    for y in range(8):
        b = y * 8
        c0 = c[b]; c1 = c[b + 1]; c2 = c[b + 2]; c3 = c[b + 3]
        c4 = c[b + 4]; c5 = c[b + 5]; c6 = c[b + 6]; c7 = c[b + 7]
        if not (c1 or c2 or c3 or c4 or c5 or c6 or c7):
            if c0:
                v = M[0][0] * c0
                for x in range(8):
                    t[b + x] = v
            continue
        for x in range(8):
            m = M[x]
            t[b + x] = (m[0] * c0 + m[1] * c1 + m[2] * c2 + m[3] * c3 + m[4] * c4 + m[5] * c5
                        + m[6] * c6 + m[7] * c7)
    for x in range(8):
        t0 = t[x]; t1 = t[8 + x]; t2 = t[16 + x]; t3 = t[24 + x]
        t4 = t[32 + x]; t5 = t[40 + x]; t6 = t[48 + x]; t7 = t[56 + x]
        for y in range(8):
            m = M[y]
            v = int(m[0] * t0 + m[1] * t1 + m[2] * t2 + m[3] * t3 + m[4] * t4 + m[5] * t5
                    + m[6] * t6 + m[7] * t7 + 128.5)
            out[(y0 + y) * ow + x0 + x] = 0 if v < 0 else (255 if v > 255 else v)


def _planes(fr, qt, h):
    """Обратный DCT всех блоков → плоскость отсчётов на компоненту (с дополнением до MCU)."""
    planes = []
    for ci, (_cid, _hc, _vc, q) in enumerate(fr.comps):
        if q not in qt:
            raise MalformedError("JPEG: no quantization table %d" % q)
        bw = fr.bw[ci]; bh = fr.bh[ci]
        ow = bw * 8
        h.charge(ow * bh * 8)
        plane = bytearray(ow * bh * 8)
        cf = fr.coef[ci]; t = qt[q]
        for by in range(bh):
            h.stress()
            h.stress_amount(bw / 8.0)
            for bx in range(bw):
                _idct(cf, (by * bw + bx) * 64, t, plane, ow, bx * 8, by * 8)
        planes.append((plane, ow))
    return planes


def _up(plane, pw, sw, sh, fx, fy, W, H):
    """Плоскость отсчётов компоненты (ширина строки pw, значимая область sw×sh) → W×H. Коэффициент
    2 по оси — треугольный фильтр (веса 3/4, 1/4 к ближнему и дальнему отсчёту, края — повтор),
    1 — как есть, иначе — повтор отсчёта."""
    def axis(src, n_src, n_dst, f):
        if f == 1:
            return [src[min(i, n_src - 1)] for i in range(n_dst)]
        if f == 2:
            out = []
            for i in range(n_dst):
                j = i >> 1
                a = src[min(j, n_src - 1)]
                if i & 1:
                    b = src[min(j + 1, n_src - 1)]
                else:
                    b = src[max(j - 1, 0)]
                out.append(3 * a + b)              # ×4
            return out
        return [src[min(i // f, n_src - 1)] for i in range(n_dst)]
    rows = []
    for y in range(sh):
        rows.append(axis(plane[y * pw:y * pw + sw], sw, W, fx))
    sx = 4 if fx == 2 else 1
    if fy == 2:
        out = []
        for i in range(H):
            j = i >> 1
            a = rows[min(j, sh - 1)]
            b = rows[min(j + 1, sh - 1)] if i & 1 else rows[max(j - 1, 0)]
            d = 16 if fx == 2 else 4
            r = d >> 1
            out.append([(3 * p + q + r) // d for p, q in zip(a, b)])
        return out
    out = []
    for i in range(H):
        a = rows[min(i // fy, sh - 1)]
        out.append([(p + 2) // 4 for p in a] if sx == 4 else a)
    return out


def _assemble(fr, planes, adobe, h):
    W = fr.W; H = fr.H
    nc = len(fr.comps)
    h.stress()
    h.stress_amount(W * H / 64.0)
    if nc == 1:
        plane, pw = planes[0]
        out = h.alloc_array("B", W * H, 0)
        for y in range(H):
            out[y * W:(y + 1) * W] = _array.array("B", plane[y * pw:y * pw + W])
        return Image(W, H, 1, out, "srgb")
    full = []
    for ci, (_cid, hc, vc, _q) in enumerate(fr.comps):
        plane, pw = planes[ci]
        fx = fr.hmax // hc if fr.hmax % hc == 0 else 0
        fy = fr.vmax // vc if fr.vmax % vc == 0 else 0
        if not fx or not fy:
            raise UnsupportedError("JPEG: non-integer subsampling %d×%d at %d×%d" % (hc, vc, fr.hmax,
                                                                                fr.vmax))
        sw = (W * hc + fr.hmax - 1) // fr.hmax
        sh = (H * vc + fr.vmax - 1) // fr.vmax
        h.charge(W * H * 32)                          # строки-списки Python на плоскость
        full.append(_up(plane, pw, sw, sh, fx, fy, W, H))
    rgb = adobe == 0                                   # Adobe transform 0 — без YCbCr
    out = h.alloc_array("B", W * H * 3, 0)
    CL = _CLAMP
    for y in range(H):
        h.stress()
        Y = full[0][y]; Cb = full[1][y]; Cr = full[2][y]
        row = bytearray(3 * W)
        if rgb:
            row[0::3] = bytes(Y); row[1::3] = bytes(Cb); row[2::3] = bytes(Cr)
        else:
            o = 0
            for x in range(W):
                yy = Y[x] + 256; cb = Cb[x]; cr = Cr[x]
                row[o] = CL[yy + _CRR[cr]]
                row[o + 1] = CL[yy + ((_CBG[cb] + _CRG[cr] + 32768) >> 16)]
                row[o + 2] = CL[yy + _CBB[cb]]
                o += 3
        out[y * 3 * W:(y + 1) * 3 * W] = _array.array("B", row)
    return Image(W, H, 3, out, "srgb")


def decode_jpeg(data, h):
    """Байты JPEG → `Image` (серый — 1 канал, цвет — RGB)."""
    if not sniff_jpeg(data):
        raise MalformedError("not JPEG (no SOI)")
    h.stress()
    h.stress_amount(len(data) / 4096.0)
    qt = {}; dc = {}; ac = {}
    sof = None; fr = None; ri = 0; adobe = None
    scans = 0
    seg = _segments(data, h)
    while True:
        try:
            marker, start, length, end = next(seg)
        except StopIteration:
            break
        if marker in _SOF:
            if sof is not None:
                raise UnsupportedError("JPEG: multiple frames (hierarchical) are not supported")
            sof = _parse_sof(data, start, length, marker)
            if sof["kind"] not in ("baseline", "extended", "progressive"):
                raise UnsupportedError("JPEG: mode %s is not supported" % sof["kind"])
            if sof["precision"] != 8:
                raise UnsupportedError("JPEG: %d bits are not supported" % sof["precision"])
            if len(sof["comps"]) not in (1, 3):
                raise UnsupportedError("JPEG: %d components (CMYK/YCCK) are not supported"
                                       % len(sof["comps"]))
            if sof["width"] == 0 or sof["height"] == 0:
                raise UnsupportedError("JPEG: deferred height (DNL) is not supported")
            # заголовку не верим: разрядность сторон и площади — до арифметики (§14)
            h.bits_cost(sof["width"], 24)
            h.bits_cost(sof["height"], 24)
            h.bits_cost(sof["width"] * sof["height"], 30)
            fr = _Frame(sof, h)
        elif marker == _DQT:
            _parse_dqt(data, start, length, qt)
        elif marker == _DHT:
            _parse_dht(data, start, length, dc, ac)
        elif marker == _DRI:
            if length >= 2:
                ri = (data[start] << 8) | data[start + 1]
        elif marker == _APP14:
            if length >= 12 and bytes(data[start:start + 5]) == b"Adobe":
                adobe = data[start + 11]
        elif marker == _SOS:
            if fr is None:
                raise MalformedError("JPEG: scan before the frame")
            raw, ss, se, ah, al = _parse_sos(data, start, length)
            scomps = []
            for cs, td, ta in raw:
                ci = next((j for j, c in enumerate(fr.comps) if c[0] == cs), None)
                if ci is None:
                    raise MalformedError("JPEG: the scan refers to an unknown component")
                scomps.append((ci, td, ta))
            sequential = sof["kind"] != "progressive"
            if sequential and (ss != 0 or se != 63 or ah or al):
                raise MalformedError("JPEG: a sequential scan has a wrong spectrum")
            with h.scope():
                intervals, ent_end = _entropy(data, end, h)
                _decode_scan(fr, intervals, scomps, ss, se, ah, al, ri, dc, ac, sequential, h)
            scans += 1
            seg = _segments_from(data, ent_end, h)
    if fr is None:
        raise MalformedError("JPEG: no frame (SOF)")
    if scans == 0:
        raise MalformedError("JPEG: no scans")
    with h.scope():
        planes = _planes(fr, qt, h)
        img = _assemble(fr, planes, adobe if len(fr.comps) == 3 else None, h)
    return img

