# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""geom.curve — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.linalg import (Vec3, _vec3c)
from .conic import (_CONIC_CIRCLE, _CONIC_ELLIPSE, _CONIC_LINE)
from .march import (_march_newton_correct, _march_tangent)
from ..core.errors import AbstractMethodError


# ═════════════════════════════════════════════════════════════════════════════
# B-2 — ГЕОМЕТРИЯ B-rep: Curve-иерархия + процедурная IntersectionCurve.
# Кривые пересечения хранятся ПРОЦЕДУРНО (2 поверхности + маршинг), НЕ одноразовая
# аппроксимация (OCCT-антипаттерн ломает повторную резку). Как ACIS/Parasolid.
# ═════════════════════════════════════════════════════════════════════════════

class Curve:
    """База кривой B-rep (B-2.1). point(t)/tangent(t) на t∈[t0,t1]. Аналитические (Line/Circle/
    Ellipse) точны; IntersectionCurve процедурна."""
    __slots__ = ()

    def point(self, t):
        raise AbstractMethodError()

    def tangent(self, t):
        raise AbstractMethodError()

    def is_closed(self):
        return False


class Line(Curve):
    """Прямая: origin + direction·t. t = длина вдоль (direction единичный)."""
    __slots__ = ("origin", "direction")

    def __init__(self, origin, direction):
        self.origin = origin if isinstance(origin, Vec3) else Vec3(*origin)
        d = direction if isinstance(direction, Vec3) else Vec3(*direction)
        dl = d.length()
        self.direction = d * (1.0 / dl) if dl > 1e-12 else d

    def point(self, t):
        return self.origin + self.direction * t

    def tangent(self, t):
        return self.direction

    def __repr__(self):
        return "Line(%r, %r)" % (self.origin, self.direction)


class Circle(Curve):
    """Окружность: center + r·(cos t·u + sin t·v). t∈[0,2π). Аналитическая, точная."""
    __slots__ = ("center", "radius", "axis", "u_dir", "v_dir")

    def __init__(self, center, radius, axis, u_dir, v_dir):
        self.center = center if isinstance(center, Vec3) else Vec3(*center)
        self.radius = float(radius)
        self.axis = axis; self.u_dir = u_dir; self.v_dir = v_dir

    def point(self, t):
        return self.center + self.u_dir * (self.radius * math.cos(t)) \
            + self.v_dir * (self.radius * math.sin(t))

    def tangent(self, t):
        return self.u_dir * (-self.radius * math.sin(t)) + self.v_dir * (self.radius * math.cos(t))

    def is_closed(self):
        return True

    def sample_full(self, n=16):
        """Протокол сэмплинга (§2 письма Fable): n точек по полному периоду [0,2π)."""
        return [self.point(2.0 * math.pi * i / n) for i in range(n)]

    def param_of_point(self, p):
        """Протокол (§2 письма Fable): параметр t кривой для точки p на ней. Круг: угол
        atan2(d·v, d·u) — для круга это ровно t (репер ортонормирован)."""
        d = (p if isinstance(p, Vec3) else Vec3(*p)) - self.center
        return math.atan2(d.dot(self.v_dir), d.dot(self.u_dir))

    def __repr__(self):
        return "Circle(c=%r, r=%g)" % (self.center, self.radius)


