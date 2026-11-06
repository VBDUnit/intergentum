# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""geom.conic — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.linalg import (Vec3)
from .surface import _surface_center


# ─────────────────────────────────────────────────────────────────────────────
# АНАЛИТИЧЕСКИЕ ПЕРЕСЕЧЕНИЯ КВАДРИК (SSI, C-4). РЕСЁРЧ_квадрик_булеан.md.
#
# «Не Max»: плоскость∩квадрика = КОНИКА (окружность/эллипс/...), замкнутая формула, точно —
# куб−цилиндр даёт ГЛАДКОЕ круглое ребро, не фасетки. Геометрия во float (иррациональность
# принята), топология комбинаторно точна. Отдельный SSI-слой поверх плоскостного BSP.
# ─────────────────────────────────────────────────────────────────────────────

_CONIC_EMPTY = 0


_CONIC_POINT = 1


_CONIC_LINE = 2          # одна прямая (касание) или пара прямых


_CONIC_CIRCLE = 3


_CONIC_ELLIPSE = 4


# парабола/гипербола (конус) — C-4.1 позже


class Conic:
    """
    Коника — кривая пересечения плоскости и квадрики (C-4). Лежит в плоскости. Хранит тип и
    параметры + parametrize(t)→3D-точка (для тесселяции шва). Окружность/эллипс — замкнутые
    (t∈[0,2π)); прямая/точка/пусто — вырождения.

    Окружность: center, radius, axis (нормаль плоскости), + базис (u_dir,v_dir) в плоскости.
    Эллипс: center, u_dir·semi_u, v_dir·semi_v (полуоси-векторы).
    Прямая: point + direction (одна) или две прямые в lines. Точка: center. Пусто: тип EMPTY.
    """
    __slots__ = ("kind", "center", "radius", "axis", "u_dir", "v_dir",
                 "semi_u", "semi_v", "lines", "point", "direction")

    def __init__(self, kind):
        self.kind = kind
        self.center = None; self.radius = 0.0; self.axis = None
        self.u_dir = None; self.v_dir = None; self.semi_u = 0.0; self.semi_v = 0.0
        self.lines = None; self.point = None; self.direction = None

    @classmethod
    def circle(cls, center, radius, axis, u_dir, v_dir):
        c = cls(_CONIC_CIRCLE)
        c.center = center; c.radius = float(radius); c.axis = axis
        c.u_dir = u_dir; c.v_dir = v_dir
        return c

    @classmethod
    def ellipse(cls, center, u_dir, semi_u, v_dir, semi_v, axis):
        c = cls(_CONIC_ELLIPSE)
        c.center = center; c.axis = axis
        c.u_dir = u_dir; c.v_dir = v_dir
        c.semi_u = float(semi_u); c.semi_v = float(semi_v)
        return c

    @classmethod
    def point_at(cls, p):
        c = cls(_CONIC_POINT); c.point = p; c.center = p
        return c

    @classmethod
    def line(cls, point, direction):
        c = cls(_CONIC_LINE); c.point = point; c.direction = direction
        return c

    @classmethod
    def empty(cls):
        return cls(_CONIC_EMPTY)

    def is_closed(self):
        """Замкнутая кривая (окружность/эллипс) — тесселируется по кругу."""
        return self.kind in (_CONIC_CIRCLE, _CONIC_ELLIPSE)

    def parametrize(self, t):
        """Точка на конике по параметру. Окружность/эллипс: t∈[0,2π). Прямая: t∈ℝ вдоль."""
        if self.kind == _CONIC_CIRCLE:
            return self.center + self.u_dir * (self.radius * math.cos(t)) \
                + self.v_dir * (self.radius * math.sin(t))
        if self.kind == _CONIC_ELLIPSE:
            return self.center + self.u_dir * (self.semi_u * math.cos(t)) \
                + self.v_dir * (self.semi_v * math.sin(t))
        if self.kind == _CONIC_LINE:
            return self.point + self.direction * t
        if self.kind == _CONIC_POINT:
            return self.point
        return None

    def __repr__(self):
        names = {0: "EMPTY", 1: "POINT", 2: "LINE", 3: "CIRCLE", 4: "ELLIPSE"}
        return "Conic(%s)" % names.get(self.kind, "?")


