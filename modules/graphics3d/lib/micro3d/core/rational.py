# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""core.rational — модуль пакета micro3d (см. ARCHITECTURE.md)."""
import math
import array as _array
import contextlib as _contextlib
import warnings as _warnings
import abc as _abc
import enum as _enum
from fractions import Fraction as _Fraction
import zlib as _zlib
import struct as _struct
import base64 as _b64
import lzma as _lzma




# ─────────────────────────────────────────────────────────────────────────────
# ТОЧНАЯ РАЦИОНАЛЬНАЯ АРИФМЕТИКА булеана (CAD_ЭПИК §8, C-1.1).
#
# Булеан на плоскостях считается ТОЧНО через Fraction (пара int) — «Shewchuk на халяву»
# (Python int неограниченной длины). Предикаты = ЗНАКИ определителей, без float-дрейфа →
# нет «всратой сетки» по построению. На плоскостях корней НЕТ (линейные системы →
# рациональные решения), потому весь plane-based булеан — целиком в Fraction.
#
# Вход float «примерный» → limit_denominator держит дроби компактными (микронная точность,
# но числа не пухнут двоичным мусором float). Вегетативка: bits_cost перед арифметикой (§14).
# ─────────────────────────────────────────────────────────────────────────────

_RAT_DEN = 10 ** 9          # предел знаменателя при конверсии float→Fraction (микронная сетка)


def _to_rat(x):
    """float/int → Fraction, компактно (limit_denominator: не тащим двоичный мусор float).
    Вход «примерный» (LLM/меш), точность ~1e-9 достаточна; числа остаются короткими."""
    if isinstance(x, _Fraction):
        return x
    return _Fraction(x).limit_denominator(_RAT_DEN)


def _to_rat32(x):
    """Координата из массива float32 (позиции мешей) → короткая дробь: кратчайшая десятичная запись
    числа в точности float32 (7 значащих цифр). 0.05f → 1/20, а не 13421773/268435456: без этого
    сдвинутый узел (поза) приносил в точный булеан 29-битные дроби, и разрядность взрывалась
    (ТЗ_MVP М4, дверь `Scene.boolean`)."""
    if isinstance(x, _Fraction):
        return x
    if isinstance(x, int):
        return _Fraction(x)
    return _Fraction(format(float(x), ".7g"))


def _rat_bits(h, *fracs, k=40):
    """Вегетативный гейт (§14) по разрядности числителей/знаменателей ПЕРЕД арифметикой.
    Батчами (§22): одна проверка на группу коэффициентов, не на каждое умножение.
    Заряжаем серотонин по ЧИСЛУ БИТ худшего операнда (bits_cost ждёт число, чью разрядность
    мерит → передаём 2^worst как «число такой ширины»; k — норма места: до k бит даром, шире
    кусает; по умолчанию 40, точный булеан выводит свою из ширины входа — `boolean_exact._norm_bits`)."""
    if h is None:
        return
    worst = 0
    for fr in fracs:
        n = fr.numerator.bit_length()
        dd = fr.denominator.bit_length()
        if n > worst:
            worst = n
        if dd > worst:
            worst = dd
    h.bits_cost((1 << worst), k)           # число шириной worst бит → плата за превышение нормы k
