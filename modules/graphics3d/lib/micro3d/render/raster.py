# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.raster — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.linalg import (_transform4)
from ..materials.material import (DEFAULT_MATERIAL)
from ..mesh.sets import (LineSet)
from .framebuffer import (Framebuffer)
from ..scene.entity import (SceneObject, is_geometry)
from .post import (_depth_range_merge, _depth_range_partial, image_edges_rect)


def _project_world(pv, wx, wy, wz, W, H):
    """Мировая точка → (sx, sy, ndc_z) или None (за камерой)."""
    cx, cy, cz, cw = _transform4(pv, wx, wy, wz, 1.0)
    if cw <= 1e-6:
        return None
    iw = 1.0 / cw
    return ((cx * iw * 0.5 + 0.5) * W, (1.0 - (cy * iw * 0.5 + 0.5)) * H, cz * iw)


def _collect_line_segments(scene, h):
    """
    ИСТОЧНИК отрезков (§10¾): все LineSet сцены → плоский picklable-список мировых
    отрезков. Каждый: (wx0,wy0,wz0, wx1,wy1,wz1, r0,g0,b0, r1,g1,b1, a). Способ
    рисования (Wu/DDA/толстый) отделён — см. _draw_lines_overlay. Позже сюда же
    лягут рёбра мешей и CAD-рёбра (те же кортежи из другого источника).
    """
    segs = []
    for node in scene.iter_nodes():
        geom = node.payload
        # НЕ isinstance(LineSet): начинкой узла может быть что угодно, лишь бы оно
        # отдавало "edges" (сплайн, фигура, CAD-рёбра). Спрашиваем через provide().
        # НО: у меша "edges" тоже есть — его рёбра собирает _collect_mesh_edges,
        # с отбором по признакам. Здесь берём только ЛИНЕЙНЫЕ объекты.
        if not isinstance(geom, SceneObject):
            continue
        pv = geom.provides()
        if "edges" not in pv or "triangles" in pv:
            continue
        if isinstance(geom, LineSet):
            pos = geom.positions; seg = geom.segments; scount = geom.segment_count
            color = geom.channel("color")
        else:
            g = geom.provide(["positions", "edges"], h)
            pos = g["positions"]; seg = g["edges"]; scount = len(seg) // 2
            color = None
        Wm = node.world_matrix().m
        mat = node.material or DEFAULT_MATERIAL
        br, bg, bb, ba = mat.resolve()["base_color"]
        h.stress()
        h.stress_amount(scount / 256.0)
        ii = 0
        for _s in range(scount):
            a = seg[ii]; b = seg[ii + 1]; ii += 2
            ba3 = a * 3; bb3 = b * 3
            ax = Wm[0]*pos[ba3] + Wm[1]*pos[ba3+1] + Wm[2]*pos[ba3+2] + Wm[3]
            ay = Wm[4]*pos[ba3] + Wm[5]*pos[ba3+1] + Wm[6]*pos[ba3+2] + Wm[7]
            az = Wm[8]*pos[ba3] + Wm[9]*pos[ba3+1] + Wm[10]*pos[ba3+2] + Wm[11]
            bx = Wm[0]*pos[bb3] + Wm[1]*pos[bb3+1] + Wm[2]*pos[bb3+2] + Wm[3]
            by = Wm[4]*pos[bb3] + Wm[5]*pos[bb3+1] + Wm[6]*pos[bb3+2] + Wm[7]
            bz = Wm[8]*pos[bb3] + Wm[9]*pos[bb3+1] + Wm[10]*pos[bb3+2] + Wm[11]
            if color is not None:
                r0 = color[ba3]; g0 = color[ba3+1]; b0 = color[ba3+2]
                r1 = color[bb3]; g1 = color[bb3+1]; b1 = color[bb3+2]
            else:
                r0 = br; g0 = bg; b0 = bb; r1 = br; g1 = bg; b1 = bb
            segs.append((ax, ay, az, bx, by, bz, r0, g0, b0, r1, g1, b1, ba))
    return segs


