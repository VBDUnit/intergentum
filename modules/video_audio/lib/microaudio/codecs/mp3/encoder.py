# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кодер MP3 Layer III: банк анализа, MDCT, психоакустика, квантование, Хаффман, сборка кадров."""
import cmath as _ecmath
import math as _emath
from .spectral import (_MP3_INTENSITY_K1, _MP3_LAYOUT, _MP3_SHORT, _mp3__ALIAS_CA, _mp3__ALIAS_CS, _mp3__COS12, _mp3__COS36,
                       _mp3__IMDCT_WIN, _mp3__INV_SQRT2)
from .tables import (_mp3_COUNT1_A, _mp3_COUNT1_B, _mp3_HUFF_CODES, _mp3_HUFF_LINBITS, _mp3_PRETAB, _mp3_SFB_LONG, _mp3_SFB_SHORT,
                     _mp3_SLEN, _mp3_SYNTH_WINDOW)
from ...core.common import (ArgumentError, DEFAULT, MalformedError, UnsupportedError, beast, bytes_per_sample)
from ...core.formats import (convert)
from ...dsp.fft import (rfft)
from ...dsp.tools import (add, gain, synth)
from ...registry import (Encoder)


class _mp3__BitWriter:
    """MSB-first битрайтер в bytearray. Зеркало _mp3_spectral._BitReader."""
    __slots__ = ('buf', 'acc', 'nbits')

    def __init__(self):
        self.buf = bytearray()
        self.acc = 0
        self.nbits = 0

    def write(self, value, n):
        """Записать n младших бит value, MSB-first."""
        if n <= 0:
            return
        value &= (1 << n) - 1
        self.acc = self.acc << n | value
        self.nbits += n
        while self.nbits >= 8:
            self.nbits -= 8
            self.buf.append(self.acc >> self.nbits & 255)
        self.acc &= (1 << self.nbits) - 1 if self.nbits else 0

    def write_bits_list(self, pairs):
        for value, n in pairs:
            self.write(value, n)

    def tell(self):
        """Текущая позиция в битах."""
        return len(self.buf) * 8 + self.nbits

    def align(self, pad=0):
        """Дополнить до границы байта битами pad (0/1). Возвращает добавлено бит."""
        if self.nbits == 0:
            return 0
        add = 8 - self.nbits
        self.write((1 << add) - 1 if pad else 0, add)
        return add

    def getvalue(self):
        """Завершить (выровнять нулями) и вернуть bytes."""
        self.align(0)
        return bytes(self.buf)

def _mp3__build_encode_tables():
    """Коды Хаффмана для записи: таблица -> {(x, y): (код, длина)}; count1 -> {значение: (код, длина)}."""
    enc = [None] * 34
    for t in range(32):
        base = 16 if 16 <= t <= 23 else (24 if t >= 24 else t)
        codes = _mp3_HUFF_CODES.get(base)
        if codes is not None:
            enc[t] = {(x, y): (cd, ln) for x, y, ln, cd in codes}
    c1 = [None] * 34
    c1[32] = {v: (cd, ln) for v, (ln, cd) in enumerate(_mp3_COUNT1_A)}
    c1[33] = {v: (cd, ln) for v, (ln, cd) in enumerate(_mp3_COUNT1_B)}
    return tuple(enc), tuple(c1)


_mp3_HUFF_ENC, _mp3_HUFFC1_ENC = _mp3__build_encode_tables()

_mp3__EPI = _emath.pi

_mp3__ANALYSIS_M = [[_emath.cos((2 * k + 1) * (i - 16) * _mp3__EPI / 64.0) for i in range(64)] for k in range(32)]

_mp3__ANALYSIS_C = [_mp3_SYNTH_WINDOW[i] / 32.0 for i in range(512)]


_mp3__FMDCT_NORM = 1.0 / 9.0

_mp3__SHORT_WIN12 = [_mp3__IMDCT_WIN[2][p] for p in range(12)]

_mp3__SHORT_NORM = 1.0 / 3.0

_mp3__SHORT_PERM = [0] * 576                 # позиция входа IMDCT -> позиция в битовом потоке (44.1 кГц)
for _b, _k in enumerate(_MP3_LAYOUT[0][_MP3_SHORT][1]):
    _mp3__SHORT_PERM[_k] = _b
del _b, _k


def _mp3__inverse_reorder(synth):
    """synthesis-порядок (выход forward-MDCT) -> bitstream-порядок (как ждёт Huffman)."""
    bit = [0.0] * 576
    perm = _mp3__SHORT_PERM
    for k in range(576):
        bit[perm[k]] = synth[k]
    return bit


class _mp3__GranuleAnalyzer:
    """Состояние анализа одного канала: PCM(576/гранулу) -> 576 коэффициентов.

    Хранит FIFO фильтрбанка (512) и overlap-буфер MDCT (пред. 18 субсэмплов на
    субполосу). block_type 0..3 (короткие -- три 12-точечных MDCT).
    """
    __slots__ = ('X', 'mdct_prev')

    def __init__(self):
        self.X = [0.0] * 512
        self.mdct_prev = [[0.0] * 18 for _ in range(32)]

    def _analysis_subband(self, pcm576):
        X = self.X
        M = _mp3__ANALYSIS_M
        C = _mp3__ANALYSIS_C
        sb = [[0.0] * 18 for _ in range(32)]
        p = 0
        for ss in range(18):
            for i in range(511, 31, -1):
                X[i] = X[i - 32]
            for i in range(32):
                X[i] = pcm576[p + 31 - i]
            p += 32
            Z = [0.0] * 64
            for i in range(64):
                s = 0.0
                s += C[i] * X[i]
                s += C[i + 64] * X[i + 64]
                s += C[i + 128] * X[i + 128]
                s += C[i + 192] * X[i + 192]
                s += C[i + 256] * X[i + 256]
                s += C[i + 320] * X[i + 320]
                s += C[i + 384] * X[i + 384]
                s += C[i + 448] * X[i + 448]
                Z[i] = s
            for k in range(32):
                mk = M[k]
                s = 0.0
                for i in range(64):
                    s += mk[i] * Z[i]
                sb[k][ss] = s
        return sb

    def analyze(self, pcm576, block_type=0):
        """PCM(576) -> 576 MDCT-коэффициентов для заданного block_type.

        block_type: 0=длинный, 1=start, 3=stop (длинный MDCT с окном типа),
        2=короткий (3 окна 12->6 + inverse reorder, без antialias).
        Состояние overlap едино (mdct_prev[k]=пред.18 субсэмплов); короткий
        берёт prev6=mdct_prev[k][12:18].
        """
        sb = self._analysis_subband(pcm576)
        for k in range(1, 32, 2):
            r = sb[k]
            for ss in range(1, 18, 2):
                r[ss] = -r[ss]
        prev = self.mdct_prev
        is_ = [0.0] * 576
        if block_type == 2:
            cos12 = _mp3__COS12
            w12 = _mp3__SHORT_WIN12
            for k in range(32):
                stream = prev[k] + sb[k]
                base = k * 18
                for i in range(3):
                    off = 6 * i + 6
                    wf = [stream[off + p] * w12[p] for p in range(12)]
                    for m in range(6):
                        s = 0.0
                        c = cos12
                        for p in range(12):
                            s += wf[p] * c[p][m]
                        is_[base + i + 3 * m] = s * _mp3__SHORT_NORM
                prev[k] = sb[k]
            is_ = _mp3__inverse_reorder(is_)
            return is_
        win = _mp3__IMDCT_WIN[block_type]
        cos = _mp3__COS36
        nrm = _mp3__FMDCT_NORM
        for k in range(32):
            frame = prev[k] + sb[k]
            wf = [frame[p2] * win[p2] for p2 in range(36)]
            base = k * 18
            for m in range(18):
                s = 0.0
                for p2 in range(36):
                    s += wf[p2] * cos[p2][m]
                is_[base + m] = s * nrm
            prev[k] = sb[k]
        for sbi in range(1, 32):
            b = 18 * sbi
            for i in range(8):
                li = b - 1 - i
                ui = b + i
                cs = _mp3__ALIAS_CS[i]
                ca = _mp3__ALIAS_CA[i]
                lo = is_[li]
                up = is_[ui]
                is_[li] = lo * cs + up * ca
                is_[ui] = up * cs - lo * ca
        return is_


