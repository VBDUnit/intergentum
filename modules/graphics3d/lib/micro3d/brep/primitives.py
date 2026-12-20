# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""brep.primitives — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.limits import _Block, _builder_h
from ..core.errors import MalformedError
from .align import brep_align_geometry
from .euler import (lmef, lmev, mvfs, sweep_face)
from .topology import (BRep)
from ..core.linalg import (Vec3)
from ..geom.curve import (Circle, Line)
from ..geom.surface import (ConeSurface, CylinderSurface, PlaneSurface, SphereSurface)


def _ce_from(loop, vertex, orient=None):
    """Найти coedge петли, начинающийся в vertex (orient: True/False/None=любой)."""
    for ce in loop.coedges:
        if ce.start_vertex() is vertex:
            if orient is None or ce.orientation == orient:
                return ce
    return None


def _assign_plane_to_face(face):
    """Навесить PlaneSurface на грань по 3 вершинам её внешней петли (B-2.5 сборка примитивов)."""
    lp = face.outer_loop()
    if lp is None or len(lp.coedges) < 3:
        return
    pts = [ce.start_vertex().point for ce in lp.coedges]
    p0 = pts[0]
    for k in range(1, len(pts) - 1):
        a = pts[k] - p0; b = pts[k + 1] - p0
        n = a.cross(b)
        if n.length() > 1e-9:
            face.surface = PlaneSurface(origin=p0, normal=n * (1.0 / n.length()))
            return


def _align(brep):
    """S1: геометрия рёбер под I8 на выходе каждого примитива."""
    brep_align_geometry(brep)


def _fear_primitive(h, *dims):
    """Испугаться примитива ДО построения (канон §5). B-rep аналитический: у бокса всегда 8
    вершин, сегментов нет — величина КОНСТАНТНА. Опасность только в:
      • ЧАСТОТЕ — флуд примитивов в цикле процесса топит пол + упорство (§1, §2);
      • РАЗРЯДНОСТИ — размер может прийти гигантским int (`10**100000`): §14 велит гейтить
        по битам ДО арифметики (`w/2.0` на таком int — OverflowError, а сама ширина — бомба
        учёта);
      • БИТОМ ВХОДЕ — NaN/inf размера: это MalformedError, не гормон (§28 различимость).
    """
    h.stress()                                         # §1 пол + §2 упорство
    for d in dims:
        if isinstance(d, bool):
            raise MalformedError("primitive size — a number, not bool: %r" % (d,))
        if isinstance(d, int):
            h.bits_cost(d, 64)                         # §14: разрядность ДО арифметики
        try:
            fd = float(d)
        except (TypeError, ValueError, OverflowError):
            raise MalformedError("primitive size is not a number: %r" % (type(d).__name__,))
        if fd != fd or fd in (float("inf"), float("-inf")):
            raise MalformedError("primitive size must be finite")
    # B-rep примитива: вершины/рёбра/коэджи/грани — десятки объектов по ~200 байт (§16, вверх)
    h.charge(_PRIMITIVE_BYTES)


_PRIMITIVE_BYTES = 16384


def _built(brep, h):
    brep._storage = (_Block(_PRIMITIVE_BYTES),)
    h._retain(brep._storage, prepaid=_PRIMITIVE_BYTES)
    return brep


def make_box_brep(width=2.0, height=2.0, depth=2.0, h=None):
    """
    B-rep куб/блок через Euler-операторы (B-2.5, БЕЗ моста — честная топология). Ламина низа
    (mvfs+3×lmev+lmef) + sweep_face вверх. Грани — аналитические плоскости. V=8,E=12,F=6,χ=2.
    """
    h = _builder_h(h)                                  # §8/§20
    _fear_primitive(h, width, height, depth)

    hw = width / 2.0; hh = height / 2.0; hd = depth / 2.0
    solid, v1, face = mvfs((-hw, -hd, -hh))
    brep = BRep([solid])
    lp = face.loops[0]
    he = lp.coedges[0]
    lmev(he, he, (hw, -hd, -hh))
    v2 = _last_vertex(lp, (hw, -hd, -hh))
    lmev(_ce_from(lp, v2), _ce_from(lp, v2), (hw, hd, -hh))
    v3 = _last_vertex(lp, (hw, hd, -hh))
    lmev(_ce_from(lp, v3), _ce_from(lp, v3), (-hw, hd, -hh))
    v4 = _last_vertex(lp, (-hw, hd, -hh))
    lmef(_ce_from(lp, v4, True), _ce_from(lp, v1))
    sweep_face(face, (0, 0, height))
    for f in brep.faces():
        _assign_plane_to_face(f)
    _align(brep)
    return _built(brep, h)


def make_sphere_brep(radius=1.0, h=None):
    """
    B-rep сфера через Euler-операторы (B-2.5, Fable — 2 оператора). mvfs(южный полюс) +
    lmev(he,he, северный полюс). V=2,E=1,F=1,χ=2. Грань = ОДНА SphereSurface, ребро = seam-
    меридиан (полуокружность u=0). Полюса — сингулярные точки параметризации (просто вершины).
    """
    h = _builder_h(h)                                  # §8/§20
    _fear_primitive(h, radius)

    solid, v_south, face = mvfs((0, 0, -radius))
    brep = BRep([solid])
    he0 = face.loops[0].coedges[0]
    E1, v_north = lmev(he0, he0, (0, 0, radius))
    # геометрия: seam-меридиан (окружность в плоскости XZ, от южного до северного полюса)
    E1.curve = Circle((0, 0, 0), radius, Vec3(0, 1, 0), Vec3(0, 0, -1), Vec3(1, 0, 0))
    E1.flags.add("seam")
    face.surface = SphereSurface(center=(0, 0, 0), radius=radius)
    _align(brep)
    return _built(brep, h)


