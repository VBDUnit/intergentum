# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.display — преобразование отображения: сценовая яркость → отображаемый цвет
(ШАГ1_ФИЗИКА_МАТЕРИАЛА.md §4).

Кадр рендера хранит СЦЕНОВУЮ линейную яркость (HDR, fp32). Перед выводом — одно преобразование:

    яркость × exposure → тонмап → (при кодировании в 8 бит, как прежде) sRGB

Применяется только к пикселям ПОВЕРХНОСТЕЙ (depth конечен) и сразу после прохода мешей — до точек,
линий, рёбер, FXAA, SSAA. Фон и разметка — отображаемые цвета, а не свет: тонмап их не трогает.
Постпроцесс в HDR (bloom, DOF — шаг 5) встанет ПЕРЕД этим преобразованием.
"""

from ..core.errors import MalformedError

_INF = float("inf")
TONEMAPS = ("neutral", "filmic", "reinhard", "none")

#: своя S-кривая `filmic` (ТЗ_ЧИСТКА Ч2б #4): f(x) = xᵖ/(xᵖ + c) — функция Хилла; p — контраст
#: (носок темнее, плечо мягче), c — из условия «средний серый 0.18 остаётся 0.18»
FILMIC_CONTRAST = 1.35
FILMIC_GREY = 0.18
_FILMIC_C = FILMIC_GREY ** FILMIC_CONTRAST * (1.0 / FILMIC_GREY - 1.0)


#: веса яркости Rec.709 — ОДНО определение (горячие циклы берут их локальными именами)
REC709 = (0.2126, 0.7152, 0.0722)


def luminance(r, g, b):
    """Яркость линейного RGB по весам Rec.709 — для тонмапа, ч/б-выхода (`luma`) и
    постпроцессоров."""
    return REC709[0] * r + REC709[1] * g + REC709[2] * b


def _neutral(r, g, b):
    """Khronos PBR Neutral: тёмное почти не трогает, яркое сжимает без смены оттенка."""
    x = min(r, g, b)
    off = x - 6.25 * x * x if x < 0.08 else 0.04
    r -= off; g -= off; b -= off
    peak = max(r, g, b)
    start = 0.8 - 0.04
    if peak < start:
        return r, g, b
    if peak == _INF:                               # предел кривой при бесконечной яркости
        return 1.0, 1.0, 1.0
    d = 1.0 - start
    new_peak = 1.0 - d * d / (peak + d - start)
    k = new_peak / peak
    r *= k; g *= k; b *= k
    gm = 1.0 - 1.0 / (0.15 * (peak - new_peak) + 1.0)
    return (r + (new_peak - r) * gm, g + (new_peak - g) * gm, b + (new_peak - b) * gm)


def _filmic1(x):
    """Своя S-кривая, покомпонентно (яркое уходит в белое — сведение к белому, как у плёнки)."""
    if x <= 0.0:
        return 0.0
    if x == _INF:
        return 1.0
    xp = x ** FILMIC_CONTRAST
    return xp / (xp + _FILMIC_C)


def _reinhard(r, g, b):
    """Рейнхард по яркости: L/(1+L), оттенок сохраняется."""
    lum = luminance(r, g, b)
    if lum <= 0.0:
        return r, g, b
    if lum == _INF:
        return 1.0, 1.0, 1.0
    k = 1.0 / (1.0 + lum)
    return r * k, g * k, b * k


def tonemap(rgb, mode="neutral"):
    """Тонмап одного цвета (линейный → линейный отображаемый). mode: neutral|filmic|reinhard|none."""
    r, g, b = (float(c) for c in rgb[:3])
    if mode == "neutral":
        return _neutral(r, g, b)
    if mode == "filmic":
        return (_filmic1(r), _filmic1(g), _filmic1(b))
    if mode == "reinhard":
        return _reinhard(r, g, b)
    if mode == "none":
        return (r, g, b)
    raise MalformedError("tonemap: %s" % "|".join(TONEMAPS))


def resolve_exposure(exposure=None, ev100=None):
    """
    Линейный множитель экспозиции. ev100 (если задан) — по Лагарду: 1/(1.2·2^EV100).
    Экспозиция — неотрицательное число; бесконечность — честный предел (кадр уходит в белое).
    Оба None — 1.0 (физическую экспозицию камеры рендер подставляет в ev100 ДО: АРХ_СВЕТ_КАМЕРЫ §4).
    """
    if ev100 is not None:
        try:
            ev = float(ev100)
        except (TypeError, ValueError, OverflowError):
            raise MalformedError("ev100: a number")
        if ev != ev:
            raise MalformedError("ev100: NaN")
        try:
            return 2.0 ** (-ev) / 1.2
        except OverflowError:
            return _INF
    if exposure is None:
        return 1.0
    try:
        e = float(exposure)
    except (TypeError, ValueError, OverflowError):
        raise MalformedError("exposure: a non-negative number")
    if e != e or e < 0.0:
        raise MalformedError("exposure: a non-negative number")
    return e


def check_tonemap(mode):
    """Проверить имя тонмапа ДО работы рендера (битый вход падает сразу, не после кадра)."""
    if mode not in TONEMAPS:
        raise MalformedError("tonemap: %s" % "|".join(TONEMAPS))
    return mode


def display_rgb(r, g, b, ex, mode):
    """Одна сценовая яркость → отображаемый линейный цвет: экспозиция, затем тонмап. ОДНО
    определение для кадра (`apply_display_transform`) и элемента `color` на сэмпл (АРХ §10.4а)."""
    r *= ex; g *= ex; b *= ex
    if r != r or g != g or b != b:                 # 0·inf → NaN: экспозиция 0 у бесконечной яркости
        r = 0.0 if r != r else r; g = 0.0 if g != g else g; b = 0.0 if b != b else b
    if mode == "neutral":
        r, g, b = _neutral(r, g, b)
    elif mode == "filmic":
        r, g, b = _filmic1(r), _filmic1(g), _filmic1(b)
    elif mode == "reinhard":
        r, g, b = _reinhard(r, g, b)
    # ЯВНЫЙ зажим снизу (АРХ_СВЕТ_КАМЕРЫ §2): отрицательная яркость сцены — данные, отображение ≥ 0;
    # для неотрицательного входа все тонмапы и так ≥ 0 — прежние кадры не меняются
    # (сравнение «< 0»: −0.0 остаётся −0.0 — байты прежних кадров те же)
    return (0.0 if r < 0.0 else r), (0.0 if g < 0.0 else g), (0.0 if b < 0.0 else b)


def apply_display_transform(fb, exposure=1.0, tonemap="neutral", rect=None, h=None):
    """
    На месте: яркость поверхностей кадра → отображаемый линейный цвет (exposure, тонмап).
    Пиксели без поверхности (depth = inf) — фон, это уже отображаемый цвет: не трогаются.
    Пиксельно-локально (АРХ §21.1 п.7): `rect=(x0, y0, x1, y1)` — только тайл (так рендер делает
    это в воркере сразу после затенения); `h` — существо тайла (по умолчанию — кадра).
    """
    check_tonemap(tonemap)
    ex = float(exposure)
    col = fb.color; dep = fb.depth
    w = fb.width
    x0, y0, x1, y1 = rect if rect is not None else (0, 0, w, fb.height)
    h = fb._h if h is None else h
    h.stress()
    h.stress_amount((x1 - x0) * (y1 - y0) / 2048.0)   # проход по пикселям — как кодирование (§22)
    for y in range(y0, y1):
        row = y * w
        for i in range(row + x0, row + x1):
            if dep[i] == _INF:
                continue
            j = i * 4
            col[j], col[j + 1], col[j + 2] = display_rgb(col[j], col[j + 1], col[j + 2], ex, tonemap)
    return fb