class Ellipse(Curve):
    """Эллипс: center + su·cos t·u + sv·sin t·v. t∈[0,2π)."""
    __slots__ = ("center", "u_dir", "v_dir", "semi_u", "semi_v", "axis")

    def __init__(self, center, u_dir, semi_u, v_dir, semi_v, axis=None):
        self.center = center if isinstance(center, Vec3) else Vec3(*center)
        self.u_dir = u_dir; self.v_dir = v_dir
        self.semi_u = float(semi_u); self.semi_v = float(semi_v); self.axis = axis

    def point(self, t):
        return self.center + self.u_dir * (self.semi_u * math.cos(t)) \
            + self.v_dir * (self.semi_v * math.sin(t))

    def tangent(self, t):
        return self.u_dir * (-self.semi_u * math.sin(t)) + self.v_dir * (self.semi_v * math.cos(t))

    def is_closed(self):
        return True

    def sample_full(self, n=16):
        """Протокол сэмплинга (§2 письма Fable): n точек по полному периоду [0,2π)."""
        return [self.point(2.0 * math.pi * i / n) for i in range(n)]

    def param_of_point(self, p):
        """Протокол (§2 письма Fable): параметр t для точки p на эллипсе. ЭКСЦЕНТРИЧЕСКАЯ
        АНОМАЛИЯ: point(t)=c+su·cos t·u+sv·sin t·v ⇒ d·u=su·cos t, d·v=sv·sin t ⇒
        t=atan2((d·v)/sv, (d·u)/su). (Для круга su=sv=r сводится к atan2(d·v,d·u).)"""
        d = (p if isinstance(p, Vec3) else Vec3(*p)) - self.center
        return math.atan2(d.dot(self.v_dir) / self.semi_v, d.dot(self.u_dir) / self.semi_u)

    def __repr__(self):
        return "Ellipse(c=%r, %g×%g)" % (self.center, self.semi_u, self.semi_v)


def _conic_to_curve(conic):
    """Conic (из C-4 SSI) → Curve-объект B-2. Окружность/эллипс/прямая → аналитические кривые."""
    if conic.kind == _CONIC_CIRCLE:
        return Circle(conic.center, conic.radius, conic.axis, conic.u_dir, conic.v_dir)
    if conic.kind == _CONIC_ELLIPSE:
        return Ellipse(conic.center, conic.u_dir, conic.semi_u, conic.v_dir, conic.semi_v, conic.axis)
    if conic.kind == _CONIC_LINE:
        return Line(conic.point, conic.direction)
    return None


class CylinderSection(Curve):
    """One regular spatial component of two non-parallel circular cylinders.

    In common-perpendicular coordinates the equations reduce to
        (x-d)^2 + y^2 = r^2,   x^2 + z^2 = R^2.
    The two radial coordinates y,z are independent (dual, generally oblique,
    basis). For a nested pair of projection intervals z has constant sign on
    each component. For partially overlapping intervals a single circuit
    changes signs at alternate ends. All phases have period 2*pi.
    """
    __slots__ = ("origin", "axis", "u_dir", "v_dir", "r", "R", "d", "branch")
    kind = "cylinder_section"
    lines = None

    def __init__(self, origin, normal, u, v, r, outer, offset, branch):
        self.origin, self.axis = origin, normal
        self.u_dir, self.v_dir = u, v
        self.r, self.R, self.d, self.branch = r, outer, offset, branch

    def _coordinates(self, t, derivative):
        r, R, d = self.r, self.R, self.d
        st, ct = math.sin(t), math.cos(t)
        if self.branch:
            x = d + r*ct
            z = self.branch*math.sqrt((R-x)*(R+x))
            if derivative == 2:
                dx, dz = -r*st, x*r*st/z
                return -r*ct, -r*st, -(dx*dx-x*r*ct+dz*dz)/z
            if derivative:
                return -r*st, r*ct, x*r*st/z
            return r*ct, r*st, z
        width = R + r - d
        x = d-r + width*st*st
        # The square-root factors remain positive even at turning points.
        a = math.sqrt(width*(d+r-x))
        b = math.sqrt(width*(R+x))
        if derivative:
            dx = 2*width*st*ct
            da, db = -.5*width*dx/a, .5*width*dx/b
            if derivative == 2:
                ddx = 2*width*(ct*ct-st*st)
                dda = (-.5*width*ddx-da*da)/a
                ddb = (.5*width*ddx-db*db)/b
                return ddx, st*(dda-a)+2*ct*da, ct*(ddb-b)-2*st*db
            return dx, ct*a+st*da, -st*b+ct*db
        return x-d, st*a, ct*b

    def _vector(self, t, derivative):
        x, y, z = self._coordinates(t, derivative)
        return self.axis*x + self.u_dir*y + self.v_dir*z

    def point(self, t):
        return self.origin + self._vector(t, False)

    parametrize = point

    def tangent(self, t):
        return self._vector(t, True)

    def acceleration(self, t):
        """Second derivative in the regular phase used by tangent()."""
        return self._vector(t, 2)

    def is_closed(self):
        return True

    def sample_full(self, n=16):
        return [self.point(math.tau*i/n) for i in range(n)]

    def param_of_point(self, p):
        delta = p-self.origin
        x = delta.dot(self.axis)
        dual = self.v_dir.cross(self.axis)
        den = self.u_dir.dot(dual)
        y = delta.dot(dual)/den
        if self.branch:
            return math.atan2(y,x)
        z = delta.dot(self.axis.cross(self.u_dir))/den
        return math.atan2(y/math.sqrt(self.r-x), z/math.sqrt(self.R+self.d+x))


