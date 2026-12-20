# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""A finite monotone branch of an implicit section, before B-rep assembly.

The parameter is the affine fraction of the interval between two algebraic
sweep levels. No chord or angular seam participates in root selection.
"""
import math
from fractions import Fraction as Q

from ..core.errors import CoreGapError, MalformedError
from ..core.limits import _builder_h
from ..core.linalg import Vec3
from .curve import Curve
from ._exact import Root, require, width
from ._projection import Ring, View
from .implicit import AXES, ZERO, _number, _values, _width
from .quadric_graph import SectionGraph, _enclose, _plus, _times, point_box


def _constant(v):
    return v, v


def _scale(a, k):
    return _times(a, (k, k))


def _minus(a, b):
    return a[0]-b[1], a[1]-b[0]


def _divide(a, b):
    if b[0] <= 0 <= b[1]:
        raise _Refine
    return _times(a, (Q(1, b[1]), Q(1, b[0])))


class _Refine(Exception):
    """An interval still straddles a pole or a projection barrier."""


def _precise(box, tol):
    return all(hi-lo <= tol for lo, hi in box)


def _mid(a):
    return Q(a[0]+a[1], 2)


def _charge(h, boxes):
    h.charge(sum(512+_width(pair)//3 for box in boxes for pair in box))


def _numeric(box, tol):
    """Refuse the float conversion if the requested world resolution is lost."""
    values = []
    for lo, hi in box:
        try:
            v = float(_mid((lo, hi)))
        except OverflowError:
            v = math.inf
        if not math.isfinite(v) or max(Q(v)-lo, hi-Q(v)) > tol:
            raise CoreGapError("insufficient world-coordinate precision", code="SECTION_PRECISION",
                               hint="Move the model origin closer or use the rational coordinate box.")
        values.append(v)
    return Vec3(*values)


def _roots(ar, g, arc):
    return tuple(g.events[i].root(ar) for i in (arc.start[0], arc.end[0]))


def _refine(ar, root, delta):
    while root.b-root.a > delta:
        root.refine()
    return root.a, root.b


def _blend(a, b, t):
    return _plus(_scale(a, 1-t), _scale(b, t))


def _view(ar, g):
    data = ar.eliminate(*g.carriers, g.frame, g.k)
    require(data and data[0], "missing finite projection")
    return View(ar, g.frame, g.k, data)


def _fiber(view, arc, x):
    """Root order is valid on this open slab, including persistent tangencies."""
    ar = view.ar
    roots = ar.roots(ar.evaluate_x(view.r, x))
    require(arc.order < len(roots), "missing branch at sweep coordinate")
    t = roots[arc.order]
    _, _, alt = view.lift(x, t)
    return t, alt


def _recover(g, x, t, z):
    a, b = g.frame
    y = _minus(t, _scale(z, g.k))
    p = _plus(x, _plus(_scale(y, a), _scale(z, b))), y, z
    return tuple(_plus(_constant(o), _scale(q, g.scale)) for o, q in zip(g.origin, p))


def _partial(p, axis):
    if axis:
        return tuple(tuple(i*v for v in row) for i, row in enumerate(p) if i)
    return tuple(tuple(i*v for i, v in enumerate(row) if i) for row in p)


def _jet(p, x, t, dt, ddt):
    """Value, first and second total derivative with respect to sweep x."""
    def value(q):
        return _enclose(q, x, t)

    dx, dy = _partial(p, 0), _partial(p, 1)
    first = _plus(value(dx), _times(dt, value(dy)))
    second = _plus(value(_partial(dx, 0)), _scale(_times(dt, value(_partial(dx, 1))), 2))
    second = _plus(second, _times(_times(dt, dt), value(_partial(dy, 1))))
    return value(p), first, _plus(second, _times(ddt, value(dy)))


def _derivatives(g, view, arc, x, t, z, u, v, span):
    # Differentiate the reduced local equation. On a multiplicity-m branch
    # the (m-1)th t derivative has a simple root, even if grad F x grad G = 0.
    ar = view.ar
    ar.batch(1024, 12*(_width(x+t+span)+max(map(width, view.r))), slots=192)
    p = view.r
    for _ in range(arc.multiplicity-1):
        p = _partial(p, 1)
    dp = _enclose(_partial(p, 1), x, t)
    dt = _divide(_scale(_enclose(_partial(p, 0), x, t), -1), dp)
    ddt = _divide(_scale(_jet(p, x, t, dt, (0, 0))[2], -1), dp)
    den, du, ddu = _jet(u, x, t, dt, ddt)
    _, dv, ddv = _jet(v, x, t, dt, ddt)
    dz = _divide(_scale(_plus(dv, _times(z, du)), -1), den)
    ddz = _divide(_scale(_plus(_plus(ddv, _times(z, ddu)), _scale(_times(du, dz), 2)), -1), den)

    def world(dx, dt, dz, factor):
        a, b = g.frame
        dy = _minus(dt, _scale(dz, g.k))
        dx = _plus(dx, _plus(_scale(dy, a), _scale(dz, b)))
        return tuple(_times(q, _scale(factor, g.scale)) for q in (dx, dy, dz))

    return world((1, 1), dt, dz, span), world((0, 0), ddt, ddz, _times(span, span))


def _barriers(view, sweep, t):
    return all(view.ar.separates(view.at_cut(q), *sweep) for q in t)


def _evaluate(ar, g, arc, s, tol, derivatives):
    """Certify a point with irrational end parameters by enclosing its fiber.

    An isolated root at one rational x is followed only across a strip whose
    two horizontal boundaries the eliminant provably never touches.
    """
    left, right = _roots(ar, g, arc)
    view = _view(ar, g)
    ar.batch(24, _width((tol, s, g.scale))*4)
    step = min(Q(1, 8), tol/g.scale/16)
    while True:
        ar.batch(32, 8*_width((step, s, left.a, left.b, right.a, right.b)))
        limit = step**(arc.multiplicity+1)/16
        a, b = _refine(ar, left, limit), _refine(ar, right, limit)
        x = _blend(a, b, s)
        if a[1] < x[0] and x[1] < b[0]:
            with ar.h.scope():
                # Keep per-attempt memory separate from the persistent endpoint isolators.
                trial = Ring(ar.h)
                local = View(trial, g.frame, g.k, (view.r, view.u, view.v, view.other))
                root, alt = _fiber(local, arc, _mid(x))
                lo, hi = _refine(trial, root, step)
                t = lo-step, hi+step
                u, v = local.other if alt else (local.u, local.v)
                trial.batch(256, 8*(_width(x+t)+max(map(width, local.r))))
                try:
                    z = _divide(_scale(_enclose(v, x, t), -1), _enclose(u, x, t))
                    point = _recover(g, x, t, z)
                    if _precise(point, tol) and _barriers(local, x, t):
                        # For a persistent double lift U vanishes on the whole
                        # branch. Rule out an isolated zero before using -B/2A.
                        if alt and not trial.separates(local.drop(local.u), *x):
                            raise _Refine
                        boxes = (point,)
                        if derivatives:
                            boxes += _derivatives(g, local, arc, x, t, z, u, v, _minus(b, a))
                        if all(_precise(box, tol) for box in boxes):
                            return boxes
                except _Refine:
                    pass
        step /= 16


def _endpoint(ar, g, arc, end, tol):
    """The sweep derivative may not exist at a fold. Never substitute a secant."""
    left, right = _roots(ar, g, arc)
    view = _view(ar, g)
    sample = Root(ar, ar.squarefree(ar.evaluate_x(view.r, arc.x)), *arc.t_bounds)
    _, _, alt = view.lift(arc.x, sample)
    u, v = view.other if alt else (view.u, view.v)
    step = min(Q(1, 16), tol/16)
    while True:
        ar.batch(256, 8*_width((step, g.scale)+g.origin))
        a, b = _refine(ar, left, step), _refine(ar, right, step)
        with ar.h.scope():
            box = point_box(g, end, tolerance=step*g.scale, h=ar.h)
            y, z = (_scale(_minus(pair, (o, o)), 1/g.scale)
                    for pair, o in zip(box[1:], g.origin[1:]))
            t = _plus(y, _scale(z, g.k))
            try:
                local = View(Ring(ar.h), g.frame, g.k, (view.r, view.u, view.v, view.other))
                ds = _derivatives(g, local, arc,
                                  a if end == arc.start else b, t, z, u, v, _minus(b, a))
            except _Refine:
                raise CoreGapError("endpoint projection is singular or unresolved at this precision",
                                   code="SECTION_ENDPOINT",
                                   hint="Use an adjacent regular chart or a one-sided local link.") from None
            if all(_precise(row, tol) for row in (box, *ds)):
                return (box, *ds)
        step /= 16


def _envelope(ar, g, arc, start, end):
    """Bound the *whole* arc interval via two independent finite projections.

    A barrier is valid across changes in lift denominator, rank drops and
    endpoints. Widen it until the exact interval test excludes all zeros.
    """
    left, right = _roots(ar, g, arc)
    ar.batch(64, 4*_width((start, end, left.a, right.b)))
    while left.b >= right.a:
        left.refine()
        right.refine()
    delta = (right.a-left.b)/128
    a, b = _refine(ar, left, delta), _refine(ar, right, delta)
    sweep = _blend(a, b, start)[0], _blend(a, b, end)[1]
    # The sample and both limits must belong to the certified strip.
    x = _mid(_blend(a, b, (start+end)/2))
    x = max(a[1], min(x, b[0]))
    sweep = min(sweep[0], x), max(sweep[1], x)
    view = _view(ar, g)
    root, alt = _fiber(view, arc, x)
    u, v = view.other if alt else (view.u, view.v)
    while True:
        ar.batch(160, 8*(_width((root.a, root.b, x))+max(map(width, view.r))))
        t = _refine(ar, root, delta)
        try:
            z = _divide(_scale(_enclose(v, (x, x), t), -1), _enclose(u, (x, x), t))
            break
        except _Refine:
            root.refine()

    def strip(projection, seed):
        gap = delta
        while True:
            ar.batch(16, 2*_width(seed+(gap,)))
            interval = seed[0]-gap, seed[1]+gap
            if _barriers(projection, sweep, interval):
                return interval
            gap *= 2

    first = strip(view, t)
    for k in (0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5):
        if k == g.k:
            continue
        data = ar.eliminate(*g.carriers, g.frame, k)
        if data and len(data[0]) > 1 and len(data[0][-1]) == 1:
            second = strip(View(ar, g.frame, k, data), _plus(t, _scale(z, k-g.k)))
            return _recover(g, sweep, first, _scale(_minus(second, first), Q(1, k-g.k)))
    require(False, "no independent bounding projection")


def _parameter(ar, g, arc, point, tol):
    a, b = g.frame
    ar.batch(96, 6*_width(point+g.origin+(g.scale, tol)))
    p = tuple((w-o)/g.scale for w, o in zip(point, g.origin))
    x = p[0]-a*p[1]-b*p[2]
    left, right = _roots(ar, g, arc)
    delta = tol/(64*g.scale*(1+abs(a)+abs(b)))
    while True:
        ar.batch(32, 4*_width((delta, left.a, right.b)))
        lo, hi = _refine(ar, left, delta), _refine(ar, right, delta)
        if x < lo[0]-tol*(1+abs(a)+abs(b))/g.scale or x > hi[1]+tol*(1+abs(a)+abs(b))/g.scale:
            return None
        if lo[1] < hi[0] and delta < (hi[0]-lo[1])/(1 << 60):
            return min(Q(1), max(Q(0), (x-_mid(lo))/(_mid(hi)-_mid(lo))))
        delta = min(delta/16, (hi[0]-lo[1])/(1 << 64)) if lo[1] < hi[0] else delta/16


class SectionCurve(Curve):
    """Finite branch with parameter in [0,1], shared by both face uses.

    A parameter belongs to this partition only. The graph and arc together,
    never a root number alone, identify the carrier. Evaluation uses the
    current caller, independently of construction or restoration.
    """
    __slots__ = ("graph", "index", "tol")

    def __init__(self, graph, index, *, tolerance=1e-8, h=None):
        h = _builder_h(h)
        h.stress()
        if (not isinstance(graph, SectionGraph) or type(index) is not int or
                not 0 <= index < len(graph.arcs)):
            raise MalformedError("invalid section arc")
        arc = graph.arcs[index]
        if arc.start[0] < 0 or arc.end[0] >= len(graph.events):
            raise CoreGapError("open branch needs a finite trim", code="UNBOUNDED_SECTION")
        tol = _number(h, tolerance)
        if tol <= 0:
            raise MalformedError("positive section tolerance required")
        h.charge(384+_width((tol,))//7)
        self.graph, self.index, self.tol = graph, index, tol

    @property
    def arc(self):
        return self.graph.arcs[self.index]

    def _parameter(self, h, value):
        t = _number(h, value)
        if not 0 <= t <= 1:
            raise MalformedError("parameter outside finite branch")
        return t

    def boxes(self, t, *, derivatives=False, tolerance=None, h=None):
        """Enclose position and optionally both derivatives in world units."""
        h = _builder_h(h)
        h.stress()
        tol = self.tol if tolerance is None else _number(h, tolerance)
        if tol <= 0:
            raise MalformedError("positive coordinate tolerance required")
        s = self._parameter(h, t)
        with h.scope():
            if s in (0, 1):
                end = self.arc.end if s else self.arc.start
                if derivatives:
                    result = _endpoint(Ring(h), self.graph, self.arc, end, tol)
                else:
                    result = (point_box(self.graph, end, tolerance=tol, h=h),)
            else:
                result = _evaluate(Ring(h), self.graph, self.arc, s, tol, derivatives)
        _charge(h, result)
        return result

    def _vector(self, t, i, h):
        h = _builder_h(h)
        with h.scope():
            box = self.boxes(t, derivatives=i > 0, tolerance=self.tol/4, h=h)[i]
            p = _numeric(box, self.tol)
        h.charge(192)
        return p

    def point(self, t, *, h=None):
        return self._vector(t, 0, h)

    def tangent(self, t, *, h=None):
        return self._vector(t, 1, h)

    def second(self, t, *, h=None):
        return self._vector(t, 2, h)

    def enclosure(self, start=0, end=1, *, origin=ZERO, axes=AXES, h=None):
        """Conservative bounds in a requested projection, including both ends."""
        h = _builder_h(h)
        with h.scope():
            ar = Ring(h)
            lo, hi = self._parameter(h, start), self._parameter(h, end)
            if lo > hi:
                raise MalformedError("reversed parameter bounds")
            if type(axes) not in (tuple, list):
                raise MalformedError("expected projection axes")
            h.stress_amount(1+len(axes))
            h.charge(2048*len(axes))
            origin = _values(h, origin)
            box = (self.boxes(lo, h=h)[0] if lo == hi else
                   _envelope(ar, self.graph, self.arc, lo, hi))
            bounds = []
            for axis in axes:
                d = _values(h, axis)
                ar.batch(24, 4*(_width(d+origin)+max(map(_width, box))))
                row = (0, 0)
                for w, o, q in zip(d, origin, box):
                    row = _plus(row, _scale(_minus(q, (o, o)), w))
                bounds.append(row)
        _charge(h, (bounds,))
        return tuple(bounds)

    def _projection_bounds(self, origin, axes, *, h=None):
        h = _builder_h(h)
        with h.scope():
            box = self.enclosure(origin=origin, axes=axes, h=h)
            try:
                bounds = tuple((math.nextafter(float(a), -math.inf), math.nextafter(float(b), math.inf))
                               for a, b in box)
            except OverflowError:
                return None
            if not all(math.isfinite(x) for pair in bounds for x in pair):
                return None
        h.charge(96+144*len(bounds))
        return bounds

    def locate(self, point, *, tolerance=None, h=None):
        """Inverse on this sheet. Another branch at the same x is not a match."""
        h = _builder_h(h)
        tol = self.tol if tolerance is None else _number(h, tolerance)
        if tol <= 0:
            raise MalformedError("positive inverse tolerance required")
        with h.scope():
            p = _values(h, point)
            s = _parameter(Ring(h), self.graph, self.arc, p, tol)
            if s is None:
                return None
            for q in dict.fromkeys((float(s), 0., 1.)):
                box = self.boxes(q, tolerance=tol/16, h=h)[0]
                if all(max(b-w, w-a) <= tol for w, (a, b) in zip(p, box)):
                    return q
        return None

    def param_of_point(self, point, *, h=None):
        t = self.locate(point, h=h)
        if t is None:
            raise MalformedError("point outside isolated section branch")
        return t
