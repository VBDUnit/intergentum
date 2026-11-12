# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.spline — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.errors import (MalformedError)
from ..core.fmt import (_vec3)
from ..core.limits import (_builder_h, _chk_seg)
from .entity import (SceneObject)


# ─────────────────────────────────────────────────────────────────────────────
# ПРИМИТИВЫ ВЫДАВЛИВАНИЕМ И К ТОЧКЕ (Этап 5).
# Параллелепипед = extrude прямоугольника; усечённая пирамида = extrude с масштабом
# верха; пирамида = to_apex прямоугольника; плоскость — свой (тривиальный) генератор.
# Сектор им не нужен: у прямоугольника нет «угла развёртки» (решение Дмитрия).
# ─────────────────────────────────────────────────────────────────────────────

def _rect_contour(h, w, d, ws, ds, y=0.0):
    """
    Контур прямоугольника w×d в плоскости XZ с разбитыми сторонами.
    Возвращает (точки, флаги гладкости): углы — ИЗЛОМЫ, точки внутри стороны — гладкие
    (сторона плоская, оставляем её одним пробегом, чтобы не жечь биты групп).
    """
    _chk_seg(h, "width_segs", ws, 1)
    _chk_seg(h, "depth_segs", ds, 1)
    hw = w / 2.0; hd = d / 2.0
    pts = []; flags = []

    def side(x0, z0, x1, z1, n):
        for k in range(n):                       # без последней точки (её даст следующая сторона)
            t = k / float(n)
            pts.append((x0 + (x1-x0)*t, y, z0 + (z1-z0)*t))
            flags.append(k > 0)                  # k==0 — угол (излом)

    side(-hw, -hd,  hw, -hd, ws)
    side( hw, -hd,  hw,  hd, ds)
    side( hw,  hd, -hw,  hd, ws)
    side(-hw,  hd, -hw, -hd, ds)
    return pts, flags


# ─────────────────────────────────────────────────────────────────────────────
# СПЛАЙНЫ (TD-4). Четыре типа вершин, как в 3ds Max.
#
# Ради них всё и затевалось: группы сглаживания приходят ИЗ СПЛАЙНА
# (SMOOTHING_micro3d.md §4), а не из эвристики по углу и не из ручной разметки.
#   corner        — излом, ручек нет            → сегменты прямые
#   bezier_corner — излом, ручки НЕЗАВИСИМЫ     → касательные рвутся
#   smooth        — гладко, ручки ВЫЧИСЛЯЮТСЯ   → касательная непрерывна
#   bezier        — гладко, ручки КОЛЛИНЕАРНЫ   → касательная непрерывна
# Сведение к сглаживанию: corner/bezier_corner → излом; smooth/bezier → гладко.
#
# Сегмент между вершинами — прямой, если обе смежные ручки пусты; иначе кубическая
# кривая Безье. Это ровно максовское «Line / Curve» у сегмента.
# ─────────────────────────────────────────────────────────────────────────────

VERTEX_TYPES = ("corner", "bezier_corner", "smooth", "bezier")


class SplineVertex:
    """Вершина сплайна: точка, тип, входящая и исходящая ручки (СМЕЩЕНИЯ от точки)."""
    persist = ("p", "kind", "in_h", "out_h")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("p", "kind", "in_h", "out_h")

    def __init__(self, p, kind="corner", in_h=None, out_h=None):
        if kind not in VERTEX_TYPES:
            raise MalformedError("vertex type ∈ %s" % (list(VERTEX_TYPES),))
        self.p = (float(p[0]), float(p[1]), float(p[2]))
        self.kind = kind
        self.in_h = tuple(map(float, in_h)) if in_h is not None else None
        self.out_h = tuple(map(float, out_h)) if out_h is not None else None
        if kind == "bezier" and self.in_h is not None and self.out_h is not None:
            # bezier: ручки обязаны быть коллинеарны (иначе это bezier_corner)
            i, o = self.in_h, self.out_h
            cx = i[1]*o[2] - i[2]*o[1]; cy = i[2]*o[0] - i[0]*o[2]; cz = i[0]*o[1] - i[1]*o[0]
            li = math.sqrt(i[0]**2 + i[1]**2 + i[2]**2)
            lo = math.sqrt(o[0]**2 + o[1]**2 + o[2]**2)
            if li > 1e-12 and lo > 1e-12:
                if math.sqrt(cx*cx + cy*cy + cz*cz) > 1e-6 * li * lo:
                    raise MalformedError(
                        "bezier: the handles are not collinear (that is bezier_corner)")

    @property
    def smooth(self):
        """Гладкая ли вершина для групп сглаживания (§4)."""
        return self.kind in ("smooth", "bezier")

    def __repr__(self):
        return "SplineVertex(%s, %r)" % (_vec3(self.p), self.kind)