def _mp3__write_header(bw, bitrate_idx, sr_idx, padding, channel_mode, mode_ext=0, version=3):
    """32-битный заголовок MPEG-1/2 L3 (без CRC). version: 3=MPEG-1, 2=MPEG-2."""
    bw.write(2047, 11)
    bw.write(version, 2)
    bw.write(1, 2)
    bw.write(1, 1)
    bw.write(bitrate_idx, 4)
    bw.write(sr_idx, 2)
    bw.write(padding, 1)
    bw.write(0, 1)
    bw.write(channel_mode, 2)
    bw.write(mode_ext, 2)
    bw.write(0, 1)
    bw.write(0, 1)
    bw.write(0, 2)


def _mp3__write_granule_si_lsf(bw, g):
    """Side-info гранулы LSF: scalefac_compress 9 бит, НЕТ бита preflag."""
    bw.write(g['part2_3_length'], 12)
    bw.write(g['big_values'], 9)
    bw.write(g['global_gain'], 8)
    bw.write(g['scalefac_compress'], 9)
    bw.write(g['window_switching'], 1)
    if g['window_switching']:
        bw.write(g['block_type'], 2)
        bw.write(g['mixed_block'], 1)
        for t in g['table_select'][:2]:
            bw.write(t, 5)
        for sg in g['subblock_gain']:
            bw.write(sg, 3)
    else:
        for t in g['table_select']:
            bw.write(t, 5)
        bw.write(g['region0_count'], 4)
        bw.write(g['region1_count'], 3)
    bw.write(g['scalefac_scale'], 1)
    bw.write(g['count1table_select'], 1)


def _mp3__write_sideinfo_lsf(bw, main_data_begin, grans, nch):
    """Side info MPEG-2 LSF (моно 9 / стерео 17 байт): 8-бит mdb, без scfsi, 1 гранула."""
    bw.write(main_data_begin, 8)
    bw.write(0, 1 if nch == 1 else 2)
    for ch in range(nch):
        _mp3__write_granule_si_lsf(bw, grans[ch])


def _mp3__write_granule_si(bw, g):
    """Side-info одной гранулы-канала (общая для моно/стерео)."""
    bw.write(g['part2_3_length'], 12)
    bw.write(g['big_values'], 9)
    bw.write(g['global_gain'], 8)
    bw.write(g['scalefac_compress'], 4)
    bw.write(g['window_switching'], 1)
    if g['window_switching']:
        bw.write(g['block_type'], 2)
        bw.write(g['mixed_block'], 1)
        for t in g['table_select'][:2]:
            bw.write(t, 5)
        for sg in g['subblock_gain']:
            bw.write(sg, 3)
    else:
        for t in g['table_select']:
            bw.write(t, 5)
        bw.write(g['region0_count'], 4)
        bw.write(g['region1_count'], 3)
    bw.write(g['preflag'], 1)
    bw.write(g['scalefac_scale'], 1)
    bw.write(g['count1table_select'], 1)


def _mp3__write_sideinfo(bw, main_data_begin, scfsi, grans2d, nch):
    """Side info MPEG-1 (моно 17 / стерео 32 байта).

    scfsi[ch][4]; grans2d[gr][ch] -- dict-гранулы; порядок gr0ch0,gr0ch1,gr1ch0,gr1ch1.
    """
    bw.write(main_data_begin, 9)
    bw.write(0, 5 if nch == 1 else 3)
    for ch in range(nch):
        for b in range(4):
            bw.write(scfsi[ch][b], 1)
    for gr in range(2):
        for ch in range(nch):
            _mp3__write_granule_si(bw, grans2d[gr][ch])


_mp3__TCAP = {}

for _t in range(32):
    if _mp3_HUFF_ENC[_t] is not None:
        _lin = _mp3_HUFF_LINBITS[_t]
        _mx = max((max(x, y) for x, y in _mp3_HUFF_ENC[_t]))
        _mp3__TCAP[_t] = _mx + ((1 << _lin) - 1 if _lin and _mx == 15 else 0)

_mp3__BIGTABLES = sorted(_mp3__TCAP, key=lambda t: (_mp3__TCAP[t], t))


def _mp3__choose_table(maxv):
    if maxv == 0:
        return 0
    for t in _mp3__BIGTABLES:
        if _mp3__TCAP[t] >= maxv:
            return t
    return 31


def _mp3__enc_pair(bw, t, x, y):
    table = _mp3_HUFF_ENC[t]
    if table is None:
        return
    lin = _mp3_HUFF_LINBITS[t]
    ax = -x if x < 0 else x
    ay = -y if y < 0 else y
    cx = 15 if ax > 15 else ax
    cy = 15 if ay > 15 else ay
    code, length = table[cx, cy]
    bw.write(code, length)
    if lin and ax >= 15:
        bw.write(ax - 15, lin)
    if ax:
        bw.write(1 if x < 0 else 0, 1)
    if lin and ay >= 15:
        bw.write(ay - 15, lin)
    if ay:
        bw.write(1 if y < 0 else 0, 1)


def _mp3__enc_quad(bw, ct, v, w, x, y):
    idx = (1 if v else 0) << 3 | (1 if w else 0) << 2 | (1 if x else 0) << 1 | (1 if y else 0)
    code, length = _mp3_HUFFC1_ENC[32 + ct][idx]
    bw.write(code, length)
    for val in (v, w, x, y):
        if val:
            bw.write(1 if val < 0 else 0, 1)


def _mp3__quad_bits(ct, v, w, x, y):
    idx = (1 if v else 0) << 3 | (1 if w else 0) << 2 | (1 if x else 0) << 1 | (1 if y else 0)
    _c, length = _mp3_HUFFC1_ENC[32 + ct][idx]
    return length + (1 if v else 0) + (1 if w else 0) + (1 if x else 0) + (1 if y else 0)


def _mp3__partition(ix):
    """ix(576 int) -> (big_values, ncount1, bv2). Разбиение big/count1/zero."""
    end = 576
    while end > 0 and ix[end - 1] == 0:
        end -= 1
    i = end
    while i > 0 and -1 <= ix[i - 1] <= 1:
        i -= 1
    bv2 = i + (i & 1)
    big_values = bv2 // 2
    count1_len = end - bv2
    if count1_len < 0:
        count1_len = 0
    ncount1 = (count1_len + 3) // 4
    if bv2 + 4 * ncount1 > 576:
        ncount1 = (576 - bv2) // 4
    return (big_values, ncount1, bv2)


