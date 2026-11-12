# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.primitives.revolve — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ...core.errors import (MalformedError, UnsupportedError)
from ...core.limits import (_chk_seg)
from ...geom.surface import (ConeSurface, CylinderSurface, PlaneSurface, SphereSurface)
from ...mesh.builders import (revolve)
from .base import (GeneratedObject)


class _RevolvePrimitive(GeneratedObject):
    """Общая база фигур вращения: ось Y, центр в начале координат.

    Сектор `sector` (градусы, < 360): профиль стоит на +X и поворачивается вокруг +Y — дуга идёт от +X к
    −Z, то есть угол atan2(z, x) от 0 до −sector; середина дуги — на −sector/2, торцы закрыты крышками.
    Поставить середину дуги на +X — поворот узла `Quat.from_axis_angle(Vec3(0, 1, 0), −radians(sector/2))`;
    затем, например, `Quat.from_axis_angle(Vec3(1, 0, 0), pi/2) * …` — дуга в плоскости XY (ручка кружки)."""
    __slots__ = ("segments", "sector")

    def _profile(self, h):
        """→ (точки 3D, флаги гладкости по вершинам, замкнут ли профиль)."""
        raise UnsupportedError("%s gives no profile" % type(self).__name__)

    def _build(self, h):
        _chk_seg(h, "segments", self.segments)
        pts, flags, closed = self._profile(h)
        # PF-6: ВСЕ тела вращения → PolyMesh (revolve), включая секторы < 360.
        return revolve(pts, axis_point=(0.0, 0.0, 0.0), axis_dir=(0.0, 1.0, 0.0),
                            segments=self.segments, sector_deg=float(self.sector),
                            profile_closed=closed, profile_smooth=flags,
                            cap=True, normal_mode="outward", h=h)


class Sphere(_RevolvePrimitive):
    """Сфера: вращение полуокружности. Все вершины гладкие → одна группа."""
    dimensions = ("radius",)  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = True  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2)
    persist = ("radius", "rings", "segments", "sector")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("radius", "rings")
    type_name = "sphere"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)

    def __init__(self, radius=1.0, rings=16, segments=24, sector=360.0):
        super().__init__()
        self.radius = float(radius); self.rings = rings
        self.segments = segments; self.sector = sector

    def _profile(self, h):
        N = _chk_seg(h, "rings", self.rings, 2)
        r = self.radius
        pts = [(math.sin(math.pi * i / N) * r, math.cos(math.pi * i / N) * r, 0.0)
               for i in range(N + 1)]
        return pts, [True] * (N + 1), False      # полюса на оси → схлопнутся

    def is_quadric_body(self):
        return self.sector == 360.0                # полная сфера = квадрика

    def _canon_quadrics(self, h=None):
        """Sphere → одна SphereSurface (§11). Полная сфера."""
        if self.sector != 360.0:
            return None   # сектор → деградация
        return [SphereSurface(center=(0, 0, 0), radius=self.radius)]


class Cylinder(_RevolvePrimitive):
    """Цилиндр: вращение прямоугольника. Изломы на ободах → диск/стенка/диск."""
    dimensions = ("radius", "height")  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = True  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2)
    persist = ("radius", "height", "segments", "height_segs", "sector")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("radius", "height", "height_segs")
    type_name = "cylinder"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)

    def __init__(self, radius=1.0, height=2.0, segments=24, height_segs=1, sector=360.0):
        super().__init__()
        self.radius = float(radius); self.height = float(height)
        self.height_segs = height_segs; self.segments = segments; self.sector = sector

    def _profile(self, h):
        hs = _chk_seg(h, "height_segs", self.height_segs, 1)
        r = self.radius; h = self.height
        pts = [(0.0, -h/2, 0.0)]; flags = [False]           # центр нижнего диска
        for k in range(hs + 1):                              # обод низ → верх
            pts.append((r, -h/2 + h * k / hs, 0.0))
            flags.append(0 < k < hs)                         # обода — изломы, нутро гладко
        pts.append((0.0, h/2, 0.0)); flags.append(False)     # центр верхнего диска
        return pts, flags, True

    def is_quadric_body(self):
        return self.sector == 360.0

    def _canon_quadrics(self, h=None):
        """Cylinder → боковая CylinderSurface (ось Y) + 2 торца PlaneSurface (§11)."""
        if self.sector != 360.0:
            return None
        hh_ = self.height / 2.0
        return [
            CylinderSurface(origin=(0, 0, 0), axis=(0, 1, 0), radius=self.radius),
            PlaneSurface(origin=(0, hh_, 0), normal=(0, 1, 0)),      # верхний торец
            PlaneSurface(origin=(0, -hh_, 0), normal=(0, -1, 0)),    # нижний торец
        ]


