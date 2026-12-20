# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""geom.surface — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.errors import (MalformedError, CoreGapError)
from ..core.linalg import (Vec3, _vec3c)


# ─────────────────────────────────────────────────────────────────────────────
# Surface — полиморфная иерархия поверхностей (CAD-фундамент, CAD_ЭПИК §19).
#
# Одна операция project() — три уровня сложности (плоскость→квадрика→свободная), значит
# полиморфизм (Replace Conditional with Polymorphism). ABC-контракт: подкласс НЕ создастся,
# не реализовав обязательное. Одна иерархия обслуживает ТРИ вещи: представление тел
# (to_quadrics → список Surface), булеан (intersect), проекцию/эскиз (project/unproject).
#
# СЕЙЧАС (C-0.5): Plane реализован полностью. Quadric/FreeSurface — контракт объявлен, тела
# NotImplementedError (внятно). Дверь: добавить Cylinder.project = реализовать метод, ничего
# вокруг не тронется (Open/Closed).
# ─────────────────────────────────────────────────────────────────────────────

class Surface(_abc.ABC):
    """
    Абстрактная поверхность (CAD). Контракт для проекции, разворота 2D↔3D, нормали,
    пересечения (булеан). Наследники: Plane (реализован), Quadric/FreeSurface (позже).
    """
    __slots__ = ()

    def _normalized(self, vector, length):
        # Keep the direction as supplied. Independently rounding all three
        # unit components can change ratios even for integer directions.
        self._source, self._length = Vec3(*vector), length
        return vector * (1.0 / length)

    def axes_rotated(self, axes):
        """Копия, повёрнутая знаковой перестановкой осей сцены (АРХ_ОСИ §3): каждое Vec3-поле (точка или
        направление — поворот без сдвига одинаков) → `axes.vector`. Точно во float; прочие поля — как есть."""
        if axes is None or axes.identity:
            return self
        cp = object.__new__(type(self))
        for cls in type(self).__mro__:
            for k in getattr(cls, "__slots__", ()):
                if hasattr(self, k):
                    v = getattr(self, k)
                    object.__setattr__(cp, k, axes.vector(v) if isinstance(v, Vec3) else v)
        return cp

    @_abc.abstractmethod
    def project(self, p3d):
        """3D-точка (x,y,z) → параметрические координаты (u,v) на поверхности."""
        ...

    @_abc.abstractmethod
    def unproject(self, u, v):
        """Параметрические (u,v) → 3D-точка (x,y,z) на поверхности."""
        ...

    @_abc.abstractmethod
    def normal_at(self, u, v):
        """Нормаль (Vec3) в точке (u,v) поверхности."""
        ...

    def is_quadric(self):
        """Умеет ли поверхность точный (аналитический) булеан. Плоскость/цилиндр/сфера/
        конус — да; свободная (NURBS) — нет (тесселяция). Capability для булеана."""
        return False

    #: имя вида поверхности для свойств грани (`surface`, АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §3.3)
    kind = "surface"
    # Optional coordinates for the bounded interval partition. Other charts
    # are handled by lifting the complete arrangement of implicit forms.
    section_chart = None

    def uv_at(self, p3d, near=None):
        """
        Текстурные координаты точки поверхности: (natural, metric) — две пары (u, v).
        natural — естественные параметры поверхности; metric — в единицах длины (у
        развёртываемых поверхностей — изометрическая развёртка). `near` — natural-пара
        соседней точки (центра треугольника): по ней выбирается ветвь периодического
        параметра и значение угла в особой точке (полюс, вершина). База: metric = natural.
        """
        u, v = self.project(p3d)
        return (u, v), (u, v)

    def intersect(self, other, *, h=None):
        """Пересечение продолжающих поверхностей без обрезки по граням.

        Элементы результата зависят от геометрии пары. Возможны коники
        (включая пустое сечение), аналитические ветви CylinderSection и
        процедурные IntersectionCurve. У аналитических ветвей нет ломаной.
        """
        from .ssi import _surface_intersect  # поздний импорт (разрыв цикла)
        return _surface_intersect(self, other, h=h)


_TWO_PI = 2.0 * math.pi


def _unwrap(a, ref):
    """Угол a, сдвинутый на кратное 2π к ref — ветвь периодического параметра."""
    return a + _TWO_PI * round((ref - a) / _TWO_PI)


