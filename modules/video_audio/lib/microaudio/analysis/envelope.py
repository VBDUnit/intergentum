# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Огибающая с разрешением в миллисекунды и её форма: level_curve, envelope_shape, TextEnvelope.

Уровень -- по модулю аналитического сигнала (без пульсаций на чистом тоне), средняя мощность в окне,
дБFS (синус полной шкалы = -3). Полоса -- фильтр нулевой фазы, без сдвига во времени: атака не плывёт.
Каналы -- среднее по мощности. Имя envelope в либе занято (накладывает огибающую), отсюда level_curve.
"""
import math
from ..core.common import ArgumentError, DEFAULT
from .common import (Report, _an_scoped, _an_analytic, _an_beast, _an_check_band, _an_check_num, _an_db, _an_fmt,
                     _an_input, _an_register_text, _an_text)

_ENV_FLOOR = -120.0


def _env_power(chans, sr, band, h, op):
    """Средняя по каналам мгновенная мощность |a|²/2."""
    n = len(chans[0]) if chans else 0
    acc = [0.0] * n
    for x in chans:
        z = _an_analytic(x, sr, band, h, op)
        for i in range(n):
            v = z[i]
            acc[i] += (v.real * v.real + v.imag * v.imag) * 0.5
    k = 1.0 / max(1, len(chans))
    return [v * k for v in acc]


def _env_curve(p, sr, hop_ms, window_ms):
    """Окна по hop_ms (центр -- в точке), средняя мощность -> дБ."""
    n = len(p)
    pref = [0.0]
    s = 0.0
    for v in p:
        s += v
        pref.append(s)
    step = hop_ms * sr / 1000.0
    half = window_ms * sr / 2000.0
    out = []
    t = 0.0
    while t < n or not out:
        a = max(0, int(round(t - half)))
        b = min(n, max(a + 1, int(round(t + half))))
        e = (pref[b] - pref[a]) / (b - a) if b > a else 0.0
        out.append(_an_db(e) if e > 0 else _ENV_FLOOR)
        t += step
        if n == 0:
            break
    return out


@_an_scoped
def level_curve(audio, hop_ms=1.0, window_ms=None, band=None, channel=-1, start_ms=None, end_ms=None,
                limits=DEFAULT, state=None):
    """Уровень по времени -> Report (kind 'level_curve'): hop_ms, t0_ms, db[] (дБFS, синус полной шкалы = -3,
    снизу -120), peak_db, peak_ms. window_ms -- окно усреднения (по умолчанию 2 x hop_ms); band=(lo, hi) --
    сначала полоса (фильтр нулевой фазы); channel=-1 -- среднее по мощности каналов, N -- один канал."""
    h = _an_beast(state, limits, 'level_curve')
    _an_check_num(hop_ms, 'hop_ms', 0.0)
    if hop_ms <= 0:
        raise ArgumentError('hop_ms must be > 0')
    if window_ms is None:
        window_ms = 2.0 * hop_ms
    _an_check_num(window_ms, 'window_ms', 0.0)
    chans, sr, roles, t0 = _an_input(audio, start_ms, end_ms, h, 'level_curve')
    band = _an_check_band(band, sr)
    if not isinstance(channel, int) or isinstance(channel, bool):
        raise ArgumentError('channel must be int')
    if channel >= 0:
        if channel >= len(chans):
            raise ArgumentError('channel %d out of range (have %d)' % (channel, len(chans)))
        chans = [chans[channel]]
    n = len(chans[0])
    pts = n * 1000.0 / sr / hop_ms
    h.fear_bits(int(pts) + 1, 24, 'level_curve.points')
    h.fear_value(int(pts), 1 << 20, 1 << 10, 'level_curve.points')
    h.charge(int(pts) * 48 + 64, 'level_curve.points')
    with h.scope():
        h.charge(n * 16, 'level_curve.power')
        p = _env_power(chans, sr, band, h, 'level_curve')
        db = _env_curve(p, sr, hop_ms, window_ms)
    pk = max(range(len(db)), key=lambda i: db[i]) if db else 0
    return Report(kind='level_curve', sample_rate=sr, hop_ms=float(hop_ms), window_ms=float(window_ms),
                  t0_ms=t0, band_hz=list(band) if band else None, db=db,
                  peak_db=db[pk] if db else _ENV_FLOOR, peak_ms=t0 + pk * hop_ms)


def _env_slope(ys, hop):
    """Наклон прямой МНК (дБ/мс)."""
    n = len(ys)
    if n < 2:
        return None
    xm = (n - 1) / 2.0
    ym = sum(ys) / n
    num = sum((i - xm) * (y - ym) for i, y in enumerate(ys))
    den = sum((i - xm) ** 2 for i in range(n))
    return num / den / hop if den else None


def _env_shape_from(db, hop, t0):
    """Поля формы по кривой (дБ, шаг hop мс)."""
    n = len(db)
    res = {'hop_ms': hop}
    if n == 0 or max(db) <= _ENV_FLOOR + 1:
        res.update(peak_ms=None, peak_db=None, attack_ms=None, hold_ms=None, hold_ripple_db=None,
                   hold_slope_db_per_ms=None, decay_db_per_ms=None, late_decay_db_per_ms=None, cut=False,
                   cut_db=None, cut_ms=None, tail_ms=None, tail_open=False, gate_rate_hz=None, duty=None,
                   guess='silence', basis='no signal above -120 dBFS')
        return res
    pk = max(range(n), key=lambda i: db[i])
    peak = db[pk]
    i40 = next((i for i in range(n) if db[i] >= peak - 40.0), 0)
    i3 = next((i for i in range(n) if db[i] >= peak - 3.0), pk)
    attack = (i3 - i40) * hop
    # полка: от конца атаки, пока не ниже -6 дБ (провал короче 2 мс не рвёт)
    gap = max(1, int(round(2.0 / hop)))
    j = i3
    last_in = i3
    while j < n:
        if db[j] >= peak - 6.0:
            last_in = j
        elif j - last_in > gap:
            break
        j += 1
    hold_end = last_in + 1
    hold = (hold_end - i3) * hop
    seg = db[i3:hold_end]
    ripple = (max(seg) - min(seg)) if seg else 0.0
    hold_slope = _env_slope(seg, hop) if len(seg) >= 3 else None
    k20 = int(round(20.0 / hop))
    after = db[hold_end:hold_end + k20 + 1]
    decay = _env_slope(after, hop)
    j60 = next((i for i in range(hold_end, n) if db[i] < peak - 60.0), None)
    late = db[hold_end + k20:j60 if j60 is not None else n]
    late_decay = _env_slope(late, hop) if len(late) >= 3 else None
    k10 = int(round(10.0 / hop))
    ref = db[hold_end - 1] if hold_end >= 1 else peak
    win10 = db[hold_end:hold_end + k10 + 1]
    cut_db = (ref - min(win10)) if win10 else 0.0
    cut = cut_db >= 10.0
    cut_ms = None
    if cut:
        k = next(i for i, v in enumerate(win10) if ref - v >= 10.0)
        cut_ms = (k + 1) * hop
    tail_open = j60 is None
    tail = ((j60 if j60 is not None else n) - hold_end) * hop
    rate, duty, ac = _env_pulses(db, hop, peak)
    res.update(peak_ms=t0 + pk * hop, peak_db=peak, attack_ms=attack, hold_ms=hold, hold_ripple_db=ripple,
               hold_slope_db_per_ms=hold_slope, decay_db_per_ms=decay, late_decay_db_per_ms=late_decay,
               cut=cut, cut_db=cut_db, cut_ms=cut_ms, tail_ms=tail, tail_open=tail_open,
               gate_rate_hz=rate, duty=duty)
    dur = n * hop
    # полка ровная: наклон меньше 0.1 дБ/мс и за всю полку уходит меньше чем на 3 дБ
    flat = hold_slope is not None and abs(hold_slope) < 0.1 and abs(hold_slope) * hold < 3.0
    if rate is not None:
        g, b = 'pulse-train', 'level repeats every %.1f ms (%.1f Hz, autocorrelation %.2f), duty %.2f' % (
            1000.0 / rate, rate, ac, duty)
    elif hold_end >= n - 1 and hold >= 0.5 * dur:
        g, b = 'sustain', 'level stays within 6 dB of the peak to the end of the view (%.1f ms)' % hold
    elif attack >= 50.0 or (dur > 0 and attack >= 0.3 * dur):
        g, b = 'swell', 'attack %.1f ms of %.1f ms' % (attack, dur)
    elif hold >= 15.0 and cut:
        g, b = 'gate-hold', 'hold %.1f ms (slope %.2f dB/ms, ripple %.1f dB), then cut %.1f dB in %.1f ms' % (
            hold, hold_slope or 0.0, ripple, cut_db, cut_ms)
    elif not flat and not cut and _env_monotonic(db[pk:j60 if j60 is not None else n], hop):
        g, b = 'hit-decay', 'fast attack, level falls steadily from the peak (%.2f dB/ms), no flat hold' % (
            hold_slope if hold_slope is not None else (decay or 0.0))
    elif hold < 10.0 and _env_monotonic(db[pk:j60 if j60 is not None else n], hop):
        g, b = 'hit-decay', 'short hold %.1f ms, steady decay' % hold
    elif hold >= 15.0 and flat:
        g, b = 'gate-hold', 'flat hold %.1f ms, release without a sharp cut' % hold
    else:
        g, b = 'other', 'attack %.1f ms, hold %.1f ms, cut %s' % (attack, hold, 'yes' if cut else 'no')
    res['guess'] = g
    res['basis'] = b
    return res


def _env_monotonic(seg, hop=0.5):
    """Спад без обратных подъёмов больше 3 дБ. Кривая сперва сглажена по мощности окном 5 мс: биения
    близких линий (рябь быстрее 200 Гц) -- не подъёмы."""
    w = max(1, int(round(5.0 / hop)))
    if len(seg) > w:
        pw = [10 ** (v / 10.0) for v in seg]
        acc = sum(pw[:w])
        sm = [acc / w]
        for i in range(w, len(pw)):
            acc += pw[i] - pw[i - w]
            sm.append(acc / w)
        seg = [10.0 * math.log10(v) if v > 1e-12 else -120.0 for v in sm]
    lo = None
    for v in seg:
        if lo is None or v < lo:
            lo = v
        elif v - lo > 3.0:
            return False
    return True


def _env_pulses(db, hop, peak):
    """Повтор гейта: период 5..200 мс по автокорреляции (пик >= 0.5, перед ним провал хотя бы на 0.5),
    >= 2.5 периодов, глубина >= 10 дБ."""
    n = len(db)
    x = [max(v, peak - 40.0) for v in db]
    srt = sorted(x)
    p95 = srt[int(0.95 * (n - 1))]
    p05 = srt[int(0.05 * (n - 1))]
    if p95 - p05 < 10.0:
        return None, None, 0.0
    m = sum(x) / n
    y = [v - m for v in x]
    e0 = sum(v * v for v in y)
    if e0 <= 0:
        return None, None, 0.0
    lo = max(2, int(5.0 / hop))
    hi = min(n // 3, int(200.0 / hop))
    best = None
    ac = {}
    if hi <= lo + 1:
        return None, None, 0.0
    for L in range(1, hi + 1):
        ac[L] = sum(y[i] * y[i + L] for i in range(n - L)) / e0 * n / (n - L)
    for L in range(lo + 1, hi):
        # настоящий повтор: перед пиком автокорреляция проваливается (у плавного спада с рябью -- нет)
        if ac[L] >= ac[L - 1] and ac[L] >= ac[L + 1] and ac[L] >= 0.5 and \
                min(ac[q] for q in range(1, L)) <= ac[L] - 0.5:
            best = L
            break
    if best is None:
        return None, None, 0.0
    a, b, c = ac[best - 1], ac[best], ac[best + 1]
    den = a - 2 * b + c
    d = 0.5 * (a - c) / den if den < 0 else 0.0
    period = (best + max(-0.5, min(0.5, d))) * hop
    mid = (p95 + p05) / 2.0
    on = [v >= mid for v in x]
    first = next(i for i, v in enumerate(on) if v)
    last = n - 1 - next(i for i, v in enumerate(reversed(on)) if v)
    span = on[first:last + 1]
    cycles = (last - first + 1) * hop / period
    if cycles < 2.5:
        return None, None, 0.0
    k = int(round(int(cycles) * period / hop))
    span = on[first:first + max(1, k)]
    duty = sum(span) / len(span)
    return 1000.0 / period, duty, b


@_an_scoped
def envelope_shape(audio, band=None, channel=-1, start_ms=None, end_ms=None, limits=DEFAULT, state=None):
    """Форма огибающей -> Report (kind 'envelope_shape'). Считается по level_curve(hop_ms=0.5).
    Поля: peak_ms, peak_db, attack_ms, hold_ms, hold_ripple_db, hold_slope_db_per_ms, decay_db_per_ms,
    late_decay_db_per_ms, cut, cut_db, cut_ms, tail_ms, tail_open, gate_rate_hz, duty, guess, basis."""
    lc = level_curve(audio, hop_ms=0.5, window_ms=1.0, band=band, channel=channel, start_ms=start_ms,
                     end_ms=end_ms, limits=limits, state=state)
    res = _env_shape_from(lc['db'], 0.5, lc['t0_ms'])
    rep = Report(kind='envelope_shape', sample_rate=lc['sample_rate'], t0_ms=lc['t0_ms'], band_hz=lc['band_hz'],
                 duration_ms=len(lc['db']) * 0.5)
    rep.update(res)
    return rep


_ENV_TITLE = ('Amplitude envelope of a sound: how its loudness rises and falls in time. Levels are in dB '
              '(0 = the loudest moment).')


def _env_shape_lines(r):
    out = ['attack %s ms, hold %s ms (ripple %s dB, slope %s dB/ms), cut %s, decay %s dB/ms, tail %s ms%s' % (
        _an_fmt(r['attack_ms']), _an_fmt(r['hold_ms']), _an_fmt(r['hold_ripple_db']),
        _an_fmt(r['hold_slope_db_per_ms'], 2), ('%.1f dB in %.1f ms' % (r['cut_db'], r['cut_ms'])) if r['cut'] else 'no',
        _an_fmt(r['decay_db_per_ms'], 2), _an_fmt(r['tail_ms']), ' (still sounding at the end)' if r['tail_open'] else '')]
    if r['gate_rate_hz']:
        out.append('pulses: %.1f per second, duty %.2f' % (r['gate_rate_hz'], r['duty']))
    out.append('guess: %s -- %s' % (r['guess'], r['basis']))
    return out


def _env_shape_text(r, title=None, footer=None, fence=True):
    head = ['%.1f ms from %.1f ms%s' % (r['duration_ms'], r['t0_ms'],
                                        (', band %d-%d Hz' % tuple(r['band_hz'])) if r['band_hz'] else '')]
    body = _env_shape_lines(r)
    return _an_text(_ENV_TITLE if title is None else title, head, body,
                    'End of envelope_shape.' if footer is None else footer, fence)


def _lc_text(r, title=None, footer=None, fence=True, step_db=3.0):
    return TextEnvelope()._render_curve(r, None, title, 'End of level_curve.' if footer is None else footer, fence,
                                        step_db)


class TextEnvelope:
    """Огибающая текстом: строка -- момент времени, dB от пика и столбик ('#' = 3 дБ), метки формы.
    render(audio, start_ms=None, end_ms=None, channel=-1) -> (text, meta).
    Свойства: hop_ms (1.0; на длинном звуке растёт, чтобы строк было <= max_rows), max_rows (400), band,
    floor_db (-60 от пика), step_db (3), title / footer (None -- стандартные, '' -- без), fence (True)."""

    def __init__(self):
        self.hop_ms = 1.0
        self.max_rows = 400
        self.band = None
        self.floor_db = -60.0
        self.step_db = 3.0
        self.title = None
        self.footer = None
        self.fence = True

    def render(self, audio, start_ms=None, end_ms=None, channel=-1, limits=DEFAULT, state=None):
        _an_check_num(self.hop_ms, 'hop_ms', 0.0)
        if self.hop_ms <= 0:
            raise ArgumentError('hop_ms must be > 0')
        if not isinstance(self.max_rows, int) or isinstance(self.max_rows, bool) or self.max_rows < 10:
            raise ArgumentError('max_rows must be int >= 10')
        _an_check_num(self.floor_db, 'floor_db', None, 0.0)
        _an_check_num(self.step_db, 'step_db', 0.1)
        lc = level_curve(audio, hop_ms=0.5, window_ms=1.0, band=self.band, channel=channel, start_ms=start_ms,
                         end_ms=end_ms, limits=limits, state=state)
        shape = _env_shape_from(lc['db'], 0.5, lc['t0_ms'])
        dur = len(lc['db']) * 0.5
        hop = max(self.hop_ms, dur / self.max_rows)
        hop = max(0.5, round(hop * 2) / 2.0)
        text = self._render_curve(lc, shape, self.title, self.footer, self.fence, self.step_db, hop)
        meta = Report(kind='envelope_shape', sample_rate=lc['sample_rate'], t0_ms=lc['t0_ms'],
                      band_hz=lc['band_hz'], duration_ms=dur, rows_hop_ms=hop)
        meta.update(shape)
        return text, meta

    def _render_curve(self, lc, shape, title, footer, fence, step_db, hop=None):
        db = lc['db']
        src_hop = lc['hop_ms']
        if hop is None:
            hop = src_hop
        k = max(1, int(round(hop / src_hop)))
        peak = max(db) if db else _ENV_FLOOR
        floor = peak + self.floor_db
        rows = []
        for i in range(0, len(db), k):
            rows.append((i, max(db[i:i + k])))
        marks = {}
        if shape is not None and shape.get('peak_ms') is not None:
            t0 = lc['t0_ms']

            def row_of(ms):
                return int((ms - t0) / src_hop) // k * k
            i40 = next((i for i in range(len(db)) if db[i] >= peak - 40.0), 0)
            marks.setdefault(i40 // k * k, []).append('attack starts')
            marks.setdefault(row_of(t0 + (i40 * src_hop) + shape['attack_ms']), []).append('attack ends (-3 dB)')
            marks.setdefault(row_of(shape['peak_ms']), []).append('peak')
            he = row_of(t0 + (i40 * src_hop) + shape['attack_ms'] + shape['hold_ms'])
            marks.setdefault(he, []).append('hold ends (-6 dB)')
            if shape['cut']:
                marks.setdefault(row_of(t0 + (i40 * src_hop) + shape['attack_ms'] + shape['hold_ms'] + shape['cut_ms']),
                                 []).append('cut (-%d dB)' % round(shape['cut_db']))
            if shape.get('tail_ms') is not None and not shape.get('tail_open'):
                te = row_of(t0 + (i40 * src_hop) + shape['attack_ms'] + shape['hold_ms'] + shape['tail_ms'])
                if 0 <= te < len(db):
                    marks.setdefault(te, []).append('tail ends (-60 dB)')
        body = ['time ms |   dB | level (# = %g dB)' % step_db]
        width = int(round(-self.floor_db / step_db))
        for i, v in rows:
            rel = v - peak
            bars = 0 if v < floor else int(round((rel - self.floor_db) / step_db))
            bars = max(0, min(width, bars))
            lab = ('%4d' % round(rel)) if v >= floor else '   .'
            line = '%7.1f | %s | %s' % (lc['t0_ms'] + i * src_hop, lab, ('#' * bars).ljust(width))
            if i in marks:
                line += ' <- ' + ', '.join(marks[i])
            body.append(line.rstrip())
        head = ['%d rows of %.1f ms from %.1f ms; dB relative to the peak (%.1f dBFS); "." = more than %d dB below'
                % (len(rows), hop, lc['t0_ms'], peak, -self.floor_db)]
        if lc.get('band_hz'):
            head.append('band %d-%d Hz only' % tuple(lc['band_hz']))
        if shape is not None:
            head.extend(_env_shape_lines(shape))
        return _an_text(_ENV_TITLE if title is None else title, head, body,
                        'End of envelope.' if footer is None else footer, fence)


_an_register_text('envelope_shape', _env_shape_text)
_an_register_text('level_curve', _lc_text)