def _at_parameter(curve,t,point,tol):
    """Confirm a supplied parameter, including after a change of chart."""
    return math.isfinite(t) and (curve.point(t)-point).length()<=tol


_ORIGIN = Vec3(0,0,0)
_WORLD = (Vec3(1,0,0),Vec3(0,1,0),Vec3(0,0,1))


def _curve_enclosure(curve, start=None, end=None, *, origin=_ORIGIN, axes=_WORLD, h=None, span=None):
    """Outer projection intervals, never measurements of a trimmed arc.

    Use the whole support unless supplied with a verified interval. Two
    endpoints cannot certify the depth needed to clear a partial sweep.
    Callers account for each edge in the enclosing operation.
    """
    if curve is None or isinstance(curve,Line):
        if start is None or end is None:
            return None
        a, b = start-origin, end-origin
        size = max(a.length(),b.length())
        def project(axis):
            x,y = a.dot(axis),b.dot(axis)
            return (x,y) if x<=y else (y,x)
    elif isinstance(curve,(Circle,Ellipse)):
        delta = curve.center-origin
        u,v = curve.u_dir,curve.v_dir
        ru,rv = ((curve.radius,curve.radius) if isinstance(curve,Circle)
                 else (curve.semi_u,curve.semi_v))
        size = max(delta.length(),ru*u.length(),rv*v.length())
        arc = None
        if span is not None and start is not None and end is not None:
            t0,t1 = span
            half = abs(t1-t0)*.5
            if 0 < half < math.pi and max(abs(t0),abs(t1)) <= 2*math.tau:
                mid_angle = (t0+t1)*.5
                arc = math.cos(mid_angle),math.sin(mid_angle),math.cos(half)
                endpoints = ((math.cos(t0),math.sin(t0)),(math.cos(t1),math.sin(t1)))
        def project(axis):
            mid = delta.dot(axis)
            x,y = ru*u.dot(axis),rv*v.dot(axis)
            radius = math.hypot(x,y)
            if arc is None:
                return mid-radius,mid+radius
            # The maximum on the unit circle is in direction (x,y).
            # The arc is a spherical cap about its angular midpoint.
            # Only discard a full extremum strictly outside the cap.
            c,s,limit = arc
            dot = x*c+y*s
            bound = radius*limit-64*math.ulp(size*axis.length())
            p,q = (start-origin).dot(axis),(end-origin).dot(axis)
            # Enclose both the geometric limits and the topological vertices.
            a,b = (mid+x*ct+y*st for ct,st in endpoints)
            low,high = min(p,q,a,b),max(p,q,a,b)
            if -dot>=bound:
                low = min(low,mid-radius)
            if dot>=bound:
                high = max(high,mid+radius)
            return low,high
    elif isinstance(curve,CylinderSection):
        # The first two coefficients in _vector lie on a circle of
        # radius r. The third is bounded by R even for an oblique basis.
        delta = curve.origin-origin
        n,u,v = curve.axis,curve.u_dir,curve.v_dir
        size = max(delta.length(),curve.r*n.length(),curve.r*u.length(),curve.R*v.length())
        def project(axis):
            mid = delta.dot(axis)
            radius = curve.r*math.hypot(n.dot(axis),u.dot(axis))+curve.R*abs(v.dot(axis))
            return mid-radius,mid+radius
    elif isinstance(curve, Curve) and hasattr(curve, "_projection_bounds"):
        # A finite procedural curve owns the proof for its entire range.
        return curve._projection_bounds(origin, axes, h=h)
    else:
        return None
    intervals = []
    for axis in axes:
        lo,hi = project(axis)
        # Pad before pruning, including nearly cancelling dot products.
        pad = 32*math.ulp(size*axis.length())
        lo,hi = lo-pad,hi+pad
        if not (math.isfinite(lo) and math.isfinite(hi) and lo<=hi):
            return None
        intervals.append((lo,hi))
    return tuple(intervals)