def _bias_cam_params(camera_node):
    """
    Параметры камеры для пиксельного bias (TD-1): (tan_half_fov, ortho_height, view_dir).
    перспектива → tan(fov/2), высота None; ортография → наоборот (`Camera.bias_params`). view_dir — направление
    взгляда (−Z камеры) в мире, нормализованное (нужно орто для сдвига вдоль оси).
    """
    cam = camera_node.payload
    Wm = camera_node.world_matrix()
    ox, oy, oz = Wm.transform_point(0.0, 0.0, 0.0)
    fx, fy, fz = Wm.transform_point(0.0, 0.0, -1.0)
    vdx = fx - ox; vdy = fy - oy; vdz = fz - oz
    n = math.sqrt(vdx*vdx + vdy*vdy + vdz*vdz) or 1.0
    view_dir = (vdx/n, vdy/n, vdz/n)
    tan_half, height = cam.bias_params()            # своё у каждого класса камеры (АРХ_СВЕТ_КАМЕРЫ §4)
    return (tan_half, height, view_dir)


def _bias_point(px, py, pz, persp_f, ortho_delta, cam, view_dir):
    """Сдвиг мировой точки К КАМЕРЕ (TD-1): перспектива — доля `persp_f` вдоль луча к камере,
    орто — `ortho_delta` вдоль −view_dir. Экранные x, y не меняются, глубина — из сдвинутой."""
    if persp_f is not None:
        return (px + (cam[0] - px) * persp_f, py + (cam[1] - py) * persp_f, pz + (cam[2] - pz) * persp_f)
    vdx, vdy, vdz = view_dir
    return (px - vdx * ortho_delta, py - vdy * ortho_delta, pz - vdz * ortho_delta)


def _bias_params(bias_px, H, tan_half_fov, ortho_height, view_dir):
    """(persp_f, ortho_delta) пиксельного сдвига к камере; (None, None) — без сдвига.
    Размер пикселя в мире: перспектива 2·dist·tan(fov/2)/H, орто ortho_height/H."""
    if not bias_px:
        return None, None
    if tan_half_fov is not None:
        return bias_px * 2.0 * tan_half_fov / H, None
    if ortho_height is not None and view_dir is not None:
        return None, bias_px * ortho_height / H
    return None, None


# ─────────────────────────────────────────────────────────────────────────────
# ПРИМИТИВЫ РАСТРА ЛИНИЙ И ТОЧЕК — в ОКНЕ буфера (АРХ §12, §21): окно win = (x0, y0, x1, y1,
# stride) — пиксели [x0, x1)×[y0, y1), индекс (py − y0)·stride + (px − x0). Весь кадр — окно
# (0, 0, W, H, W); тайл сэмплов — своё окно: геометрия линии та же (координаты кадра), пишутся
# только пиксели окна — результат на пиксель не зависит от разбиения на тайлы.
# ─────────────────────────────────────────────────────────────────────────────

def _line_put(col, dep, win, px, py, z, r, g, b, ba, cov, z_test=True):
    """Положить субпиксель линии с покрытием cov (альфа-бленд). z — только в ядре (cov>=0.5).
    z_test=False → рисуем поверх без теста глубины и НЕ пишем depth (wireframe, §10¾)."""
    wx0, wy0, wx1, wy1, stride = win
    if px < wx0 or px >= wx1 or py < wy0 or py >= wy1:
        return
    pix = (py - wy0) * stride + (px - wx0)
    if z_test and z >= dep[pix]:           # перекрыто геометрией
        return
    a = cov * ba
    if a <= 0.0:
        return
    j = pix * 4
    inv = 1.0 - a
    col[j] = col[j] * inv + r * a
    col[j + 1] = col[j + 1] * inv + g * a
    col[j + 2] = col[j + 2] * inv + b * a
    if a > col[j + 3]:
        col[j + 3] = a
    if z_test and cov >= 0.5:              # z пишем только в «ядре» и только если тестим
        dep[pix] = z


