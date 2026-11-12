# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.primitives.basic — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ...core.errors import (MalformedError)
from ...core.limits import (_chk_seg)
from ...geom.surface import (PlaneSurface)
from ...mesh.builders import (extrude, face_key_table, sweep, to_apex)
from ...mesh.geometry import (PolyMesh)
from .base import (GeneratedObject)
from ..spline import (_rect_contour)


class TorusKnot(GeneratedObject):
    """
    Узел тора (3ds Max TorusKnot): кривая (p, q) на торе, вдоль неё протянут круг.
    Обматывает тор p раз по большому кругу и q раз по малому. При взаимно простых
    (p, q) это настоящий узел; при p=1 или q=1 — незаузленная окружность.
    Топологически поверхность — ТОР, поэтому эйлерова характеристика 0 (это и проверяем).
    Всё гладко → одна группа сглаживания.
    """
    dimensions = ("radius", "tube_radius")  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = True  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2)
    persist = ("radius", "tube_radius", "p", "q", "segments", "sides")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("radius", "tube_radius", "p", "q", "segments", "sides")
    type_name = "torus_knot"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)

    def __init__(self, radius=1.0, tube_radius=0.15, p=2, q=3, segments=120, sides=12):
        super().__init__()
        self.radius = float(radius); self.tube_radius = float(tube_radius)
        self.p = p; self.q = q
        self.segments = segments; self.sides = sides

    def _curve(self, h):
        S = _chk_seg(h, "segments", self.segments, 8)
        p = self.p; q = self.q
        if not isinstance(p, int) or not isinstance(q, int) or p < 1 or q < 1:
            raise MalformedError("TorusKnot: p, q — integers >= 1")
        h.bits_cost(p, 30); h.bits_cost(q, 30)
        R = self.radius / 3.0                    # нормировка: max|r| = 3 → radius
        pts = []
        for i in range(S):
            t = 2.0 * math.pi * i / S
            r = 2.0 + math.cos(q * t)
            pts.append((R * r * math.cos(p * t),
                        R * math.sin(q * t),
                        R * r * math.sin(p * t)))
        return pts

    def _build(self, h):
        sides = _chk_seg(h, "sides", self.sides, 3)
        path = self._curve(h)
        sec = [(self.tube_radius * math.cos(2*math.pi*k/sides),
                self.tube_radius * math.sin(2*math.pi*k/sides)) for k in range(sides)]
        return sweep(path, sec, path_closed=True, section_smooth=[True] * sides,
                          cap=False, normal_mode="outward", h=h)


