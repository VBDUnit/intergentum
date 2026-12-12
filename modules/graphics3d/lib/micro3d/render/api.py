# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.api — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from .progress import (RenderProgress, notify)
from .framebuffer import (ascii_of)
from ..core.errors import (MalformedError, UnsupportedError)
from .renderer import (PathtraceRenderer, ProjectionRenderer, RaycastRenderer, RaytraceRenderer)
from .svg import (SVGRenderer)
from .post_output import (to_ascii)


def render_projection(scene, camera_node=None, width=400, height=300, *_a, **_k):
    """Сахар над ProjectionRenderer: кадр сцены → Framebuffer (канал color). Все аргументы
    `Renderer.render` и прохода — keyword: `mode=` (`face_markup()`, `material_markup()`, пресет),
    `samples=`, `workers=`, `post=[…]`, `shadows=`, … Элементы и манифест разметки —
    `ProjectionRenderer().render(…, elements=[…])` / `.manifest`."""
    return ProjectionRenderer().render(scene, camera_node, width, height, *_a,
                                       channels=["color"], **_k)["color"]


def render_ssaa(scene, camera_node=None, width=400, height=300, samples=2,
                renderer="projection", pattern="grid", **kw):
    """
    Суперсэмплинг-антиалиасинг (§10⅘, АРХ §10.4а): `samples`×`samples` сэмплов на пиксель в
    общий аккумулятор (`samples=` рендера) — без супербуфера: элементы сводятся по своим фильтрам
    (цвет — среднее, глубина — минимум, нормаль — ближайший сэмпл, id — top-N). Оверлеи
    рисуются в тех же сэмплах: толщина линий и рёбер задана в пикселях (в сэмплах — ×samples),
    линии жёсткие (dda) — сглаживает сведение сэмплов. Рендерер-агностичен:
    'projection' | 'raycast'. samples — РУЧКА КАЧЕСТВА (§4.0), не защита.
    """
    if samples < 1:
        raise MalformedError("samples >= 1")
    if pattern != "grid":
        raise UnsupportedError("pattern: only 'grid' for now (Hammersley/star — next)")
    if renderer == "projection":
        _render = render_projection
    elif renderer == "raycast":
        _render = render_raycast
    else:
        raise UnsupportedError("renderer: 'projection' | 'raycast'")
    if samples == 1:
        return _render(scene, camera_node=camera_node, width=width, height=height, **kw)
    kw = dict(kw)
    kw["line_mode"] = "dda"
    return _render(scene, camera_node=camera_node, width=width, height=height, samples=samples,
                   **kw)


def render_ascii(scene, camera_node=None, cols=90, rows=40, char_aspect=2.0,
                 ambient=0.10, background=(0.0, 0.0, 0.0, 0.0),
                 ramp=" .:-=+*#%@", invert=False, shading=None, luma=None, renderer=None,
                 mode="brightness", on_progress=None, progress_every=None, **kw):
    """
    Полноценный текстовый рендер: сцена → ASCII-арт (str) с указываемым
    разрешением. Кодирование фреймбуфера, работает с любым рендерером.
    Простой путь по умолчанию использует **gouraud** и luma. Явный рендерер
    берёт свои умолчания. Переданные shading и luma применяются на обоих путях.
    `renderer=` (АРХ_ПОСТПРОЦЕСС §3.2) — любой рендерер: кадр cols·4 × rows·4·char_aspect, текст —
    режимами microimg (`mode=`: brightness | block | block5 | block3) поверх наложения на белое.
    `on_progress(доля, ход)` (ТЗ_ПРОГРЕСС) — ход по тайлам кадра; `ход.frame()` — ПРОМЕЖУТОЧНЫЙ ТЕКСТ
    (строки готовых рядов тайлов на месте, прочие — пробелы; та же функция, что у итога);
    `progress_every=` — раз в N тайлов или в долю кадра. По умолчанию выключено.
    """
    if cols <= 0 or rows <= 0:
        raise MalformedError("cols and rows must be > 0")
    if renderer is not None:
        W = int(cols) * 4; H = int(round(rows * 4 * char_aspect))
        text = lambda res: to_ascii(res, cols=cols, mode=mode, aspect=True, ramp=ramp, invert=invert)  # noqa: E731
        if shading is not None:
            kw["shading"] = shading
        if luma is not None:
            kw["luma"] = luma
        if on_progress is not None:
            kw.update(on_progress=_text_observer(on_progress, text), progress_every=progress_every)
        res = renderer.render(scene, camera_node, W, H, elements=["color"], background=background,
                              ambient=ambient, **kw)
        return text(res)
    aspect = cols / (rows * float(char_aspect))
    kw.setdefault("aspect", aspect)
    if on_progress is not None:
        kw.update(on_progress=_text_observer(
            on_progress, lambda res: ascii_of(res["color"].data, res["depth"].data, int(cols), int(rows),
                                              ramp, invert, scene.h)), progress_every=progress_every)
    fb = render_projection(scene, camera_node=camera_node, width=cols, height=rows,
                           background=background, ambient=ambient,
                           shading="gouraud" if shading is None else shading,
                           luma=True if luma is None else luma, **kw)
    return fb.to_ascii(ramp, invert=invert)


def _text_observer(on_progress, text):
    """Наблюдатель хода текстового рендера: тот же ход, `frame()` — текст промежуточного кадра."""
    def observe(fraction, p):
        notify(on_progress, RenderProgress(p.done, p.total, p.unit, lambda: text(p.frame()), p.pass_index,
                                           p.tiles, p.new_tiles, p.active, tile_size=p.tile_size))
    return observe


def render_raycast(scene, camera_node=None, width=400, height=300, *_a, **_k):
    """Сахар над RaycastRenderer: кадр сцены → Framebuffer (канал color). Все аргументы
    `Renderer.render` и прохода — keyword (`mode=`, `samples=`, `workers=`, `post=[…]`, …); элементы и
    манифест — `RaycastRenderer().render(…, elements=[…])`."""
    return RaycastRenderer().render(scene, camera_node, width, height, *_a,
                                    channels=["color"], **_k)["color"]


def render_pathtrace(scene, camera_node=None, width=400, height=300, max_depth=8, rr_depth=3, clamp=None,
                     strategy="mis", **kw):
    """Сахар над PathtraceRenderer (АРХ_РЕНДЕРЕРЫ §2): возвращает Framebuffer (канал color).
    `samples` — сэмплов на ось пикселя (по умолчанию 4: 16 путей). Доп. аргументы — keyword."""
    return PathtraceRenderer(max_depth, rr_depth, clamp, strategy).render(scene, camera_node, width, height,
                                                                          channels=["color"], **kw)["color"]


def render_raytrace(scene, camera_node=None, width=400, height=300, max_depth=8, **kw):
    """Сахар над RaytraceRenderer (Уиттед, АРХ_РЕНДЕРЕРЫ §2.2): возвращает Framebuffer (канал color)."""
    return RaytraceRenderer(max_depth).render(scene, camera_node, width, height, channels=["color"], **kw)["color"]


def render_svg(scene, camera_node=None, width=800, height=600, **kw):
    """Сахар над SVGRenderer: сцена → строка <svg> с векторными линиями (§10¾-bis)."""
    return SVGRenderer().render_svg(scene, camera_node, width, height, **kw)
