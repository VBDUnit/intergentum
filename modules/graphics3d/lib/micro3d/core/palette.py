# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""core.palette — цвет идентичности и его имя (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §14.2, §14.5).

ОДНА функция «id → цвет» для всей библиотеки: картинка разметки граней (рендер) и текст
CAD-операции (`face_manifest`) называют грань одним цветом. Модуль — в ядре, ниже CAD и рендера.

Цвет строится в OKLab/OKLCh — перцептивно равномерном пространстве (открытая математика:
линейный sRGB ↔ LMS-конусы ↔ OKLab, кубический корень); реализация своя. Оттенок — из бит id с
шагом золотого сечения по кругу (соседние id расходятся по кругу), светлота — одна из трёх
ступеней по другим битам; насыщенность уменьшается, пока цвет не войдёт в охват sRGB.
"""
import math

from .colorspace import SRGB8_TO_LINEAR

_PHI = (math.sqrt(5.0) - 1.0) / 2.0          # доля золотого сечения
_LEVELS = (0.66, 0.76, 0.86)                 # ступени светлоты OKLab
_CHROMA = 0.13


def oklab_to_linear_srgb(L, a, b):
    """OKLab → линейный sRGB (без отсечения охвата)."""
    l_ = L + 0.3963377774 * a + 0.2158037573 * b
    m_ = L - 0.1055613458 * a - 0.0638541728 * b
    s_ = L - 0.0894841775 * a - 1.2914855480 * b
    l = l_ * l_ * l_; m = m_ * m_ * m_; s = s_ * s_ * s_
    return (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
            -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
            -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)


def linear_srgb_to_oklab(r, g, b):
    """Линейный sRGB → OKLab."""
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l_ = math.copysign(abs(l) ** (1.0 / 3.0), l)
    m_ = math.copysign(abs(m) ** (1.0 / 3.0), m)
    s_ = math.copysign(abs(s) ** (1.0 / 3.0), s)
    return (0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
            1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
            0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_)


def oklch_to_linear_srgb(L, C, h_deg):
    """OKLCh → линейный sRGB В ОХВАТЕ: насыщенность снижается до попадания в [0, 1]."""
    h = math.radians(h_deg)
    ca = math.cos(h); sa = math.sin(h)
    c = C
    for _ in range(40):
        rgb = oklab_to_linear_srgb(L, c * ca, c * sa)
        if all(-1e-9 <= v <= 1.0 + 1e-9 for v in rgb):
            return tuple(min(1.0, max(0.0, v)) for v in rgb)
        c *= 0.85
    return tuple(min(1.0, max(0.0, v)) for v in oklab_to_linear_srgb(L, 0.0, 0.0))


def id_color(debug_id):
    """Цвет идентичности (линейный sRGB) по 64-битному id: стабилен между кадрами, процессами и
    перестроениями. Разные id МОГУТ дать близкие цвета — различимость соседей обеспечивает обводка
    (АРХ §14.2), не палитра."""
    u = int(debug_id) & 0xFFFFFFFFFFFFFFFF
    hue = ((u & 0xFFFFFFFF) * _PHI) % 1.0 * 360.0
    L = _LEVELS[(u >> 32) % len(_LEVELS)]
    return oklch_to_linear_srgb(L, _CHROMA, hue)


#: короткий словарь имён цветов (прототипы — sRGB 8 бит); имя — ближайший прототип в OKLab
_NAMES = (
    ("red", (220, 40, 40)), ("orange", (240, 140, 30)), ("yellow", (235, 215, 40)),
    ("lime", (160, 220, 60)), ("green", (50, 170, 70)), ("teal", (40, 190, 170)),
    ("sky blue", (90, 180, 235)), ("blue", (50, 80, 210)), ("violet", (130, 70, 200)),
    ("magenta", (190, 60, 170)), ("pink", (240, 140, 180)), ("brown", (140, 85, 45)),
    ("lilac", (200, 175, 235)), ("beige", (230, 205, 165)), ("mint", (165, 230, 200)),
    ("salmon", (245, 160, 140)), ("olive", (130, 130, 40)), ("navy", (30, 40, 110)),
    ("white", (245, 245, 245)), ("gray", (140, 140, 140)), ("black", (20, 20, 20)),
)
_PROTO = tuple((name, linear_srgb_to_oklab(*(SRGB8_TO_LINEAR[c] for c in rgb))) for name, rgb in _NAMES)


def color_name(rgb):
    """Ближайшее слово для линейного sRGB-цвета (по расстоянию в OKLab)."""
    lab = linear_srgb_to_oklab(*rgb[:3])
    best = None
    for name, p in _PROTO:
        d = (lab[0] - p[0]) ** 2 + (lab[1] - p[1]) ** 2 + (lab[2] - p[2]) ** 2
        if best is None or d < best[0]:
            best = (d, name)
    return best[1]
