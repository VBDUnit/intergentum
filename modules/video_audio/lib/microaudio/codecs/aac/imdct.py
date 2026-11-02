# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""AAC: банк фильтров -- IMDCT, окна sine/KBD, перекрытие-сложение (ISO/IEC 14496-3 §4.6.11)."""
import cmath
import math
from .tables import (_aac_KBD_LONG, _aac_KBD_SHORT, _aac_SINE_LONG, _aac_SINE_SHORT)
from ...core.common import (beast)
from ...dsp.fft import (fft)


# кэш по размеру: значение строится целиком и публикуется одной записью словаря (потоки без GIL
# видят либо ничего, либо готовый неизменяемый кортеж); размеров конечное число
_aac__IMDCT_TW = {}


def _aac__imdct_twiddles(n):
    tw = _aac__IMDCT_TW.get(n)
    if tw is None:
        m = n // 2
        pre = [cmath.exp(-1j * math.pi * k / (2 * m)) for k in range(m)]
        post = [cmath.exp(-1j * math.pi * (2 * j + 1) / (4 * m)) for j in range(m)]
        tw = (tuple(pre), tuple(post))
        _aac__IMDCT_TW[n] = tw          # кэш: значение достроено и неизменяемо до публикации
    return tw


def _aac__yext(m, y, mm):
    """DCT-IV, продолженный по симметрии: период 4M, смена знака на 2M."""
    m %= 4 * mm
    sign = 1
    if m >= 2 * mm:
        m -= 2 * mm
        sign = -1
    return sign * (y[m] if m < mm else -y[2 * mm - 1 - m])


def _aac__imdct_fast(spec, n, state=None):
    """Быстрый IMDCT O(N log N). Само-вооружён: заряжает стресс сам, не
    полагаясь на вызывающего; FFT внутри тоже само-вооружён -- двойной заряд штатно."""
    h = beast(state)
    h.stress(n, 'aac.imdct')
    m = n // 2
    pre, post = _aac__imdct_twiddles(n)
    a = [spec[k] * pre[k] for k in range(m)] + [0j] * m
    A = fft(a, state=state)
    y = [(post[j] * A[j]).real for j in range(m)]
    nq = n // 4
    scale = 2.0 / n
    return [scale * _aac__yext(nn + nq, y, m) for nn in range(n)]


def _aac__long_rise(shape):
    return _aac_KBD_LONG if shape else _aac_SINE_LONG


def _aac__short_rise(shape):
    return _aac_KBD_SHORT if shape else _aac_SINE_SHORT


def _aac__long_window(left_shape, right_shape):
    """Полное длинное окно 2048: восходящая(left) + нисходящая(right)."""
    rise_l = _aac__long_rise(left_shape)
    rise_r = _aac__long_rise(right_shape)
    return list(rise_l) + list(reversed(rise_r))


def _aac__start_window(left_shape, right_shape):
    """LONG_START 2048: длинная левая половина, правая -- переход к коротким:
    448 единиц, 128 нисходящих (short), 448 нулей."""
    w = list(_aac__long_rise(left_shape))
    w += [1.0] * 448
    w += list(reversed(_aac__short_rise(right_shape)))
    w += [0.0] * 448
    return w


def _aac__stop_window(left_shape, right_shape):
    """LONG_STOP 2048: зеркало START -- левая переход от коротких, правая длинная."""
    w = [0.0] * 448
    w += list(_aac__short_rise(left_shape))
    w += [1.0] * 448
    w += list(reversed(_aac__long_rise(right_shape)))
    return w


class _aac_AacFilterbank:
    """Стейтфул банк фильтров на канал: IMDCT + окно + перекрытие-сложение 50%.
    Хранит хвост предыдущего кадра (1024) и его window_shape.

    Само-вооружён: каждый блок списывает стресс сам (за кадр -- крупная единица), не полагаясь
    на вызывающего. IMDCT и FFT внутри тоже само-вооружены -- это штатное перекрытие страховок."""
    __slots__ = ('_prev', '_prev_shape')

    def __init__(self):
        self._prev = [0.0] * 1024
        self._prev_shape = 0

    def _emit(self, windowed):
        prev = self._prev
        out = [windowed[i] + prev[i] for i in range(1024)]
        self._prev = windowed[1024:2048]
        return out

    def long_block(self, spec, window_shape, state=None):
        """spec: 1024 коэф длинного блока. -> 1024 PCM."""
        h = beast(state)
        h.stress(2048, 'aac.fb')
        t = _aac__imdct_fast(spec, 2048, state)
        w = _aac__long_window(self._prev_shape, window_shape)
        wt = [t[i] * w[i] for i in range(2048)]
        self._prev_shape = window_shape
        return self._emit(wt)

    def start_block(self, spec, window_shape, state=None):
        h = beast(state)
        h.stress(2048, 'aac.fb')
        t = _aac__imdct_fast(spec, 2048, state)
        w = _aac__start_window(self._prev_shape, window_shape)
        wt = [t[i] * w[i] for i in range(2048)]
        self._prev_shape = window_shape
        return self._emit(wt)

    def stop_block(self, spec, window_shape, state=None):
        h = beast(state)
        h.stress(2048, 'aac.fb')
        t = _aac__imdct_fast(spec, 2048, state)
        w = _aac__stop_window(self._prev_shape, window_shape)
        wt = [t[i] * w[i] for i in range(2048)]
        self._prev_shape = window_shape
        return self._emit(wt)

    def short_block(self, spec8, window_shape, state=None):
        """spec8: 8 групп по 128 коэф. -> 1024 PCM. 8 коротких IMDCT (256), окно short,
        overlap 128 внутри кадра (зазор 448), затем overlap-add с прошлым кадром."""
        h = beast(state)
        h.stress(8 * 256, 'aac.fb')
        rise = _aac__short_rise(window_shape)
        rise_prev = _aac__short_rise(self._prev_shape)
        buf = [0.0] * 2048
        for g in range(8):
            t = _aac__imdct_fast(spec8[g], 256, state)
            wl = rise_prev if g == 0 else rise
            win = list(wl) + list(reversed(rise))
            wt = [t[i] * win[i] for i in range(256)]
            off = 448 + g * 128
            for i in range(256):
                buf[off + i] += wt[i]
        self._prev_shape = window_shape
        return self._emit(buf)
