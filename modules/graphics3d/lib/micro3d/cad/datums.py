# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""cad.datums — построения: точка, ось, плоскость (ТЗ v2.1 §3.1–3.3).

Три базовых типа определяются друг через друга, поэтому идут троицей. Построения ничего не
режут — они дают именованную ссылку, на которую опираются эскизы и операции.

Слой: `cad` не импортирует `scene`/`render` (ARCHITECTURE.md §1). Здесь — только core/geom/brep.
"""
import math

from ..core.errors import UnsupportedError
from ..core.linalg import Vec3


def _v(p):
    """Кортеж/Vec3 → Vec3."""
    return p if isinstance(p, Vec3) else Vec3(*p)


def _norm(v):
    L = v.length()
    if L < 1e-12:
        raise UnsupportedError("нулевой вектор направления",
                               code="DATUM_DEGENERATE",
                               hint="задайте две различные точки или ненулевое направление")
    return v * (1.0 / L)


def face_center(face):
    """Центр грани: у круглой (одно замкнутое ребро) — центр окружности, иначе среднее вершин.
    Общая опора для эскизов, отверстий и инструментов — чтобы (0,0) эскиза был в центре."""
    lp = face.outer_loop() if hasattr(face, "outer_loop") else None
    if lp is not None and len(lp.coedges) == 1:
        e = lp.coedges[0].edge
        c = getattr(getattr(e, "curve", None), "center", None)
        if c is not None:
            return _v(c)
    vs = [ce.start_vertex().point for l in getattr(face, "loops", ()) for ce in l.coedges]
    if not vs:
        return Vec3(0, 0, 0)
    n = float(len(vs))
    return Vec3(sum(v.x for v in vs) / n, sum(v.y for v in vs) / n, sum(v.z for v in vs) / n)


class WorkPoint:
    """Именованная точка (§3.1)."""

    __slots__ = ("name", "p")

    def __init__(self, name, p):
        self.name = name
        self.p = _v(p)

    def __repr__(self):
        return "WorkPoint(%s, (%.4g,%.4g,%.4g))" % (self.name, self.p.x, self.p.y, self.p.z)


class WorkAxis:
    """Именованная ось: точка + единичное направление (§3.2).

    Главный способ построения — `of_face` по цилиндрической грани: «ось отверстия», «ось вала».
    Используется Revolve, круговым массивом, плоскостями под углом.
    """

    __slots__ = ("name", "origin", "dir")

    def __init__(self, name, origin, direction):
        self.name = name
        self.origin = _v(origin)
        self.dir = _norm(_v(direction))

    def point_at(self, t):
        return self.origin + self.dir * float(t)

    def distance_to(self, p):
        """Расстояние от точки до оси."""
        d = _v(p) - self.origin
        return (d - self.dir * d.dot(self.dir)).length()

    def __repr__(self):
        return "WorkAxis(%s, o=(%.4g,%.4g,%.4g), d=(%.4g,%.4g,%.4g))" % (
            self.name, self.origin.x, self.origin.y, self.origin.z,
            self.dir.x, self.dir.y, self.dir.z)

    # ── способы построения ───────────────────────────────────────────────────
    @staticmethod
    def two_points(name, p1, p2):
        return WorkAxis(name, p1, _v(p2) - _v(p1))

    @staticmethod
    def of_face(name, face):
        """Ось цилиндрической/конической грани — из `surface.axis`."""
        s = getattr(face, "surface", None)
        ax = getattr(s, "axis", None)
        if ax is None:
            raise UnsupportedError(
                "ось грани: поверхность %s не имеет оси" % type(s).__name__,
                code="AXIS_NO_FACE_AXIS",
                hint="выберите цилиндрическую или коническую грань "
                     "(faces(surface=\"cylinder\"))")
        return WorkAxis(name, getattr(s, "origin", Vec3(0, 0, 0)), ax)

    @staticmethod
    def of_plane(name, plane, which="n"):
        """Ось плоскости: 'x' | 'y' | 'n'."""
        if which == "x":
            d = plane.xdir
        elif which == "y":
            d = plane.ydir()
        elif which == "n":
            d = plane.normal
        else:
            raise UnsupportedError("ось плоскости: неизвестное направление %r" % (which,),
                                   code="AXIS_BAD_DIRECTION",
                                   hint="допустимо: \"x\", \"y\", \"n\"")
        return WorkAxis(name, plane.origin, d)


class WorkPlane:
    """Именованная плоскость: origin + normal + xdir (§3.3).

    Имя `Plane` занято меш-примитивом — не пересекать (ТЗ §3.3).
    Локальные координаты эскиза: `to_world(u, v) = origin + xdir·u + ydir·v`.
    """

    __slots__ = ("name", "origin", "normal", "xdir")

    def __init__(self, name, origin, normal, xdir=None):
        self.name = name
        self.origin = _v(origin)
        self.normal = _norm(_v(normal))
        if xdir is None:
            # любой вектор, не параллельный нормали
            a = Vec3(1, 0, 0) if abs(self.normal.x) < 0.9 else Vec3(0, 1, 0)
            xdir = a - self.normal * a.dot(self.normal)
        x = _v(xdir)
        x = x - self.normal * x.dot(self.normal)      # спроецировать в плоскость
        self.xdir = _norm(x)

    def ydir(self):
        return self.normal.cross(self.xdir)

    def to_world(self, u, v):
        return self.origin + self.xdir * float(u) + self.ydir() * float(v)

    def to_local(self, p):
        """Точка мира → (u, v) в плоскости. Отклонение по нормали игнорируется."""
        d = _v(p) - self.origin
        return (d.dot(self.xdir), d.dot(self.ydir()))

    def distance(self, p):
        return (_v(p) - self.origin).dot(self.normal)

    def __repr__(self):
        return "WorkPlane(%s, o=(%.4g,%.4g,%.4g), n=(%.4g,%.4g,%.4g))" % (
            self.name, self.origin.x, self.origin.y, self.origin.z,
            self.normal.x, self.normal.y, self.normal.z)

    # ── способы построения ───────────────────────────────────────────────────
    @staticmethod
    def offset(name, base, d):
        """Параллельно базовой плоскости со смещением по её нормали (самое частое)."""
        return WorkPlane(name, base.origin + base.normal * float(d), base.normal, base.xdir)

    @staticmethod
    def from_face(name, face, xdir=None):
        """Плоскость плоской грани; origin — центр грани."""
        s = getattr(face, "surface", None)
        n = getattr(s, "normal", None)
        if n is None:
            raise UnsupportedError(
                "плоскость грани: поверхность %s не плоская" % type(s).__name__,
                code="SKETCH_PLANE_NOT_PLANAR",
                hint="выберите плоскую грань (faces(surface=\"plane\")) или задайте PlaneFeature")
        # НАЧАЛО КООРДИНАТ ЭСКИЗА — ЦЕНТР ГРАНИ, а не `surface.origin`: origin поверхности это
        # ПРОИЗВОЛЬНАЯ точка её плоскости (у грани от выдавливания это угол или точка обода).
        # Иначе (0,0) эскиза оказывается на краю грани и всё построенное уезжает — так бобышка
        # на вертикальной полке уехала на z=50 вместо центра. Тот же класс дефекта, что
        # чинился в Hole и в sweep: ОПОРНЫЕ ДАННЫЕ ГРАНИ при верной топологии.
        # НАРУЖНАЯ нормаль грани = хранимая × orientation (S3: ориентация ставится флагом по
        # определению, хранимая нормаль поверхности не переворачивается)
        nv = n if hasattr(n, "x") else Vec3(*n)
        if not getattr(face, "orientation", True):
            nv = nv * -1.0
        return WorkPlane(name, face_center(face), nv, xdir)

    @staticmethod
    def three_points(name, p1, p2, p3):
        a, b, c = _v(p1), _v(p2), _v(p3)
        n = (b - a).cross(c - a)
        if n.length() < 1e-12:
            raise UnsupportedError("три точки коллинеарны — плоскость не определена",
                                   code="DATUM_DEGENERATE",
                                   hint="возьмите точки, не лежащие на одной прямой")
        return WorkPlane(name, a, n, b - a)

    @staticmethod
    def axis_point(name, axis, point):
        """Плоскость, содержащая ось и точку."""
        d = _v(point) - axis.origin
        n = axis.dir.cross(d)
        if n.length() < 1e-12:
            raise UnsupportedError("точка лежит на оси — плоскость не определена",
                                   code="DATUM_DEGENERATE",
                                   hint="возьмите точку вне оси")
        return WorkPlane(name, axis.origin, n, axis.dir)

    @staticmethod
    def axis_angle(name, axis, base_plane, deg):
        """Плоскость через ось, повёрнутая относительно базовой на угол."""
        a = math.radians(float(deg))
        n0 = base_plane.normal
        k = axis.dir
        # Родригес: поворот нормали вокруг оси
        n = n0 * math.cos(a) + k.cross(n0) * math.sin(a) + k * (k.dot(n0) * (1.0 - math.cos(a)))
        return WorkPlane(name, axis.origin, n, axis.dir)


def origin_planes():
    """Родные XY/XZ/YZ, которые есть у любого тела с рождения (§3.3)."""
    return {
        "XY": WorkPlane("XY", Vec3(0, 0, 0), Vec3(0, 0, 1), Vec3(1, 0, 0)),
        "XZ": WorkPlane("XZ", Vec3(0, 0, 0), Vec3(0, -1, 0), Vec3(1, 0, 0)),
        "YZ": WorkPlane("YZ", Vec3(0, 0, 0), Vec3(1, 0, 0), Vec3(0, 1, 0)),
    }
