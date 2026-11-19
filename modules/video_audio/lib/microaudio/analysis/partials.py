# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разбор линий спектра: из чего сделан звук.

Спектр высокого разрешения на весь отрезок (окно Блэкмана-Харриса, дополнение нулями в пределах бюджета),
линии -- локальные максимумы с интерполяцией. Измерения -- уровни, время жизни каждой линии,
кратность основному тону, равноотстоящие боковые, пары вокруг подавленной несущей, суб-октава. Вердикт и
догадки о способе синтеза -- отдельно, с basis: на каких числах основаны.
"""
import math
from itertools import islice
from ..core.common import ArgumentError, DEFAULT
from ..dsp.fft import fft, ifft, next_pow2, rfft
from .common import (Report, _an_scoped, _an_beast, _an_check_num, _an_db, _an_hz, _an_input, _an_mix, _an_register_text,
                     _an_text)
from .envelope import _env_curve

_PA_BH = (0.35875, 0.48829, 0.14128, 0.01168)


def _pa_fft_length(n):
    # Above the existing soft FFT budget, reduce zero padding before increasing
    # the transform size. Keep every input sample and the actual bin width.
    return max(next_pow2(n), min(next_pow2(max(65536, 8 * n)), 1 << 22))


def _pa_spectrum(x, sr, h):
    n = len(x)
    N = _pa_fft_length(n)
    h.fear_value(N, 1 << 22, 1 << 12, 'partials.fft')
    h.stress(N * N.bit_length(), 'partials.fft')
    a0, a1, a2, a3 = _PA_BH
    tp = 2.0 * math.pi / max(1, n - 1)
    win = [a0 - a1 * math.cos(tp * i) + a2 * math.cos(2 * tp * i) - a3 * math.cos(3 * tp * i) for i in range(n)]
    X = rfft([x[i] * win[i] for i in range(n)] + [0.0] * (N - n), state=h)
    g = 2.0 / sum(win)
    P = [(z.real * z.real + z.imag * z.imag) * g * g for z in X]   # синус амплитуды A -> пик A^2
    return P, sr / N, N / max(1, n)


def _pa_lines(P, df, zp, floor_db, max_lines, sr):
    """Линии: (hz, db). Пик выше флангов (1.5..3 полуширины лепестка) на 10 дБ."""
    db = [10.0 * math.log10(p + 1e-30) for p in P]
    top = max(db)
    floor = top + floor_db
    half = max(2, int(round(4 * zp)))                 # полуширина главного лепестка BH, бинов
    out = []
    n = len(db)
    for k in range(2, n - 2):
        v = db[k]
        if v < floor or v <= db[k - 1] or v < db[k + 1]:
            continue
        l0, l1 = max(0, k - 3 * half), max(0, k - int(1.5 * half))
        r0, r1 = min(n, k + int(1.5 * half) + 1), min(n, k + 3 * half + 1)
        sides = []
        if l1 > l0:
            sides.append(max(db[l0:l1]))
        if r1 > r0:
            sides.append(max(db[r0:r1]))
        if sides and v - min(sides) < 10.0:
            continue
        a, b, c = db[k - 1], v, db[k + 1]
        den = a - 2 * b + c
        d = 0.5 * (a - c) / den if den < 0 else 0.0
        d = max(-0.5, min(0.5, d))
        out.append(((k + d) * df, b - 0.25 * (a - c) * d))
    out.sort(key=lambda t: -t[1])
    return out[:max_lines]


def _pa_life_all(x, sr, freqs, h):
    """Время жизни и пиковый уровень линий: огибающая в полосе +-max(30 Гц, 1%) вокруг каждой (за ней --
    спад приподнятым косинусом ещё на столько же), шаг 1 мс; уровень -- дБ, синус полной шкалы = 0. Спектр считается один раз; полоса каждой линии переносится к нулю и обращается коротким
    обратным FFT (частота отсчётов огибающей -- несколько кГц, этого хватает на 1 мс)."""
    n = len(x)
    if n == 0 or not freqs:
        return [(0.0, 0.0, None, -120.0) for _f in freqs]
    N = next_pow2(n + 64)
    h.fear_value(N, 1 << 23, 1 << 12, 'partials.life.fft')
    h.stress(2 * N * N.bit_length(), 'partials.life.fft')
    X = fft(list(x) + [0.0] * (N - n), state=h)
    df = sr / N
    out = []
    for f in freqs:
        w = max(30.0, 0.01 * f)
        k0 = max(1, int((f - 2.0 * w) / df))
        k1 = min(N // 2 - 1, int((f + 2.0 * w) / df) + 1)
        span = k1 - k0 + 1
        M = next_pow2(max(span, int(math.ceil(4000.0 / df))))
        M = min(M, N)
        h.stress(M * M.bit_length() + span, 'partials.life.band')
        Z = [0j] * M
        for k in range(k0, k1 + 1):
            dv = abs(k * df - f)
            wt = 1.0 if dv <= w else (0.5 + 0.5 * math.cos(math.pi * (dv - w) / w) if dv < 2.0 * w else 0.0)
            if wt > 0.0:
                Z[(k - k0) % M] = X[k] * wt
        z = ifft(Z, state=h)
        r = sr * M / N
        m_out = int(n * M / N) + 1
        g = (2.0 * M / N) ** 2
        p = [(v.real * v.real + v.imag * v.imag) * g for v in z[:m_out]]
        db = _env_curve(p, r, 1.0, 2.0)
        if not db:
            out.append((0.0, 0.0, None, -120.0))
            continue
        # пик -- не ближе к краям отрезка, чем звенит фильтр полосы (обрыв на краю -- широкополосный щелчок)
        cut = min(len(db) // 4, int(math.ceil(1000.0 / (2.0 * w))))
        m = max(range(cut, len(db) - cut), key=lambda i: db[i])
        mx = db[m]
        on = next((i for i in range(len(db)) if db[i] >= mx - 20.0), 0)
        off = next((i for i in range(len(db) - 1, -1, -1) if db[i] >= mx - 20.0), len(db) - 1)
        dec = next((i - m for i in range(m, len(db)) if db[i] < mx - 20.0), None)
        out.append((float(on), float(off), (float(dec) if dec is not None else None), mx))
    return out


def _pa_f0(lines):
    """Основной тон: кандидат 30 Гц..5 кГц, при котором кратные линии (+-1%) объясняют наибольшую долю
    энергии; среди кандидатов не хуже 0.9 x лучшего -- самый высокий (не суб-октава)."""
    if not lines:
        return None, 0.0
    e = [10 ** (d / 10.0) for _f, d in lines]
    tot = sum(e)
    cands = set()
    for f, _d in lines[:12]:
        for k in range(1, 9):
            c = f / k
            if 30.0 <= c <= 5000.0:
                cands.add(round(c, 3))
    scored = []
    for c in cands:
        s = 0.0
        ks = []
        top_hit = False
        for li, ((f, _d), ei) in enumerate(zip(lines, e)):
            m = f / c
            km = round(m)
            if 1 <= km <= 16 and abs(m - km) <= min(0.05, 0.01 * km):   # высокие номера совпадают случайно
                s += ei
                ks.append(km)
                if li == 0:
                    top_hit = True
        ks = sorted(set(ks))
        run = best_run = 1 if ks else 0
        for a, b in zip(ks, ks[1:]):
            run = run + 1 if b == a + 1 else 1
            best_run = max(best_run, run)
        low = any(k <= 2 for k in ks)
        if (len(ks) >= 2 and (low or best_run >= 4)) or (len(ks) == 1 and top_hit and ks[0] == 1):
            scored.append((s / tot, c))
    if not scored:
        return None, 0.0
    best = max(sc for sc, _c in scored)
    ok = [c for sc, c in scored if sc >= 0.9 * best]
    c = max(ok)
    # уточнить по линиям: МНК f = k*f0
    num = den = 0.0
    sc = 0.0
    for (f, _d), ei in zip(lines, e):
        m = f / c
        km = round(m)
        if 1 <= km <= 16 and abs(m - km) <= min(0.05, 0.01 * km):
            num += ei * f * km
            den += ei * km * km
            sc += ei
    f0 = num / den if den else c
    return (f0 if sc / tot >= 0.5 else None), sc / tot


def _pa_in_group(sb, f):
    c = sb['center_hz']
    d = sb['spacing_hz']
    k = (f - c) / d
    return abs(k - round(k)) * d <= max(2.0, 0.01 * d) and abs(round(k)) <= 6


def _pa_near(lines, f, tol):
    for i, (g, _d) in enumerate(lines):
        if abs(g - f) <= tol:
            return i
    return None


@_an_scoped
def partials(audio, start_ms=None, end_ms=None, max_lines=24, floor_db=-50.0, channel=-1, limits=DEFAULT,
             state=None):
    """Линии спектра и их связи -> Report (kind 'partials'). См. описание модуля и README."""
    h = _an_beast(state, limits, 'partials')
    if not isinstance(max_lines, int) or isinstance(max_lines, bool) or max_lines < 1:
        raise ArgumentError('max_lines must be int >= 1')
    h.fear_value(max_lines, 128, 1, 'partials.max_lines')
    _an_check_num(floor_db, 'floor_db', -200.0, 0.0)
    chans, sr, roles, t0 = _an_input(audio, start_ms, end_ms, h, 'partials')
    if not isinstance(channel, int) or isinstance(channel, bool):
        raise ArgumentError('channel must be int')
    if channel >= 0:
        if channel >= len(chans):
            raise ArgumentError('channel %d out of range (have %d)' % (channel, len(chans)))
        x = list(chans[channel])
    else:
        x = _an_mix(chans)
    n = len(x)
    rep = Report(kind='partials', sample_rate=sr, start_ms=t0, duration_ms=n * 1000.0 / sr)
    if n < 16 or max(abs(v) for v in x) == 0.0:
        rep.update(lines=[], f0_hz=None, harmonic=[], inharmonic=[], inharmonicity=None, tonal_fraction=0.0,
                   sidebands=[], ring_pairs=[], subharmonic=False, lines_outlive_f0=False, noise_band_hz=None,
                   verdict='silence', basis='no signal')
        return rep
    with h.scope():
        h.charge(8 * _pa_fft_length(n) * 3, 'partials.work')
        P, df, zp = _pa_spectrum(x, sr, h)
        lines = _pa_lines(P, df, zp, floor_db, max_lines, sr)
        # доля энергии в линиях (тональность) и полоса шума
        half = max(2, int(round(4 * zp)))
        tot = sum(islice(P, 1, None))
        tonal = 0.0
        right = 1  # DC is outside both numerator and denominator.
        for f, _d in sorted(lines):
            k = int(round(f / df))
            left = max(right, k - half)
            right = min(len(P), k + half + 1)
            tonal += sum(P[left:right])
        tonal_fraction = tonal / tot if tot > 0 else 0.0
        acc = 0.0
        lo_f = hi_f = None
        for k in range(1, len(P)):
            acc += P[k]
            if lo_f is None and acc >= 0.1 * tot:
                lo_f = k * df
            if hi_f is None and acc >= 0.9 * tot:
                hi_f = k * df
        info = []
        h.stress(len(lines) * 4 * n, 'partials.life')
        for (f, d), (on, off, dec, pk) in zip(lines, _pa_life_all(x, sr, [f for f, _d in lines], h)):
            info.append({'hz': f, 'db': d, 'peak_db': pk, 'onset_ms': t0 + on, 'offset_ms': t0 + off,
                         'decay_ms_20': dec})
    # вес линии -- больший из среднего и пикового уровня: у затухающего звука среднее по окну занижает
    # быстро гаснущие линии (основной тон колокола)
    order = sorted(range(len(lines)), key=lambda i: -max(info[i]['db'], info[i]['peak_db']))
    info = [info[i] for i in order]
    lines = [lines[i] for i in order]
    f0, share = _pa_f0([(it['hz'], max(it['db'], it['peak_db'])) for it in info])
    harm, inharm = [], []
    for i, (f, _d) in enumerate(lines):
        if f0:
            m = f / f0
            km = round(m)
            if km >= 1 and abs(m - km) <= min(0.05, 0.01 * km):
                harm.append(i)
                info[i]['harmonic'] = int(km)
                continue
        info[i]['harmonic'] = None
        inharm.append(i)
    e = [10 ** (max(it['db'], it['peak_db']) / 10.0) for it in info]
    # неплатность -- доля энергии призвуков (кроме самого основного и суб-октавы), не кратных основному
    f0i = _pa_near(lines, f0, 0.01 * f0) if f0 else None
    subi = _pa_near(lines, f0 / 2.0, 0.005 * f0) if f0 else None
    over = [i for i in range(len(lines)) if i != f0i and i != subi]
    eo = sum(e[i] for i in over)
    if not lines or not over:
        inharmonicity = 0.0 if lines else None
    elif f0 is None:
        inharmonicity = 1.0
    else:
        inharmonicity = sum(e[i] for i in over if i in inharm) / eo if eo > 0 else 0.0
    # боковые: c +- k*d
    sidebands = []
    used_centers = set()
    for ci, (c, cd) in enumerate(lines[:8]):
        best = None
        for j, (g, _gd) in enumerate(lines):
            if j == ci:
                continue
            d = abs(g - c)
            if not 20.0 <= d <= 3000.0:
                continue
            tol = max(2.0, 0.01 * d)
            if _pa_near(lines, c - d, tol) is None or _pa_near(lines, c + d, tol) is None:
                continue
            found = []
            for k in range(1, 7):
                for sg in (-1, 1):
                    q = _pa_near(lines, c + sg * k * d, max(2.0, 0.01 * d * k))
                    if q is not None and q != ci:
                        found.append((k, sg, q))
            if best is None or len(found) > len(best[1]):
                best = (d, found)
        if best is None:
            continue
        d, found = best
        if f0 and ci in harm and all(q in harm for _k, _s, q in found) and abs(d / f0 - round(d / f0)) < 0.02:
            continue                                     # это просто гармонический ряд
        if any(abs(c - u) <= max(2.0, 0.01 * d) for u in used_centers):
            continue                                     # линия уже входит в найденную группу
        used_centers.add(c)
        for _k, _s, q in found:
            used_centers.add(lines[q][0])
        orders = sorted(set(k for k, _s, _q in found))
        lv = {k: max(lines[q][1] for kk, _s, q in found if kk == k) for k in orders}
        stronger = any(v > cd for v in lv.values())
        if max(orders) >= 2 or stronger:
            g, b = 'FM', 'sidebands up to order %d%s' % (max(orders), ', some stronger than the carrier' if stronger else '')
        elif lv.get(1, 0) <= cd - 6.0:
            g, b = 'AM', 'only first-order sidebands, %.1f dB below the carrier' % (cd - lv[1])
        else:
            g, b = 'FM or AM', 'first-order sidebands only, close to the carrier level'
        idx = 2.0 * 10 ** ((lv[1] - cd) / 20.0) if 1 in lv else None
        sidebands.append({'center_hz': c, 'spacing_hz': d, 'count': len(found), 'orders': orders,
                          'levels_db': {str(k): lv[k] - cd for k in orders}, 'index_est': idx, 'guess': g, 'basis': b})
    # пары вокруг подавленной несущей
    ring = {}
    f0_line = f0 is not None and _pa_near(lines, f0, 0.01 * f0) is not None
    if not f0_line:
        for i in range(len(lines)):
            for j in range(i + 1, len(lines)):
                a, b = sorted((lines[i][0], lines[j][0]))
                c = (a + b) / 2.0
                ff = (b - a) / 2.0
                if ff < 20.0:
                    continue
                q = _pa_near(lines, c, max(2.0, 0.005 * c))
                if q is not None and lines[q][1] > min(lines[i][1], lines[j][1]) - 10.0:
                    continue
                if any(_pa_near([(sb_c, 0)], lines[i][0], 1e9) is not None and
                       _pa_in_group(sb, lines[i][0]) and _pa_in_group(sb, lines[j][0]) for sb_c, sb in
                       ((sb['center_hz'], sb) for sb in sidebands)):
                    continue                             # обе линии -- из одной группы боковых
                key = None
                for kc in ring:
                    if abs(kc - c) <= max(2.0, 0.005 * c):
                        key = kc
                        break
                ring.setdefault(key if key is not None else c, []).append((a, b, ff))
    ring_pairs = []
    for c, prs in ring.items():
        if len(prs) < 2:
            continue
        fs = sorted(set(round(p[2], 1) for p in prs))
        base = fs[0]
        if not all(abs(v / base - round(v / base)) < 0.02 for v in fs):
            continue
        ring_pairs.append({'carrier_hz': c, 'f_hz': base, 'pairs': [[p[0], p[1]] for p in sorted(prs, key=lambda p: p[2])]})
    ring_pairs.sort(key=lambda r: -len(r['pairs']))
    ring_pairs = ring_pairs[:3]
    sub = False
    if f0:
        qi = _pa_near(lines, f0, 0.01 * f0)
        qs = _pa_near(lines, f0 / 2.0, 0.01 * f0 / 2.0)
        if qi is not None and qs is not None and lines[qs][1] >= lines[qi][1] - 30.0:
            sub = True
    else:
        # без f0: линия на половине сильнейшей
        if lines:
            qs = _pa_near(lines, lines[0][0] / 2.0, 0.005 * lines[0][0])
            sub = qs is not None and lines[qs][1] >= lines[0][1] - 30.0
    outlive = False
    if f0:
        qi = _pa_near(lines, f0, 0.01 * f0)
        if qi is not None and info[qi]['decay_ms_20'] is not None:
            base_dec = info[qi]['decay_ms_20']
            for i, it in enumerate(info):
                if i != qi and it['db'] >= lines[qi][1] - 20.0:
                    dec = it['decay_ms_20']
                    if dec is None or dec > 1.5 * base_dec:
                        outlive = True
    elif lines and info[0]['decay_ms_20'] is not None:
        base_dec = info[0]['decay_ms_20']
        for it in info[1:]:
            if it['db'] >= lines[0][1] - 20.0 and (it['decay_ms_20'] is None or it['decay_ms_20'] > 1.5 * base_dec):
                outlive = True
    # вердикт
    strong = [l for l in lines if l[1] >= lines[0][1] - 30.0] if lines else []
    if not lines or tonal_fraction < 0.3:
        verdict, basis = 'noise band', 'only %.0f%% of the energy is in tonal lines; energy mostly %s-%s Hz' % (
            100 * tonal_fraction, _an_hz(lo_f), _an_hz(hi_f))
    elif sub and len(strong) == 2:
        verdict, basis = 'tone with sub-octave', 'line at %s Hz and one at half that frequency' % _an_hz(f0)
    elif len(strong) == 1:
        verdict, basis = 'pure tone', 'one line at %s Hz, everything else 30 dB below' % _an_hz(lines[0][0])
    elif ring_pairs:
        r = ring_pairs[0]
        verdict, basis = 'ring-modulated', 'line pairs symmetric around %s Hz with no line at the centre (spacing %s Hz)' % (
            _an_hz(r['carrier_hz']), _an_hz(r['f_hz']))
    elif any(sb['guess'] == 'FM' for sb in sidebands):
        sb = next(sb for sb in sidebands if sb['guess'] == 'FM')
        verdict, basis = 'FM tone', 'evenly spaced sidebands (%s Hz apart) around %s Hz' % (_an_hz(sb['spacing_hz']),
                                                                                            _an_hz(sb['center_hz']))
    elif inharmonicity is not None and inharmonicity > 0.5:
        verdict, basis = 'inharmonic/bell-like', '%.0f%% of line energy is not on multiples of one fundamental%s' % (
            100 * inharmonicity, '; overtones outlive the fundamental' if outlive else '')
    elif f0 and len(harm) >= 3 and inharmonicity < 0.2:
        verdict, basis = 'harmonic/buzzy', '%d lines on multiples of %s Hz' % (len(harm), _an_hz(f0))
    else:
        verdict, basis = 'mixed', 'f0 %s Hz explains %.0f%% of line energy' % (_an_hz(f0), 100 * share)
    rep.update(lines=info, f0_hz=f0, harmonic=harm, inharmonic=inharm, inharmonicity=inharmonicity,
               tonal_fraction=tonal_fraction, sidebands=sidebands, ring_pairs=ring_pairs, subharmonic=sub,
               lines_outlive_f0=outlive, noise_band_hz=[lo_f, hi_f], verdict=verdict, basis=basis)
    return rep


_PA_TITLE = ('Spectral lines of a sound: what it is made of. Each tonal line with its level, multiple of the '
             'fundamental, when it starts and how fast it fades; then evenly spaced sidebands (FM / AM), pairs '
             'around a missing carrier (ring modulation) and a best guess at the synthesis.')


def _pa_text(r, title=None, footer=None, fence=True):
    head = ['%.1f ms from %.1f ms, %d Hz; levels in dB (full-scale sine = 0)' % (r['duration_ms'], r['start_ms'],
                                                                              r['sample_rate']),
            'fundamental: %s Hz; inharmonic share: %s; tonal share of energy: %.0f%%' % (
                _an_hz(r['f0_hz']), ('%.0f%%' % (100 * r['inharmonicity'])) if r['inharmonicity'] is not None else '-',
                100 * r['tonal_fraction'])]
    head.append('dB = average level over the view, peak dB = loudest moment of that line')
    body = ['Hz      | dB    | peak dB | x f0 | starts ms | ends ms | decay to -20 dB, ms']
    for it in r['lines']:
        body.append('%-7s | %5.1f | %7.1f | %4s | %9.1f | %7.1f | %s' % (
            _an_hz(it['hz']), it['db'], it['peak_db'], it['harmonic'] if it['harmonic'] else '-', it['onset_ms'], it['offset_ms'],
            ('%.1f' % it['decay_ms_20']) if it['decay_ms_20'] is not None else 'does not fade'))
    if not r['lines']:
        body.append('no tonal lines')
    for sb in r['sidebands']:
        body.append('sidebands: around %s Hz every %s Hz, %d lines, orders %s; guess: %s (%s)' % (
            _an_hz(sb['center_hz']), _an_hz(sb['spacing_hz']), sb['count'], ','.join(map(str, sb['orders'])),
            sb['guess'], sb['basis']))
    for rp in r['ring_pairs']:
        body.append('ring pairs: around %s Hz (no line there): %s' % (
            _an_hz(rp['carrier_hz']), ', '.join('%s/%s' % (_an_hz(a), _an_hz(b)) for a, b in rp['pairs'])))
    if r['subharmonic']:
        body.append('sub-octave line present (half the fundamental)')
    if r['lines_outlive_f0']:
        body.append('overtones outlive the fundamental')
    body.append('guess: %s -- %s' % (r['verdict'], r['basis']))
    return _an_text(_PA_TITLE if title is None else title, head, body,
                    'End of partials.' if footer is None else footer, fence)


_an_register_text('partials', _pa_text)
