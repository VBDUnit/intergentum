# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""core.colorspace — передаточные функции sRGB (IEC 61966-2-1), таблицы перевода и цветовая
температура (`planck_xy`, `kelvin_rgb` — АРХ_ПОСТПРОЦЕСС §7).

ОДНО определение на либу (DRY): палитра разметки, запись PNG кадра, декодеры картинок и выборка
текстур берут перевод отсюда. Таблицы — неизменяемые кортежи уровня модуля (константы, правило 9:
не мутируемые глобалы).
"""
import math

from .errors import MalformedError


def srgb_to_linear(c):
    """Закодированное sRGB-значение [0, 1] → линейное [0, 1]."""
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def linear_to_srgb(c):
    """Линейное [0, 1] → закодированное sRGB [0, 1] (вне [0, 1] — зажим)."""
    if c <= 0.0:
        return 0.0
    if c >= 1.0:
        return 1.0
    if c <= 0.0031308:
        return 12.92 * c
    return 1.055 * (c ** (1.0 / 2.4)) - 0.055


def unit_to_byte(x):
    """Доля [0, 1] → байт 0..255 (округление к ближайшему). NaN → 0, +∞ → 255, −∞ → 0 — одно правило
    перевода плавающего в байт (письмо канона К1: NaN во float-сырье законен — «нет данных»)."""
    if x > 0.0:
        return 255 if x >= 1.0 else int(x * 255.0 + 0.5)
    return 0                                       # ≤ 0 и NaN (сравнение с NaN ложно)


def linear_to_srgb8(c):
    """Линейное значение → байт sRGB (округление к ближайшему). NaN → 0, +∞ → 255, −∞ → 0."""
    if not c > 0.0:                                # ≤ 0 и NaN
        return 0
    if c >= 1.0:
        return 255
    v = int(linear_to_srgb(c) * 255.0 + 0.5)
    return 0 if v < 0 else (255 if v > 255 else v)


#: байт sRGB → линейное значение (выборка 8-битных цветных текстур — одно чтение таблицы)
SRGB8_TO_LINEAR = tuple(srgb_to_linear(i / 255.0) for i in range(256))

#: байт данных (не цвет) → [0, 1]
UNORM8 = tuple(i / 255.0 for i in range(256))


# ─────────────────────────────────────────────────────────────────────────────
# ЦВЕТОВАЯ ТЕМПЕРАТУРА (АРХ_ПОСТПРОЦЕСС §7)
# ─────────────────────────────────────────────────────────────────────────────

#: XYZ → линейный Rec.709/sRGB (IEC 61966-2-1, белая точка D65)
XYZ_TO_REC709 = ((3.2404542, -1.5371385, -0.4985314),
                 (-0.9692660, 1.8760108, 0.0415560),
                 (0.0556434, -0.2040259, 1.0572252))

#: белая точка «нейтрали» баланса белого, K
WHITE_KELVIN = 6504.0
KELVIN_RANGE = (1667.0, 25000.0)


def planck_xy(t):
    """xy CIE 1931 планковского локуса при температуре `t` K — кубическая аппроксимация Кима и др.
    (полиномы по 10³/T для x и по x для y; 1667–25000 K, вне — MalformedError)."""
    try:
        t = float(t)
    except (TypeError, ValueError):
        raise MalformedError("color temperature: a number, K")
    if not (KELVIN_RANGE[0] <= t <= KELVIN_RANGE[1]):
        raise MalformedError("color temperature %r K outside %g–%g K" % (t, KELVIN_RANGE[0], KELVIN_RANGE[1]))
    k = 1e3 / t
    if t <= 4000.0:
        x = -0.2661239 * k ** 3 - 0.2343589 * k * k + 0.8776956 * k + 0.179910
    else:
        x = -3.0258469 * k ** 3 + 2.1070379 * k * k + 0.2226347 * k + 0.240390
    if t <= 2222.0:
        y = -1.1063814 * x ** 3 - 1.34811020 * x * x + 2.18555832 * x - 0.20219683
    elif t <= 4000.0:
        y = -0.9549476 * x ** 3 - 1.37418593 * x * x + 2.09137015 * x - 0.16748867
    else:
        y = 3.0817580 * x ** 3 - 5.87338670 * x * x + 3.75112997 * x - 0.37001483
    return x, y


def _uv(x, y):
    d = -2.0 * x + 12.0 * y + 3.0
    return 4.0 * x / d, 6.0 * y / d


def _xy(u, v):
    d = 2.0 * u - 8.0 * v + 4.0
    return 3.0 * u / d, 2.0 * v / d


def _rgb_of_xy(x, y):
    X = x / y; Z = (1.0 - x - y) / y
    M = XYZ_TO_REC709
    return tuple(M[i][0] * X + M[i][1] + M[i][2] * Z for i in range(3))


def _source_rgb(t, tint):
    x, y = planck_xy(t)
    if tint:
        # tint — Duv: сдвиг по нормали к локусу в uv CIE 1960 (+ — выше локуса, к зелёному)
        u, v = _uv(x, y)
        t1 = max(KELVIN_RANGE[0], t * 0.999); t2 = min(KELVIN_RANGE[1], t * 1.001)
        ua, va = _uv(*planck_xy(t1)); ub, vb = _uv(*planck_xy(t2))
        du = ub - ua; dv = vb - va
        n = math.hypot(du, dv)
        nu, nv = dv / n, -du / n
        if nv < 0.0:
            nu, nv = -nu, -nv
        x, y = _xy(u + tint * nu, v + tint * nv)
    return _rgb_of_xy(x, y)


def kelvin_rgb(t, tint=0.0):
    """Линейный Rec.709 цвет источника цветовой температуры `t` K ОТНОСИТЕЛЬНО белого 6504 K
    (`kelvin_rgb(6504)` — ровно (1, 1, 1)); `tint` — Duv (+ — к зелёному, − — к пурпуру). Цвет
    ламп и множители баланса белого (АРХ_ПОСТПРОЦЕСС §7)."""
    try:
        tint = float(tint)
    except (TypeError, ValueError):
        raise MalformedError("tint: a number (Duv)")
    if not (abs(tint) <= 0.05):
        raise MalformedError("tint: |Duv| ≤ 0.05")
    c = _source_rgb(t, tint)
    w = _source_rgb(WHITE_KELVIN, 0.0)
    return (c[0] / w[0], c[1] / w[1], c[2] / w[2])