class Box(GeneratedObject):
    """
    Параллелепипед → PolyMesh (Editable Poly) ПО УМОЛЧАНИЮ. 6 сторон, каждая — сетка
    КВАДОВ по сегментам (ws×hs×ds). Вершины дедуплицируются по позиции (швы сшиты).
    Каждая сторона плоская → своя группа сглаживания (6 групп, гранёно как в Максе).

    repr=Representation.MESH → треугольный Mesh (база конвертирует). POLY (дефолт) → PolyMesh.
    """
    dimensions = ("width", "height", "depth")  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = True  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2)
    persist = ("width", "height", "depth", "width_segs", "height_segs", "depth_segs")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("width", "height", "depth", "width_segs", "height_segs", "depth_segs")
    type_name = "box"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)

    def __init__(self, width=1.0, height=1.0, depth=1.0,
                 width_segs=1, height_segs=1, depth_segs=1, representation=None):
        super().__init__()
        self.width = float(width); self.height = float(height); self.depth = float(depth)
        self.width_segs = width_segs; self.height_segs = height_segs
        self.depth_segs = depth_segs
        if representation is not None:
            object.__setattr__(self, "representation", representation)

    def _build(self, h):
        return self._build_poly(h)                     # база приведёт к representation

    def is_quadric_body(self):
        return True                                    # куб = 6 плоскостей (точные квадрики)

    def _canon_quadrics(self, h=None):
        """Box → 6 плоскостей (§11). Точные PlaneSurface, нормали наружу (±X/±Y/±Z)."""
        hw = self.width / 2.0; hh_ = self.height / 2.0; hd = self.depth / 2.0
        return [
            PlaneSurface(origin=(hw, 0, 0), normal=(1, 0, 0)),
            PlaneSurface(origin=(-hw, 0, 0), normal=(-1, 0, 0)),
            PlaneSurface(origin=(0, hh_, 0), normal=(0, 1, 0)),
            PlaneSurface(origin=(0, -hh_, 0), normal=(0, -1, 0)),
            PlaneSurface(origin=(0, 0, hd), normal=(0, 0, 1)),
            PlaneSurface(origin=(0, 0, -hd), normal=(0, 0, -1)),
        ]

    def _build_poly(self, h):
        """
        Параллелепипед как PolyMesh: 6 сторон, каждая — сетка КВАДОВ по сегментам.
        Вформы дедуплицируются по 3D-позиции (швы граней сшиваются общими вершинами).
        Каждая СТОРОНА плоская → своя группа сглаживания (6 групп, гранёно как в Максе).
        """
        ws = _chk_seg(h, "width_segs", self.width_segs, 1)
        hs = _chk_seg(h, "height_segs", self.height_segs, 1)
        ds = _chk_seg(h, "depth_segs", self.depth_segs, 1)
        wx = self.width / 2.0; hy = self.height / 2.0; dz = self.depth / 2.0
        h.bits_cost((ws+1)*(hs+1)*(ds+1), 30)
        h.stress()
        h.stress_amount((ws*hs + ws*ds + ds*hs) / 32.0)

        positions = _array.array("f")
        pos_index = {}                              # (rx,ry,rz) → индекс вершины (дедуп)
        faces = []
        smoothing = []
        keys = []                                   # структурный ключ грани (АРХ §23.2): сторона, клетка
        uvs = _array.array("f")                     # развёртка углами: сторона — свой [0,1]² (§22.7а)

        def vidx(x, y, z):
            key = (round(x, 6), round(y, 6), round(z, 6))
            i = pos_index.get(key)
            if i is None:
                i = len(positions) // 3
                positions.append(x); positions.append(y); positions.append(z)
                pos_index[key] = i
            return i

        def grid_side(corner, du, dv, nu, nv, group):
            """Сетка квадов стороны: corner + i·du + j·dv, i∈[0,nu], j∈[0,nv].
            du×dv направлена наружу (нормаль = du×dv). Квады намотаны CCW снаружи."""
            for j in range(nv):
                for i in range(nu):
                    x0, y0, z0 = corner
                    def P(ii, jj):
                        return (x0 + du[0]*ii + dv[0]*jj,
                                y0 + du[1]*ii + dv[1]*jj,
                                z0 + du[2]*ii + dv[2]*jj)
                    a = vidx(*P(i, j)); b = vidx(*P(i+1, j))
                    c = vidx(*P(i+1, j+1)); d = vidx(*P(i, j+1))
                    faces.append([a, b, c, d])
                    smoothing.append(group)
                    keys.append(("side", group, i, j))
                    # du×dv смотрит наружу → (u вдоль du, v вдоль dv) не зеркалит снаружи
                    uvs.extend((i / nu, j / nv, (i + 1) / nu, j / nv,
                                (i + 1) / nu, (j + 1) / nv, i / nu, (j + 1) / nv))

        sx = self.width / ws; sy = self.height / hs; sz = self.depth / ds
        # z=- (нормаль -Z): обход так, чтобы du×dv = -Z. du=+Y, dv=+X → Y×X=-Z
        grid_side((-wx, -hy, -dz), (0, sy, 0), (sx, 0, 0), hs, ws, 1)
        # z=+ (нормаль +Z): du=+X, dv=+Y → X×Y=+Z
        grid_side((-wx, -hy,  dz), (sx, 0, 0), (0, sy, 0), ws, hs, 2)
        # y=- (нормаль -Y): du=+X, dv=+Z → X×Z=-Y
        grid_side((-wx, -hy, -dz), (sx, 0, 0), (0, 0, sz), ws, ds, 4)
        # y=+ (нормаль +Y): du=+Z, dv=+X → Z×X=+Y
        grid_side((-wx,  hy, -dz), (0, 0, sz), (sx, 0, 0), ds, ws, 8)
        # x=- (нормаль -X): du=+Z, dv=+Y → Z×Y=-X
        grid_side((-wx, -hy, -dz), (0, 0, sz), (0, sy, 0), ds, hs, 16)
        # x=+ (нормаль +X): du=+Y, dv=+Z → Y×Z=+X
        grid_side(( wx, -hy, -dz), (0, sy, 0), (0, 0, sz), hs, ds, 32)

        return PolyMesh.from_faces(h, positions, len(positions) // 3, faces,
                                   smoothing=smoothing, corners={"uv": (2, uvs)},
                                   face_table=face_key_table(keys))