class IntersectionCurve(Curve):
    """
    Процедурная кривая пересечения двух поверхностей (B-2.2, ядро). Хранит surfA, surfB + сиды.
    point(t) — маршинг + relax на ОБЕ поверхности (Ньютон). Ленивый кэш полилинии. НЕ теряет
    ссылки на поверхности → повторная резка режет истинные поверхности, не аппроксимацию
    (как ACIS/Parasolid, НЕ OCCT). Простые случаи распознаются и понижаются до аналитики.
    """
    __slots__ = ("surfA", "surfB", "seeds", "_polyline", "_closed", "tol", "lines", "kind")

    def __init__(self, surfA, surfB, polyline=None, closed=False, tol=1e-7):
        self.surfA = surfA
        self.surfB = surfB
        self.seeds = []
        self._polyline = polyline    # кэш 3D-точек (ленивый)
        self._closed = closed
        self.tol = tol
        self.lines = polyline        # совместимость: старый код читает .lines
        self.kind = _CONIC_LINE      # совместимость: старый код смотрит .kind

    def polyline(self):
        """Кэш точек кривой (маршинг). Строится лениво."""
        return self._polyline or []

    def relax(self, p):
        """Спроецировать точку на ОБЕ поверхности (Ньютон f=0∩g=0). Для повторной резки/точности."""
        return _march_newton_correct(self.surfA, self.surfB, p, tol=self.tol)

    def point(self, t):
        """Точка на кривой по параметру t∈[0,1] вдоль полилинии, отрелаксированная на поверхности."""
        pl = self.polyline()
        if not pl:
            return None
        n = len(pl)
        if n == 1:
            return pl[0]
        idx = t * (n - 1 if not self._closed else n)
        i0 = int(idx) % n
        i1 = (i0 + 1) % n
        frac = idx - int(idx)
        p = pl[i0] * (1 - frac) + pl[i1] * frac
        rp = self.relax(p)
        return rp if rp is not None else p

    def tangent(self, t):
        p = self.point(t)
        if p is None:
            return None
        return _march_tangent(self.surfA, self.surfB, p)

    def sample_full(self, n=16):
        """Протокол сэмплинга (§2): n точек по ВСЕЙ кривой. Замкнутая — период [0,1),
        открытая — включая оба конца."""
        if self._closed:
            return [self.point(float(i) / n) for i in range(n)]
        if n < 2:
            return [self.point(0.0)]
        return [self.point(float(i) / (n - 1)) for i in range(n)]

    def param_of_point(self, p):
        """Протокол (§2): параметр t∈[0,1] для точки p на кривой. У маршированной кривой нет
        аналитического параметра → проекция на ближайший сегмент полилинии + линейная
        интерполяция внутри него. Точно обратно к point(t): он интерполирует ту же полилинию
        (idx = t·(n−1) открытая / t·n замкнутая) перед релаксацией."""
        pl = self.polyline()
        if not pl:
            return 0.0
        q = p if isinstance(p, Vec3) else Vec3(*p)
        n = len(pl)
        nseg = n if self._closed else n - 1
        if nseg <= 0:
            return 0.0
        best_t = 0.0
        best_d = None
        for i in range(nseg):
            a = pl[i]
            b = pl[(i + 1) % n]
            ab = b - a
            L2 = ab.dot(ab)
            if L2 < 1e-30:
                continue
            s = (q - a).dot(ab) / L2
            if s < 0.0:
                s = 0.0
            elif s > 1.0:
                s = 1.0
            d = (a + ab * s - q).length()
            if best_d is None or d < best_d:
                best_d = d
                best_t = (i + s) / (float(n) if self._closed else float(n - 1))
        return best_t

    def is_closed(self):
        return self._closed

    def recognize(self):
        """
        Распознать аналитику (B-2.2): если полилиния — окружность/эллипс/прямая, вернуть точную
        Curve. Иначе None (остаётся процедурной). Критерий окружности: все точки на равном
        расстоянии от центроида, лежат в одной плоскости.
        """
        pl = self.polyline()
        if len(pl) < 5:
            return None
        # центроид
        c = Vec3(0, 0, 0)
        for p in pl:
            c = c + p
        c = c * (1.0 / len(pl))
        # плоскость (нормаль через первые непараллельные хорды)
        normal = None
        for i in range(1, len(pl) - 1):
            n = (pl[i] - pl[0]).cross(pl[i+1] - pl[0])
            if n.length() > 1e-6:
                normal = n * (1.0 / n.length()); break
        if normal is None:
            return None
        # все точки в плоскости?
        if any(abs((p - c).dot(normal)) > 1e-5 for p in pl):
            return None
        # равное расстояние от центроида → окружность
        dists = [(p - c).length() for p in pl]
        r0 = sum(dists) / len(dists)
        if all(abs(d - r0) < 1e-5 for d in dists) and r0 > 1e-9:
            u = (pl[0] - c); u = u * (1.0 / u.length())
            v = normal.cross(u)
            return Circle(c, r0, normal, u, v)
        return None

    def __repr__(self):
        return "IntersectionCurve(%s ∩ %s, %d pts)" % (
            type(self.surfA).__name__, type(self.surfB).__name__, len(self.polyline()))