def make_cone_brep(radius=1.0, height=2.0, h=None):
    """
    B-rep конус через Euler-операторы (B-2.5, Fable — 3 оператора). mvfs(v1 на окружности) +
    lmef(he,he) окружность основания + lmev seam-образующая до апекса. V=2,E=2,F=2,χ=2.
    Боковина = ОДНА ConeSurface. В апексе ребра-окружности НЕТ (сингулярная точка).
    """
    h = _builder_h(h)                                  # §8/§20
    _fear_primitive(h, radius, height)

    p1 = (radius, 0.0, 0.0)
    apex = (0.0, 0.0, height)
    solid, v1, face = mvfs(p1)
    brep = BRep([solid])
    he0 = face.loops[0].coedges[0]
    f_base, E1 = lmef(he0, he0)                # окружность основания
    bok = face.loops[0]
    E2, v_apex = lmev(bok.coedges[0], bok.coedges[0], apex)   # seam-образующая до апекса
    # геометрия
    E1.curve = Circle((0, 0, 0), radius, Vec3(0, 0, 1), Vec3(1, 0, 0), Vec3(0, 1, 0))
    E1.t0 = 0.0; E1.t1 = 2 * math.pi
    E2.curve = Line(p1, apex)
    E2.flags.add("seam")
    for f in brep.faces():
        nc = len(f.outer_loop().coedges)
        if nc >= 3:
            f.surface = ConeSurface(origin=(0, 0, 0), axis=(0, 0, 1),
                                    radius1=radius, radius2=0.0, height=height)
        else:
            f.surface = PlaneSurface(origin=(0, 0, 0), normal=(0, 0, -1))
    _align(brep)
    return _built(brep, h)


def _last_vertex(loop, point, tol=1e-6):
    """Найти вершину петли по координате (для навигации сборки)."""
    for ce in loop.coedges:
        v = ce.start_vertex()
        if v is not None and (v.point - Vec3(*point)).length() < tol:
            return v
    return None


def make_cylinder_brep(radius=1.0, height=2.0, h=None):
    """
    B-rep цилиндр через Euler-операторы (B-2.5, БЕЗ моста — боковина = ОДНА аналитическая
    CylinderSurface, не 32 дощечки). Рецепт Fable (4 оператора с seam): mvfs + lmef(he,he)
    нижняя окружность + lmev seam-шов + lmef(he,he) верхняя окружность. V=2,E=3,F=3,χ=2.
    Замкнутое ребро-окружность = lmef(he,he) (пустая дуга → ребро v→v). Ось Z, основание z=0.
    """
    h = _builder_h(h)                                  # §8/§20
    _fear_primitive(h, radius, height)

    p1 = (radius, 0.0, 0.0)                    # точка на нижней окружности (seam)
    p2 = (radius, 0.0, height)                 # верх seam
    solid, v1, face = mvfs(p1)
    brep = BRep([solid])
    he0 = face.loops[0].coedges[0]
    f_bot, E1 = lmef(he0, he0)                 # нижняя окружность (боковина отделена)
    bok = face.loops[0]
    E2, v2 = lmev(bok.coedges[0], bok.coedges[0], p2)   # seam-шов вверх
    he_v2 = _ce_from(bok, v2)
    f_top, E3 = lmef(he_v2, he_v2)             # верхняя окружность
    # навеска аналитической геометрии
    axis = Vec3(0, 0, 1)
    u_dir = Vec3(1, 0, 0); v_dir = Vec3(0, 1, 0)
    E1.curve = Circle((0, 0, 0), radius, axis, u_dir, v_dir); E1.t0 = 0.0; E1.t1 = 2 * math.pi
    # ВЕРХНИЙ ОБОД — ОБРАТНЫЙ СМЫСЛ (S1, I9 «материал слева»): в петле боковины оба обода обходятся
    # коэджами True (+t); чтобы материал был слева, нижний идёт CCW вокруг +z, верхний — CW.
    # При одинаковом смысле петля боковины с рождения была наполовину против материала, и
    # каждый разрез наследовал это тем куском, которому доставался верхний обод (рука тройника).
    E3.curve = Circle((0, 0, height), radius, axis * -1.0, u_dir, v_dir * -1.0); E3.t0 = 0.0; E3.t1 = 2 * math.pi
    E2.curve = Line(p1, (0, 0, height))
    E2.flags.add("seam")
    # грани: боковина (4 coedge) = CylinderSurface; крышки (1 coedge) = Plane
    for f in brep.faces():
        nc = len(f.outer_loop().coedges)
        if nc >= 4:
            f.surface = CylinderSurface(origin=(0, 0, 0), axis=(0, 0, 1), radius=radius)
        else:
            z = f.outer_loop().coedges[0].start_vertex().point.z
            nrm = (0, 0, 1) if z > height / 2 else (0, 0, -1)
            f.surface = PlaneSurface(origin=(0, 0, z), normal=nrm)
    _align(brep)
    return _built(brep, h)
