# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Громкость по ITU-R BS.1770-4 / EBU R128 и истинный пик.

K-фильтр -- два биквада (полка + ФВЧ), коэффициенты считаются для любой частоты дискретизации из
аналоговых прототипов (билинейное преобразование с предыскажением). Стробирование: блоки 400 мс с
перекрытием 75%, абсолютный порог -70 LUFS, относительный -10 LU. Для звуков короче 400 мс
интегральная громкость по стандарту не определена -- для них whole_lufs (весь звук без стробирования).

Истинный пик -- передискретизация x4 полифазным КИХ-фильтром (окно Кайзера, 32 отвода на фазу). Чтобы не
гонять фильтр по всему файлу, интерполяция считается только около отсчётов не тише пика по отсчётам
минус 6 дБ: межотсчётный выброс у нормального сигнала меньше этого запаса.
"""
import math
import operator
from ..core.common import DEFAULT
from .common import (Report, _an_scoped, _an_beast, _an_fmt, _an_input, _an_register_text, _an_text)

_LU_ABS_GATE = -70.0
_LU_REL_GATE = -10.0
_LU_TP_PHASES = 4
_LU_TP_TAPS = 32


def _lu_coeffs(sr):
    """K-фильтр для частоты sr: [(b0, b1, b2, a1, a2), (b0, b1, b2, a1, a2)]."""
    f0 = 1681.974450955533
    G = 3.999843853973347
    Q = 0.7071752369554196
    K = math.tan(math.pi * f0 / sr)
    Vh = 10.0 ** (G / 20.0)
    Vb = Vh ** 0.4996667741545416
    a0 = 1.0 + K / Q + K * K
    s1 = ((Vh + Vb * K / Q + K * K) / a0, 2.0 * (K * K - Vh) / a0, (Vh - Vb * K / Q + K * K) / a0,
          2.0 * (K * K - 1.0) / a0, (1.0 - K / Q + K * K) / a0)
    f0 = 38.13547087602444
    Q = 0.5003270373238773
    K = math.tan(math.pi * f0 / sr)
    a0 = 1.0 + K / Q + K * K
    s2 = (1.0, -2.0, 1.0, 2.0 * (K * K - 1.0) / a0, (1.0 - K / Q + K * K) / a0)
    return [s1, s2]


def _lu_filter(x, coeffs):
    for b0, b1, b2, a1, a2 in coeffs:
        y = [0.0] * len(x)
        x1 = x2 = y1 = y2 = 0.0
        for i, v in enumerate(x):
            o = b0 * v + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
            x2, x1 = x1, v
            y2, y1 = y1, o
            y[i] = o
        x = y
    return x


def _lu_weight(role, nch):
    r = (role or '').lower()
    if 'lfe' in r:
        return 0.0
    if any(k in r for k in ('surround', 'side', 'rear', 'back')):
        return 1.41
    return 1.0


def _lu_lufs(ms):
    return -0.691 + 10.0 * math.log10(ms) if ms > 0 else None


def _lu_tp_kernel():
    """Полифазный КИХ x4: синк с окном Кайзера (beta 8), 128 отводов -> 4 фазы по 32."""
    L = _LU_TP_PHASES * _LU_TP_TAPS
    beta = 8.0

    def i0(x):
        s = 1.0
        t = 1.0
        for k in range(1, 30):
            t *= (x / (2.0 * k)) ** 2
            s += t
        return s
    c = (L - 1) / 2.0
    h = []
    for n in range(L):
        t = (n - c) / _LU_TP_PHASES
        sinc = 1.0 if t == 0 else math.sin(math.pi * t) / (math.pi * t)
        w = i0(beta * math.sqrt(max(0.0, 1.0 - ((n - c) / c) ** 2))) / i0(beta)
        h.append(sinc * w)
    phases = []
    for p in range(_LU_TP_PHASES):
        taps = h[p::_LU_TP_PHASES]
        phases.append(taps)
    # нормировка: сумма каждой фазы = 1
    return [[v / sum(ph) for v in ph] for ph in phases]


_LU_KERNEL = None


def _lu_true_peak(x, h):
    """Истинный пик канала (линейный) и пик по отсчётам."""
    global _LU_KERNEL
    if _LU_KERNEL is None:
        _LU_KERNEL = tuple(tuple(p) for p in _lu_tp_kernel())
    ker = _LU_KERNEL
    n = len(x)
    if n == 0:
        return 0.0, 0.0
    sp = max(abs(v) for v in x)
    if sp == 0:
        return 0.0, 0.0
    thr = sp * 10 ** (-6.0 / 20.0)
    T = _LU_TP_TAPS
    half = T // 2
    tp = sp
    js = set()
    for i in range(n):
        if abs(x[i]) >= thr:
            js.add(i - 1)
            js.add(i)
    h.stress(len(js) * _LU_TP_PHASES * T, 'loudness.true_peak')
    xp = [0.0] * half + list(x) + [0.0] * half
    rk = [tuple(reversed(ph)) for ph in ker]
    mul = operator.mul
    for j in js:
        seg = xp[j + 1:j + 1 + T]
        if len(seg) < T:
            continue
        for ph in rk:
            v = abs(sum(map(mul, seg, ph)))
            if v > tp:
                tp = v
    return tp, sp


@_an_scoped
def loudness(audio, start_ms=None, end_ms=None, limits=DEFAULT, state=None):
    """Громкость -> Report (kind 'loudness'): integrated_lufs (None короче 400 мс), whole_lufs,
    momentary_max_lufs, short_term_max_lufs (None короче 3 с), true_peak_dbtp, sample_peak_dbfs, per_channel."""
    h = _an_beast(state, limits, 'loudness')
    chans, sr, roles, t0 = _an_input(audio, start_ms, end_ms, h, 'loudness')
    n = len(chans[0]) if chans else 0
    co = _lu_coeffs(sr)
    rep = Report(kind='loudness', sample_rate=sr, start_ms=t0, duration_ms=n * 1000.0 / sr)
    with h.scope():
        h.charge(n * len(chans) * 40, 'loudness.work')
        h.stress(n * len(chans) * 12, 'loudness.filter')
        sq = []
        per = []
        weights = [_lu_weight(roles[c], len(chans)) for c in range(len(chans))]
        for c, x in enumerate(chans):
            y = _lu_filter(x, co)
            p = [0.0]
            s = 0.0
            for v in y:
                s += v * v
                p.append(s)
            sq.append(p)
            tp, sp = _lu_true_peak(x, h)
            per.append({'role': roles[c], 'weight': weights[c],
                        'whole_lufs': _lu_lufs(s / n) if n else None,
                        'true_peak_dbtp': 20.0 * math.log10(tp) if tp > 0 else None,
                        'sample_peak_dbfs': 20.0 * math.log10(sp) if sp > 0 else None})

        def z(a, b):
            if b <= a:
                return 0.0
            return sum(weights[c] * (sq[c][b] - sq[c][a]) / (b - a) for c in range(len(chans)))
        whole = _lu_lufs(z(0, n)) if n else None
        blk = int(round(0.4 * sr))
        hop = int(round(0.1 * sr))
        integ = None
        if n >= blk:
            zs = [z(a, a + blk) for a in range(0, n - blk + 1, hop)]
            g1 = [v for v in zs if v > 0 and _lu_lufs(v) > _LU_ABS_GATE]
            if g1:
                rel = _lu_lufs(sum(g1) / len(g1)) + _LU_REL_GATE
                g2 = [v for v in g1 if _lu_lufs(v) > rel]
                if g2:
                    integ = _lu_lufs(sum(g2) / len(g2))
        step = max(1, int(round(0.01 * sr)))
        if n >= blk:
            mm = max((z(a, a + blk) for a in range(0, n - blk + 1, step)), default=0.0)
        else:
            mm = z(0, n)
        st_n = int(round(3.0 * sr))
        stm = None
        if n >= st_n:
            stm = _lu_lufs(max(z(a, a + st_n) for a in range(0, n - st_n + 1, step)))
    tps = [p['true_peak_dbtp'] for p in per if p['true_peak_dbtp'] is not None]
    sps = [p['sample_peak_dbfs'] for p in per if p['sample_peak_dbfs'] is not None]
    rep.update(integrated_lufs=integ, whole_lufs=whole, momentary_max_lufs=_lu_lufs(mm),
               short_term_max_lufs=stm, true_peak_dbtp=max(tps) if tps else None,
               sample_peak_dbfs=max(sps) if sps else None, per_channel=per)
    return rep


_LU_TITLE = ('Loudness of a sound by ITU-R BS.1770 / EBU R128: LUFS are loudness units relative to full scale; '
             'true peak includes peaks between samples.')


def _lu_text(r, title=None, footer=None, fence=True):
    head = ['%.1f ms, %d Hz, %d channel(s)' % (r['duration_ms'], r['sample_rate'], len(r['per_channel']))]
    body = ['measure                 | value',
            'whole sound, LUFS       | %s' % _an_fmt(r['whole_lufs']),
            'integrated, LUFS        | %s' % (_an_fmt(r['integrated_lufs']) if r['integrated_lufs'] is not None
                                            else '- (sound shorter than 400 ms)'),
            'momentary max, LUFS     | %s' % _an_fmt(r['momentary_max_lufs']),
            'short-term max, LUFS    | %s' % (_an_fmt(r['short_term_max_lufs']) if r['short_term_max_lufs'] is not None
                                            else '- (sound shorter than 3 s)'),
            'true peak, dBTP         | %s' % _an_fmt(r['true_peak_dbtp']),
            'sample peak, dBFS       | %s' % _an_fmt(r['sample_peak_dbfs'])]
    for p in r['per_channel']:
        body.append('channel %-15s | %s LUFS, true peak %s dBTP' % (p['role'], _an_fmt(p['whole_lufs']),
                                                                   _an_fmt(p['true_peak_dbtp'])))
    if r['true_peak_dbtp'] is not None and r['true_peak_dbtp'] > 0:
        head.append('WARNING: true peak above 0 dBTP -- the sound will clip after conversion')
    return _an_text(_LU_TITLE if title is None else title, head, body,
                    'End of loudness.' if footer is None else footer, fence)


_an_register_text('loudness', _lu_text)
