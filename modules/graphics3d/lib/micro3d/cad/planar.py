# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Predicates for bounded sketch curves. All length tolerances are in sketch units."""
import math

from .sketch2d import Circle2, Seg2


def _dot(a, b):
    return a[0]*b[0]+a[1]*b[1]


def _cross(a, b):
    return a[0]*b[1]-a[1]*b[0]


def _sub(a, b):
    return a[0]-b[0], a[1]-b[1]


def _step(a, d, t):
    return a[0]+t*d[0], a[1]+t*d[1]


def _sweep(e):
    return math.tau if isinstance(e, Circle2) else e.a1-e.a0


def _offset(e, a):
    return (a-e.a0) % math.tau if e.a1 > e.a0 else (e.a0-a) % math.tau


def _covers(e, p):
    if isinstance(e, Circle2):
        return True
    if isinstance(e, Seg2):
        return _dot(_sub(p, e.a), _sub(p, e.b)) <= 0
    return _offset(e, math.atan2(p[1]-e.c[1], p[0]-e.c[0])) <= abs(_sweep(e))


def extrema(e, direction):
    """Points attaining the support extrema along an arbitrary in-plane vector."""
    yield from e.ends()
    if not isinstance(e, Seg2):
        n = math.hypot(*direction)
        if n:
            for sign in (-1, 1):
                p = _step(e.c, direction, sign*e.r/n)
                if _covers(e, p):
                    yield p


def bounds(e):
    xs = [p[0] for p in extrema(e, (1, 0))]
    ys = [p[1] for p in extrema(e, (0, 1))]
    return min(xs), min(ys), max(xs), max(ys)


def point_distance(p, e):
    if isinstance(e, Seg2):
        u = _sub(e.b, e.a)
        t = _dot(u, _sub(p,e.a))/(_dot(u,u) or 1)
        return math.dist(p,_step(e.a,u,min(1,max(0,t))))
    if _covers(e,p):
        return abs(math.dist(p,e.c)-e.r)
    return min(math.dist(p,q) for q in e.ends())


def _contacts(a, b, tol):
    # A minimum on bounded curves is at an endpoint, a crossing or a common normal.
    for e, other in ((a,b),(b,a)):
        if not isinstance(e,Circle2):
            for p in e.ends():
                if point_distance(p,other) <= tol:
                    yield p
    if isinstance(b,Seg2):
        a,b = b,a
    if isinstance(a,Seg2):
        d = _sub(a.b,a.a)
        if isinstance(b,Seg2):
            v = _sub(b.b,b.a)
            det = _cross(d,v)
            if det:
                w = _sub(b.a,a.a)
                t, u = _cross(w,v)/det, _cross(w,d)/det
                if 0 <= t <= 1 and 0 <= u <= 1:
                    yield _step(a.a,d,t)
            return
        length = math.hypot(*d)
        if not length:
            return
        unit = d[0]/length,d[1]/length
        p = _step(a.a,unit,_dot(unit,_sub(b.c,a.a)))
        gap = math.dist(p,b.c)
        if gap <= b.r+tol:
            offset = math.sqrt(max(0,(b.r-gap)*(b.r+gap)))
            for t in (offset,-offset):
                q = _step(p,unit,t)
                if _covers(a,q) and _covers(b,q):
                    yield q
        return
    v = _sub(b.c,a.c)
    d = math.hypot(*v)
    if d <= tol and abs(a.r-b.r) <= tol:
        # Distinguish two complementary arcs from arcs that retrace each other.
        for e, other in ((a,b),(b,a)):
            p = e.point(.5)
            if _covers(other,p):
                yield p
    if not d or d > a.r+b.r+tol or d < abs(a.r-b.r)-tol:
        return
    unit = v[0]/d,v[1]/d
    length = .5*(d + (a.r-b.r)*(a.r+b.r)/d)
    if d > a.r+b.r or d < abs(a.r-b.r):
        length = math.copysign(a.r,length)
    p = _step(a.c,unit,length)
    offset = math.sqrt(max(0,(a.r-length)*(a.r+length)))
    for t in (offset,-offset):
        q = _step(p,(-unit[1],unit[0]),t)
        if _covers(a,q) and _covers(b,q):
            yield q


def contact(a,b,tol,shared=()):
    for p in _contacts(a,b,tol):
        if not any(math.dist(p,s) <= tol for s in shared):
            return p
    return None


def signed_area(entities, flags):
    """Green's integral relative to a local origin, including circular segments."""
    origin = entities[0].ends()[0]
    def terms():
        for e, rev in zip(entities,flags):
            a,b = e.ends()
            value = _cross(_sub(a,origin),_sub(b,origin))
            if not isinstance(e,Seg2):
                t = _sweep(e)
                value += e.r*e.r*(t-math.sin(t))
            yield -value if rev else value
    return .5*math.fsum(terms())


def _crossings(e,x,y):
    if isinstance(e, Circle2):
        return int(math.hypot(x-e.c[0],y-e.c[1]) < e.r)
    a,b = e.ends()
    if isinstance(e, Seg2):
        if (a[1]>y) == (b[1]>y):
            return 0
        return int(x < a[0]+(b[0]-a[0])*((y-a[1])/(b[1]-a[1])))
    # Split into monotone arcs at horizontal tangencies. A half-open ray rule
    # counts a common vertex once and a local extremum either twice or never.
    span = abs(_sweep(e))
    if not span:
        return 0
    knots = [(0.,a[1]),(1.,b[1])]
    for angle,s in ((math.pi/2,1),(-math.pi/2,-1)):
        t = _offset(e,angle)/span
        if 0 < t < 1:
            knots.append((t,e.c[1]+s*e.r))
    knots.sort()
    h = abs(y-e.c[1])
    dx = math.sqrt(max(0,(e.r-h)*(e.r+h)))
    count = 0
    for (u,y0),(v,y1) in zip(knots,knots[1:]):
        if (y0>y) != (y1>y):
            rx = math.copysign(dx,e.point((u+v)*.5)[0]-e.c[0])
            count += int(e.c[0]+rx > x)
    return count


def locate(entities,p,tol):
    """Return +1 inside, -1 outside and 0 within the boundary tolerance."""
    if any(point_distance(p,e) <= tol for e in entities):
        return 0
    return 1 if sum(_crossings(e,*p) for e in entities)%2 else -1