class PlaneSurface(Surface):
    """
    Плоскость как поверхность (inventorовская опора эскиза, НЕ производная нормаль грани).
    Хранит origin + ортонормированный базис (u_axis, v_axis, normal). project/unproject —
    разворот 2D↔3D (переиспользует математику _project_to_plane/_unproject).

    Вырожденная квадрика (is_quadric=True): пересечения с ней аналитические, рёбра острые.
    P-rep для булеана (§8) — отдельным представлением (Fraction) позже, здесь float-версия
    для эскиза/проекции/рендера.
    """
    __slots__ = ("origin", "normal", "u_axis", "v_axis", "_source", "_length",
                 "_point_a", "_point_b", "_point_c")

    def __init__(self, origin, normal, u_axis=None):
        """origin, normal — Vec3 (или тройки). u_axis — опорная ось в плоскости (если None,
        выбирается автоматически ортогонально нормали)."""
        self.origin = origin if isinstance(origin, Vec3) else Vec3(*origin)
        n = normal if isinstance(normal, Vec3) else Vec3(*normal)
        nl = n.length()
        if nl < 1e-12:
            raise MalformedError("Plane: degenerate normal (zero length)")
        self.normal = self._normalized(n, nl)
        # базис в плоскости: u ⊥ normal, v = normal × u
        if u_axis is not None:
            u = u_axis if isinstance(u_axis, Vec3) else Vec3(*u_axis)
            # ортогонализуем u к нормали (убираем компоненту вдоль нормали)
            u = u - self.normal * self.normal.dot(u)
            ul = u.length()
            if ul < 1e-12:
                raise MalformedError("Plane: u_axis is collinear with the normal")
            self.u_axis = u * (1.0 / ul)
        else:
            # авто: любой вектор не параллельный нормали → крест
            seed = Vec3(1.0, 0.0, 0.0) if abs(self.normal.x) < 0.9 else Vec3(0.0, 1.0, 0.0)
            u = seed - self.normal * self.normal.dot(seed)
            self.u_axis = u * (1.0 / u.length())
        self.v_axis = self.normal.cross(self.u_axis)

    @classmethod
    def from_points(cls, a, b, c):
        """Плоскость через три точки (a — origin, нормаль = (b−a)×(c−a))."""
        a = a if isinstance(a, Vec3) else Vec3(*a)
        b = b if isinstance(b, Vec3) else Vec3(*b)
        c = c if isinstance(c, Vec3) else Vec3(*c)
        n = (b - a).cross(c - a)
        if n.length() < 1e-12:
            raise MalformedError("Plane.from_points: points are collinear")
        surface = cls(a, n, u_axis=(b - a))
        surface._point_a, surface._point_b, surface._point_c = Vec3(*a), Vec3(*b), Vec3(*c)
        return surface

    def project(self, p3d):
        p = p3d if isinstance(p3d, Vec3) else Vec3(*p3d)
        d = p - self.origin
        return (d.dot(self.u_axis), d.dot(self.v_axis))

    def unproject(self, u, v):
        return self.origin + self.u_axis * u + self.v_axis * v

    def normal_at(self, u=0.0, v=0.0):
        return self.normal                          # плоскость: нормаль всюду одна

    kind = "plane"
    section_chart = "affine"

    def uv_at(self, p3d, near=None):
        """Координаты в плоскости (её осях u, v) — они же метрические."""
        u, v = self.project(p3d)
        return (u, v), (u, v)

    def is_quadric(self):
        return True                                 # плоскость = вырожденная квадрика

    def signed_distance(self, p3d):
        """Расстояние от точки до плоскости СО ЗНАКОМ (+ по нормали). Для булеана:
        знак = с какой стороны точка. Точную рациональную версию даст P-rep (§8)."""
        p = p3d if isinstance(p3d, Vec3) else Vec3(*p3d)
        return (p - self.origin).dot(self.normal)

    def implicit(self, p):
        """f(p) = (p−origin)·normal. Знак = сторона (единый PMC-интерфейс, C-4.C)."""
        return self.signed_distance(p)

    def gradient(self, p):
        """∇f = normal (постоянный для плоскости)."""
        return self.normal

    def __repr__(self):
        return "PlaneSurface(origin=%r, normal=%r)" % (self.origin, self.normal)


