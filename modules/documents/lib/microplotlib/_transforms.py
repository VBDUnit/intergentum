# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Coordinate transforms and data bounds.

An affine map for the plane, plus the pieces a projection composes from it, plus
Bounds for autoscale. The 3D matrix lives with the projections, not here: this
module is the plane, and keeping it that way means the 2D path never pays for a
dimension it does not use.

A transform is a small immutable object. Composition is `then`, so a chain reads
left to right in the order the point travels: data, then to the unit square,
then to the canvas. Nothing here holds axis state; the numbers come in as
arguments, which keeps the whole thing deterministic and reusable.
"""

import math


class _mx_Affine:
    """A 2x3 affine map: (x, y) -> (a*x + c*y + e, b*x + d*y + f).

    The six numbers are laid out as matplotlib and SVG lay them out, so the
    matrix can go straight into an SVG transform if it ever needs to, though the
    emitter prefers flat coordinates.
    """

    __slots__ = ("a", "b", "c", "d", "e", "f")

    def __init__(self, a=1.0, b=0.0, c=0.0, d=1.0, e=0.0, f=0.0):
        self.a = a
        self.b = b
        self.c = c
        self.d = d
        self.e = e
        self.f = f

    def apply(self, x, y):
        return (self.a * x + self.c * y + self.e,
                self.b * x + self.d * y + self.f)

    def then(self, other):
        """Self followed by other: other.apply(self.apply(p))."""
        return _mx_Affine(
            other.a * self.a + other.c * self.b,
            other.b * self.a + other.d * self.b,
            other.a * self.c + other.c * self.d,
            other.b * self.c + other.d * self.d,
            other.a * self.e + other.c * self.f + other.e,
            other.b * self.e + other.d * self.f + other.f)

    @staticmethod
    def scale(sx, sy):
        return _mx_Affine(sx, 0.0, 0.0, sy, 0.0, 0.0)

    @staticmethod
    def from_boxes(src, dst):
        """Map one rectangle onto another: (x0,y0,x1,y1) -> (x0,y0,x1,y1).

        This is the workhorse behind data-to-canvas: the data limits are the
        source box, the axes rectangle is the destination. SVG y grows down, so
        a destination with y1 < y0 flips the axis, which is exactly what a plot
        needs (data up, pixels down).
        """
        sx0, sy0, sx1, sy1 = src
        dx0, dy0, dx1, dy1 = dst
        # half-widths: the difference of two huge numbers overflows, the
        # difference of their halves does not
        hw = sx1 * 0.5 - sx0 * 0.5
        hh = sy1 * 0.5 - sy0 * 0.5
        if hw == 0.0 or not math.isfinite(hw):
            hw = 0.5
        if hh == 0.0 or not math.isfinite(hh):
            hh = 0.5
        ax = (dx1 - dx0) * 0.5 / hw
        ay = (dy1 - dy0) * 0.5 / hh
        return _mx_Affine(ax, 0.0, 0.0, ay,
                          dx0 - ax * sx0, dy0 - ay * sy0)


class _mx_Bounds:
    """Data extent, for autoscale. Non-finite values never widen it.

    Kept as four numbers with an 'empty' state, because an axis with no data
    yet has no bounds, and merging that with real data must not drag a zero in.
    """

    __slots__ = ("x0", "y0", "x1", "y1", "empty")

    def __init__(self, x0=None, y0=None, x1=None, y1=None):
        if x0 is None:
            self.x0 = self.y0 = self.x1 = self.y1 = 0.0
            self.empty = True
        else:
            self.x0 = x0
            self.y0 = y0
            self.x1 = x1
            self.y1 = y1
            self.empty = False

    def include_point(self, x, y):
        if not _mx_finite(x) or not _mx_finite(y):
            return
        if self.empty:
            self.x0 = self.x1 = x
            self.y0 = self.y1 = y
            self.empty = False
            return
        if x < self.x0:
            self.x0 = x
        if x > self.x1:
            self.x1 = x
        if y < self.y0:
            self.y0 = y
        if y > self.y1:
            self.y1 = y

    def include_x(self, value):
        if not _mx_finite(value):
            return
        if self.empty:
            self.x0 = self.x1 = value
            self.y0 = self.y1 = 0.0
            self.empty = False
        else:
            if value < self.x0:
                self.x0 = value
            if value > self.x1:
                self.x1 = value

    def include_y(self, value):
        if not _mx_finite(value):
            return
        if self.empty:
            self.y0 = self.y1 = value
            self.x0 = self.x1 = 0.0
            self.empty = False
        else:
            if value < self.y0:
                self.y0 = value
            if value > self.y1:
                self.y1 = value

    def merge(self, other):
        if other.empty:
            return
        if self.empty:
            self.x0, self.y0, self.x1, self.y1 = (other.x0, other.y0,
                                                  other.x1, other.y1)
            self.empty = False
            return
        self.x0 = min(self.x0, other.x0)
        self.y0 = min(self.y0, other.y0)
        self.x1 = max(self.x1, other.x1)
        self.y1 = max(self.y1, other.y1)

    def as_tuple(self):
        return (self.x0, self.y0, self.x1, self.y1)


def _mx_finite(value):
    return value == value and value not in (float("inf"), float("-inf"))


# Largest finite float, and the narrowest span an axis may have: below it the
# scale from data to pixels would itself overflow.
_MX_FLOAT_MAX = 1.7976931348623157e308
_MX_MIN_SPAN = 1e-290


def _mx_fraction(value, lo, hi):
    """Where value sits between lo and hi, as a finite number (0 at lo).

    Computed on halves so that a range from -1e308 to 1e308 does not overflow.
    A degenerate range gives 0.
    """
    width = hi * 0.5 - lo * 0.5
    if not width > 0.0 or not math.isfinite(width):
        return 0.0
    fraction = (value * 0.5 - lo * 0.5) / width
    if fraction != fraction:
        return 0.0
    return fraction


def _mx_safe_range(lo, hi):
    """Axis limits that every later step can compute with: finite, ordered,
    and not so narrow that one data unit is an overflowing number of pixels."""
    lo = max(-_MX_FLOAT_MAX, min(_MX_FLOAT_MAX, lo)) if lo == lo else 0.0
    hi = max(-_MX_FLOAT_MAX, min(_MX_FLOAT_MAX, hi)) if hi == hi else 1.0
    if hi < lo:
        lo, hi = hi, lo
    half = hi * 0.5 - lo * 0.5
    if half < _MX_MIN_SPAN:
        centre = lo * 0.5 + hi * 0.5
        lo = centre - _MX_MIN_SPAN
        hi = centre + _MX_MIN_SPAN
        if lo == hi:
            lo, hi = centre - abs(centre) * 1e-9 - 1.0, \
                centre + abs(centre) * 1e-9 + 1.0
    return lo, hi