class Spline(SceneObject):
    """
    Один сплайн: вершины + замкнутость + детализация (steps на кривой сегмент).
    Отдаёт `positions`/`edges` — значит рисуется прямо в сцене как ломаная.
    `flatten(h)` → (точки, флаги гладкости) для построителей.
    """
    persist = ("verts", "closed", "steps")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("verts", "closed", "steps")
    type_name = "spline"

    def describe(self):
        return "spline verts=%d%s" % (len(self.verts), " closed" if self.closed else "")

    def __init__(self, verts, closed=False, steps=8):
        super().__init__()
        self.verts = list(verts)
        self.closed = bool(closed)
        self.steps = steps
        if len(self.verts) < 2:
            raise MalformedError("Spline: fewer than 2 vertices")

    # ——— автоматические ручки у smooth-вершин (как в Максе) ————————————————
    def _auto_handles(self):
        n = len(self.verts)
        out = []
        for i, v in enumerate(self.verts):
            ih, oh = v.in_h, v.out_h
            if v.kind == "corner":
                ih = oh = None                       # прямые сегменты
            elif v.kind == "smooth":
                if self.closed:
                    a = self.verts[(i - 1) % n].p; b = self.verts[(i + 1) % n].p
                else:
                    a = self.verts[max(i - 1, 0)].p; b = self.verts[min(i + 1, n - 1)].p
                t = (b[0]-a[0], b[1]-a[1], b[2]-a[2])
                L = math.sqrt(t[0]**2 + t[1]**2 + t[2]**2)
                if L < 1e-12:
                    ih = oh = None
                else:
                    t = (t[0]/L, t[1]/L, t[2]/L)
                    dp = math.dist(v.p, a) / 3.0
                    dn = math.dist(v.p, b) / 3.0
                    ih = (-t[0]*dp, -t[1]*dp, -t[2]*dp)
                    oh = ( t[0]*dn,  t[1]*dn,  t[2]*dn)
            out.append((ih, oh))
        return out

    def flatten(self, h=None):
        """
        → (точки 3D, флаги гладкости). Кривые сегменты дробятся на `steps` частей,
        их внутренние точки гладкие ПО ПОСТРОЕНИЮ; флаг узла — от типа вершины.
        """
        hh = _builder_h(h)
        steps = _chk_seg(hh, "steps", self.steps, 1)
        n = len(self.verts)
        handles = self._auto_handles()
        # Реестр: n = вершин сплайна, steps = детализация. Норма — десятки-сотни вершин,
        # steps единицы-десятки; за ~65536 (16 бит) абсурд. Плата ДО n*steps.
        hh.bits_cost(n, 16); hh.bits_cost(steps, 16)
        hh.stress()                                    # §1 пол + §2 упорство
        hh.stress_amount(n * steps / 32.0)             # §3 величина: вершины × детализация
        segs = n if self.closed else n - 1
        pts = []; flags = []
        for i in range(segs):
            v0 = self.verts[i]; v1 = self.verts[(i + 1) % n]
            oh = handles[i][1]; ih = handles[(i + 1) % n][0]
            pts.append(v0.p); flags.append(v0.smooth)
            if oh is None and ih is None:
                continue                             # прямой сегмент
            c1 = (v0.p[0] + (oh[0] if oh else 0.0),
                  v0.p[1] + (oh[1] if oh else 0.0),
                  v0.p[2] + (oh[2] if oh else 0.0))
            c2 = (v1.p[0] + (ih[0] if ih else 0.0),
                  v1.p[1] + (ih[1] if ih else 0.0),
                  v1.p[2] + (ih[2] if ih else 0.0))
            for k in range(1, steps):
                t = k / float(steps); u = 1.0 - t
                a = u*u*u; b = 3*u*u*t; c = 3*u*t*t; d = t*t*t
                pts.append((a*v0.p[0] + b*c1[0] + c*c2[0] + d*v1.p[0],
                            a*v0.p[1] + b*c1[1] + c*c2[1] + d*v1.p[1],
                            a*v0.p[2] + b*c1[2] + c*c2[2] + d*v1.p[2]))
                flags.append(True)                   # внутри кривой — гладко
        if not self.closed:
            v = self.verts[-1]
            pts.append(v.p); flags.append(v.smooth)
        return pts, flags

    def bounds_local(self, h=None):
        """Габариты ломаной (world_aabb / frame_object читают их напрямую)."""
        pts, _ = self.flatten(_builder_h(h))
        if not pts:
            return None
        lo = [min(p[k] for p in pts) for k in range(3)]
        hi = [max(p[k] for p in pts) for k in range(3)]
        return (lo[0], lo[1], lo[2], hi[0], hi[1], hi[2])

    # ——— рисуется как ломаная ————————————————————————————————————————————
    def provides(self):
        return {"positions", "edges"}

    def provide(self, kinds, h=None):
        hh = _builder_h(h)
        pts, _ = self.flatten(hh)
        out = {}
        if "positions" in kinds:
            arr = hh.alloc_array("f", len(pts) * 3)
            for i, p in enumerate(pts):
                arr[i*3] = p[0]; arr[i*3+1] = p[1]; arr[i*3+2] = p[2]
            out["positions"] = arr
        if "edges" in kinds:
            n = len(pts)
            m = n if self.closed else n - 1
            e = hh.alloc_array("I", m * 2)
            for i in range(m):
                e[i*2] = i; e[i*2+1] = (i + 1) % n
            out["edges"] = e
        return out