class Quadric(Surface):
    """
    База квадрик 2-го порядка (цилиндр/сфера/конус) — точный булеан, острые гладкие рёбра
    (CAD_ЭПИК §5, §7). Контракт объявлен; project/intersect реализуются позже (когда нужна
    проекция на квадрик / булеан C-4). Пока — внятная заглушка «тесселируй».
    """
    __slots__ = ()

    def is_quadric(self):
        return True

    def project(self, p3d):
        raise CoreGapError(
            ("projection onto a quadric (cylinder/sphere/cone) is not implemented; tessellate the body into "
             "planes for now"))

    def unproject(self, u, v):
        raise CoreGapError("unproject of a quadric is not implemented")

    def normal_at(self, u, v):
        raise CoreGapError("normal_at of a quadric is not implemented")


class CylinderSurface(Quadric):
    """
    Боковая поверхность цилиндра (квадрика 2-го порядка). Ось = (origin, axis-направление),
    радиус r. Точное аналитическое пересечение — C-4; здесь параметры + project/normal (для
    проекции/опознания). Уравнение: расстояние от оси = r.
    """
    __slots__ = ("origin", "axis", "radius", "_source", "_length")

    def __init__(self, origin, axis, radius):
        self.origin = origin if isinstance(origin, Vec3) else Vec3(*origin)
        a = axis if isinstance(axis, Vec3) else Vec3(*axis)
        self.axis = self._normalized(a, a.length())
        self.radius = float(radius)

    def frame(self):
        """Ортонормированный базис (u,v) в плоскости ⟂ оси (для параметризации θ, C-4.3)."""
        w = self.axis
        seed = Vec3(1, 0, 0) if abs(w.x) < 0.9 else Vec3(0, 1, 0)
        u = w.cross(seed); u = u * (1.0 / u.length())
        v = w.cross(u)
        return u, v

    def _radial(self, p3d):
        """Радиальный вектор от оси до точки (перпендикуляр оси)."""
        p = p3d if isinstance(p3d, Vec3) else Vec3(*p3d)
        d = p - self.origin
        along = self.axis * d.dot(self.axis)
        return d - along                                # компонента ⊥ оси

    def normal_at(self, u, v):
        """Нормаль боковой = радиальное направление (наружу)."""
        r = self._radial((u, v, 0)) if not isinstance(u, Vec3) else self._radial(u)
        rl = r.length()
        return r * (1.0 / rl) if rl > 1e-12 else self.axis

    def project(self, p3d):
        """(u,v): u = высота вдоль оси, v = угол θ вокруг оси. Развёртка цилиндра. θ в базисе
        frame() — СОГЛАСОВАН с unproject (критично для p-curve C-4.B)."""
        p = p3d if isinstance(p3d, Vec3) else Vec3(*p3d)
        d = p - self.origin
        u = d.dot(self.axis)                            # высота
        e1, e2 = self.frame()
        rad = self._radial(p)
        v = math.atan2(rad.dot(e2), rad.dot(e1))        # θ в том же базисе, что unproject
        return (u, v)

    def unproject(self, u, v):
        """(θ=v, высота=u) → 3D-точка на боковой. Через ортонормированный базис frame()."""
        e1, e2 = self.frame()
        return self.origin + self.axis * u \
            + e1 * (self.radius * math.cos(v)) + e2 * (self.radius * math.sin(v))

    kind = "cylinder"
    section_chart = "axial"

    def uv_at(self, p3d, near=None):
        """natural = (θ, h); metric = (R·θ, h) — изометрическая развёртка цилиндра."""
        h, th = self.project(p3d)
        if near is not None:
            th = _unwrap(th, near[0])
        return (th, h), (self.radius * th, h)

    def implicit(self, p):
        """f(p) = |радиальное|² − r². f=0 на боковой, <0 внутри, >0 снаружи."""
        rad = self._radial(p)
        return rad.dot(rad) - self.radius * self.radius

    def gradient(self, p):
        """∇f = 2·(радиальное) — нормаль боковой (для маршинга C-4.4)."""
        return self._radial(p) * 2.0

    def __repr__(self):
        return "CylinderSurface(origin=%r, axis=%r, r=%g)" % (self.origin, self.axis, self.radius)


