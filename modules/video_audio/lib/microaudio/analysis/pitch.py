# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Мгновенная частота линий и события высоты: pitch_track, pitch_events.

Два шага. Грубый хребет -- пик спектра окна 10 мс (дополнение нулями, параболическая интерполяция).
Точный -- гетеродин: сигнал умножается на exp(-j·фаза грубого хребта), фильтр нижних частот нулевой
фазы оставляет только окрестность линии, и мгновенная частота = частота хребта + производная фазы
остатка. Так видны быстрые ступеньки (до отсчёта) и частотная модуляция с частотой до 400 Гц, которых
спектр с окном в десятки мс не различает.
"""
import cmath
import math
from ..core.common import ArgumentError, DEFAULT
from ..dsp.fft import fft, ifft, next_pow2, rfft
from .common import (Report, _an_scoped, _an_beast, _an_check_num, _an_hz, _an_input, _an_mix, _an_register_text, _an_text)

_PT_COARSE_MS = 10.0


def _pt_peaks(P, lo_k, hi_k, count, sep_bins):
    """Сильнейшие локальные максимумы спектра мощности с расстоянием >= sep_bins."""
    cand = [k for k in range(max(1, lo_k), min(len(P) - 1, hi_k)) if P[k] > P[k - 1] and P[k] >= P[k + 1]]
    cand.sort(key=lambda k: -P[k])
    out = []
    for k in cand:
        if all(abs(k - j) >= sep_bins for j in out):
            out.append(k)
            if len(out) >= count:
                break
    return out


def _pt_interp(P, k, df):
    a, b, c = (10.0 * math.log10(P[k - 1] + 1e-30), 10.0 * math.log10(P[k] + 1e-30), 10.0 * math.log10(P[k + 1] + 1e-30))
    den = a - 2 * b + c
    d = 0.5 * (a - c) / den if den < 0 else 0.0
    d = max(-0.5, min(0.5, d))
    return (k + d) * df, b - 0.25 * (a - c) * d


def _pt_coarse(x, sr, hop_ms, min_hz, max_hz, partials, h):
    """Грубые хребты: список кадров [(t_samples, [(hz, db), ...])]."""
    n = len(x)
    nw = max(32, int(_PT_COARSE_MS * sr / 1000.0))
    N = next_pow2(max(4096, 4 * nw))
    win = [0.5 - 0.5 * math.cos(2 * math.pi * (i + 0.5) / nw) for i in range(nw)]
    norm = 2.0 / sum(win)
    df = sr / N
    lo_k = int(min_hz / df)
    hi_k = int(min(max_hz, sr / 2.0) / df)
    sep = max(2, int(4.0 * sr / nw / df))
    step = max(1, int(round(max(hop_ms, 4.0) * sr / 1000.0)))
    frames = []
    h.stress((n // step + 1) * N * N.bit_length(), 'pitch.coarse')
    for c in range(0, n + 1, step):
        a = c - nw // 2
        seg = [x[a + i] * win[i] if 0 <= a + i < n else 0.0 for i in range(nw)]
        X = rfft(seg + [0.0] * (N - nw), state=h)
        P = [(z.real * z.real + z.imag * z.imag) * norm * norm for z in X]
        pk = _pt_peaks(P, lo_k, hi_k, partials, sep)
        frames.append((c, [_pt_interp(P, k, df) for k in pk]))
    return frames, step


def _pt_assign(frames, partials, floor):
    """Пики кадров -> линии по близости частоты. Линия: список (t, hz, db) по кадрам (None -- нет)."""
    lines = []
    for fi, (c, pk) in enumerate(frames):
        pk = [p for p in pk if p[1] >= floor]
        used = set()
        for ln in lines:
            last = next((v for v in reversed(ln) if v is not None), None)
            best = None
            for j, (f, d) in enumerate(pk):
                if j in used or last is None:
                    continue
                r = abs(f - last[0]) / last[0]
                if partials == 1 or r < 0.25:
                    if best is None or r < best[0]:
                        best = (r, j)
            if best is not None:
                used.add(best[1])
                ln.append(pk[best[1]])
            else:
                ln.append(None)
        for j, p in enumerate(pk):
            if j not in used and len(lines) < partials:
                lines.append([None] * fi + [p])
                used.add(j)
    for ln in lines:
        ln.extend([None] * (len(frames) - len(ln)))
    lines.sort(key=lambda ln: -sum(10 ** (p[1] / 10.0) for p in ln if p is not None))
    return lines


def _pt_fine(x, sr, step, line, others, hop_ms, amp_floor, bounds, h):
    """Точная мгновенная частота линии гетеродином. -> (hz[], db[]) по шагам hop_ms."""
    n = len(x)
    valid = [p[0] for p in line if p is not None]
    if not valid:
        return None
    fmin = min(valid)
    fmax = max(valid)
    cut = max(750.0, 0.5 * fmax)
    if others:
        cut = min(cut, 0.45 * min(others))
    cut = max(20.0, min(cut, 0.75 * fmin, 3000.0))
    # центр хребта по отсчётам: ближайший кадр с линией
    fc_frames = []
    last = valid[0]
    for p in line:
        if p is not None:
            last = p[0]
        fc_frames.append(last)
    N = next_pow2(n + 64)
    h.fear_value(N, 1 << 23, 1 << 12, 'pitch.fine')
    h.stress(3 * N * N.bit_length(), 'pitch.fine')
    y = [0j] * N
    ph = 0.0
    tw = 2.0 * math.pi / sr
    fcs = [0.0] * n
    for i in range(n):
        k = min(len(fc_frames) - 1, (i + step // 2) // step)
        f = fc_frames[k]
        fcs[i] = f
        y[i] = x[i] * complex(math.cos(ph), -math.sin(ph))
        ph += tw * f
        if ph > 1e6:
            ph = math.fmod(ph, 2.0 * math.pi)
    Y = fft(y, state=h)
    df = sr / N
    lo_c = 0.6 * cut
    hi_c = 1.4 * cut
    for k in range(N):
        f = k * df if k <= N // 2 else (k - N) * df
        a = abs(f)
        if a >= hi_c:
            Y[k] = 0j
        elif a > lo_c:
            Y[k] = Y[k] * (0.5 + 0.5 * math.cos(math.pi * (a - lo_c) / (hi_c - lo_c)))
    z = ifft(Y, state=h)
    inst = [None] * n
    amp = [0.0] * n
    k2 = sr / (2.0 * math.pi)
    prev = z[0]
    for i in range(n):
        v = z[i]
        amp[i] = 2.0 * abs(v)
        if i and min(amp[i - 1], amp[i]) >= amp_floor:
            d = v * prev.conjugate()
            if d != 0:
                residual = math.atan2(d.imag, d.real) * k2
                frequency = fcs[i] + residual
                if abs(residual) <= hi_c and bounds[0] <= frequency <= bounds[1] and frequency < sr / 2:
                    inst[i] = frequency
        prev = v
    inst[0] = inst[1] if n > 1 else inst[0]
    hz = []
    db = []
    hs = hop_ms * sr / 1000.0
    t = 0.0
    while t < n:
        a = max(0, int(round(t - hs / 2)))
        b = min(n, max(a + 1, int(round(t + hs / 2))))
        am = sum(amp[a:b]) / (b - a)
        w = sorted(f for f in inst[a:b] if f is not None)
        if am < amp_floor or not w or len(w) * 2 < b - a:
            hz.append(None)
            db.append(None)
        else:
            m = len(w)
            hz.append(w[m // 2] if m % 2 else 0.5 * (w[m // 2 - 1] + w[m // 2]))
            db.append(20.0 * math.log10(am))
        t += hs
    return hz, db


@_an_scoped
def pitch_track(audio, hop_ms=1.0, min_hz=50.0, max_hz=20000.0, partials=1, floor_db=-50.0, channel=-1,
                start_ms=None, end_ms=None, limits=DEFAULT, state=None):
    """Мгновенная частота сильнейших линий -> Report (kind 'pitch_track'): hop_ms, t0_ms,
    lines[{id, hz[], db[]}] (None -- линии нет в этот момент). db -- амплитуда линии, дБ (синус полной
    шкалы = 0). channel=-1 -- среднее каналов."""
    h = _an_beast(state, limits, 'pitch_track')
    _an_check_num(hop_ms, 'hop_ms', 0.0)
    if hop_ms < 0.1:
        raise ArgumentError('hop_ms must be >= 0.1')
    _an_check_num(min_hz, 'min_hz', 1.0)
    _an_check_num(max_hz, 'max_hz', 1.0)
    if max_hz <= min_hz:
        raise ArgumentError('max_hz must be above min_hz')
    _an_check_num(floor_db, 'floor_db', -200.0, 0.0)
    if not isinstance(partials, int) or isinstance(partials, bool) or partials < 1:
        raise ArgumentError('partials must be int >= 1')
    h.fear_value(partials, 32, 1, 'pitch_track.partials')
    chans, sr, roles, t0 = _an_input(audio, start_ms, end_ms, h, 'pitch_track')
    if not isinstance(channel, int) or isinstance(channel, bool):
        raise ArgumentError('channel must be int')
    if channel >= 0:
        if channel >= len(chans):
            raise ArgumentError('channel %d out of range (have %d)' % (channel, len(chans)))
        x = list(chans[channel])
    else:
        x = _an_mix(chans)
    n = len(x)
    h.fear_value(int(n * 1000.0 / sr / hop_ms), 1 << 20, 1 << 10, 'pitch_track.points')
    rep = Report(kind='pitch_track', sample_rate=sr, hop_ms=float(hop_ms), t0_ms=t0, lines=[])
    if n < 8:
        return rep
    with h.scope():
        h.charge(n * 96, 'pitch_track.work')
        frames, step = _pt_coarse(x, sr, hop_ms, min_hz, max_hz, partials, h)
        top = max((d for _c, pk in frames for _f, d in pk), default=None)
        if top is None:
            return rep
        floor = top + floor_db
        lines = _pt_assign(frames, partials, floor)
        amp_floor = 10 ** (floor / 20.0)
        for i, ln in enumerate(lines):
            others = []
            for j, o in enumerate(lines):
                if j == i:
                    continue
                both = [(p, q) for p, q in zip(ln, o) if p is not None and q is not None]
                if both and len(both) >= 0.3 * sum(1 for p in ln if p is not None):
                    others.append(min(abs(p[0] - q[0]) for p, q in both))
            r = _pt_fine(x, sr, step, ln, others, hop_ms, amp_floor, (min_hz, max_hz), h)
            if r is None:
                continue
            rep['lines'].append({'id': len(rep['lines']), 'hz': r[0], 'db': r[1]})
    return rep


# --------------------------------------------------------------------------- события
def _pe_median(v):
    w = sorted(v)
    m = len(w)
    return w[m // 2] if m % 2 else 0.5 * (w[m // 2 - 1] + w[m // 2])


def _pe_segments(hz):
    """Непрерывные участки с линией: [(a, b)) индексов."""
    segs = []
    a = None
    for i, v in enumerate(hz):
        if v is not None and a is None:
            a = i
        elif v is None and a is not None:
            segs.append((a, i))
            a = None
    if a is not None:
        segs.append((a, len(hz)))
    return segs


def _pe_mod(seg, hop):
    """Периодическое отклонение частоты на участке: (rate_hz, depth_hz, center_hz) или None.
    Тренд -- прямая МНК; спектр отклонения (ДПФ с дополнением нулями), пик 3..400 Гц выше медианы на 10 дБ,
    не меньше 4 периодов."""
    n = len(seg)
    if n < 8:
        return None
    xm = (n - 1) / 2.0
    ym = sum(seg) / n
    den = sum((i - xm) ** 2 for i in range(n))
    sl = sum((i - xm) * (y - ym) for i, y in enumerate(seg)) / den if den else 0.0
    dev = [seg[i] - (ym + sl * (i - xm)) for i in range(n)]
    fs = 1000.0 / hop
    N = next_pow2(max(256, 4 * n))
    win = [0.5 - 0.5 * math.cos(2 * math.pi * (i + 0.5) / n) for i in range(n)]
    X = rfft([dev[i] * win[i] for i in range(n)] + [0.0] * (N - n))
    mag = [abs(z) for z in X]
    df = fs / N
    lo = max(1, int(3.0 / df))
    hi = min(len(mag) - 2, int(min(400.0, fs / 2.0 * 0.9) / df))
    if hi <= lo + 2:
        return None
    k = max(range(lo, hi + 1), key=lambda i: mag[i])
    rate = k * df
    if rate * n * hop / 1000.0 < 4.0:
        return None
    band = sorted(mag[lo:hi + 1])
    med = band[len(band) // 2]
    if med <= 0 or 20.0 * math.log10(mag[k] / med) < 10.0:
        return None
    a, b, c = math.log(mag[k - 1] + 1e-30), math.log(mag[k] + 1e-30), math.log(mag[k + 1] + 1e-30)
    d = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) < 0 else 0.0
    rate = (k + max(-0.5, min(0.5, d))) * df
    # глубина -- амплитуда синуса, подогнанного МНК на найденной частоте
    w = 2.0 * math.pi * rate / fs
    sc = sum(dev[i] * math.cos(w * i) for i in range(n))
    ss = sum(dev[i] * math.sin(w * i) for i in range(n))
    depth = 2.0 * math.hypot(sc, ss) / n
    return rate, depth, ym


def _pe_events_line(hz, db, hop, t0):
    ev = []
    n = len(hz)
    segs = _pe_segments(hz)
    e3 = max(1, int(round(3.0 / hop)))
    for a, b in segs:
        # частота начала / конца -- медиана 3 мс после первых 3 мс (окно грубого шага захватывает тишину)
        head = [v for v in hz[min(a + e3, b - 1):min(b, a + 2 * e3)] if v is not None] or [hz[a]]
        tail = [v for v in hz[max(a, b - 2 * e3):max(a + 1, b - e3)] if v is not None] or [hz[b - 1]]
        ev.append({'t_ms': t0 + a * hop, 'kind': 'on', 'hz': _pe_median(head)})
        if b < n:
            ev.append({'t_ms': t0 + b * hop, 'kind': 'off', 'hz': _pe_median(tail)})
    # ступеньки: смена уровня частоты, переход <= 2 мс (в т. ч. через щель до 3 мс)
    k = max(2, int(round(3.0 / hop)))
    merged = []
    for a, b in segs:
        if merged and (a - merged[-1][1]) * hop <= 3.0:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    steps = []
    for a, b in merged:
        vals = hz[a:b]
        idx = [i for i in range(len(vals)) if vals[i] is not None]
        i = k
        G = max(1, int(round(2.0 / hop)))
        while i < len(vals) - k:
            hit = None
            for g in range(0, G + 1):
                if i - g - k < 0:
                    break
                before = [vals[j] for j in range(i - g - k, i - g) if vals[j] is not None]
                after = [vals[j] for j in range(i, i + k) if vals[j] is not None]
                if len(before) < 2 or len(after) < 2:
                    continue
                fb = _pe_median(before)
                fa = _pe_median(after)
                thr = max(0.03 * min(fb, fa), 30.0)
                spread = max(max(before) - min(before), max(after) - min(after))
                if abs(fa - fb) >= thr and abs(fa - fb) >= 3.0 * spread:   # плато с обеих сторон
                    hit = (g, fb, fa)
                    break
            if hit is None:
                i += 1
                continue
            g, fb, fa = hit
            t_i = i - g
            w10 = max(k, int(round(10.0 / hop)))
            e2 = max(1, int(round(2.0 / hop)))
            bw = [vals[j] for j in range(max(0, t_i - e2 - w10), max(0, t_i - e2)) if vals[j] is not None]
            aw = [vals[j] for j in range(i + e2, min(len(vals), i + e2 + w10)) if vals[j] is not None]
            jump = abs(fa - fb)
            sp10 = max([max(w_) - min(w_) for w_ in (bw, aw) if len(w_) >= 3] or [0.0])
            if sp10 > 0.5 * jump:                  # за 10 мс частота гуляет на полскачка: не плато, а модуляция
                i += 1
                continue
            if len(bw) >= 3 and abs(_pe_median(bw) - fb) < 0.5 * abs(fa - fb):
                fb = _pe_median(bw)
            if len(aw) >= 3 and abs(_pe_median(aw) - fa) < 0.5 * abs(fa - fb):
                fa = _pe_median(aw)
            gap = sum(1 for j in range(t_i, i) if vals[j] is None) * hop
            steps.append(a + t_i)
            ev.append({'t_ms': t0 + (a + t_i) * hop, 'kind': 'step', 'from_hz': fb, 'to_hz': fa,
                       'dur_ms': g * hop, 'gap_ms': gap})
            i += 2 * k
    # модуляция и глиссандо -- по участкам между ступеньками
    cuts = sorted(set([a for a, b in merged] + steps + [b for a, b in merged]))
    pieces = []
    starts = set(a for a, _b in merged)
    ends = set(b for _a, b in merged)
    for a, b in merged:
        inner = [c for c in cuts if a < c < b]
        bounds = [a] + inner + [b]
        for p, q in zip(bounds, bounds[1:]):
            pieces.append((p, q))
    for p, q in pieces:
        for a, b in _pe_segments(hz[p:q]):
            a, b = a + p, b + p
            if b - a < 4:
                continue
            # Равномерная по времени сетка обязательна для модуляции. Пропуски
            # делят линию, хотя соседние плато могут всё ещё образовать ступеньку.
            edge = max(1, int(round(1.0 / hop)))
            core = hz[a + edge:b - edge] or hz[a:b]
            mod = _pe_mod(core, hop)
            if mod is not None:
                ev.append({'t_ms': t0 + a * hop, 'kind': 'mod', 'dur_ms': (b - a) * hop, 'rate_hz': mod[0],
                           'depth_hz': mod[1], 'center_hz': mod[2]})
            depth = mod[1] if mod else 0.0
            ev.extend(_pe_glides(hz, a + (e3 if a in steps or a in starts else 0),
                                 b - (e3 if b in steps or b in ends else 0), hop, t0, depth))
    ev.sort(key=lambda e: (e['t_ms'], e['kind']))
    return ev


def _pe_glides(hz, p, q, hop, t0, depth):
    """Монотонное изменение >= 1 полутона дольше 2 мс (сглаживание 3 мс); внутри модуляции -- только
    если изменение больше 3 глубин модуляции."""
    k = max(1, int(round(1.5 / hop)))
    sm = []
    for i in range(p, q):
        w = [hz[j] for j in range(max(p, i - k), min(q, i + k + 1)) if hz[j] is not None]
        sm.append(_pe_median(w) if w else None)
    out = []
    i = 0
    m = len(sm)
    while i < m - 1:
        if sm[i] is None:
            i += 1
            continue
        j = i
        d0 = 0
        while j + 1 < m and sm[j + 1] is not None:
            dd = sm[j + 1] - sm[j]
            sgn = 1 if dd > 0.002 * sm[j] else (-1 if dd < -0.002 * sm[j] else 0)
            if sgn == 0:
                break
            if d0 == 0:
                d0 = sgn
            elif sgn != d0:
                break
            j += 1
        if j > i:
            f0, f1 = sm[i], sm[j]
            dur = (j - i) * hop
            if dur > 2.0 and abs(math.log2(f1) - math.log2(f0)) >= 1.0 / 12.0 and abs(f1 - f0) > 3.0 * 2.0 * depth:
                seg = sm[i:j + 1]
                out.append({'t_ms': t0 + (p + i) * hop, 'kind': 'glide', 'from_hz': f0, 'to_hz': f1,
                            'dur_ms': dur, 'curve': _pe_curve(seg)})
            i = j
        else:
            i += 1
    return out


def _pe_curve(seg):
    """'lin' -- прямая в Гц ложится лучше, 'exp' -- в логарифме частоты."""
    n = len(seg)

    def resid(vals):
        xm = (n - 1) / 2.0
        ym = sum(vals) / n
        den = sum((i - xm) ** 2 for i in range(n))
        sl = sum((i - xm) * (y - ym) for i, y in enumerate(vals)) / den if den else 0.0
        r = sum((vals[i] - (ym + sl * (i - xm))) ** 2 for i in range(n))
        rng = max(vals) - min(vals) or 1.0
        return r / (rng * rng)
    lin = resid(seg)
    ex = resid([math.log(v) for v in seg])
    return 'exp' if ex < lin else 'lin'


def _check_pitch_report(report, h):
    rate = report.get('sample_rate')
    if type(rate) is not int or rate <= 0:
        raise ArgumentError('pitch_events: invalid sample_rate in pitch_track report')
    _an_check_num(report.get('hop_ms'), 'hop_ms', 0.1)
    _an_check_num(report.get('t0_ms'), 't0_ms', 0.0)
    lines = report.get('lines')
    if not isinstance(lines, (list, tuple)):
        raise ArgumentError('pitch_events: expected lines in pitch_track report')
    h.fear_value(len(lines), 32, 1, 'pitch_events.lines')
    ids = set()
    for line in lines:
        if not isinstance(line, dict):
            raise ArgumentError('pitch_events: invalid pitch_track line')
        ident = line.get('id')
        if type(ident) is not int or ident < 0 or ident in ids:
            raise ArgumentError('pitch_events: invalid or duplicate line id')
        ids.add(ident)
        hz, db = line.get('hz'), line.get('db')
        if not isinstance(hz, (list, tuple)) or not isinstance(db, (list, tuple)) or len(hz) != len(db):
            raise ArgumentError('pitch_events: hz and db must have matching lengths')
        h.stress(len(hz), 'pitch_events.report')
        for frequency, level in zip(hz, db):
            if frequency is None and level is None:
                continue
            if type(frequency) not in (int, float) or not 0 < frequency < rate / 2:
                raise ArgumentError('pitch_events: frequency outside (0, sample_rate/2)')
            _an_check_num(level, 'pitch_track db')


@_an_scoped
def pitch_events(audio_or_track, hop_ms=1.0, min_hz=50.0, max_hz=20000.0, partials=1, floor_db=-50.0,
                 channel=-1, start_ms=None, end_ms=None, limits=DEFAULT, state=None):
    """События высоты -> Report (kind 'pitch_events'): events[] с kind 'step' (from_hz, to_hz, dur_ms, gap_ms),
    'glide' (from_hz, to_hz, dur_ms, curve 'lin'|'exp'), 'mod' (rate_hz, depth_hz, center_hz, dur_ms),
    'on' / 'off' (hz); у каждого t_ms и line. Вход -- звук или готовый отчёт pitch_track."""
    if isinstance(audio_or_track, dict) and audio_or_track.get('kind') == 'pitch_track':
        tr = audio_or_track
        h = _an_beast(state, limits, 'pitch_events')
        _check_pitch_report(tr, h)
    else:
        tr = pitch_track(audio_or_track, hop_ms, min_hz, max_hz, partials, floor_db, channel, start_ms, end_ms,
                         limits, state)
        h = _an_beast(state, limits, 'pitch_events')
    hop = tr['hop_ms']
    evs = []
    for ln in tr['lines']:
        h.stress(len(ln['hz']) * 8, 'pitch_events')
        for e in _pe_events_line(ln['hz'], ln['db'], hop, tr['t0_ms']):
            e['line'] = ln['id']
            evs.append(e)
    evs.sort(key=lambda e: (e['t_ms'], e['line']))
    return Report(kind='pitch_events', sample_rate=tr['sample_rate'], hop_ms=hop, t0_ms=tr['t0_ms'],
                  events=evs, lines=len(tr['lines']))


_PT_TITLE = ('Pitch track of a sound: the exact frequency of its strongest tonal line over time. "-" = the line '
             'is silent at that moment.')
_PE_TITLE = ('Pitch events of a sound: steps (jumps in under 2 ms), glides (smooth slides), modulation '
             '(periodic wobble of the frequency: vibrato or FM) and where tonal lines start and stop.')


def _pe_line(e):
    k = e['kind']
    if k == 'step':
        s = 'step %s -> %s Hz in %.1f ms' % (_an_hz(e['from_hz']), _an_hz(e['to_hz']), e['dur_ms'])
        if e.get('gap_ms'):
            s += ' (silent gap %.1f ms)' % e['gap_ms']
        return s
    if k == 'glide':
        return 'glide %s -> %s Hz over %.1f ms (%s curve)' % (_an_hz(e['from_hz']), _an_hz(e['to_hz']), e['dur_ms'],
                                                              'exponential' if e['curve'] == 'exp' else 'linear')
    if k == 'mod':
        return 'modulation %.1f Hz rate, +/-%.1f Hz depth around %s Hz, for %.1f ms' % (
            e['rate_hz'], e['depth_hz'], _an_hz(e['center_hz']), e['dur_ms'])
    return '%s at %s Hz' % ('tone starts' if k == 'on' else 'tone stops', _an_hz(e['hz']))


def _pe_text(r, title=None, footer=None, fence=True):
    head = ['times in ms from the start of the sound; %d tonal line(s) tracked' % r['lines']]
    body = ['time ms | line | event']
    for e in r['events']:
        body.append('%7.1f | %4d | %s' % (e['t_ms'], e['line'], _pe_line(e)))
    if len(body) == 1:
        body.append('      - |    - | no pitch events')
    return _an_text(_PE_TITLE if title is None else title, head, body,
                    'End of pitch_events.' if footer is None else footer, fence)


def _pt_text(r, title=None, footer=None, fence=True, every_ms=None):
    hop = r['hop_ms']
    n = max((len(l['hz']) for l in r['lines']), default=0)
    k = 1
    if every_ms:
        k = max(1, int(round(every_ms / hop)))
    elif n > 300:
        k = int(math.ceil(n / 300.0))
    head = ['%d rows of %.1f ms; frequency in Hz : level in dB (full-scale sine = 0)' % ((n + k - 1) // k, hop * k)]
    body = ['time ms | ' + ' | '.join('line %d' % l['id'] for l in r['lines'])]
    for i in range(0, n, k):
        cells = []
        for l in r['lines']:
            v = l['hz'][i] if i < len(l['hz']) else None
            d = l['db'][i] if i < len(l['db']) else None
            cells.append(('%s:%d' % (_an_hz(v), round(d))) if v is not None else '-')
        body.append('%7.1f | %s' % (r['t0_ms'] + i * hop, ' | '.join(cells)))
    return _an_text(_PT_TITLE if title is None else title, head, body,
                    'End of pitch_track.' if footer is None else footer, fence)


_an_register_text('pitch_events', _pe_text)
_an_register_text('pitch_track', _pt_text)