class Pyramid(GeneratedObject):
    """
    Пирамида: «запирамидить» прямоугольник (to_apex).
    top_scale > 0 → УСЕЧЁННАЯ пирамида, и тогда это extrude с масштабом верха
    (решение: отсечение плоскостью не нужно, два простых кирпича вместо одного сложного).
    """
    dimensions = ("width", "depth", "height")  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = True  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2)
    persist = ("width", "depth", "height", "top_scale", "width_segs", "depth_segs")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("width", "depth", "height", "top_scale", "width_segs", "depth_segs")
    type_name = "pyramid"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)

    def __init__(self, width=1.0, depth=1.0, height=1.0, top_scale=0.0,
                 width_segs=1, depth_segs=1):
        super().__init__()
        self.width = float(width); self.depth = float(depth); self.height = float(height)
        self.top_scale = float(top_scale)
        self.width_segs = width_segs; self.depth_segs = depth_segs

    def _build(self, h):
        pts, flags = _rect_contour(h, self.width, self.depth,
                                   self.width_segs, self.depth_segs, y=-self.height/2)
        if self.top_scale <= 1e-12:
            # острая пирамида: схождение в одну вершину — пока Mesh (to_apex).
            # poly-остриё (apex как ОДНА вершина) — отдельная аккуратная работа.
            return to_apex(pts, apex=(0.0, self.height/2, 0.0), cap=True,
                           contour_smooth=flags, normal_mode="auto", mapping=True, h=h)
        # усечённая пирамида → чистый poly (контур XZ, тянем по +Y, top_scale)
        return extrude(pts, height=self.height, direction=(0.0, 1.0, 0.0),
                            segments=1, top_scale=self.top_scale,
                            cap_bottom=True, cap_top=True, contour_smooth=flags,
                            normal_mode="outward", h=h)


class Plane(GeneratedObject):
    """
    Плоскость: сетка w×d КВАДОВ в плоскости XZ, нормали вверх → PolyMesh. Односторонняя
    (объёма нет), поэтому все квады в одной группе. Выдавливать нечего — строим poly-грани
    напрямую (сетка квадов), Mesh получается триангуляцией.
    """
    dimensions = ("width", "depth")  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = False  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2): открыта по устройству
    persist = ("width", "depth", "width_segs", "depth_segs")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("width", "depth", "width_segs", "depth_segs")
    type_name = "plane"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)

    def __init__(self, width=1.0, depth=1.0, width_segs=1, depth_segs=1):
        super().__init__()
        self.width = float(width); self.depth = float(depth)
        self.width_segs = width_segs; self.depth_segs = depth_segs

    def _build(self, h):
        ws = _chk_seg(h, "width_segs", self.width_segs, 1)
        ds = _chk_seg(h, "depth_segs", self.depth_segs, 1)
        nv = (ws + 1) * (ds + 1); nq = ws * ds
        h.bits_cost(nv, 30); h.bits_cost(nq, 30)
        h.stress()
        h.stress_amount((nv + nq) / 64.0)
        pos = _array.array("f", [0.0] * (nv * 3))
        hw = self.width / 2.0; hd = self.depth / 2.0
        for j in range(ds + 1):
            for i in range(ws + 1):
                b = (j * (ws + 1) + i) * 3
                pos[b] = -hw + self.width * i / ws
                pos[b + 1] = 0.0
                pos[b + 2] = -hd + self.depth * j / ds
        faces = []
        smoothing = []
        keys = []
        uvs = _array.array("f")                    # развёртка углами (§22.7а): u = x, v = −z,
        for j in range(ds):                        # [0,1]² по плоскости; сверху не зеркалит
            for i in range(ws):
                a = j * (ws + 1) + i; bb = a + 1
                c = a + (ws + 1); dd = c + 1
                # квад намотан так, чтобы нормаль смотрела ВВЕРХ (+Y): a,c,dd,bb
                faces.append([a, c, dd, bb])
                keys.append(("cell", i, j))        # структурный ключ (АРХ §23.2)
                smoothing.append(1)                # плоскость — одна группа
                u0 = i / ws; u1 = (i + 1) / ws; v0 = 1.0 - j / ds; v1 = 1.0 - (j + 1) / ds
                uvs.extend((u0, v0, u0, v1, u1, v1, u1, v0))
        return PolyMesh.from_faces(h, pos, nv, faces, smoothing=smoothing,
                                   corners={"uv": (2, uvs)}, face_table=face_key_table(keys))
