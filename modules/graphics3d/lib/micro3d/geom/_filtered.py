# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Outward integer enclosures for signs in one real algebraic extension.

Only certify strict signs. Every overlapping enclosure returns control
to the symbolic algorithm with its original polynomial and isolator.
"""

_PRECISION = 96


def _bounds(c, shift):
    if shift <= 0:
        return c << -shift, c << -shift
    return c >> shift, -((-c) >> shift)


def _product(a, b):
    l, r = a
    s, t = b
    u, v, w, z = l*s, l*t, r*s, r*t
    return min(u, v, w, z), max(u, v, w, z)


def _argument(a, b):
    # x = 2**k y with |y| <= 1. Endpoints need not be dyadic.
    k = max(0, *(u.numerator.bit_length()-u.denominator.bit_length()+1 for u in (a, b)))
    return k, ((a.numerator << _PRECISION)//(a.denominator << k),
               -((-b.numerator << _PRECISION)//(b.denominator << k)))


def _height(p, k):
    return max((c.bit_length()+k*i for i, c in enumerate(p) if c), default=0)


def _enclose(p, arg, height):
    k, (low, high) = arg
    value = 0, 0
    for i in range(len(p)-1, -1, -1):
        a, b = _product(value, (low, high))
        l, r = _bounds(p[i], height-k*i-_PRECISION) if p[i] else (0, 0)
        value = (a >> _PRECISION)+l, -((-b) >> _PRECISION)+r
    return value


def pivots(ar, moments, r, a, b):
    """Certify a prefix of the inertia calculation in natural index order.

    Scale moment i by 2**(-base-i*step). On a Hankel matrix this is a
    positive scalar times diagonal congruence. Each elimination then
    multiplies the Schur complement by the *absolute* pivot.
    """
    ar.batch(8, 2*max(x.denominator.bit_length()+x.numerator.bit_length()
                      for x in (a, b))+_PRECISION)
    arg = _argument(a, b)
    rows = moments[:2*r-1]
    heights = [_height(p, arg[0]) for p in rows]
    count = sum(map(len, rows))
    ar.batch(count+1, max(heights)+_PRECISION)
    ar.batch(8*count+12*r*r, 2*_PRECISION+32, slots=256)
    step = (heights[-1]-heights[0])//(len(rows)-1)
    base = max(h-i*step for i, h in enumerate(heights))
    values = [_enclose(p, arg, base+i*step) for i, p in enumerate(rows)]
    m = [[values[i+j] for i in range(r)] for j in range(r)]
    previous, total = 1, 0
    for i in range(r):
        pivot = m[i][i]
        sign = 1 if pivot[0] > 0 else -1 if pivot[1] < 0 else 0
        if not sign:
            return i, previous, total
        previous *= sign
        total += sign
        for j in range(i+1, r):
            for k in range(j, r):
                lo, hi = _product(pivot, m[j][k])
                u, v = _product(m[i][j], m[i][k])
                lo, hi = (lo-v, hi-u) if sign > 0 else (u-hi, v-lo)
                m[j][k] = lo >> _PRECISION, -((-hi) >> _PRECISION)
    return r, previous, total
