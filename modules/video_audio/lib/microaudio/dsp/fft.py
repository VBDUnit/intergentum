# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""БПФ radix-2 (прямое, обратное, вещественное), окна, частоты бинов."""
import array
import cmath
import math
from ..core.common import (ArgumentError, BIT_SLACK, beast)

# кэш по размеру: значение строится целиком и публикуется одной записью словаря (потоки без GIL
# видят либо ничего, либо готовый неизменяемый кортеж); размеров конечное число
_TW_CACHE = {}

_BR_CACHE = {}

# Large audio transforms can require millions of boxed complex values and indices.
# Retain plans for small, repeatedly used analysis windows (up to 65536 samples).
_CACHE_MAX_LENGTH = 1 << 16


def _is_pow2(n):
    return n > 0 and n & n - 1 == 0


def next_pow2(n):
    """Ближайшая степень двойки >= n (для n<=1 возвращает 1)."""
    if n <= 1:
        return 1
    return 1 << (n - 1).bit_length()


def _twiddles(n, inverse):
    key = (n, inverse)
    tw = _TW_CACHE.get(key)
    if tw is None:
        sign = 1.0 if inverse else -1.0
        ang = sign * 2.0 * math.pi / n
        tw = tuple(cmath.rect(1.0, ang * k) for k in range(n >> 1))
        if n <= _CACHE_MAX_LENGTH:
            _TW_CACHE[key] = tw         # неизменяемое значение после построения
    return tw


def _bitrev(n):
    br = _BR_CACHE.get(n)
    if br is None:
        bits = n.bit_length() - 1
        br = [0] * n
        for i in range(n):
            r = 0
            x = i
            for _ in range(bits):
                r = r << 1 | x & 1
                x >>= 1
            br[i] = r
        br = tuple(br)
        if n <= _CACHE_MAX_LENGTH:
            _BR_CACHE[n] = br
    return br


def _transform(a, inverse, state=None):
    """In-place итеративный radix-2 над списком complex. Длина -- степень 2."""
    n = len(a)
    if n <= 1:
        return a
    h = beast(state)
    h.stress(n * n.bit_length(), 'fft')
    br = _bitrev(n)
    for i in range(n):
        j = br[i]
        if i < j:
            a[i], a[j] = (a[j], a[i])
    tw = _twiddles(n, inverse)
    # первые две ступени без умножений: множители 1 и -+j
    for i in range(0, n, 2):
        u = a[i]
        v = a[i + 1]
        a[i] = u + v
        a[i + 1] = u - v
    if n >= 4:
        rot = 1j if inverse else -1j
        for i in range(0, n, 4):
            u0 = a[i]
            u1 = a[i + 1]
            t0 = a[i + 2]
            t1 = a[i + 3] * rot
            a[i] = u0 + t0
            a[i + 2] = u0 - t0
            a[i + 1] = u1 + t1
            a[i + 3] = u1 - t1
    length = 8
    while length <= n:
        half = length >> 1
        step = n // length
        for start in range(0, n, length):
            k = 0
            for i in range(start, start + half):
                t = a[i + half] * tw[k]
                a[i + half] = a[i] - t
                a[i] = a[i] + t
                k += step
        length <<= 1
    return a


def fft(x, state=None):
    """Прямое БПФ. x -- последовательность real/complex, len -- степень 2.

    Возвращает новый list[complex] длины N. Вход не мутируется.
    """
    a = [complex(v) for v in x]
    n = len(a)
    if not _is_pow2(n):
        raise ArgumentError('fft: length %d is not a power of two (see zero_pad)' % n)
    return _transform(a, inverse=False, state=state)


def ifft(X, state=None):
    """Обратное БПФ. Возвращает list[complex] длины N (вход не мутируется)."""
    a = [complex(v) for v in X]
    n = len(a)
    if not _is_pow2(n):
        raise ArgumentError('ifft: length %d is not a power of two' % n)
    _transform(a, inverse=True, state=state)
    inv = 1.0 / n
    return [v * inv for v in a]


