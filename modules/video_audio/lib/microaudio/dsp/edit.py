# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microaudio.dsp.edit -- огибающая и кривые, затухания, монтаж (cut/delete/concat/repeat/pad), анализатор
отрезков по уровню, перевод децибел. Функциональный стиль: исходные Track/Sound не меняются.

Единицы. Позиции и длины монтажа -- по умолчанию в ОТСЧЁТАХ (units='samples', точность до отсчёта);
длительности затуханий и анализатора -- в МИЛЛИСЕКУНДАХ (units='ms'), как во всей либе. Везде можно
передать units явно: 'samples' | 'ms'.

Track -- один канал; Sound -- набор каналов. Все операции над Sound -- согласованно по всем каналам
(одни и те же границы, одна и та же кривая).

Вегетативная система: минимум за вызов (touch), битовые гейты параметров ДО
арифметики над ними, размер результата -- до выделения (require_shape), кривая вызывающего --
заряд ДО каждого вызова (минимум + упорство), повтор/наложение/склейка -- сперва биты каждого множителя и
слагаемого, потом произведение/сумма.
"""
import math
from ..core.common import (ArgumentError, BIT_SLACK, DEFAULT, TIMELINE_FIELDS, Limits, MalformedError, Sound, Track,
                           UnsupportedError, beast, bytes_per_sample, edited_timeline, get_format, window_timeline)
from ..core.formats import (_read_to_f64, _write_from_f64, convert)

_EDIT_BLOCK = 32              # по умолчанию: кривая считается раз в 32 отсчёта, внутри -- линейно
_CURVE_CALL_COST = 8          # серотонин за один вызов кривой вызывающего (списывается до вызова)
_UNITS = ('samples', 'ms')


# ================================================================ общее
def _parts(x):
    """Track | Sound -> (список дорожек, True если Sound)."""
    if isinstance(x, Track):
        return [x], False
    if isinstance(x, Sound):
        if not x.tracks:
            raise MalformedError('Sound has no tracks')
        return list(x.tracks), True
    raise MalformedError('expected Track or Sound, got %s' % type(x).__name__)


def _check_track(t):
    get_format(t.sample_format)
    if t.sample_rate < 1:
        raise MalformedError('track sample_rate < 1')
    if len(t.samples) % bytes_per_sample(t.sample_format) != 0:
        raise MalformedError('track buffer unaligned to its format')


def _rate_of(tracks):
    r = tracks[0].sample_rate
    for t in tracks[1:]:
        if t.sample_rate != r:
            raise MalformedError('Sound channels have different sample rates')
    return r


def _rebuild(x, tracks, is_sound, extra=None):
    if not is_sound:
        return tracks[0]
    return Sound(tracks=tracks, source_format=x.source_format, extra=dict(x.extra) if extra is None else extra)


def _sliced(x, tracks, is_sound, keep, length, rate):
    if not is_sound or keep == [(0, length)]:
        return _rebuild(x, tracks, is_sound)
    extra = (window_timeline(x.extra, keep[0][0], rate, length * 1000.0 / rate)
             if len(keep) == 1 else edited_timeline(x.extra))
    return _rebuild(x, tracks, is_sound, extra)


def _new_track(t, buf):
    return Track(buf, t.sample_rate, t.sample_format, t.channel_role, dict(t.extra))


def _pos(value, units, rate, h, what, allow_none=False):
    """Позиция/длина в units -> целое число отсчётов (>= 0). Биты целого -- до арифметики."""
    if value is None:
        if allow_none:
            return None
        raise MalformedError('%s: value is missing' % what)
    if units not in _UNITS:
        raise UnsupportedError("units: 'samples' or 'ms'")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MalformedError('%s: a number is expected' % what)
    if isinstance(value, int):
        h.fear_bits(abs(value), op='edit.' + what)
        v = value
        if units == 'ms':
            v = (v * rate + 500) // 1000
    else:
        if not math.isfinite(value):
            raise MalformedError('%s: not a finite number' % what)
        v = value * rate / 1000.0 if units == 'ms' else value
        v = int(round(v))
        h.fear_bits(abs(v), op='edit.' + what)
    if v < 0:
        raise MalformedError('%s: negative value' % what)
    return v


def _silence_bytes(fmt, count, h):
    bps = bytes_per_sample(fmt)
    buf = h.alloc_bytes(count * bps)
    if fmt == 'u8' and count:
        buf[:] = b'\x80' * count
    return buf


# ================================================================ кривые
def _mk(fn, name):
    fn.__name__ = name
    fn.__qualname__ = 'Envelope.' + name.upper()
    return fn


def _in_linear(t):
    return t


def _in_quarter_sine(t):
    return math.sin(t * math.pi / 2.0)


def _in_half_sine(t):
    return (1.0 - math.cos(t * math.pi)) / 2.0


def _in_exponential(t):
    return (1000.0 ** t - 1.0) / 999.0             # линейно в дБ на 60 дБ; медленно в начале, быстро к концу


def _in_logarithmic(t):
    return math.log10(1.0 + 999.0 * t) / 3.0       # обратная к экспоненциальной: быстро в начале


_SHAPE_IN = {'linear': _in_linear, 'quarter_sine': _in_quarter_sine, 'half_sine': _in_half_sine,
             'exponential': _in_exponential, 'logarithmic': _in_logarithmic}


def _derive(fin, direction, name):
    if direction == 'in':
        return _mk(lambda t: fin(t), name)
    if direction == 'out':
        return _mk(lambda t: fin(1.0 - t), name)
    if direction == 'inout':                     # 0 -> 1 -> 0, пик ровно в середине
        return _mk(lambda t: fin(2.0 * t) if t <= 0.5 else fin(2.0 - 2.0 * t), name)
    raise UnsupportedError("direction: 'in' | 'out' | 'inout'")


class _EnvelopeMeta(type):
    """Стандартные кривые -- только для чтения."""

    def __setattr__(cls, name, value):
        raise AttributeError('Envelope: standard curves are read-only')

    def __delattr__(cls, name):
        raise AttributeError('Envelope: standard curves are read-only')


class Envelope(metaclass=_EnvelopeMeta):
    """Кривые для огибающей: f(t) -> коэффициент, t от 0.0 (начало куска) до 1.0 (конец куска).

    Готовые (только для чтения): LINEAR_*, QUARTER_SINE_*, HALF_SINE_*, EXPONENTIAL_*, LOGARITHMIC_*, где
    * -- IN (0 -> 1), OUT (1 -> 0, зеркальная), INOUT (0 -> 1 -> 0, пик в середине).
      linear        t
      quarter_sine  sin(t*pi/2)             -- мягкое начало, равная мощность при кроссфейде
      half_sine     (1 - cos(t*pi)) / 2     -- S-образная
      exponential   (1000^t - 1) / 999      -- линейна в дБ (60 дБ), быстро к концу
      logarithmic   log10(1 + 999 t) / 3    -- обратная к экспоненциальной, быстро в начале
    Фабрики: Envelope.curve(shape, direction), Envelope.pow_in(k) / pow_out(k) / pow_inout(k).
    Своя кривая -- любая функция f(t) -> неотрицательное конечное число (больше 1 -- усиление)."""
    SHAPES = tuple(_SHAPE_IN)
    DIRECTIONS = ('in', 'out', 'inout')

    def __init__(self):
        raise ArgumentError('Envelope is a set of curves and cannot be instantiated')

    @staticmethod
    def curve(shape, direction='in'):
        """Готовая кривая по имени формы и направлению."""
        fin = _SHAPE_IN.get(shape)
        if fin is None:
            raise UnsupportedError('unknown shape %r; available: %s' % (shape, ', '.join(_SHAPE_IN)))
        return _derive(fin, direction, '%s_%s' % (shape, direction))

    @staticmethod
    def _pow_k(k):
        if isinstance(k, bool) or not isinstance(k, (int, float)) or not math.isfinite(k) or k <= 0 or k > 1000:
            raise MalformedError('curve power: a finite number in (0, 1000]')
        return float(k)

    @staticmethod
    def pow_in(k):
        """t ** k."""
        k = Envelope._pow_k(k)
        return _mk(lambda t: t ** k, 'pow_in')

    @staticmethod
    def pow_out(k):
        """(1 - t) ** k."""
        k = Envelope._pow_k(k)
        return _mk(lambda t: (1.0 - t) ** k, 'pow_out')

    @staticmethod
    def pow_inout(k):
        """(2t) ** k до середины, затем зеркально."""
        k = Envelope._pow_k(k)
        return _mk(lambda t: (2.0 * t) ** k if t <= 0.5 else (2.0 - 2.0 * t) ** k, 'pow_inout')


for _s, _f in _SHAPE_IN.items():
    for _d in ('in', 'out', 'inout'):
        type.__setattr__(Envelope, ('%s_%s' % (_s, _d)).upper(), _derive(_f, _d, '%s_%s' % (_s, _d)))
del _s, _f, _d


def _curve_value(curve, t, h):
    """Один вызов кривой вызывающего: заряд ДО вызова (минимум + упорство), проверка результата."""
    h._drain(_CURVE_CALL_COST, 'envelope.curve')
    h.grind('envelope.curve')
    v = curve(t)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise MalformedError('envelope: curve returned a non-number (%s) at t=%.6g' % (type(v).__name__, t))
    if isinstance(v, int):
        h.fear_bits(v, BIT_SLACK, 'envelope.curve')
        try:
            v = float(v)
        except OverflowError:
            raise MalformedError('envelope: curve returned an integer too large for float at t=%.6g' % t) from None
    if not math.isfinite(v):
        raise MalformedError('envelope: curve returned %r at t=%.6g' % (v, t))
    if v < 0.0:
        raise MalformedError('envelope: curve returned a negative value %.6g at t=%.6g' % (v, t))
    return v


# ================================================================ огибающая
def envelope(x, curve, start=0, end=None, units='samples', block=_EDIT_BLOCK, limits: Limits = DEFAULT, state=None):
    """Умножить кусок [start, end) на кривую curve(t), t от 0 (первый отсчёт куска) до 1 (последний).
    Вне куска отсчёты не меняются. Track или Sound (одна кривая на все каналы). Коэффициент > 1 --
    усиление; целые форматы насыщаются, а не заворачиваются. Кривая считается раз в block отсчётов,
    внутри -- линейно (разница неслышна; меньший block -- точнее и дороже)."""
    if not callable(curve):
        raise MalformedError('envelope: curve must be a function f(t)')
    tracks, is_sound = _parts(x)
    for t in tracks:
        _check_track(t)
    rate = _rate_of(tracks)
    h = beast(state, limits)
    h.touch('envelope')
    if isinstance(block, bool) or not isinstance(block, int) or block < 1:
        raise MalformedError('envelope: block must be an integer >= 1')
    h.fear_bits(block, op='envelope.block')
    n = max(t.sample_count for t in tracks)
    s = _pos(start, units, rate, h, 'start')
    e = _pos(end, units, rate, h, 'end', allow_none=True)
    if e is None:
        e = n
    if s > e:
        raise MalformedError('envelope: start > end')
    if e > n:
        raise MalformedError('envelope: end is past the end of the sound (%d > %d)' % (e, n))
    for t in tracks:
        h.require_shape(1, t.sample_rate, t.sample_count, t.sample_format)
    m = e - s
    gains = None
    if m > 0:
        # кривая -- в точках 0, block, 2*block, ..., m-1 (t = p / (m-1)); заряд за каждый вызов -- до вызова
        h.stress(m, 'envelope.curve')
        pts = list(range(0, m, block))
        if pts[-1] != m - 1:
            pts.append(m - 1)
        den = float(m - 1) if m > 1 else 1.0
        vals = [_curve_value(curve, p / den, h) for p in pts]
        gains = (pts, vals)
    out = []
    for t in tracks:
        bps = bytes_per_sample(t.sample_format)
        buf = h.alloc_bytes(len(t.samples))
        buf[:] = t.samples
        te = min(e, t.sample_count)
        if gains is not None and s < te:
            pts, vals = gains
            with h.scope():
                seg = _read_to_f64(h, t.samples[s * bps:te * bps], t.sample_format)
                h.stress(te - s, 'envelope.apply')
                k = 0
                for i in range(te - s):
                    while k + 1 < len(pts) and pts[k + 1] <= i:
                        k += 1
                    if k + 1 < len(pts):
                        p0, p1 = pts[k], pts[k + 1]
                        g = vals[k] + (vals[k + 1] - vals[k]) * (i - p0) / (p1 - p0)
                    else:
                        g = vals[k]
                    seg[i] *= g
                enc = _write_from_f64(h, seg, t.sample_format)
            buf[s * bps:te * bps] = enc
        out.append(_new_track(t, buf))
    return _rebuild(x, out, is_sound)


# ================================================================ затухания
def _length(x):
    tracks, _ = _parts(x)
    return max(t.sample_count for t in tracks), _rate_of(tracks)


def fade_in(x, duration, curve=Envelope.LINEAR_IN, units='ms', limits: Limits = DEFAULT, state=None):
    """Нарастание на первых duration (по умолчанию мс). Длиннее звука -- на весь звук."""
    h = beast(state, limits)
    h.touch('fade_in')
    n, rate = _length(x)
    d = min(_pos(duration, units, rate, h, 'duration'), n)
    return envelope(x, curve, 0, d, units='samples', limits=limits, state=h)


def fade_out(x, duration, curve=Envelope.LINEAR_OUT, units='ms', limits: Limits = DEFAULT, state=None):
    """Затухание на последних duration (по умолчанию мс). Длиннее звука -- на весь звук."""
    h = beast(state, limits)
    h.touch('fade_out')
    n, rate = _length(x)
    d = min(_pos(duration, units, rate, h, 'duration'), n)
    return envelope(x, curve, n - d, n, units='samples', limits=limits, state=h)


def crossfade(a, b, duration, curve=Envelope.QUARTER_SINE_IN, units='ms', limits: Limits = DEFAULT, state=None):
    """Стык a и b с перекрытием duration: конец a затухает зеркальной кривой curve(1-t), начало b нарастает
    кривой curve(t), перекрытые куски складываются. Длина результата = len(a) + len(b) - перекрытие.
    По умолчанию -- четверть синуса (равная мощность). Формат результата -- формат a."""
    h = beast(state, limits)
    h.touch('crossfade')
    if not callable(curve):
        raise MalformedError('crossfade: curve must be a function f(t)')
    ta, sa = _parts(a)
    tb, sb = _parts(b)
    if sa != sb:
        raise MalformedError('crossfade: both arguments must be Track or both Sound')
    if len(ta) != len(tb):
        raise MalformedError('crossfade: different channel counts (%d and %d)' % (len(ta), len(tb)))
    ra, rb = _rate_of(ta), _rate_of(tb)
    if ra != rb:
        raise MalformedError('crossfade: different sample rates (%d and %d)' % (ra, rb))
    na, _ = _length(a)
    nb, _ = _length(b)
    d = _pos(duration, units, ra, h, 'duration')
    if d > na or d > nb:
        raise MalformedError('crossfade: overlap is longer than one of the pieces')
    mirror = _mk(lambda t: curve(1.0 - t), 'crossfade_out')
    head = cut(a, 0, na - d, limits=limits, state=h)
    tail = envelope(cut(a, na - d, na, limits=limits, state=h), mirror, limits=limits, state=h)
    bh = envelope(cut(b, 0, d, limits=limits, state=h), curve, limits=limits, state=h)
    rest = cut(b, d, nb, limits=limits, state=h)
    over = _overlap_add(tail, bh, h)
    return concat([head, over, rest], limits=limits, state=h)


def _overlap_add(a, b, h):
    """Сумма двух кусков одной длины (Track или Sound) в формате a, с насыщением целых форматов."""
    ta, sa = _parts(a)
    tb, _ = _parts(b)
    out = []
    for x, y in zip(ta, tb):
        with h.scope():
            fx = _read_to_f64(h, x.samples, x.sample_format)
            fy = _read_to_f64(h, y.samples, y.sample_format)
            h.stress(len(fx), 'crossfade.sum')
            for i in range(len(fx)):
                fx[i] += fy[i]
            enc = _write_from_f64(h, fx, x.sample_format)
        buf = h.alloc_bytes(len(enc))
        buf[:] = enc
        out.append(_new_track(x, buf))
    return _rebuild(a, out, sa, edited_timeline(a.extra) if sa else None)


# ================================================================ монтаж
def cut(x, start, end=None, units='samples', limits: Limits = DEFAULT, state=None):
    """Оставить кусок [start, end). Точно до отсчёта; для Sound -- одни границы на все каналы."""
    tracks, is_sound = _parts(x)
    for t in tracks:
        _check_track(t)
    rate = _rate_of(tracks)
    h = beast(state, limits)
    h.touch('cut')
    n = max(t.sample_count for t in tracks)
    s = _pos(start, units, rate, h, 'start')
    e = _pos(end, units, rate, h, 'end', allow_none=True)
    if e is None:
        e = n
    if s > e:
        raise MalformedError('cut: start > end')
    if e > n:
        raise MalformedError('cut: end is past the end of the sound (%d > %d)' % (e, n))
    out = []
    for t in tracks:
        bps = bytes_per_sample(t.sample_format)
        a, b = min(s, t.sample_count), min(e, t.sample_count)
        h.require_shape(1, t.sample_rate, b - a, t.sample_format)
        buf = h.alloc_bytes((b - a) * bps)
        buf[:] = t.samples[a * bps:b * bps]
        out.append(_new_track(t, buf))
    return _sliced(x, out, is_sound, [(s, e)] if s < e else [], n, rate)


def _ranges(ranges, units, rate, h):
    """[(start, end)], (start, end) или [{'start', 'end'}] -> отсортированные слитые [(s, e)] в отсчётах."""
    if isinstance(ranges, dict) or (isinstance(ranges, (tuple, list)) and len(ranges) == 2
                                    and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in ranges)):
        ranges = [ranges]
    if not isinstance(ranges, (list, tuple)):
        raise MalformedError('ranges: a list of (start, end) pairs or {start, end} dicts')
    h.stress(len(ranges), 'delete.ranges')
    out = []
    for r in ranges:
        h.grind('delete.range')
        if isinstance(r, dict):
            if 'start' not in r or 'end' not in r:
                raise MalformedError("ranges: a dict needs 'start' and 'end'")
            a, b = r['start'], r['end']
        elif isinstance(r, (tuple, list)) and len(r) == 2:
            a, b = r
        else:
            raise MalformedError('ranges: an item must be a (start, end) pair or a dict')
        a = _pos(a, units, rate, h, 'start')
        b = _pos(b, units, rate, h, 'end')
        if a > b:
            raise MalformedError('ranges: start > end')
        if a < b:
            out.append((a, b))
    out.sort()
    merged = []
    for a, b in out:
        if merged and a <= merged[-1][1]:
            if b > merged[-1][1]:
                merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return merged


def _kept_ranges(removed, length):
    keep = []
    position = 0
    for start, end in removed:
        start, end = min(start, length), min(end, length)
        if start > position:
            keep.append((position, start))
        position = end
    if position < length:
        keep.append((position, length))
    return keep


def delete(x, ranges, units='samples', limits: Limits = DEFAULT, state=None):
    """Выкинуть один или несколько кусков [start, end) и сомкнуть остальное. ranges -- (start, end),
    список таких пар или список словарей {'start', 'end'} (например, выход find_segments с тем же units)."""
    tracks, is_sound = _parts(x)
    for t in tracks:
        _check_track(t)
    rate = _rate_of(tracks)
    h = beast(state, limits)
    h.touch('delete')
    rs = _ranges(ranges, units, rate, h)
    out = []
    length = max(t.sample_count for t in tracks)
    kept = _kept_ranges(rs, length)
    for t in tracks:
        bps = bytes_per_sample(t.sample_format)
        n = t.sample_count
        keep = kept if n == length else _kept_ranges(rs, n)
        total = sum(b - a for a, b in keep)
        h.require_shape(1, t.sample_rate, total, t.sample_format)
        buf = h.alloc_bytes(total * bps)
        o = 0
        for a, b in keep:
            ln = (b - a) * bps
            buf[o:o + ln] = t.samples[a * bps:b * bps]
            o += ln
        out.append(_new_track(t, buf))
    return _sliced(x, out, is_sound, kept, length, rate)


def concat(items, limits: Limits = DEFAULT, state=None):
    """Склеить подряд список Track (или список Sound). Частоты и число каналов обязаны совпадать (иначе
    ошибка). Формат результата -- формат первого; остальные приводятся к нему."""
    h = beast(state, limits)
    h.touch('concat')
    if not isinstance(items, (list, tuple)) or not items:
        raise MalformedError('concat: a non-empty list is needed')
    h.stress(len(items), 'concat.items')
    parts = []
    for it in items:
        h.grind('concat.item')
        tr, snd = _parts(it)
        for t in tr:
            _check_track(t)
        parts.append((tr, snd))
    is_sound = parts[0][1]
    nch = len(parts[0][0])
    rate = _rate_of(parts[0][0])
    for tr, snd in parts[1:]:
        if snd != is_sound:
            raise MalformedError('concat: Track and Sound are mixed')
        if len(tr) != nch:
            raise MalformedError('concat: different channel counts (%d and %d)' % (nch, len(tr)))
        if _rate_of(tr) != rate:
            raise MalformedError('concat: different sample rates (%d and %d)' % (rate, _rate_of(tr)))
    out = []
    for c in range(nch):
        first = parts[0][0][c]
        fmt = first.sample_format
        bps = bytes_per_sample(fmt)
        total = 0
        for tr, _ in parts:                          # сумма длин: слагаемые -- по одному, каждый с проверкой
            total += tr[c].sample_count
            h.require_shape(1, rate, total, fmt)
        buf = h.alloc_bytes(total * bps)
        o = 0
        for tr, _ in parts:
            t = tr[c]
            if t.sample_format != fmt:
                t = convert(t, fmt, limits, state=h)
            ln = len(t.samples)
            buf[o:o + ln] = t.samples
            o += ln
        out.append(_new_track(first, buf))
    if not is_sound or len(items) == 1:
        return _rebuild(items[0], out, is_sound)
    nonempty = [item for item, (tracks, _) in zip(items, parts) if any(t.sample_count for t in tracks)]
    extra = dict(items[0].extra)
    if len(nonempty) == 1:
        for key in TIMELINE_FIELDS:
            extra.pop(key, None)
            if key in nonempty[0].extra:
                extra[key] = nonempty[0].extra[key]
    else:
        extra = edited_timeline(extra)
    return _rebuild(items[0], out, is_sound, extra)


def repeat(x, count, limits: Limits = DEFAULT, state=None):
    """Повторить count раз подряд (count = 0 -- пустой результат)."""
    tracks, is_sound = _parts(x)
    for t in tracks:
        _check_track(t)
    h = beast(state, limits)
    h.touch('repeat')
    if isinstance(count, bool) or not isinstance(count, int):
        raise MalformedError('repeat: count must be an integer')
    if count < 0:
        raise MalformedError('repeat: count is negative')
    h.fear_bits(count, op='repeat.count')             # биты множителя -- до произведения
    h.fear_value(count, 100000, 1, 'repeat.count')   # 1e5 повторов -- уже странно; 1e7 -- насмерть
    out = []
    for t in tracks:
        n = t.sample_count
        h.fear_bits(n, op='repeat.length')
        total = n * count                              # оба множителя уже малые по битам
        h.require_shape(1, t.sample_rate, total, t.sample_format)
        buf = h.alloc_bytes(total * bytes_per_sample(t.sample_format))
        src = bytes(t.samples)
        ln = len(src)
        for k in range(count):
            if k % 4096 == 0:
                h.grind('repeat.copy')
            buf[k * ln:(k + 1) * ln] = src
        out.append(_new_track(t, buf))
    return _rebuild(x, out, is_sound, edited_timeline(x.extra) if is_sound and count != 1 else None)


def pad(x, before=0, after=0, units='samples', limits: Limits = DEFAULT, state=None):
    """Дописать тишину по краям."""
    tracks, is_sound = _parts(x)
    for t in tracks:
        _check_track(t)
    rate = _rate_of(tracks)
    h = beast(state, limits)
    h.touch('pad')
    a = _pos(before, units, rate, h, 'before')
    b = _pos(after, units, rate, h, 'after')
    out = []
    for t in tracks:
        fmt = t.sample_format
        bps = bytes_per_sample(fmt)
        n = t.sample_count
        h.require_shape(1, rate, a, fmt)               # слагаемые -- по одному
        h.require_shape(1, rate, a + n, fmt)
        h.require_shape(1, rate, a + n + b, fmt)
        buf = _silence_bytes(fmt, a + n + b, h)
        buf[a * bps:(a + n) * bps] = t.samples
        out.append(_new_track(t, buf))
    return _rebuild(x, out, is_sound, edited_timeline(x.extra) if is_sound and (a or b) else None)


# ================================================================ анализатор отрезков
def _window_flags(x, threshold_db, measure, win_ms, h):
    """Окна win_ms: уровень (rms / peak по всем каналам окна) против порога -> (флаги «ниже порога», wn, n)."""
    if measure not in ('rms', 'max_rms', 'peak'):
        raise UnsupportedError("measure: 'rms', 'max_rms' or 'peak'")
    if isinstance(threshold_db, bool) or not isinstance(threshold_db, (int, float)) or not math.isfinite(threshold_db):
        raise MalformedError('threshold_db: a finite number is expected')
    if isinstance(win_ms, bool) or not isinstance(win_ms, (int, float)) or not math.isfinite(win_ms) or win_ms <= 0:
        raise MalformedError('win_ms: a positive finite number is expected')
    if threshold_db > 200 or threshold_db < -400:
        raise MalformedError('threshold_db: outside [-400, 200] dB')
    tracks, _ = _parts(x)
    for t in tracks:
        _check_track(t)
    fs = _rate_of(tracks)
    n = max(t.sample_count for t in tracks)
    for t in tracks:
        h.require_shape(1, fs, t.sample_count, t.sample_format)
    T = 10.0 ** (threshold_db / 20.0)
    wn = int(win_ms * fs / 1000.0)
    if wn < 1:
        wn = 1
    h.fear_bits(wn, op='segments.window')
    flags = []
    with h.scope():
        xs = [_read_to_f64(h, t.samples, t.sample_format) for t in tracks]
        pos = 0
        while pos < n:
            h.stress(wn * len(xs), 'segments.window')
            if measure == 'rms':
                s = 0.0
                cnt = 0
                for arr in xs:
                    hi = min(pos + wn, len(arr))
                    for i in range(pos, hi):
                        s += arr[i] * arr[i]
                    cnt += max(0, hi - pos)
                lvl = (s / cnt) ** 0.5 if cnt else 0.0
            elif measure == 'max_rms':
                power = 0.0
                for arr in xs:
                    hi = min(pos + wn, len(arr))
                    if hi > pos:
                        energy = sum(arr[i] * arr[i] for i in range(pos, hi))
                        power = max(power, energy / (hi - pos))
                lvl = power ** 0.5
            else:
                lvl = 0.0
                for arr in xs:
                    for i in range(pos, min(pos + wn, len(arr))):
                        v = arr[i] if arr[i] >= 0.0 else -arr[i]
                        if v > lvl:
                            lvl = v
            flags.append(lvl < T)
            pos += wn
    return flags, wn, n, fs


def _runs(flags, wn, n):
    """Флаги окон -> сплошные пробеги [(start, end, флаг)] в отсчётах (конец обрезан по n)."""
    runs = []
    i = 0
    nw = len(flags)
    while i < nw:
        j = i
        while j < nw and flags[j] == flags[i]:
            j += 1
        runs.append((i * wn, min(j * wn, n), flags[i]))
        i = j
    return runs


def find_segments(x, threshold_db, mode='below', measure='rms', win_ms=20.0, min_len=0, max_len=None, units='ms',
                  limits: Limits = DEFAULT, state=None):
    """Куски тише (mode='below') или не тише (mode='above') порога threshold_db (dBFS), длиной от min_len до
    max_len (в units). Уровень -- в окнах win_ms: 'rms' по всем отсчётам, 'max_rms' по наиболее громкому
    каналу или 'peak'. Возвращает только подходящие куски: [{'start': ..., 'end': ...}] в units ('ms' или 'samples')."""
    if mode not in ('below', 'above'):
        raise UnsupportedError("mode: 'below' or 'above'")
    if units not in _UNITS:
        raise UnsupportedError("units: 'samples' or 'ms'")
    h = beast(state, limits)
    h.touch('find_segments')
    flags, wn, n, fs = _window_flags(x, threshold_db, measure, win_ms, h)
    lo = _pos(min_len, units, fs, h, 'min_len')
    hi = _pos(max_len, units, fs, h, 'max_len', allow_none=True)
    want = mode == 'below'
    res = []
    for s, e, fl in _runs(flags, wn, n):
        if fl != want:
            continue
        ln = e - s
        if ln < lo or (hi is not None and ln > hi):
            continue
        if units == 'ms':
            res.append({'start': s * 1000.0 / fs, 'end': e * 1000.0 / fs})
        else:
            res.append({'start': s, 'end': e})
    return res


# ================================================================ уровень: RMS и пик (dBFS)
def _level_db(x, kind, floor_db, start, end, units, limits, state, op):
    """Уровень куска [start, end) в dBFS: 'rms' -- корень из средней мощности, 'peak' -- max|x|. Для Sound --
    по всем каналам вместе (как у pydub). Тишина / пустой кусок -> -inf или floor_db."""
    tracks, _ = _parts(x)
    for t in tracks:
        _check_track(t)
    rate = _rate_of(tracks)
    h = beast(state, limits)
    h.touch(op)
    n = max(t.sample_count for t in tracks)
    s = _pos(0 if start is None else start, units, rate, h, 'start')
    e = _pos(end, units, rate, h, 'end', allow_none=True)
    if e is None:
        e = n
    if s > e:
        raise MalformedError('%s: start > end' % op)
    if e > n:
        raise MalformedError('%s: end is past the end of the sound (%d > %d)' % (op, e, n))
    acc = 0.0                                      # сумма квадратов -- во float (не длинное целое)
    peak = 0.0
    cnt = 0
    for t in tracks:
        a, b = min(s, t.sample_count), min(e, t.sample_count)
        h.require_shape(1, t.sample_rate, b - a, t.sample_format)
        if b <= a:
            continue
        bps = bytes_per_sample(t.sample_format)
        with h.scope():
            v = _read_to_f64(h, t.samples[a * bps:b * bps], t.sample_format)
            h.stress(b - a, op)
            if kind == 'rms':
                blk = 0.0
                for i, q in enumerate(v):
                    blk += q * q
                    if i & 4095 == 4095:                # по блокам: точнее на длинных записях
                        acc += blk
                        blk = 0.0
                acc += blk
            else:
                for q in v:
                    aq = -q if q < 0.0 else q
                    if aq > peak:
                        peak = aq
        cnt += b - a
    if kind == 'rms':
        lvl = math.sqrt(acc / cnt) if cnt else 0.0
    else:
        lvl = peak
    if lvl == 0.0:
        return _floor(float('-inf'), floor_db)
    return _floor(20.0 * math.log10(lvl), floor_db)


def rms_db(x, floor_db=None, start=None, end=None, units='ms', limits: Limits = DEFAULT, state=None):
    """Среднеквадратичный уровень в dBFS: 20*log10(RMS / полная шкала) (полная шкала -- full_scale(формат)).
    Track или Sound (все каналы вместе, как seg.dBFS у pydub). Окно [start, end) -- по желанию (units: 'ms'
    по умолчанию или 'samples'). Тишина -> -inf или floor_db. Синус на полной шкале -> -3.01 dBFS."""
    return _level_db(x, 'rms', floor_db, start, end, units, limits, state, 'rms_db')


def peak_level_db(x, floor_db=None, start=None, end=None, units='ms', limits: Limits = DEFAULT, state=None):
    """Пиковый уровень в dBFS: 20*log10(max|x| / полная шкала). Интерфейс -- как у rms_db."""
    return _level_db(x, 'peak', floor_db, start, end, units, limits, state, 'peak_db')


# ================================================================ децибелы
_FULL_SCALE = {'u8': 128.0, 's16': 32768.0, 's24': 8388608.0, 's32': 2147483648.0, 'f32': 1.0, 'f64': 1.0}
_INT_RANGE = {'u8': (0, 255), 's16': (-32768, 32767), 's24': (-8388608, 8388607), 's32': (-2147483648, 2147483647)}


def _num(v, what, h):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise MalformedError('%s: a number is expected' % what)
    if isinstance(v, int):
        h.fear_bits(abs(v), op='db.' + what)
    elif math.isnan(v):
        raise MalformedError('%s: NaN' % what)
    return v


def _floor(db, floor_db):
    if floor_db is None:
        return db
    if isinstance(floor_db, bool) or not isinstance(floor_db, (int, float)) or math.isnan(floor_db):
        raise MalformedError('floor_db: a number is expected')
    return db if db > floor_db else float(floor_db)


def amplitude_to_db(x, floor_db=None, limits: Limits = DEFAULT, state=None):
    """20*log10(|x|). Знак -- это фаза, не громкость: берётся модуль. 0 -> -inf (или floor_db)."""
    h = beast(state, limits)
    h.touch('amplitude_to_db')
    x = abs(_num(x, 'amplitude', h))
    if x == 0:
        return _floor(float('-inf'), floor_db)
    return _floor(20.0 * math.log10(x), floor_db)


def db_to_amplitude(db, limits: Limits = DEFAULT, state=None):
    """10 ** (db / 20); -inf -> 0.0."""
    h = beast(state, limits)
    h.touch('db_to_amplitude')
    db = _num(db, 'db', h)
    if db == float('-inf'):
        return 0.0
    if db > 6000:
        raise MalformedError('db_to_amplitude: value above 6000 dB overflows a float')
    return 10.0 ** (db / 20.0)


def power_to_db(p, floor_db=None, limits: Limits = DEFAULT, state=None):
    """10*log10(p), p >= 0. 0 -> -inf (или floor_db)."""
    h = beast(state, limits)
    h.touch('power_to_db')
    p = _num(p, 'power', h)
    if p < 0:
        raise MalformedError('power_to_db: power cannot be negative')
    if p == 0:
        return _floor(float('-inf'), floor_db)
    return _floor(10.0 * math.log10(p), floor_db)


def db_to_power(db, limits: Limits = DEFAULT, state=None):
    """10 ** (db / 10); -inf -> 0.0."""
    h = beast(state, limits)
    h.touch('db_to_power')
    db = _num(db, 'db', h)
    if db == float('-inf'):
        return 0.0
    if db > 3000:
        raise MalformedError('db_to_power: value above 3000 dB overflows a float')
    return 10.0 ** (db / 10.0)


def full_scale(sample_format):
    """Амплитуда, соответствующая 0 dBFS: 2^(бит-1) для целых со знаком (u8 -- 128 вокруг середины 128),
    1.0 для float."""
    get_format(sample_format)
    return _FULL_SCALE[sample_format]


def sample_to_dbfs(value, sample_format, floor_db=None, limits: Limits = DEFAULT, state=None):
    """Сырой отсчёт формата -> dBFS (по модулю). s16: 32767 -> -0.00027, 1 -> -90.31."""
    h = beast(state, limits)
    h.touch('sample_to_dbfs')
    fs = full_scale(sample_format)
    v = _num(value, 'value', h)
    rng = _INT_RANGE.get(sample_format)
    if rng is not None:
        if isinstance(v, float) and v != int(v):
            raise MalformedError('sample_to_dbfs: a %s sample must be an integer' % sample_format)
        v = int(v)
        if not rng[0] <= v <= rng[1]:
            raise MalformedError('sample_to_dbfs: %s is outside the range %s' % (sample_format, rng))
        if sample_format == 'u8':
            v -= 128
    return amplitude_to_db(v / fs, floor_db, limits, state=h)


def dbfs_to_sample(db, sample_format, limits: Limits = DEFAULT, state=None):
    """dBFS -> положительный отсчёт формата (целые -- округление с насыщением в диапазон; u8 -- вокруг 128)."""
    h = beast(state, limits)
    h.touch('dbfs_to_sample')
    fs = full_scale(sample_format)
    amp = db_to_amplitude(db, limits, state=h)
    rng = _INT_RANGE.get(sample_format)
    if rng is None:
        return amp
    if sample_format == 'u8':
        return min(255, 128 + int(round(amp * 128.0)))
    return min(rng[1], int(round(amp * fs)))
