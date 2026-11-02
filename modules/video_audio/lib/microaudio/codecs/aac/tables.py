# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""AAC: таблицы swb_offset, окна sine/KBD, таблица |q|^(4/3)."""
import math


_aac__SWB_L_96 = (0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 44, 48, 52, 56, 64, 72, 80, 88, 96, 108, 120, 132, 144, 156, 172, 188, 212, 240, 276, 320, 384, 448, 512, 576, 640, 704, 768, 832, 896, 960, 1024)

_aac__SWB_L_64 = (0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 44, 48, 52, 56, 64, 72, 80, 88, 100, 112, 124, 140, 156, 172, 192, 216, 240, 268, 304, 344, 384, 424, 464, 504, 544, 584, 624, 664, 704, 744, 784, 824, 864, 904, 944, 984, 1024)

_aac__SWB_L_48 = (0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 48, 56, 64, 72, 80, 88, 96, 108, 120, 132, 144, 160, 176, 196, 216, 240, 264, 292, 320, 352, 384, 416, 448, 480, 512, 544, 576, 608, 640, 672, 704, 736, 768, 800, 832, 864, 896, 928, 1024)

_aac__SWB_L_32 = (0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 48, 56, 64, 72, 80, 88, 96, 108, 120, 132, 144, 160, 176, 196, 216, 240, 264, 292, 320, 352, 384, 416, 448, 480, 512, 544, 576, 608, 640, 672, 704, 736, 768, 800, 832, 864, 896, 928, 960, 992, 1024)

_aac__SWB_L_24 = (0, 4, 8, 12, 16, 20, 24, 28, 32, 36, 40, 44, 52, 60, 68, 76, 84, 92, 100, 108, 116, 124, 136, 148, 160, 172, 188, 204, 220, 240, 260, 284, 308, 336, 364, 396, 432, 468, 508, 552, 600, 652, 704, 768, 832, 896, 960, 1024)

_aac__SWB_L_16 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 72, 80, 88, 100, 112, 124, 136, 148, 160, 172, 184, 196, 212, 228, 244, 260, 280, 300, 320, 344, 368, 396, 424, 456, 492, 532, 572, 616, 664, 716, 772, 832, 896, 960, 1024)

_aac__SWB_L_8 = (0, 12, 24, 36, 48, 60, 72, 84, 96, 108, 120, 132, 144, 156, 172, 188, 204, 220, 236, 252, 268, 288, 308, 328, 348, 372, 396, 420, 448, 476, 508, 544, 580, 620, 664, 712, 764, 820, 880, 944, 1024)

_aac__SWB_S_96 = (0, 4, 8, 12, 16, 20, 24, 32, 40, 48, 64, 92, 128)

_aac__SWB_S_48 = (0, 4, 8, 12, 16, 20, 28, 36, 44, 56, 68, 80, 96, 112, 128)

_aac__SWB_S_24 = (0, 4, 8, 12, 16, 20, 24, 28, 36, 44, 52, 64, 76, 92, 108, 128)

_aac__SWB_S_16 = (0, 4, 8, 12, 16, 20, 24, 28, 32, 40, 48, 60, 72, 88, 108, 128)

_aac__SWB_S_8 = (0, 4, 8, 12, 16, 20, 24, 28, 36, 44, 52, 60, 72, 88, 108, 128)

_aac_SWB_OFFSET_LONG = (_aac__SWB_L_96, _aac__SWB_L_96, _aac__SWB_L_64, _aac__SWB_L_48, _aac__SWB_L_48, _aac__SWB_L_32, _aac__SWB_L_24, _aac__SWB_L_24, _aac__SWB_L_16, _aac__SWB_L_16, _aac__SWB_L_16, _aac__SWB_L_8, _aac__SWB_L_8)

_aac_SWB_OFFSET_SHORT = (_aac__SWB_S_96, _aac__SWB_S_96, _aac__SWB_S_96, _aac__SWB_S_48, _aac__SWB_S_48, _aac__SWB_S_48, _aac__SWB_S_24, _aac__SWB_S_24, _aac__SWB_S_16, _aac__SWB_S_16, _aac__SWB_S_16, _aac__SWB_S_8, _aac__SWB_S_8)


def _aac__sine_window(half, full):
    """Восходящая половина синусного окна: sin(pi/full*(k+0.5)), k=0..half-1.
    Полное окно симметрично: full_win = half + reversed(half). Long full=2048,
    short full=256."""
    return [math.sin(math.pi / full * (k + 0.5)) for k in range(half)]


def _aac__bessel_i0(x):
    """Модифицированная функция Бесселя I0 рядом (сходится быстро для нужных x)."""
    s = 1.0
    term = 1.0
    k = 1
    half = x / 2.0
    while True:
        term *= (half / k) ** 2
        s += term
        if term < 1e-12 * s:
            break
        k += 1
    return s


def _aac__kbd_window(n, alpha):
    """Kaiser-Bessel Derived окно длины n. alpha -- параметр ядра (AAC: long=4, short=6).
    Гарантирует Princen-Bradley: w[k]^2 + w[k+n]^2 == 1."""
    beta = math.pi * alpha
    w = [0.0] * (n + 1)
    for k in range(n + 1):
        r = 2.0 * k / n - 1.0
        w[k] = _aac__bessel_i0(beta * math.sqrt(max(0.0, 1.0 - r * r)))
    total = sum(w)
    out = [0.0] * n
    run = 0.0
    for k in range(n):
        run += w[k]
        out[k] = math.sqrt(run / total)
    return out

_aac__KBD_ALPHA_LONG = 4.0

_aac__KBD_ALPHA_SHORT = 6.0

_aac_SINE_LONG = _aac__sine_window(1024, 2048)

_aac_SINE_SHORT = _aac__sine_window(128, 256)

_aac_KBD_LONG = _aac__kbd_window(1024, _aac__KBD_ALPHA_LONG)

_aac_KBD_SHORT = _aac__kbd_window(128, _aac__KBD_ALPHA_SHORT)

_aac__IQ_MAX = 8192

_aac_IQ_TABLE = [0.0] * _aac__IQ_MAX

for _i in range(_aac__IQ_MAX):
    _aac_IQ_TABLE[_i] = _i ** (4.0 / 3.0)


def _aac_iquant(x):
    """|x|^(4/3) со знаком x. Таблица для малых, формула для больших (escape)."""
    a = -x if x < 0 else x
    v = _aac_IQ_TABLE[a] if a < _aac__IQ_MAX else a ** (4.0 / 3.0)
    return -v if x < 0 else v