def rfft(x, state=None):
    """БПФ вещественного входа. Возвращает list[complex] длины N//2+1.

    Содержит неизбыточную половину спектра (бины 0..N/2). Остальные бины --
    комплексно-сопряжённое зеркало. Вход дополняется/проверяется как степень 2.
    """
    n = len(x)
    if not _is_pow2(n):
        raise ArgumentError('rfft: length %d is not a power of two (see zero_pad)' % n)
    if n < 8:
        full = fft(x, state=state)
        return full[:(n >> 1) + 1]
    m = n >> 1
    # чётные отсчёты -- вещественная часть, нечётные -- мнимая: одно БПФ половинной длины
    a = [complex(x[2 * i], x[2 * i + 1]) for i in range(m)]
    _transform(a, inverse=False, state=state)
    tw = _twiddles(n, False)
    out = [0j] * (m + 1)
    z0 = a[0]
    out[0] = complex(z0.real + z0.imag, 0.0)
    out[m] = complex(z0.real - z0.imag, 0.0)
    for k in range(1, m):
        zk = a[k]
        zc = a[m - k].conjugate()
        e = (zk + zc) * 0.5
        o = (zk - zc) * -0.5j
        out[k] = e + tw[k] * o
    return out


def irfft(X, n, state=None):
    """Обратное к rfft. X -- N//2+1 бинов, n -- целевая длина (степень 2).

    Возвращает list[float] длины n. Восстанавливает зеркало по сопряжению.
    """
    if not _is_pow2(n):
        raise ArgumentError('irfft: length %d is not a power of two' % n)
    half = n >> 1
    if len(X) < half + 1:
        raise ArgumentError('irfft: at least %d bins are needed' % (half + 1))
    full = [0j] * n
    full[0] = complex(X[0])
    full[half] = complex(X[half])
    for k in range(1, half):
        full[k] = complex(X[k])
        full[n - k] = X[k].conjugate()
    out = ifft(full, state=state)
    return [v.real for v in out]


def zero_pad(x, n=None, state=None):
    """Дополнить последовательность нулями до длины n (по умолч. next_pow2)."""
    h = beast(state)
    m = len(x)
    if n is None:
        n = next_pow2(m)
    h.fear_bits(n, BIT_SLACK, 'zero_pad')
    h.stress(n, 'zero_pad')
    if n < m:
        raise ArgumentError('zero_pad: n=%d < len=%d' % (n, m))
    h.charge(n * 8)
    try:
        out = array('d', x)
        if n > m:
            out.extend(array('d', bytes(8 * (n - m))))
        return out
    finally:
        h.release(n * 8)


def fftfreq(n, d=1.0, state=None):
    """Частоты бинов БПФ (как numpy.fft.fftfreq). list[float] длины n."""
    h = beast(state)
    h.fear_bits(n, BIT_SLACK, 'fftfreq')
    h.stress(n, 'fftfreq')
    h.charge(n * 8, 'fftfreq')
    val = 1.0 / (n * d)
    out = [0.0] * n
    half = (n - 1) // 2 + 1
    for i in range(half):
        out[i] = i * val
    for i in range(half, n):
        out[i] = (i - n) * val
    return out


def _window(n, a0, a1, a2, state=None):
    h = beast(state)
    h.fear_bits(n, BIT_SLACK, 'window')
    h.stress(n, 'window')
    if n <= 1:
        return [1.0] * n
    h.charge(n * 8)
    try:
        w = [0.0] * n
        c1 = 2.0 * math.pi / (n - 1)
        c2 = 4.0 * math.pi / (n - 1)
        for i in range(n):
            w[i] = a0 - a1 * math.cos(c1 * i) + a2 * math.cos(c2 * i)
        return w
    finally:
        h.release(n * 8)


def hann(n, state=None):
    """Окно Ханна длины n (list[float])."""
    return _window(n, 0.5, 0.5, 0.0, state=state)


def hamming(n, state=None):
    """Окно Хэмминга длины n."""
    return _window(n, 0.54, 0.46, 0.0, state=state)


def blackman(n, state=None):
    """Окно Блэкмана длины n."""
    return _window(n, 0.42, 0.5, 0.08, state=state)
