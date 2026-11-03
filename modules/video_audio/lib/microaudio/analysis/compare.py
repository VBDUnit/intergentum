# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сравнение A/B и сводка набора: compare, summarize.

compare выравнивает два звука по первой атаке (или как задано), считает дескрипторы обоих (громкость,
огибающая, стерео, события высоты, линии спектра) и даёт разностную спектрограмму: та же сетка, ячейка --
разность a - b в дБ одним знаком. summarize -- одна строка на звук набора.
"""
import math
from ..core.common import ArgumentError, DEFAULT, Sound, Track
from ..dsp.fft import next_pow2, rfft
from .common import (Report, _an_scoped, _an_beast, _an_fmt, _an_hz, _an_input, _an_mix, _an_register_text, _an_text,
                     _an_tracks)
from .envelope import envelope_shape, level_curve
from .loudness import loudness
from .partials import partials
from .pitch import pitch_events
from .stereo import stereo_stats


def _cm_sound(x, limits, state):
    """Звук или источник -> Sound."""
    if isinstance(x, Sound):
        return x
    if isinstance(x, Track):
        return Sound(tracks=[x])
    if isinstance(x, (list, tuple)) and x and all(isinstance(t, Track) for t in x):
        return Sound(tracks=list(x))
    from ..api import decode
    return decode(x, limits=limits, state=state)


def _cm_onset_ms(snd, limits, h):
    lc = level_curve(snd, hop_ms=0.5, window_ms=1.0, limits=limits, state=h)
    db = lc['db']
    if not db:
        return 0.0
    pk = max(db)
    i = next((k for k, v in enumerate(db) if v >= pk - 20.0), 0)
    return lc['t0_ms'] + i * 0.5


def _cm_desc(snd, s_ms, e_ms, limits, h):
    """Дескрипторы отрезка."""
    d = {}
    lu = loudness(snd, start_ms=s_ms, end_ms=e_ms, limits=limits, state=h)
    d['whole LUFS'] = lu['whole_lufs']
    d['true peak dBTP'] = lu['true_peak_dbtp']
    es = envelope_shape(snd, start_ms=s_ms, end_ms=e_ms, limits=limits, state=h)
    d['envelope'] = es['guess']
    d['attack ms'] = es['attack_ms']
    d['hold ms'] = es['hold_ms']
    d['cut dB'] = es['cut_db'] if es['cut'] else 0.0
    d['decay dB/ms'] = es['decay_db_per_ms']
    d['tail ms'] = es['tail_ms']
    if len(snd.tracks) >= 2:
        st = stereo_stats(snd, start_ms=s_ms, end_ms=e_ms, limits=limits, state=h)
        d['corr'] = st['total']['corr']
        d['side/mid dB'] = st['total']['side_mid_db']
        loud = max(st['bands'], key=lambda b: b['energy_db']) if st['bands'] else None
        if loud is not None:
            d['corr in loudest band'] = loud['corr']
        d['_warnings'] = st['warnings']
    else:
        d['corr'] = None
        d['_warnings'] = []
    pe = pitch_events(snd, start_ms=s_ms, end_ms=e_ms, limits=limits, state=h)
    evs = pe['events']
    d['steps'] = sum(1 for e in evs if e['kind'] == 'step')
    d['glides'] = sum(1 for e in evs if e['kind'] == 'glide')
    mods = [e for e in evs if e['kind'] == 'mod']
    d['mod rate Hz'] = mods[0]['rate_hz'] if mods else None
    d['mod depth Hz'] = mods[0]['depth_hz'] if mods else None
    pa = partials(snd, start_ms=s_ms, end_ms=e_ms, limits=limits, state=h)
    d['f0 Hz'] = pa['f0_hz']
    d['strongest line Hz'] = pa['lines'][0]['hz'] if pa['lines'] else None
    d['inharmonicity'] = pa['inharmonicity']
    d['spectrum guess'] = pa['verdict']
    return d


_CM_ORDER = ('whole LUFS', 'true peak dBTP', 'envelope', 'attack ms', 'hold ms', 'cut dB', 'decay dB/ms', 'tail ms',
             'corr', 'corr in loudest band', 'side/mid dB', 'steps', 'glides', 'mod rate Hz', 'mod depth Hz', 'f0 Hz',
             'strongest line Hz', 'inharmonicity', 'spectrum guess')


def _cm_sym(da, db, floor):
    if da < floor and db < floor:
        return '.'
    d = max(da, floor) - max(db, floor)
    if abs(d) < 3.0:
        return '0'
    if d > 0:
        return 'a' if d < 9.0 else 'A'
    return 'b' if -d < 9.0 else 'B'


@_an_scoped
def compare(a, b, align='onset', start_ms=None, end_ms=None, limits=DEFAULT, state=None):
    """Сравнение двух звуков -> Report (kind 'compare'): shift_ms (на сколько позже звучит b), window_ms,
    measures {имя: {'a', 'b', 'diff'}}, grid (разностная спектрограмма: строки '.', '0', 'a', 'A', 'b', 'B'),
    warnings_a, warnings_b. a и b -- звуки или источники (декодируются). align: 'onset' | 'start' | число мс
    (сдвиг b). start_ms / end_ms -- окно относительно выровненного начала."""
    h = _an_beast(state, limits, 'compare')
    sa = _cm_sound(a, limits, h)
    sb = _cm_sound(b, limits, h)
    ra = sa.tracks[0].sample_rate
    rb = sb.tracks[0].sample_rate
    da = sa.tracks[0].sample_count * 1000.0 / ra
    dbb = sb.tracks[0].sample_count * 1000.0 / rb
    if align == 'onset':
        oa = _cm_onset_ms(sa, limits, h)
        ob = _cm_onset_ms(sb, limits, h)
    elif align == 'start':
        oa = ob = 0.0
    elif isinstance(align, (int, float)) and not isinstance(align, bool) and math.isfinite(align):
        oa, ob = 0.0, float(align)
        if ob < 0:
            oa, ob = -ob, 0.0
    else:
        raise ArgumentError("align must be 'onset', 'start' or a shift in ms")
    pre = min(oa, ob)
    s_a, s_b = oa - pre, ob - pre
    length = min(da - s_a, dbb - s_b)
    if length <= 0:
        raise ArgumentError('no overlap after alignment')
    w0 = 0.0
    w1 = length
    if start_ms is not None:
        w0 = max(0.0, float(start_ms))
    if end_ms is not None:
        w1 = min(length, float(end_ms))
    if w1 <= w0:
        raise ArgumentError('empty window')
    A = _cm_desc(sa, s_a + w0, s_a + w1, limits, h)
    B = _cm_desc(sb, s_b + w0, s_b + w1, limits, h)
    meas = {}
    for k in _CM_ORDER:
        va, vb = A.get(k), B.get(k)
        diff = (va - vb) if isinstance(va, (int, float)) and isinstance(vb, (int, float)) and not isinstance(va, bool) \
            else (None if va == vb else 'differs')
        meas[k] = {'a': va, 'b': vb, 'diff': diff}
    from ..vis.text import TextSpectrogram
    ts = TextSpectrogram()
    ts.peaks = 0
    ts.onsets = False
    ts.tempo = False
    ts.loudness = False
    ts.balance = False
    ts.width = False
    ts.loudness_line = False
    _ta, ma = ts.render(sa, start_ms=s_a + w0, end_ms=s_a + w1, limits=limits, state=h)
    rows = ma['rows']
    ts.profile = ma['profile']
    _tb, mb = ts.render(sb, rows=rows, start_ms=s_b + w0, end_ms=s_b + w1, limits=limits, state=h)
    ceil_ = max(ma['db_ceiling'], mb['db_ceiling'])
    floor = ceil_ - 10.0 * ma['db_step']
    grid = []
    ruler = None
    for line in _ta.split('\n'):
        if line.startswith('time'):
            ruler = line.split('||')[0].rstrip()
            break
    gs = ma['group']
    for r in range(min(len(ma['cells_db']), len(mb['cells_db']))):
        syms = [_cm_sym(x, y, floor) for x, y in zip(ma['cells_db'][r], mb['cells_db'][r])]
        grid.append(''.join(syms))
    rep = Report(kind='compare', shift_ms=ob - oa, onset_a_ms=oa, onset_b_ms=ob, window_ms=[w0, w1],
                 measures=meas, grid=grid, grid_row_ms=ma['row_ms'], grid_group=gs, grid_ruler=ruler,
                 grid_band_edges=ma['band_edges'], warnings_a=A['_warnings'], warnings_b=B['_warnings'])
    return rep


_CM_TITLE = ('Comparison of two sounds, a and b, aligned in time. First the measured properties side by side, then '
             'a difference spectrogram: each cell says which sound is louder in that time slice and frequency band.')


def _cm_val(v):
    if v is None:
        return '-'
    if isinstance(v, str):
        return v
    if isinstance(v, bool):
        return 'yes' if v else 'no'
    if isinstance(v, int):
        return str(v)
    return '%.2f' % v if abs(v) < 10 else '%.1f' % v


def _cm_text(r, title=None, footer=None, fence=True):
    head = ['b is aligned %+.1f ms against a (%s); window %.1f-%.1f ms after the aligned start' % (
        r['shift_ms'], 'first attack' if r['onset_a_ms'] or r['onset_b_ms'] else 'start', r['window_ms'][0],
        r['window_ms'][1])]
    if r['warnings_a']:
        head.append('a WARNINGS: ' + '; '.join(r['warnings_a']))
    if r['warnings_b']:
        head.append('b WARNINGS: ' + '; '.join(r['warnings_b']))
    head.append('difference grid: "0" = within 3 dB, "a"/"b" = a/b louder by 3-9 dB, "A"/"B" = by more than 9 dB, '
                '"." = both silent')
    body = ['measure               | a          | b          | a - b']
    for k in _CM_ORDER:
        m = r['measures'][k]
        if m['a'] is None and m['b'] is None:
            continue
        body.append('%-21s | %-10s | %-10s | %s' % (k, _cm_val(m['a']), _cm_val(m['b']), _cm_val(m['diff'])))
    body.append('')
    gs = r['grid_group']
    if r['grid_ruler']:
        body.append(r['grid_ruler'].replace('time   ', 'ms     ', 1) if r['grid_ruler'].startswith('time') else r['grid_ruler'])
    for i, g in enumerate(r['grid']):
        cells = list(g)
        if gs:
            row = ' | '.join(' '.join(cells[c:c + gs]) for c in range(0, len(cells), gs))
        else:
            row = ' '.join(cells)
        lab = '%.1f' % (r['window_ms'][0] + i * r['grid_row_ms'])
        width = len(r['grid_ruler'].split('|')[0]) if r['grid_ruler'] else 8
        body.append(lab.rjust(width - 1) + ' | ' + row)
    return _an_text(_CM_TITLE if title is None else title, head, body,
                    'End of compare.' if footer is None else footer, fence)


_an_register_text('compare', _cm_text)


# --------------------------------------------------------------------------- сводка
def _sm_centroid(snd, h):
    chans, sr, _r, _t = _an_input(snd, None, None, h, 'summarize')
    x = _an_mix(chans)
    n = min(len(x), 1 << 17)
    if n < 4:
        return None
    N = next_pow2(n)
    seg = x[:n]
    win = [0.5 - 0.5 * math.cos(2 * math.pi * (i + 0.5) / n) for i in range(n)]
    X = rfft([seg[i] * win[i] for i in range(n)] + [0.0] * (N - n), state=h)
    P = [abs(z) ** 2 for z in X]
    tot = sum(P[1:])
    if tot <= 0:
        return None
    return sum(k * sr / N * P[k] for k in range(1, len(P))) / tot


@_an_scoped
def summarize(items, names=None, limits=DEFAULT, state=None):
    """Сводка набора -> Report (kind 'summarize'): rows[] по звуку (name, duration_ms, sample_rate, channels,
    sample_peak_dbfs, true_peak_dbtp, whole_lufs, centroid_hz, corr, envelope, attack_ms, hold_ms, f0_hz,
    verdict, warnings) и captions[] -- подписи для сетки картинок хоста (name, duration_ms, sample_rate, corr).
    items -- звуки или источники (байты, объект источника, путь)."""
    h = _an_beast(state, limits, 'summarize')
    if not isinstance(items, (list, tuple)) or not items:
        raise ArgumentError('items must be a non-empty list')
    h.fear_value(len(items), 1000, 1, 'summarize.items')
    if names is not None and (not isinstance(names, (list, tuple)) or len(names) != len(items)):
        raise ArgumentError('names must be a list of the same length as items')
    rows = []
    caps = []
    for i, it in enumerate(items):
        nm = str(names[i]) if names is not None else (it if isinstance(it, str) else 'sound %d' % (i + 1))
        snd = _cm_sound(it, limits, h)
        t0 = snd.tracks[0]
        dur = t0.sample_count * 1000.0 / t0.sample_rate
        lu = loudness(snd, limits=limits, state=h)
        es = envelope_shape(snd, limits=limits, state=h)
        pa = partials(snd, limits=limits, state=h)
        warn = []
        corr = None
        if len(snd.tracks) >= 2:
            st = stereo_stats(snd, limits=limits, state=h)
            corr = st['total']['corr']
            warn.extend(st['warnings'])
        if lu['true_peak_dbtp'] is not None and lu['true_peak_dbtp'] > 0:
            warn.append('true peak above 0 dBTP')
        row = {'name': nm, 'duration_ms': dur, 'sample_rate': t0.sample_rate, 'channels': len(snd.tracks),
               'sample_peak_dbfs': lu['sample_peak_dbfs'], 'true_peak_dbtp': lu['true_peak_dbtp'],
               'whole_lufs': lu['whole_lufs'], 'centroid_hz': _sm_centroid(snd, h), 'corr': corr,
               'envelope': es['guess'], 'attack_ms': es['attack_ms'], 'hold_ms': es['hold_ms'],
               'f0_hz': pa['f0_hz'], 'verdict': pa['verdict'], 'warnings': warn}
        rows.append(row)
        caps.append({'name': nm, 'duration_ms': dur, 'sample_rate': t0.sample_rate, 'corr': corr})
    return Report(kind='summarize', rows=rows, captions=caps)


_SM_TITLE = ('Summary of a set of sounds, one line per sound: length, levels (peak, true peak, loudness), brightness '
             '(spectral centroid), stereo correlation, envelope shape and a guess at the spectrum.')


def _sm_text(r, title=None, footer=None, fence=True):
    head = ['%d sounds; LUFS = loudness of the whole sound (BS.1770, no gating); corr: 1 = mono, 0 = wide, '
            '-1 = opposite polarity' % len(r['rows'])]
    body = ['name                 | ms     | Hz    | ch | peak dBFS | TP dBTP | LUFS  | centroid Hz | corr  | envelope    '
            '| attack ms | hold ms | f0 Hz | spectrum guess | warnings']
    for x in r['rows']:
        body.append('%-20s | %6.1f | %5d | %2d | %9s | %7s | %5s | %11s | %5s | %-11s | %9s | %7s | %5s | %-14s | %s' % (
            x['name'][:20], x['duration_ms'], x['sample_rate'], x['channels'], _an_fmt(x['sample_peak_dbfs']),
            _an_fmt(x['true_peak_dbtp']), _an_fmt(x['whole_lufs']), _an_hz(x['centroid_hz']),
            ('%+.2f' % x['corr']) if x['corr'] is not None else 'mono', x['envelope'], _an_fmt(x['attack_ms']),
            _an_fmt(x['hold_ms']), _an_hz(x['f0_hz']), x['verdict'], '; '.join(x['warnings']) or '-'))
    return _an_text(_SM_TITLE if title is None else title, head, body,
                    'End of summarize.' if footer is None else footer, fence)


_an_register_text('summarize', _sm_text)
