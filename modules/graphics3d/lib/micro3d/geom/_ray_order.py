# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Exact z order on consecutive regular lines of one finite projection.

The arrangement includes all pair sections and all polar sections. On
a connected open strip each sheet has finite height and fixed derivative
sign. Changing order would require a pair section, and changing the
number of roots would require a polar section. Across one cut only its
incident sheets can therefore change. No such inference across x slabs.
"""
from functools import cmp_to_key
from math import isqrt

from ._exact import require, width


def _sign(x):
    return (x > 0)-(x < 0)


def _one(a, b, d):
    """Sign of a + b sqrt(d), d > 0. Square only opposite signs."""
    if not b:
        return _sign(a)
    if not a or (a > 0) == (b > 0):
        return _sign(b)
    return _sign(a)*_sign(a*a-b*b*d)


def _compare(ar, left, right):
    # A root has numerator n+s sqrt(d), positive denominator q and
    # closed integer numerator bounds. Disjoint bounds settle most pairs.
    n, s, d, q, lo, hi = left
    m, t, e, r, low, high = right
    bits = width((n, m, q, r, lo, hi, low, high))+1
    ar.batch(6, 2*bits)
    if hi*r < low*q:
        return -1
    if lo*r > high*q:
        return 1
    if not (s or t):
        return 0
    ar.batch(24, 8*bits+8)
    a, b, c = n*r-m*q, s*r, -t*q
    u = _one(a, b, d)
    if not u:
        return _sign(c)
    if not c or (u > 0) == (c > 0):
        return u
    return u*_one(a*a+b*b*d-c*c*e, 2*a*b, d)


def _solve(ar, a, b, c):
    if not a:
        require(b, "lost a finite linear lift")
        n = -c if b > 0 else c
        return {_sign(b): (n, 0, 0, abs(b), n, n)}
    ar.batch(14, 2*width((a, b, c))+5)
    d = b*b-4*a*c
    require(d, "regular stack hit a silhouette")
    if d < 0:
        return {}
    s, k = _sign(a), isqrt(d)
    n, q = -s*b, 2*abs(a)
    h = k+(k*k != d)
    return {-s: (n, -1, d, q, n-h, n-k), s: (n, 1, d, q, n+k, n+h)}


def _at_x(ar, f, x):
    # All coefficients have the same positive scale after clearing
    # denominators. No rational normalization of individual coefficients.
    u, v = x.numerator, x.denominator
    ar.batch(28, width(f)+2*width((u, v))+4)
    a = f[2]*v*v
    b, bt = (f[8]*v+f[4]*u)*v, f[5]*v*v
    c = (f[9]*v+f[6]*u)*v+f[0]*u*u
    ct, ctt = (f[7]*v+f[3]*u)*v, f[1]*v*v
    return a, b, bt, c, ct, ctt


def _at_t(ar, p, t):
    u, v = t.numerator, t.denominator
    ar.batch(16, width(p)+2*width((u, v))+4)
    a, b, bt, c, ct, ctt = p
    return a*v*v, (b*v+bt*u)*v, (c*v+ct*u)*v+ctt*u*u


def lift(ar, f, x, t, derivative):
    """Recover the very same sheet for binding its source face."""
    row = _solve(ar, *_at_t(ar, _at_x(ar, f, x), t))
    require(derivative in row, "lost transverse root while recovering solid material")
    return row[derivative]


def sign_at(ar, z, f, x, t):
    """Trim sign at an algebraic height. The trim may vanish identically."""
    n, s, d, q, lo, hi = z
    a, b, c = _at_t(ar, _at_x(ar, f, x), t)
    bits = width((a, b, c))+2*width((n, q, lo, hi))+5
    ar.batch(18, 2*bits+2)
    return _one(a*(n*n+d)+b*n*q+c*q*q, s*(2*a*n+b*q), d)


class Lines:
    """Restrict the local forms at fixed x. Retain at most two t rows."""

    __slots__ = ("ar", "parts", "fixed", "limit")

    def __init__(self, ar, local, x):
        self.ar = ar
        u, v = x.numerator, x.denominator
        self.limit = 0
        ar.h.stress_amount(1+len(local))
        ar.h.charge(2048+4096*len(local))
        self.parts, self.fixed = [], {}
        for i, f in enumerate(local):
            # Clear positive x denominators once. All subsequent centre,
            # linear and quadratic terms have this same scale.
            bits = width(f)+2*width((u, v))+4
            ar.h.charge(48*(48+bits//7))
            p = _at_x(ar, f, x)
            self.parts.append(p)
            a, b, bt, c, ct, ctt = p
            if not (bt or ct or ctt):
                self.fixed[i] = _solve(ar, a, b, c)

    def at(self, t):
        ar = self.ar
        ar.h.stress()
        # Two bounded dictionaries and a shared set of constant rows.
        bits = 2*width((t.numerator, t.denominator))+4
        if bits > self.limit:
            ar.h.charge(64*len(self.parts)*((bits-self.limit+6)//7))
            self.limit = bits
        return _Line(self, t)


class _Line:
    __slots__ = ("lines", "t", "values")

    def __init__(self, lines, t):
        self.lines, self.t = lines, t
        self.values = {}

    def roots(self, i):
        if i in self.lines.fixed:
            return self.lines.fixed[i]
        if i not in self.values:
            ar = self.lines.ar
            p = self.lines.parts[i]
            self.values[i] = _solve(ar, *_at_t(ar, p, self.t))
        return self.values[i]

    def compare(self, a, b):
        i, s = a
        j, t = b
        left, right = self.roots(i).get(s), self.roots(j).get(t)
        if left is None or right is None:
            return None
        return _compare(self.lines.ar, left, right)

    def ordered(self, row):
        return all(self.compare(a, b) == -1 for a, b in zip(row, row[1:]))

    def full(self):
        items = [(i, s) for i in range(len(self.lines.parts)) for s in self.roots(i)]
        items.sort(key=cmp_to_key(self.compare))
        require(self.ordered(items), "regular stack hit an intersection")
        return tuple(items)

    def transition(self, before, previous, incident):
        """Check both flanks of one contiguous block on both sides of a cut."""
        self.lines.ar.h.stress_amount(1+len(previous)+len(incident))
        changed = set(incident)
        if not changed:
            return self.full()
        left, right = set(), []
        for i, side in incident:
            has_left = side in before.roots(i)
            has_right = side in self.roots(i)
            if (i, -side) not in changed and not (has_left and has_right):
                return self.full()
            if has_left:
                left.add((i, side))
            if has_right:
                right.append((i, side))
        right.sort(key=cmp_to_key(self.compare))
        if left:
            start = next((i for i, s in enumerate(previous) if s in left), len(previous))
            if set(previous[start:start+len(left)]) != left:
                return self.full()
        elif right:
            # Birth of a pair. Search only among continuous surviving sheets.
            start, end = 0, len(previous)
            while start < end:
                mid = (start+end)//2
                position = self.compare(previous[mid], right[0])
                if position is None:
                    return self.full()
                if position < 0:
                    start = mid+1
                else:
                    end = mid
        else:
            return self.full()
        end = start+len(left)
        row = previous[:start]+tuple(right)+previous[end:]
        first = max(0, start-1)
        if not (before.ordered(previous[first:end+1]) and
                self.ordered(row[first:start+len(right)+1])):
            return self.full()
        return row
