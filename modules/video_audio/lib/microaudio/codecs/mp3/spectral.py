# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Спектральная часть Layer III: основные данные гранулы -> 576 отсчётов PCM на канал.

Порядок (ISO/IEC 11172-3, п. 2.4.3.4 и прил. A): масштабные множители -> Хаффман -> деквантование ->
стерео (MS / intensity) -> перестановка коротких блоков -> антиалиасинг -> IMDCT с наложением ->
инверсия частот -> синтезирующий банк фильтров. MPEG-2/2.5 (LSF): масштабные множители и
intensity -- по ISO/IEC 13818-3, п. 2.4.3.2.

Разметка гранулы: спектр в порядке битового потока режется на отрезки (полоса, окно); разметка
зависит от частоты и вида блока (длинный / короткий / смешанный), строится один раз при импорте.
"""
import math
from .tables import (_mp3_ALIAS_C, _mp3_COUNT1_A, _mp3_COUNT1_B, _mp3_HUFF_CODES, _mp3_HUFF_LINBITS, _mp3_LSF_NR_SFB,
                     _mp3_PRETAB, _mp3_SFB_LONG, _mp3_SFB_SHORT, _mp3_SLEN, _mp3_SYNTH_WINDOW)
from ...core.common import BATCH, MalformedError, UnsupportedError

_mp3__INV_SQRT2 = 1.0 / math.sqrt(2.0)

_MP3_LONG, _MP3_SHORT, _MP3_MIXED = 0, 1, 2


# ---------------------------------------------------------------- биты основных данных
class _mp3__Bits:
    """Чтение основных данных старшим битом вперёд. За концом -- MalformedError."""
    __slots__ = ('data', 'pos', 'end')

    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.end = len(data) * 8

    def read(self, n):
        if n == 0:
            return 0
        p = self.pos
        q = p + n
        if q > self.end:
            raise MalformedError('MP3: main data ends inside a granule')
        self.pos = q
        b0 = p >> 3
        b1 = (q + 7) >> 3
        return (int.from_bytes(self.data[b0:b1], 'big') >> ((b1 << 3) - q)) & ((1 << n) - 1)

    def bit(self):
        p = self.pos
        if p >= self.end:
            raise MalformedError('MP3: main data ends inside a granule')
        self.pos = p + 1
        return (self.data[p >> 3] >> (7 - (p & 7))) & 1


# ---------------------------------------------------------------- побочная информация
class _mp3__Granule:
    """Поля гранулы одного канала (ISO/IEC 11172-3, п. 2.4.1.7) и её масштабные множители."""
    __slots__ = ('part2_3_length', 'big_values', 'global_gain', 'scalefac_compress', 'window_switching',
                 'block_type', 'mixed_block', 'table_select', 'subblock_gain', 'region0_count',
                 'region1_count', 'preflag', 'scalefac_scale', 'count1table_select',
                 'sf_long', 'sf_short', 'is_bad_long', 'is_bad_short')

    @property
    def kind(self):
        if self.window_switching and self.block_type == 2:
            return _MP3_MIXED if self.mixed_block else _MP3_SHORT
        return _MP3_LONG


def _mp3__parse_side_info(data, off, channels, mpeg1):
    """Побочная информация кадра -> (main_data_begin, scfsi, [гранула][канал])."""
    br = _mp3__Bits(bytes(data[off:off + (32 if mpeg1 else 17)]))
    if mpeg1:
        main_data_begin = br.read(9)
        br.read(5 if channels == 1 else 3)
        scfsi = [[br.read(1) for _ in range(4)] for _ in range(channels)]
        ngr = 2
    else:
        main_data_begin = br.read(8)
        br.read(1 if channels == 1 else 2)
        scfsi = None
        ngr = 1
    grans = []
    for _gr in range(ngr):
        row = []
        for _ch in range(channels):
            g = _mp3__Granule()
            g.part2_3_length = br.read(12)
            g.big_values = br.read(9)
            if g.big_values > 288:
                raise MalformedError('MP3: big_values above 288')
            g.global_gain = br.read(8)
            g.scalefac_compress = br.read(4 if mpeg1 else 9)
            g.window_switching = br.read(1)
            if g.window_switching:
                g.block_type = br.read(2)
                if g.block_type == 0:
                    raise MalformedError('MP3: window switching with block type 0')
                g.mixed_block = br.read(1)
                g.table_select = (br.read(5), br.read(5), 0)
                g.subblock_gain = (br.read(3), br.read(3), br.read(3))
                g.region0_count = 8 if (g.block_type == 2 and not g.mixed_block) else 7
                g.region1_count = 36                      # до конца big_values
            else:
                g.block_type = 0
                g.mixed_block = 0
                g.table_select = (br.read(5), br.read(5), br.read(5))
                g.subblock_gain = (0, 0, 0)
                g.region0_count = br.read(4)
                g.region1_count = br.read(3)
            g.preflag = br.read(1) if mpeg1 else 0
            g.scalefac_scale = br.read(1)
            g.count1table_select = br.read(1)
            row.append(g)
        grans.append(row)
    return main_data_begin, scfsi, grans


# ---------------------------------------------------------------- масштабные множители
def _mp3__scalefactors_mpeg1(br, g, gr, scfsi_ch, prev):
    """ISO/IEC 11172-3, п. 2.4.2.7: slen1 -- полосы 0..10 (короткие 0..5), slen2 -- остальные;
    scfsi -- во второй грануле группы длинных полос берутся из первой (prev)."""
    slen1, slen2 = _mp3_SLEN[g.scalefac_compress]
    sf_long = [0] * 22
    sf_short = [[0, 0, 0] for _ in range(13)]
    kind = g.kind
    if kind == _MP3_LONG:
        for grp, (lo, hi) in enumerate(((0, 6), (6, 11), (11, 16), (16, 21))):
            if gr == 1 and scfsi_ch[grp] and prev is not None:
                sf_long[lo:hi] = prev[lo:hi]
                continue
            n = slen1 if lo < 11 else slen2
            for sfb in range(lo, hi):
                sf_long[sfb] = br.read(n)
    else:
        first = 3
        if kind == _MP3_MIXED:
            for sfb in range(8):
                sf_long[sfb] = br.read(slen1)
        else:
            first = 0
        for sfb in range(first, 12):
            n = slen1 if sfb < 6 else slen2
            row = sf_short[sfb]
            for w in range(3):
                row[w] = br.read(n)
    g.sf_long = sf_long
    g.sf_short = sf_short
    g.is_bad_long = None
    g.is_bad_short = None


def _mp3__lsf_slen(sfc, intensity_right):
    """ISO/IEC 13818-3, п. 2.4.3.2: scalefac_compress -> (строка nr_of_sfb_block, slen[4], preflag)."""
    if not intensity_right:
        if sfc < 400:
            return 0, ((sfc >> 4) // 5, (sfc >> 4) % 5, (sfc & 15) >> 2, sfc & 3), 0
        if sfc < 500:
            s = sfc - 400
            return 1, ((s >> 2) // 5, (s >> 2) % 5, s & 3, 0), 0
        s = sfc - 500
        return 2, (s // 3, s % 3, 0, 0), 1
    s = sfc >> 1
    if s < 180:
        return 3, (s // 36, (s % 36) // 6, (s % 36) % 6, 0), 0
    if s < 244:
        s -= 180
        return 4, ((s & 63) >> 4, (s & 15) >> 2, s & 3, 0), 0
    s -= 244
    return 5, (s // 3, s % 3, 0, 0), 0


def _mp3__scalefactors_lsf(br, g, intensity_right):
    """MPEG-2/2.5: четыре разбиения полос, у каждого своя длина. У правого канала intensity
    множители -- позиции is_pos; наибольшее значение разбиения (2^slen - 1) -- «не intensity»."""
    kind = g.kind
    if kind == _MP3_MIXED:
        raise MalformedError('MP3: MPEG-2 mixed blocks are not supported')
    row, slen, g.preflag = _mp3__lsf_slen(g.scalefac_compress, intensity_right)
    counts = _mp3_LSF_NR_SFB[row][1 if kind == _MP3_SHORT else 0]
    vals = []
    bad = []
    for part in range(4):
        n = slen[part]
        top = (1 << n) - 1
        for _ in range(counts[part]):
            v = br.read(n)
            vals.append(v)
            bad.append(v == top)
    sf_long = [0] * 22
    sf_short = [[0, 0, 0] for _ in range(13)]
    if kind == _MP3_LONG:
        bad_long = [True] * 22
        for sfb, v in enumerate(vals[:21]):
            sf_long[sfb] = v
            bad_long[sfb] = bad[sfb]
        g.is_bad_long = bad_long
        g.is_bad_short = None
    else:
        bad_short = [[True, True, True] for _ in range(13)]
        for i, v in enumerate(vals[:36]):
            sf_short[i // 3][i % 3] = v
            bad_short[i // 3][i % 3] = bad[i]
        g.is_bad_short = bad_short
        g.is_bad_long = None
    g.sf_long = sf_long
    g.sf_short = sf_short


# ---------------------------------------------------------------- Хаффман
def _mp3__huff_decoders():
    """Таблицы декода: ключ (длина << 20 | код) -> (x, y); общие коды у 16..23 и 24..31."""
    dec = [None] * 32
    maxlen = [0] * 32
    for t in range(32):
        base = 16 if 16 <= t <= 23 else (24 if t >= 24 else t)
        codes = _mp3_HUFF_CODES.get(base)
        if codes is None:
            continue
        d = {}
        m = 0
        for x, y, ln, cd in codes:
            d[(ln << 20) | cd] = (x, y)
            if ln > m:
                m = ln
        dec[t] = d
        maxlen[t] = m
    c1 = {}
    for v, (ln, cd) in enumerate(_mp3_COUNT1_A):
        c1[(ln << 20) | cd] = v
    return tuple(dec), tuple(maxlen), c1


_MP3_HUFF_DEC, _MP3_HUFF_MAXLEN, _MP3_COUNT1_A_DEC = _mp3__huff_decoders()
_MP3_COUNT1_B_VAL = [0] * 16                                            # код B -- 4 бита: код -> значение
for _v, (_ln, _cd) in enumerate(_mp3_COUNT1_B):
    _MP3_COUNT1_B_VAL[_cd] = _v
_MP3_COUNT1_B_VAL = tuple(_MP3_COUNT1_B_VAL)
del _v, _ln, _cd


def _mp3__huff_pair(br, t):
    """Одна пара (x, y) из таблицы t (1..31, кроме 4 и 14), с linbits и знаками."""
    d = _MP3_HUFF_DEC[t]
    if d is None:
        raise MalformedError('MP3: Huffman table %d is not allowed' % t)
    code = 0
    for ln in range(1, _MP3_HUFF_MAXLEN[t] + 1):
        code = (code << 1) | br.bit()
        xy = d.get((ln << 20) | code)
        if xy is not None:
            break
    else:
        raise MalformedError('MP3: invalid Huffman code')
    x, y = xy
    lin = _mp3_HUFF_LINBITS[t]
    if x:
        if x == 15 and lin:
            x += br.read(lin)
        if br.bit():
            x = -x
    if y:
        if y == 15 and lin:
            y += br.read(lin)
        if br.bit():
            y = -y
    return x, y


def _mp3__count1(br, table_b):
    """Четвёрка (v, w, x, y) из таблицы count1 A или B, со знаками."""
    if table_b:
        val = _MP3_COUNT1_B_VAL[br.read(4)]
    else:
        code = 0
        for ln in range(1, 7):
            code = (code << 1) | br.bit()
            val = _MP3_COUNT1_A_DEC.get((ln << 20) | code)
            if val is not None:
                break
        else:
            raise MalformedError('MP3: invalid count1 code')
    out = []
    for shift in (3, 2, 1, 0):
        q = (val >> shift) & 1
        if q and br.bit():
            q = -1
        out.append(q)
    return out


def _mp3__huffman(br, g, sfreq, part2_start, h):
    """Квантованный спектр гранулы (576, порядок битового потока) и граница ненулевой части."""
    q = [0] * 576
    end_bit = part2_start + g.part2_3_length
    if g.part2_3_length == 0:
        return q, 0
    limit = min(g.big_values * 2, 576)
    bounds = _mp3_SFB_LONG[sfreq]
    if g.window_switching:
        # region0_count неявный (8 у короткого, 7 у прочих): область 0 короткого блока -- три
        # короткие полосы во всех окнах, у прочих -- длинные полосы 0..7; область 1 -- до конца
        r1 = 3 * _mp3_SFB_SHORT[sfreq][3] if (g.block_type == 2 and not g.mixed_block) else bounds[8]
        r2 = 576
    else:
        r1 = bounds[min(g.region0_count + 1, 22)]
        r2 = bounds[min(g.region0_count + g.region1_count + 2, 22)]
    i = 0
    n = 0
    t0, t1, t2 = g.table_select
    while i < limit:
        t = t0 if i < r1 else (t1 if i < r2 else t2)
        if t == 0:
            i += 2
        else:
            q[i], q[i + 1] = _mp3__huff_pair(br, t)
            i += 2
        n += 1
        if n & (BATCH - 1) == 0:
            h.stress(BATCH, 'mp3.huffman')
    table_b = g.count1table_select
    while i + 4 <= 576 and br.pos < end_bit:
        start = br.pos
        quad = _mp3__count1(br, table_b)
        if br.pos > end_bit:                              # четвёрка вылезла за гранулу -- отбросить
            br.pos = start
            break
        q[i:i + 4] = quad
        i += 4
        n += 1
        if n & (BATCH - 1) == 0:
            h.stress(BATCH, 'mp3.huffman')
    br.pos = end_bit              # хвост гранулы -- набивка; следующая гранула читается со своей границы
    return q, i


# ---------------------------------------------------------------- разметка гранулы
def _mp3__layout(sfreq, kind):
    """Отрезки спектра в порядке битового потока: (начало, конец, полоса, окно, короткая) и
    перестановка «битовый поток -> вход IMDCT» (None у длинного блока)."""
    L = _mp3_SFB_LONG[sfreq]
    S = _mp3_SFB_SHORT[sfreq]
    segs = []
    if kind == _MP3_LONG:
        for sfb in range(22):
            segs.append((L[sfb], L[sfb + 1], sfb, 0, False))
        return tuple(segs), None
    first_short = 0
    if kind == _MP3_MIXED:
        # длинная часть -- две нижние подполосы (36 линий), дальше короткие полосы с той же границы
        n_long = next((s for s in range(23) if L[s] == 36), None)
        first_short = next((s for s in range(14) if 3 * S[s] == 36), None)
        if n_long is None or first_short is None:
            return None, None
        for sfb in range(n_long):
            segs.append((L[sfb], L[sfb + 1], sfb, 0, False))
    perm = list(range(576))
    for sfb in range(first_short, 13):
        width = S[sfb + 1] - S[sfb]
        for w in range(3):
            start = 3 * S[sfb] + w * width
            segs.append((start, start + width, sfb, w, True))
            for j in range(width):
                perm[start + j] = 3 * (S[sfb] + j) + w    # частота окна k -> 3k + w (6 частот x 3 окна на подполосу)
    return tuple(segs), tuple(perm)


_MP3_LAYOUT = tuple(tuple(_mp3__layout(sf, kind) for kind in (_MP3_LONG, _MP3_SHORT, _MP3_MIXED)) for sf in range(9))


# ---------------------------------------------------------------- деквантование
_MP3_POW43 = tuple(float(v) ** (4.0 / 3.0) for v in range(8207))          # |q| <= 15 + 2^13 - 1


def _mp3__dequantize(q, nz, g, sfreq):
    """ISO/IEC 11172-3, п. 2.4.3.4.7.1: xr = sign(q) |q|^(4/3) 2^(gain/4) 2^(-mult (sf + preflag pretab))."""
    segs, _perm = _MP3_LAYOUT[sfreq][g.kind]
    if segs is None:
        raise UnsupportedError('MP3: mixed blocks at this sample rate are not supported')
    xr = [0.0] * 576
    mult = 1.0 if g.scalefac_scale else 0.5
    gg = 0.25 * (g.global_gain - 210)
    pf = g.preflag
    sfl = g.sf_long
    sfs = g.sf_short
    sbg = g.subblock_gain
    p43 = _MP3_POW43
    for start, end, sfb, w, short in segs:
        if start >= nz:
            break
        if short:
            e = gg - 2.0 * sbg[w] - mult * sfs[sfb][w]
        else:
            e = gg - mult * (sfl[sfb] + (pf * _mp3_PRETAB[sfb] if sfb < 22 else 0))
        scale = 2.0 ** e
        for i in range(start, min(end, nz)):
            v = q[i]
            if v:
                xr[i] = p43[v] * scale if v > 0 else -p43[-v] * scale
    return xr


# ---------------------------------------------------------------- стерео
def _mp3__intensity_k(is_pos, mpeg1, scale_right):
    """Множители (k_left, k_right) позиции intensity.
    MPEG-1 (ISO/IEC 11172-3, п. 2.4.3.4.9.3): r = tan(is_pos pi/12), kl = r/(1+r), kr = 1/(1+r).
    MPEG-2 (ISO/IEC 13818-3, п. 2.4.3.2): i0 = 2^(-1/4) или 2^(-1/2) (intensity_scale); is_pos = 0 ->
    (1, 1); нечётная -> (i0^((is_pos+1)/2), 1); чётная -> (1, i0^(is_pos/2))."""
    if mpeg1:
        if is_pos == 6:
            return 1.0, 0.0
        r = math.tan(is_pos * math.pi / 12.0)
        return r / (1.0 + r), 1.0 / (1.0 + r)
    i0 = 2.0 ** (-0.5 if scale_right else -0.25)
    if is_pos == 0:
        return 1.0, 1.0
    if is_pos & 1:
        return i0 ** ((is_pos + 1) // 2), 1.0
    return 1.0, i0 ** (is_pos // 2)


_MP3_INTENSITY_K1 = tuple(_mp3__intensity_k(p, True, 0) for p in range(7))


def _mp3__stereo(xl, xr_, gl, gr_, ms, intensity, sfreq, mpeg1):
    """Совместное стерео гранулы на спектрах в порядке битового потока (до перестановки).
    MS: L = (M + S)/sqrt2, R = (M - S)/sqrt2. Intensity -- в полосах выше последней ненулевой полосы
    правого канала (у коротких блоков -- по каждому окну); там L = L' kl, R = L' kr; прочие полосы --
    MS, если он включён. Позиции -- масштабные множители правого канала; у полосы без множителя
    (длинная 21, короткая 12) -- позиция предыдущей полосы."""
    if not intensity:
        if ms:
            c = _mp3__INV_SQRT2
            for i in range(576):
                a = xl[i]
                b = xr_[i]
                xl[i] = (a + b) * c
                xr_[i] = (a - b) * c
        return
    kind = gr_.kind
    if gl.kind != kind:
        raise MalformedError('MP3: intensity stereo with different block types in the channels')
    segs, _perm = _MP3_LAYOUT[sfreq][kind]
    # последняя полоса с ненулевым правым каналом: длинные -- одна граница, короткие -- по окнам
    last_long = -1
    last_short = [-1, -1, -1]
    for start, end, sfb, w, short in segs:
        if any(xr_[start:end]):
            if short:
                last_short[w] = sfb
            else:
                last_long = sfb
    if kind == _MP3_MIXED and max(last_short) >= 0:
        last_long = 99                                    # в коротких есть данные -- длинная часть без intensity
    scale_right = gr_.scalefac_compress & 1
    c = _mp3__INV_SQRT2

    def position(sfb, w, short):
        """is_pos полосы или None (не intensity)."""
        if short:
            if sfb <= last_short[w]:
                return None
            src = 11 if sfb == 12 else sfb
            if src <= last_short[w]:
                return None
            p = gr_.sf_short[src][w]
            bad = (p == 7) if mpeg1 else gr_.is_bad_short[src][w]
        else:
            if sfb <= last_long:
                return None
            src = 20 if sfb == 21 else sfb
            if src <= last_long:
                return None
            p = gr_.sf_long[src]
            bad = (p == 7) if mpeg1 else gr_.is_bad_long[src]
        return None if bad else p

    for start, end, sfb, w, short in segs:
        p = position(sfb, w, short)
        if p is None:
            if ms:
                for i in range(start, end):
                    a = xl[i]
                    b = xr_[i]
                    xl[i] = (a + b) * c
                    xr_[i] = (a - b) * c
            continue
        kl, kr = _MP3_INTENSITY_K1[p] if mpeg1 else _mp3__intensity_k(p, False, scale_right)
        for i in range(start, end):
            a = xl[i]
            xl[i] = a * kl
            xr_[i] = a * kr


# ---------------------------------------------------------------- перестановка и антиалиасинг
def _mp3__reorder(xr, perm):
    """Короткие окна: порядок битового потока -> вход IMDCT (на подполосу 6 частот x 3 окна)."""
    out = [0.0] * 576
    for i in range(576):
        out[perm[i]] = xr[i]
    return out


_mp3__ALIAS_CS = tuple(1.0 / math.sqrt(1.0 + c * c) for c in _mp3_ALIAS_C)
_mp3__ALIAS_CA = tuple(c / math.sqrt(1.0 + c * c) for c in _mp3_ALIAS_C)


def _mp3__antialias(xr, kind, top):
    """Бабочки на границах подполос (ISO/IEC 11172-3, прил. A, рис. A.5): у длинного блока -- все
    границы, задевающие ненулевую часть (линии < top), у смешанного -- только между подполосами 0
    и 1, у короткого -- нет. Бабочка границы 18 sb трогает линии 18 sb - 8 .. 18 sb + 7."""
    if kind == _MP3_SHORT:
        return
    last = 2 if kind == _MP3_MIXED else min(32, (top + 7) // 18 + 1)
    cs = _mp3__ALIAS_CS
    ca = _mp3__ALIAS_CA
    for sb in range(1, last):
        b = 18 * sb
        for i in range(8):
            lo = xr[b - 1 - i]
            up = xr[b + i]
            xr[b - 1 - i] = lo * cs[i] - up * ca[i]
            xr[b + i] = up * cs[i] + lo * ca[i]


# ---------------------------------------------------------------- IMDCT
_mp3__COS36 = tuple(tuple(math.cos(math.pi / 72 * (2 * i + 1 + 18) * (2 * k + 1)) for k in range(18)) for i in range(36))
_mp3__COS12 = tuple(tuple(math.cos(math.pi / 24 * (2 * i + 1 + 6) * (2 * k + 1)) for k in range(6)) for i in range(12))


def _mp3__windows():
    """Окна блоков 0..3, ISO/IEC 11172-3, п. 2.4.3.4.10.2 (у короткого -- окно одного 12-точечного)."""
    w0 = [math.sin(math.pi / 36 * (i + 0.5)) for i in range(36)]
    w1 = [math.sin(math.pi / 36 * (i + 0.5)) for i in range(18)] + [1.0] * 6 + \
         [math.sin(math.pi / 12 * (i - 18 + 0.5)) for i in range(24, 30)] + [0.0] * 6
    w2 = [math.sin(math.pi / 12 * (i + 0.5)) for i in range(12)] + [0.0] * 24
    w3 = [0.0] * 6 + [math.sin(math.pi / 12 * (i - 6 + 0.5)) for i in range(6, 12)] + [1.0] * 6 + \
         [math.sin(math.pi / 36 * (i + 0.5)) for i in range(18, 36)]
    return tuple(tuple(w) for w in (w0, w1, w2, w3))


_mp3__IMDCT_WIN = _mp3__windows()


def _mp3__imdct(x, bt):
    """18 коэффициентов подполосы -> 36 отсчётов с окном. bt = 2: три коротких окна (вход -- 6
    частот x 3 окна, x[3k + w]), сложенные со сдвигом 6 (ISO/IEC 11172-3, п. 2.4.3.4.10)."""
    out = [0.0] * 36
    if bt == 2:
        win = _mp3__IMDCT_WIN[2]
        for w in range(3):
            xs = (x[w], x[3 + w], x[6 + w], x[9 + w], x[12 + w], x[15 + w])
            if not any(xs):
                continue
            o = 6 * w + 6
            for i in range(12):
                cr = _mp3__COS12[i]
                out[o + i] += (xs[0] * cr[0] + xs[1] * cr[1] + xs[2] * cr[2] + xs[3] * cr[3]
                               + xs[4] * cr[4] + xs[5] * cr[5]) * win[i]
        return out
    win = _mp3__IMDCT_WIN[bt]
    for i in range(36):
        cr = _mp3__COS36[i]
        s = 0.0
        for k in range(18):
            s += x[k] * cr[k]
        out[i] = s * win[i]
    return out


def _mp3__hybrid(xr, g, overlap, top):
    """IMDCT по подполосам с наложением половины прошлой гранулы (overlap[32][18]) и инверсия частот:
    у нечётных подполос нечётные отсчёты меняют знак. Линии от top и выше -- нули: их подполосы
    без IMDCT (у длинного блока top учитывает разнос бабочками антиалиасинга)."""
    kind = g.kind
    bt = g.block_type
    if kind != _MP3_LONG:
        top = 576
    nsb = min(32, (min(576, top + 8) + 17) // 18)
    zero = (0.0,) * 18
    for sb in range(32):
        prev = overlap[sb]
        base = 18 * sb
        if sb < nsb:
            y = _mp3__imdct(xr[base:base + 18], 0 if (kind == _MP3_MIXED and sb < 2) else bt)
            for i in range(18):
                xr[base + i] = y[i] + prev[i]
            overlap[sb] = y[18:]
        else:
            xr[base:base + 18] = prev
            overlap[sb] = zero
        if sb & 1:
            for i in range(1, 18, 2):
                xr[base + i] = -xr[base + i]


# ---------------------------------------------------------------- синтезирующий банк фильтров
# ISO/IEC 11172-3, прил. A, рис. A.2: V[i] = sum_k N[i][k] S[k], N[i][k] = cos((16 + i)(2k + 1) pi/64),
# i = 0..63. Из симметрии косинуса V[32 - i] = -V[i] (i = 0..16, V[16] = 0) и V[96 - i] = V[i]
# (i = 33..63): считаются только строки 0..15 и 48..63.
_MP3_SYN_ROWS = tuple(tuple(math.cos((16 + i) * (2 * k + 1) * math.pi / 64.0) for k in range(32))
                      for i in tuple(range(16)) + tuple(range(48, 64)))


class _mp3__Synth:
    """Состояние синтезирующего банка одного канала: кольцо V из 1024 отсчётов."""
    __slots__ = ('v', 'base')

    def __init__(self):
        self.v = [0.0] * 1024
        self.base = 0

    def run(self, xr, out, off):
        """576 отсчётов подполос (xr[18 sb + t]) -> 576 отсчётов PCM в out[off:off + 576]."""
        v = self.v
        rows = _MP3_SYN_ROWS
        D = _mp3_SYNTH_WINDOW
        for t in range(18):
            s = [xr[18 * sb + t] for sb in range(32)]
            base = (self.base - 64) & 1023
            self.base = base
            if any(s):
                r = [sum(a * b for a, b in zip(row, s)) for row in rows]
            else:
                r = [0.0] * 32
            blk = [0.0] * 64
            for i in range(16):
                blk[i] = r[i]
                blk[32 - i] = -r[i]
            blk[16] = 0.0
            for i in range(48, 64):
                blk[i] = r[i - 32]
            for i in range(33, 48):
                blk[i] = blk[96 - i]
            v[base:base + 64] = blk
            o = off + 32 * t
            for j in range(32):
                acc = 0.0
                for i in range(8):
                    p = base + 128 * i + j
                    acc += D[64 * i + j] * v[p & 1023] + D[64 * i + 32 + j] * v[(p + 96) & 1023]
                out[o + j] = acc
