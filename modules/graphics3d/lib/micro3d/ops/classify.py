# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ops.classify — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..brep.query import (_face_representative_point, _point_in_brep_solid, _point_in_trimmed_face, _point_on_face_boundary)
from ..core.constants import (_PMC_OUT)
from ..core.errors import (UnsupportedError, CoreGapError)
from ..core.limits import _builder_h
from ..core.linalg import (_vec3c)
from ..geom.conic import (_CONIC_LINE, _CONIC_POINT)
from ..geom.curve import (Circle, IntersectionCurve, Line, _curve_winding_on_cylinder)
from ..geom.surface import (ConeSurface, CylinderSurface, _same_surface, _surface_key, _surfaces_tangent_at)
from ..mesh.boolean_quadric import (_point_in_quadric_body)
from .imprint import (_circle_seam_point)


ALLOW_RIM_CROSSING = False   # S6+ эксперимент: пустить кривую через обод общим путём открытых сегментов


def _classify_brep_face(face, other_body_quadrics, tol=1e-6):
    """Классифицировать грань B-rep относительно другого тела (B-3.3): IN/OUT/ON по
    представительной точке (PMC через знаки implicit — из C-4)."""
    p = _face_representative_point(face)
    if p is None:
        return _PMC_OUT
    return _point_in_quadric_body(p, other_body_quadrics, tol)


def _brep_body_quadrics(brep):
    """
    Извлечь уникальные аналитические поверхности граней тела (для PMC-классификации, этап 3.5.1).
    Нормали должны смотреть НАРУЖУ тела. Для выпуклых тел (Box/Cylinder/Sphere/Cone) даёт
    пересечение полупространств. ВРЕМЕННО: заменится ray casting (3.5.3) для невыпуклых тел.
    """
    quads = []
    seen = []
    for f in brep.faces():
        s = f.surface
        if s is None:
            continue
        # уникальность по типу+ключевым параметрам
        key = _surface_key(s)
        if key in seen:
            continue
        seen.append(key)
        quads.append(s)
    return quads


def _classify_face_vs_body(face, other_body, tol=1e-6, *, h=None):
    """Классификация грани относительно ДРУГОГО ТЕЛА через ray casting (B-3.5.3): рабоче и для
    невыпуклых тел (повторная резка). Представительная точка → _point_in_brep_solid."""
    h = _builder_h(h)
    h.stress()
    # The boundary test and each of the fixed recast directions can visit every face.
    for solid in other_body.solids:
        for shell in solid.shells:
            h.stress_amount(len(shell.faces) * 10)
    p = _face_representative_point(face)
    if p is None:
        raise CoreGapError(
            "brep_boolean: no representative point of the face found (candidates fail the trimmed test) — "
            "refusing honestly instead of a false classification")
    return _point_in_brep_solid(p, other_body, tol)


