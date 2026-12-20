# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Adaptive surface and oriented flux integrals on implicit boundary strips.

The sweep fixes all branch incidences. At each x integrate regular conic
arcs, then reuse the slice in two nested open rules. The two error indicators
are sums of local changes, not rigorous enclosures of the integrals.
"""
import math
from fractions import Fraction as Q

from ..core.errors import CoreGapError, MalformedError
from ..core.limits import _builder_h
from .section_integral import Slice, Span
from .section_samples import Samples, check


def _rule_bytes(n):
    return 512+256*n


def _gauss(h, n):
    """Gauss-Legendre on [0,1] in the regular arc parameter."""
    h.stress_amount(1+n*n)
    h.charge(_rule_bytes(n))
    points = []
    for i in range(1, n//2+1):
        p = math.cos(math.pi*(i-.25)/(n+.5))
        while True:
            h.stress_amount(1+n)
            a, b = 1., p
            for j in range(2, n+1):
                a, b = b, ((2*j-1)*p*b-(j-1)*a)/j
            deriv = n*(p*b-a)/(p*p-1)
            q = p-b/deriv
            if abs(q-p) < 4e-16:
                break
            p = q
        u, v = (1-p)/2, (1+p)/2
        check(u > 0, "collapsed quadrature abscissa")
        w = 1/((1-p*p)*deriv*deriv)
        points.extend(((v*v,u*u,2*u*v,w), (u*u,v*v,2*u*v,w)))
    return points


def _fejer(h, n, coarse):
    """Open Fejér II, with the same nodes at even indices after doubling.

    Cluster at both ends where the active sweep intervals can open
    like a square root. Weights belong to a level, not to a node.
    """
    h.stress_amount(1+n*n)
    h.charge(512+192*n)
    table = []
    for j in range(1, n):
        theta = math.pi*j/n
        u = math.sin(theta/2)**2
        x = (coarse[j//2-1][0] if coarse and j%2 == 0
             else math.sin(u*math.pi/2)**2)
        w = math.fsum(math.sin(i*theta)/i for i in range(1,n,2))
        w *= math.pi/n*math.sin(theta)*math.sin(math.pi*u)
        check(0 < x < 1 and w > 0 and (not table or table[-1][0] < x),
              "insufficient precision for nested quadrature")
        table.append((x, w))
    return table


def _subrule(rule, low, high):
    """Rescale both Bernstein coordinates independently near a fold."""
    length = high-low
    for v2,r2,_,weight in rule:
        r = low + length*math.sqrt(r2)
        v = (1-high) + length*math.sqrt(v2)
        check(low < r < high and v > 0, "unresolved local quadrature interval")
        yield v*v, r*r, 2*r*v, weight*length


def _pieces(h, arc, rule, target, floor, flux, area):
    # A narrow extremum can demand thousands of global nodes. Keep the
    # same geometry and bounded rule, bisect only unconverged pieces.
    with h.scope():
        h.charge(2048)
        todo = [(0.,1.,flux,area)]
        done = []
        while todo:
            h.stress()
            h.stress_amount(8+4*len(rule))
            h.charge(768)
            left,right,v0,a0 = todo.pop()
            mid = (left+right)/2
            check(left < mid < right, "insufficient precision to split an arc")
            vl,al = arc.integral(_subrule(rule,left,mid))
            vr,ar = arc.integral(_subrule(rule,mid,right))
            v,a = vl+vr,al+ar
            check(math.isfinite(v) and al > 0 and ar > 0 and math.isfinite(a),
                  "unresolved local conic integral")
            dv,da = abs(v-v0),abs(a-a0)
            if dv <= max(target*abs(v),floor*(right-left)) and da <= target*a:
                done.append((v,a,dv,da))
            else:
                todo.append((mid,right,vr,ar))
                todo.append((left,mid,vl,al))
        return tuple(math.fsum(row[i] for row in done) for i in range(4))


def _integrate(h, arc, rules, target):
    """Converge along one arc while its lifted endpoints are still live."""
    if arc.plane:
        h.stress_amount(1)
        v, a = arc.integral(())
        return v, a, 0., 0.
    prev = None
    for n in (8,16,32):
        if n not in rules:
            rules[n] = _gauss(h, n)
        h.stress_amount(1+n)
        v, a = arc.integral(rules[n])
        check(math.isfinite(v) and 0 < a < math.inf, "unresolved conic integral")
        if prev is not None:
            dv, da = abs(v-prev[0]), abs(a-prev[1])
            # An arc may straddle the pivot. Do not demand relative
            # convergence to zero here. Its actual residual is retained.
            floor = 64*math.ulp(max(abs(arc.lo[0]), abs(arc.hi[0])))*arc.w
            if dv <= max(target*abs(v), floor) and da <= target*a:
                return v, a, dv, da
        prev = v, a
    return _pieces(h,arc,rules[n],target,floor,v,a)


def _bands(grid):
    """Integrate across unrelated cuts, keeping all genuine limits.

    The sweep is global. One level can split thousands of strips even
    though only a few of them have an event. Across a level we need
    the same face and lifted sheet, the same two open tracks, and no
    intervening site in their certified order. In particular a contact
    isolated to this level also blocks the merge. Never bridge a gap.
    """
    h = grid.h
    n = len(grid.slabs)
    h.stress_amount(1+n*(1+n.bit_length()))
    h.charge(1024+64*n)
    bands = []
    previous = {}
    last = -1
    for j in sorted(grid.slabs):
        entries = grid.slabs[j]
        h.stress_amount(1+len(entries))
        h.charge(512+576*len(entries))
        current = {}
        with h.scope():
            h.charge(512+192*len(entries))
            adjacent = {}
            for face, cell in entries:
                s, low, high = cell.sheet, cell.low, cell.high
                key = face, s, low, high
                band = previous.get(key) if j == last+1 else None
                if band is not None:
                    if s not in adjacent:
                        order = grid.sw.orders[last].get(s, ())
                        h.stress_amount(1+len(order))
                        h.charge(256+144*len(order))
                        adjacent[s] = dict(zip(order, order[1:]))
                    if adjacent[s].get(low) is not high:
                        band = None
                if band is None:
                    band = [j, j, (face, cell)]
                    bands.append(band)
                else:
                    band[1] = j
                current[key] = band
        previous, last = current, j
    # Coincident intervals share the lifted endpoints at each quadrature node.
    h.charge(512+576*len(bands))
    h.stress_amount(1+len(bands))
    grouped = {}
    for start, end, pair in bands:
        grouped.setdefault((start,end), []).append(pair)
    return grouped


class _Panel:
    """One open interval. Only four doubles per band survive each sample."""
    def __init__(self, grid, bounds, cells, pivot, target):
        self.span = Span(grid, *bounds)
        self.cells = cells
        self.pivot = pivot
        self.target = target
        self.rows = None
        self.n = 10

    def _row(self, h, fraction, inner, start):
        grid = self.span.grid
        count = len(self.cells)
        h.stress_amount(1+count)
        row = self.rows
        before = len(inner)
        with h.scope():
            h.charge(8192+256*count)
            section = Slice(grid, self.span.sample(fraction), self.pivot)
            for i, (face, c) in enumerate(self.cells):
                arc = section.arc(c)
                v,a,dv,da = _integrate(h, arc, inner, self.target)
                index = start+4*i
                row[index] = v if face.orientation else -v
                row[index+1] = a
                row[index+2] = dv
                row[index+3] = da
        # The nested scope paid for constructing any new rules. Transfer
        # only those tables to the measure scope, never lifted points.
        if len(inner) > before:
            h.charge(sum(_rule_bytes(n) for j,n in enumerate(inner) if j >= before))

    def _discard(self, h):
        if self.rows is not None:
            size = len(self.rows)*8
            self.rows = None
            h.release(size)

    def _sample(self, h, fine, inner):
        stride = 4*len(self.cells)
        h.stress_amount(1+len(fine)*stride)
        rows = h.alloc_array("d", len(fine)*stride)
        reuse = self.rows is not None
        if reuse:
            for j in range(len(fine)//2):
                start, dest = j*stride, (2*j+1)*stride
                for i in range(stride):
                    rows[dest+i] = self.rows[start+i]
            self._discard(h)
        self.rows = rows
        for j,(fraction,_) in enumerate(fine):
            if not reuse or j%2 == 0:
                self._row(h, fraction, inner, j*stride)

    def refine(self, h, outer, inner, *, transverse=False):
        if transverse:
            # Lost the expensive per-node geometry when the slice closed.
            # Pay to retrieve it again only on this slab.
            self.target /= 8
            check(self.target > 0, "unresolved flux cancellation")
            self._discard(h)
        else:
            self.n *= 2
        n = self.n
        if n not in outer:
            outer[n] = _fejer(h, n, outer[n//2])
        fine, coarse = outer[n], outer[n//2]
        h.stress_amount(1+n)
        edge = min(fine[0][0], 1-fine[-1][0])
        need = 1-math.frexp(edge)[1]
        if not self.span.bits or self.span.margin <= need+36:
            self.span._resolve(need)
            self._discard(h)
        self._sample(h, fine, inner)
        with h.scope():
            count = len(self.cells)
            h.stress_amount(1+8*count*n)
            h.charge(4096+512*count+256*n)
            totals = [[] for _ in range(7)]
            stride = 4*count
            for index in range(stride):
                total = math.fsum(self.rows[j*stride+index]*node[1]
                                  for j,node in enumerate(fine))
                old = math.fsum(self.rows[(2*j+1)*stride+index]*node[1]
                                for j,node in enumerate(coarse))
                if index%4 == 0:
                    totals[6].append(abs(total))
                if index%4 < 2:
                    totals[index%4].append(total)
                    totals[2+index%4].append(abs(total-old))
                else:
                    # Sum of |delta_t| and a triangle-inequality bound on
                    # |delta_t(fine x)-delta_t(coarse x)|, per cell.
                    totals[2+index%4].append(2*total+old)
            self.values = tuple(math.fsum(v)*self.span.length for v in totals)
            check(all(map(math.isfinite, self.values)), "nonfinite section estimate")

    def priority(self, tv, ta):
        _, _, vx, ax, vt, at, _ = self.values
        x = max(vx/tv, ax/ta)
        t = max(vt/tv, at/ta)
        return max(x,t), t > x


def _adaptive(grid, pivot, relative):
    h = grid.h
    groups = _bands(grid)
    count = len(groups)
    h.stress_amount(1+count)
    h.charge(4096+1536*count)
    inner = {n:_gauss(h,n) for n in (8,16)}
    outer = {10:_fejer(h,10,None)}
    panels = [_Panel(grid,bounds,cells,pivot,relative/32) for bounds,cells in groups.items()]
    for p in panels:
        p.refine(h, outer, inner)
    while True:
        h.stress_amount(1+12*count)
        v,a,vx,ax,vt,at,mass = (math.fsum(p.values[i] for p in panels) for i in range(7))
        check(v > 0 and a > 0 and math.isfinite(v+a), "nonpositive area or volume in implicit integration")
        # A small net flux can arise from two nearly equal shells. Check
        # resolution against the unsigned contributions before accepting.
        tv,ta = relative*v,relative*a
        roundoff = 32*math.ulp(mass)
        check(roundoff < tv, "insufficient precision after flux cancellation")
        dv,da = vx+vt+roundoff,ax+at
        tv -= roundoff
        if vx+vt <= tv and da <= ta:
            return v,a,dv,da,max(p.n-1 for p in panels)
        check(ta > 0, "unrepresentable integration tolerance")
        # Work on dominant local contributors together. Smaller pieces
        # can become dominant only after recomputing the global sums.
        largest = max(p.priority(tv,ta)[0] for p in panels)
        for p in panels:
            score, turn = p.priority(tv,ta)
            if score >= largest/2:
                p.refine(h, outer, inner, transverse=turn)


def measure_regions(body, *, h=None, relative=2e-6):
    """Return measures, local error indicators and largest outer sample count."""
    h = _builder_h(h)
    h.stress()
    if not 0 < relative < 1:
        raise MalformedError("relative integration tolerance must lie in (0,1)")
    if body.regions is None:
        raise CoreGapError("this boundary has no implicit chart domains", code="SOLID_DOMAIN")
    with h.scope():
        try:
            grid = Samples(body,h)
            point = next(iter(grid.data.points.values()))
            pivot = (Q(point.z)-grid.sw.origin[2])/grid.sw.scale
            v,a,dv,da,n = _adaptive(grid,pivot,relative)
            s = grid.scale
            v,a,dv,da = v*s*s*s,a*s*s,dv*s*s*s,da*s*s
            check(v > 0 and a > 0 and math.isfinite(v+a), "unrepresentable physical measures")
        except (OverflowError, ZeroDivisionError) as exc:
            raise CoreGapError("insufficient numeric range for implicit integration",
                               code="SECTION_PRECISION",
                               hint="Check model scale and separation of the boundaries.") from exc
    h.charge(768)
    return dict(volume=v,area=a,volume_delta=dv,area_delta=da,order=n)


def default_measures(body, h):
    """Reuse a completed local integral only on the certified binding.

    Explicit measure_regions calls remain independent quadratures. New
    construction and topology remapping create a fresh binding. Neither
    the caller's mapping nor any world-space quantities are retained.
    """
    h.stress()
    data = body.regions
    if data._integrals is None:
        result = measure_regions(body, h=h)
        data._integrals = tuple(result.items())
        return result
    data.check(body, h)
    h.charge(768)
    return dict(data._integrals)