class Shape(SceneObject):
    """
    Фигура (3ds Max Editable Spline): НЕСКОЛЬКО сплайнов. Первый — внешний контур,
    остальные — отверстия (как у буквы «О»). Скармливается построителям целиком.
    """
    persist = ("splines",)  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("splines",)
    type_name = "shape"

    def describe(self):
        return "shape splines=%d" % (len(self.splines),)

    def __init__(self, splines):
        super().__init__()
        self.splines = list(splines)
        if not self.splines:
            raise MalformedError("Shape: empty")

    def flatten(self, h=None):
        """→ (внешний контур, флаги, [дырки], [флаги дырок])."""
        hh = _builder_h(h)
        outer, oflags = self.splines[0].flatten(hh)
        holes = []; hflags = []
        for sp in self.splines[1:]:
            p, f = sp.flatten(hh)
            holes.append(p); hflags.append(f)
        return outer, oflags, holes, hflags

    def provides(self):
        return {"positions", "edges"}

    def provide(self, kinds, h=None):
        hh = _builder_h(h)
        pos = []; edg = []
        for sp in self.splines:
            g = sp.provide(["positions", "edges"], hh)
            off = len(pos) // 3
            pos.extend(g["positions"])
            edg.extend(v + off for v in g["edges"])
        out = {}
        if "positions" in kinds:
            a = hh.alloc_array("f", len(pos))
            for i, v in enumerate(pos):
                a[i] = v
            out["positions"] = a
        if "edges" in kinds:
            a = hh.alloc_array("I", len(edg))
            for i, v in enumerate(edg):
                a[i] = v
            out["edges"] = a
        return out

    def bounds_local(self, h=None):
        bs = [sp.bounds_local(h) for sp in self.splines]
        bs = [b for b in bs if b]
        if not bs:
            return None
        return tuple([min(b[k] for b in bs) for k in range(3)]
                     + [max(b[k] for b in bs) for k in range(3, 6)])


def _as_contour(obj, h):
    """Сплайн / фигура / голый список точек → (точки, флаги, дырки, флаги дырок)."""
    if isinstance(obj, Shape):
        return obj.flatten(h)
    if isinstance(obj, Spline):
        p, f = obj.flatten(h)
        return p, f, [], []
    return list(obj), None, [], []