class SphereSurface(Quadric):
    """
    Сфера (квадрика). Центр + радиус. Точное пересечение — C-4; здесь параметры + normal.
    Уравнение: |p − center| = r.
    """
    __slots__ = ("center", "radius")

    def __init__(self, center, radius):
        self.center = center if isinstance(center, Vec3) else Vec3(*center)
        self.radius = float(radius)

    def normal_at(self, u, v):
        p = u if isinstance(u, Vec3) else Vec3(u, v, 0)
        d = p - self.center
        dl = d.length()
        return d * (1.0 / dl) if dl > 1e-12 else Vec3(0, 0, 1)

    def project(self, p3d):
        """(u,v) = сферические координаты (широта, долгота)."""
        p = p3d if isinstance(p3d, Vec3) else Vec3(*p3d)
        d = (p - self.center)
        dl = d.length() or 1.0
        return (math.asin(max(-1.0, min(1.0, d.z / dl))), math.atan2(d.y, d.x))

    def unproject(self, u, v):
        return self.center + Vec3(math.cos(u) * math.cos(v),
                                  math.cos(u) * math.sin(v), math.sin(u)) * self.radius

    kind = "sphere"

    def uv_at(self, p3d, near=None):
        """natural = (долгота, широта); metric = (R·долгота, R·широта) — равнопромежуточная,
        НЕ изометрична (сферу нельзя развернуть). В полюсе долгота не определена — берётся
        у соседа (near)."""
        lat, lon = self.project(p3d)
        p = p3d if isinstance(p3d, Vec3) else Vec3(*p3d)
        d = p - self.center
        if math.hypot(d.x, d.y) <= 1e-12 * max(1.0, self.radius):
            lon = near[0] if near is not None else 0.0
        elif near is not None:
            lon = _unwrap(lon, near[0])
        return (lon, lat), (self.radius * lon, self.radius * lat)

    def implicit(self, p):
        """f(p) = |p−C|² − r². f=0 на сфере, <0 внутри, >0 снаружи (для SSI/маршинга C-4)."""
        d = (p if isinstance(p, Vec3) else Vec3(*p)) - self.center
        return d.dot(d) - self.radius * self.radius

    def gradient(self, p):
        """∇f = 2(p−C) — нормаль-направление (для маршевой трассировки C-4.4)."""
        return ((p if isinstance(p, Vec3) else Vec3(*p)) - self.center) * 2.0

    def __repr__(self):
        return "SphereSurface(center=%r, r=%g)" % (self.center, self.radius)