def _mp3__select_regions(ix, bv2, sfreq):
    sfb = _mp3_SFB_LONG[sfreq]
    nsfb = len(sfb)
    if bv2 == 0:
        return (0, 0, [0, 0, 0], 0, 0)

    def closest(target):
        best = 1
        for i in range(1, nsfb):
            if sfb[i] <= target:
                best = i
            else:
                break
        return best
    r0i = max(1, closest(bv2 // 3))
    r1i = max(r0i + 1, closest(2 * bv2 // 3))
    region0_count = min(15, max(0, r0i - 1))
    region1_count = min(7, max(0, r1i - r0i - 1))
    i1 = min(region0_count + 1, nsfb - 1)
    i2 = min(region0_count + region1_count + 2, nsfb - 1)
    r1 = min(sfb[i1], bv2)
    r2 = min(sfb[i2], bv2)
    m0 = max((abs(ix[i]) for i in range(0, min(r1, bv2))), default=0)
    m1 = max((abs(ix[i]) for i in range(r1, min(r2, bv2))), default=0)
    m2 = max((abs(ix[i]) for i in range(r2, bv2)), default=0)
    return (region0_count, region1_count, [_mp3__choose_table(m0), _mp3__choose_table(m1), _mp3__choose_table(m2)], r1, r2)


def _mp3__encode_coeffs(bw, ix, sfreq):
    """Пишет Huffman-биты в bw. -> (bits, side-info-поля)."""
    big_values, ncount1, bv2 = _mp3__partition(ix)
    region0_count, region1_count, ts, r1, r2 = _mp3__select_regions(ix, bv2, sfreq)

    def c1cost(ct):
        b = 0
        for q in range(ncount1):
            p = bv2 + 4 * q
            b += _mp3__quad_bits(ct, ix[p], ix[p + 1], ix[p + 2], ix[p + 3])
        return b
    count1_table = 0 if c1cost(0) <= c1cost(1) else 1
    start = bw.tell()
    is_pos = 0
    while is_pos < bv2:
        t = ts[0] if is_pos < r1 else ts[1] if is_pos < r2 else ts[2]
        _mp3__enc_pair(bw, t, ix[is_pos], ix[is_pos + 1])
        is_pos += 2
    for q in range(ncount1):
        p = bv2 + 4 * q
        _mp3__enc_quad(bw, count1_table, ix[p], ix[p + 1], ix[p + 2], ix[p + 3])
    bits = bw.tell() - start
    return (bits, dict(big_values=big_values, region0_count=region0_count, region1_count=region1_count, table_select=ts, count1table_select=count1_table))


def _mp3__quantize(xr, gain):
    ix = [0] * 576
    f = 2.0 ** (-0.1875 * (gain - 210))
    for i in range(576):
        a = xr[i]
        aa = -a if a < 0 else a
        if aa > 1e-09:
            v = int(aa ** 0.75 * f + 0.0946)
            ix[i] = -v if a < 0 else v
    return ix


def _mp3__choose_gain(xr, sfreq, h, budget=3900):
    """Подбор global_gain: big_values<=288, max|ix|<=8000, биты<=budget."""
    mx = 0.0
    for v in xr:
        av = -v if v < 0 else v
        if av > mx:
            mx = av
    if mx < 1e-09:
        return (210, [0] * 576, 0, dict(big_values=0, region0_count=0, region1_count=0, table_select=[0, 0, 0], count1table_select=0))
    g = int(round(210 - _emath.log2(1500.0 / mx ** 0.75) / 0.1875))
    g = max(0, min(255, g))
    _mp3_probe = _mp3__BitWriter()
    for _ in range(140):
        h.stress(1)
        ix = _mp3__quantize(xr, g)
        big_values, ncount1, bv2 = _mp3__partition(ix)
        mxi = max((abs(v) for v in ix), default=0)
        if big_values <= 288 and mxi <= 8000:
            pb = _mp3__BitWriter()
            bits, si = _mp3__encode_coeffs(pb, ix, sfreq)
            if bits <= budget:
                return (g, ix, bits, si)
        g += 1
        if g > 255:
            g = 255
            ix = _mp3__quantize(xr, g)
            pb = _mp3__BitWriter()
            bits, si = _mp3__encode_coeffs(pb, ix, sfreq)
            return (g, ix, bits, si)
    ix = _mp3__quantize(xr, g)
    pb = _mp3__BitWriter()
    bits, si = _mp3__encode_coeffs(pb, ix, sfreq)
    return (g, ix, bits, si)


_mp3__P23_MAX = 4095

_mp3__BR_IDX = {32: 1, 40: 2, 48: 3, 56: 4, 64: 5, 80: 6, 96: 7, 112: 8, 128: 9, 160: 10, 192: 11, 224: 12, 256: 13, 320: 14}

_mp3__VBR_THR = [1.0, 1.6, 2.5, 4.0, 6.3, 10.0, 16.0, 25.0, 40.0, 63.0]

_mp3__BR_IDX_V2 = {8: 1, 16: 2, 24: 3, 32: 4, 40: 5, 48: 6, 56: 7, 64: 8, 80: 9, 96: 10, 112: 11, 128: 12, 144: 13, 160: 14}

_mp3__SR_IDX_V2 = {22050: 0, 24000: 1, 16000: 2}

_mp3__SF_IDX_ENC = {44100: 0, 48000: 1, 32000: 2, 22050: 3, 24000: 4, 16000: 5}


def _mp3__detect_attack(pcm576, prev_e, ratio=3.0):
    """Детектор транзиента: резкий рост энергии по сегментам (с контекстом
    предыдущей гранулы). Возвращает (есть_атака, энергия_последнего_сегмента)."""
    segs = [1e-09] * 9
    for s in range(9):
        a = 0.0
        base = s * 64
        for i in range(64):
            v = pcm576[base + i]
            a += v * v
        segs[s] += a
    chain = [prev_e] + segs
    attack = False
    for s in range(1, 10):
        if chain[s] > chain[s - 1] * ratio:
            attack = True
            break
    return (attack, segs[-1])


def _mp3__decide_block_types(pcm, ngran, h, ratio=3.0):
    """PCM -> block_type на гранулу. Детект атаки, затем валидная
    последовательность: одиночная длинная между короткими -> короткая;
    long(0) перед короткой -> start(1); long после короткой -> stop(3).
    Короткая на грануле 0 -> длинная (нет места для start)."""
    ws = [False] * ngran
    pe = 1e-09
    for g in range(ngran):
        h.stress(1)
        a, pe = _mp3__detect_attack(pcm[g * 576:(g + 1) * 576], pe, ratio)
        ws[g] = a
    for g in range(1, ngran - 1):
        if not ws[g] and ws[g - 1] and ws[g + 1]:
            ws[g] = True
    bt = [0] * ngran
    for g in range(ngran):
        if ws[g]:
            bt[g] = 2
        elif g + 1 < ngran and ws[g + 1]:
            bt[g] = 1
        elif g > 0 and ws[g - 1]:
            bt[g] = 3
    if bt and bt[0] == 2:
        bt[0] = 0
    return bt


def _mp3__encode_coeffs_short(bw, ix):
    """Кодирование коэфф. window_switching-блока: регионы r1=36/r2=576 фикс,
    2 table_select (как требует декодер для block_type 1/2/3)."""
    big_values, ncount1, bv2 = _mp3__partition(ix)
    r1 = 36 if bv2 > 36 else bv2
    m0 = max((abs(ix[i]) for i in range(0, min(r1, bv2))), default=0)
    m1 = max((abs(ix[i]) for i in range(r1, bv2)), default=0)
    ts = [_mp3__choose_table(m0), _mp3__choose_table(m1), 0]

    def c1cost(ct):
        b = 0
        for q in range(ncount1):
            p = bv2 + 4 * q
            b += _mp3__quad_bits(ct, ix[p], ix[p + 1], ix[p + 2], ix[p + 3])
        return b
    count1_table = 0 if c1cost(0) <= c1cost(1) else 1
    start = bw.tell()
    is_pos = 0
    while is_pos < bv2:
        t = ts[0] if is_pos < r1 else ts[1]
        _mp3__enc_pair(bw, t, ix[is_pos], ix[is_pos + 1])
        is_pos += 2
    for q in range(ncount1):
        p = bv2 + 4 * q
        _mp3__enc_quad(bw, count1_table, ix[p], ix[p + 1], ix[p + 2], ix[p + 3])
    bits = bw.tell() - start
    return (bits, dict(big_values=big_values, table_select=ts, count1table_select=count1_table))


def _mp3__choose_gain_ws(xr, budget, h):
    """global_gain для window_switching-блока (кодер r1=36). Минимальный:
    один global_gain, scalefac_s=0, subblock_gain=0 (валидный короткий блок;
    per-window психо-шумоформирование -- отдельный слой)."""
    mx = 0.0
    for v in xr:
        av = -v if v < 0 else v
        if av > mx:
            mx = av
    if mx < 1e-09:
        return (210, [0] * 576, dict(big_values=0, table_select=[0, 0, 0], count1table_select=0))
    g = int(round(210 - _emath.log2(1500.0 / mx ** 0.75) / 0.1875))
    g = max(0, min(255, g))
    for _ in range(140):
        h.stress(1)
        ix = _mp3__quantize(xr, g)
        big_values, ncount1, bv2 = _mp3__partition(ix)
        mxi = max((abs(v) for v in ix), default=0)
        if big_values <= 288 and mxi <= 8000:
            pb = _mp3__BitWriter()
            bits, si = _mp3__encode_coeffs_short(pb, ix)
            if bits <= budget:
                return (g, ix, si)
        g += 1
        if g > 255:
            break
    g = min(255, g)
    ix = _mp3__quantize(xr, g)
    pb = _mp3__BitWriter()
    bits, si = _mp3__encode_coeffs_short(pb, ix)
    return (g, ix, si)


def _mp3__build_short_posmap(sfreq):
    """Позиция в bitstream-раскладке коротких -> (sfb, win). sfb-major, потом окно,
    потом коэфф (как читает декодер в _requantize non-mixed short)."""
    sb = _mp3_SFB_SHORT[sfreq]
    pm = []
    for sfb in range(13):
        wl = sb[sfb + 1] - sb[sfb]
        for win in range(3):
            for _ in range(wl):
                pm.append((sfb, win))
    return pm

_mp3__SHORT_POSMAP0 = _mp3__build_short_posmap(0)


def _mp3__short_threshold(xr, posmap):
    """xr(576) -> (порог[13][3], энергия[13][3]) на (sfb, win). SFM-тональность в
    MDCT-домене (без FFT): smr 6..29 дБ, маскёр = энергия своей полосы/окна."""
    e = [[0.0] * 3 for _ in range(13)]
    coeffs = [[[] for _ in range(3)] for _ in range(13)]
    for i in range(576):
        sfb, win = posmap[i]
        v = xr[i]
        e[sfb][win] += v * v
        coeffs[sfb][win].append(v)
    thr = [[1e-12] * 3 for _ in range(13)]
    for sfb in range(13):
        for win in range(3):
            cs = coeffs[sfb][win]
            n = len(cs)
            if n == 0 or e[sfb][win] < 1e-12:
                continue
            ssum = 0.0
            logs = 0.0
            for v in cs:
                p = v * v + 1e-12
                ssum += p
                logs += _emath.log(p)
            sfm = _emath.exp(logs / n) / (ssum / n)
            ton = 1.0 - sfm
            ton = 0.0 if ton < 0.0 else 1.0 if ton > 1.0 else ton
            smr_db = 29.0 * ton + 6.0 * (1.0 - ton)
            thr[sfb][win] = e[sfb][win] * 10.0 ** (-smr_db / 10.0)
    return (thr, e)


def _mp3__quantize_short_sf(xr, gain, scalefac_s, sf_mult, posmap):
    """Квант коротких со scalefac_s: коэфф полосы/окна масштабируется
    2^(0.75·sf_mult·scalefac_s[sfb][win]) (инверсия множителя requant)."""
    f = 2.0 ** (-0.1875 * (gain - 210))
    ix = [0] * 576
    for i in range(576):
        sfb, win = posmap[i]
        v = xr[i]
        av = -v if v < 0 else v
        sc = 2.0 ** (0.75 * sf_mult * scalefac_s[sfb][win])
        q = int(av ** 0.75 * sc * f + 0.0946)
        if q > _mp3__P23_MAX:
            q = _mp3__P23_MAX
        ix[i] = -q if v < 0 else q
    return ix


def _mp3__requant_short_sf(ix, gain, scalefac_s, sf_mult, posmap):
    """Обратное (как _rq_short, subblock_gain=0) -> xr_dec для оценки шума."""
    g2 = 2.0 ** (0.25 * (gain - 210))
    xrq = [0.0] * 576
    for i in range(576):
        sfb, win = posmap[i]
        t1 = 2.0 ** (-(sf_mult * scalefac_s[sfb][win]))
        v = ix[i]
        av = -v if v < 0 else v
        p = av ** (4.0 / 3.0)
        xrq[i] = -(t1 * g2 * p) if v < 0 else t1 * g2 * p
    return xrq


def _mp3__slen_for(m):
    return 0 if m == 0 else 1 if m < 2 else 2 if m < 4 else 3 if m < 8 else 4


def _mp3__choose_compress_short(scalefac_s):
    """scalefac_s -> (compress_idx, slen1, slen2). slen1=sfb0-5, slen2=sfb6-11."""
    m1 = 0
    m2 = 0
    for sfb in range(6):
        for win in range(3):
            if scalefac_s[sfb][win] > m1:
                m1 = scalefac_s[sfb][win]
    for sfb in range(6, 12):
        for win in range(3):
            if scalefac_s[sfb][win] > m2:
                m2 = scalefac_s[sfb][win]
    l1 = _mp3__slen_for(m1)
    l2 = _mp3__slen_for(m2)
    best = None
    for idx, (a, b) in enumerate(_mp3_SLEN):
        if a >= l1 and b >= l2:
            cost = a + b
            if best is None or cost < best[0]:
                best = (cost, idx, a, b)
    if best is None:
        return (0, 0, 0)
    return (best[1], best[2], best[3])


def _mp3__write_scalefactors_short(md, scalefac_s, slen1, slen2):
    """Запись scalefac_s: sfb 0-5 (slen1) ×3 окна, sfb 6-11 (slen2) ×3 окна."""
    for sfb in range(6):
        for win in range(3):
            if slen1:
                md.write(scalefac_s[sfb][win], slen1)
    for sfb in range(6, 12):
        for win in range(3):
            if slen2:
                md.write(scalefac_s[sfb][win], slen2)


def _mp3__inner_gain_short(xr, scalefac_s, sf_mult, budget, h, posmap):
    """Минимальный global_gain: short-huffman <= budget, bv<=288, max|ix|<=8000."""
    mx = 0.0
    for v in xr:
        av = -v if v < 0 else v
        if av > mx:
            mx = av
    g = 210 if mx < 1e-09 else int(round(210 - _emath.log2(1500.0 / mx ** 0.75) / 0.1875))
    g = max(0, min(255, g))
    for _ in range(140):
        h.stress(1)
        ix = _mp3__quantize_short_sf(xr, g, scalefac_s, sf_mult, posmap)
        bv, nc, bv2 = _mp3__partition(ix)
        mxi = max((abs(v) for v in ix), default=0)
        if bv <= 288 and mxi <= 8000:
            pb = _mp3__BitWriter()
            bits, si = _mp3__encode_coeffs_short(pb, ix)
            if bits <= budget:
                return (g, ix, bits, si)
        g += 1
        if g > 255:
            break
    g = min(255, g)
    ix = _mp3__quantize_short_sf(xr, g, scalefac_s, sf_mult, posmap)
    pb = _mp3__BitWriter()
    bits, si = _mp3__encode_coeffs_short(pb, ix)
    return (g, ix, bits, si)


def _mp3__encode_granule_psy_short(xr, h, budget, posmap, max_outer=20):
    """Короткий аналог _encode_granule_psy: пер-(sfb,win) шумоформирование через
    scalefac_s. sf_mult=0.5 (scalefac_scale=0). Возвращает dict как длинный путь."""
    thr, e = _mp3__short_threshold(xr, posmap)
    scalefac_s = [[0] * 3 for _ in range(13)]
    sf_mult = 0.5
    best = None
    for _outer in range(max_outer):
        h.stress(1)
        cidx, l1, l2 = _mp3__choose_compress_short(scalefac_s)
        scf_bits = 18 * l1 + 18 * l2
        gain, ix, hbits, si = _mp3__inner_gain_short(xr, scalefac_s, sf_mult, budget - scf_bits, h, posmap)
        xrq = _mp3__requant_short_sf(ix, gain, scalefac_s, sf_mult, posmap)
        ns = [[0.0] * 3 for _ in range(13)]
        for i in range(576):
            sfb, win = posmap[i]
            d = xr[i] - xrq[i]
            ns[sfb][win] += d * d
        over = []
        score = 0.0
        for sfb in range(12):
            for win in range(3):
                if ns[sfb][win] > thr[sfb][win]:
                    score += ns[sfb][win] - thr[sfb][win]
                    if e[sfb][win] > 1e-09:
                        over.append((sfb, win))
        if best is None or score < best['score']:
            best = dict(score=score, gain=gain, ix=ix, scalefac_s=[row[:] for row in scalefac_s], compress=cidx, si=si, scf_bits=scf_bits, huff_bits=hbits)
        if not over:
            break
        amp = False
        for sfb, win in over:
            cap = 15 if sfb < 6 else 7
            if scalefac_s[sfb][win] < cap:
                scalefac_s[sfb][win] += 1
                amp = True
        if not amp:
            break
    return best


def _mp3__encode_granule_to(md, xr, bt, budget, h, psy, pcm_ch, gidx, npcm, sfreq, thr_scale=1.0, vbr=False, short_shaping=False):
    """Кодирует одну гранулу-канал в md, возвращает dict side-info.
    bt!=0 -> короткий кодер (window-switching); bt==0 -> длинный психо Model 2.
    thr_scale -- множитель порога для VBR (>1 -> меньше бит); vbr -- огрублять gain.
    short_shaping -- шумоформирование коротких блоков через scalefac_s (по умолчанию выкл.:
    по SNR в среднем не выигрывает)."""
    if bt == 2 and short_shaping:
        pm = _mp3__SHORT_POSMAP0 if sfreq == 0 else _mp3__build_short_posmap(sfreq)
        r = _mp3__encode_granule_psy_short(xr, h, budget, pm)
        cidx, l1, l2 = _mp3__choose_compress_short(r['scalefac_s'])
        _mp3__write_scalefactors_short(md, r['scalefac_s'], l1, l2)
        bits, si = _mp3__encode_coeffs_short(md, r['ix'])
        return dict(part2_3_length=r['scf_bits'] + bits, big_values=si['big_values'], global_gain=r['gain'], scalefac_compress=cidx, window_switching=1, block_type=2, mixed_block=0, table_select=si['table_select'], subblock_gain=[0, 0, 0], region0_count=0, region1_count=0, preflag=0, scalefac_scale=0, count1table_select=si['count1table_select'])
    if bt in (1, 2, 3):
        gain, ix, _si = _mp3__choose_gain_ws(xr, budget, h)
        bits, si = _mp3__encode_coeffs_short(md, ix)
        return dict(part2_3_length=bits, big_values=si['big_values'], global_gain=gain, scalefac_compress=0, window_switching=1, block_type=bt, mixed_block=0, table_select=si['table_select'], subblock_gain=[0, 0, 0], region0_count=0, region1_count=0, preflag=0, scalefac_scale=0, count1table_select=si['count1table_select'])
    start = gidx * 576
    if start < npcm:
        window = pcm_ch[start:start + _mp3__NFFT]
        if len(window) < _mp3__NFFT:
            window = list(window) + [0.0] * (_mp3__NFFT - len(window))
    else:
        window = [0.0] * _mp3__NFFT
    ton = psy.tonality(window)
    r = _mp3__encode_granule_psy(xr, sfreq, budget, h, ton, thr_scale=thr_scale, vbr=vbr)
    cidx, l1, l2 = _mp3__choose_compress(r['scf'])
    _mp3__write_scalefactors(md, r['scf'], l1, l2)
    scf_bits = 11 * l1 + 10 * l2
    bits, si = _mp3__encode_coeffs(md, r['ix'], sfreq)
    return dict(part2_3_length=scf_bits + bits, big_values=si['big_values'], global_gain=r['gain'], scalefac_compress=cidx, window_switching=0, block_type=0, mixed_block=0, table_select=si['table_select'], subblock_gain=[0, 0, 0], region0_count=si['region0_count'], region1_count=si['region1_count'], preflag=r['preflag'], scalefac_scale=r['scale'], count1table_select=si['count1table_select'])


def _mp3__encode_stream(channels_xr, pcm_channels, sfreq, h, block_types=None, channel_mode=3, mode_ext=0, joint=False, force_intensity=False, bitrate_kbps=320, vbr_q=None, short_shaping=False):
    """Все гранулы (1-2 канала) -> MP3-байты через bit reservoir (CBR).

    channels_xr[ch] -- список xr-гранул канала; pcm_channels[ch] -- PCM канала
    (для FFT психомодели). main_data всех кадров -- единый поток M; кадр N кладётся
    по gstart = N*slot - main_data_begin[N]. Гранулы кадра: gr0ch0,gr0ch1,gr1ch0,...
    slot = 1044 - 4 - side_info (моно 17 / стерео 32).
    """
    nch = len(channels_xr)
    ngran = len(channels_xr[0])
    if ngran % 2:
        for ch in range(nch):
            channels_xr[ch] = list(channels_xr[ch]) + [[0.0] * 576]
        block_types = list(block_types) + [0]
        ngran += 1
    nframes = ngran // 2
    sideinfo_len = 17 if nch == 1 else 32
    fl_base = 144 * bitrate_kbps * 1000 // 44100
    rem = 144 * bitrate_kbps * 1000 % 44100
    bitrate_idx = _mp3__BR_IDX[bitrate_kbps]
    thr_scale = _mp3__VBR_THR[max(0, min(9, vbr_q))] if vbr_q is not None else 1.0
    slot320 = 144 * 320 * 1000 // 44100 - 4 - sideinfo_len
    vbr_slots = sorted(((144 * br * 1000 // 44100 - 4 - sideinfo_len, idx) for br, idx in _mp3__BR_IDX.items()))
    npcm = [len(p) for p in pcm_channels]
    psy = [_mp3__PsyModel() for _ in range(nch)]
    M = bytearray()
    sideinfos = []
    reservoir = 0
    pad_acc = 0
    main_base = 0
    for fr in range(nframes):
        mdb = reservoir if reservoir < 511 else 511
        gstart = main_base - mdb
        if vbr_q is None:
            pad_acc += rem
            if pad_acc >= 44100:
                padding = 1
                pad_acc -= 44100
            else:
                padding = 0
            slot = fl_base + padding - 4 - sideinfo_len
            avail_bits = (slot + mdb) * 8
        else:
            padding = 0
            avail_bits = (slot320 + mdb) * 8
        md = _mp3__BitWriter()
        grans2d = [[None] * nch for _ in range(2)]
        use_int = False
        if force_intensity and nch == 2:
            bt0 = block_types[2 * fr] if block_types and 2 * fr < len(block_types) else 0
            bt1 = block_types[2 * fr + 1] if block_types and 2 * fr + 1 < len(block_types) else 0
            use_int = bt0 == 0 and bt1 == 0
        use_ms = False
        if not use_int and joint and (nch == 2):
            use_ms = _mp3__decide_ms(channels_xr[0], channels_xr[1], 2 * fr)
        mode_ext_fr = 1 if use_int else 2 if use_ms else 0
        used = 0
        units = 2 * nch
        done = 0
        for gi in range(2):
            gidx = 2 * fr + gi
            bt = block_types[gidx] if block_types and gidx < len(block_types) else 0
            if use_int:
                L = channels_xr[0][gidx]
                R = channels_xr[1][gidx]
                Lc, ipos = _mp3__intensity_transform(L, R, _mp3__INT_START_BAND)
                budget = (avail_bits - used) // (units - done)
                if budget > _mp3__P23_MAX:
                    budget = _mp3__P23_MAX
                gdL = _mp3__encode_granule_to(md, Lc, 0, budget, h, psy[0], pcm_channels[0], gidx, npcm[0], sfreq, thr_scale, vbr_q is not None, short_shaping)
                used += gdL['part2_3_length']
                grans2d[gi][0] = gdL
                done += 1
                budget = (avail_bits - used) // (units - done)
                if budget > _mp3__P23_MAX:
                    budget = _mp3__P23_MAX
                gR, _ix, _b, _si = _mp3__choose_gain(R, 0, h, budget)
                bitsR, siR = _mp3__encode_R_intensity(md, R, _mp3__INT_START_BAND, gR, ipos)
                used += bitsR
                grans2d[gi][1] = dict(part2_3_length=bitsR, big_values=siR['big_values'], global_gain=gR, scalefac_compress=3, window_switching=0, block_type=0, mixed_block=0, table_select=siR['table_select'], subblock_gain=[0, 0, 0], region0_count=siR['region0_count'], region1_count=siR['region1_count'], preflag=0, scalefac_scale=0, count1table_select=siR['count1table_select'])
                done += 1
                continue
            if use_ms:
                L = channels_xr[0][gidx]
                R = channels_xr[1][gidx]
                frame_xr = ([(L[i] + R[i]) * _mp3__INV_SQRT2 for i in range(576)], [(L[i] - R[i]) * _mp3__INV_SQRT2 for i in range(576)])
            else:
                frame_xr = [channels_xr[ch][gidx] for ch in range(nch)]
            for ch in range(nch):
                budget = (avail_bits - used) // (units - done)
                if budget > _mp3__P23_MAX:
                    budget = _mp3__P23_MAX
                gd = _mp3__encode_granule_to(md, frame_xr[ch], bt, budget, h, psy[ch], pcm_channels[ch], gidx, npcm[ch], sfreq, thr_scale, vbr_q is not None, short_shaping)
                used += gd['part2_3_length']
                grans2d[gi][ch] = gd
                done += 1
        blob = md.getvalue()
        if vbr_q is None:
            bidx_fr = bitrate_idx
            slot_fr = slot
            pad_fr = padding
        else:
            need = len(blob)
            bidx_fr = 14
            slot_fr = slot320
            for sl, idx in vbr_slots:
                if sl + mdb >= need:
                    bidx_fr = idx
                    slot_fr = sl
                    break
            pad_fr = 0
        end = gstart + len(blob)
        if len(M) < end:
            M.extend(b'\x00' * (end - len(M)))
        M[gstart:end] = blob
        reservoir = mdb + slot_fr - len(blob)
        sideinfos.append((mdb, grans2d, mode_ext_fr, slot_fr, pad_fr, main_base, bidx_fr))
        main_base += slot_fr
    total = main_base
    if len(M) < total:
        M.extend(b'\x00' * (total - len(M)))
    scfsi = [[0, 0, 0, 0] for _ in range(nch)]
    out = bytearray()
    for fr in range(nframes):
        mdb, grans2d, mode_ext_fr, slot, padding, fstart, bidx_fr = sideinfos[fr]
        hb = _mp3__BitWriter()
        _mp3__write_header(hb, bidx_fr, 0, padding, channel_mode, mode_ext_fr if joint else mode_ext)
        sb = _mp3__BitWriter()
        _mp3__write_sideinfo(sb, mdb, scfsi, grans2d, nch)
        out += hb.getvalue() + sb.getvalue() + bytes(M[fstart:fstart + slot])
    return bytes(out)


def _mp3__encode_stream_lsf(channels_xr, pcm_channels, sfreq, sample_rate, sr_idx, h, bitrate_kbps, channel_mode):
    """MPEG-2 LSF (22050/24000/16000): 1 гранула/кадр, side_info 9/17, sf=0.

    Первый LSF-энкодер: длинные блоки, scalefac_compress=0 (нулевые slen -> 0 бит
    scalefactor'ов), опора на global_gain. frame_len=(72·kbps·1000)//sr+pad.
    Резервуар на 8-бит main_data_begin (макс 255). channel_mode: 3=моно, 0=стерео L/R.
    """
    nch = len(channels_xr)
    nframes = len(channels_xr[0])
    sideinfo_len = 9 if nch == 1 else 17
    fl_base = 72 * bitrate_kbps * 1000 // sample_rate
    rem = 72 * bitrate_kbps * 1000 % sample_rate
    bitrate_idx = _mp3__BR_IDX_V2[bitrate_kbps]
    M = bytearray()
    sideinfos = []
    reservoir = 0
    pad_acc = 0
    main_base = 0
    for fr in range(nframes):
        pad_acc += rem
        if pad_acc >= sample_rate:
            padding = 1
            pad_acc -= sample_rate
        else:
            padding = 0
        slot = fl_base + padding - 4 - sideinfo_len
        mdb = reservoir if reservoir < 255 else 255
        gstart = main_base - mdb
        avail_bits = (slot + mdb) * 8
        md = _mp3__BitWriter()
        grans = [None] * nch
        used = 0
        for ch in range(nch):
            xr = channels_xr[ch][fr]
            budget = (avail_bits - used) // (nch - ch)
            if budget > _mp3__P23_MAX:
                budget = _mp3__P23_MAX
            g, ix, _bits, _si = _mp3__choose_gain(xr, sfreq, h, budget)
            bits, si = _mp3__encode_coeffs(md, ix, sfreq)
            used += bits
            grans[ch] = dict(part2_3_length=bits, big_values=si['big_values'], global_gain=g, scalefac_compress=0, window_switching=0, block_type=0, mixed_block=0, table_select=si['table_select'], subblock_gain=[0, 0, 0], region0_count=si['region0_count'], region1_count=si['region1_count'], preflag=0, scalefac_scale=0, count1table_select=si['count1table_select'])
        blob = md.getvalue()
        end = gstart + len(blob)
        if len(M) < end:
            M.extend(b'\x00' * (end - len(M)))
        M[gstart:end] = blob
        reservoir = mdb + slot - len(blob)
        sideinfos.append((mdb, grans, slot, padding, main_base))
        main_base += slot
    if len(M) < main_base:
        M.extend(b'\x00' * (main_base - len(M)))
    out = bytearray()
    for fr in range(nframes):
        mdb, grans, slot, padding, fstart = sideinfos[fr]
        hb = _mp3__BitWriter()
        _mp3__write_header(hb, bitrate_idx, sr_idx, padding, channel_mode, 0, version=2)
        sb = _mp3__BitWriter()
        _mp3__write_sideinfo_lsf(sb, mdb, grans, nch)
        out += hb.getvalue() + sb.getvalue() + bytes(M[fstart:fstart + slot])
    return bytes(out)


def _mp3__decide_ms(xr_L, xr_R, gidx):
    """M/S выгоден при коррелированных каналах: энергия side (L-R) много меньше
    энергии mid (L+R). Решение на 2 гранулы кадра."""
    em = 0.0
    es = 0.0
    for g in (gidx, gidx + 1):
        if g >= len(xr_L):
            break
        L = xr_L[g]
        R = xr_R[g]
        for i in range(576):
            s = L[i] - R[i]
            m = L[i] + R[i]
            es += s * s
            em += m * m
    return es < 0.8 * em

_mp3__INT_START_BAND = 11

_mp3__INT_LFRAC = [_MP3_INTENSITY_K1[p][0] ** 2 / (_MP3_INTENSITY_K1[p][0] ** 2 + _MP3_INTENSITY_K1[p][1] ** 2) for p in range(7)]


def _mp3__intensity_transform(xrL, xrR, start_band):
    """ВЧ-полосы (>=start_band): L_coded несёт суммарную энергию, R зануляется,
    позиция кодирует L/R-баланс. Энергосохраняюще: L_dec²+R_dec²=L²+R².
    Возвращает (L_coded[576], positions[21])."""
    L = list(xrL)
    pos = [0] * 21
    boundaries = _mp3_SFB_LONG[0]
    for b in range(start_band, 21):
        lo = boundaries[b]
        hi = boundaries[b + 1]
        eL = 0.0
        eR = 0.0
        for i in range(lo, hi):
            eL += xrL[i] * xrL[i]
            eR += xrR[i] * xrR[i]
        if eL + eR < 1e-12:
            pos[b] = 3
            continue
        frac = eL / (eL + eR)
        p = 0
        best = 9.0
        for q in range(7):
            d = _mp3__INT_LFRAC[q] - frac
            if d < 0:
                d = -d
            if d < best:
                best = d
                p = q
        pos[b] = p
        kl, kr = _MP3_INTENSITY_K1[p]
        nrm = kl * kl + kr * kr
        if nrm < 1e-12:
            continue
        for i in range(lo, hi):
            mag = ((xrL[i] * xrL[i] + xrR[i] * xrR[i]) / nrm) ** 0.5
            al = xrL[i] if xrL[i] >= 0 else -xrL[i]
            ar = xrR[i] if xrR[i] >= 0 else -xrR[i]
            dom = xrL[i] if al >= ar else xrR[i]
            L[i] = mag if dom >= 0 else -mag
    return (L, pos)


def _mp3__encode_R_intensity(md, xrR, start_band, gain, pos):
    """R-канал intensity: коэфф ниже start_band, нули выше; scalefactor'ы полос
    11-20 = позиции (scalefac_compress=3 -> slen1=0/slen2=3)."""
    ix = _mp3__quantize(xrR, gain)
    for i in range(_mp3_SFB_LONG[0][start_band], 576):
        ix[i] = 0
    for b in range(11, 21):
        md.write(pos[b] & 7, 3)
    scf_bits = 10 * 3
    bits, si = _mp3__encode_coeffs(md, ix, 0)
    return (scf_bits + bits, si)


def _mp3_encode(sound, options=None, limits=DEFAULT, state=None):
    """Sound -> MP3 Layer III. Моно или стерео; 44100 Гц (MPEG-1) или 22050/24000/16000 Гц (MPEG-2).
    options: bitrate (кбит/с из таблицы версии; по умолчанию 320 для MPEG-1, 128/64 для MPEG-2
    стерео/моно), vbr (0..9, только MPEG-1), intensity (bool: принудительное intensity-стерео),
    short_shaping (bool). Стерео MPEG-1 -- joint (M/S по решению кодера); MPEG-2 -- L/R, длинные блоки.
    """
    options = options or {}
    if not isinstance(options, dict):
        raise ArgumentError('MP3 encode: options must be a dict')
    for key in ('bitrate', 'vbr'):
        v = options.get(key)
        if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
            raise ArgumentError('MP3 encode: %s must be an int' % key)
    nch = sound.track_count
    if nch not in (1, 2):
        raise UnsupportedError('MP3 encode: only mono (1) or stereo (2 channels)')
    h = beast(state, limits)
    h.touch('encode')
    import struct as _struct
    rate = sound.tracks[0].sample_rate
    is_lsf = rate in _mp3__SR_IDX_V2
    if rate != 44100 and (not is_lsf):
        raise UnsupportedError('MP3 encode: sample rate %d is not supported (44100 / 22050 / 24000 / 16000)' % rate)
    sfreq = _mp3__SF_IDX_ENC[rate]
    pcm_channels = []
    for ch in range(nch):
        tr = sound.tracks[ch]
        if tr.sample_rate != rate:
            raise UnsupportedError('MP3 encode: channels have different sample rates')
        nsamp = len(tr.samples) // bytes_per_sample(tr.sample_format)
        h.require_shape(nch, tr.sample_rate, nsamp, tr.sample_format)
        if tr.sample_format != 's16':
            tr = convert(tr, 's16', limits)
        s16 = _struct.unpack('<%dh' % (len(tr.samples) // 2), bytes(tr.samples))
        pcm_channels.append([v / 32768.0 for v in s16])
    target = max((len(p) for p in pcm_channels))
    target += -target % 576
    for ch in range(nch):
        if len(pcm_channels[ch]) < target:
            pcm_channels[ch] = pcm_channels[ch] + [0.0] * (target - len(pcm_channels[ch]))
    ngran = target // 576
    if nch == 2:
        combined = [pcm_channels[0][i] + pcm_channels[1][i] for i in range(target)]
    else:
        combined = pcm_channels[0]
    block_types = _mp3__decide_block_types(combined, ngran, h)
    if is_lsf:
        block_types = [0] * ngran
    channels_xr = []
    for ch in range(nch):
        analyzer = _mp3__GranuleAnalyzer()
        xr_grans = []
        for g in range(ngran):
            h.stress(1)
            xr_grans.append(analyzer.analyze(pcm_channels[ch][g * 576:(g + 1) * 576], block_types[g]))
        channels_xr.append(xr_grans)
    if is_lsf:
        lbr = int(options.get('bitrate', 128 if nch == 2 else 64))
        if lbr not in _mp3__BR_IDX_V2:
            raise UnsupportedError('MP3 encode: bitrate %d is not in the MPEG-2 Layer III table' % lbr)
        cm = 3 if nch == 1 else 0
        return _mp3__encode_stream_lsf(channels_xr, pcm_channels, sfreq, rate, _mp3__SR_IDX_V2[rate], h, lbr, cm)
    br = int(options.get('bitrate', 320))
    if br not in _mp3__BR_IDX:
        raise UnsupportedError('MP3 encode: bitrate %d is not in the MPEG-1 Layer III table' % br)
    vbr_q = options.get('vbr', None)
    if vbr_q is not None:
        vbr_q = max(0, min(9, int(vbr_q)))
    short_sh = bool(options.get('short_shaping', False))
    if nch == 1:
        return _mp3__encode_stream(channels_xr, pcm_channels, 0, h, block_types, 3, 0, bitrate_kbps=br, vbr_q=vbr_q, short_shaping=short_sh)
    force_int = bool(options.get('intensity', False))
    return _mp3__encode_stream(channels_xr, pcm_channels, 0, h, block_types, 1, 0, joint=True, force_intensity=force_int, bitrate_kbps=br, vbr_q=vbr_q, short_shaping=short_sh)

_mp3__SR_HZ = 44100

_mp3__LINE_HZ = _mp3__SR_HZ / 2.0 / 576.0

_mp3__SFB_OF = [0] * 576

for _sfb in range(22):
    for _ci in range(_mp3_SFB_LONG[0][_sfb], _mp3_SFB_LONG[0][_sfb + 1]):
        _mp3__SFB_OF[_ci] = _sfb

_mp3__SFB_FC = []

_mp3__SFB_W = []

for _sfb in range(21):
    _lo = _mp3_SFB_LONG[0][_sfb]
    _hi = _mp3_SFB_LONG[0][_sfb + 1]
    _mp3__SFB_FC.append((_lo + _hi) * 0.5 * _mp3__LINE_HZ)
    _mp3__SFB_W.append(_hi - _lo)


def _mp3__hz_to_bark(f):
    return 13.0 * _emath.atan(0.00076 * f) + 3.5 * _emath.atan((f / 7500.0) ** 2)

_mp3__SFB_BARK = [_mp3__hz_to_bark(fc) for fc in _mp3__SFB_FC]


def _mp3__ath_db(f):
    f = max(f, 20.0) / 1000.0
    return 3.64 * f ** (-0.8) - 6.5 * _emath.exp(-0.6 * (f - 3.3) ** 2) + 0.001 * f ** 4

_mp3__ATH_E = [10.0 ** ((_mp3__ath_db(_mp3__SFB_FC[s]) - 60.0) / 10.0) * _mp3__SFB_W[s] for s in range(21)]


def _mp3__spread_db(bi, bj):
    dz = bi - bj
    if dz >= 0:
        return -27.0 * dz
    return 10.0 * dz

_mp3__SPREAD = [[10.0 ** (_mp3__spread_db(_mp3__SFB_BARK[i], _mp3__SFB_BARK[j]) / 10.0) for j in range(21)] for i in range(21)]


def _mp3__psy_threshold(xr, tonality=None):
    """xr(576) -> (порог[21], энергия[21]). Порог = допустимая энергия шума на SFB.

    tonality: пер-SFB тональность из Model 2 (FFT-непредсказуемость). Если None --
    фолбэк на спектральную плоскостность (SFM) в MDCT-домене (грубее на узких полосах).
    """
    e = [0.0] * 21
    for sfb in range(21):
        lo = _mp3_SFB_LONG[0][sfb]
        hi = _mp3_SFB_LONG[0][sfb + 1]
        s = 0.0
        for i in range(lo, hi):
            s += xr[i] * xr[i]
        e[sfb] = s
    if tonality is None:
        tonality = [0.0] * 21
        for sfb in range(21):
            lo = _mp3_SFB_LONG[0][sfb]
            hi = _mp3_SFB_LONG[0][sfb + 1]
            n = hi - lo
            ssum = 0.0
            logs = 0.0
            for i in range(lo, hi):
                p = xr[i] * xr[i] + 1e-12
                ssum += p
                logs += _emath.log(p)
            sfm = _emath.exp(logs / n) / (ssum / n)
            t = 1.0 - sfm
            tonality[sfb] = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
    thr = [0.0] * 21
    for sfb in range(21):
        sp = _mp3__SPREAD[sfb]
        m = 0.0
        for j in range(21):
            m += e[j] * sp[j]
        smr_db = 29.0 * tonality[sfb] + 6.0 * (1.0 - tonality[sfb])
        t = m * 10.0 ** (-smr_db / 10.0)
        thr[sfb] = t if t > _mp3__ATH_E[sfb] else _mp3__ATH_E[sfb]
    return (thr, e)


def _mp3__choose_compress(scf):
    """scf[21] -> (compress_idx, slen1, slen2). Минимальная стоимость, покрывающая scf."""
    s1 = max((scf[s] for s in range(11)), default=0)
    s2 = max((scf[s] for s in range(11, 21)), default=0)
    need1 = 0 if s1 == 0 else s1.bit_length()
    need2 = 0 if s2 == 0 else s2.bit_length()
    best = None
    for idx, (l1, l2) in enumerate(_mp3_SLEN):
        if l1 >= need1 and l2 >= need2:
            cost = 11 * l1 + 10 * l2
            if best is None or cost < best[1]:
                best = (idx, cost, l1, l2)
    if best is None:
        return (13, 63, 3, 3)
    return (best[0], best[2], best[3])


def _mp3__quantize_sf(xr, gain, scf, scale, preflag):
    sf_mult = 1.0 if scale else 0.5
    f = 2.0 ** (-0.1875 * (gain - 210))
    ix = [0] * 576
    for i in range(576):
        a = xr[i]
        aa = -a if a < 0 else a
        if aa <= 1e-09:
            continue
        sfb = _mp3__SFB_OF[i]
        if sfb < 21:
            aa *= 2.0 ** (sf_mult * (scf[sfb] + preflag * _mp3_PRETAB[sfb]))
        v = int(aa ** 0.75 * f + 0.0946)
        ix[i] = -v if a < 0 else v
    return ix


def _mp3__requant_sf(ix, gain, scf, scale, preflag):
    sf_mult = 1.0 if scale else 0.5
    t2 = 2.0 ** (0.25 * (gain - 210))
    xr = [0.0] * 576
    for i in range(576):
        v = ix[i]
        if v == 0:
            continue
        sfb = _mp3__SFB_OF[i]
        t1 = 2.0 ** (-(sf_mult * (scf[sfb] + preflag * _mp3_PRETAB[sfb]))) if sfb < 21 else 1.0
        av = -v if v < 0 else v
        m = t1 * t2 * av ** (4.0 / 3.0)
        xr[i] = -m if v < 0 else m
    return xr


def _mp3__inner_gain(xr, scf, scale, preflag, sfreq, budget, h):
    """Минимальный global_gain: huffman-биты<=budget, big_values<=288, max|ix|<=8000."""
    mx = 0.0
    for v in xr:
        av = -v if v < 0 else v
        if av > mx:
            mx = av
    g = 210 if mx < 1e-09 else int(round(210 - _emath.log2(1500.0 / mx ** 0.75) / 0.1875))
    g = max(0, min(255, g))
    for _ in range(150):
        h.stress(1)
        ix = _mp3__quantize_sf(xr, g, scf, scale, preflag)
        bv, nc, bv2 = _mp3__partition(ix)
        mxi = max((abs(v) for v in ix), default=0)
        if bv <= 288 and mxi <= 8000:
            pb = _mp3__BitWriter()
            bits, si = _mp3__encode_coeffs(pb, ix, sfreq)
            if bits <= budget:
                return (g, ix, bits, si)
        g += 1
        if g > 255:
            g = 255
            break
    ix = _mp3__quantize_sf(xr, g, scf, scale, preflag)
    pb = _mp3__BitWriter()
    bits, si = _mp3__encode_coeffs(pb, ix, sfreq)
    return (g, ix, bits, si)


def _mp3__encode_granule_psy(xr, sfreq, avail_bits, h, tonality=None, max_outer=40, thr_scale=1.0, vbr=False):
    """Внешний цикл: шумоформирование под порог маскировки через scalefactor'ы.

    tonality: пер-SFB тональность Model 2 (FFT). None -> SFM-фолбэк.
    thr_scale: множитель порога (VBR quality): >1 разрешает больше шума -> меньше бит.
    vbr: после shaping огрубить gain до максимума под порог (минимум бит, не заполнение
    бюджета).
    Возвращает dict с gain/ix/scf/scale/preflag/compress/si/scf_bits/huff_bits.
    """
    thr, e = _mp3__psy_threshold(xr, tonality)
    if thr_scale != 1.0:
        thr = [t * thr_scale for t in thr]
    scf = [0] * 21
    scale = 0
    preflag = 0
    best = None
    for _outer in range(max_outer):
        h.stress(1)
        cidx, l1, l2 = _mp3__choose_compress(scf)
        scf_bits = 11 * l1 + 10 * l2
        gain, ix, hbits, si = _mp3__inner_gain(xr, scf, scale, preflag, sfreq, avail_bits - scf_bits, h)
        xrq = _mp3__requant_sf(ix, gain, scf, scale, preflag)
        over = []
        score = 0.0
        for sfb in range(21):
            lo = _mp3_SFB_LONG[0][sfb]
            hi = _mp3_SFB_LONG[0][sfb + 1]
            ns = 0.0
            for i in range(lo, hi):
                d = xr[i] - xrq[i]
                ns += d * d
            if ns > thr[sfb]:
                score += ns - thr[sfb]
                if e[sfb] > 1e-09:
                    over.append(sfb)
        if best is None or score < best['score']:
            best = dict(score=score, gain=gain, ix=ix, scf=list(scf), scale=scale, preflag=preflag, compress=cidx, si=si, scf_bits=scf_bits, huff_bits=hbits)
        if not over:
            break
        amp = False
        for sfb in over:
            cap = 15 if sfb < 11 else 7
            if scf[sfb] < cap:
                scf[sfb] += 1
                amp = True
        if not amp:
            break
    if vbr and best is not None:
        g = best['gain']
        bscf = best['scf']
        bscale = best['scale']
        bpre = best['preflag']
        for _ in range(40):
            h.stress(1)
            g2 = g + 1
            if g2 > 255:
                break
            ix2 = _mp3__quantize_sf(xr, g2, bscf, bscale, bpre)
            bv, nc, bv2 = _mp3__partition(ix2)
            mxi = max((abs(v) for v in ix2), default=0)
            if bv > 288 or mxi > 8000:
                break
            xrq2 = _mp3__requant_sf(ix2, g2, bscf, bscale, bpre)
            over = False
            for sfb in range(21):
                lo = _mp3_SFB_LONG[0][sfb]
                hi = _mp3_SFB_LONG[0][sfb + 1]
                ns = 0.0
                for i in range(lo, hi):
                    d = xr[i] - xrq2[i]
                    ns += d * d
                if ns > thr[sfb]:
                    over = True
                    break
            if over:
                break
            pb = _mp3__BitWriter()
            hbits2, si2 = _mp3__encode_coeffs(pb, ix2, sfreq)
            best = dict(score=0.0, gain=g2, ix=ix2, scf=bscf, scale=bscale, preflag=bpre, compress=best['compress'], si=si2, scf_bits=best['scf_bits'], huff_bits=hbits2)
            g = g2
    return best


def _mp3__write_scalefactors(bw, scf, l1, l2):
    for lo, hi, slen in ((0, 6, l1), (6, 11, l1), (11, 16, l2), (16, 21, l2)):
        if slen:
            for sfb in range(lo, hi):
                bw.write(scf[sfb], slen)

_mp3__NFFT = 1024

_mp3__FFT_HZ = _mp3__SR_HZ / _mp3__NFFT

_mp3__BIN_SFB = [21] * (_mp3__NFFT // 2 + 1)

for _w in range(_mp3__NFFT // 2 + 1):
    _line = _w * _mp3__FFT_HZ / _mp3__LINE_HZ
    for _s in range(21):
        if _mp3_SFB_LONG[0][_s] <= _line < _mp3_SFB_LONG[0][_s + 1]:
            _mp3__BIN_SFB[_w] = _s
            break

_mp3__HANN = [0.5 - 0.5 * _emath.cos(2.0 * _emath.pi * _i / (_mp3__NFFT - 1)) for _i in range(_mp3__NFFT)]


class _mp3__PsyModel:
    """Model 2: пер-SFB тональность из FFT-непредсказуемости (состояние = 2 кадра)."""
    __slots__ = ('r1', 'r2', 'f1', 'f2', 'have')

    def __init__(self):
        nb = _mp3__NFFT // 2 + 1
        self.r1 = [0.0] * nb
        self.r2 = [0.0] * nb
        self.f1 = [0.0] * nb
        self.f2 = [0.0] * nb
        self.have = 0

    def tonality(self, pcm1024):
        X = rfft([pcm1024[i] * _mp3__HANN[i] for i in range(_mp3__NFFT)])
        nb = len(X)
        r = [abs(x) for x in X]
        ph = [_emath.atan2(x.imag, x.real) for x in X]
        c = [1.0] * nb
        if self.have >= 2:
            r1 = self.r1
            r2 = self.r2
            f1 = self.f1
            f2 = self.f2
            for w in range(nb):
                rp = 2.0 * r1[w] - r2[w]
                fp = 2.0 * f1[w] - f2[w]
                pred = rp * _ecmath.rect(1.0, fp)
                den = r[w] + (rp if rp >= 0 else -rp)
                if den > 1e-12:
                    cv = abs(X[w] - pred) / den
                    c[w] = cv if cv < 1.0 else 1.0
        ew = [0.0] * 21
        cw = [0.0] * 21
        for w in range(nb):
            sfb = _mp3__BIN_SFB[w]
            if sfb < 21:
                p = r[w] * r[w]
                ew[sfb] += p
                cw[sfb] += p * c[w]
        tb = [0.0] * 21
        for sfb in range(21):
            cb = cw[sfb] / ew[sfb] if ew[sfb] > 1e-12 else 0.6
            t = -0.299 - 0.43 * _emath.log(cb if cb > 1e-06 else 1e-06)
            tb[sfb] = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
        self.r2 = self.r1
        self.r1 = r
        self.f2 = self.f1
        self.f1 = ph
        self.have += 1
        return tb


class Mp3Encoder(Encoder):
    name = 'mp3'

    def encode(self, sound, options=None, limits=DEFAULT, state=None):
        return _mp3_encode(sound, options or {}, limits, state=state)