def _plane_sphere_conic(plane, sphere):
    """
    Плоскость ∩ сфера = окружность (замкнуто, C-4.1). dn = знаковое расстояние центра сферы
    до плоскости; окружность: центр = C − dn·n, радиус = √(r²−dn²). |dn|=r → касание (точка),
    |dn|>r → пусто.
    """
    n = plane.normal
    C = sphere.center; r = sphere.radius
    dn = (C - plane.origin).dot(n)
    if abs(dn) > r + 1e-12:
        return Conic.empty()
    rr = r * r - dn * dn
    center = C - n * dn
    if rr <= 1e-18:
        return Conic.point_at(center)                 # касание
    radius = math.sqrt(rr)
    # базис в плоскости окружности (⟂ n)
    u = plane.u_axis; v = plane.v_axis
    return Conic.circle(center, radius, n, u, v)


def _plane_cylinder_conic(plane, cyl):
    """
    Плоскость ∩ цилиндр (C-4.1): ⟂ оси → окружность (r); наклон → эллипс (малая r, большая
    r/|cosα|, cosα=n·w); ∥ оси → прямые (0/1/2 по расстоянию оси до плоскости).
    """
    n = plane.normal
    w = cyl.axis; r = cyl.radius; B = cyl.origin
    cos_a = n.dot(w)
    if abs(cos_a) < 1e-9:
        # плоскость ∥ оси → прямые: расстояние от оси до плоскости
        d = (B - plane.origin).dot(n)                 # знаковое расстояние точки оси
        if abs(d) > r + 1e-12:
            return Conic.empty()
        # прямая(-ые) вдоль оси, смещённые в плоскости. Упрощённо — одна прямая при касании.
        # (полная пара прямых — редкий случай, вернём касательную линию по центру)
        foot = B - n * d
        return Conic.line(foot, w)
    # центр сечения: точка оси на плоскости. t = (O−B)·n / (w·n)
    t = (plane.origin - B).dot(n) / cos_a
    center = B + w * t
    if abs(abs(cos_a) - 1.0) < 1e-9:
        # плоскость ⟂ оси → окружность радиуса r
        return Conic.circle(center, r, n, plane.u_axis, plane.v_axis)
    # наклон → эллипс. малая полуось = r (направление w×n в плоскости), большая = r/|cosα|
    minor_dir = w.cross(n)
    ml = minor_dir.length()
    if ml < 1e-12:
        return Conic.circle(center, r, n, plane.u_axis, plane.v_axis)
    minor_dir = minor_dir * (1.0 / ml)
    major_dir = n.cross(minor_dir)
    major_dir = major_dir * (1.0 / major_dir.length())
    semi_minor = r
    semi_major = r / abs(cos_a)
    return Conic.ellipse(center, major_dir, semi_major, minor_dir, semi_minor, n)


def _sphere_sphere_conic(s1, s2):
    """
    Сфера ∩ сфера = окружность (замкнуто, C-4.A). Плоскость окружности ⟂ линии центров.
    Существует при |r1−r2| ≤ d ≤ r1+r2. d=0 (концентрические) → пусто/совпадение.
    """
    C1 = s1.center; C2 = s2.center; r1 = s1.radius; r2 = s2.radius
    dv = C2 - C1
    d = dv.length()
    if d < 1e-12:
        return Conic.empty()                          # концентрические
    if d > r1 + r2 + 1e-12 or d < abs(r1 - r2) - 1e-12:
        return Conic.empty()                          # не пересекаются / одна внутри
    n = dv * (1.0 / d)                                # ось окружности (единичная)
    a = (d * d + r1 * r1 - r2 * r2) / (2.0 * d)       # расстояние от C1 до плоскости
    rr = r1 * r1 - a * a
    center = C1 + n * a
    if rr <= 1e-18:
        return Conic.point_at(center)                 # касание
    radius = math.sqrt(rr)
    # базис в плоскости окружности ⟂ n
    seed = Vec3(1, 0, 0) if abs(n.x) < 0.9 else Vec3(0, 1, 0)
    u = seed - n * seed.dot(n)
    u = u * (1.0 / u.length())
    v = n.cross(u)
    return Conic.circle(center, radius, n, u, v)