# --- B-2.4 p-curves на рёбрах (2D-образ в параметрах грани) ---

def _surface_v_period(surf):
    """Период UV-координаты v поверхности (0 = непериодическая). Cylinder/Sphere/Cone:
    project() возвращает (u, v=угол вокруг оси) → период v = 2π. Plane — без периода."""
    t = type(surf).__name__
    if t in ("CylinderSurface", "SphereSurface", "ConeSurface"):
        return 2.0 * math.pi
    return 0.0


def _build_pcurve(edge, face, samples=24):
    """
    Построить p-curve ребра на грани (B-2.4): 2D-образ 3D-кривой в параметрах поверхности грани.
    Возвращает список (u,v). Для обрезки/тесселяции грани в параметрической области. Обрабатывает
    seam (скачок θ через 0≡2π) — помечает флаг ребра.
    """
    surf = face.surface
    curve = edge.curve
    pts2d = []
    prev_v = None
    period = _surface_v_period(surf)
    seam = False
    if not hasattr(curve, "point"):
        return []
    for i in range(samples + 1):
        # The edge, including a subarc across the seam, owns the interval.
        t = edge.t0 + (edge.t1 - edge.t0) * (i / samples)
        point = curve.point(t)
        if point is None:
            raise ValueError("incomplete p-curve on edge interval")
        u, v = surf.project(point)
        if not math.isfinite(u) or not math.isfinite(v):
            raise ValueError("non-finite p-curve coordinates")
        if period and prev_v is not None and abs(v - prev_v) > period * .5:
            seam = True
        prev_v = v
        pts2d.append((u, v))
    if seam:
        edge.flags.add("seam")
    return pts2d