def _dda_line(col, dep, win, x0, y0, z0, x1, y1, z1, ca, cb2, ba, h, z_test=True):
    """Целочисленная линия (лесенка, самая быстрая). z_test=False → поверх без теста."""
    wx0, wy0, wx1, wy1, stride = win
    dx = x1 - x0; dy = y1 - y0
    steps = int(max(abs(dx), abs(dy)))
    if steps <= 0:
        steps = 1
    h.stress()
    h.stress_amount(steps / 256.0)
    inv = 1.0 / steps
    for i in range(steps + 1):
        t = i * inv
        px = int(x0 + dx * t); py = int(y0 + dy * t)
        if px < wx0 or px >= wx1 or py < wy0 or py >= wy1:
            continue
        z = z0 + (z1 - z0) * t
        pix = (py - wy0) * stride + (px - wx0)
        if (not z_test) or z < dep[pix]:
            j = pix * 4
            col[j] = ca[0] + (cb2[0] - ca[0]) * t
            col[j + 1] = ca[1] + (cb2[1] - ca[1]) * t
            col[j + 2] = ca[2] + (cb2[2] - ca[2]) * t
            col[j + 3] = ba
            if z_test:
                dep[pix] = z


def _wu_line(col, dep, win, x0, y0, z0, x1, y1, z1, ca, cb2, ba, h, z_test=True):
    """Антиалиасная линия Ву: два пикселя на шаг с интенсивностью по покрытию."""
    steep = abs(y1 - y0) > abs(x1 - x0)
    if steep:
        x0, y0 = y0, x0; x1, y1 = y1, x1
    if x0 > x1:
        x0, x1 = x1, x0; y0, y1 = y1, y0; z0, z1 = z1, z0; ca, cb2 = cb2, ca
    dx = x1 - x0; dy = y1 - y0
    grad = dy / dx if dx != 0.0 else 1.0
    xs = int(math.floor(x0 + 0.5)); xe = int(math.floor(x1 + 0.5))
    steps = xe - xs + 1
    if steps < 1:
        steps = 1
    h.stress()
    h.stress_amount(steps / 256.0)
    car, cag, cab = ca; cbr, cbg, cbb = cb2
    for x in range(xs, xe + 1):
        t = (x - x0) / dx if dx != 0.0 else 0.0
        if t < 0.0: t = 0.0
        elif t > 1.0: t = 1.0
        z = z0 + (z1 - z0) * t
        r = car + (cbr - car) * t; g = cag + (cbg - cag) * t; b = cab + (cbb - cab) * t
        y = y0 + grad * (x - x0)
        yi = int(math.floor(y)); fr = y - yi
        if steep:
            _line_put(col, dep, win, yi, x, z, r, g, b, ba, 1.0 - fr, z_test)
            _line_put(col, dep, win, yi + 1, x, z, r, g, b, ba, fr, z_test)
        else:
            _line_put(col, dep, win, x, yi, z, r, g, b, ba, 1.0 - fr, z_test)
            _line_put(col, dep, win, x, yi + 1, z, r, g, b, ba, fr, z_test)


def _stroke_segment(col, dep, win, x0, y0, z0, x1, y1, z1, ca, cb2, ba, line_width, aa, h,
                    z_test=True):
    """
    Толстая линия ровной ЭКРАННОЙ толщины line_width (px) через расстояние пикселя
    до отрезка (§10¾). aa=True → мягкий край (покрытие по расстоянию, как Wu);
    aa=False → жёсткий порог (для толстого-DDA под SSAA — сведение сэмплов сгладит). z и
    цвет интерполируются вдоль отрезка; концы полукруглые (t зажат в [0,1]).
    """
    wx0, wy0, wx1, wy1, _stride = win
    hw = line_width * 0.5
    pad = hw + 1.0
    minx = int(math.floor(min(x0, x1) - pad)); maxx = int(math.ceil(max(x0, x1) + pad))
    miny = int(math.floor(min(y0, y1) - pad)); maxy = int(math.ceil(max(y0, y1) + pad))
    if minx < wx0: minx = wx0
    if miny < wy0: miny = wy0
    if maxx > wx1 - 1: maxx = wx1 - 1
    if maxy > wy1 - 1: maxy = wy1 - 1
    if minx > maxx or miny > maxy:
        return
    dx = x1 - x0; dy = y1 - y0
    ln2 = dx * dx + dy * dy
    if ln2 < 1e-12:
        ln2 = 1e-12
    h.stress()
    h.stress_amount((maxx - minx + 1) * (maxy - miny + 1) / 256.0)
    car, cag, cab = ca; cbr, cbg, cbb = cb2
    for py in range(miny, maxy + 1):
        pyc = py + 0.5
        for px in range(minx, maxx + 1):
            pxc = px + 0.5
            t = ((pxc - x0) * dx + (pyc - y0) * dy) / ln2
            if t < 0.0: t = 0.0
            elif t > 1.0: t = 1.0
            ddx = pxc - (x0 + t * dx); ddy = pyc - (y0 + t * dy)
            dist = math.sqrt(ddx * ddx + ddy * ddy)
            if aa:
                cov = hw + 0.5 - dist            # мягкий край в 1px
                if cov <= 0.0:
                    continue
                if cov > 1.0:
                    cov = 1.0
            else:
                if dist > hw:
                    continue
                cov = 1.0
            z = z0 + (z1 - z0) * t
            _line_put(col, dep, win, px, py, z,
                      car + (cbr - car) * t, cag + (cbg - cag) * t, cab + (cbb - cab) * t,
                      ba, cov, z_test)