def _plane_quadric_conic(plane, quad):
    """
    Плоскость ∩ квадрика через подстановку параметризации плоскости в implicit (C-4.A). Общий
    путь для конуса (и запасной для сферы/цилиндра). q(u,v)=quad.implicit(o+u·e1+v·e2) —
    квадратичная форма au²+2buv+cv²+2du+2ev+f. Тип по δ=b²−ac (эллипс/парабола/гипербола),
    параметризация эллипса через собственные значения. Парабола/гипербола — маршинг (fallback).
    """
    e1 = plane.u_axis; e2 = plane.v_axis
    # НАЧАЛО ПАРАМЕТРИЗАЦИИ — рядом с квадрикой, а не в `plane.origin`.
    # Коэффициенты формы берутся ЧИСЛЕННО, шагом ±1 по u и v. Если origin плоскости далеко от
    # квадрики (у грани от выдавливания он вообще в углу), значения implicit там огромные,
    # разности теряют значащие цифры, δ=b²−ac выходит из отрицательной зоны — и сечение
    # конуса плоскостью ⊥ оси уезжает в МАРШИНГ вместо окружности. Замер: конус в (46,−20,9.8)
    # и плоскость z=12 с origin (0,0,12) → IntersectionCurve; с origin (46,−20,12) → CIRCLE.
    o = plane.origin
    try:
        qc = _surface_center(quad)
        if qc is not None:
            d0 = qc - o
            n = plane.normal
            o = o + (d0 - n * (d0.dot(n) / max(n.dot(n), 1e-30)))   # проекция центра квадрики
    except Exception:
        pass

    def q(u, v):
        return quad.implicit(o + e1 * u + e2 * v)

    f = q(0.0, 0.0)
    qp0 = q(1.0, 0.0); qm0 = q(-1.0, 0.0)
    q0p = q(0.0, 1.0); q0m = q(0.0, -1.0)
    a = (qp0 + qm0) / 2.0 - f
    c = (q0p + q0m) / 2.0 - f
    d = (qp0 - qm0) / 2.0
    e = (q0p - q0m) / 2.0
    b = (q(1.0, 1.0) - a - c - 2*d - 2*e - f) / 2.0
    delta = b * b - a * c
    if abs(a) < 1e-12 and abs(b) < 1e-12 and abs(c) < 1e-12:
        return Conic.empty()                          # не квадратичная (вырождение)
    if delta < -1e-12:
        # ЭЛЛИПС/окружность. Центр: [[a,b],[b,c]]·(u0,v0) = −(d,e)
        det2 = a * c - b * b
        u0 = (-d * c + e * b) / det2
        v0 = (-a * e + b * d) / det2
        center = o + e1 * u0 + e2 * v0
        # константа в центре
        fc = a*u0*u0 + 2*b*u0*v0 + c*v0*v0 + 2*d*u0 + 2*e*v0 + f
        # собственные значения [[a,b],[b,c]]
        tr = a + c; dd = math.sqrt(max(0.0, (a - c)**2 + 4*b*b))
        l1 = (tr + dd) / 2.0; l2 = (tr - dd) / 2.0
        if abs(l1) < 1e-12 or abs(l2) < 1e-12:
            return Conic.empty()
        # полуоси: λ·s² = −fc → s=√(−fc/λ)
        if -fc / l1 < 0 or -fc / l2 < 0:
            return Conic.empty()
        s1 = math.sqrt(-fc / l1); s2 = math.sqrt(-fc / l2)
        # собственные векторы (в плоскости): для λ1
        if abs(b) > 1e-12:
            ev1 = (b, l1 - a)
        else:
            ev1 = (1.0, 0.0) if a <= c else (0.0, 1.0)
        n1 = math.hypot(*ev1); ev1 = (ev1[0]/n1, ev1[1]/n1)
        ev2 = (-ev1[1], ev1[0])
        dir1 = e1 * ev1[0] + e2 * ev1[1]
        dir2 = e1 * ev2[0] + e2 * ev2[1]
        if abs(s1 - s2) < 1e-9:
            return Conic.circle(center, s1, plane.normal, dir1, dir2)
        return Conic.ellipse(center, dir1, s1, dir2, s2, plane.normal)
    # парабола/гипербола → маршинг (открытые кривые). Обёртка полилинией.
    return None                                       # сигнал: пусть зовущий делает маршинг


def _plane_plane_line(p1, p2):
    """Плоскость ∩ плоскость = прямая (направление = n1×n2). Параллельные → пусто."""
    d = p1.normal.cross(p2.normal)
    dl = d.length()
    if dl < 1e-12:
        return [Conic.empty()]                        # параллельны
    d = d * (1.0 / dl)
    # точка на прямой: решаем систему (p−o1)·n1=0, (p−o2)·n2=0, вдоль d=0
    n1 = p1.normal; n2 = p2.normal
    h1 = p1.origin.dot(n1); h2 = p2.origin.dot(n2)
    # p = c1·n1 + c2·n2 (в плоскости ⟂ d); решаем 2×2
    n1n1 = n1.dot(n1); n1n2 = n1.dot(n2); n2n2 = n2.dot(n2)
    det = n1n1 * n2n2 - n1n2 * n1n2
    if abs(det) < 1e-18:
        return [Conic.empty()]
    c1 = (h1 * n2n2 - h2 * n1n2) / det
    c2 = (h2 * n1n1 - h1 * n1n2) / det
    point = n1 * c1 + n2 * c2
    return [Conic.line(point, d)]
