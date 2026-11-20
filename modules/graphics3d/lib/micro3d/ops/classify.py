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
from ..geom.curve import (IntersectionCurve, _curve_winding_on_cylinder)
from ..geom.surface import (CylinderSurface, _same_surface, _surface_key, _surfaces_tangent_at)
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


def _check_curve_crosses_rim(body_a, body_b, tol=1e-6, *, h=None):
    """ЗАХОД 3 (п.2 + контракт п.5): кривая пересечения, ПЕРЕСЕКАЮЩАЯ ОБОД цилиндра (переходит
    с боковины на крышку), требует разрезки кривой по граням и вершины степени 3 на ободе.
    Машинерия открытых путей это в общем случае не проводит: замер показал, что до z=3.4 всё
    чисто (CSG 0/800), а с z=3.5 идут либо `NotImplementedError` из глубины imprint, либо
    МОЛЧАЛИВОЕ битое тело (free=1). Пока путь не реализован — честный отказ до мутации тел."""
    h = _builder_h(h)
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
            for of in oth_faces:
                with h.scope():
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
