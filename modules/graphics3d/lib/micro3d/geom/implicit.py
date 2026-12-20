# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Local exact forms for implicit sections. Not wired to Surface.intersect.

q = (xx, yy, zz, xy, xz, yz, x, y, z, constant). Cross terms and
linear coefficients include their full multiplier. A positive scale
maps local lengths to world lengths. Floats denote their stored values.
"""
from dataclasses import dataclass
from fractions import Fraction as Q
import math

from ..core.errors import CoreGapError, MalformedError
from ..core.linalg import Vec3
from ..core.limits import _builder_h
from ._exact import Arithmetic
from .surface import PlaneSurface, CylinderSurface, ConeSurface, SphereSurface

ZERO = (0, 0, 0)
AXES = ((1, 0, 0), (0, 1, 0), (0, 0, 1))


def _number(h, v):
    if type(v) not in (int, float, Q) or (type(v) is float and not math.isfinite(v)):
        raise MalformedError("finite rational coefficient required")
    if type(v) is not float:
        h.bits_cost(v.numerator, 4096)
        h.bits_cost(v.denominator, 4096)
    return Q(v)


def _values(h, p, n=3):
    if isinstance(p, Vec3):
        p = (p.x, p.y, p.z)
    if type(p) not in (tuple, list) or len(p) != n:
        raise MalformedError("expected %d coordinates or coefficients" % n)
    return tuple(_number(h, v) for v in p)


def _width(seq):
    return max(v.numerator.bit_length()+v.denominator.bit_length() for v in seq)


def _dot(a, b):
    return sum(u*v for u, v in zip(a, b))


def _value(c, p):
    x, y, z = p
    return (x*(c[0]*x + c[3]*y + c[4]*z + c[6]) +
            y*(c[1]*y + c[5]*z + c[7]) + z*(c[2]*z + c[8]) + c[9])


def _gradient(c, p):
    x, y, z = p
    return (2*c[0]*x + c[3]*y + c[4]*z + c[6],
            2*c[1]*y + c[3]*x + c[5]*z + c[7],
            2*c[2]*z + c[4]*x + c[5]*y + c[8])


def substitute(c, p, axes):
    """q(p + axes[0]*x + axes[1]*y + axes[2]*z), no point sampling."""
    g = _gradient(c, p)
    a, b, d = axes
    pure = c[:6]+(0, 0, 0, 0)
    ga, gb = _gradient(pure, a), _gradient(pure, b)
    return (tuple(_value(pure, v) for v in axes) +
            (_dot(ga, b), _dot(ga, d), _dot(gb, d)) +
            tuple(_dot(g, v) for v in axes) + (_value(c, p),))


@dataclass(frozen=True, slots=True)
class TypeInfo:
    kind: str
    dimension: int
    positive: int
    negative: int

    @property
    def rank(self):
        return self.positive + self.negative


def _inertia(ar, matrix):
    """Symmetric elimination by congruence, including zero diagonals."""
    pos = neg = 0
    while matrix:
        n = len(matrix)
        ar.batch(6*n*n, 2*_width([v for row in matrix for v in row])+2)
        i = next((i for i in range(n) if matrix[i][i]), None)
        if i is None:
            pivot = next(((i, j) for i in range(n) for j in range(i) if matrix[i][j]), None)
            if pivot is None:
                break
            i, j = pivot
            matrix[i] = [v+w for v, w in zip(matrix[i], matrix[j])]
            for row in matrix:
                row[i] += row[j]
        p = matrix[i][i]
        pos += p > 0
        neg += p < 0
        rest = [j for j in range(n) if j != i]
        # Multiply the Schur complement by |p|. No new denominators.
        sign = 1 if p > 0 else -1
        matrix = [[sign*(p*matrix[j][k]-matrix[j][i]*matrix[i][k])
                   for k in rest] for j in rest]
    return pos, neg


def classify(ar, coeff):
    a, b, c, d, e, f, u, v, w, k = ar.integers(coeff)
    m = [[2*a, d, e, u], [d, 2*b, f, v], [e, f, 2*c, w], [u, v, w, 2*k]]
    pos, neg = _inertia(ar, [row[:3] for row in m[:3]])
    pp, nn = _inertia(ar, m)
    rank = pos+neg
    extra = pp+nn-rank
    dim = 2
    if not rank:
        if u or v or w:
            kind = "plane"
        else:
            kind, dim = ("empty", -1) if k else ("space", 3)
    elif extra == 2:
        if rank == 1:
            kind = "parabolic_cylinder"
        else:
            kind = "hyperbolic_paraboloid" if pos and neg else "elliptic_paraboloid"
    elif pos and neg:
        if rank == 2:
            kind = "hyperbolic_cylinder" if extra else "crossing_planes"
        elif not extra:
            kind = "cone"
        else:
            kind = "one_sheet" if (pos if nn > neg else neg) == 2 else "two_sheets"
    elif not extra:
        kind, dim = ("double_plane", "line", "point")[rank-1], 3-rank
    elif (pp > pos and pos) or (nn > neg and neg):
        kind, dim = "empty", -1
    else:
        kind = ("parallel_planes", "elliptic_cylinder", "ellipsoid")[rank-1]
    return TypeInfo(kind, dim, pos, neg)


@dataclass(frozen=True, slots=True, init=False)
class Form:
    coefficients: tuple
    origin: tuple
    scale: Q

    def __init__(self, coefficients, origin=ZERO, scale=1, *, h=None):
        h = _builder_h(h)
        h.stress()
        with h.scope():
            h.charge(4096)
            coeff = _values(h, coefficients, 10)
            o = _values(h, origin)
            s = _number(h, scale)
            if s <= 0:
                raise MalformedError("positive local scale required")
        h.charge(4096+sum(_width([v])//7 for v in coeff+o+(s,)))
        object.__setattr__(self, "coefficients", coeff)
        object.__setattr__(self, "origin", o)
        object.__setattr__(self, "scale", s)

    def describe(self, *, h=None):
        h = _builder_h(h)
        h.stress()
        with h.scope():
            info = classify(Arithmetic(h), self.coefficients)
        h.charge(160)
        return info

    def _local(self, ar, point):
        p = _values(ar.h, point)
        ar.batch(128, 4*max(_width(p), _width(self.coefficients+self.origin+(self.scale,))))
        return tuple((v-o)/self.scale for v, o in zip(p, self.origin))

    def evaluate(self, point, *, h=None):
        """Value and world-space gradient."""
        h = _builder_h(h)
        with h.scope():
            p = self._local(Arithmetic(h), point)
            values = (_value(self.coefficients, p),)+tuple(
                v/self.scale for v in _gradient(self.coefficients, p))
        h.charge(768+sum(_width([v])//7 for v in values))
        return values[0], values[1:]

    def in_frame(self, origin, scale, *, h=None):
        h = _builder_h(h)
        with h.scope():
            ar = Arithmetic(h)
            p = self._local(ar, origin)
            s = _number(h, scale)/self.scale
            ar.batch(240, 6*max(_width(p+(s,)), _width(self.coefficients)))
            c = substitute(self.coefficients, p, ((s, 0, 0), (0, s, 0), (0, 0, s)))
        return Form(c, origin, scale, h=h)

    def pullback(self, offset, axes, *, h=None):
        """Form in coordinates w such that world = offset + sum(w[i]*axes[i])."""
        h = _builder_h(h)
        with h.scope():
            ar = Arithmetic(h)
            p = self._local(ar, offset)
            if type(axes) not in (list, tuple) or len(axes) != 3:
                raise MalformedError("three basis vectors required")
            basis = tuple(_values(h, v) for v in axes)
            ar.batch(256, 6*max(_width(p+self.coefficients), *map(_width, basis)))
            a, b, c = basis
            det = sum(a[i]*(b[i-2]*c[i-1]-b[i-1]*c[i-2]) for i in range(3))
            if not det:
                raise MalformedError("singular coordinate frame")
            columns = tuple(tuple(d/self.scale for d in v) for v in basis)
            q = substitute(self.coefficients, p, columns)
        return Form(q, h=h)

    def chart(self, anchor, *, h=None):
        h = _builder_h(h)
        with h.scope():
            val, g = self.evaluate(anchor, h=h)
            if val:
                raise MalformedError("chart anchor must lie on the exact support")
            h.stress()
            i = max(range(3), key=lambda j:abs(g[j]))
            if not g[i]:
                raise CoreGapError("singular anchor needs a local link", code="SINGULAR_ANCHOR")
        h.charge(128)
        return Chart(self, i, 1 if g[i] > 0 else -1)


@dataclass(frozen=True, slots=True)
class Chart:
    """Regular coordinate graph. The derivative sign selects a single sheet."""
    form: Form
    axis: int
    sign: int

    def project(self, point, *, h=None):
        h = _builder_h(h)
        with h.scope():
            val, g = self.form.evaluate(point, h=h)
            if val or g[self.axis]*self.sign <= 0:
                raise MalformedError("point outside chart sheet")
            uv = tuple(v for i, v in enumerate(_values(h, point)) if i != self.axis)
        h.charge(512+sum(_width([v])//7 for v in uv))
        return uv

    def lift(self, uv, *, tolerance=1e-10, h=None, allow_fold=False):
        """World coordinates and a proven absolute bound for the recovered axis."""
        h = _builder_h(h)
        with h.scope():
            ar = Arithmetic(h)
            q = self.form
            tol = _number(h, tolerance)
            if tol <= 0:
                raise MalformedError("positive chart tolerance required")
            world = list(_values(h, uv, 2))
            i = self.axis
            world.insert(i, q.origin[i])
            p = q._local(ar, world)
            c = _value(q.coefficients, p)
            b = _gradient(q.coefficients, p)[i]
            a = q.coefficients[i]
            ar.batch(48, 4*_width((a, b, c, tol, q.scale)))
            err = Q(0)
            if not a:
                if self.sign*b <= 0:
                    raise CoreGapError("chart needs another axis", code="CHART_BOUNDARY")
                t = -c/b
            else:
                disc = b*b-4*a*c
                if disc < 0 or (not disc and not allow_fold):
                    raise CoreGapError("chart reaches fold or leaves support", code="CHART_BOUNDARY")
                if not disc:
                    t = -b/(2*a)
                else:
                    # Enclose sqrt(disc) on an exact grid, never subtract two rounded roots.
                    units = max(1, math.ceil(q.scale/(2*abs(a)*tol)), math.isqrt(disc.denominator//disc.numerator)+1)
                    ar.batch(32, 2*_width((disc,))+2*units.bit_length()+2)
                    n = disc.numerator*disc.denominator*units*units
                    m = math.isqrt(n)
                    den = disc.denominator*units
                    if m*m != n:
                        err = q.scale/(2*abs(a)*den)
                    t = (self.sign*Q(m, den)-b)/(2*a)
            world[i] += q.scale*t
        h.charge(768+sum(_width([v])//7 for v in world+[err]))
        return tuple(world), err


def _direction(ar, surface, unit):
    """Preserve projective ratios before unit conversion, also for trims.

    Use the original length as one common divisor. An irrational length
    is still represented by the constructor's binary value. If only a
    normalized direction is available, take its components literally.
    """
    ar.h.stress()
    source = getattr(surface, "_source", None)
    if source is None or tuple(source*(1.0/surface._length)) != tuple(unit):
        return _values(ar.h, unit)
    vector = _values(ar.h, source)
    length = _number(ar.h, surface._length)
    if hasattr(surface, "_point_a"):
        a, b, c = (_values(ar.h, v) for v in
                   (surface._point_a, surface._point_b, surface._point_c))
        ar.batch(48, 12*_width(a+b+c+vector))
        x = tuple(u-v for u,v in zip(b,a))
        y = tuple(u-v for u,v in zip(c,a))
        cross = tuple(x[i-2]*y[i-1]-x[i-1]*y[i-2] for i in range(3))
        alignment = _dot(vector, cross)
        if not alignment:
            raise MalformedError("degenerate three-point plane")
        vector = cross if alignment > 0 else tuple(-v for v in cross)
    ar.batch(8, 2*_width(vector+(length,)))
    return tuple(v/length for v in vector)


def from_surface(surface, *, h=None):
    """Only this adapter needs to know the existing parameterizations."""
    h = _builder_h(h)
    h.stress()
    if isinstance(surface, Form):
        return surface
    with h.scope():
        ar = Arithmetic(h)
        if isinstance(surface, PlaneSurface):
            origin = surface.origin
            c = (0,)*6+_direction(ar, surface, surface.normal)+(0,)
        elif isinstance(surface, SphereSurface):
            origin = surface.center
            r = _number(h, surface.radius)
            ar.batch(8, 2*_width((r,)))
            c = (1, 1, 1, 0, 0, 0, 0, 0, 0, -r*r)
        elif isinstance(surface, (CylinderSurface, ConeSurface)):
            origin = surface.origin
            axis = _direction(ar, surface, surface.axis)
            if isinstance(surface, ConeSurface):
                r, t, height = (_number(h, n) for n in
                              (surface.radius1, surface.radius2, surface.height))
                if not height:
                    raise MalformedError("cone height is zero")
                ar.batch(16, 3*_width((r, t, height)))
                slope = (t-r)/height
            else:
                r, slope = _number(h, surface.radius), Q(0)
            ar.batch(96, 6*_width(axis+(r, slope)))
            length2 = _dot(axis, axis)
            if not length2:
                raise MalformedError("zero axis")
            # Keep the radial projector rank two even for rounded axis components.
            alpha = 1/length2+slope*slope
            c = (tuple(1-alpha*v*v for v in axis)+
                 tuple(-2*alpha*axis[i]*axis[j] for i, j in ((0, 1), (0, 2), (1, 2)))+
                 tuple(-2*r*slope*v for v in axis)+(-r*r,))
        else:
            raise CoreGapError("surface has no implicit quadratic adapter", code="NO_IMPLICIT_FORM")
    return Form(c, origin, h=h)