class ConeSurface(Quadric):
    """
    Боковая поверхность конуса/усечённого конуса (квадрика). Ось (origin=основание, axis),
    радиусы r1 (при основании) и r2 (на высоте height). Полный конус: r2=0. Точное
    пересечение — C-4; здесь параметры.
    """
    __slots__ = ("origin", "axis", "radius1", "radius2", "height", "_source", "_length")

    def __init__(self, origin, axis, radius1, radius2, height):
        self.origin = origin if isinstance(origin, Vec3) else Vec3(*origin)
        a = axis if isinstance(axis, Vec3) else Vec3(*axis)
        self.axis = self._normalized(a, a.length())
        self.radius1 = float(radius1); self.radius2 = float(radius2)
        self.height = float(height)

    def _radius_at(self, t):
        """Радиус на параметре t∈[0,1] вдоль оси (линейная интерполяция r1→r2)."""
        return self.radius1 + (self.radius2 - self.radius1) * t

    def normal_at(self, u, v):
        raise CoreGapError("normal_at of a cone — C-4 (generatrix slope)")

    def frame(self):
        """Ортонормированный базис (e1,e2) ⟂ оси (для параметризации θ, C-4.B)."""
        w = self.axis
        seed = Vec3(1, 0, 0) if abs(w.x) < 0.9 else Vec3(0, 1, 0)
        e1 = w.cross(seed); e1 = e1 * (1.0 / e1.length())
        e2 = w.cross(e1)
        return e1, e2

    def project(self, p3d):
        """(axial, θ): axial=высота вдоль оси, θ=угол вокруг оси. Согласован с unproject."""
        p = p3d if isinstance(p3d, Vec3) else Vec3(*p3d)
        d = p - self.origin
        axial = d.dot(self.axis)
        e1, e2 = self.frame()
        rad = d - self.axis * axial
        return (axial, math.atan2(rad.dot(e2), rad.dot(e1)))

    def unproject(self, u, v):
        """(axial=u, θ=v) → 3D на боковой. Радиус на высоте u = r1+(r2−r1)·u/height."""
        e1, e2 = self.frame()
        r = self._radius_at_axial(u)
        return self.origin + self.axis * u + e1 * (r * math.cos(v)) + e2 * (r * math.sin(v))

    kind = "cone"

    def uv_at(self, p3d, near=None):
        """natural = (θ, высота вдоль оси); metric — изометрическая развёртка конуса в плоскость:
        полярные (ρ, ψ), ρ — расстояние от вершины по образующей, ψ = θ·sin(полуугла). При
        r1 = r2 (вырожденный в цилиндр) — предел: (r·θ, высота). В вершине θ — у соседа."""
        axial, th = self.project(p3d)
        r = self._radius_at_axial(axial)
        scale = max(1.0, abs(self.radius1), abs(self.radius2))
        if abs(r) <= 1e-12 * scale:
            th = near[0] if near is not None else 0.0
        elif near is not None:
            th = _unwrap(th, near[0])
        k = (self.radius2 - self.radius1) / self.height if self.height else 0.0
        if k == 0.0:
            return (th, axial), (self.radius1 * th, axial)
        apex = -self.radius1 / k
        s = math.sqrt(1.0 + k * k)
        rho = abs(axial - apex) * s
        psi = th * abs(k) / s
        return (th, axial), (rho * math.cos(psi), rho * math.sin(psi))

    def _axial_radial(self, p):
        """(axial=высота вдоль оси от origin, radial=расстояние от оси, d=p−origin)."""
        d = (p if isinstance(p, Vec3) else Vec3(*p)) - self.origin
        axial = d.dot(self.axis)
        radial2 = d.dot(d) - axial * axial
        return axial, radial2, d

    def _radius_at_axial(self, axial):
        k = (self.radius2 - self.radius1) / self.height if self.height else 0.0
        return self.radius1 + k * axial

    def implicit(self, p):
        """f(p) = radial² − r(axial)². <0 внутри, >0 снаружи (единый PMC-интерфейс)."""
        axial, radial2, _d = self._axial_radial(p)
        r = self._radius_at_axial(axial)
        return radial2 - r * r

    def gradient(self, p):
        """∇f = 2d − 2·axial·axis − 2·r·k·axis (для маршинга C-4.A)."""
        axial, _r2, d = self._axial_radial(p)
        k = (self.radius2 - self.radius1) / self.height if self.height else 0.0
        r = self._radius_at_axial(axial)
        return d * 2.0 - self.axis * (2.0 * axial) - self.axis * (2.0 * r * k)

    def __repr__(self):
        return "ConeSurface(origin=%r, r1=%g, r2=%g, h=%g)" % (
            self.origin, self.radius1, self.radius2, self.height)


def _surface_center(s):
    """Опорная точка поверхности (для оценки box маршинга)."""
    if hasattr(s, "center") and s.center is not None:
        return s.center
    if hasattr(s, "origin") and s.origin is not None:
        return s.origin
    return Vec3(0, 0, 0)


def _surface_extent(s):
    """Грубый размер поверхности (для box маршинга)."""
    r = getattr(s, "radius", None)
    if r is not None:
        return abs(r) * 3
    r1 = getattr(s, "radius1", None)
    if r1 is not None:
        return (abs(r1) + abs(getattr(s, "radius2", 0)) + abs(getattr(s, "height", 0))) * 2
    return 5.0


class FreeSurface(Surface):
    """
    Свободная поверхность (NURBS и пр.) — предельный уровень (CAD_ЭПИК §19): точного булеана
    нет, всегда тесселяция. Контракт заложен, реализация далёкая (project численно —
    итеративный поиск ближайшей точки). is_quadric=False → тесселируется в плоскости.
    """
    __slots__ = ()

    kind = "free"

    def is_quadric(self):
        return False

    def project(self, p3d):
        raise CoreGapError(
            "projection onto a free-form surface (NURBS) is not implemented; tessellate")

    def unproject(self, u, v):
        raise CoreGapError("unproject of a free-form surface is not implemented")

    def normal_at(self, u, v):
        raise CoreGapError("normal_at of a free-form surface is not implemented")