def _splat_point(col, dep, win, sx, sy, z, cr, cg, cb, ba, size):
    """Точка — квадратик size×size вокруг пикселя (int(sx), int(sy)) с z-тестом, пишет z."""
    wx0, wy0, wx1, wy1, stride = win
    r = size - 1 if size > 1 else 0
    cxp = int(sx); cyp = int(sy)
    for oy in range(cyp - r, cyp + r + 1):
        if oy < wy0 or oy >= wy1:
            continue
        rowbase = (oy - wy0) * stride - wx0
        for ox in range(cxp - r, cxp + r + 1):
            if ox < wx0 or ox >= wx1:
                continue
            pix = rowbase + ox
            if z < dep[pix]:
                j = pix * 4
                col[j] = cr; col[j + 1] = cg; col[j + 2] = cb; col[j + 3] = ba
                dep[pix] = z


# ─────────────────────────────────────────────────────────────────────────────
# БАЗОВЫЙ КЛАСС РЕНДЕРЕРА + G-BUFFER (PLAN §10⅐, TD-2)
#   Renderer.render(...) → dict каналов (color/depth/normal/mask, расширяемо).
#   Ленивость: channels=None → только "color"; указал → рендерер обязан вернуть.
#   Каждый канал — живая память под лог-резерв §4.0½ (открытый процесс это учитывает).
# ─────────────────────────────────────────────────────────────────────────────

_GBUFFER_CHANNELS = ("color", "depth", "normal", "mask")


def _apply_image_edges(fb, h, mode="depth", edge_color=(0.0, 0.0, 0.0),
                       depth_rel=0.02, normal_cos=0.6):
    """
    IMAGE-SPACE рёбра (§10¾-bis, ось 2): рисует контур ПОСТПРОЦЕССОМ по G-buffer прямо
    на color. Разрыв = ребро:
      • depth-разрыв (сосед — фон inf ИЛИ |Δndc_z| велик) → силуэт/контур/перекрытие;
      • normal-разрыв (dot нормалей < normal_cos) → crease-складка (только mode с 'normal').
    mode: 'depth' (=B, Sobel-подобно по глубине) | 'depth+normal' (=C, +нормали).
    Порог depth_rel — доля от глубинного диапазона кадра (масштаб-независим).
    """
    W = fb.width; H = fb.height
    nrm = fb.normal if "normal" in mode else None
    rng = _depth_range_merge([_depth_range_partial(fb.depth, (0, 0, W, H), W)])
    mask = h.alloc_array("f", W * H, 0.0)
    image_edges_rect(fb.depth, nrm, mask, W, H, (0, 0, W, H), rng, depth_rel, normal_cos, h)
    col = fb.color
    er, eg, eb = edge_color
    for i in range(W * H):                     # закраска (после детекта — не влияет на соседей)
        if mask[i] > 0.0:
            j = i * 4
            col[j] = er; col[j+1] = eg; col[j+2] = eb
            if col[j+3] < 1.0:
                col[j+3] = 1.0


def _make_mask(fb):
    """Канал покрытия (alpha) как array('f') W·H: 1=объект, 0=фон."""
    n = fb.width * fb.height
    m = _array.array("f", bytes(4 * n))
    col = fb.color
    for i in range(n):
        m[i] = col[i * 4 + 3]
    return m
