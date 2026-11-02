# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microaudio.codecs.opus.celt_synth -- синтез CELT: из разобранных параметров в отсчёты.

RFC 6716 §4.3.2 (энергии), §4.3.4.2 (PVQ), §4.3.4.3 (spread), §4.3.6-§4.3.7 (денормализация, IMDCT,
пост-фильтр, де-эмфазис), маскировка потерь. Синтез CELT не обязан быть бит-точным (RFC §4.3:
проверка -- метрикой соответствия), считается во float.
"""
import functools
import math


_CELT_ALPHA = (29440 / 32768.0, 26112 / 32768.0, 21248 / 32768.0, 16384 / 32768.0)   # RFC §4.3.2.1
_CELT_BETA = (30147 / 32768.0, 22282 / 32768.0, 12124 / 32768.0, 6554 / 32768.0)
_CELT_BETA_INTRA = 4915 / 32768.0                                                    # RFC §4.3.2.1


class _celt_EnergyState:
    """Энергии полос (log2 амплитуды) между кадрами: для предсказания и anti-collapse."""
    __slots__ = ('old', 'prev1', 'prev2')

    def __init__(self):
        self.old = [[0.0] * 21 for _ in range(2)]
        self.prev1 = [[-28.0] * 21 for _ in range(2)]
        self.prev2 = [[-28.0] * 21 for _ in range(2)]


def _celt_energies(f, st):
    """Энергии полос кадра во float: грубая, точная (§4.3.2.2),
    финальные биты. Возвращает (грубая, после точной, итоговая) -- списки [канал][полоса]."""
    C, LM = f.C, f.LM
    if f.intra:
        a, bt = 0.0, _CELT_BETA_INTRA
    else:
        a, bt = _CELT_ALPHA[LM], _CELT_BETA[LM]
    coarse = [[0.0] * 21 for _ in range(C)]
    for c in range(C):
        resid = 0.0
        for i in range(f.start, f.end):
            q = f.coarse[c][i]
            prev = max(-9.0, st.old[c][i])
            e = a * prev + resid + q
            resid += q - bt * q
            st.old[c][i] = e
            coarse[c][i] = e
    fine = [row[:] for row in coarse]
    for i in range(f.start, f.end):
        B = f.fine_quant[i]
        if B > 0:
            for c in range(C):
                fine[c][i] += (f.fine[c][i] + 0.5) / (1 << B) - 0.5
    final = [row[:] for row in fine]
    for i in range(f.start, f.end):
        for c in range(C):
            v = f.final_fine[c][i]
            if v:
                final[c][i] += ((v - 1) - 0.5) / (1 << (f.fine_quant[i] + 1))
    for c in range(C):
        for i in range(f.start, f.end):
            st.old[c][i] = final[c][i]
    return coarse, fine, final


# ================================================================ БПФ и IMDCT
# IMDCT сводится к DCT-IV размера M развёрткой с симметриями, DCT-IV -- к комплексному БПФ размера M/2
# (выведено и проверено против прямой формулы: расхождение ~1e-12). БПФ -- смешанное основание (4, 2, 3, 5),
# малые размеры -- прямым ДПФ.
# кэш по размеру: значение строится целиком и публикуется одной записью словаря (потоки без GIL
# видят либо ничего, либо готовый неизменяемый кортеж); размеров конечное число
_FFT_PLANS = {}
_FFT_SMALL = {}


def _celt_fft_small(x):
    n = len(x)
    W = _FFT_SMALL.get(n)
    if W is None:
        W = tuple(tuple(complex(math.cos(-2 * math.pi * j * k / n), math.sin(-2 * math.pi * j * k / n)) for k in range(n))
                  for j in range(n))
        _FFT_SMALL[n] = W
    return [sum(W[j][k] * x[k] for k in range(n)) for j in range(n)]


def _celt_fft(x):
    """Комплексное прямое БПФ длины из множителей 2, 3, 5."""
    n = len(x)
    if n <= 5:
        return _celt_fft_small(x)
    pl = _FFT_PLANS.get(n)
    if pl is None:
        p = 4 if n % 4 == 0 else (2 if n % 2 == 0 else (3 if n % 3 == 0 else 5))
        tw = tuple(tuple(complex(math.cos(-2 * math.pi * r * k / n), math.sin(-2 * math.pi * r * k / n)) for k in range(n))
                   for r in range(p))
        pl = (p, n // p, tw)
        _FFT_PLANS[n] = pl
    p, m, tw = pl
    subs = [_celt_fft(x[r::p]) for r in range(p)]
    out = [0j] * n
    if p == 4:
        s0, s1, s2, s3 = subs
        t1, t2, t3 = tw[1], tw[2], tw[3]
        for k in range(m):
            a = s0[k]
            b = t1[k] * s1[k]
            c = t2[k] * s2[k]
            d = t3[k] * s3[k]
            apc = a + c
            amc = a - c
            bpd = b + d
            bmd = (b - d) * -1j
            out[k] = apc + bpd
            out[k + m] = amc + bmd
            out[k + 2 * m] = apc - bpd
            out[k + 3 * m] = amc - bmd
        return out
    for k in range(n):
        km = k % m
        s = subs[0][km]
        for r in range(1, p):
            s += tw[r][k] * subs[r][km]
        out[k] = s
    return out


# кэш по размеру: значение строится целиком и публикуется одной записью словаря (потоки без GIL
# видят либо ничего, либо готовый неизменяемый кортеж); размеров конечное число
_IMDCT_CACHE = {}


def _celt_imdct(X):
    """y[n] = sum_k X[k] cos(pi/M (n + 1/2 + M/2)(k + 1/2)), n = 0..2M-1 (без доп. масштаба)."""
    M = len(X)
    H = M // 2
    tw = _IMDCT_CACHE.get(M)
    if tw is None:
        tw = tuple(complex(math.cos(-math.pi * (m + 0.125) / M), math.sin(-math.pi * (m + 0.125) / M)) for m in range(H))
        _IMDCT_CACHE[M] = tw
    t = [complex(X[2 * m], X[M - 1 - 2 * m]) * tw[m] for m in range(H)]
    Z = _celt_fft(t)
    u = [0.0] * M
    for q in range(H):
        w = Z[q] * tw[q]
        u[2 * q] = w.real
        u[M - 1 - 2 * q] = -w.imag
    y = [0.0] * (2 * M)
    for n in range(2 * M):                    # развёртка DCT-IV: p = n + M/2
        p = n + H
        if p < M:
            y[n] = u[p]
        elif p < 2 * M:
            y[n] = -u[2 * M - 1 - p]
        else:
            y[n] = -u[p - 2 * M]
    return y


_CELT_OVERLAP = 120
_CELT_WINDOW = [math.sin(0.5 * math.pi * math.sin(0.5 * math.pi * (i + 0.5) / _CELT_OVERLAP) ** 2)
                for i in range(_CELT_OVERLAP)]                                           # RFC 6716 §4.3.7
_CELT_PF_TAPS = ((0.3066406250, 0.2170410156, 0.1296386719), (0.4638671875, 0.2680664062, 0.0),
                 (0.7998046875, 0.1000976562, 0.0))                                      # RFC §4.3.7.1
_CELT_MEAN = (103, 100, 92, 85, 81, 77, 72, 70, 78, 75, 73, 71, 78, 74, 69, 72, 70, 74, 76, 71, 60)
_CELT_PF_HIST = 1024 + 8


class _celt_Synth:
    """Состояние синтеза CELT на канал вывода."""

    def __init__(self, channels):
        self.C = channels
        self.reset()

    def reset(self):
        """сброс CELT."""
        self.energy = _celt_EnergyState()
        self.overlap = [[0.0] * _CELT_OVERLAP for _ in range(self.C)]
        self.pf_hist = [[0.0] * _CELT_PF_HIST for _ in range(self.C)]
        self.pf_old = (15, 0.0, 0)          # прошлые (период, усиление, tapset)
        self.pf_cur = (15, 0.0, 0)          # текущие
        self.deemph = [0.0] * self.C
        self.seed = 0
        # PLC
        self.hist = [[0.0] * 2048 for _ in range(self.C)]   # после пост-фильтра, до де-эмфазиса
        self.loss = 0                          # длительность потери, единицы 120 отсчётов
        self.no_periodic = True                # запрет периодического PLC
        self.prep_overlap = False
        self.plc_period = 0
        self.plc_lpc = [[0.0] * 24 for _ in range(self.C)]
        self.bg = [[0.0] * 21 for _ in range(2)]            # фоновая энергия
        self.last_end = 21
        self.last_start = 0

    # ----------------------------------------------------------------
    def anti_collapse(self, f, final_E, norm):
        LM, C, start, end = f.LM, f.C, f.start, f.end
        E = _CELT_EDGES
        base = E[start] << LM
        seed = f.seed_out
        st = self.energy
        for i in range(start, end):
            N0 = E[i + 1] - E[i]
            depth = ((1 + f.pulses[i]) // N0) >> LM
            thresh = 0.5 * 2.0 ** (-depth / 8.0)
            r0 = 1.0 / math.sqrt(N0 << LM)
            for c in range(C):
                if C == 1:
                    p1 = max(st.prev1[0][i], st.prev1[1][i])
                    p2 = max(st.prev2[0][i], st.prev2[1][i])
                else:
                    p1, p2 = st.prev1[c][i], st.prev2[c][i]
                d = max(0.0, final_E[c][i] - min(p1, p2))
                r = 2.0 * 2.0 ** (-d)
                if LM == 3:
                    r *= 1.41421356
                r = min(thresh, r) * r0
                off = (E[i] << LM) - base
                x = norm[c]
                filled = False
                for k in range(1 << LM):
                    if not (f.masks[c][i] >> k) & 1:
                        for j in range(N0):
                            seed = (1664525 * seed + 1013904223) & 0xFFFFFFFF
                            x[off + (j << LM) + k] = r if seed & 0x8000 else -r
                        filled = True
                if filled:
                    n = N0 << LM
                    e = 1e-15 + sum(v * v for v in x[off:off + n])
                    k2 = 1.0 / math.sqrt(e)
                    for j in range(off, off + n):
                        x[j] *= k2
        return seed

    # ----------------------------------------------------------------
    @staticmethod
    def denormalize(f, final_E, norm, c):
        LM, start, end = f.LM, f.start, f.end
        E = _CELT_EDGES
        N2 = 120 << LM
        spec = [0.0] * N2
        base = E[start] << LM
        for i in range(start, end):
            g = 2.0 ** min(32.0, final_E[c][i] + _CELT_MEAN[i] / 16.0)
            a = E[i] << LM
            for j in range(a, E[i + 1] << LM):
                spec[j] = norm[c][j - base] * g
        return spec

    # ----------------------------------------------------------------
    def imdct(self, spec, LM, transient, c):
        N2 = 120 << LM
        w = _CELT_WINDOW
        ov = _CELT_OVERLAP
        out = [0.0] * (N2 + ov)                     # отсчёты кадра + хвост на следующий кадр
        if transient and LM > 0:
            B = 1 << LM
            for b in range(B):
                y = _celt_imdct([spec[j * B + b] for j in range(120)])
                pos = b * 120                           # точка z окна блока (z = 0)
                for m in range(240):
                    wv = w[m] if m < ov else w[239 - m]
                    out[pos + m] += wv * y[m]
        else:
            y = _celt_imdct(spec)
            z = (N2 - ov) // 2
            for m in range(2 * N2 - 2 * z):
                idx = m + z
                if m < ov:
                    wv = w[m]
                elif m >= 2 * N2 - 2 * z - ov:
                    wv = w[2 * N2 - 2 * z - 1 - m]
                else:
                    wv = 1.0
                out[m] += wv * y[idx]
        prev = self.overlap[c]
        for m in range(ov):
            out[m] += prev[m]
        self.overlap[c] = out[N2:N2 + ov]
        return out[:N2]

    # ----------------------------------------------------------------
    def _pf_run(self, hist, x, start, n, old, new, fade):
        """Пост-фильтр на отрезке x[start:start+n] на месте (история hist -- отфильтрованные отсчёты)."""
        T0, g0, s0 = old
        T1, g1, s1 = new
        a0 = _CELT_PF_TAPS[s0]
        a1 = _CELT_PF_TAPS[s1]
        w = _CELT_WINDOW
        H = len(hist)
        for i in range(n):
            j = start + i
            v = x[j]
            if fade and i < _CELT_OVERLAP:
                f = w[i] * w[i]
            else:
                f = 1.0

            def y(k):
                p = j - k
                return x[p] if p >= 0 else hist[H + p]
            if f < 1.0 and g0:
                v += (1.0 - f) * g0 * (a0[0] * y(T0) + a0[1] * (y(T0 - 1) + y(T0 + 1)) + a0[2] * (y(T0 - 2) + y(T0 + 2)))
            if g1:
                v += f * g1 * (a1[0] * y(T1) + a1[1] * (y(T1 - 1) + y(T1 + 1)) + a1[2] * (y(T1 - 2) + y(T1 + 2)))
            x[j] = v

    def postfilter(self, x, c, LM, new):
        """расписание пост-фильтра в кадре (на месте)."""
        hist = self.pf_hist[c]
        old, cur = self.pf_old, self.pf_cur
        n = len(x)
        if LM == 0:
            self._pf_seg(hist, x, 0, n, old, cur)
        else:                                    #  «прошлые -> текущие», затем «текущие -> новые»
            self._pf_seg(hist, x, 0, _CELT_OVERLAP, old, cur)
            self._pf_seg(hist, x, _CELT_OVERLAP, n - _CELT_OVERLAP, cur, new)
        self.pf_hist[c] = (hist + x)[-_CELT_PF_HIST:]

    def _pf_seg(self, hist, x, start, n, old, new):
        """переход «старые -> новые» на первых 120 отсчётах отрезка, дальше постоянный фильтр."""
        if old == new:
            if old[1]:
                self._pf_run(hist, x, start, n, old, old, False)
            return
        if not old[1] and not new[1]:
            return
        self._pf_run(hist, x, start, min(n, _CELT_OVERLAP), old, new, True)
        if n > _CELT_OVERLAP and new[1]:
            self._pf_run(hist, x, start + _CELT_OVERLAP, n - _CELT_OVERLAP, new, new, False)

    def pf_advance(self, LM, new):
        if LM == 0:
            self.pf_old, self.pf_cur = self.pf_cur, new
        else:
            self.pf_old = self.pf_cur = new

    # ----------------------------------------------------------------
    def deemphasis(self, x, c):
        m = self.deemph[c]
        out = []
        for v in x:
            t = v + m + 1e-30
            m = 0.8500061035 * t
            out.append(t / 32768.0)
        self.deemph[c] = m
        return out


from .celt_tables import (_CELT_EDGES)


def _celt_synth_frame(syn, f, C_out):
    """Синтез одного разобранного кадра CELT (f -- после _celt_decode_shapes(synth=True)).
    Возвращает список каналов вывода (float, шкала ±1)."""
    LM, C = f.LM, f.C
    st = syn.energy
    if syn.loss == 0:                                           # запрет снимается после двух принятых
        syn.no_periodic = False
    if not f.intra and syn.loss != 0:                           # база предсказания после потерь
        skipped = min(10, syn.loss >> LM)
        margin = 1.5 if LM == 0 else (0.5 if LM == 1 else 0.0)
        for c in range(2):
            for i in range(f.start, f.end):
                e0 = st.old[c][i]
                p1, p2 = st.prev1[c][i], st.prev2[c][i]
                if e0 < max(p1, p2):
                    slope = max(p1 - e0, (p2 - e0) / 2.0)
                    e0 = max(-20.0, e0 - max(0.0, (1 + skipped) * slope))
                else:
                    e0 = min(e0, p1, p2)
                st.old[c][i] = e0 - margin
    if syn.prep_overlap:
        _celt_plc_prepare_overlap(syn)
    if C == 1:                                                  # моно-поток
        for i in range(21):
            st.old[0][i] = max(st.old[0][i], st.old[1][i])
    coarse, fine, final_E = _celt_energies(f, st)
    norm = f.norm
    if f.anti_collapse:
        syn.anti_collapse(f, final_E, norm)     # сид после anti-collapse не сохраняется
    N2 = 120 << LM
    if f.silence:
        specs = [[0.0] * N2 for _ in range(C)]
    else:
        specs = [syn.denormalize(f, final_E, norm, c) for c in range(C)]
    if C == 1 and C_out == 2:
        specs = [specs[0], specs[0]]
    elif C == 2 and C_out == 1:
        specs = [[(a + b) * 0.5 for a, b in zip(specs[0], specs[1])]]
    new = (max(15, f.pf_period), 0.09375 * f.pf_gain if f.pf_gain else 0.0, f.pf_tapset)
    out = []
    for c in range(C_out):
        y = syn.imdct(specs[c], LM, f.transient, c)
        syn.postfilter(y, c, LM, new)
        syn.hist[c] = (syn.hist[c] + y)[-2048:]                 # история для PLC
        out.append(syn.deemphasis(y, c))
    syn.pf_advance(LM, new)
    # фоновая энергия (в конце каждого принятого кадра), счётчик потери -> 0
    inc = min(160, syn.loss + (1 << LM)) * 0.001
    for c in range(2):
        cc = min(c, C - 1)
        for i in range(f.start, f.end):
            syn.bg[c][i] = min(syn.bg[c][i] + inc, final_E[cc][i])
    syn.loss = 0
    syn.last_start, syn.last_end = f.start, f.end
    # обновление энергий
    if C == 1:
        st.old[1] = list(st.old[0])
        final_E = [final_E[0], final_E[0]]
    for c in range(2):
        for i in range(21):
            if f.start <= i < f.end and not f.silence:
                e = final_E[c][i]
                if f.transient:
                    st.prev1[c][i] = min(st.prev1[c][i], e)
                else:
                    st.prev2[c][i] = st.prev1[c][i]
                    st.prev1[c][i] = e
            else:
                st.old[c][i] = 0.0 if not f.silence else -28.0
                st.prev1[c][i] = st.prev2[c][i] = -28.0
    return out


# ================================================================ PLC CELT
def _plc_levinson(r, order):
    """Левинсон: коэффициенты a[1..order] для e = x + sum a_i x[n-i]."""
    a = [0.0] * (order + 1)
    err = r[0]
    if err <= 0:
        return [0.0] * order
    for i in range(1, order + 1):
        acc = r[i] + sum(a[j] * r[i - j] for j in range(1, i))
        k = -acc / err
        new = a[:]
        new[i] = k
        for j in range(1, i):
            new[j] = a[j] + k * a[i - j]
        a = new
        err *= (1.0 - k * k)
        if err <= 1e-12 * r[0]:
            break
    return a[1:]


def _plc_autocorr(x, lag):
    n = len(x)
    return [sum(x[i] * x[i - k] for i in range(k, n)) for k in range(lag + 1)]


def _plc_pitch(hists):
    """Поиск периода по истории (2048 на канал) -> период в отсчётах 48 кГц (100..720)."""
    y = [0.0] * 1024
    for x in hists:
        y[0] += 0.5 * x[0] + 0.25 * x[1]
        for i in range(1, 1024):
            y[i] += 0.25 * x[2 * i - 1] + 0.5 * x[2 * i] + 0.25 * x[2 * i + 1]
    r = _plc_autocorr(y, 4)
    r[0] *= 1.0001
    for i in range(1, 5):
        r[i] *= (1.0 - (0.008 * i) ** 2)
    a = _plc_levinson(r, 4)
    a = [a[i] * 0.9 ** (i + 1) for i in range(4)]
    taps = [1.0, a[0] + 0.8, a[1] + 0.8 * a[0], a[2] + 0.8 * a[1], a[3] + 0.8 * a[2]]
    mem = [0.0] * 4
    for i in range(1024):
        v = y[i]
        y[i] = v + taps[1] * mem[0] + taps[2] * mem[1] + taps[3] * mem[2] + taps[4] * mem[3]
        mem = [v] + mem[:3]

    def search(sig, t0, tlen, maxlag, only=None):
        tgt = sig[t0:t0 + tlen]
        best = [(-1.0, 0), (-1.0, 0)]
        cs = {}
        e = 1.0 + sum(v * v for v in sig[0:tlen])
        for tau in range(maxlag + 1):
            if tau > 0:
                e += sig[tau + tlen - 1] ** 2 - sig[tau - 1] ** 2
                e = max(e, 1.0)
            if only is not None and tau not in only:
                continue
            c = sum(tgt[k] * sig[tau + k] for k in range(tlen))
            cs[tau] = c
            if c > 0:
                sc = c * c / e
                if sc > best[0][0]:
                    best = [(sc, tau), best[0]]
                elif sc > best[1][0]:
                    best[1] = (sc, tau)
        return best, cs
    y2 = y[::2]
    bc, _ = search(y2, 180, 332, 154)
    cand = set()
    for _, t in bc:
        for dt in range(-2, 3):
            if 0 <= 2 * t + dt <= 309:
                cand.add(2 * t + dt)
    bf, cs = search(y, 360, 664, 309, cand | {max(0, min(309, c + d)) for c in cand for d in (-1, 1)})
    tau = bf[0][1]
    off = 0
    if 0 < tau < 309 and (tau - 1) in cs and (tau + 1) in cs:
        a_, b_, c_ = cs[tau - 1], cs[tau], cs[tau + 1]
        if c_ - a_ > 0.7 * (b_ - a_):
            off = 1
        elif a_ - c_ > 0.7 * (b_ - c_):
            off = -1
    return max(100, min(720, 720 - (2 * tau - off)))


def _plc_lpc24(x):
    seg = list(x[-1024:])
    w = _CELT_WINDOW
    for i in range(120):
        seg[i] *= w[i]
        seg[1023 - i] *= w[i]
    r = _plc_autocorr(seg, 24)
    r[0] *= 1.0001
    for i in range(1, 25):
        r[i] *= (1.0 - 6.4e-5 * i * i)
    return _plc_levinson(r, 24)


def _celt_plc_frame(syn, LM, C_frame, start, end):
    """Один потерянный кадр CELT (N = 120 << LM) -> каналы вывода (float ±1)."""
    N = 120 << LM
    periodic = not (syn.loss >= 40 or start != 0 or syn.no_periodic)
    out = []
    if periodic:
        first = syn.loss == 0
        if first:
            syn.plc_period = _plc_pitch(syn.hist)
            syn.plc_lpc = [_plc_lpc24(syn.hist[c]) for c in range(syn.C)]
        P = syn.plc_period
        fade = 1.0 if first else 0.8
        for c in range(syn.C):
            x = syn.hist[c]
            a = syn.plc_lpc[c]
            L = min(2 * P, 1024)
            base = len(x) - L
            exc = [0.0] * L
            for n in range(L):
                acc = x[base + n]
                for i in range(24):
                    acc += a[i] * x[base + n - 1 - i]
                exc[n] = acc
            e1 = 1.0 + sum(v * v for v in exc[L // 2:])
            e2 = 1.0 + sum(v * v for v in exc[:L // 2])
            d = math.sqrt(min(e1, e2) / e2)
            g = fade * d
            v = []
            s1 = 0.0
            j = 0
            for i in range(N + 120):
                v.append(g * exc[L - P + j])
                s1 += x[len(x) - P + j] ** 2
                j += 1
                if j == P:
                    j = 0
                    g *= d
            mem = list(x[-24:])
            sy = []
            for i in range(N + 120):
                acc = v[i]
                for k in range(24):
                    acc -= a[k] * mem[-1 - k]
                sy.append(acc)
                mem.append(acc)
                if len(mem) > 48:
                    mem = mem[-24:]
            s2 = sum(t * t for t in sy)
            if not (s1 > 0.2 * s2):
                sy = [0.0] * (N + 120)
            elif s1 < s2:
                rho = math.sqrt((s1 + 1.0) / (s2 + 1.0))
                w = _CELT_WINDOW
                for i in range(N + 120):
                    sy[i] *= (1.0 - w[i] * (1.0 - rho)) if i < 120 else rho
            syn.hist[c] = (x + sy[:N])[-2048:]
            syn.pf_hist[c] = (syn.pf_hist[c] + sy[:N])[-_CELT_PF_HIST:]   # история пост-фильтра = выход
            syn.overlap[c] = sy[N:N + 120]
            out.append(syn.deemphasis(sy[:N], c))
        syn.prep_overlap = True
    else:
        if syn.prep_overlap:
            _celt_plc_prepare_overlap(syn)
        st = syn.energy
        for c in range(2):
            for i in range(start, end):
                dec = 1.5 if syn.loss == 0 else 0.5
                st.old[c][i] = max(syn.bg[c][i], st.old[c][i] - dec)
        E = _CELT_EDGES
        seed = syn.seed
        for c in range(syn.C):
            spec = [0.0] * N
            for i in range(start, end):
                a0, a1 = E[i] << LM, E[i + 1] << LM
                vals = []
                for _ in range(a1 - a0):
                    seed = (1664525 * seed + 1013904223) & 0xFFFFFFFF
                    vals.append(float((seed - (1 << 32) if seed & 0x80000000 else seed) >> 20))
                nrm = math.sqrt(1e-15 + sum(t * t for t in vals))
                g = 2.0 ** min(32.0, st.old[c][i] + _CELT_MEAN[i] / 16.0)
                for k, t in enumerate(vals):
                    spec[a0 + k] = t / nrm * g
            y = syn.imdct(spec, LM, False, c)
            syn.hist[c] = (syn.hist[c] + y)[-2048:]
            syn.pf_hist[c] = (syn.pf_hist[c] + y)[-_CELT_PF_HIST:]
            out.append(syn.deemphasis(y, c))
        syn.seed = seed
        syn.prep_overlap = False
        syn.no_periodic = True
    syn.loss = min(10000, syn.loss + (1 << LM))
    return out


def _celt_plc_prepare_overlap(syn):
    """обратный пост-фильтр хвоста и имитация TDAC на первых 60 отсчётах."""
    w = _CELT_WINDOW
    for c in range(syn.C):
        t = list(syn.overlap[c])
        T0, g0, s0 = syn.pf_old
        T1, g1, s1 = syn.pf_cur
        tp = list(t)
        if g0 or g1:
            hist = syn.hist[c]
            syn._pf_run(hist, tp, 0, 120, (T0, -g0, s0), (T1, -g1, s1), True)
        for i in range(60):
            t[i] = w[i] * tp[119 - i] + w[119 - i] * tp[i]
        for i in range(60, 120):
            t[i] = tp[i]
        syn.overlap[c] = t
    syn.prep_overlap = False
