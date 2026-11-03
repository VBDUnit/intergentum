# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стерео-картина: корреляция L/R, Side/Mid, потеря при сведении в моно, баланс -- по полосам и итогом.

Корреляция при нулевом сдвиге по бинам STFT полосы: Re Σ L·R* / sqrt(Σ|L|²·Σ|R|²). Почему по полосам:
звук может быть узким внизу и широким в полосе основного тона -- это и отличает «точечный» источник от
электроники; а противофаза в одной полосе не видна ни в спектре, ни в итоге по всему звуку.
"""
import math
from ..core.common import ArgumentError, DEFAULT
from ..dsp.fft import rfft
from .common import (Report, _an_scoped, _an_beast, _an_db, _an_fmt, _an_input, _an_register_text, _an_text)

_ST_TITLE = ('Stereo image of a sound, per frequency band. corr = correlation of left and right (1 = same '
             'signal, 0 = independent, -1 = opposite polarity); side/mid = how much of the sound is in the '
             'difference L-R; mono loss = how much quieter the sound gets when L and R are summed to mono.')


def _st_hann(n):
    return [0.5 - 0.5 * math.cos(2.0 * math.pi * (i + 0.5) / n) for i in range(n)]


def _st_default_bands(nyq):
    out = []
    lo = 31.25
    while lo < nyq:
        hi = min(lo * 2.0, nyq)
        out.append((lo, hi))
        lo *= 2.0
    return out


def _st_sums(L, R, sr, h, op):
    """Взаимный и собственные спектры по бинам: (ΣRe L·R*, Σ|L|², Σ|R|², ширина бина)."""
    n = len(L)
    N = 512 if n < sr * 0.05 else 2048
    while N > 64 and N > n:
        N //= 2
    if n < N:
        N = max(64, 1 << max(6, (n - 1).bit_length()))
    hop = N // 4
    win = _st_hann(N)
    nb = N // 2 + 1
    sx = [0.0] * nb
    sl = [0.0] * nb
    sr_ = [0.0] * nb
    starts = list(range(0, max(1, n - N + 1), hop)) or [0]
    if starts[-1] + N < n:
        starts.append(n - N)
    h.stress(len(starts) * 2 * N * N.bit_length(), op + '.fft')
    for s in starts:
        a = L[s:s + N]
        b = R[s:s + N]
        if len(a) < N:
            a = a + [0.0] * (N - len(a))
            b = b + [0.0] * (N - len(b))
        XL = rfft([a[i] * win[i] for i in range(N)], state=h)
        XR = rfft([b[i] * win[i] for i in range(N)], state=h)
        for k in range(nb):
            l = XL[k]
            r = XR[k]
            sx[k] += l.real * r.real + l.imag * r.imag
            sl[k] += l.real * l.real + l.imag * l.imag
            sr_[k] += r.real * r.real + r.imag * r.imag
    return sx, sl, sr_, sr / N


def _st_measure(x, l, r):
    """Поля полосы из сумм."""
    em = (l + r + 2.0 * x) / 4.0
    es = (l + r - 2.0 * x) / 4.0
    avg = (l + r) / 2.0
    corr = x / math.sqrt(l * r) if l > 0 and r > 0 else (1.0 if l == r else 0.0)
    corr = max(-1.0, min(1.0, corr))
    side_mid = max(-60.0, min(60.0, _an_db(es) - _an_db(em))) if em > 0 else (60.0 if es > 0 else 0.0)
    mono_loss = max(-60.0, _an_db(em) - _an_db(avg)) if avg > 0 else 0.0
    bal = max(-60.0, min(60.0, _an_db(l) - _an_db(r))) if l > 0 or r > 0 else 0.0
    return {'corr': corr, 'side_mid_db': side_mid, 'mono_loss_db': mono_loss, 'balance_db': bal, '_avg': avg}


@_an_scoped
def stereo_stats(sound, bands=None, start_ms=None, end_ms=None, pair=(0, 1), limits=DEFAULT, state=None):
    """Стерео-картина звука по полосам и итогом -> Report (kind 'stereo_stats').

    bands: None -- октавы от 31.25 Гц до Найквиста; или [(lo_hz, hi_hz), ...].
    pair: какие два канала сравнивать. Меньше двух каналов -- ArgumentError.
    Поля: total, bands[] (lo_hz, hi_hz, energy_db, corr, side_mid_db, mono_loss_db, balance_db), warnings."""
    h = _an_beast(state, limits, 'stereo_stats')
    chans, sr, roles, t0 = _an_input(sound, start_ms, end_ms, h, 'stereo_stats')
    if not isinstance(pair, (tuple, list)) or len(pair) != 2 or not all(isinstance(i, int) and not isinstance(i, bool) for i in pair):
        raise ArgumentError('pair must be two channel indexes')
    if len(chans) < 2 or max(pair) >= len(chans) or min(pair) < 0 or pair[0] == pair[1]:
        raise ArgumentError('stereo_stats needs two distinct channels (have %d)' % len(chans))
    nyq = sr / 2.0
    if bands is None:
        bands = _st_default_bands(nyq)
    else:
        if not isinstance(bands, (list, tuple)) or not bands:
            raise ArgumentError('bands must be a non-empty list of (lo_hz, hi_hz)')
        h.fear_value(len(bands), 256, 1, 'stereo_stats.bands')
        bb = []
        for b in bands:
            if not isinstance(b, (list, tuple)) or len(b) != 2:
                raise ArgumentError('each band must be (lo_hz, hi_hz)')
            lo, hi = b
            for v in (lo, hi):
                if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v < 0:
                    raise ArgumentError('band edges must be finite numbers >= 0')
            if hi <= lo:
                raise ArgumentError('band high must be above band low')
            bb.append((float(lo), float(min(hi, nyq))))
        bands = bb
    L = chans[pair[0]]
    R = chans[pair[1]]
    rep = Report(kind='stereo_stats', sample_rate=sr, start_ms=t0, end_ms=t0 + len(L) * 1000.0 / sr,
                 channels=list(pair))
    if not L:
        rep.update(total=_st_measure(0.0, 0.0, 0.0), bands=[], warnings=['empty view'])
        rep['total'].pop('_avg')
        return rep
    sx, sl, srr, df = _st_sums(L, R, sr, h, 'stereo_stats')
    tot = _st_measure(sum(sx[1:]), sum(sl[1:]), sum(srr[1:]))
    out = []
    for lo, hi in bands:
        k0 = max(1, int(math.ceil(lo / df)))
        k1 = min(len(sx), int(math.ceil(hi / df)))
        if k1 <= k0:
            k1 = min(len(sx), k0 + 1)
        m = _st_measure(sum(sx[k0:k1]), sum(sl[k0:k1]), sum(srr[k0:k1]))
        m['lo_hz'] = lo
        m['hi_hz'] = hi
        out.append(m)
    top = max((m['_avg'] for m in out), default=0.0)
    warnings = []
    for m in out:
        m['energy_db'] = (_an_db(m['_avg']) - _an_db(top)) if top > 0 and m['_avg'] > 0 else -120.0
        if m['corr'] < -0.3 and m['energy_db'] > -30.0:
            warnings.append('antiphase in %d-%d Hz: corr %.2f' % (round(m['lo_hz']), round(m['hi_hz']), m['corr']))
    for m in out:
        m.pop('_avg')
    tot.pop('_avg')
    if tot['mono_loss_db'] < -6.0:
        warnings.append('mono fold-down loses %.1f dB' % -tot['mono_loss_db'])
    if abs(tot['balance_db']) > 40.0:
        warnings.append('one channel is silent')
    rep['total'] = tot
    rep['bands'] = out
    rep['warnings'] = warnings
    return rep


def _st_text(rep, title=None, footer=None, fence=True):
    t = rep['total']
    head = ['%.1f-%.1f ms, %d Hz, channels %d and %d' % (rep['start_ms'], rep['end_ms'], rep['sample_rate'],
                                                        rep['channels'][0], rep['channels'][1]),
            'whole sound: corr %+.2f, side/mid %.1f dB, mono loss %.1f dB, balance %+.1f dB (L louder if +)'
            % (t['corr'], t['side_mid_db'], t['mono_loss_db'], t['balance_db'])]
    if rep['warnings']:
        head.append('WARNINGS: ' + '; '.join(rep['warnings']))
    body = ['band Hz      | energy dB | corr  | side/mid dB | mono loss dB | balance dB']
    for m in rep['bands']:
        body.append('%-12s | %9.1f | %+.2f | %11.1f | %12.1f | %+10.1f' % (
            '%d-%d' % (round(m['lo_hz']), round(m['hi_hz'])), m['energy_db'], m['corr'], m['side_mid_db'],
            m['mono_loss_db'], m['balance_db']))
    return _an_text(_ST_TITLE if title is None else title, head, body,
                    'End of stereo_stats.' if footer is None else footer, fence)


_an_register_text('stereo_stats', _st_text)
