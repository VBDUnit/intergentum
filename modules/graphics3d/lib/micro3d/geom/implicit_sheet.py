# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""A regular sheet of an implicit support, closed up to its polar contour."""

from ..core.errors import CoreGapError
from ..core.linalg import Vec3
from ..core.limits import _builder_h
from ._exact import Arithmetic
from .implicit import Chart, Form, _values, _width
from .section_curve import _numeric
from .surface import Surface


class SheetSurface(Surface):
    """Oriented by the (x,t) chart, not by the arbitrary sign of F."""
    __slots__ = ("form", "chart", "frame", "k", "tolerance")
    kind = "implicit_sheet"

    def __init__(self, sweep, sheet, tolerance, h):
        i, sign = sheet
        self.form = Form(sweep.equations[i], sweep.origin, sweep.scale, h=h)
        self.chart = Chart(Form(sweep.local[i], h=h), 2, sign)
        self.frame, self.k = sweep.frame, sweep.k
        self.tolerance = tolerance

    def uv_at(self, p3d, near=None, *, h=None):
        # UV buffers are numerical samples. Use the consumer's budget.
        h = _builder_h(h)
        h.stress()
        a,b = self.frame
        x,y,z = (v-float(o) for v,o in zip(p3d,self.form.origin))
        u,v = x-a*y-b*z,y+self.k*z
        s = float(self.form.scale)
        return (u/s,v/s),(u,v)

    def project(self, p3d, *, h=None):
        h = _builder_h(h)
        with h.scope():
            ar = Arithmetic(h)
            p = self.form._local(ar, _values(h, p3d))
            a, b = self.frame
            ar.batch(16, 5*_width(p)+max(abs(a), abs(b), abs(self.k)).bit_length())
            x, y, z = p
            uv = (x-a*y-b*z, y+self.k*z)
        h.charge(384+_width(uv)//3)
        return uv

    def _lift(self, u, v, h):
        ar = Arithmetic(h)
        a, b = self.frame
        k, scale = self.k, self.form.scale
        ar.batch(64, 8*_width((scale, self.tolerance, a, b, k)+self.form.origin))
        factor = (b-a*k, -k, 1)
        tol = self.tolerance/(8*scale*max(map(abs, factor)))
        (x, t, z), error = self.chart.lift((u, v), tolerance=tol, h=h, allow_fold=True)
        ar.batch(48, 8*_width((x, t, z, error, scale, a, b, k)+self.form.origin))
        return tuple((o+scale*(p-abs(d)*error), o+scale*(p+abs(d)*error))
                     for o, p, d in zip(self.form.origin, (x+a*t+(b-a*k)*z, t-k*z, z), factor))

    def unproject(self, u, v, *, h=None):
        h = _builder_h(h)
        with h.scope():
            point = _numeric(self._lift(u, v, h), self.tolerance)
        h.charge(192)
        return point

    def normal_at(self, u, v, *, h=None):
        h = _builder_h(h)
        with h.scope():
            box = self._lift(u, v, h)
            p = tuple((a+b)/2 for a, b in box)
            _, grad = self.form.evaluate(p, h=h)
            size = max(map(abs, grad))
            if not size:
                raise CoreGapError("no unique normal at a singular point", code="SINGULAR_ANCHOR")
            Arithmetic(h).batch(48, 4*_width(grad))
            n = Vec3(*(self.chart.sign*g/size for g in grad)).normalized()
        h.charge(192)
        return n

    def axes_rotated(self, axes):
        if axes is None or axes.identity:
            return self
        raise CoreGapError("rebuild implicit sheets in the new basis", code="SECTION_FRAME")
