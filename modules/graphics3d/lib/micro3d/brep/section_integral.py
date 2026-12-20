# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Local coordinates and regular finite arcs for measuring section cells.

A chart of the sweep is already monotone in t on each transverse arc.
The two spatial ends are points of the *same* sheet. Work with the
homogeneous differences until a width and its sign have been resolved.
"""
import math
from fractions import Fraction as Q

from ..geom._exact import Root, width
from ..geom._projection import Ring
from .section_samples import _isolated, _points, check


def _level(ar, level, bits):
    p, a, b = level
    if len(p) == 2:
        ar.batch(4, width(p)+1)
        return Q(-p[0], p[1]), True
    n, d, exact = _isolated(Root(ar, p, a, b), bits)
    ar.batch(4, max(n.bit_length(), d.bit_length())+2)
    return (Q(n, d) if exact else Q(2*n+1, 2*d)), exact


def _size(x):
    return max(x.numerator.bit_length(), x.denominator.bit_length())


class Span:
    """Two algebraic x events. Keep the offset from the nearer endpoint."""
    def __init__(self, grid, slab, last=None):
        self.grid = grid
        self.slab = slab
        self.last = slab if last is None else last
        self.bits = 0

    def _resolve(self, edge_bits):
        grid, slab = self.grid, self.slab
        bits = max(80, 2*self.bits)
        while True:
            with grid.h.scope():
                ar = Ring(grid.h)
                left, a = _level(ar, grid.sw.levels[slab-1], bits)
                right, b = _level(ar, grid.sw.levels[self.last], bits)
                size = _size(left)+_size(right)+2
                ar.batch(12, size+bits+64)
                span = right-left
                both = a and b
                if both:
                    check(span > 0, "disordered sweep events")
                # Each midpoint has error <= 2^(-bits-1). Require margin
                # even for the outermost node of this integration rule.
                margin = bits+span.numerator.bit_length()-span.denominator.bit_length()-2
                if both or (span > 0 and margin > edge_bits+36):
                    break
            bits *= 2
        grid.h.charge(768+size*2)
        self.bits, self.margin = bits, (math.inf if both else margin)
        self.left, self.right, self.span = left, right, span
        self.size = size
        self.length = float(span)
        check(0 < self.length < math.inf, "unrepresentable local sweep width")

    def sample(self, fraction):
        """fraction is strictly between 0 and 1, never a world coordinate."""
        check(0 < fraction < 1, "collapsed open integration node")
        edge = min(fraction, 1-fraction)
        need = 1-math.frexp(edge)[1]
        if not self.bits or self.margin <= need+36:
            self._resolve(need)
        ar = Ring(self.grid.h)
        ar.batch(12, 3*self.size+need+160)
        # Work in the same x on every incident track. A double is enough
        # only if its uncertainty is small compared with the edge offset.
        x = float(self.left)+self.length*fraction
        if 8*(math.ulp(x)+math.ulp(self.length)) < self.length*edge*2**-26:
            return Q(x)
        if fraction <= .5:
            return self.left+self.span*Q(fraction)
        return self.right-self.span*Q(1-fraction)


class Slice:
    """Shared ordered lifts, valid at one x only, inside its memory scope."""
    def __init__(self, grid, x, pivot):
        self.grid, self.x, self.pivot = grid, x, pivot
        self.ar = Ring(grid.h)
        self.cache = {}

    def point(self, track, bits):
        g = track.graph
        key = (id(g), bits)
        if key not in self.cache:
            with self.grid.h.scope():
                rows = _points(Ring(self.grid.h), self.grid.projections[id(g)],
                               self.x, self.grid.sw.k-g.k, precision=bits)
                retained = 512+sum(384+sum(v.bit_length()//7 for v in r[:3]) for r in rows)
            self.grid.h.charge(retained)
            self.cache[key] = rows
        rows = self.cache[key]
        order = g.arcs[track.index].order
        check(order < len(rows), "lost ordered root in an open slab")
        return rows[order]

    def arc(self, cell):
        i, sign = cell.sheet
        sw = self.grid.sw
        f = sw.local[i]
        m = len(sw.local)+i
        marks = cell.low.marks[m], cell.high.marks[m]
        check(all(v in (0, sign) for v in marks), "inconsistent incident sheet")
        bits = 80
        while True:
            a = self.point(cell.low, bits)
            b = self.point(cell.high, bits)
            arc = _arc(self.ar, f, sign, marks, self.grid.frame, self.x, self.pivot, a, b, bits)
            if arc is not None:
                return arc
            check(not (a[3] and b[3]), "inconsistent exact arc endpoints")
            bits *= 2


def _end(f, x, point, sign, mark, pivot, scale, bits):
    """Gradient at a lifted point, before converting the result to double."""
    t, z, d, exact = point
    n, q = x.numerator, x.denominator
    den = q*d
    gx = (2*f[0]*n+q*f[6])*d+q*(f[3]*t+f[4]*z)
    gt = (f[3]*n+q*f[7])*d+q*(2*f[1]*t+f[5]*z)
    h = sign*((f[4]*n+q*f[8])*d+q*(f[5]*t+2*f[2]*z))
    base = den*scale
    # The polar plane's mark proves a fold. A close trim with a nonzero
    # mark needs the derivative on the prescribed side, however small.
    if not exact:
        # In units of scale the error in each derivative is at most
        # (1+2)*2**(1-bits). Leave 36 meaningful bits on a regular end.
        check(mark or (abs(h) << bits) <= 6*base, "silhouette inconsistent with its surface")
        signal = abs(h) if mark else max(abs(gx), abs(gt))
        if (signal << bits) <= base << 39:
            return None
    check(h > 0 if mark else not exact or h == 0, "wrong lift on a section edge")
    height = (z*pivot.denominator-pivot.numerator*d)/(d*pivot.denominator)
    if not mark:
        h = 0
    return (height, gx/base, gt/base, h/base), h


def _minimum(ar, x, a, b, low, high, gap, scale, curvature, bits):
    """Positive K² certifies the interior of a convex discriminant.

    The minimum may be arbitrarily close to zero. Test the homogeneous
    expression, including the uncertainty of the two lifted endpoints.
    Do the final square root with a scale that avoids squaring a float.
    """
    size = width(a[:3])+width(b[:3])+_size(x)+scale.bit_length()+6
    ar.batch(16, 2*size+bits+128)
    total = low*b[2]+high*a[2]
    width_num = gap*x.denominator
    base = a[2]*b[2]*x.denominator*scale
    delta = total*total-curvature*width_num*width_num
    if not (a[3] and b[3]):
        # With e = 2**-bits, |dg| <= 12e, |dw| <= 4e and |C| <= 5.
        # Since w > 2**38 e, 64e*(g+w) bounds the perturbation of K².
        if (abs(delta) << bits) <= (base*(abs(total)+scale*width_num) << 42):
            return None
    check(delta > 0, "nonpositive minimum of the transverse discriminant")
    return math.isqrt(delta << 112)/(base << 56)


def _arc(ar, f, sign, marks, frame, x, pivot, a, b, bits):
    # The error of the homogeneous difference is <= 2**(2-bits).
    # All products below use at most two point widths, or x times
    # a point and a form coefficient. Include shifts and divisions.
    size = max(width(a[:3]), width(b[:3]))
    fw = width(f)
    ar.batch(64, max(2*size, size+max(_size(x)+fw, _size(pivot)), 2*fw)+bits+80)
    gap, unit = b[0]*a[2]-a[0]*b[2], a[2]*b[2]
    if not (a[3] and b[3]) and (abs(gap) << bits) <= (unit << 38):
        return None
    check(gap > 0, "disordered transverse boundaries")
    w = gap/unit
    check(0 < w < math.inf, "unrepresentable transverse width")
    scale = max(map(abs, f))
    lo = _end(f, x, a, sign, marks[0], pivot, scale, bits)
    hi = _end(f, x, b, sign, marks[1], pivot, scale, bits)
    if lo is None or hi is None:
        return None
    g = lo[0][3]+hi[0][3]
    curvature = f[5]*f[5]-4*f[1]*f[2]
    c = abs(curvature)/(scale*scale)
    # A ratio of squares can underflow even if its root is representable.
    offset = (math.sqrt(c) if c or not curvature else
              math.isqrt(abs(curvature) << 112)/(scale << 56))*w
    if curvature <= 0:
        k = math.hypot(g, offset)
    elif offset < .75*g:
        k = math.sqrt(g-offset)*math.sqrt(g+offset)
    else:
        k = _minimum(ar, x, a, b, lo[1], hi[1], gap, scale, curvature, bits)
        if k is None:
            return None
    check(0 < k < math.inf and math.isfinite(g), "singular transverse arc")
    return Arc(f, frame, sign, scale, w, lo[0], hi[0], g, k)


class Arc:
    """Rational quadratic parameterization of a monotone conic section.

    h = |F_z|, C = coefficient of t² in D = F_z² on F=0.
    For 0 <= r <= 1, v = 1-r, g = h0+h1, K² = g²-C*w²:
      L = K*(v²+r²)+2*g*v*r
      (t-t0)/w = (K*r² + 2*h0*v*r)/L
      dt/h = 2*w/L dr.
    The latter identity extends across either or both simple folds.
    No division by a vanishing endpoint derivative or rounded width.
    """
    __slots__ = ("frame", "sign", "w", "lo", "hi", "middle", "g", "k", "plane")

    def __init__(self, f, frame, sign, scale, w, lo, hi, g, k):
        self.frame, self.sign, self.w = frame, sign, w
        self.lo, self.hi = lo, hi
        z, dx, dt, h = lo
        self.plane = not f[2]
        if self.plane:
            check(not any(f[:6]) and h > 0, "nonlinear support in a linear chart")
            return
        self.g, self.k = g, k
        # For any linear form P, its middle homogeneous coefficient
        # is g*P0+w*(h0*P_t-sign*F_t0*P_z). Use the same parameter
        # for z-pivot and every component of the gradient.
        self.middle = (g*z-sign*w*dt,
                       g*dx+w*((f[3]/scale)*h-sign*(f[4]/scale)*dt),
                       g*dt+w*((2*f[1]/scale)*h-sign*(f[5]/scale)*dt))

    def _spread(self, rule):
        # If K << g, almost the whole arc lies near r=0 and r=1.
        # Spread both ends with 2r-1 = tanh(U*(2q-1))/tanh(U).
        # The transformed measure 2*w*dr/L is constant in q. Evaluate
        # r and 1-r separately so neither is lost in subtraction.
        g, k = self.g, self.k
        d = math.sqrt((g-k)/2)/math.sqrt(k)
        u = math.asinh(d)
        factor = 4*u/(math.sqrt(g-k)*math.sqrt(g+k))
        for a,b,_,weight in rule:
            v, r = math.sqrt(a), math.sqrt(b)
            scale = 2*d*math.cosh(u*(r-v))
            left, right = math.sinh(2*u*v)/scale, math.sinh(2*u*r)/scale
            cross = 2*left*right
            den = k*(left*left+right*right)+g*cross
            yield left*left, right*right, cross, weight*(factor*den/2)

    def integral(self, rule):
        a,b,k = self.frame
        z0,x0,t0,h0 = self.lo
        z1,x1,t1,h1 = self.hi
        s = self.sign
        if self.plane:
            return (z0+z1)*(.5*self.w), self.w*math.hypot(x0,t0-a*x0,s*h0-b*x0+k*t0)/h0
        zc,xc,tc = self.middle
        g, norm = self.g, self.k
        if norm < g/4:
            rule = self._spread(rule)
        flux = area = 0.
        for u,v,r,weight in rule:
            den = norm*(u+v)+r*g
            left, mid, right = norm*u/den, r/den, norm*v/den
            z = left*z0+mid*zc+right*z1
            dx = left*x0+mid*xc+right*x1
            dt = left*t0+mid*tc+right*t1
            h = left*h0+(.5*norm*mid)*norm+right*h1
            jac = weight*(2*self.w/den)
            flux += jac*z*h
            area += jac*math.hypot(dx, dt-a*dx, s*h-b*dx+k*dt)
        return flux, area
