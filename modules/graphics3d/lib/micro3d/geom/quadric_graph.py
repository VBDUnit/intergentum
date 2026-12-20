# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Isolated intersection of degree <= 2 supports in a common local frame.

The result describes real incidence before B-rep assembly. It neither owns
faces nor decides solid membership. Clips are closed inequalities H >= 0.
A common support requires a subsequent overlay of its bounded domains.
"""
from dataclasses import dataclass
from fractions import Fraction as Q
from itertools import product

from ..core.errors import CoreGapError, MalformedError
from ..core.limits import _builder_h
from ._exact import ONE, Root, require, width
from ._projection import Ring, UNIT, View
from .implicit import _gradient, _number, _width, AXES, ZERO, classify, from_surface, substitute


@dataclass(frozen=True, slots=True)
class Event:
    # Algebraic x root in an open interval. Adjacent entries in cuts bound
    # one real t=y+k*z each, with implicit infinite outer bounds.
    bounds: tuple
    k: int
    cuts: tuple
    kept: tuple
    rank: int
    marks: tuple = ()
    # The squarefree factor that supplied this isolator. The product in
    # graph.levels remains necessary for aligning entire sections. A root
    # test at one event must not carry the unrelated factors along.
    factor: tuple = ()

    def root(self, ar):
        require(len(self.factor) > 1, "an algebraic event needs a defining factor")
        return Root(ar, self.factor, *self.bounds)


@dataclass(frozen=True, slots=True)
class Arc:
    # Event index and order in its fiber. -1 and len(events) are open ends.
    start: tuple
    end: tuple
    order: int
    x: Q
    t_bounds: tuple
    multiplicity: int
    marks: tuple = ()


@dataclass(frozen=True, slots=True)
class SectionGraph:
    origin: tuple
    scale: Q
    equations: tuple
    constraints: tuple
    shared: tuple
    carriers: tuple
    frame: tuple
    k: int
    levels: tuple
    events: tuple
    vertices: tuple
    arcs: tuple
    watches: tuple = ()

    @property
    def status(self):
        if self.shared:
            if not any(self.shared):
                return "space"
            return "overlay" if not (self.arcs or self.vertices) else "mixed"
        if self.arcs:
            return "curves"
        return "points" if self.vertices else "empty"


def _common_factor(ar, f, g, frame, k, data):
    """A proper common component of two non-proportional quadrics is linear."""
    if not any(f[:6]):
        return f, ()
    _, u, v, _ = data
    require(u, "indeterminate common component")

    def affine(x, t):
        vals = []
        for p in (u, v):
            row = ar.evaluate_x(p, Q(x))
            vals.append(ar.at(row, Q(t)))
        return Q(vals[1], vals[0]) if vals[0] else None

    for x, t in product(range(4), repeat=2):
        ar.batch(96, 8*(width(f)+width(g)))
        c, d, e = affine(x, t), affine(x+1, t), affine(x, t+1)
        if c is not None and d is not None and e is not None:
            break
    else:
        raise CoreGapError("cannot separate common plane", code="SECTION_INCOMPLETE")
    a, b = d-c, e-c
    offsets = (a, b, Q(1), c-a*x-b*t)

    def back(p):
        # x=X-frame[0]*Y-frame[1]*Z, t=Y+k*Z.
        i, j, l, m = p
        return ar.integers((0,)*6+(i, j-i*frame[0], l-i*frame[1]+j*k, m))

    residual = []
    for form in (f, g):
        A, B, C = ar.restrict(form, frame, k)
        # Exact polynomial identity F=(z+L)(A*z + B - A*L).
        i, j, _, m = offsets
        coef = [0, 0, 0]
        if B:
            for index, n in enumerate(B[0]):
                coef[2 if not index else 0] = n
            if len(B) > 1:
                coef[1] = B[1][0]
        h = (coef[0]-A*i, coef[1]-A*j, A, coef[2]-A*m)
        r = (m*h[3], i*h[3]+m*h[0], i*h[0],
             j*h[3]+m*h[1], i*h[1]+j*h[0], j*h[1])
        values = tuple(C[j][i] if j < len(C) and i < len(C[j]) else 0
                       for j in range(3) for i in range(3-j))
        require(r == values, "failed common plane identity")
        residual.append(back(h))
    return back(offsets), tuple(residual)


def _views(ar, f, g, frame_hint=None):
    """Choose a proper sweep. No inference from exhausted direction search."""
    if any(f[:6]) and not any(g[:6]):
        f, g = g, f
    directions = (0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5)
    frames = product(directions, repeat=2) if frame_hint is None else (frame_hint,)
    for frame in frames:
        ar.batch(60, width(f)+width(g))
        inputs = []
        for k in directions:
            data = ar.eliminate(f, g, frame, k)
            if data is None:
                continue
            r, u, v, _ = data
            if not r:
                return (), _common_factor(ar, f, g, frame, k, data)
            if len(r) == 1 and len(r[0]) == 1:
                return (), None  # nonzero constant resultant, including parallel planes
            if len(r[-1]) != 1 or any(len(c)+i > len(r) for i, c in enumerate(r)):
                break
            if len(u) == 1 and len(u[0]) == 1:
                # The lift is unique on every fiber. No other direction needed.
                return (View(ar, frame, k, data),), None
            inputs.append((k, data))
            # At most four spatial points on a fiber. Each distinct pair
            # can collide in at most one projection t=y+k*z.
            if len(inputs) == 7:
                views = [View(ar, frame, j, item) for j, item in inputs]
                views.sort(key=lambda view:-view.rank)
                return tuple(views), None
    raise CoreGapError("no finite separating frame", code="SECTION_PROJECTION",
                       hint="Inspect the support equations and their common factors.")


def _event(ar, root, views, clips, watches):
    # A specialization cannot exceed the generic rank. Preserve the
    # first maximizer even when several projections separate the fiber.
    view = views[0]
    rank = view.rank_at(root)
    for candidate in views[1:]:
        if candidate.rank > rank:
            r = candidate.rank_at(root)
            if r > rank:
                rank, view = r, candidate
    n, cuts = view.separators(root, rank)
    ar.h.charge(896+64*n*(len(clips)+len(watches)))
    filter_rows = tuple(view.event_signs(clips, root, rank, n, cuts))
    kept = tuple(all(row[i] >= 0 for row in filter_rows) for i in range(n))
    cols = tuple(view.event_signs(watches, root, rank, n, cuts))
    marks = tuple(tuple(col[i] for col in cols) for i in range(n))
    # A branch cannot leave its event bucket on either side of the
    # event. Certify the full closed x interval, not just its endpoints.
    barriers = [view.at_cut(q) for q in cuts]
    while not all(ar.separates(p, root.a, root.b) for p in barriers):
        root.refine()
    return Event((root.a, root.b), view.k, cuts, kept, rank, marks, root.p)


def _slabs(ar, base, events, weights, checks, watched):
    arcs = []
    ends = []
    for i in range(len(events)+1):
        left = events[i-1] if i else None
        right = events[i] if i < len(events) else None
        a = left.bounds[1] if left else right.bounds[0] if right else Q(0)
        b = right.bounds[0] if right else a
        require(a <= b, "nonmonotone level isolation")
        polynomial = ar.evaluate_x(base.r, a)
        starts = ar.roots(polynomial)
        stops = starts if b == a else ar.roots(ar.evaluate_x(base.r, b))
        require(len(starts) == len(stops), "inconsistent open slab")
        # A constant maximal projection rank guarantees order throughout
        # this open slab. A real sample verifies the lift on both supports.
        for j, t in enumerate(starts):
            u, v, alt = base.lift(a, t)
            for pair in checks:
                require(t.sign(ar.evaluate_x(pair[alt], a)) == 0, "witness fails support equation")
            if any(t.sign(ar.evaluate_x(pair[alt], a)) < 0 for pair in weights):
                continue
            if left:
                start = (i-1, base.label(left, t, u, v))
            else:
                start = (-1, j)
                ends.append(start)
            if right:
                s = stops[j]
                u, v, _ = base.lift(b, s)
                end = (i, base.label(right, s, u, v))
            else:
                end = (i, j)
                ends.append(end)
            p = ar.derivative(polynomial)
            mult = 1
            while p and not t.sign(p):
                mult += 1
                p = ar.derivative(p)
            require(p, "indeterminate fiber multiplicity")
            ar.h.charge(896+16*len(watched))
            marks = tuple(t.sign(ar.evaluate_x(pair[alt], a)) for pair in watched)
            arcs.append(Arc(start, end, j, a, (t.a, t.b), mult, marks))
    return tuple(ends), tuple(arcs)


def _compute(ar, origin, scale, forms, clips, watches=(), *, frame_hint=None, extra=ONE, transfer=None):
    """Split at every watched zero without discarding either sign.

    A batch can prescribe a common finite projection and additional levels.
    Such levels never replace the critical set of this particular pair.
    """
    shared = ()
    views = ()
    f, g = forms
    carriers = forms
    left, right = classify(ar, f), classify(ar, g)
    if min(left.dimension, right.dimension) >= 0:
        if left.dimension == 3 or right.dimension == 3 or f == g or f == tuple(-v for v in g):
            shared = g if left.dimension == 3 else f
            info = right if left.dimension == 3 else left
            if info.dimension in (0, 1):
                # The real zero set of a semidefinite centered form is its
                # critical locus. A derivative plane removes the common
                # complex surface without losing any real points.
                grad = _gradient(shared, ZERO)
                i = next(i for i in range(3) if shared[i])
                normal = tuple(_gradient(shared, v)[i]-grad[i] for v in AXES)
                carriers = ((0,)*6+normal+(grad[i],), shared)
                shared = ()
                views, again = _views(ar, *carriers, frame_hint)
                require(not again, "unresolved critical locus")
        else:
            views, common = _views(ar, f, g, frame_hint)
            if common:
                shared, residual = common
                if residual:
                    carriers = residual
                    views, again = _views(ar, *carriers, frame_hint)
                    require(not again, "unresolved residual after factoring")
    if any(carriers[0][:6]) and not any(carriers[1][:6]):
        carriers = carriers[::-1]
    answer = (origin, scale, forms, clips, shared, carriers)
    if not views:
        return SectionGraph(*answer, (0, 0), 0, ONE, (), (), (), watches)
    base = views[0]
    levels = ar.squarefree(base.minors[base.rank-1])
    factors = [levels] if len(levels) > 1 else []

    def add_zeros(weight):
        nonlocal levels
        levels = ar.union(levels, base.drop(weight, critical=True), factors=factors)

    if shared:
        # Split the residual line at the shared plane. If the entire
        # line belongs to that plane, its set is already in the overlay.
        locus = next(base.weights((shared,)))[0]
        if all(not p for p in base._weighted(locus, base.rank)[:base.rank]):
            return SectionGraph(*answer, (0, 0), 0, ONE, (), (), (), watches)
        add_zeros(locus)
    weights = tuple(base.weights(clips))
    watched = tuple(base.weights(watches))
    if weights or watched:
        add_zeros(base.u)
        # When U is generically invertible all exceptional uses of the
        # alternate lift occur at already isolated zeros of its norm.
        persistent = base.other and (base.rank < base.degree or not base._norm(base.u))
        for first, other in weights+watched:
            add_zeros(first)
            if other and persistent:
                add_zeros(other)
    if transfer is not None:
        # A previous cut can have algebraic endpoints in another projection.
        # Pull their defining polynomial back onto every admissible lift.
        coordinate, old = transfer
        add_zeros(base.level_weight(coordinate, old, False))
        if base.other and not base._minor(base._weighted(base.u, base.rank), base.rank):
            add_zeros(base.level_weight(coordinate, old, True))
    levels = ar.union(levels, extra, factors=factors)
    ar.h.charge(2048*len(levels))
    events = tuple(_event(ar, root, views, clips, watches) for root in ar.union_roots(factors))
    nodes = tuple((i, j) for i, e in enumerate(events) for j, keep in enumerate(e.kept) if keep)
    ends, arcs = _slabs(ar, base, events, weights, tuple(base.weights(forms)), watched)
    return SectionGraph(*answer, base.frame, base.k, levels, events, nodes+ends, arcs, watches)


def _condition(ar, origin, scale, forms, clips):
    """Try a local origin from independent rows of the two gradients.

    Translation is exact even when the remaining rows are inconsistent.
    It is only an optimization: use it if the actual primitive coefficient
    height decreases, accounting for the clips as well.
    """
    if all(width(f[:6]) >= width(f[6:9]) for f in forms):
        return origin, forms, clips
    rows = []
    for c in forms:
        a, b, d, e, f, g, u, v, w, _ = c
        ar.batch(16, width(c)+1)
        if any(c[:6]):
            rows.extend(((2*a, e, f, u), (e, 2*b, g, v), (f, g, 2*d, w)))
        else:
            rows.append((u, v, w, c[9]))
    basis = {}
    for raw in rows:
        ar.batch(48, 4*(width(raw)+max((_width(r) for r in basis.values()), default=0)))
        row = tuple(Q(v) for v in raw)
        for j, r in basis.items():
            row = tuple(a-row[j]*b for a, b in zip(row, r))
        j = next((i for i in range(3) if row[i]), None)
        if j is not None:
            basis[j] = tuple(a/row[j] for a in row)
            if len(basis) == 3:
                break
    point = [Q(0)]*3
    for j in reversed(basis):
        row = basis[j]
        ar.batch(12, 4*(_width(row)+_width(point)))
        point[j] = -row[3]-sum(a*b for a, b in zip(row, point))
    if not any(point):
        return origin, forms, clips
    all_forms = forms+clips
    height = max(map(width, all_forms))
    moved = []
    for c in all_forms:
        ar.batch(120, 4*_width(point)+width(c))
        shifted = ar.integers(substitute(c, point, AXES))
        if width(shifted) >= height:
            return origin, forms, clips
        moved.append(shifted)
    ar.batch(12, 2*(_width(point)+_width(origin+(scale,))))
    offset = tuple(o+scale*d for o, d in zip(origin, point))
    return offset, tuple(moved[:2]), tuple(moved[2:])


def intersect(first, second, *, clips=(), watches=(), h=None):
    """Exact incidence in a common frame, independent of solid operations.

    Inputs are implicit.Form or existing analytic Surface instances.
    An overlay preserves the original constraints for a later bounded
    arrangement. Watches split arcs into constant-sign intervals.
    No part of a failed computation is returned or installed.
    """
    h = _builder_h(h)
    h.stress()
    if any(type(q) not in (tuple, list) for q in (clips, watches)):
        raise MalformedError("expected a sequence of closed clipping forms")
    with h.scope():
        ar = Ring(h)
        h.stress_amount(len(clips)+len(watches))
        h.charge(16384*(2+len(clips)+len(watches)))
        left = from_surface(first, h=h)
        origin, scale = left.origin, left.scale

        def local(surface):
            s = from_surface(surface, h=h)
            if s.origin != origin or s.scale != scale:
                s = s.in_frame(origin, scale, h=h)
            return ar.integers(s.coefficients)

        forms = local(left), local(second)
        constraints = tuple(local(c) for c in clips)
        tracked = tuple(local(c) for c in watches)
        origin, forms, all_cuts = _condition(ar, origin, scale, forms, constraints+tracked)
        n = len(constraints)
        graph = _compute(ar, origin, scale, forms, all_cuts[:n], all_cuts[n:])
        stored = _storage(graph)
    h.charge(stored)
    return graph


def _storage(graph):
    # Account for persistent exact coefficients and rational isolators.
    values = (*graph.origin, graph.scale, *graph.levels, *graph.shared)
    stored = 1536+len(graph.vertices)*144
    stored += sum(80+v.numerator.bit_length()//7+v.denominator.bit_length()//7 for v in values)
    stored += sum(1024+sum(abs(v).bit_length()//7 for v in c) for c in (*graph.equations, *graph.constraints, *graph.watches, *graph.carriers))
    stored += 64*(len(graph.arcs)+len(graph.vertices))*(1+len(graph.watches))
    for event in graph.events:
        stored += 64+sum(48+v.bit_length()//7 for v in event.factor)
        stored += len(event.marks)*(96+16*len(graph.watches))
        stored += 704+sum(160+(v.numerator.bit_length()+v.denominator.bit_length())//7
                          for v in (*event.bounds, *event.cuts))
    for edge in graph.arcs:
        stored += 704+sum(160+(v.numerator.bit_length()+v.denominator.bit_length())//7
                          for v in (*edge.t_bounds, edge.x))
    return stored


def _plus(a, b):
    return a[0]+b[0], a[1]+b[1]


def _times(a, b):
    values = (a[0]*b[0], a[1]*b[0], a[0]*b[1], a[1]*b[1])
    return min(values), max(values)


def _enclose(poly, x, t):
    out = (0, 0)
    for row in reversed(poly):
        val = (0, 0)
        for c in reversed(row):
            val = _plus(_times(val, x), (c, c))
        out = _plus(_times(out, t), val)
    return out


def _box(ar, graph, item, tol):
    a, b = graph.frame
    if type(item) is int and 0 <= item < len(graph.arcs):
        arc = graph.arcs[item]
        x = arc.x, arc.x
        root = None
        k = graph.k
    elif (type(item) is tuple and len(item) == 2 and all(type(v) is int for v in item)
          and 0 <= item[0] < len(graph.events)):
        event = graph.events[item[0]]
        j = item[1]
        if j < 0 or j >= len(event.kept) or not event.kept[j]:
            raise MalformedError("no retained point in that event bucket")
        root = event.root(ar)
        k = event.k
    else:
        raise MalformedError("expected an arc index or a finite event vertex")

    data = ar.eliminate(*graph.carriers, graph.frame, k)
    require(data and data[0], "missing point projection")
    view = View(ar, graph.frame, k, data)
    if root is None:
        p = ar.squarefree(ar.evaluate_x(view.r, arc.x))
        t_root = Root(ar, p, *arc.t_bounds)
        alt = not t_root.sign(ar.evaluate_x(view.u, arc.x))
    else:
        alt = not view.signs(view.u, root, event.rank, event.cuts)[j]
        # Within this isolating bucket there is exactly one distinct
        # root. For odd multiplicity its two side signs alone certify
        # each bisection. Even contacts still need the signature query.
        sign = 1 if view.lead > 0 else -1
        left = root.sign(view.at_cut(event.cuts[j-1])) if j else sign*(-1)**view.degree
        right = root.sign(view.at_cut(event.cuts[j])) if j < len(event.cuts) else sign
        require(left and right, "event separator coincides with a root")

        def compare(q):
            if left != right:
                return right*root.sign(view.at_cut(q))
            return view.query(root, event.rank, UNIT, q)+len(event.kept)-2*j-1

        # A finite barrier on the opposite side can itself lie beyond ±1.
        lo = event.cuts[j-1] if j else min(Q(-1), event.cuts[0]-1 if event.cuts else Q(-1))
        hi = event.cuts[j] if j < len(event.cuts) else max(Q(1), lo+1)
        while compare(lo) > 0:
            ar.batch(8, lo.numerator.bit_length()+1)
            lo *= 2
        while compare(hi) < 0:
            ar.batch(8, hi.numerator.bit_length()+1)
            hi *= 2

    u, v = view.other if alt else (view.u, view.v)
    size = max(width(graph.carriers[0]), width(graph.carriers[1]),
               _width(graph.origin+(graph.scale, tol)))
    while True:
        if root is None:
            t = t_root.a, t_root.b
        else:
            x = root.a, root.b
            t = lo, hi
        ar.batch(144, 8*(size+_width(x+t)))
        l, r = _enclose(u, x, t)
        if l > 0 or r < 0:
            z = _times(_enclose(v, x, t), (-Q(1, l), -Q(1, r)))
            y = _plus(t, _times((-k, -k), z))
            # Inverse of the two shears, then return to world coordinates.
            local = _plus(x, _plus(_times((a, a), y), _times((b, b), z))), y, z
            box = tuple((o+graph.scale*p, o+graph.scale*q)
                        for (p, q), o in zip(local, graph.origin))
            if all(q-p <= tol for p, q in box):
                return box
        if root is None:
            t_root.refine()
        else:
            root.refine()
            if lo != hi:
                mid = (lo+hi)/2
                sign = compare(mid)
                if sign <= 0:
                    lo = mid
                if sign >= 0:
                    hi = mid


def point_box(graph, item, *, tolerance=1e-8, h=None):
    """Certified XYZ intervals for a finite node or one witness of an open arc.

    Refinement is local. No cached order or event interval in the graph
    changes even when the caller's resource context interrupts the work.
    """
    h = _builder_h(h)
    with h.scope():
        ar = Ring(h)
        tol = _number(h, tolerance)
        if tol <= 0:
            raise MalformedError("positive point tolerance required")
        box = _box(ar, graph, item, tol)
    h.charge(1536+sum(_width(pair)//3 for pair in box))
    return box