class Cone(_RevolvePrimitive):
    """Конус: вращение трапеции. radius2 = 0 → остриё (одна вершина на оси)."""
    dimensions = ("radius1", "radius2", "height")  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = True  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2)
    persist = ("radius1", "radius2", "height", "segments", "sector")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("radius1", "radius2", "height")
    type_name = "cone"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)

    def __init__(self, radius1=1.0, radius2=0.0, height=2.0, segments=24, sector=360.0):
        super().__init__()
        self.radius1 = float(radius1); self.radius2 = float(radius2)
        self.height = float(height); self.segments = segments; self.sector = sector

    def _profile(self, hh):
        r1 = self.radius1; r2 = self.radius2; h = self.height
        if r2 <= 1e-12:                                      # остриё
            pts = [(0.0, -h/2, 0.0), (r1, -h/2, 0.0), (0.0, h/2, 0.0)]
            return pts, [False] * 3, True
        pts = [(0.0, -h/2, 0.0), (r1, -h/2, 0.0), (r2, h/2, 0.0), (0.0, h/2, 0.0)]
        return pts, [False] * 4, True

    def is_quadric_body(self):
        return self.sector == 360.0

    def _canon_quadrics(self, h=None):
        """Cone → боковая ConeSurface (ось Y, r1→r2) + торцы PlaneSurface (§11).
        Полный конус (r2=0): 1 торец (низ) + остриё. Усечённый: 2 торца."""
        if self.sector != 360.0:
            return None
        hh_ = self.height / 2.0
        out = [ConeSurface(origin=(0, -hh_, 0), axis=(0, 1, 0),
                           radius1=self.radius1, radius2=self.radius2, height=self.height),
               PlaneSurface(origin=(0, -hh_, 0), normal=(0, -1, 0))]     # нижний торец
        if self.radius2 > 1e-12:
            out.append(PlaneSurface(origin=(0, hh_, 0), normal=(0, 1, 0)))  # верхний (усечённый)
        return out


class Tube(_RevolvePrimitive):
    """Труба: вращение прямоугольного КОЛЬЦА. Четыре плоскости → четыре группы."""
    dimensions = ("radius1", "radius2", "height")  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = True  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2)
    persist = ("radius1", "radius2", "height", "segments", "sector")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("radius1", "radius2", "height")
    type_name = "tube"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)

    def __init__(self, radius1=1.0, radius2=0.6, height=2.0, segments=24, sector=360.0):
        super().__init__()
        self.radius1 = float(radius1); self.radius2 = float(radius2)
        self.height = float(height); self.segments = segments; self.sector = sector

    def _profile(self, hh):
        ro = max(self.radius1, self.radius2); ri = min(self.radius1, self.radius2)
        if ri <= 1e-12:
            raise MalformedError("Tube: the inner radius must be > 0")
        h = self.height
        pts = [(ri, -h/2, 0.0), (ro, -h/2, 0.0), (ro, h/2, 0.0), (ri, h/2, 0.0)]
        return pts, [False] * 4, True


class Torus(_RevolvePrimitive):
    """Тор: вращение окружности вокруг ВНЕШНЕЙ оси. Всё гладко → одна группа."""
    dimensions = ("radius", "tube_radius")  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = True  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2)
    persist = ("radius", "tube_radius", "segments", "sides", "sector")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("radius", "tube_radius", "sides")
    type_name = "torus"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)

    def __init__(self, radius=1.0, tube_radius=0.3, segments=24, sides=12, sector=360.0):
        super().__init__()
        self.radius = float(radius); self.tube_radius = float(tube_radius)
        self.sides = sides; self.segments = segments; self.sector = sector

    def _profile(self, h):
        S = _chk_seg(h, "sides", self.sides)
        R = self.radius; r = self.tube_radius
        pts = [(R + math.cos(2*math.pi*i/S) * r, math.sin(2*math.pi*i/S) * r, 0.0)
               for i in range(S)]
        return pts, [True] * S, True


class Cistern(_RevolvePrimitive):
    """
    Цистерна (3ds Max Oil Tank): цилиндр с выпуклыми крышками.
    Профиль «дуга-прямая-дуга»; дуги КАСАТЕЛЬНЫ стенке на ободе → стык гладкий,
    вся поверхность в одной группе.
    """
    dimensions = ("radius", "height", "cap_height")  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = True  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2)
    persist = ("radius", "height", "cap_height", "segments", "cap_segs", "sector")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("radius", "height", "cap_height", "cap_segs")
    type_name = "cistern"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)

    def __init__(self, radius=1.0, height=2.0, cap_height=0.5, segments=24,
                 cap_segs=6, sector=360.0):
        super().__init__()
        self.radius = float(radius); self.height = float(height)
        self.cap_height = float(cap_height); self.cap_segs = cap_segs
        self.segments = segments; self.sector = sector

    def _profile(self, h):
        C = _chk_seg(h, "cap_segs", self.cap_segs, 1)
        r = self.radius; h = self.height; c = self.cap_height
        pts = []; flags = []
        for k in range(C + 1):                       # нижняя дуга: полюс → обод
            t = (math.pi / 2) * k / C
            pts.append((r * math.sin(t), -h/2 - c * math.cos(t), 0.0))
            flags.append(k > 0)                      # полюс — конец пробега
        for k in range(C + 1):                       # верхняя дуга: обод → полюс
            t = (math.pi / 2) * (C - k) / C
            pts.append((r * math.sin(t), h/2 + c * math.cos(t), 0.0))
            flags.append(k < C)
        return pts, flags, True                      # стенка = сегмент между ободами


class Spindle(_RevolvePrimitive):
    """
    Шпиндель (3ds Max Spindle): цилиндр с КОНИЧЕСКИМИ концами («заточенный карандаш»).
    Изломы на ободах → три группы: конус / стенка / конус.
    """
    dimensions = ("radius", "height", "cap_height")  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = True  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2)
    persist = ("radius", "height", "cap_height", "segments", "sector")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("radius", "height", "cap_height")
    type_name = "spindle"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)

    def __init__(self, radius=1.0, height=2.0, cap_height=0.7, segments=24, sector=360.0):
        super().__init__()
        self.radius = float(radius); self.height = float(height)
        self.cap_height = float(cap_height); self.segments = segments; self.sector = sector

    def _profile(self, hh):
        r = self.radius; h = self.height; c = self.cap_height
        pts = [(0.0, -h/2 - c, 0.0), (r, -h/2, 0.0), (r, h/2, 0.0), (0.0, h/2 + c, 0.0)]
        return pts, [False] * 4, True
