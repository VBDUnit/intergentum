# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Shared positions on section tracks and their incident implicit sheets.

The exact sweep establishes the branch order. Approximate only within an
already isolated interval, with rational evaluation of the lift. The same
track point is consumed on both sides, including at a change of chart.
"""
import math
from fractions import Fraction as Q

from ..core.errors import CoreGapError
from ..core.linalg import Vec3
from ..geom._exact import Root, width, isolate_grid as _isolated
from ..geom._projection import Ring, projection_data
from ..geom.section_sweep import Site
from ..geom.quadric_graph import point_box
from ..geom.section_curve import _numeric


def check(ok, message):
    if not ok:
        raise CoreGapError(message, code="SECTION_PRECISION",
                           hint="Check local coordinates, size and spacing of boundary curves.")


def _mid(root):
    # The isolator has just one real root of the reduced polynomial.
    while float(root.a) != float(root.b):
        root.refine()
        if root.b-root.a <= Q(1, 1 << 80):
            break
    return (root.a+root.b)/2


def _parameters(ar, polynomial, bits):
    """Return n,d,exact for t=n/d with absolute uncertainty at most 1/d."""
    degree = len(polynomial)-1
    if degree == 1:
        c,b = ar.primitive(polynomial)
        return ((-c,b,True),)
    ar.batch(64, 4*width(polynomial)+2*bits)
    if degree == 2:
        c,b,a = polynomial
        disc = b*b-4*a*c
        check(disc >= 0, "missing real section at an interior sample")
        if not disc:
            return ((-b,2*a,True),)
        # A rational pair needs no extra grid bits in either the lift
        # or the integration endpoints. Retain the same grid otherwise.
        r = math.isqrt(disc)
        exact = r*r == disc
        if not exact:
            r = math.isqrt(disc << (2*bits))
        shift = 0 if exact else bits
        d = abs(a) << (shift+1)
        n = (-b if a>0 else b) << shift
        return (n-r,d,exact),(n+r,d,exact)
    return tuple(_isolated(root,bits) for root in ar.roots(polynomial,reduced=True))


def _lift(ar, u, v, k, n, d, exact, precision):
    # For two equations of degree <=2 the lift is z=-V(t)/U(t),
    # U linear, V at most quadratic. Propagate the isolator width through
    # the quotient *before* rounding either coordinate to a double.
    # Upper bounds BEFORE products. den=d*U, num=d²*V. The perturbation
    # numerator has at most max(B+w_U, A+w_V+l+3)+1+j+1 bits before
    # shifting. Reserve also d*den² and the final binary64 divisions.
    length = max(n.bit_length(), d.bit_length())
    wu, wv, j = width(u), width(v), abs(k).bit_length()
    A, B = wu+length+1, wv+2*length+2
    shift = precision or 64
    bound_bits = max(B+wu, A+wv+length+3)+j+2+shift
    ar.batch(56, max(bound_bits, length+2*A, max(A+length,B+j)+1+64))
    if d < 0:
        n, d = -n, -d
    check(len(u)<=2 and len(v)<=3, "invalid lift degree")
    a,b = (u+(0,0))[:2]
    c,e,f = (v+(0,0,0))[:3]
    den = a*d+b*n
    num = c*d*d+n*(e*d+f*n)
    if not exact:
        du,dv = abs(b),abs(e*d+2*f*n)+abs(f)
        base = abs(den)
        bound = (dv*base+abs(num)*du)*(abs(k)+1)
        if base<=du or (bound << shift)>d*base*(base-du):
            return None
    check(den, "undetermined lift of an intersection")
    if precision:
        # Keep a common positive denominator for (t,z). When inexact,
        # both errors are <= 2**(1-precision), including the original
        # parameter's radius 1/d. Nothing is rounded to a float here.
        if den < 0:
            den, num = -den, -num
        return n*den-k*num, -num, d*den, exact
    return (n*den-k*num)/(d*den), -num/(d*den)


def _points(ar, data, x, k, *, precision=None):
    r,u,v,other = data
    poly = ar.evaluate_x(r,x)
    if len(poly)>3:
        poly = ar.squarefree(poly)
    # U and V need the same power of the denominator, no higher than
    # their actual common x degree. Preserve the quotient and its bound.
    degree = max(1, max(map(len,u+v), default=0))-1
    u,v = ar.evaluate_x(u,x,degree),ar.evaluate_x(v,x,degree)
    bits = precision or 80
    alternate = {}
    while True:
        result = []
        for i,(n,d,exact) in enumerate(_parameters(ar,poly,bits)):
            if i not in alternate and (not u or exact):
                ar.batch(12, 4*(width(u)+width(v)+n.bit_length()+d.bit_length()))
                if not ar.at(u,Q(n,d)):
                    check(other, "singular lift inside an open section")
                    if exact:
                        check(not ar.at(v,Q(n,d)), "inconsistent lift")
                    else:
                        check(not ar.roots(poly,reduced=True)[i].sign(v), "inconsistent lift")
                    alternate[i] = tuple(ar.evaluate_x(p,x,2) for p in other)
            a,b = alternate.get(i,(u,v))
            point = _lift(ar,a,b,k,n,d,exact,precision)
            if point is None:
                # A non-dyadic, exactly exceptional fiber cannot be solved
                # by increasing precision. Test its isolator first.
                if i not in alternate:
                    root = ar.roots(poly,reduced=True)[i]
                    if not root.sign(u):
                        check(other and not root.sign(v), "inconsistent exceptional fiber")
                        alternate[i] = tuple(ar.evaluate_x(p,x,2) for p in other)
                break
            result.append(point)
        else:
            return result
        bits *= 2


class Column:
    """F(z) at a fixed x. The two sheets lift by the sign of F_z."""
    __slots__ = ("f", "x", "sign", "b", "c", "d", "axis", "curve", "frame", "normal_sign")

    def __init__(self, source, sheet, x, orientation):
        i, sign = sheet
        f = source.local[i]
        self.f, self.x, self.sign = f, x, sign
        self.b = f[8]+f[4]*x
        self.c = f[9]+x*(f[6]+f[0]*x)
        self.d = f[7]+f[3]*x
        self.curve = f[5]*f[5]-4*f[2]*f[1]
        self.axis = (2*f[2]*self.d-f[5]*self.b)/self.curve if self.curve else None
        self.frame = source.frame
        self.normal_sign = sign if orientation else -sign

    def lift(self, t, disc=None):
        f = self.f
        b, c = self.b+f[5]*t, self.c+t*(self.d+f[1]*t)
        if not f[2]:
            return -c/b, b
        if disc is None:
            disc = b*b-4*f[2]*c
        check(disc >= -128*math.ulp(abs(b*b)+abs(4*f[2]*c)+1),
              "cross-section outside the domain of a sheet")
        dz = self.sign*math.sqrt(max(disc, 0.))
        # Rationalize the numerator on the side where its terms cancel.
        z = -2*c/(b+dz) if b*dz > 0 else (dz-b)/(2*f[2])
        return z, dz

    def gradient(self, t, z):
        f, x = self.f, self.x
        dx = 2*f[0]*x+f[3]*t+f[4]*z+f[6]
        dt = 2*f[1]*t+f[3]*x+f[5]*z+f[7]
        dz = 2*f[2]*z+f[4]*x+f[5]*t+f[8]
        a, b, k = self.frame
        return dx, dt-a*dx, dz-b*dx+k*dt

    def normal(self, t, z):
        n = self.gradient(t, z)
        length = math.hypot(*n)
        if length <= 128*math.ulp(1+abs(t)+abs(z)+abs(self.x)):
            return None
        return Vec3(*n)*(self.normal_sign/length)


class Samples:
    def __init__(self, body, h):
        self.data = body.regions
        self.data.check(body, h)
        sw = self.data.sweep
        self.sw, self.h = sw, h
        self.origin = tuple(map(float, sw.origin))
        self.scale = float(sw.scale)
        check(math.isfinite(self.scale) and self.scale > 0, "unrepresentable local scale")
        self.frame = (*sw.frame, sw.k)
        h.charge(4096+512*len(sw.local)+192*len(sw.levels))
        h.stress_amount(1+len(sw.local)+len(sw.levels))
        self.local = [tuple(v/max(map(abs, f)) for v in f) for f in sw.local]
        self.slabs, self.projections = {}, {}
        self.levels = {}
        self.sites = {}
        for face, cells in self.data.cells.items():
            h.stress_amount(1+len(cells))
            h.charge(384*len(cells))
            for cell in cells:
                self.slabs.setdefault(cell.slab, []).append((face, cell))
                for tr in (cell.low, cell.high):
                    key = id(tr.graph)
                    if key not in self.projections:
                        g = tr.graph
                        self.projections[key] = projection_data(h, g, g.k)

    def level(self, j):
        if j not in self.levels:
            with self.h.scope():
                root = Root(Ring(self.h), *self.sw.levels[j])
                self.levels[j] = float(_mid(root))
        return self.levels[j]

    def bounds(self, j):
        lo, hi = self.level(j-1), self.level(j)
        check(lo < hi, "distinct sweep levels collapse at working precision")
        return lo, hi

    def track(self, tr, x, cache):
        g = tr.graph
        key = id(g)
        if key not in cache:
            retained = 480
            with self.h.scope():
                ar = Ring(self.h)
                narrow = type(x) is Q
                rows = _points(ar, self.projections[key], Q(x), self.sw.k-g.k,
                               precision=112 if narrow else None)
                if narrow:
                    # An event separation can be smaller than one ulp in
                    # the sweep frame, yet resolvable in world coordinates.
                    bits = max((width(p[:3]) for p in rows), default=0)
                    ar.batch(4*len(rows), bits)
                    retained += len(rows)*(512+bits)
                    rows = [(Q(t,d), Q(z,d)) for t,z,d,_ in rows]
            self.h.charge(retained)
            cache[key] = rows
        order = g.arcs[tr.index].order
        check(order < len(cache[key]), "lost ordered root in an open slab")
        return cache[key][order]

    def world(self, x, t, z):
        a,b,k = self.frame
        if type(t) is Q and type(z) is Q:
            with self.h.scope():
                ar = Ring(self.h)
                ox,oy,oz = self.sw.origin
                s = self.sw.scale
                bits = sum(max(v.numerator.bit_length(), v.denominator.bit_length())
                           for v in (x,t,z,ox,oy,oz,s))
                ar.batch(20, bits + width((a,b,k)) + 8)
                y = t-k*z
                return Vec3(float(ox+s*(x+a*y+b*z)), float(oy+s*y), float(oz+s*z))
        y = t-k*z
        ox,oy,oz = self.origin
        s = self.scale
        return Vec3(ox+s*(x+a*y+b*z), oy+s*y, oz+s*z)

    def _site(self, item, width):
        # The B-rep point is certified at model tolerance. A mesh may
        # require a much tighter enclosure than that owning vertex.
        with self.h.scope():
            box = point_box(item.graph, item.key, tolerance=width, h=self.h)
            return _numeric(box, self.data.tol)

    def _project_site(self, p):
        y = (p.y-self.origin[1])/self.scale
        z = (p.z-self.origin[2])/self.scale
        return y+self.sw.k*z, z, p

    def endpoint(self, item, x, cache):
        if not isinstance(item, Site):
            t,z = self.track(item,x,cache)
            return t,z,self.world(x,t,z)
        if item not in self.sites:
            self.h.charge(768)
            p = self.data.points.get(item)
            if p is None:
                p = self._site(item,self.data.tol/4)
            self.sites[item] = self._project_site(p)
        return self.sites[item]

    def separate(self, left, right, x, cache, errors):
        """Refine the two endpoints only when the projected bounds overlap."""
        k = abs(self.sw.k)
        while True:
            self.h.stress()
            a,b = (self.endpoint(v,x,cache)[0] for v in (left,right))
            radius = sum(errors.get(v,self.data.tol) for v in (left,right) if isinstance(v,Site))
            uncertainty = radius*(1+k)/self.scale
            rounding = 8*(math.ulp(a)+math.ulp(b))
            if b-a > uncertainty+rounding:
                return
            changed = False
            for v in (left,right):
                if not isinstance(v,Site):
                    continue
                prev = errors.get(v,self.data.tol)
                if prev*(1+k)/self.scale<=rounding:
                    continue
                p = self._site(v,prev/8)
                # Account for rounding back to the world coordinates.
                next_error = prev/8+max(math.ulp(p.y),math.ulp(p.z))
                if next_error<prev/2:
                    errors[v] = next_error
                    self.sites[v] = self._project_site(p)
                    changed = True
            if not changed:
                check(a<b, "distinct event endpoints collapse in the transverse coordinate")
                return
