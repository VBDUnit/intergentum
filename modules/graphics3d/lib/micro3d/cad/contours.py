# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""cad.contours — сборка контуров эскиза (ТЗ v2.1 §3.5).

Что делает:
- цепочки по совпадению концов с `tol_sketch`;
- незамкнутая цепочка → отказ с КООРДИНАТАМИ обоих концов зазора (не «что-то не так»);
- самопересечения и пересечения контуров между собой → отказ с точкой;
- вложенность: дерево границ из отрезков и дуг с чередованием материала и пустот;
- ориентация нормализуется знаком площади — разворачивает ядро, не пользователь.
"""
import math

from ..core.limits import _builder_h
from ..core.errors import UnsupportedError
from .sketch2d import Seg2, Arc2, Circle2
from .planar import bounds, signed_area, locate, contact


class Contour:
    """Замкнутая цепочка сущностей эскиза.

    `entities` — в порядке обхода; `reversed_flags[i]` — идти ли i-ю сущность задом наперёд.
    `holes` — вложенные контуры (заполняется при сборке дерева).
    """

    __slots__ = ("entities", "reversed_flags", "holes", "is_hole", "parent", "depth", "tol")

    def __init__(self, entities, reversed_flags, is_hole=False):
        self.entities = list(entities)
        self.reversed_flags = list(reversed_flags)
        self.holes = []
        self.is_hole = is_hole
        self.parent = None
        self.depth = 0
        self.tol = 0.

    def points(self, per_arc=24):
        """Полилиния для визуализации. Предикаты работают с исходными кривыми."""
        pts = []
        for e, rev in zip(self.entities, self.reversed_flags):
            n = 1 if isinstance(e, Seg2) else per_arc
            for i in range(n):
                t = i / float(n)
                pts.append(e.point(1.0 - t if rev else t))
        return pts

    def area(self):
        """Знаковая площадь: >0 — обход против часовой."""
        return signed_area(self.entities, self.reversed_flags)

    def reverse(self):
        self.entities.reverse()
        self.reversed_flags = [not r for r in reversed(self.reversed_flags)]

    def contains_point(self, pt, per_arc=24):
        """Точка внутри контура (чётно-нечётный тест луча)."""
        return locate(self.entities, pt, self.tol) > 0

    def contains_material(self, pt):
        inside = locate(self.entities, pt, self.tol)
        for hole in self.holes:
            other = locate(hole.entities, pt, self.tol)
            if not other:
                inside = 0
            elif other > 0:
                return False
        if not inside:
            raise UnsupportedError("profile selection point lies on a boundary",
                                   code="SELECTOR_AMBIGUOUS", hint="pick a point strictly inside the material")
        return inside > 0

    def is_closed_circle(self):
        return len(self.entities) == 1 and isinstance(self.entities[0], Circle2)

    def __repr__(self):
        return "Contour(%d entities, area=%.4g, holes=%d)" % (
            len(self.entities), self.area(), len(self.holes))


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def build_contours(sketch, h=None):
    """Material regions in input order. Odd levels bound voids of their direct parent."""
    h = _builder_h(h)
    h.stress()
    n = len(sketch.entities)
    h.bits_cost(n, 30)
    h.stress_amount(n+n*n/32.)
    h.charge(n*1792)
    tol = sketch.tol_sketch
    if not math.isfinite(tol) or tol <= 0:
        raise UnsupportedError("tol_sketch must be finite and positive",code="SKETCH_BAD_TOLERANCE")
    ents = sketch.real_entities()
    for e in ents:
        params = (*e.a,*e.b) if isinstance(e,Seg2) else (*e.c,e.r)
        if isinstance(e,Arc2):
            params += (e.a0, e.a1)
        if not all(map(math.isfinite,params)):
            raise UnsupportedError("sketch coordinates must be finite",code="SKETCH_BAD_ENTITY")
        if isinstance(e,Arc2) and abs(e.sweep()) >= math.tau:
            raise UnsupportedError("a single arc must span less than a turn",code="SKETCH_BAD_ENTITY",
                                   hint="use Circle2 for a full turn")
        if (e.r if isinstance(e,Circle2) else math.dist(*e.ends())) <= tol:
            raise UnsupportedError("sketch entity collapses at tolerance %g" % tol,code="SKETCH_BAD_ENTITY")
    if not ents:
        raise UnsupportedError(
            'sketch "%s" is empty: no entity outside construction' % sketch.name,
            code="CONTOURS_EMPTY",
            hint="add Seg2/Arc2/Circle2 or clear the construction flag")

    contours = []
    used = [False] * len(ents)

    # Все границы следуют порядку первых сущностей эскиза.
    for i, e in enumerate(ents):
        if isinstance(e, Circle2):
            contours.append(Contour([e], [False]))
            used[i] = True
            continue
        if used[i]:
            continue
        chain = [e]
        flags = [False]
        used[i] = True
        start = e.ends()[0]
        cur = e.ends()[1]
        while _dist(cur, start) > tol:
            nxt = None
            for j, c in enumerate(ents):
                if used[j] or isinstance(c, Circle2):
                    continue
                a, b = c.ends()
                if _dist(cur, a) <= tol:
                    nxt = (j, c, False, b)
                    break
                if _dist(cur, b) <= tol:
                    nxt = (j, c, True, a)
                    break
            if nxt is None:
                raise UnsupportedError(
                    'sketch "%s": the contour is not closed — gap between (%.6g, %.6g) and (%.6g, %.6g)'
                    % (sketch.name, cur[0], cur[1], start[0], start[1]),
                    code="SKETCH_OPEN",
                    hint="join the ends or increase tol_sketch (now %g)" % tol)
            j, c, rev, newend = nxt
            used[j] = True
            chain.append(c)
            flags.append(rev)
            cur = newend
        contours.append(Contour(chain, flags))

    _check_intersections(contours, sketch, h)
    return _build_tree(contours, sketch, h)


def _check_intersections(contours, sketch, h):
    # Only neighbours in the assembled cycle may share their common endpoint.
    boxes = []
    tol = sketch.tol_sketch
    for c in contours:
        for i,e in enumerate(c.entities):
            boxes.append((bounds(e), c, i, e))
    boxes.sort(key=lambda t: t[0][0])
    for k,((_,lo,right,hi),c,i,a) in enumerate(boxes):
        h.stress()
        for j in range(k+1,len(boxes)):
            (x,y,_,top),other,m,b = boxes[j]
            if x > right+tol:
                break
            if y > hi+tol or top < lo-tol:
                continue
            shared = []
            if c is other:
                if (i+1)%len(c.entities) == m:
                    shared.append(a.ends()[not c.reversed_flags[i]])
                if (m+1)%len(c.entities) == i:
                    shared.append(b.ends()[not c.reversed_flags[m]])
            p = contact(a,b,tol,shared)
            if p is not None:
                reason = "outline crosses itself or touches itself" if c is other else "boundaries intersect or touch"
                raise UnsupportedError(
                    'sketch "%s": %s near (%.8g, %.8g)' % (sketch.name,reason,*p),
                    code="SKETCH_SELF_INTERSECT",
                    hint="separate the curves by more than tol_sketch, including tangencies and overlaps")


def _build_tree(contours, sketch, h):
    # Once boundary contacts are excluded, one point on a *different* ring
    # classifies the entire ring. Its centroid could lie in a nested island.
    areas = [c.area() for c in contours]
    for i,c in enumerate(contours):
        h.stress()
        c.tol = sketch.tol_sketch
        if not math.isfinite(areas[i]) or abs(areas[i]) <= c.tol*c.tol:
            raise UnsupportedError("sketch loop has no resolved area",code="SKETCH_BAD_ENTITY")
        pt = c.entities[0].ends()[0]
        closest = math.inf
        for j,o in enumerate(contours):
            if i==j:
                continue
            side = locate(o.entities,pt,c.tol)
            if side == 0:
                raise UnsupportedError("ambiguous nesting at sketch tolerance",code="SKETCH_SELF_INTERSECT")
            if side > 0:
                c.depth += 1
                if abs(areas[j]) < closest:
                    closest = abs(areas[j])
                    c.parent = o
        c.is_hole = bool(c.depth%2)
        if (areas[i] < 0) != c.is_hole:
            c.reverse()
        if c.is_hole:
            c.parent.holes.append(c)
    for c in contours:
        if c.depth and (c.parent is None or c.depth != c.parent.depth+1):
            raise UnsupportedError("sketch nesting does not define a forest",code="SKETCH_SELF_INTERSECT")
    return [c for c in contours if not c.is_hole]
