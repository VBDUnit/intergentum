# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Инструменты над дорожками: синтез, усиление, смешивание, арифметика, ресемплинг, фильтры и
эквалайзеры, спектр, Гёрцель и DTMF, анализ тишины, лимитер, ремикс каналов."""
import math
from ..core.common import (BIT_SLACK, DEFAULT, Limits, MalformedError, Sound, Track, UnsupportedError, beast, bytes_per_sample, get_format)
from ..core.formats import (_read_to_f64, _write_from_f64)
from .fft import (hann, rfft)
from .edit import (_pos, _runs, _window_flags, peak_level_db)


def _validate(track: Track) -> None:
    get_format(track.sample_format)
    if track.sample_rate < 1:
        raise MalformedError('track sample_rate < 1')
    if len(track.samples) % bytes_per_sample(track.sample_format) != 0:
        raise MalformedError('track buffer unaligned to its format')


def _check_gain(factor: float, h) -> None:
    if not math.isfinite(factor):
        raise MalformedError('gain factor not finite (nan/inf)')
    h.fear_value(int(abs(factor)), 1000000, 100, 'gain')


def make_track(sample_count: int, sample_rate: int, sample_format: str, limits: Limits=DEFAULT, state=None) -> Track:
    """Тишина заданной длины. sample_count из ПАРАМЕТРА -> гейт ДО аллокации."""
    get_format(sample_format)
    if sample_count < 0:
        raise MalformedError('negative sample_count')
    h = beast(state, limits)
    h.touch('make_track')
    h.require_shape(1, sample_rate, sample_count, sample_format)
    bps = bytes_per_sample(sample_format)
    buf = h.alloc_bytes(sample_count * bps)
    if sample_format == 'u8' and len(buf):
        buf[:] = b'\x80' * len(buf)
    return Track(buf, sample_rate, sample_format, 'mono')


def gain(track: Track, factor: float, limits: Limits=DEFAULT, state=None) -> Track:
    """Умножение амплитуды на factor с клампом. Новый Track."""
    _validate(track)
    h = beast(state, limits)
    h.touch('gain')
    _check_gain(factor, h)
    n = track.sample_count
    h.require_shape(1, track.sample_rate, n, track.sample_format)
    with h.scope():
        f = _read_to_f64(h, track.samples, track.sample_format)
        h.stress(n)
        for i in range(n):
            f[i] *= factor
        out = _write_from_f64(h, f, track.sample_format)
    return Track(out, track.sample_rate, track.sample_format, track.channel_role, dict(track.extra))


def mix(a, b, gain_a: float=1.0, gain_b: float=1.0, position=0, units: str='samples', limits: Limits=DEFAULT, state=None):
    """Смешать b поверх a (с усилениями), b начинается с position внутри a (по умолчанию 0; units -- 'samples'
    или 'ms'). Длина результата -- max(len(a), position + len(b)), недостающее -- тишина. Отрицательный
    коэффициент законен (переворот фазы). Выход -- в формате a, целые форматы насыщаются. Track или Sound
    (оба одного вида, одинаковое число каналов; для Sound -- согласованно по всем каналам)."""
    if isinstance(a, Sound) or isinstance(b, Sound):
        if not (isinstance(a, Sound) and isinstance(b, Sound)):
            raise MalformedError('mix: both arguments must be Track or both Sound')
        if len(a.tracks) != len(b.tracks) or not a.tracks:
            raise MalformedError('mix: different channel counts (%d and %d)' % (len(a.tracks), len(b.tracks)))
        h = beast(state, limits)
        h.touch('mix.sound')
        out = [mix(ta, tb, gain_a, gain_b, position, units, limits, state=h) for ta, tb in zip(a.tracks, b.tracks)]
        return Sound(tracks=out, source_format=a.source_format, extra=dict(a.extra))
    _validate(a)
    _validate(b)
    if a.sample_rate != b.sample_rate:
        raise MalformedError('mix: sample rates differ; resample first')
    h = beast(state, limits)
    h.touch('mix')
    _check_gain(gain_a, h)
    _check_gain(gain_b, h)
    pos = _pos(position, units, a.sample_rate, h, 'position')      # биты позиции -- до арифметики
    na, nb = (a.sample_count, b.sample_count)
    h.require_shape(1, a.sample_rate, pos, a.sample_format)       # слагаемые -- по одному, до выделения
    end_b = pos + nb
    L = na if na > end_b else end_b
    out_fmt = a.sample_format
    h.require_shape(1, a.sample_rate, L, out_fmt)
    with h.scope():
        fa = _read_to_f64(h, a.samples, a.sample_format)
        fb = _read_to_f64(h, b.samples, b.sample_format)
        mixed = h.alloc_array('d', L)
        h.stress(L)
        for i in range(na):
            mixed[i] = fa[i] * gain_a
        for i in range(nb):
            mixed[pos + i] += fb[i] * gain_b
        out = _write_from_f64(h, mixed, out_fmt)
    return Track(out, a.sample_rate, out_fmt, a.channel_role, dict(a.extra))


def _binop(a: Track, b: Track, op: str, limits: Limits, state=None) -> Track:
    _validate(a)
    _validate(b)
    if a.sample_rate != b.sample_rate:
        raise MalformedError(f'{op}: sample rates differ')
    if a.sample_format != b.sample_format:
        raise MalformedError(f'{op}: sample formats differ')
    if a.sample_count != b.sample_count:
        raise MalformedError(f'{op}: lengths differ')
    h = beast(state, limits)
    h.touch('_binop')
    n = a.sample_count
    h.require_shape(1, a.sample_rate, n, a.sample_format)
    with h.scope():
        fa = _read_to_f64(h, a.samples, a.sample_format)
        fb = _read_to_f64(h, b.samples, b.sample_format)
        h.stress(n)
        if op == 'add':
            for i in range(n):
                fa[i] = fa[i] + fb[i]
        elif op == 'sub':
            for i in range(n):
                fa[i] = fa[i] - fb[i]
        elif op == 'mul':
            for i in range(n):
                fa[i] = fa[i] * fb[i]
        out = _write_from_f64(h, fa, a.sample_format)
    return Track(out, a.sample_rate, a.sample_format, a.channel_role, dict(a.extra))


def add(a: Track, b: Track, limits: Limits=DEFAULT, state=None) -> Track:
    return _binop(a, b, 'add', limits, state)


def sub(a: Track, b: Track, limits: Limits=DEFAULT, state=None) -> Track:
    return _binop(a, b, 'sub', limits, state)


def mul(a: Track, b: Track, limits: Limits=DEFAULT, state=None) -> Track:
    return _binop(a, b, 'mul', limits, state)


def resample(track: Track, new_rate: int, limits: Limits=DEFAULT, state=None) -> Track:
    """Линейная интерполяция к new_rate. Абсурдная частота ловится ДО выделения памяти:
    битовый гейт и страх величины new_rate, require_shape на размер выхода.
    Понижение частоты -- без антиалиасингового фильтра (наивная интерполяция)."""
    _validate(track)
    if new_rate < 1:
        raise MalformedError(f'resample: new_rate {new_rate} < 1')
    h = beast(state, limits)
    h.touch('resample')
    h.fear_bits(new_rate, BIT_SLACK, 'resample.rate')
    h.fear_value(new_rate, 768000, 100, 'resample.rate')
    old_rate = track.sample_rate
    n_in = track.sample_count
    out_samples = n_in * new_rate // old_rate if n_in else 0
    fmt = track.sample_format
    h.require_shape(1, new_rate, out_samples, fmt)
    if new_rate == old_rate:
        buf = h.alloc_bytes(len(track.samples))
        buf[:] = track.samples
        return Track(buf, new_rate, fmt, track.channel_role, dict(track.extra))
    with h.scope():
        f_in = _read_to_f64(h, track.samples, fmt)
        f_out = h.alloc_array('d', out_samples)
        h.stress(out_samples)
        ratio = old_rate / new_rate
        last = n_in - 1
        for j in range(out_samples):
            pos = j * ratio
            i = int(pos)
            if i >= last:
                f_out[j] = f_in[last]
            else:
                frac = pos - i
                f_out[j] = f_in[i] * (1.0 - frac) + f_in[i + 1] * frac
        out = _write_from_f64(h, f_out, fmt)
    return Track(out, new_rate, fmt, track.channel_role, dict(track.extra))

_BIQUAD_KINDS = ('lowpass', 'highpass', 'bandpass', 'notch', 'peak', 'lowshelf', 'highshelf')


def _biquad_coeffs(kind, freq, q, gain_db, fs):
    """RBJ-коэффициенты (b0,b1,b2,a1,a2), нормированные на a0."""
    w0 = 2.0 * math.pi * freq / fs
    cw = math.cos(w0)
    sw = math.sin(w0)
    alpha = sw / (2.0 * q)
    if kind == 'lowpass':
        b0 = (1.0 - cw) / 2.0
        b1 = 1.0 - cw
        b2 = b0
        a0 = 1.0 + alpha
        a1 = -2.0 * cw
        a2 = 1.0 - alpha
    elif kind == 'highpass':
        b0 = (1.0 + cw) / 2.0
        b1 = -(1.0 + cw)
        b2 = b0
        a0 = 1.0 + alpha
        a1 = -2.0 * cw
        a2 = 1.0 - alpha
    elif kind == 'bandpass':
        b0 = alpha
        b1 = 0.0
        b2 = -alpha
        a0 = 1.0 + alpha
        a1 = -2.0 * cw
        a2 = 1.0 - alpha
    elif kind == 'notch':
        b0 = 1.0
        b1 = -2.0 * cw
        b2 = 1.0
        a0 = 1.0 + alpha
        a1 = -2.0 * cw
        a2 = 1.0 - alpha
    elif kind == 'peak':
        A = 10.0 ** (gain_db / 40.0)
        b0 = 1.0 + alpha * A
        b1 = -2.0 * cw
        b2 = 1.0 - alpha * A
        a0 = 1.0 + alpha / A
        a1 = -2.0 * cw
        a2 = 1.0 - alpha / A
    elif kind == 'lowshelf':
        A = 10.0 ** (gain_db / 40.0)
        sq = 2.0 * math.sqrt(A) * alpha
        b0 = A * (A + 1.0 - (A - 1.0) * cw + sq)
        b1 = 2.0 * A * (A - 1.0 - (A + 1.0) * cw)
        b2 = A * (A + 1.0 - (A - 1.0) * cw - sq)
        a0 = A + 1.0 + (A - 1.0) * cw + sq
        a1 = -2.0 * (A - 1.0 + (A + 1.0) * cw)
        a2 = A + 1.0 + (A - 1.0) * cw - sq
    else:
        A = 10.0 ** (gain_db / 40.0)
        sq = 2.0 * math.sqrt(A) * alpha
        b0 = A * (A + 1.0 + (A - 1.0) * cw + sq)
        b1 = -2.0 * A * (A - 1.0 + (A + 1.0) * cw)
        b2 = A * (A + 1.0 + (A - 1.0) * cw - sq)
        a0 = A + 1.0 - (A - 1.0) * cw + sq
        a1 = 2.0 * (A - 1.0 - (A + 1.0) * cw)
        a2 = A + 1.0 - (A - 1.0) * cw - sq
    return (b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0)


def _biquad_apply(x, b0, b1, b2, a1, a2):
    """Прямая форма I на месте (x -- array f64). Нулевое начальное состояние."""
    x1 = 0.0
    x2 = 0.0
    y1 = 0.0
    y2 = 0.0
    for i in range(len(x)):
        xv = x[i]
        yv = b0 * xv + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2 = x1
        x1 = xv
        y2 = y1
        y1 = yv
        x[i] = yv


def biquad(track: Track, kind: str, freq: float, q: float=0.7071067811865476, gain_db: float=0.0, limits: Limits=DEFAULT, state=None) -> Track:
    """RBJ-биквад. kind: lowpass/highpass/bandpass/notch/peak/lowshelf/highshelf.
    freq Гц в (0, fs/2); q>0; gain_db (peak/shelf). Обработка в f64, выход в формате
    дорожки. Параметры проверяются ДО выделения памяти."""
    _validate(track)
    if kind not in _BIQUAD_KINDS:
        raise UnsupportedError('biquad: unknown filter type %r' % (kind,))
    fs = track.sample_rate
    if not 0.0 < freq < fs / 2.0:
        raise MalformedError('biquad: frequency outside (0, fs/2)')
    if q <= 0.0 or q > 1000.0:
        raise MalformedError('biquad: Q outside (0, 1000]')
    if gain_db < -48.0 or gain_db > 48.0:
        raise MalformedError('biquad: gain outside [-48, 48] dB')
    h = beast(state, limits)
    h.touch('biquad')
    n = track.sample_count
    fmt = track.sample_format
    h.require_shape(1, fs, n, fmt)
    b0, b1, b2, a1, a2 = _biquad_coeffs(kind, freq, q, gain_db, fs)
    with h.scope():
        x = _read_to_f64(h, track.samples, fmt)
        h.stress(n)
        _biquad_apply(x, b0, b1, b2, a1, a2)
        out = _write_from_f64(h, x, fmt)
    return Track(out, fs, fmt, track.channel_role, dict(track.extra))


def spectrum(track: Track, nfft: int=2048, overlap: float=0.5, limits: Limits=DEFAULT, state=None):
    """Спектр дорожки методом Уэлча. Возвращает list[(freq_hz, db)] длиной
    nfft//2+1, dBFS (0 дБ = амплитуда 1.0). Полноразмерный синус читается как 0 дБ
    на своём бине. nfft -- степень 2 (по умолч. 2048 -> ~1025 точек)."""
    _validate(track)
    if isinstance(nfft, bool) or not isinstance(nfft, int) or nfft < 16 or nfft & nfft - 1 != 0:
        raise MalformedError('spectrum: nfft must be a power of two, at least 16')
    if not 0.0 <= overlap < 1.0:
        raise MalformedError('spectrum: overlap must be in [0, 1)')
    fs = track.sample_rate
    fmt = track.sample_format
    n = track.sample_count
    h = beast(state, limits)
    h.touch('spectrum')
    h.require_shape(1, fs, n, fmt)
    half = nfft // 2
    w = hann(nfft, state=h)
    wsum = 0.0
    for v in w:
        wsum += v
    if wsum <= 0.0:
        wsum = 1.0
    hop = int(nfft * (1.0 - overlap)) or 1
    with h.scope():
        x = _read_to_f64(h, track.samples, fmt)
        power = h.alloc_array('d', half + 1)
        if n < nfft:
            starts = [0]
        else:
            starts = list(range(0, n - nfft + 1, hop))
        for st in starts:
            h.stress(nfft)
            seg = [(x[st + i] if st + i < n else 0.0) * w[i] for i in range(nfft)]
            X = rfft(seg, state=h)
            for k in range(half + 1):
                c = X[k]
                power[k] += c.real * c.real + c.imag * c.imag
        nseg = len(starts)
        out = []
        for k in range(half + 1):
            amp = (power[k] / nseg) ** 0.5 / wsum
            if 0 < k < half:
                amp *= 2.0
            db = 20.0 * math.log10(amp) if amp > 1e-12 else -240.0
            out.append((k * fs / nfft, db))
    return out


def dominant_freq(track: Track, nfft: int=4096, limits: Limits=DEFAULT, state=None) -> float:
    """Доминирующая частота (Гц) по спектру: пик + параболическая интерполяция
    по дБ (суб-бинная точность). DC-бин исключён."""
    spec = spectrum(track, nfft=nfft, limits=limits, state=state)
    if len(spec) < 3:
        return 0.0
    best = 1
    bestdb = spec[1][1]
    for k in range(2, len(spec) - 1):
        if spec[k][1] > bestdb:
            bestdb = spec[k][1]
            best = k
    ym1 = spec[best - 1][1]
    y0 = spec[best][1]
    yp1 = spec[best + 1][1]
    denom = ym1 - 2.0 * y0 + yp1
    delta = 0.5 * (ym1 - yp1) / denom if abs(denom) > 1e-12 else 0.0
    if delta > 0.5:
        delta = 0.5
    elif delta < -0.5:
        delta = -0.5
    return (best + delta) * track.sample_rate / nfft


def peak_db(x, floor_db=None, start=None, end=None, units: str='ms', limits: Limits=DEFAULT, state=None) -> float:
    """Пиковый уровень в dBFS (0 дБ = полная шкала): max|x| по дорожке или по всем каналам Sound. Тишина ->
    -inf или floor_db (как amplitude_to_db). Окно [start, end) -- по желанию. Общее ядро с rms_db (dsp.edit)."""
    return peak_level_db(x, floor_db, start, end, units, limits, state=state)


def band_amplitude_db(track: Track, freq: float, q: float=1.0, limits: Limits=DEFAULT, state=None) -> float:
    """Амплитуда частоты в dBFS: bandpass-биквад (freq, q) -> RMS -> пик-эквивалент.
    Полноразмерный синус на freq читается как 0 дБ. q -- селективность полосы."""
    _validate(track)
    fs = track.sample_rate
    if not 0.0 < freq < fs / 2.0:
        raise MalformedError('band_amplitude_db: frequency outside (0, fs/2)')
    if q <= 0.0 or q > 1000.0:
        raise MalformedError('band_amplitude_db: Q outside (0, 1000]')
    h = beast(state, limits)
    h.touch('band_amplitude_db')
    n = track.sample_count
    h.require_shape(1, fs, n, track.sample_format)
    b0, b1, b2, a1, a2 = _biquad_coeffs('bandpass', freq, q, 0.0, fs)
    with h.scope():
        x = _read_to_f64(h, track.samples, track.sample_format)
        h.stress(n)
        _biquad_apply(x, b0, b1, b2, a1, a2)
        s = 0.0
        for v in x:
            s += v * v
        rms = (s / n) ** 0.5 if n else 0.0
    amp = rms * 1.4142135623730951
    return 20.0 * math.log10(amp) if amp > 1e-12 else -240.0


def _goertzel_power(x, start, n, freq, fs):
    """Мощность сигнала x[start:start+n] на частоте freq (алгоритм Гёрцеля)."""
    w = 2.0 * math.pi * freq / fs
    coeff = 2.0 * math.cos(w)
    s0 = 0.0
    s1 = 0.0
    s2 = 0.0
    for i in range(start, start + n):
        s0 = x[i] + coeff * s1 - s2
        s2 = s1
        s1 = s0
    return s1 * s1 + s2 * s2 - coeff * s1 * s2


def goertzel(track: Track, freqs, limits: Limits=DEFAULT, state=None):
    """Мощность дорожки на каждой из freqs (Гёрцель). Возвращает list[float]
    (относительная энергия). Дешевле полного спектра для нескольких частот."""
    _validate(track)
    fs = track.sample_rate
    for f in freqs:
        if not 0.0 < f < fs / 2.0:
            raise MalformedError('goertzel: frequency outside (0, fs/2)')
    h = beast(state, limits)
    h.touch('goertzel')
    n = track.sample_count
    h.require_shape(1, fs, n, track.sample_format)
    with h.scope():
        x = _read_to_f64(h, track.samples, track.sample_format)
        out = []
        for f in freqs:
            h.stress(n)
            out.append(_goertzel_power(x, 0, n, f, fs))
    return out

_DTMF_LOW = (697.0, 770.0, 852.0, 941.0)

_DTMF_HIGH = (1209.0, 1336.0, 1477.0, 1633.0)

_DTMF_KEYS = (('1', '2', '3', 'A'), ('4', '5', '6', 'B'), ('7', '8', '9', 'C'), ('*', '0', '#', 'D'))


def detect_dtmf(track: Track, track2: Track=None, inverted: bool=False, block_ms: float=40.0, limits: Limits=DEFAULT, state=None):
    """Распознать DTMF-символы. Банк Гёрцеля на 8 частот по блокам block_ms.
    track2 (опц.): вторая дорожка для точности; inverted -> взаимоинверсные сигналы
    (дифференциальный приём (a-b)/2 -- подавляет синфазный шум), иначе усреднение.
    Возвращает list[dict(symbol, start_ms, end_ms)]."""
    _validate(track)
    fs = track.sample_rate
    h = beast(state, limits)
    h.touch('detect_dtmf')
    n = track.sample_count
    h.require_shape(1, fs, n, track.sample_format)
    with h.scope():
        a = _read_to_f64(h, track.samples, track.sample_format)
        if track2 is not None:
            _validate(track2)
            if track2.sample_rate != fs:
                raise MalformedError('detect_dtmf: tracks have different sample rates')
            b = _read_to_f64(h, track2.samples, track2.sample_format)
            m = n if n < track2.sample_count else track2.sample_count
            x = h.alloc_array('d', m)
            if inverted:
                for i in range(m):
                    x[i] = (a[i] - b[i]) * 0.5
            else:
                for i in range(m):
                    x[i] = (a[i] + b[i]) * 0.5
            n = m
        else:
            x = a
        bn = int(block_ms * fs / 1000.0)
        if bn < 8:
            bn = 8
        freqs = _DTMF_LOW + _DTMF_HIGH
        raw = []
        pos = 0
        while pos + bn <= n:
            h.stress(bn * len(freqs))
            etot = 0.0
            for i in range(pos, pos + bn):
                etot += x[i] * x[i]
            powers = [_goertzel_power(x, pos, bn, f, fs) for f in freqs]
            sym = _dtmf_decide(powers, etot)
            raw.append(sym)
            pos += bn
    segs = []
    i = 0
    blk_ms = bn * 1000.0 / fs
    while i < len(raw):
        if raw[i] is None:
            i += 1
            continue
        j = i
        while j < len(raw) and raw[j] == raw[i]:
            j += 1
        segs.append({'symbol': raw[i], 'start_ms': i * blk_ms, 'end_ms': j * blk_ms})
        i = j
    return segs


def _dtmf_decide(powers, etot):
    """8 мощностей Гёрцеля + энергия блока -> символ или None.
    Критерий: в каждой группе явный победитель, обе тоны несут долю энергии, twist OK."""
    if etot < 1e-09:
        return None
    low = powers[:4]
    high = powers[4:]
    li = max(range(4), key=lambda k: low[k])
    hi = max(range(4), key=lambda k: high[k])
    lp = low[li]
    hp = high[hi]
    l2 = max((low[k] for k in range(4) if k != li), default=0.0)
    h2 = max((high[k] for k in range(4) if k != hi), default=0.0)
    if lp < 4.0 * l2 or hp < 4.0 * h2:
        return None
    if lp < 0.01 * etot * etot or hp < 0.01 * etot * etot:
        pass
    if lp > 6.3 * hp or hp > 6.3 * lp:
        return None
    return _DTMF_KEYS[li][hi]


def fill_track(track: Track, value: float=0.0, limits: Limits=DEFAULT, state=None) -> Track:
    """Залить дорожку одним значением (нормированный float, 0=тишина, 1.0=full-scale)."""
    _validate(track)
    h = beast(state, limits)
    h.touch('fill_track')
    n = track.sample_count
    fmt = track.sample_format
    h.require_shape(1, track.sample_rate, n, fmt)
    with h.scope():
        x = h.alloc_array('d', n)
        h.stress(n)
        for i in range(n):
            x[i] = value
        out = _write_from_f64(h, x, fmt)
    return Track(out, track.sample_rate, fmt, track.channel_role, dict(track.extra))

_WAVEFORMS = ('sine', 'square', 'triangle', 'saw')


def synth(waveform: str, freq: float, sample_count: int, sample_rate: int, sample_format: str='f32', amplitude: float=1.0, phase: float=0.0, limits: Limits=DEFAULT, state=None) -> Track:
    """Генератор: sine/square/triangle/saw. freq Гц (0, fs/2), амплитуда (0 дБ=1.0),
    phase в радианах. Наивные (не band-limited) -- square/saw алиасят на ВЧ."""
    if waveform not in _WAVEFORMS:
        raise UnsupportedError('synth: waveform %r is not supported' % (waveform,))
    if not 0.0 < freq < sample_rate / 2.0:
        raise MalformedError('synth: frequency outside (0, fs/2)')
    if amplitude < 0.0 or amplitude > 100.0:
        raise MalformedError('synth: amplitude outside [0, 100]')
    h = beast(state, limits)
    h.touch('synth')
    h.require_shape(1, sample_rate, sample_count, sample_format)
    p0 = phase / (2.0 * math.pi)
    with h.scope():
        x = h.alloc_array('d', sample_count)
        h.stress(sample_count)
        for i in range(sample_count):
            ph = (freq * i / sample_rate + p0) % 1.0
            if waveform == 'sine':
                v = math.sin(2.0 * math.pi * ph)
            elif waveform == 'square':
                v = 1.0 if ph < 0.5 else -1.0
            elif waveform == 'saw':
                v = 2.0 * ph - 1.0
            else:
                v = 1.0 - 4.0 * abs(ph - 0.5)
            x[i] = amplitude * v
        out = _write_from_f64(h, x, sample_format)
    return Track(out, sample_rate, sample_format, 'mono', {})

_BLEND_MODES = ('replace', 'add', 'average', 'max', 'min', 'subtract', 'multiply')


def blend(dst: Track, src: Track, mode: str='add', limits: Limits=DEFAULT, state=None) -> Track:
    """Наложить src на dst (с позиции 0) в области перекрытия. mode:
    replace/add/average/max/min/subtract/multiply. Вне перекрытия dst не меняется.
    Выход в формате dst."""
    _validate(dst)
    _validate(src)
    if mode not in _BLEND_MODES:
        raise UnsupportedError('blend: mode %r is not supported' % (mode,))
    if dst.sample_rate != src.sample_rate:
        raise MalformedError('blend: sample rates differ; resample first')
    h = beast(state, limits)
    h.touch('blend')
    n = dst.sample_count
    fmt = dst.sample_format
    h.require_shape(1, dst.sample_rate, n, fmt)
    ov = src.sample_count if src.sample_count < n else n
    with h.scope():
        d = _read_to_f64(h, dst.samples, fmt)
        s = _read_to_f64(h, src.samples, src.sample_format)
        h.stress(ov)
        for i in range(ov):
            a = d[i]
            b = s[i]
            if mode == 'replace':
                d[i] = b
            elif mode == 'add':
                d[i] = a + b
            elif mode == 'average':
                d[i] = (a + b) * 0.5
            elif mode == 'max':
                d[i] = a if a > b else b
            elif mode == 'min':
                d[i] = a if a < b else b
            elif mode == 'subtract':
                d[i] = a - b
            else:
                d[i] = a * b
        out = _write_from_f64(h, d, fmt)
    return Track(out, dst.sample_rate, fmt, dst.channel_role, dict(dst.extra))


def gain_db(track: Track, db: float, limits: Limits=DEFAULT, state=None) -> Track:
    """Изменить громкость на db дБ (0 дБ=1.0). Переиспользует gain."""
    if db < -200.0 or db > 200.0:
        raise MalformedError('gain_db: outside [-200, 200] dB')
    return gain(track, 10.0 ** (db / 20.0), limits, state=state)


def invert_value(track: Track, limits: Limits=DEFAULT, state=None) -> Track:
    """Инверсия по значению: x -> -x."""
    _validate(track)
    h = beast(state, limits)
    h.touch('invert_value')
    n = track.sample_count
    fmt = track.sample_format
    h.require_shape(1, track.sample_rate, n, fmt)
    with h.scope():
        x = _read_to_f64(h, track.samples, fmt)
        h.stress(n)
        for i in range(n):
            x[i] = -x[i]
        out = _write_from_f64(h, x, fmt)
    return Track(out, track.sample_rate, fmt, track.channel_role, dict(track.extra))


def reverse_time(track: Track, limits: Limits=DEFAULT, state=None) -> Track:
    """Инверсия по времени: развернуть порядок сэмплов."""
    _validate(track)
    h = beast(state, limits)
    h.touch('reverse_time')
    n = track.sample_count
    fmt = track.sample_format
    bps = bytes_per_sample(fmt)
    h.require_shape(1, track.sample_rate, n, fmt)
    with h.scope():
        h.stress(n)
        src = track.samples
        out = bytearray(len(src))
        for i in range(n):
            j = n - 1 - i
            out[i * bps:(i + 1) * bps] = src[j * bps:(j + 1) * bps]
    return Track(out, track.sample_rate, fmt, track.channel_role, dict(track.extra))


def limiter(track: Track, threshold_db: float=0.0, drive: float=0.0, limits: Limits=DEFAULT, state=None) -> Track:
    """Лимит амплитуды на пороге threshold_db (0 дБ=1.0). drive=0 -> жёсткий клип;
    drive>0 -> мягкое (ламповое) tanh-насыщение, нелинейность растёт с drive."""
    _validate(track)
    if threshold_db > 0.0 or threshold_db < -120.0:
        raise MalformedError('limiter: threshold outside [-120, 0] dB')
    if drive < 0.0 or drive > 100.0:
        raise MalformedError('limiter: drive outside [0, 100]')
    h = beast(state, limits)
    h.touch('limiter')
    n = track.sample_count
    fmt = track.sample_format
    h.require_shape(1, track.sample_rate, n, fmt)
    T = 10.0 ** (threshold_db / 20.0)
    k = 1.0 + drive
    with h.scope():
        x = _read_to_f64(h, track.samples, fmt)
        h.stress(n)
        if drive <= 0.0:
            for i in range(n):
                v = x[i]
                x[i] = T if v > T else -T if v < -T else v
        else:
            for i in range(n):
                x[i] = T * math.tanh(k * x[i] / T)
        out = _write_from_f64(h, x, fmt)
    return Track(out, track.sample_rate, fmt, track.channel_role, dict(track.extra))


def silence_segments(track: Track, threshold_db: float=-40.0, win_ms: float=20.0, min_len_ms: float=0.0, limits: Limits=DEFAULT, state=None):
    """ЯДРО анализа тишины (переиспользуется: длительность тишины, json, strip, утв.).
    Огибающая по RMS в окнах win_ms; окно тихое если RMS < threshold_db. Возвращает
    list[dict(start_ms, end_ms, silent)] -- сплошное разбиение дорожки. Сегменты короче
    min_len_ms сливаются с соседями. Окна -- общее ядро с find_segments (dsp.edit)."""
    _validate(track)
    h = beast(state, limits)
    h.touch('silence_segments')
    flags, wn, n, fs = _window_flags(track, threshold_db, 'rms', win_ms, h)
    segs = [{'start_ms': st * 1000.0 / fs, 'end_ms': en * 1000.0 / fs, 'silent': fl}
            for st, en, fl in _runs(flags, wn, n)]
    if min_len_ms > 0.0 and len(segs) > 1:
        merged = [segs[0]]
        for sg in segs[1:]:
            if sg['end_ms'] - sg['start_ms'] < min_len_ms:
                merged[-1]['end_ms'] = sg['end_ms']
            else:
                merged.append(sg)
        segs = merged
    return segs


def total_silence_ms(track: Track, threshold_db: float=-40.0, limits: Limits=DEFAULT, state=None) -> float:
    """Суммарная длительность тишины (мс). Переиспользует silence_segments."""
    return sum((s['end_ms'] - s['start_ms'] for s in silence_segments(track, threshold_db, limits=limits, state=state) if s['silent']))


def strip_threshold(track: Track, threshold_db: float, mode: str='below', win_ms: float=20.0, limits: Limits=DEFAULT, state=None) -> Track:
    """Занулить сегменты тише ("below") / громче ("above") порога. Огибающая через
    silence_segments (переиспользование ядра)."""
    if mode not in ('below', 'above'):
        raise UnsupportedError('strip_threshold: mode below|above')
    _validate(track)
    fs = track.sample_rate
    fmt = track.sample_format
    n = track.sample_count
    h = beast(state, limits)
    h.touch('strip_threshold')
    segs = silence_segments(track, threshold_db, win_ms=win_ms, state=h)
    h.require_shape(1, fs, n, fmt)
    with h.scope():
        x = _read_to_f64(h, track.samples, fmt)
        h.stress(n)
        for sg in segs:
            kill = sg['silent'] if mode == 'below' else not sg['silent']
            if not kill:
                continue
            a = int(sg['start_ms'] * fs / 1000.0)
            b = int(sg['end_ms'] * fs / 1000.0)
            for i in range(a, b if b <= n else n):
                x[i] = 0.0
        out = _write_from_f64(h, x, fmt)
    return Track(out, fs, fmt, track.channel_role, dict(track.extra))


_EQ_BANDS_SOFT = 64      # больше полос у честного эквалайзера не бывает: выше -- страх растёт квадратом


def equalizer(track: Track, bands, limits: Limits=DEFAULT, state=None) -> Track:
    """Параметрический EQ: последовательная цепочка биквадов. bands -- список
    (kind, freq, q, gain_db). Переиспользует _biquad_coeffs/_biquad_apply."""
    _validate(track)
    fs = track.sample_rate
    fmt = track.sample_format
    n = track.sample_count
    h = beast(state, limits)
    h.touch('equalizer')
    h.fear_value(len(bands), _EQ_BANDS_SOFT, op='equalizer.bands')
    coeffs = []
    for kind, freq, q, gdb in bands:
        h.grind('equalizer.band')
        if kind not in _BIQUAD_KINDS:
            raise UnsupportedError('equalizer: unknown filter type %r' % (kind,))
        if not 0.0 < freq < fs / 2.0:
            raise MalformedError('equalizer: frequency outside (0, fs/2)')
        if q <= 0.0 or q > 1000.0 or gdb < -48.0 or (gdb > 48.0):
            raise MalformedError('equalizer: Q or gain out of range')
        coeffs.append(_biquad_coeffs(kind, freq, q, gdb, fs))
    h.require_shape(1, fs, n, fmt)
    with h.scope():
        x = _read_to_f64(h, track.samples, fmt)
        for b0, b1, b2, a1, a2 in coeffs:
            h.stress(n)
            _biquad_apply(x, b0, b1, b2, a1, a2)
        out = _write_from_f64(h, x, fmt)
    return Track(out, fs, fmt, track.channel_role, dict(track.extra))


def graphic_eq(track: Track, gains_db, f0: float=31.25, bands_per_octave: int=1, limits: Limits=DEFAULT, state=None) -> Track:
    """Графический EQ поверх параметрического: фикс. полосы (по умолч. октавные от
    31.25 Гц), gains_db -- усиление на каждую полосу. Q подобран под ширину полосы."""
    fs = track.sample_rate
    ratio = 2.0 ** (1.0 / bands_per_octave)
    q = ratio ** 0.5 / (ratio - 1.0)
    bands = []
    f = f0
    for g in gains_db:
        if f >= fs / 2.0:
            break
        bands.append(('peak', f, q, g))
        f *= ratio
    return equalizer(track, bands, limits, state=state)


def remix_channels(sound: Sound, layout: str='stereo', limits: Limits=DEFAULT, state=None) -> Sound:
    """Ремикс каналов по шаблону: "mono" (усреднить все в 1) или "stereo" (моно->2
    дубля; N>2 -> даунмикс в 2). Дорожки должны иметь одну частоту/формат."""
    if layout not in ('mono', 'stereo'):
        raise UnsupportedError('remix_channels: layout mono|stereo')
    tracks = sound.tracks
    if not tracks:
        raise MalformedError('remix_channels: no tracks')
    fs = tracks[0].sample_rate
    fmt = tracks[0].sample_format
    for t in tracks:
        _validate(t)
        if t.sample_rate != fs or t.sample_format != fmt:
            raise MalformedError('remix_channels: tracks differ in sample rate or format')
    h = beast(state, limits)
    h.touch('remix_channels')
    n = max((t.sample_count for t in tracks))
    nout = 1 if layout == 'mono' else 2
    h.require_shape(nout, fs, n, fmt)
    with h.scope():
        chans = [_read_to_f64(h, t.samples, fmt) for t in tracks]
        counts = [t.sample_count for t in tracks]

        def avg_all(i):
            s = 0.0
            for c in range(len(chans)):
                if i < counts[c]:
                    s += chans[c][i]
            return s / len(chans)
        if layout == 'mono':
            mono = h.alloc_array('d', n)
            h.stress(n)
            for i in range(n):
                mono[i] = avg_all(i)
            out = [Track(_write_from_f64(h, mono, fmt), fs, fmt, 'mono', {})]
        else:
            if len(tracks) == 1:
                L = chans[0]
                R = chans[0]
                ln = counts[0]
                rn = counts[0]
            elif len(tracks) == 2:
                L, R = (chans[0], chans[1])
                ln, rn = (counts[0], counts[1])
            else:
                Lb = h.alloc_array('d', n)
                Rb = h.alloc_array('d', n)
                h.stress(n)
                for i in range(n):
                    sl = sr = 0.0
                    cl = cr = 0
                    for c in range(len(chans)):
                        if i < counts[c]:
                            if c % 2 == 0:
                                sl += chans[c][i]
                                cl += 1
                            else:
                                sr += chans[c][i]
                                cr += 1
                    Lb[i] = sl / cl if cl else 0.0
                    Rb[i] = sr / cr if cr else 0.0
                L, R, ln, rn = (Lb, Rb, n, n)
            h.stress(n)
            lb = h.alloc_array('d', ln)
            for i in range(ln):
                lb[i] = L[i]
            rb = h.alloc_array('d', rn)
            for i in range(rn):
                rb[i] = R[i]
            out = [Track(_write_from_f64(h, lb, fmt), fs, fmt, 'left', {}), Track(_write_from_f64(h, rb, fmt), fs, fmt, 'right', {})]
    return Sound(out)
