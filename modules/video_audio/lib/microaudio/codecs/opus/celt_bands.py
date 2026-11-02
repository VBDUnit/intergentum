# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microaudio.codecs.opus.celt_bands -- декод форм полос CELT: символы битстрима и (по флагу) сигнал.

RFC 6716 §4.3.4 (PVQ, разбиение полос, стерео, spread, фолдинг, шум) и нормативная реализация
(приложение A) для деталей: маски заполненности для anti-collapse, их урезание по θ = 0 / 16384.
Символы проверены совпадением final range на всех векторах RFC 8251.
"""
import functools
import math
from .celt_tables import (_CELT_EDGES, _CELT_LOGN, _CELT_EXP2_Q14, _CELT_PULSE_OFFSETS, _CELT_PULSE_CACHE)

_SPREAD_MUL = (0, 15, 10, 5)
_ORDER = {2: (1, 0), 4: (3, 0, 2, 1), 8: (7, 0, 4, 3, 6, 1, 5, 2),
          16: (15, 0, 8, 7, 12, 3, 11, 4, 14, 1, 9, 6, 13, 2, 10, 5)}
_T1 = (0, 1, 1, 1, 2, 3, 3, 3, 2, 3, 3, 3, 2, 3, 3, 3)
_T2 = (0x00, 0x03, 0x0C, 0x0F, 0x30, 0x33, 0x3C, 0x3F, 0xC0, 0xC3, 0xCC, 0xCF, 0xF0, 0xF3, 0xFC, 0xFF)
_SQ = 0.70710678


# ---------------------------------------------------------------- целочисленные помощники
@functools.lru_cache(maxsize=65536)
def _v(N, K):
    if K == 0:
        return 1
    return sum((1 << j) * math.comb(N, j) * math.comb(K - 1, j - 1) for j in range(1, min(N, K) + 1))


def _k_of(q):
    return q if q < 8 else (8 + (q & 7)) << ((q >> 3) - 1)


def _m16(a, b):
    return (16384 + a * b) >> 15


def _cos_b(x):
    t = (4096 + x * x) >> 13
    return 1 + (32767 - t) + _m16(t, -7651 + _m16(t, 8277 + _m16(-626, t)))


def _log2tan(s, c):
    ls, lc = s.bit_length(), c.bit_length()
    s2 = s << (15 - ls)
    c2 = c << (15 - lc)
    return 2048 * (ls - lc) + _m16(s2, _m16(s2, -2597) + 7932) - _m16(c2, _m16(c2, -2597) + 7932)


def _tdiv(a, b):
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b >= 0) else -q


def _pvq_vector(N, K, index):
    """RFC 6716 §4.3.4.2."""
    x = [0] * N
    i, k = index, K
    for j in range(N):
        if k == 0:
            break
        p = (_v(N - j - 1, k) + _v(N - j, k)) >> 1
        if i < p:
            sgn = 1
        else:
            sgn = -1
            i -= p
        k0 = k
        p -= _v(N - j - 1, k)
        while p > i:
            k -= 1
            p -= _v(N - j - 1, k)
        x[j] = sgn * (k0 - k)
        i -= p
    return x


# ---------------------------------------------------------------- сигнальные преобразования
def _haar(v, length, step):
    """шаг Хаара (самообратный)."""
    for i in range(step):
        for j in range(length >> 1):
            p = step * 2 * j + i
            q = step * (2 * j + 1) + i
            a, b = v[p], v[q]
            v[p] = (a + b) * _SQ
            v[q] = (a - b) * _SQ


def _to_blocks(v, n, Q, long):
    """шаг 3: частотная раскладка (j*Q + i) -> блочная (блок подряд)."""
    out = [0.0] * (n * Q)
    order = _ORDER.get(Q) if long else None
    for i in range(Q):
        dst = (order[i] if order else i) * n
        for j in range(n):
            out[dst + j] = v[j * Q + i]
    return out


def _from_blocks(v, n, Q, long):
    out = [0.0] * (n * Q)
    order = _ORDER.get(Q) if long else None
    for i in range(Q):
        src = (order[i] if order else i) * n
        for j in range(n):
            out[j * Q + i] = v[src + j]
    return out


def _rot(v, off, L, d, p, q):
    """элементарное вращение Rot(d, p, q) над блоком v[off:off+L] (прямой и обратный проходы)."""
    for i in range(L - d):
        u, w = v[off + i], v[off + i + d]
        v[off + i + d] = p * w + q * u
        v[off + i] = p * u - q * w
    for i in range(L - 2 * d - 1, -1, -1):
        u, w = v[off + i], v[off + i + d]
        v[off + i + d] = p * w + q * u
        v[off + i] = p * u - q * w


def _spread(v, N, K, B, spread):
    """вращение spread в декодере."""
    if spread == 0 or 2 * K >= N:
        return
    a = N / (N + _SPREAD_MUL[spread] * K)
    th = a * a / 2
    c = math.cos(math.pi * th / 2)
    s = math.sin(math.pi * th / 2)
    L = N // B
    h = 0
    if N >= 8 * B:
        h = 1
        while (h * h + h) * B + (B >> 2) < N:
            h += 1
    for b in range(B):
        if h:
            _rot(v, b * L, L, h, s, c)
        _rot(v, b * L, L, 1, c, s)


def _renorm(x, g):
    e = 1e-15 + sum(t * t for t in x)
    k = g / math.sqrt(e)
    return [t * k for t in x]


# ---------------------------------------------------------------- контекст полосы
class _BandCtx:
    __slots__ = ('dec', 'band', 'ctr', 'intensity', 'spread', 'synth', 'seed')


def _row(level, band):
    return _CELT_PULSE_OFFSETS[(level + 1) * 21 + band]


def _qn(ctx, N, b, level, stereo):
    lim = _CELT_LOGN[ctx.band] + 8 * level
    off = (lim >> 1) - (16 if (stereo and N == 2) else 4)
    N2 = 2 if (stereo and N == 2) else 2 * N - 1
    qb = min(b - lim - 32, _tdiv(b + N2 * off, N2), 64)
    if qb < 4:
        qn = 1
    else:
        x = _CELT_EXP2_Q14[qb & 7] >> (14 - (qb >> 3))
        qn = x + (x & 1)
    if stereo and ctx.band >= ctx.intensity:
        qn = 1
    return qn


def _theta(ctx, qn, dist):
    dec = ctx.dec
    if dist == 'step':
        x0 = qn >> 1
        ft = 3 * (x0 + 1) + x0
        f = dec.target(ft)
        if f < 3 * (x0 + 1):
            k = f // 3
            fl, fh = 3 * k, 3 * k + 3
        else:
            k = x0 + 1 + (f - 3 * (x0 + 1))
            fl = (k - 1 - x0) + 3 * (x0 + 1)
            fh = fl + 1
        dec.commit(fl, fh, ft)
    elif dist == 'uniform':
        k = dec.uniform(qn + 1)
    else:
        h = qn >> 1
        ft = (h + 1) * (h + 1)
        f = dec.target(ft)
        if f < (h * (h + 1)) >> 1:
            k = (math.isqrt(8 * f + 1) - 1) >> 1
            fl = (k * (k + 1)) >> 1
            fs = k + 1
        else:
            k = (2 * (qn + 1) - math.isqrt(8 * (ft - f - 1) + 1)) >> 1
            fs = qn + 1 - k
            fl = ft - (((qn + 1 - k) * (qn + 2 - k)) >> 1)
        dec.commit(fl, fl + fs, ft)
    return (16384 * k) // qn


def _delta(theta, N):
    if theta == 0:
        return -16384
    if theta == 16384:
        return 16384
    return _m16(128 * (N - 1), _log2tan(_cos_b(16384 - theta), _cos_b(theta)))


def _weights(theta):
    """целочисленные веса mid/side."""
    if theta == 0:
        return 32767, 0
    if theta == 16384:
        return 0, 32767
    return _cos_b(theta), _cos_b(16384 - theta)


def _lcg(ctx):
    ctx.seed = (1664525 * ctx.seed + 1013904223) & 0xFFFFFFFF
    return ctx.seed


def _empty_leaf(ctx, N, B, fill, src, g):
    """лист с K = 0 -- нули, шум или фолдинг."""
    fill &= (1 << B) - 1
    if not fill:
        return [0.0] * N, 0
    if src is None:
        x = []
        for _ in range(N):
            s = _lcg(ctx)
            x.append(float((s - (1 << 32) if s & 0x80000000 else s) >> 20))
        mask = (1 << B) - 1
    else:
        x = []
        for j in range(N):
            s = _lcg(ctx)
            x.append(src[j] + (1 / 256.0 if s & 0x8000 else -1 / 256.0))
        mask = fill
    return _renorm(x, g), mask


def _leaf(ctx, N, b, level, B, fill, src, g):
    off = _row(level, ctx.band)
    row = _CELT_PULSE_CACHE
    target = b - 1
    lo, hi = 0, row[off]
    for _ in range(6):
        mid = (lo + hi + 1) >> 1
        if row[off + mid] >= target:
            hi = mid
        else:
            lo = mid
    lower = -1 if lo == 0 else row[off + lo]
    q = lo if target - lower <= row[off + hi] - target else hi

    def cost(v):
        return 0 if v == 0 else row[off + v] + 1
    ctx.ctr -= cost(q)
    while ctx.ctr < 0 and q > 0:
        ctx.ctr += cost(q)
        q -= 1
        ctx.ctr -= cost(q)
    K = _k_of(q) if q > 0 else 0
    idx = ctx.dec.uniform(_v(N, K)) if K > 0 else 0
    if not ctx.synth:
        return None, 0
    if K == 0:
        return _empty_leaf(ctx, N, B, fill, src, g)
    y = _pvq_vector(N, K, idx)
    x = _renorm([float(t) for t in y], g)
    _spread(x, N, K, B, ctx.spread)
    if B <= 1:
        mask = 1
    else:
        L = N // B
        mask = 0
        for bb in range(B):
            if any(y[bb * L:(bb + 1) * L]):
                mask |= 1 << bb
    return x, mask


def _node(ctx, N, b, B, level, fill, src, g):
    """Узел моно-разбиения (RFC 6716 §4.3.4.4). Возвращает (вектор, маска)."""
    off = _row(level, ctx.band)
    if not (level != -1 and N > 2 and b > _CELT_PULSE_CACHE[off + _CELT_PULSE_CACHE[off]] + 12):
        return _leaf(ctx, N, b, level, B, fill, src, g)
    dec = ctx.dec
    N2 = N >> 1
    lvl2 = level - 1
    B_in = B
    qn = _qn(ctx, N2, b, lvl2, False)
    t0 = dec.tell_eighths()
    theta = _theta(ctx, qn, 'uniform' if B_in > 1 else 'tri') if qn > 1 else 0
    cost = dec.tell_eighths() - t0
    b -= cost
    d = _delta(theta, N2)
    if B_in > 1 and 0 < theta < 16384:
        if theta > 8192:
            d -= d >> (4 - lvl2)
        else:
            d = min(0, d + ((8 * N2) >> (5 - lvl2)))
    bm = max(0, min(b, _tdiv(b - d, 2)))
    bs = b - bm
    ctx.ctr -= cost
    # сигнал: веса, маски заполненности, источники половин
    m, s = _weights(theta)
    # расширение при B = 1, B' = ceil(B/2), урезание по θ с B', раздача
    if B_in == 1:
        fill = (fill & 1) | (fill << 1)
    B2 = (B_in + 1) >> 1
    if theta == 0:
        fill &= (1 << B2) - 1
    elif theta == 16384:
        fill &= ((1 << B2) - 1) << B2
    fm, fs_ = fill, fill >> B2
    sm = src[:N2] if src is not None else None
    ss = src[N2:] if src is not None else None
    gm, gs = g * m / 32768.0, g * s / 32768.0
    snap = ctx.ctr
    if bm >= bs:
        xm, mm = _node(ctx, N2, bm, B2, lvl2, fm, sm, gm)
        ex = bm - (snap - ctx.ctr)
        if ex > 24 and theta != 0:
            bs += ex - 24
        xs, ms = _node(ctx, N2, bs, B2, lvl2, fs_, ss, gs)
    else:
        xs, ms = _node(ctx, N2, bs, B2, lvl2, fs_, ss, gs)
        ex = bs - (snap - ctx.ctr)
        if ex > 24 and theta != 16384:
            bm += ex - 24
        xm, mm = _node(ctx, N2, bm, B2, lvl2, fm, sm, gm)
    if not ctx.synth:
        return None, 0
    return xm + xs, mm | (ms << (B_in >> 1))


def _sign_bit(ctx):
    if ctx.ctr >= 8:
        v = ctx.dec.raw(1)
        ctx.ctr -= 8
        return 1.0 if v == 0 else -1.0
    return 1.0


def _mono_band(ctx, N, b, B, level, tf, fill, src, g=1.0):
    """Процедура полосы моно. Возвращает (вектор в частотной раскладке, маска)."""
    if N == 1:
        v = _sign_bit(ctx)
        return ([v * g] if ctx.synth else None), 1
    B0 = B
    long = B0 == 1
    fill &= (1 << B) - 1                   # маска полосы -- B бит (в стерео половина несёт свои B бит)
    NB = N // B
    t = tf
    r = t if t > 0 else 0
    d = 0
    s = list(src) if (ctx.synth and src is not None) else None
    if t > 0:
        for k in range(r):
            if s is not None:
                _haar(s, N >> k, 1 << k)
            fill = _T1[fill & 15] | (_T1[fill >> 4] << 2)
        B >>= r
        NB <<= r
    while (NB & 1) == 0 and t < 0:
        if s is not None:
            _haar(s, NB, B)
        fill |= fill << B
        B <<= 1
        NB >>= 1
        t += 1
        d += 1
    n = NB >> r
    Q = B << r
    if s is not None and B > 1:
        s = _to_blocks(s, n, Q, long)
    x, mask = _node(ctx, N, b, B, level, fill, s, g)
    if not ctx.synth:
        return None, 0
    if B > 1:
        x = _from_blocks(x, n, Q, long)
    Bc, NBc = B, NB
    for _ in range(d):
        Bc >>= 1
        NBc <<= 1
        mask |= mask >> Bc
        _haar(x, NBc, Bc)
    for k in range(r):
        mask = _T2[mask]
        _haar(x, N >> k, 1 << k)
    mask &= (1 << B0) - 1
    return x, mask


def _stereo_band(ctx, N, b, B, LM, tf, fill, src):
    """Стерео-полоса. Возвращает (L, R, маска_mid, маска_side, вектор для фолдинга)."""
    dec = ctx.dec
    if N == 1:
        l = _sign_bit(ctx)
        r = _sign_bit(ctx)
        return [l], [r], 1, 1, [l]
    qn = _qn(ctx, N, b, LM, True)
    t0 = dec.tell_eighths()
    inv = 0
    if qn == 1:
        if b > 16 and ctx.ctr > 16:
            inv = dec.flag(2)
        theta = 0
    else:
        theta = _theta(ctx, qn, 'step' if N > 2 else 'uniform')
    cost = dec.tell_eighths() - t0
    b -= cost
    m, s = _weights(theta)
    fill0 = fill
    Bt = B                                     # урезание в стерео -- по B полосы ДО tf
    if theta == 0:
        fill &= (1 << Bt) - 1
    elif theta == 16384:
        fill &= ((1 << Bt) - 1) << Bt
    if N == 2:
        extra = 8 if 0 < theta < 16384 else 0
        bmain = b - extra
        ctx.ctr -= cost + extra
        sign = 1.0
        if extra:
            sign = 1.0 - 2.0 * dec.raw(1)
        xmain, mk = _mono_band(ctx, 2, bmain, B, LM, tf, fill0, src, 1.0)
        if not ctx.synth:
            return None, None, 0, 0, None
        other = [-sign * xmain[1], sign * xmain[0]]
        if theta > 8192:
            left, right = other, xmain
        else:
            left, right = xmain, other
        mw, sw = m / 32768.0, s / 32768.0
        left = [v * mw for v in left]
        right = [v * sw for v in right]
        L = [left[j] - right[j] for j in range(2)]
        R = [left[j] + right[j] for j in range(2)]
        if inv:
            R = [-v for v in R]
        return L, R, mk, mk, xmain
    d = _delta(theta, N)
    bm = max(0, min(b, _tdiv(b - d, 2)))
    bs = b - bm
    ctx.ctr -= cost
    snap = ctx.ctr
    fm, fs_ = fill, fill >> Bt
    mw, sw = m / 32768.0, s / 32768.0
    if bm >= bs:
        X, mm = _mono_band(ctx, N, bm, B, LM, tf, fm, src, 1.0)
        ex = bm - (snap - ctx.ctr)
        if ex > 24 and theta != 0:
            bs += ex - 24
        Y, ms = _mono_band(ctx, N, bs, B, LM, tf, fs_, src, sw)
    else:
        Y, ms = _mono_band(ctx, N, bs, B, LM, tf, fs_, src, sw)
        ex = bs - (snap - ctx.ctr)
        if ex > 24 and theta != 16384:
            bm += ex - 24
        X, mm = _mono_band(ctx, N, bm, B, LM, tf, fm, src, 1.0)
    if not ctx.synth:
        return None, None, 0, 0, None
    if ctx.band >= ctx.intensity:                              # intensity
        L = list(X)
        R = list(X)
    else:                                                      # сведение mid/side
        p = mw * sum(X[j] * Y[j] for j in range(N))
        q = sum(v * v for v in Y)
        el = mw * mw + q - 2 * p
        er = mw * mw + q + 2 * p
        if el < 6e-4 or er < 6e-4:
            L = list(X)
            R = list(X)
        else:
            a, c = 1 / math.sqrt(el), 1 / math.sqrt(er)
            L = [(mw * X[j] - Y[j]) * a for j in range(N)]
            R = [(mw * X[j] + Y[j]) * c for j in range(N)]
    if inv:
        R = [-v for v in R]
    return L, R, mm, ms, X


# ---------------------------------------------------------------- цикл по полосам
def _celt_decode_shapes(dec, f, frame_len, synth=False, seed=0):
    """Декод форм всех полос кадра + флаг anti-collapse + финальные биты точной энергии.
    synth=True: f.norm = [канал][бины от начала start-полосы], f.masks = [канал][полоса]; f.seed_out."""
    E = _CELT_EDGES
    LM, C, start, end = f.LM, f.C, f.start, f.end
    total = 64 * frame_len - f.anti_rsv
    carry = f.balance
    B_frame = (1 << LM) if f.transient else 1
    dual = f.dual
    base = E[start] << LM
    width_all = (E[end] << LM) - base
    buf = [[0.0] * width_all, [0.0] * width_all] if synth else None
    norm = [[0.0] * width_all for _ in range(C)] if synth else None
    masks = [[0] * 21 for _ in range(2)]
    ref_band = 0
    upd = True
    seedbox = _BandCtx()
    seedbox.seed = seed
    for i in range(start, end):
        t = dec.tell_eighths()
        if i != start:
            carry -= t
        ctx = _BandCtx()
        ctx.dec = dec
        ctx.band = i
        ctx.ctr = total - t - 1
        ctx.intensity = f.intensity
        ctx.spread = f.spread
        ctx.synth = synth
        ctx.seed = seedbox.seed
        if i < f.coded_bands:
            share = _tdiv(carry, min(3, f.coded_bands - i))
            b = max(0, min(16383, min(ctx.ctr + 1, f.pulses[i] + share)))
        else:
            b = 0
        N = (E[i + 1] - E[i]) << LM
        bs0 = (E[i] << LM) - base
        if C == 2 and dual and i == f.intensity:
            dual = 0
            if synth:
                for j in range(bs0):
                    buf[0][j] = (buf[0][j] + buf[1][j]) * 0.5
        src = [None, None]
        fillc = [(1 << B_frame) - 1, (1 << B_frame) - 1]
        if synth:
            # опорная полоса, правка RFC 8251 §9, источник, оценка заполненности
            if ((E[i] << LM) - N >= (E[start] << LM) or i == start + 1) and (upd or ref_band == 0):
                ref_band = i
            if i == start + 1:
                n1 = (E[start + 1] - E[start]) << LM
                n2 = (E[start + 2] - E[start + 1]) << LM
                if n2 > n1:
                    for bb in (0, 1):
                        buf[bb][n1:n1 + n2 - n1] = buf[bb][2 * n1 - n2:n1]
            if ref_band != 0 and (f.spread != 3 or B_frame > 1 or f.tf_res[i] < 0):
                s_off = max(0, (E[ref_band] << LM) - base - N)
                src = [buf[0][s_off:s_off + N], buf[1][s_off:s_off + N]]
                lo_abs = s_off + base
                f0 = ref_band
                while f0 > start and (E[f0] << LM) > lo_abs:
                    f0 -= 1
                f1 = f0
                while f1 < end and (E[f1] << LM) < lo_abs + N:
                    f1 += 1
                for c in range(2):
                    mk = 0
                    for j in range(f0, f1):
                        mk |= masks[min(c, C - 1)][j]
                    fillc[c] = mk
        if C == 1:
            x, mk = _mono_band(ctx, N, b, B_frame, LM, f.tf_res[i], fillc[0], src[0])
            if synth:
                norm[0][bs0:bs0 + N] = x
                masks[0][i] = masks[1][i] = mk
                if i != end - 1:
                    sq = math.sqrt(N)
                    buf[0][bs0:bs0 + N] = [v * sq for v in x]
        elif dual:
            half = b >> 1
            x0, m0 = _mono_band(ctx, N, half, B_frame, LM, f.tf_res[i], fillc[0], src[0])
            x1, m1 = _mono_band(ctx, N, half, B_frame, LM, f.tf_res[i], fillc[1], src[1])
            if synth:
                norm[0][bs0:bs0 + N] = x0
                norm[1][bs0:bs0 + N] = x1
                masks[0][i], masks[1][i] = m0, m1
                if i != end - 1:
                    sq = math.sqrt(N)
                    buf[0][bs0:bs0 + N] = [v * sq for v in x0]
                    buf[1][bs0:bs0 + N] = [v * sq for v in x1]
        else:
            fill = fillc[0] | fillc[1]              # OR масок каналов 0 и 1
            L, R, mm, ms, X = _stereo_band(ctx, N, b, B_frame, LM, f.tf_res[i], fill, src[0])
            if synth:
                norm[0][bs0:bs0 + N] = L
                norm[1][bs0:bs0 + N] = R
                masks[0][i] = masks[1][i] = mm | ms
                if i != end - 1:
                    sq = math.sqrt(N)
                    buf[0][bs0:bs0 + N] = [v * sq for v in X]
        seedbox.seed = ctx.seed
        upd = b > 8 * N
        carry += f.pulses[i] + t
    f.anti_collapse = dec.raw(1) if f.anti_rsv > 0 else 0
    left = 8 * frame_len - dec.tell()
    final = [[0] * 21 for _ in range(C)]
    for prio in (0, 1):
        for i in range(start, end):
            if left < C:
                break
            if f.fine_quant[i] >= 8 or f.fine_prio[i] != prio:
                continue
            for c in range(C):
                final[c][i] = dec.raw(1) + 1
                left -= 1
    f.final_fine = final
    if synth:
        f.norm = norm
        f.masks = masks
        f.seed_out = seedbox.seed