def _attach_pcurve(edge, face, samples=24):
    """Построить и прикрепить p-curve ребра на грани (в edge.pcurves[face])."""
    pc = _build_pcurve(edge, face, samples)
    edge.pcurves[id(face)] = pc
    return pc


def _curve_winding_on_cylinder(curve, surf):
    """Намотка замкнутой кривой вокруг оси цилиндра (число оборотов по углу v).
    0 → петля СТЯГИВАЕМАЯ (лежит внутри грани, вшивается как кольцо-дырка).
    ±1 → петля ОПОЯСЫВАЕТ боковину (нестягиваемая) → режет её на части, нужен seam-путь.
    ОДНА И ТА ЖЕ кривая пересечения бывает стягиваемой на одном теле и опоясывающей на другом
    (квартика неравных цилиндров: дырка на толстой трубе, поясок на тонкой)."""
    ax = _vec3c(surf.axis)
    al = ax.length()
    if al < 1e-12:
        return 0.0
    ax = ax * (1.0 / al)
    o = _vec3c(surf.origin)
    try:
        e1, e2 = surf.frame()
    except Exception:
        return 0.0
    sf = getattr(curve, "sample_full", None)
    if not callable(sf):
        return 0.0
    pts = [p for p in sf(256) if p is not None]
    if len(pts) < 3:
        return 0.0
    total = 0.0
    prev = None
    for p in pts + [pts[0]]:
        r = p - o - ax * ((p - o).dot(ax))
        if r.length() < 1e-12:
            continue
        v = math.atan2(r.dot(_vec3c(e2)), r.dot(_vec3c(e1)))
        if prev is not None:
            d = v - prev
            while d > math.pi:
                d -= 2.0 * math.pi
            while d < -math.pi:
                d += 2.0 * math.pi
            total += d
        prev = v
    return total / (2.0 * math.pi)


def _curve_sample_points(curve, fa, fb, n=16):
    """Сэмплы кривой пересечения для проверки «реально ли кривая задевает trimmed-грани»."""
    # ПРОТОКОЛ (§2 письма Fable): замкнутая аналитическая коника сама сэмплит свой полный
    # период (Circle/Ellipse отвечают sample_full) — НЕ isinstance-гидра. Line/процедурные ниже.
    sf = getattr(curve, "sample_full", None)
    if callable(sf):
        return sf(n)
    if isinstance(curve, Line):
        ts = []
        for f in (fa, fb):
            lp = f.outer_loop()
            if lp is None:
                continue
            for ce in lp.coedges:
                v = ce.start_vertex()
                if v is not None:
                    ts.append((v.point - curve.origin).dot(curve.direction))
        if not ts:
            return []
        t0, t1 = min(ts), max(ts)
        if t1 - t0 < 1e-12:
            return [curve.point(t0)]
        return [curve.point(t0 + (t1 - t0) * i / (n - 1)) for i in range(n)]
    for attr in ("_polyline", "polyline", "pts", "_pts"):
        pl = getattr(curve, attr, None)
        if callable(pl):
            try:
                pl = pl()
            except Exception:
                pl = None
        if pl:
            return list(pl)
    return []


def _circ_phase(c, p):
    d = _vec3c(p) - _vec3c(c.center)
    return math.atan2(d.dot(_vec3c(c.v_dir)), d.dot(_vec3c(c.u_dir)))


def _lift_phase(t, lo, hi):
    """Поднять угол t в окно [lo, hi] (модуль 2π). None если не помещается."""
    two_pi = 2.0 * math.pi
    while t < lo - 1e-9:
        t += two_pi
    while t > hi + 1e-9:
        t -= two_pi
    if t < lo - 1e-9:
        return None
    return t
