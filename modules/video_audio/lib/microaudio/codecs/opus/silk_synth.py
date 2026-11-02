# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление сигнала SILK из разобранных параметров (RFC 6716 §4.2.7-§4.2.9).

Усиления, NLSF -> LPC с ограничителями, лаги и LTP, возбуждение, синтез LTP/LPC, стерео-разворот,
ресемплинг до 48 кГц, маскировка потерь и комфортный шум -- в целых, как в нормативной реализации
(RFC 6716, приложение A). Выражения следуют правилам операторов C (§1.1): целочисленное деление --
к нулю (_cdiv), сдвиг вправо -- арифметический. При смене внутренней частоты SILK история синтеза
канала сбрасывается. RFC 8251 §6: значение вне 32 бит при расчёте обратного усиления -- фильтр
нестабилен.
"""
import math
from .silk_tables import (_SILK_NLSF_CB1_NBMB, _SILK_NLSF_CB1_WB, _SILK_NLSF_PRED_NBMB, _SILK_NLSF_PRED_WB,
                          _SILK_NLSF_PRED_SELECT_NBMB, _SILK_NLSF_PRED_SELECT_WB, _SILK_NLSF_MIN_SPACING,
                          _SILK_LSF_ORDER, _SILK_COS_Q12, _SILK_CONTOUR_CB, _SILK_LTP_TAPS, _SILK_QUANT_OFFSET_Q23,
                          _SILK_LAG_SCALE_MIN, _SILK_STEREO_W_Q13)

_SILK_RATE = {'nb': 8000, 'mb': 12000, 'wb': 16000}
_SILK_LAG_MAX = {'nb': 144, 'mb': 216, 'wb': 288}            # RFC 6716 Table 30, «Maximum Lag»
_SILK_LTP_SCALE_Q14 = (15565, 12288, 8192)                    # RFC 6716 §4.2.7.6.3


def _cdiv(a, b):
    """Целочисленное деление по правилам C (к нулю)."""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b >= 0) else -q


def _sgn(x):
    return (x > 0) - (x < 0)


def _silk_log2lin(x):
    """§4.2.7.4: приближение 2**(x/128)."""
    i = x >> 7
    f = x & 127
    return (1 << i) + (((-174 * f * (128 - f)) >> 16) + f) * ((1 << i) >> 7)


def _silk_nlsf_decode(i1, i2, wb):
    """§4.2.7.5.2-§4.2.7.5.4: стадии VQ -> NLSF_Q15 (стабилизированные)."""
    d = 16 if wb else 10
    cb1 = (_SILK_NLSF_CB1_WB if wb else _SILK_NLSF_CB1_NBMB)[i1]
    sel = (_SILK_NLSF_PRED_SELECT_WB if wb else _SILK_NLSF_PRED_SELECT_NBMB)[i1]
    lists = _SILK_NLSF_PRED_WB if wb else _SILK_NLSF_PRED_NBMB
    qstep = 9830 if wb else 11796
    res = [0] * d
    for k in range(d - 1, -1, -1):                      # §4.2.7.5.2: обратное предсказание
        pred = (res[k + 1] * lists[sel[k]][k]) >> 8 if k + 1 < d else 0
        res[k] = pred + ((((i2[k] << 10) - _sgn(i2[k]) * 102) * qstep) >> 16)
    nlsf = [0] * d
    for k in range(d):                                  # §4.2.7.5.3: веса IHMW и реконструкция
        prev = cb1[k - 1] if k > 0 else 0
        nxt = cb1[k + 1] if k + 1 < d else 256
        w2 = (_cdiv(1024, cb1[k] - prev) + _cdiv(1024, nxt - cb1[k])) << 16
        i = w2.bit_length()
        f = (w2 >> (i - 8)) & 127
        y = (32768 if i & 1 else 46214) >> ((32 - i) >> 1)
        w = y + ((213 * f * y) >> 16)
        v = (cb1[k] << 7) + _cdiv(res[k] << 14, w)
        nlsf[k] = 0 if v < 0 else (32767 if v > 32767 else v)
    _silk_nlsf_stabilize(nlsf, _SILK_NLSF_MIN_SPACING['wb' if wb else 'nbmb'])
    return nlsf


def _silk_nlsf_stabilize(n, mind):
    """§4.2.7.5.4: минимальные промежутки; до 20 мягких шагов, затем жёсткий запасной путь."""
    d = len(n)
    for _ in range(20):
        best_i = 0
        best_v = None
        for i in range(d + 1):
            lo = n[i - 1] if i > 0 else 0
            hi = n[i] if i < d else 32768
            v = hi - lo - mind[i]
            if best_v is None or v < best_v:
                best_v, best_i = v, i
        if best_v >= 0:
            return
        i = best_i
        if i == 0:
            n[0] = mind[0]
        elif i == d:
            n[d - 1] = 32768 - mind[d]
        else:
            min_c = (mind[i] >> 1) + sum(mind[:i])
            max_c = 32768 - (mind[i] >> 1) - sum(mind[i + 1:])
            c = (n[i - 1] + n[i] + 1) >> 1
            c = max(min_c, min(c, max_c))                # clamp(min, c, max): при min > max -- min
            n[i - 1] = c - (mind[i] >> 1)
            n[i] = n[i - 1] + mind[i]
    n.sort()                                            # запасной путь
    for k in range(d):
        n[k] = max(n[k], (n[k - 1] if k > 0 else 0) + mind[k])
    for k in range(d - 1, -1, -1):
        n[k] = min(n[k], (n[k + 1] if k + 1 < d else 32768) - mind[k + 1])


def _silk_nlsf_to_lpc(nlsf, wb):
    """§4.2.7.5.6-§4.2.7.5.8: NLSF -> a_Q12 с ограничением диапазона и усиления предсказания."""
    d = len(nlsf)
    order = _SILK_LSF_ORDER['wb' if wb else 'nbmb']
    c = [0] * d
    for k in range(d):
        i = nlsf[k] >> 8
        f = nlsf[k] & 255
        c[order[k]] = (_SILK_COS_Q12[i] * 256 + (_SILK_COS_Q12[i + 1] - _SILK_COS_Q12[i]) * f + 4) >> 3
    d2 = d // 2

    def poly(start):
        row = [1 << 16, -c[start]]
        for k in range(1, d2):
                ck = c[2 * k + start]
                ext = row + [row[-2]] if len(row) >= 2 else row + [0]    # симметрия: p[k][k+2] = p[k][k]
                new = []
                for j in range(k + 2):
                    a = ext[j] if j < len(ext) else 0
                    b = ext[j - 2] if j >= 2 else 0
                    m = ext[j - 1] if j >= 1 else 0
                    new.append(a + b - ((ck * m + 32768) >> 16))
                row = new
        return row
    p = poly(0)
    q = poly(1)
    pe = p + [p[-2]]                                    # значения до индекса d2 (симметрия)
    qe = q + [q[-2]]
    a32 = [0] * d
    for k in range(d2):
        qd = qe[k + 1] - qe[k]
        ps = pe[k + 1] + pe[k]
        a32[k] = -qd - ps
        a32[d - k - 1] = qd - ps
    # §4.2.7.5.7: до 10 раундов расширения полосы, затем насыщение в Q12
    for rnd in range(10):
        k = max(range(d), key=lambda x: (abs(a32[x]), -x))
        maxabs = min((abs(a32[k]) + 16) >> 5, 163838)
        if maxabs <= 32767:
            break
        sc0 = 65470 - _cdiv((maxabs - 32767) << 14, (maxabs * (k + 1)) >> 2)
        _silk_bwexpand(a32, sc0)
    else:
        for k in range(d):
            v = (a32[k] + 16) >> 5
            a32[k] = (-32768 if v < -32768 else (32767 if v > 32767 else v)) << 5
    # §4.2.7.5.8: до 16 раундов по усилению предсказания
    for rnd in range(16):
        q12 = [(v + 16) >> 5 for v in a32]
        if _silk_stable(q12):
            return q12
        _silk_bwexpand(a32, 65536 - (2 << rnd))
    return [0] * d


def _silk_bwexpand(a32, sc0):
    """§4.2.7.5.7: a[k] *= sc^(k+1) рекуррентно (второе умножение беззнаковое)."""
    sc = sc0
    for k in range(len(a32)):
        a32[k] = (a32[k] * sc) >> 16
        sc = (sc0 * sc + 32768) >> 16


def _silk_stable(a_q12):
    """§4.2.7.5.8: проверка стабильности через отражения (фиксированная точка)."""
    d = len(a_q12)
    if sum(a_q12) >= 4096:
        return False
    a = [v << 12 for v in a_q12]
    inv_gain = 1 << 30
    for k in range(d - 1, -1, -1):
        if abs(a[k]) > 16773022:
            return False
        rc = -a[k] << 7
        div = (1 << 30) - ((rc * rc) >> 32)
        inv_gain = ((inv_gain * div) >> 32) << 2
        if inv_gain < 107374:
            return False
        if k == 0:
            break
        b1 = div.bit_length()
        b2 = b1 - 16
        inv = _cdiv((1 << 29) - 1, div >> (b2 + 1))
        err = (1 << 29) - (((div << (15 - b2)) * inv) >> 16)
        gain = (inv << 16) + ((err * inv) >> 13)
        new = []
        for n in range(k):
            num = a[n] - ((a[k - n - 1] * rc + (1 << 30)) >> 31)
            v = (num * gain + (1 << (b1 - 1))) >> b1
            if v < -2147483648 or v > 2147483647:       # RFC 8251 §6: не влезает в 32 бита -- нестабилен
                return False
            new.append(v)
        a = new
    return True


def _silk_stereo_weights(idx):
    """§4.2.7.1: индексы -> (w0_Q13, w1_Q13)."""
    n, i0, i1, i2, i3 = idx
    wi0 = i0 + 3 * (n // 5)
    wi1 = i2 + 3 * (n % 5)
    W = _SILK_STEREO_W_Q13
    w1 = W[wi1] + (((W[wi1 + 1] - W[wi1]) * 6554) >> 16) * (2 * i3 + 1)
    w0 = W[wi0] + (((W[wi0 + 1] - W[wi0]) * 6554) >> 16) * (2 * i1 + 1) - w1
    return w0, w1


_SILK_RS_ALLPASS = ((1746, 14986, 39083), (6854, 25769, 55542))      # всепропускающие звенья, Q16 (чётная, нечётная фаза)
_SILK_RS_FIR = ((189, -600, 617, 30567), (117, -159, -1070, 29704), (52, 221, -2392, 28276),
                (-4, 529, -3350, 26341), (-48, 758, -3956, 23973), (-80, 905, -4235, 21254),
                (-99, 972, -4222, 18278), (-107, 967, -3957, 15143), (-103, 896, -3487, 11950),
                (-91, 773, -2865, 8798), (-71, 611, -2143, 5784), (-46, 425, -1375, 2996))   # фаз
_SILK_RS_DELAY = {'nb': 0, 'mb': 4, 'wb': 7}                            # задержка входа d


def _silk_rs_step(rate):
    """шаг позиции на удвоенной сетке."""
    h = ((rate << 15) // 48000) * 4
    while (h * 48000) >> 16 < 2 * rate:
        h += 1
    return h


def _sat16(v):
    return -32768 if v < -32768 else (32767 if v > 32767 else v)


def _rshift_round(v, s):
    """округление(v / 2^s) = (floor(v / 2^(s-1)) + 1) >> 1 (арифметические сдвиги)."""
    return ((v >> (s - 1)) + 1) >> 1


class _silk_Resampler:
    """Ресемплер SILK -> 48 кГц как в нормативной реализации RFC 6716: повышение x2 всепропускающими
    звеньями, затем 8-отводный FIR с 12 фазами; задержки -- RFC 6716 Table 54."""
    __slots__ = ('rate', 'k', 'd', 'h', 'batch', 'delay', 'ap', 'hist')

    def __init__(self, bw):
        self.rate = _SILK_RATE[bw]
        self.k = self.rate // 1000
        self.d = _SILK_RS_DELAY[bw]
        self.h = _silk_rs_step(self.rate)
        self.batch = self.rate // 100
        self.delay = [0] * self.d
        self.ap = [0] * 6
        self.hist = [0] * 8

    def copy_from(self, other):
        self.delay = list(other.delay)
        self.ap = list(other.ap)
        self.hist = list(other.hist)

    def _batch(self, x, out):
        ap = self.ap
        up = []
        for v in x:
            u = v << 10
            for chain in (0, 1):
                w = u
                for j in range(3):
                    idx = chain * 3 + j
                    c = _SILK_RS_ALLPASS[chain][j]
                    st = ap[idx]
                    dlt = w - st
                    vv = (dlt * c) >> 16 if c < 32768 else dlt + ((dlt * (c - 65536)) >> 16)
                    w_out = st + vv
                    ap[idx] = w + vv
                    w = w_out
                up.append(_sat16(_rshift_round(w, 10)))
        B = self.hist + up
        n = len(x)
        p = 0
        lim = n << 17
        h = self.h
        F = _SILK_RS_FIR
        while p < lim:
            i = p >> 16
            ph = ((p & 0xFFFF) * 12) >> 16
            f0 = F[ph]
            f1 = F[11 - ph]
            acc = (B[i] * f0[0] + B[i + 1] * f0[1] + B[i + 2] * f0[2] + B[i + 3] * f0[3] +
                   B[i + 4] * f1[3] + B[i + 5] * f1[2] + B[i + 6] * f1[1] + B[i + 7] * f1[0])
            out.append(_sat16(_rshift_round(acc, 15)))
            p += h
        self.hist = B[2 * n:2 * n + 8]

    def process_int(self, x):
        """Кадр int16 на частоте SILK -> int16 48 кГц."""
        out = []
        k, d = self.k, self.d
        L = len(x)
        first = self.delay + x[:k - d]
        self._batch(first, out)
        rest = x[k - d:L - d] if d else x[k:]
        for o in range(0, len(rest), self.batch):
            self._batch(rest[o:o + self.batch], out)
        self.delay = x[L - d:] if d else []
        return out

    def process(self, xf):
        xi = [_sat16(int(round(v * 32768.0))) for v in xf]
        return [v / 32768.0 for v in self.process_int(xi)]


class _silk_Decoder:
    """SILK-часть декодера Opus (§4.2), целочисленная. Выход -- (левый, правый) списки float
    (шкала ±1) на 48 кГц."""

    def __init__(self):
        self.reset()

    def reset(self):
        """§4.5.2: сброс SILK."""
        self.mid = _silk_IntState()
        self.side = _silk_IntState()
        self.pw = (0, 0)                     # прошлые веса предсказателя, Q13
        self.M = [0, 0]                      # два последних mid прошлого кадра
        self.S = [0, 0]                      # два последних side
        self.was_stereo = False
        self.bw = None
        self.rs = None

    def _unmix(self, x, y, w0, w1, rate):
        """стерео-разворот в целых -> (L, R) int16, задержка 1 отсчёт относительно mid."""
        Ln = len(x)
        X = self.M + list(x)
        Y = self.S + list(y)
        self.M = [x[-2], x[-1]]
        self.S = [y[-2], y[-1]]
        T = 8 * (rate // 1000)
        dd = 65536 // T
        p0, p1 = self.pw
        d0 = _rnd(_H(w0 - p0) * _H(dd), 16)
        d1 = _rnd(_H(w1 - p1) * _H(dd), 16)
        q0, q1 = p0, p1
        for n in range(Ln):
            if n < T:
                q0 += d0
                q1 += d1
                a0, a1 = q0, q1
            else:
                a0, a1 = w0, w1
            sm = (X[n] + X[n + 2] + 2 * X[n + 1]) << 9
            sm = (Y[n + 1] << 8) + ((sm * _H(a0)) >> 16)
            sm = sm + (((X[n + 1] << 11) * _H(a1)) >> 16)
            Y[n + 1] = _sat16i(_rnd(sm, 8))
        self.pw = (w0, w1)
        Lo = [_sat16i(X[n] + Y[n]) for n in range(1, Ln + 1)]
        Ro = [_sat16i(X[n] - Y[n]) for n in range(1, Ln + 1)]
        return Lo, Ro

    def decode(self, layer, bw, stereo):
        """layer -- результат _silk_parse_layer; bw -- 'nb'|'mb'|'wb'; stereo -- стерео-кадр Opus."""
        if bw != self.bw:
            self.rs = (_silk_Resampler(bw), _silk_Resampler(bw))   # новая частота -- ресемплер заново
            self.bw = bw
        if stereo and not self.was_stereo:                          # моно -> стерео
            self.pw = (0, 0)
            self.S = [0, 0]
            self.rs[1].copy_from(self.rs[0])
        rate = _SILK_RATE[bw]
        silk_ms = layer['silk_ms']
        nfr = rate * silk_ms // 1000
        left, right = [], []
        for i in range(layer['nframes']):
            fm = layer['frames'][i][0]
            mid = _silk_synth_frame_int(self.mid, fm, bw, silk_ms)
            _silk_glue(self.mid, mid)
            if stereo:
                fs = layer['frames'][i][1]
                if fs is None:                                      # side не кодирован -> нули, side заново
                    side = [0] * nfr
                    self.side = _silk_IntState()
                else:
                    side = _silk_synth_frame_int(self.side, fs, bw, silk_ms)
                    _silk_glue(self.side, side)
                w0, w1 = _silk_stereo_weights(fm.stereo_idx)
                Lo, Ro = self._unmix(mid, side, w0, w1, rate)
                left += Lo
                right += Ro
            else:                                                   # моно -- задержка через общее M
                lo = [self.M[1]] + mid[:-1]
                self.M = [mid[-2], mid[-1]]
                left += lo
        self.was_stereo = stereo
        L48 = self.rs[0].process_int(left)
        if stereo:
            R48 = self.rs[1].process_int(right)
        else:
            self.rs[1].process_int(left)
            R48 = L48
        k = 1.0 / 32768.0
        return [v * k for v in L48], [v * k for v in R48]

    def conceal(self, n48, C):
        """PLC SILK целочисленно; стерео -- разворот с прошлыми весами."""
        if self.bw is None:
            return [[0.0] * n48 for _ in range(C)]
        rate = _SILK_RATE[self.bw]
        L = n48 * rate // 48000
        mid = _silk_plc_frame_int(self.mid, L)
        if self.was_stereo:
            side = _silk_plc_frame_int(self.side, L)
            left, right = self._unmix(mid, side, self.pw[0], self.pw[1], rate)
        else:
            left = [self.M[1]] + mid[:-1]
            self.M = [mid[-2], mid[-1]]
            right = None
        L48 = self.rs[0].process_int(left)
        if right is not None:
            R48 = self.rs[1].process_int(right)
        else:
            self.rs[1].process_int(left)
            R48 = L48
        k = 1.0 / 32768.0
        o = [[v * k for v in L48], [v * k for v in R48]]
        if C == 1:
            return [[(a + b) * 0.5 for a, b in zip(o[0], o[1])]]
        return o


# ================================================================ целочисленный синтез SILK
def _w32(x):
    x &= 0xFFFFFFFF
    return x - (1 << 32) if x & 0x80000000 else x


def _H(x):
    x &= 0xFFFF
    return x - 0x10000 if x & 0x8000 else x


def _mulH(a, b):
    return (a * _H(b)) >> 16


def _mulW(a, b):
    return _w32((a * b) >> 16)


def _rnd(a, s):
    return ((a >> (s - 1)) + 1) >> 1


def _sat16i(x):
    return -32768 if x < -32768 else (32767 if x > 32767 else x)


def _sat32(x):
    return -2147483648 if x < -2147483648 else (2147483647 if x > 2147483647 else x)


def _shl_sat(a, s):
    lo, hi = (-2147483648) >> s, 2147483647 >> s
    a = lo if a < lo else (hi if a > hi else a)
    return a << s


def _clz32(x):
    x &= 0xFFFFFFFF
    return 32 - x.bit_length()


def _inv_q(b, Q):
    """Обратная величина в фиксированной точке: ~2^Q / b (b > 0)."""
    h = _clz32(abs(b)) - 1
    n = _w32(b << h)
    i = ((2 ** 31 - 1) >> 2) // (n >> 16)
    r = i << 16
    e = _w32((2 ** 29 - _mulH(n, i)) << 3)
    r = _w32(r + ((e * i) >> 16))
    s = 61 - h - Q
    if s <= 0:
        return _shl_sat(r, -s)
    return r >> s if s < 32 else 0


def _div_q(a, b, Q):
    """Деление в фиксированной точке: ~a * 2^Q / b."""
    ha = _clz32(abs(a)) - 1
    na = _w32(a << ha)
    hb = _clz32(abs(b)) - 1
    nb = _w32(b << hb)
    i = ((2 ** 31 - 1) >> 2) // (nb >> 16)
    r = _mulH(na, i)
    na = _w32(na - _w32(((nb * r) >> 32) << 3))
    r = r + _mulH(na, i)
    s = 29 + ha - hb - Q
    if s < 0:
        return _shl_sat(r, -s)
    return r >> s if s < 32 else 0


_SILK_QOFF_Q10 = ((100, 240), (100, 240), (32, 100))           # неакт./невокализ., вокализ.


class _silk_IntState:
    """Целочисленное состояние синтеза канала."""
    __slots__ = ('rate', 'D', 'out', 'mem', 'Gp', 'exc', 'prev_lag', 'prev_type', 'loss', 'nlsf_prev', 'fresh',
                 'prev_log_gain', 'lag_prev', 'first_after_reset',
                 'p_period', 'p_B', 'p_A', 'p_S', 'p_g', 'p_len', 'p_nsub', 'p_rho', 'p_seed', 'p_conc', 'p_E',
                 'c_nlsf', 'c_G', 'c_seed', 'c_mem', 'c_exc', 'ord')

    def __init__(self):
        self.rate = None
        self.D = 320
        self.out = [0] * 640
        self.mem = [0] * 16
        self.Gp = 65536
        self.exc = [0] * 320
        self.prev_lag = 100
        self.prev_type = 0
        self.loss = 0
        self.nlsf_prev = None
        self.fresh = True
        self.prev_log_gain = None
        self.lag_prev = 0
        self.exc = [0] * 320
        self.ord = 16
        self._plc_reset(16000)
        self.p_rho = 16384
        self.p_seed = 0
        self.p_conc = False
        self.p_E = (0, 0)
        self._cng_reset(16)

    def _plc_reset(self, rate):
        L = 20 * rate // 1000
        self.p_period = (L // 2) << 8
        self.p_B = [0] * 5
        self.p_A = [0] * 16
        self.p_S = 15565
        self.p_g = (65536, 65536)
        self.p_len = 20
        self.p_nsub = 2

    def _cng_reset(self, order):
        self.c_nlsf = [(i + 1) * (32767 // (order + 1)) for i in range(order)]
        self.c_G = 0
        self.c_seed = 3176576
        self.c_mem = [0] * 16
        self.c_exc = [0] * 320

    def rate_change(self, rate):
        self.rate = rate
        self.D = 20 * rate // 1000
        self.out = [0] * (2 * self.D)
        self.mem = [0] * 16
        self.prev_lag = 100
        self.prev_type = 0
        self.fresh = True
        self.prev_log_gain = None
        self.ord = 16 if rate == 16000 else 10
        self._plc_reset(rate)
        self._cng_reset(self.ord)


def _silk_synth_frame_int(ch, p, bw, frame_ms):
    """один SILK-кадр канала -> список int16 (внутренняя частота)."""
    rate = _SILK_RATE[bw]
    if ch.rate != rate:
        ch.rate_change(rate)
    wb = bw == 'wb'
    d = 16 if wb else 10
    nsub = 4 if frame_ms == 20 else 2
    n = rate // 200
    L = nsub * n
    D = ch.D
    # усиления (RFC §4.2.7.4)
    gains = []
    prev = ch.prev_log_gain
    for kind, v in p.gain_idx:
        if kind == 'abs':
            lg = max(v, prev - 16) if prev is not None else v
        else:
            lg = max(0, min(max(2 * v - 16, prev + v - 4), 63))
        prev = lg
        gains.append(_silk_log2lin(((0x1D1C71 * lg) >> 16) + 2090))
    ch.prev_log_gain = prev
    # NLSF -> LPC
    n2 = _silk_nlsf_decode(p.nlsf_i1, p.nlsf_i2, wb)
    use_interp = frame_ms == 20 and p.interp is not None and p.interp < 4 and not ch.fresh \
        and ch.nlsf_prev is not None and len(ch.nlsf_prev) == d
    A2 = _silk_nlsf_to_lpc(n2, wb)
    A1 = A2
    if use_interp:
        n1 = [ch.nlsf_prev[k] + ((p.interp * (n2[k] - ch.nlsf_prev[k])) >> 2) for k in range(d)]
        A1 = _silk_nlsf_to_lpc(n1, wb)
    ch.nlsf_prev = n2
    # LTP-параметры
    voiced = p.signal_type == 2
    lags = taps = None
    S = 15565
    if voiced:
        scale, lag_min = _SILK_LAG_SCALE_MIN[bw]
        if p.lag_absolute:
            lag = p.lag_parts[0] * scale + p.lag_parts[1] + lag_min
        else:
            lag = ch.lag_prev + (p.lag_delta - 9)
        ch.lag_prev = lag
        cb = _SILK_CONTOUR_CB[('nb' if bw == 'nb' else 'mbwb', frame_ms)][p.contour]
        lags = [max(lag_min, min(lag + cb[k], _SILK_LAG_MAX[bw])) for k in range(nsub)]
        taps = [[t * 128 for t in _SILK_LTP_TAPS[p.periodicity][f]] for f in p.ltp_filters]
        if p.ltp_scale is not None:
            S = _SILK_LTP_SCALE_Q14[p.ltp_scale]
    # особый случай после потерь
    special = ch.loss > 0 and ch.prev_type == 2 and not voiced
    # возбуждение Q14
    off = _SILK_QOFF_Q10[p.signal_type][p.qoffset_type]
    seed = p.seed
    exc = [0] * L
    for i in range(L):
        seed = _w32(907633515 + 196314165 * seed)
        pl = p.excitation[i]
        e = pl << 14
        if e > 0:
            e -= 1280
        elif e < 0:
            e += 1280
        e += off * 16
        if seed < 0:
            e = -e
        seed = _w32(seed + pl)
        exc[i] = e
    ch.exc[:L] = exc                                     # буфер 320, хвост от прошлых кадров остаётся
    # синтез
    out = []
    ltp = [0] * (D + L)
    pp = D
    hist = ch.out                                       # последние D (и более) отсчётов выхода int16
    mem = ch.mem
    for s in range(nsub):
        A = A1 if s < 2 else A2
        G = gains[s]
        g10 = G >> 6
        v = _inv_q(G, 47)
        sub_voiced = voiced or (special and s < 2)
        if sub_voiced:
            lag_s = lags[s] if voiced else ch.prev_lag
            B = taps[s] if voiced else [0, 0, 4096, 0, 0]
            rew = s == 0 or (s == 2 and use_interp)
        else:
            rew = False
        if G != ch.Gp:
            a = _div_q(ch.Gp, G, 16)
            mem = [_mulW(a, x) for x in mem]
            if sub_voiced and not rew:
                for i in range(pp - lag_s - 2, pp):
                    ltp[i] = _mulW(a, ltp[i])
        ch.Gp = G
        res = [0] * n
        if sub_voiced:
            if rew:
                t = D - lag_s - d - 2
                seg = hist[len(hist) - D:] + (out if s == 2 else [])
                shift = 2 * n if s == 2 else 0
                lo, hi = t + shift, D + shift
                r = [0] * (hi - lo)
                for k in range(d, hi - lo):
                    x_n = seg[lo + k]
                    acc = 0
                    for j in range(d):
                        acc += seg[lo + k - 1 - j] * A[j]
                    acc = _w32((x_n << 12) - _w32(acc))
                    r[k] = _sat16i(_rnd(acc, 12))
                if s == 0:
                    v = _mulH(v, S) << 2
                for i in range(lag_s + 2):
                    ltp[pp - 1 - i] = _mulH(v, r[len(r) - 1 - i])
            for k in range(n):
                acc = 2
                base = pp - lag_s + 2
                for j in range(5):
                    acc += (ltp[base - j] * _H(B[j])) >> 16
                rr = _w32(exc[s * n + k] + acc * 2)
                ltp[pp] = _w32(rr * 2)
                pp += 1
                res[k] = rr
            last_lag = lag_s
        else:
            res = exc[s * n:(s + 1) * n]
        mem_full = mem[:]
        for k in range(n):
            acc = d >> 1
            for j in range(d):
                acc += _mulH(mem_full[-1 - j], A[j])
            y = _sat32(res[k] + _shl_sat(acc, 4))
            mem_full.append(y)
            out.append(_sat16i(_rnd(_mulW(y, g10), 8)))
        mem = mem_full[-16:]
    ch.mem = mem
    ch.out = (hist + out)[-2 * D:]
    ch.prev_type = p.signal_type
    if voiced:
        ch.prev_lag = lags[-1]
    ch.fresh = False
    # запоминание для PLC
    f_k = rate // 1000
    if voiced:
        best = 0
        per = ch.p_period
        j = 0
        while j * n < lags[-1] and j < nsub:
            m = nsub - 1 - j
            sm = sum(taps[m])
            if sm > best:
                best = sm
                per = lags[m] << 8
            j += 1
        c = best
        if best < 11469:
            c = (c * ((11469 << 10) // max(best, 1))) >> 10
        elif best > 15565:
            c = (c * ((15565 << 14) // max(best, 1))) >> 14
        ch.p_B = [0, 0, c, 0, 0]
        ch.p_period = per
    else:
        ch.p_period = (18 * f_k) << 8
        ch.p_B = [0] * 5
    ch.p_A = list(A2) + [0] * (16 - d)
    ch.p_S = S
    ch.p_g = (gains[nsub - 2], gains[nsub - 1])
    ch.p_len = n
    ch.p_nsub = nsub
    # сглаживание CNG (кадры без потерь, тип «нет голосовой активности»)
    if ch.loss == 0 and p.signal_type == 0:
        ch.c_nlsf = [ch.c_nlsf[i] + _mulH(n2[i] - ch.c_nlsf[i], 16348) for i in range(d)]
        km = max(range(nsub), key=lambda k: (gains[k], -k))
        ch.c_exc = (exc[km * n:(km + 1) * n] + ch.c_exc)[:320]
        for k in range(nsub):
            ch.c_G = ch.c_G + _mulH(gains[k] - ch.c_G, 4634)
            if _mulW(ch.c_G, 46396) > gains[k]:
                ch.c_G = gains[k]
    if ch.loss == 0:
        ch.c_mem = [0] * 16
    return out


# ================================================================ PLC и CNG SILK
def _silk_energy(x):
    """энергия со сдвигом -> (acc, sigma)."""
    n = len(x)
    sg = 31 - _clz32(n)

    def run(sh, acc):
        i = 0
        while i + 1 < n:
            t = (x[i] * x[i] + x[i + 1] * x[i + 1]) & 0xFFFFFFFF
            acc = (acc + (t >> sh)) & 0xFFFFFFFF
            i += 2
        if n & 1:
            acc = (acc + ((x[-1] * x[-1]) >> sh)) & 0xFFFFFFFF
        return acc
    acc = run(sg, n)
    sg = max(0, sg + 3 - _clz32(acc))
    return run(sg, 0), sg


def _silk_isqrt(x):
    """целочисленный корень (x > 0)."""
    if x <= 0:
        return 0
    x &= 0xFFFFFFFF
    z = _clz32(x)
    r = (24 - z) % 32
    rot = ((x >> r) | (x << (32 - r))) & 0xFFFFFFFF if r else x
    phi = rot & 127
    y = 32768 if z & 1 else 46214
    y >>= z >> 1
    return y + ((y * (213 * phi)) >> 16)


def _silk_inv_pred_gain(a_q12):
    """RFC §4.2.7.5.8 + RFC 8251 §6: обратное усиление предсказания Q30, 0 -- неустойчив."""
    d = len(a_q12)
    if sum(a_q12) >= 4096:
        return 0
    a = [v << 12 for v in a_q12]
    inv_gain = 1 << 30
    for k in range(d - 1, -1, -1):
        if abs(a[k]) > 16773022:
            return 0
        rc = -a[k] << 7
        div = (1 << 30) - ((rc * rc) >> 32)
        inv_gain = ((inv_gain * div) >> 32) << 2
        if inv_gain < 107374:
            return 0
        if k == 0:
            break
        b1 = div.bit_length()
        b2 = b1 - 16
        inv = ((1 << 29) - 1) // (div >> (b2 + 1))
        err = (1 << 29) - (((div << (15 - b2)) * inv) >> 16)
        gain = (inv << 16) + ((err * inv) >> 13)
        new = []
        for n_ in range(k):
            num = a[n_] - ((a[k - n_ - 1] * rc + (1 << 30)) >> 31)
            v = (num * gain + (1 << (b1 - 1))) >> b1
            if v < -2147483648 or v > 2147483647:
                return 0
            new.append(v)
        a = new
    return inv_gain


def _silk_bw_expand16(a, ordr):
    """Расширение полосы 0.99. Шаг множителя -- с ИСХОДНЫМ 0.99 (chi += chi*(chi0-1)); с текущим chi
    множитель возводился бы в квадрат и фильтр становился бы неустойчивым."""
    chi0 = 64881
    chi = chi0
    out = list(a)
    for i in range(ordr - 1):
        out[i] = _H(_rnd(chi * out[i], 16))
        chi = chi + _rnd(chi * (chi0 - 65536), 16)
    out[ordr - 1] = _H(_rnd(chi * out[ordr - 1], 16))
    return out


def _silk_plc_frame_int(ch, L):
    """Маскированный кадр канала с комфортным шумом -> int16 (внутренняя частота)."""
    if ch.rate is None:
        return [0] * L
    ordr = ch.ord
    D = ch.D
    f_k = ch.rate // 1000
    n = ch.rate // 200
    nsub = L // n
    c = ch.loss
    g0, g1 = ch.p_g
    h0, h1 = g0 >> 6, g1 >> 6
    # 1. энергии двух последних подкадров возбуждения (текущая разметка)
    en = []
    for k, hk in ((0, h0), (1, h1)):
        st = (nsub - 2 + k) * n
        u = [_sat16i(_mulW(v, hk) >> 8) for v in ch.exc[st:st + n]]
        en.append(_silk_energy(u))
    (E0, s0), (E1, s1) = en
    if (E0 >> s1) < (E1 >> s0):
        base = max(0, (ch.p_nsub - 1) * ch.p_len - 128)
    else:
        base = max(0, ch.p_nsub * ch.p_len - 128)
    voiced = ch.prev_type == 2
    a_h = 32440 if c == 0 else 31130
    a_r = (31130 if c == 0 else 26214) if voiced else (32440 if c == 0 else 29491)
    ch.p_A = _silk_bw_expand16(ch.p_A, ordr) + [0] * (16 - ordr)
    A = ch.p_A[:ordr]
    if c == 0:
        rho = 16384
        if voiced:
            rho -= sum(ch.p_B)
            rho = max(3277, rho)
            rho = (_H(rho) * _H(ch.p_S)) >> 14
        else:
            J = _silk_inv_pred_gain(A)
            dl = max(1 << 22, min(1 << 27, J)) << 3
            a_r = _mulH(dl, a_r) >> 14
        ch.p_rho = rho
    rho = ch.p_rho
    seed = ch.p_seed
    lag = _rnd(ch.p_period, 8)
    # переотбеливание истории
    buf = [0] * (D + L)
    t = D - lag - ordr - 2
    hist = ch.out[len(ch.out) - D:]
    v = min(_inv_q(g1, 46), (2 ** 31 - 1) >> 1)
    for i in range(max(t + ordr, 0), D):
        acc = 0
        for j in range(ordr):
            acc += hist[i - 1 - j] * A[j]
        acc = _w32((hist[i] << 12) - _w32(acc))
        buf[i] = _mulH(v, _sat16i(_rnd(acc, 12)))
    B = ch.p_B
    pp = D
    per = ch.p_period
    for k in range(nsub):
        beta = pp - lag + 2
        for i in range(n):
            acc = 2
            for j in range(5):
                acc += (buf[beta + i - j] * _H(B[j])) >> 16
            seed = _w32(907633515 + 196314165 * seed)
            idx = (seed >> 25) & 127
            buf[pp] = _w32((acc + _mulH(ch.exc[base + idx], rho)) << 2)
            pp += 1
        B = [(a_h * _H(b)) >> 15 for b in B]
        rho = (_H(rho) * _H(a_r)) >> 15
        per = min(per + ((per * 655) >> 16), (18 * f_k) << 8)
        lag = _rnd(per, 8)
    ch.p_B, ch.p_rho, ch.p_period, ch.p_seed = B, rho, per, seed
    # синтез
    mem = ch.mem[:]
    out = []
    for i in range(L):
        acc = ordr >> 1
        for j in range(ordr):
            acc += _mulH(mem[-1 - j], A[j])
        y = _sat32(buf[D + i] + _shl_sat(acc, 4))
        mem.append(y)
        out.append(_sat16i(_rnd(_mulW(y, h1), 8)))
    ch.mem = mem[-16:]
    ch.prev_lag = lag
    ch.loss = c + 1
    ch.out = (ch.out + out)[-2 * D:]
    # комфортный шум
    g = _mulW(rho, g1)
    if g >= (1 << 21) or ch.c_G > (1 << 23):
        g = (g >> 16) ** 2
        g = (ch.c_G >> 16) ** 2 - g * 32
        g = _silk_isqrt(g) << 16
    else:
        g = _mulW(g, g)
        g = _mulW(ch.c_G, ch.c_G) - g * 32
        g = _silk_isqrt(g) << 8
    g10 = g >> 6
    if g10:
        mu = 255
        while mu > L:
            mu >>= 1
        ac = _silk_nlsf_to_lpc(list(ch.c_nlsf[:ordr]), ordr == 16)
        cm = ch.c_mem[:]
        cs = ch.c_seed
        for i in range(L):
            cs = _w32(907633515 + 196314165 * cs)
            e = ch.c_exc[(cs >> 24) & mu]
            acc = ordr >> 1
            for j in range(ordr):
                acc += _mulH(cm[-1 - j], ac[j])
            y = _sat32(e + _shl_sat(acc, 4))
            cm.append(y)
            out[i] = _sat16i(out[i] + _sat16i(_rnd(_mulW(y, g10), 8)))
        ch.c_mem = cm[-16:]
        ch.c_seed = cs
    ch.p_conc = True
    ch.p_E = _silk_energy(out)
    return out


def _silk_glue(ch, x):
    """стык первого принятого кадра с маскированным (на месте), затем счётчик потерь -> 0."""
    if ch.p_conc:
        E, sg = _silk_energy(x)
        Ec, sc = ch.p_E
        if sg > sc:
            Ec >>= (sg - sc)
        elif sg < sc:
            E >>= (sc - sg)
        if E > Ec:
            z = _clz32(Ec) - 1
            Ec = (Ec << z) & 0xFFFFFFFF
            E >>= max(24 - z, 0)
            f = Ec // max(E, 1)
            g = _silk_isqrt(f) << 4
            slope = ((65536 - g) // len(x)) * 4
            for i in range(len(x)):
                x[i] = _mulH(g, x[i])
                g += slope
                if g > 65536:
                    break
        ch.p_conc = False
    ch.loss = 0