def _surface_key(s):
    """Ключ уникальности поверхности (тип + округлённые параметры)."""
    t = type(s).__name__
    if t == "PlaneSurface":
        n = s.normal; o = s.origin
        return ("plane", round(n.x, 4), round(n.y, 4), round(n.z, 4),
                round(o.x, 4), round(o.y, 4), round(o.z, 4))
    if t == "CylinderSurface":
        return ("cyl", round(s.radius, 4), round(s.origin.x, 4), round(s.origin.y, 4),
                round(s.axis.x, 4), round(s.axis.y, 4), round(s.axis.z, 4))
    if t == "SphereSurface":
        return ("sph", round(s.radius, 4), round(s.center.x, 4), round(s.center.y, 4),
                round(s.center.z, 4))
    if t == "ConeSurface":
        return ("cone", round(s.radius1, 4), round(s.origin.z, 4))
    return (t, id(s))


def _surface_residual(surface, p):
    """Residual in model length units, even for an implicit quadratic."""
    if isinstance(surface, CylinderSurface):
        return abs(surface._radial(p).length() - surface.radius)
    if isinstance(surface, SphereSurface):
        return abs((p - surface.center).length() - surface.radius)
    if isinstance(surface, ConeSurface):
        d = p - surface.origin
        t = d.dot(surface.axis)
        return abs((d - surface.axis*t).length() - abs(surface._radius_at_axial(t)))
    return abs(surface.implicit(p))


def _same_surface(s1, s2, tol=1e-6):
    """Compare carriers at the supplied tolerance, independently of the trim.

    The caller must distinguish an unresolved small clearance from a
    common support before overlaying the bounded regions.
    """
    t1, t2 = type(s1).__name__, type(s2).__name__
    if t1 != t2:
        return None
    if t1 == "PlaneSurface":
        n1 = _vec3c(s1.normal); n2 = _vec3c(s2.normal)
        l1, l2 = n1.length(), n2.length()
        if l1 < 1e-12 or l2 < 1e-12:
            return None
        n1 = n1 * (1.0 / l1); n2 = n2 * (1.0 / l2)
        if n1.cross(n2).length() > 32*math.ulp(1.):
            return None
        d = _vec3c(s2.origin) - _vec3c(s1.origin)
        if abs(d.dot(n1)) > tol:
            return None
        o = _vec3c(s1.origin)
        return "plane through (%.4g,%.4g,%.4g)" % (o.x, o.y, o.z)
    if t1 == "CylinderSurface":
        a1 = _vec3c(s1.axis); a2 = _vec3c(s2.axis)
        l1, l2 = a1.length(), a2.length()
        if l1 < 1e-12 or l2 < 1e-12:
            return None
        a1 = a1 * (1.0 / l1); a2 = a2 * (1.0 / l2)
        if a1.cross(a2).length() > 32*math.ulp(1.):
            return None
        if abs(s1.radius - s2.radius) > tol:
            return None
        d = _vec3c(s2.origin) - _vec3c(s1.origin)
        if (d - a1 * d.dot(a1)).length() > tol:
            return None
        return "coaxial cylinders R=%.4g" % (s1.radius,)
    if t1 == "SphereSurface":
        if abs(getattr(s1, "radius", 0) - getattr(s2, "radius", 0)) > tol:
            return None
        if (_vec3c(s1.center) - _vec3c(s2.center)).length() > max(tol, 1e-7):
            return None
        return "spheres R=%.4g" % (s1.radius,)
    return None


def _surfaces_tangent_at(s1, s2, p, tol=1e-6):
    """Heuristic normal agreement at a sampled point on a numerical branch.

    Collinear normals alone do not decide whether a solid can be assembled.
    Analytic double points are resolved by the common intersection graph.
    """
    try:
        n1 = _surface_normal_at(s1, p)
        n2 = _surface_normal_at(s2, p)
    except Exception:
        return False
    if n1 is None or n2 is None:
        return False
    l1, l2 = n1.length(), n2.length()
    if l1 < 1e-12 or l2 < 1e-12:
        return False
    return abs(abs((n1 * (1.0 / l1)).dot(n2 * (1.0 / l2))) - 1.0) < max(tol, 1e-6) * 100


def _surface_normal_at(s, p):
    """Нормаль поверхности в точке p — аналитически по типу (без (u,v)-конвенций)."""
    t = type(s).__name__
    if t == "PlaneSurface":
        return _vec3c(s.normal)
    if t == "CylinderSurface":
        ax = _vec3c(s.axis)
        al = ax.length()
        if al < 1e-12:
            return None
        ax = ax * (1.0 / al)
        o = _vec3c(s.origin)
        r = (p - o) - ax * ((p - o).dot(ax))
        return r if r.length() > 1e-12 else None
    if t == "SphereSurface":
        return p - _vec3c(s.center)
    return None
