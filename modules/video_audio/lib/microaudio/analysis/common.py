# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее для анализа коротких звуков: вход, отчёт, текст для модели, фильтр полосы и аналитический сигнал.

Отчёт (Report) -- dict с данными (единицы -- в именах ключей: _ms, _hz, _db, _lufs) и полем 'kind';
метод text() -- тот же отчёт текстом для модели: заголовок по-английски, шапка '# ...', данные в блоке
```text, концовка. Догадки (guess / verdict) всегда рядом с basis -- на чём основаны.
"""
import math
from ..core.common import ArgumentError, DEFAULT, Sound, Track, beast
from ..dsp.fft import fft, ifft, next_pow2
from ..vis.visualizer import _VisSource

_AN_EPS = 1e-30
_AN_MAX_SAMPLES_SOFT = 1 << 24          # ~6 мин стерео 48 кГц -- честно; дальше зверь кусается


class Report(dict):
    """Отчёт анализа: dict + text(**opts)."""

    def text(self, **opts):
        fn = _REPORT_TEXT.get(self.get('kind'))
        if fn is None:
            raise ArgumentError('no text form for report kind %r' % (self.get('kind'),))
        return fn(self, **opts)


_REPORT_TEXT = {}


def _an_register_text(kind, fn):
    _REPORT_TEXT[kind] = fn


def _an_db(p):
    """Мощность -> дБ (снизу -120)."""
    return 10.0 * math.log10(p) if p > 1e-12 else -120.0


def _an_tracks(audio):
    if isinstance(audio, Track):
        return [audio]
    tr = getattr(audio, 'tracks', None)
    if tr is not None:
        return list(tr)
    if isinstance(audio, (list, tuple)) and audio and all(isinstance(t, Track) for t in audio):
        return list(audio)
    raise ArgumentError('audio must be Sound, Track or a list of Track')


def _an_input(audio, start_ms, end_ms, h, op):
    """-> (каналы float -1..1, частота, роли, начало в мс). Отрезок -- start_ms/end_ms."""
    tracks = _an_tracks(audio)
    h.fear_value(len(tracks), 64, 1, op + '.channels', power=3)
    sr = tracks[0].sample_rate
    if not isinstance(sr, int) or sr < 1:
        raise ArgumentError('bad sample rate')
    for t in tracks:
        if t.sample_rate != sr:
            raise ArgumentError('all channels must share one sample rate')
    total = min(t.sample_count for t in tracks)
    i0 = _an_ms(start_ms, sr, total, 0)
    i1 = _an_ms(end_ms, sr, total, total)
    if i1 < i0:
        i1 = i0
    n = i1 - i0
    h.fear_value(n * len(tracks), _AN_MAX_SAMPLES_SOFT, 1 << 12, op + '.samples')
    h.stress(n * len(tracks), op + '.read')
    h.charge(n * len(tracks) * 32, op + '.floats')
    chans = [_VisSource(t).values(i0, i1) for t in tracks]
    roles = [t.channel_role for t in tracks]
    return chans, sr, roles, _an_origin(audio) + i0 * 1000.0 / sr


def _an_origin(audio):
    origin = audio.extra.get('time_origin_ms', 0.0) if isinstance(audio, Sound) else 0.0
    _an_check_num(origin, 'time_origin_ms', 0.0)
    return origin


def _an_ms(ms, sr, total, default):
    if ms is None:
        return default
    if not isinstance(ms, (int, float)) or isinstance(ms, bool) or not math.isfinite(ms):
        raise ArgumentError('start_ms/end_ms must be finite numbers')
    x = ms / 1000.0 * sr
    if x <= 0:
        return 0
    if x >= total:
        return total
    return int(round(x))


def _an_check_num(v, name, lo=None, hi=None, allow_none=False):
    if v is None and allow_none:
        return
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
        raise ArgumentError('%s must be a finite number' % name)
    if lo is not None and v < lo:
        raise ArgumentError('%s must be >= %g' % (name, lo))
    if hi is not None and v > hi:
        raise ArgumentError('%s must be <= %g' % (name, hi))


def _an_check_band(band, sr):
    if band is None:
        return None
    if not isinstance(band, (tuple, list)) or len(band) != 2:
        raise ArgumentError('band must be (lo_hz, hi_hz)')
    lo, hi = band
    _an_check_num(lo, 'band low', 0.0)
    _an_check_num(hi, 'band high', 0.0)
    if hi <= lo:
        raise ArgumentError('band high must be above band low')
    return float(lo), float(min(hi, sr / 2.0))


def _an_mix(chans):
    """Среднее каналов. Если среднее гасит звук (противофаза: мощность среднего меньше четверти средней
    мощности каналов) -- берётся первый канал, иначе линия «исчезла бы» при сведении."""
    if len(chans) == 1:
        return list(chans[0])
    k = 1.0 / len(chans)
    m = [sum(v) * k for v in zip(*chans)]
    pm = sum(v * v for v in m)
    pc = sum(sum(v * v for v in c) for c in chans) / len(chans)
    if pc > 0 and pm < 0.25 * pc:
        return list(chans[0])
    return m


def _an_edge_weight(f, lo, hi):
    """Вес полосы с краями -- приподнятый косинус шириной 1/6 октавы, центры краёв на lo и hi."""
    w = 1.0
    if lo > 0:
        a = lo * 2.0 ** (-1.0 / 12.0)
        b = lo * 2.0 ** (1.0 / 12.0)
        if f <= a:
            return 0.0
        if f < b:
            w *= 0.5 - 0.5 * math.cos(math.pi * (f - a) / (b - a))
    if hi is not None:
        a = hi * 2.0 ** (-1.0 / 12.0)
        b = hi * 2.0 ** (1.0 / 12.0)
        if f >= b:
            return 0.0
        if f > a:
            w *= 0.5 + 0.5 * math.cos(math.pi * (f - a) / (b - a))
    return w


_AN_BLOCK = 1 << 19          # ~11 с при 48 кГц: длиннее -- блоками с перекрытием
_AN_OVERLAP = 1 << 15        # ~0.7 с с каждой стороны: дольше звенит только полоса уже ~2 Гц


def _an_analytic(x, sr, band, h, op):
    """Аналитический сигнал (комплексный, той же длины) с фильтром полосы нулевой фазы.
    Re -- отфильтрованный сигнал, |.| -- огибающая. band=None -- без фильтра (кроме постоянной).
    Длинный отрезок -- блоками по _AN_BLOCK с перекрытием _AN_OVERLAP: от блока берётся середина."""
    n = len(x)
    if n == 0:
        return []
    if n > _AN_BLOCK + 2 * _AN_OVERLAP:
        out = []
        for s in range(0, n, _AN_BLOCK):
            a = max(0, s - _AN_OVERLAP)
            b = min(n, s + _AN_BLOCK + _AN_OVERLAP)
            z = _an_analytic_one(x[a:b], sr, band, h, op)
            out.extend(z[s - a:s - a + min(_AN_BLOCK, n - s)])
        return out
    return _an_analytic_one(x, sr, band, h, op)


def _an_analytic_one(x, sr, band, h, op):
    n = len(x)
    N = next_pow2(n + 64)
    h.fear_value(N, 1 << 23, 1 << 12, op + '.fft')
    h.stress(2 * N * N.bit_length(), op + '.fft')
    X = fft(list(x) + [0.0] * (N - n), state=h)
    half = N // 2
    lo, hi = band if band is not None else (0.0, None)
    df = sr / N
    X[0] = 0j
    for k in range(1, half):
        w = _an_edge_weight(k * df, lo, hi) if band is not None else 1.0
        X[k] = X[k] * (2.0 * w)
    X[half] = 0j
    for k in range(half + 1, N):
        X[k] = 0j
    z = ifft(X, state=h)
    return z[:n]


def _an_text(title, header, body, footer, fence=True):
    """Текст отчёта: заголовок, шапка '# ', данные (в ```text), концовка."""
    out = []
    if title:
        out.extend(title.splitlines())
    out.extend('# ' + s if s else '#' for s in header)
    if fence:
        out.append('```text')
    out.extend(body)
    if fence:
        out.append('```')
    if footer:
        out.extend(footer.splitlines())
    return '\n'.join(out) + '\n'


def _an_fmt(v, nd=1, unit=''):
    if v is None:
        return '-'
    if isinstance(v, bool):
        return 'yes' if v else 'no'
    if isinstance(v, int):
        return '%d%s' % (v, unit)
    return ('%.' + str(nd) + 'f%s') % (v, unit)


def _an_scoped(fn):
    """Публичная функция анализа: всё, что она charge'нула на чужом существе, отпускается на выходе
    (отчёт -- маленький dict, буферы не переживают вызов)."""
    import functools
    import inspect
    pos = list(inspect.signature(fn).parameters).index('state')

    @functools.wraps(fn)
    def run(*a, **kw):
        st = kw.get('state', a[pos] if len(a) > pos else None)
        if st is None or not hasattr(st, 'scope'):
            return fn(*a, **kw)
        with st.scope():
            return fn(*a, **kw)
    return run


def _an_beast(state, limits, op):
    h = beast(state, limits)
    h.touch(op)
    return h


def _an_hz(f):
    if f is None:
        return '-'
    return '%d' % int(round(f)) if f >= 100 else '%.1f' % f