def _check_degenerate_pairs(faces_a, faces_b, tol=1e-6, *, h=None):
    """ЗАХОД 3 (пп. 3,4): детект вырождений ДО imprint. Вырождение — конфигурация, где нет
    однозначного манифолдного результата даже при бесконечной точности. Не обрабатываем —
    честно отказываем с человеческим текстом и подсказкой, что сделать пользователю.
    Проверяется: (а) совпадающие поверхности с перекрывающимися областями; (б) касание
    поверхностей (нормали коллинеарны в точке кривой пересечения)."""
    h = _builder_h(h)
    h.stress()
    for fa in faces_a:
        for fb in faces_b:
            desc = _same_surface(fa.surface, fb.surface, tol)
            if desc is None:
                continue
            # перекрываются ли ОБЛАСТИ граней (иначе это просто соосные, но разнесённые куски)
            overlap = False
            for src, dst in ((fa, fb), (fb, fa)):
                try:
                    p = _face_representative_point(src)
                except (UnsupportedError, ArithmeticError, ValueError):
                    p = None
                if p is not None and _point_in_trimmed_face(p, dst, max(tol, 1e-5)):
                    overlap = True
                    break
            if overlap:
                raise UnsupportedError(
                    "brep_boolean: the faces lie on the same surface (%s) and overlap — coincident faces are not "
                    "supported. Move one of the bodies by >=0.01 or change a size to get an overlap." % (desc,))
    # касание: ищем точку, где нормали коллинеарны, на кривой пересечения
    for fa in faces_a:
        for fb in faces_b:
            with h.scope():
                try:
                    curves = fa.surface.intersect(fb.surface, h=h)
                except (UnsupportedError, ArithmeticError, ValueError):
                    continue
                for cu in curves or ():
                    pts = []
                    sf = getattr(cu, "sample_full", None)
                    if callable(sf):
                        try:
                            pts = [p for p in sf(24) if p is not None]
                        except (UnsupportedError, ArithmeticError, ValueError):
                            pts = []
                    if not pts:
                        k = getattr(cu, "kind", None)
                        if k == _CONIC_POINT:
                            c = getattr(cu, "point", None)
                            pts = [_vec3c(c)] if c is not None and not callable(c) else []
                        elif k == _CONIC_LINE:
                            # прямая: у касающихся цилиндров пересечение вырождается именно в неё
                            o = getattr(cu, "point", None)
                            d = getattr(cu, "direction", None)
                            if o is not None and d is not None and not callable(o):
                                o = _vec3c(o); d = _vec3c(d)
                                pts = [o + d * s for s in (-1.0, 0.0, 1.0)]
                            else:
                                ln = getattr(cu, "lines", None)
                                if ln:
                                    pts = list(ln[:: max(1, len(ln) // 8)])
                    for p in pts:
                        if not (_point_in_trimmed_face(p, fa, max(tol, 1e-5))
                                and _point_in_trimmed_face(p, fb, max(tol, 1e-5))):
                            continue
                        if _surfaces_tangent_at(fa.surface, fb.surface, p, tol):
                            raise UnsupportedError(
                                "brep_boolean: the surfaces TOUCH at point (%.4g,%.4g,%.4g) — touching is not supported (no manifold "
                                "result). Move one of the bodies by >=0.01 or change the radius."
                                % (p.x, p.y, p.z))
                curves = cu = sf = pts = None


def _check_seam_conflict(body_a, body_b, tol=1e-6, *, h=None):
    """ЗАХОД 3 (п.1, «избегать, а не поддерживать»): у маршированной ЗАМКНУТОЙ петли разбиение
    на дуги задаётся двумя путями — кольцевым (режет в t=0 и t=0.5) и seam-путём (режет ШВОМ
    тела). Совпадают они, только когда шов приходит в t≈0 или t≈0.5; иначе куски рёбер на телах
    разные, sew их не парит и получается НЕМАНИФОЛДНОЕ тело (замер: шов под 45° → 8 свободных
    рёбер). Перепараметризация шва вне скоупа — честный отказ с подсказкой пользователю."""
    h = _builder_h(h)
    h.stress()
    fa_list = [f for f in body_a.faces()
               if f.surface is not None and isinstance(f.surface, CylinderSurface)]
    fb_list = [f for f in body_b.faces()
               if f.surface is not None and isinstance(f.surface, CylinderSurface)]
    for fa in fa_list:
        for fb in fb_list:
            with h.scope():
                try:
                    curves = fa.surface.intersect(fb.surface, h=h)
                except (UnsupportedError, ArithmeticError, ValueError):
                    continue
                for cu in curves or ():
                    if not isinstance(cu, IntersectionCurve) or not cu.is_closed():
                        continue
                    for own_surf, own_body in ((fa.surface, body_a), (fb.surface, body_b)):
                        try:
                            w = _curve_winding_on_cylinder(cu, own_surf)
                        except (UnsupportedError, ArithmeticError, ValueError):
                            continue
                        if abs(w) < 0.5:
                            continue          # на этом теле петля — дырка, режется кольцевым путём
                        try:
                            seed = _circle_seam_point(cu, own_body)
                        except (UnsupportedError, ArithmeticError, ValueError):
                            seed = None
                        if seed is None:
                            continue
                        try:
                            ts = cu.param_of_point(seed) % 1.0
                        except (UnsupportedError, ArithmeticError, ValueError):
                            continue
                        if min(min(ts, 1.0 - ts), abs(ts - 0.5)) > 1e-4:
                            raise UnsupportedError(
                                "brep_boolean: the cylinder seam meets the intersection curve at t=%.3f, while the curve is split on "
                                "the other body at t=0/0.5 — edge pieces will not match and the result will be non-manifold. Rotate "
                                "this body about ITS OWN axis so that the seam faces along the line of centers (for a tube along X "
                                "crossing a tube along Z — seam in the XZ plane)." % (ts,))
                curves = cu = None


def _rimmed_side_bounds(face, tol, h):
    """Bound a whole cylindrical or conical band with two full rims and one seam."""
    surface = face.surface
    if not isinstance(surface, (CylinderSurface, ConeSurface)) or len(face.loops) != 1:
        return None
    loop = face.loops[0]
    if not loop.is_outer or len(loop.coedges) != 4:
        return None
    h.stress()
    rims = []
    seams = []
    for index, coedge in enumerate(loop.coedges):
        edge = coedge.edge
        if edge is None:
            return None
        start, end = (edge.v_start, edge.v_end) if coedge.orientation else (edge.v_end, edge.v_start)
        if (coedge.start_vertex() is not start
                or loop.coedges[(index + 1) % 4].start_vertex() is not end):
            return None
        if isinstance(edge.curve, Circle):
            rims.append(edge)
        elif isinstance(edge.curve, Line):
            seams.append(coedge)
        else:
            return None
    if len(rims) != 2 or len(seams) != 2 or rims[0] is rims[1]:
        return None
    seam_a, seam_b = seams
    seam = seam_a.edge
    if (seam_b.edge is not seam or seam_a.orientation == seam_b.orientation
            or seam.v_start is seam.v_end or seam.v_start is None or seam.v_end is None):
        return None

    axis = surface.axis
    axis_sq = axis.dot(axis)
    if not math.isclose(axis_sq, 1.0, rel_tol=0.0, abs_tol=1e-12):
        return None
    pad = max(tol, 1e-4, seam.tol, seam.v_start.tol, seam.v_end.tol,
              *(edge.tol for edge in rims))
    # Keep axial projection and coordinate subtraction conservative at large offsets.
    coordinate_scale = max(abs(value) for point in (
        surface.origin, seam.curve.origin, rims[0].curve.center, rims[1].curve.center)
        for value in point)
    pad += 64 * math.ulp(max(coordinate_scale, abs(seam.t0), abs(seam.t1)))
    if not math.isfinite(pad):
        return None
    if isinstance(surface, CylinderSurface):
        base_radius, slope = surface.radius, 0.0
    else:
        if not math.isfinite(surface.height) or surface.height == 0.0:
            return None
        base_radius = surface.radius1
        slope = (surface.radius2 - base_radius) / surface.height

    axial_bounds = []
    for edge in rims:
        circle = edge.curve
        if (edge.v_start is not edge.v_end
                or edge.v_start not in (seam.v_start, seam.v_end)
                or not abs(abs(edge.t1 - edge.t0) - math.tau) <= 1e-12):
            return None
        delta = circle.center - surface.origin
        height = delta.dot(axis) / axis_sq
        spread = circle.radius * math.hypot(circle.u_dir.dot(axis), circle.v_dir.dot(axis)) / axis_sq
        radius = base_radius + slope * height
        if (not radius > 0.0 or not circle.radius > 0.0 or not spread <= pad
                or not (delta - axis * height).length() <= pad
                or not abs(radius - circle.radius) <= pad):
            return None
        axial_bounds.append((height - spread, height + spread))
    (lo_a, hi_a), (lo_b, hi_b) = axial_bounds
    if rims[0].v_start is rims[1].v_start or max(lo_a, lo_b) - min(hi_a, hi_b) <= pad:
        return None

    # A straight seam has no interior axial extrema. Include its actual trimmed
    # endpoints along with the two circles when bounding the axial interval.
    for t in (seam.t0, seam.t1):
        height = (seam.curve.point(t) - surface.origin).dot(axis) / axis_sq
        if not math.isfinite(height):
            return None
        axial_bounds.append((height, height))
    lo = min(a for a, _ in axial_bounds) - pad
    hi = max(b for _, b in axial_bounds) + pad
    radius_lo, radius_hi = base_radius + slope * lo, base_radius + slope * hi
    if not (radius_lo > 0.0 and radius_hi > 0.0):
        return None

    # Axial extrema of the bounded trim lie on its boundary. Over that interval
    # the side is linear in height at each angle, so its coordinate extrema
    # lie on the two end cross-sections.
    u_dir, v_dir = surface.frame()
    lower, upper = [], []
    for c_lo, c_hi, u, v in zip(surface.origin + axis * lo, surface.origin + axis * hi,
                                u_dir, v_dir):
        radial = math.hypot(u, v)
        d_lo, d_hi = radius_lo * radial, radius_hi * radial
        if not all(math.isfinite(x) for x in (c_lo, c_hi, d_lo, d_hi)):
            return None
        rounding = 64 * math.ulp(max(abs(c_lo), abs(c_hi), d_lo, d_hi,
                                     coordinate_scale, abs(lo), abs(hi),
                                     abs(base_radius), abs(slope * lo), abs(slope * hi)))
        lower.append(min(c_lo - d_lo, c_hi - d_hi) - pad - rounding)
        upper.append(max(c_lo + d_lo, c_hi + d_hi) + pad + rounding)
    return lower, upper


def _check_curve_crosses_rim(body_a, body_b, tol=1e-6, *, h=None):
    """ЗАХОД 3 (п.2 + контракт п.5): кривая пересечения, ПЕРЕСЕКАЮЩАЯ ОБОД цилиндра (переходит
    с боковины на крышку), требует разрезки кривой по граням и вершины степени 3 на ободе.
    Машинерия открытых путей это в общем случае не проводит: замер показал, что до z=3.4 всё
    чисто (CSG 0/800), а с z=3.5 идут либо `NotImplementedError` из глубины imprint, либо
    МОЛЧАЛИВОЕ битое тело (free=1). Пока путь не реализован — честный отказ до мутации тел."""
    h = _builder_h(h)
    with h.scope():
        h.charge(4096)  # two face boxes and fixed-size analytic scratch space
        _check_curve_crosses_rim_scoped(body_a, body_b, tol, h)


def _check_curve_crosses_rim_scoped(body_a, body_b, tol, h):
    h.stress()
    for own, other in ((body_a, body_b), (body_b, body_a)):
        cyl_faces = [f for f in own.faces()
                     if f.surface is not None and isinstance(f.surface, CylinderSurface)]
        oth_faces = [f for f in other.faces() if f.surface is not None]
        for cf in cyl_faces:
            surf = cf.surface
            ax = _vec3c(surf.axis)
            al = ax.length()
            if al < 1e-12:
                continue
            ax = ax * (1.0 / al)
            o = _vec3c(surf.origin)
            # осевой диапазон грани = положение ободов
            hs = []
            for lp in cf.loops:
                for ce in lp.coedges:
                    v = ce.start_vertex()
                    if v is not None:
                        hs.append((v.point - o).dot(ax))
            if not hs:
                continue
            lo, hi = min(hs), max(hs)
            bounds = _rimmed_side_bounds(cf, tol, h)
            if bounds is not None:
                h.stress_amount(len(oth_faces))
            for of in oth_faces:
                with h.scope():
                    if bounds is not None:
                        other_bounds = _rimmed_side_bounds(of, tol, h)
                        if other_bounds is not None and any(
                                hi_a < lo_b or hi_b < lo_a
                                for lo_a, hi_a, lo_b, hi_b in zip(*bounds, *other_bounds)):
                            continue
                    try:
                        curves = surf.intersect(of.surface, h=h)
                    except (UnsupportedError, ArithmeticError, ValueError):
                        continue
                    for cu in curves or ():
                        sf = getattr(cu, "sample_full", None)
                        if not callable(sf):
                            continue
                        try:
                            pts = [p for p in sf(64) if p is not None]
                        except (UnsupportedError, ArithmeticError, ValueError):
                            continue
                        if not pts:
                            continue
                        # кривая интересна, только если реально лежит на этой грани (хоть частью)
                        if not any(_point_in_trimmed_face(p, cf, max(tol, 1e-5))
                                   or _point_on_face_boundary(cf, p, max(tol, 1e-4)) for p in pts):
                            continue
                        us = [(p - o).dot(ax) for p in pts]
                        umin, umax = min(us), max(us)
                        # зона обода: не только пересечение, но и КАСАНИЕ края (там imprint уже
                        # не строит путь — падает «грань для пути не найдена»). Порог берём от
                        # размера кривой, а не абсолютный: у касания запас должен быть заметным.
                        span = max(umax - umin, 1e-9)
                        # СТРОГОЕ пересечение обода: часть кривой внутри осевого окна грани,
                        # часть — снаружи. Прежнее условие ловило и «кривая просто близко к
                        # ободу», из-за чего отказ получали ЛЕГИТИМНЫЕ операции (конический
                        # инструмент внутри боковины, фаска). Касание края само по себе не
                        # повод для отказа — imprint падает не на нём, а на переходе через обод.
                        rim = max(max(tol, 1e-6) * 10, span * 0.02)
                        crosses_lo = (umin < lo - rim) and (umax > lo + rim)
                        crosses_hi = (umin < hi - rim) and (umax > hi + rim)
                        if (crosses_lo or crosses_hi) and not ALLOW_RIM_CROSSING:
                            raise UnsupportedError(
                                "brep_boolean: the intersection curve touches the cylinder RIM (curve axial range [%.4g..%.4g] with "
                                "rims %.4g/%.4g) — a curve passing from the side to the cap is not supported. Move the body along "
                                "the axis so that the intersection lies entirely on the side, or make the cylinder longer." % (umin, umax, lo, hi))
                    curves = cu = sf = pts = us = None
