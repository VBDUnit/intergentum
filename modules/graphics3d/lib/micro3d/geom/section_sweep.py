# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Exact transverse slices of an arrangement of implicit surfaces.

Use x = X-aY-bZ, t = Y+kZ and z = Z. A sheet is the unique lift
with a given sign of dF/dz. Its rim is itself a section F = dF/dz = 0.
Consequently two boundaries on one sheet cannot exchange order inside
an open slab: equality of t there would imply the very same spatial
point. This holds for tangent branches as well as transverse ones.
"""
from dataclasses import dataclass, replace
from fractions import Fraction as Q
from functools import cmp_to_key
from itertools import combinations
from math import isqrt

from ..core.errors import CoreGapError
from ._exact import Root, require, width, isolate_grid
from ._projection import Projection, Ring, View, projection_data
from ._ray_order import Lines
from .implicit import _width, substitute, ZERO, classify
from .quadric_graph import Event, _compute, _event, _box, _storage
from .section_events import _frames, align_overlaps, same_event


def _cmp(p, q):
    """Compare two real algebraic numbers without a distance threshold."""
    ar = p.ar
    ar.h.stress()
    if p is q:
        return 0
    d = None
    while True:
        ar.batch(8, 2*_width((p.a, p.b, q.a, q.b)))
        lo, hi = max(p.a, q.a), min(p.b, q.b)
        if p.b <= q.a:
            return -1
        if q.b <= p.a:
            return 1
        if d is None:
            d = p.p if p.p == q.p else ar.common(p.p, q.p)
            if len(d) > 1 and (ar.at(d, lo) > 0) != (ar.at(d, hi) > 0):
                return 0
        p.refine()
        q.refine()


def _ordered(h, rows):
    """Group proven equal roots, retaining the records from every source."""
    h.stress_amount(1+len(rows)*(1+len(rows).bit_length()))
    h.charge(384*(1+len(rows)))
    groups = []
    rows.sort(key=cmp_to_key(lambda a, b: _cmp(a[0], b[0])))
    for root, item in rows:
        if not groups or _cmp(groups[-1][0], root):
            groups.append((root, []))
        groups[-1][1].append(item)
    return groups


def _samples(ar, roots):
    if not roots:
        yield Q(0)
        return
    ar.batch(4, _width((roots[0][0].a, roots[-1][0].b))+4)
    yield roots[0][0].a
    for (p, _), (q, _) in zip(roots, roots[1:]):
        ar.batch(8, 2*_width((p.b, q.a))+2)
        require(p.b <= q.a or _cmp(p, q) < 0, "disordered event levels")
        yield (p.b+q.a)/2
    yield roots[-1][0].b


def _basis(frame, k):
    a, b = frame
    return ((1, 0, 0), (a, 1, 0), (b-a*k, -k, 1))


def _directions(h):
    """Enumerate in growing boxes. A single bad direction never proves emptiness."""
    for frame in _frames(h):
        r = max(map(abs, frame))
        for i in range(2*(r+2)+1):
            h.stress()
            yield frame, (i+1)//2 if i%2 else -i//2


def _rim(ar, f):
    """Split an isolated critical value into chart boundaries.

    For A*z²+B*z+C=0, (dF/dz)² = D = B²-4AC. If D is positive definite
    about a zero minimum, the two real sheets meet at an isolated interior
    point. Gluing away all sweep cuts would hide it inside a face.
    D = dtt*(t-L(x))² + c*(x-x0)² with integer dtt >= 1 and c > 0.
    Cutting at dF/dz = D_t gives two real generators through the point:
    D-D_t² changes the first coefficient to dtt*(1-4*dtt) < 0.
    """
    ar.batch(96, 12*width(f)+24)
    a, b, c, e, u, v, r, s, w, q = f
    xx, tt, xt = u*u-4*c*a, v*v-4*c*b, 2*u*v-4*c*e
    x, t, constant = 2*u*w-4*c*r, 2*v*w-4*c*s, w*w-4*c*q
    det = 4*xx*tt-xt*xt
    if tt > 0 and det > 0 and constant*det == tt*x*x-xt*x*t+xx*t*t:
        return u-xt, v-2*tt, 2*c, w-t
    return None


def _projection(h, equations, frame, k):
    n = len(equations)
    r = max(map(abs, frame))
    trial = Ring(h)
    axes = _basis(frame, k)
    trial.batch(160*n, 3*max(map(width, equations))+16*r.bit_length()+8)
    local = tuple(substitute(f, ZERO, axes) for f in equations)
    if any(not (f[2] if any(f[:6]) else f[8]) for f in local):
        return None
    # A nonzero leading coefficient makes every lift finite. Also
    # require finite x projection of the silhouettes and sections.
    a, b = frame
    def world(row):
        x, t, z, offset = row
        return (0,)*6+(x, t-a*x, z+k*t-b*x, offset)

    derivatives = tuple(world((f[4], f[5], 2*f[2], f[8])) for f in local)
    table = list(equations+derivatives)
    h.stress_amount(1+n*n)
    h.charge(256*(1+n*n))
    pairs = list(combinations(range(n), 2))
    for i, f in enumerate(local):
        if f[2]:
            rim = _rim(trial, f)
            pairs.append((i, len(table) if rim else n+i))
            if rim:
                table.append(world(rim))
    table, pairs = tuple(table), tuple(pairs)
    for i, j in pairs:
        f, g = table[i], table[j]
        if any(f[:6]) and not any(g[:6]):
            f, g = g, f
        projection = trial.eliminate(f, g, frame, k)
        if not projection or not projection[0]:
            return None
        p = projection[0]
        if len(p[-1]) != 1 or any(len(c)+j > len(p) for j, c in enumerate(p)):
            return None
    return local, table, pairs


def _graphs(ar, origin, scale, equations):
    h = ar.h
    for f in equations:
        info = classify(ar, f)
        if info.dimension != 2 or info.kind in ("double_plane", "crossing_planes", "parallel_planes"):
            raise CoreGapError("solid boundary needs separate regular support factors",
                               code="SECTION_FACTOR", hint="Supply each plane as a separate inequality.")
    for frame, k in _directions(h):
        try:
            with h.scope():
                projection = _projection(h, equations, frame, k)
                if projection is None:
                    continue
                local, table, pairs = projection
                h.charge(4096+256*len(pairs))
                data = [((table[i], table[j]), table, None) for i, j in pairs]
                graphs = []
                for pair, watches, _ in data:
                    with h.scope():
                        g = _compute(Ring(h), origin, scale, pair, (), watches, frame_hint=frame)
                        require(not g.shared, "undecomposed common surface factor")
                        size = _storage(g)
                    h.charge(size)
                    graphs.append(g)

                def incident(i, arc, j):
                    a, b = pairs[j]
                    return arc.marks[a] == arc.marks[b] == 0

                align_overlaps(h, graphs, data, incident)
                size = sum(_storage(g) for g in graphs)
        except CoreGapError as exc:
            if exc.code != "SECTION_PROJECTION":
                raise
            continue
        return frame, k, local, pairs, graphs, size


@dataclass(eq=False, slots=True)
class Site:
    graph: object
    key: tuple
    level: int
    marks: tuple


@dataclass(eq=False, slots=True)
class Track:
    graph: object
    index: int
    start: object
    end: object
    low: int
    high: int
    marks: tuple
    incident: tuple

    def at(self, level):
        return self.start if self.low == level else self.end if self.high == level else self


def sheets(marks, n):
    for i in range(n):
        if not marks[i]:
            sign = marks[n+i]
            if not sign:
                yield i, -1
            yield i, sign or 1


def _incidence(ar, pairs, graphs, n):
    """Share exact nodes and keep one owner for each coincident open track."""
    h = ar.h
    items = []
    for i, graph in enumerate(graphs):
        h.stress_amount(1+len(graph.events))
        h.charge(1024*len(graph.events))
        for j, event in enumerate(graph.events):
            items.append((event.root(ar), (i, j)))
    levels = _ordered(h, items)
    nodes = []
    at = {}
    for level, (_, rows) in enumerate(levels):
        by_signature = {}
        h.charge(512)
        current = []
        for i, j in rows:
            g = graphs[i]
            for m, marks in enumerate(g.events[j].marks):
                h.stress_amount(1+len(marks))
                h.charge(1280)
                bucket = by_signature.setdefault(marks, [])
                key = (j, m)
                site = next((v for v in bucket if same_event(h, v.graph, v.key, g, key)), None)
                if site is None:
                    site = Site(g, key, level, marks)
                    current.append(site)
                    bucket.append(site)
                at[i, key] = site
        nodes.append(current)
    tracks = []
    for i, g in enumerate(graphs):
        h.stress_amount(1+len(g.arcs))
        for j, arc in enumerate(g.arcs):
            # All supports and polar planes were watched throughout each
            # open branch. A proper pair containing it has the same split
            # levels after align_overlaps, even if its projection differs.
            h.stress_amount(1+i)
            if any(not arc.marks[pairs[r][0]] and not arc.marks[pairs[r][1]]
                   for r in range(i)):
                continue
            h.stress_amount(1+n)
            h.charge(1024+256*n)
            start, end = at.get((i, arc.start)), at.get((i, arc.end))
            low = start.level if start else -1
            high = end.level if end else len(levels)
            require(low < high, "unresolved section extent")
            incident = tuple(sheets(arc.marks, n))
            tracks.append(Track(g, j, start, end, low, high, arc.marks, incident))
    return levels, nodes, tracks


def _transverse_roots(ar, p):
    """Short open enclosures for ordering a regular fiber, in exact arithmetic.

    There is no prescribed number of accurate bits. A fixed dyadic grid
    is just a sorting filter. Strict exterior endpoints are needed even
    when a rational root lies on a grid point. A double root must carry
    a square-free defining polynomial for subsequent sign queries.
    """
    shift = 12
    if len(p) not in (2, 3):
        roots = ar.roots(p)
        for root in roots:
            # One broad eliminant can otherwise join many unrelated
            # enclosures. Subdivide within its certified open isolator.
            n, d, exact = isolate_grid(root, shift)
            ar.batch(8, max(n.bit_length(), d.bit_length())+2)
            ar.h.charge(512+n.bit_length()+d.bit_length())
            root.a = Q(n-int(exact), d)
            root.b = Q(n+1, d)
        return roots
    bits = width(p)+shift+4
    ar.batch(32, 2*bits+4)
    if len(p) == 2:
        c, b = p
        d = abs(b)
        n = (-c if b > 0 else c)<<shift
        intervals = [(n-1, n)]
    else:
        c, b, a = p
        disc = b*b-4*a*c
        if disc < 0:
            return []
        d = 2*abs(a)
        n = (-b if a > 0 else b)<<shift
        if not disc:
            p = b, 2*a
            intervals = [(n-1, n)]
        else:
            t = isqrt(disc << (2*shift))
            # t <= sqrt(D) * 2^shift < t+1. Pad the outer end of
            # each bound to include equality at a perfect square.
            intervals = [(n-t-1, n-t), (n+t-1, n+t)]
    pairs = [(lo//d, hi//d+1) for lo, hi in intervals]
    if len(pairs) == 2 and pairs[0][1] > pairs[1][0]:
        return ar.roots(p)
    ar.h.charge(256+len(pairs)*(768+bits))
    return [Root(ar, p, Q(lo, 1 << shift), Q(hi, 1 << shift)) for lo, hi in pairs]


def _separate(ar, points):
    """Group overlapping enclosures before doing exact algebraic comparisons.

    Sorting lower bounds alone cannot order roots. Each overlapping chain
    is resolved with the ordinary exact comparator. No later refinement
    can break the strict order between two disjoint open chains.
    """
    n = len(points)
    ar.h.stress_amount(1+n)
    if not n:
        return []
    bits = max(_width((p.a, p.b)) for p, _ in points)
    # A single large denominator must not inflate all sorting costs.
    if bits >= 128:
        return _ordered(ar.h, points)
    ar.batch(4*n*(n.bit_length()+2), 2*bits+2, slots=24)
    ar.h.charge(1024+640*n)
    points.sort(key=lambda pair: pair[0].a)
    out = []
    first = 0
    while first < n:
        root, item = points[first]
        end, last = first+1, root.b
        while end < n and points[end][0].a < last:
            last = max(last, points[end][0].b)
            end += 1
        if end == first+1:
            out.append((root, [item]))
        else:
            out.extend(_ordered(ar.h, points[first:end]))
        first = end
    return out


def _project(ar, graph, x, k, projections):
    """For every spatial root in its native order, find t in the common view.

    Distinct points on *different* sheets can have exactly equal projected t.
    Counting resultant roots alone would lose the second such point.
    """
    native, target = projections[id(graph)]
    base = Projection(ar, graph.frame, graph.k, native)
    p = ar.evaluate_x(base.r, x)
    roots = _transverse_roots(ar, p)
    if graph.k == k:
        return roots
    out = _transverse_roots(ar, ar.evaluate_x(target[0], x))
    require(out, "lost transverse projection")
    event = Event((x, x), k, tuple(q.b for q in out[:-1]), (True,)*len(out), len(out))
    mapped = []
    for root in roots:
        u, v, _ = base.lift(x, root)
        mapped.append(out[base.label(event, root, u, v)])
    return mapped


def _stacks(ar, local, x, groups):
    lines = Lines(ar, local, x)
    for j, t in enumerate(_samples(ar, groups)):
        ray = lines.at(t)
        if j and len(groups[j-1][1]) == 1:
            track = groups[j-1][1][0]
            row = ray.transition(before, row, track.incident)
        else:
            # First witness, or several spatial events at the same t.
            row = ray.full()
        yield t, row
        before = ray


def _fiber(ar, local, active, x, k, projections):
    """Regular t-intervals and the z stacks above them at one slab witness."""
    h = ar.h
    h.stress_amount(1+len(active))
    h.charge(1024*(1+len(active)))
    known = {}
    points = []
    for track in active:
        g = track.graph
        if id(g) not in known:
            known[id(g)] = _project(ar, g, x, k, projections)
        points.append((known[id(g)][g.arcs[track.index].order], track))
    groups = _separate(ar, points)
    cuts = {}
    for j, (_, group) in enumerate(groups):
        for track in group:
            h.stress_amount(1+len(track.incident))
            h.charge(768*(1+len(track.incident)))
            for sheet in track.incident:
                chain = cuts.setdefault(sheet, [])
                require(not chain or chain[-1][0] != j, "undivided coincident tracks")
                chain.append((j, track))
    # Every crossing advances only the affected sheets. Keep one immutable
    # (sheet, previous, next) record per interval, shared by every witness
    # in that interval. Apply all simultaneous events before reading a row,
    # including changes on sheets absent from the previous stack.
    h.stress_amount(1+len(local)+len(groups)+sum(map(len, cuts.values())))
    h.charge(2048+1024*len(local)+512*len(groups))
    updates = [[] for _ in range(len(groups)+1)]
    current = {(i,s): ((i,s), None, None) for i in range(len(local)) for s in (-1,1)}
    for sheet, chain in cuts.items():
        current[sheet] = sheet, None, chain[0][1]
        for pos, (j, track) in enumerate(chain):
            following = chain[pos+1][1] if pos+1 < len(chain) else None
            updates[j+1].append((sheet, track, following))
    stacks = []
    for j, (t, stack) in enumerate(_stacks(ar, local, x, groups)):
        h.stress_amount(1+len(stack)+len(updates[j]))
        h.charge(512+32*len(stack))
        for item in updates[j]:
            current[item[0]] = item
        stacks.append((t, tuple(map(current.__getitem__, stack))))
    return {s: tuple(a for j, a in row) for s, row in cuts.items()}, tuple(stacks)


def _mark(ar, item, level, k, precision):
    """Enclose t on an exceptional fiber, including an unrelated through-track."""
    g = item.graph
    if isinstance(item, Site):
        key = item.key
    else:
        p = Root(ar, level.p, level.a, level.b)
        view = View(ar, g.frame, g.k, ar.eliminate(*g.carriers, g.frame, g.k))
        event = _event(ar, p, (view,), (), ())
        key = 0, g.arcs[item.index].order
        g = replace(g, levels=p.p, events=(event,))
    _, y, z = _box(ar, g, key, precision)
    ar.batch(8, 3*_width(y+z)+abs(k).bit_length())
    return y[0]+k*z[k<0], y[1]+k*z[k>=0]


def _order(ar, level, k, left, right, sites):
    """Merge limits in one lifted sheet. Collapse only certified equal sites.

    An isolated contact need not appear on either open slice. Use a fresh
    exact enclosure only where the two inherited orders leave a choice.
    """
    h = ar.h
    count = len(left)+len(right)+len(sites)
    h.stress_amount(1+count)
    h.charge(2048*(1+count))
    after = {a: set() for row in (left, right, sites) for a in row}
    degree = dict.fromkeys(after, 0)
    for row in (left, right):
        for a, b in zip(row, row[1:]):
            if a is not b and b not in after[a]:
                after[a].add(b)
                degree[b] += 1
    free = {a for a in degree if not degree[a]}
    result = []
    while free:
        h.stress_amount(1+len(free))
        if len(free) == 1:
            item = free.pop()
        else:
            eps = Q(1)
            while True:
                ar.batch(1+len(free), eps.denominator.bit_length()+8)
                with h.scope():
                    intervals = [(_mark(Ring(h), v, level, k, eps), v) for v in free]
                    (lo, hi), item = min(intervals, key=lambda a: a[0][0])
                    if all(other is item or p > hi for (p, _), other in intervals):
                        break
                eps /= 256
            free.remove(item)
        result.append(item)
        for v in after[item]:
            degree[v] -= 1
            if not degree[v]:
                free.add(v)
    require(len(result) == len(after), "inconsistent order across an exceptional section")
    return tuple(result)


@dataclass(slots=True)
class Slice:
    x: Q
    cuts: dict
    stacks: tuple


class Sweep:
    """Shared arrangement of distinct primitive equations, before region selection."""
    def __init__(self, h, origin, scale, equations):
        ar = Ring(h)
        n = len(equations)
        h.stress_amount(1+n*n)
        h.charge(8192+1024*n+192*n*n)
        self.origin, self.scale = origin, scale
        self.equations = equations
        frame, k, local, pairs, graphs, size = _graphs(ar, origin, scale, equations)
        h.charge(2048+1024*n+384*len(graphs))
        self.frame, self.k, self.local = frame, k, local
        self.graphs = tuple(graphs)
        h.charge(size)
        levels, self.sites, self.tracks = _incidence(ar, pairs, graphs, n)
        self.slices = []
        self.orders = []
        self.initial = tuple(1 if (c[2] or -c[8]) > 0 else -1 for c in local)
        # Slab witnesses vary in x only. Eliminate once per direction on
        # active graphs, outside the per-slab scope. No roots are shared.
        h.stress_amount(1+len(self.tracks))
        start = h.live_bytes
        h.charge(2048+192*len(graphs)+1024*len(self.tracks))
        projections = {}
        starts, stops, active = {}, {}, {}
        for index, track in enumerate(self.tracks):
            starts.setdefault(track.low+1, []).append(index)
            stops.setdefault(track.high+1, []).append(index)
            g = track.graph
            if id(g) not in projections:
                native = projection_data(h, g, g.k)
                target = native if g.k == k else projection_data(h, g, k)
                projections[id(g)] = native, target
                del native, target
        projection_bytes = h.live_bytes-start
        for j, x in enumerate(_samples(ar, levels)):
            # A track crosses exactly the slabs low < j <= high.
            h.stress_amount(1+len(stops.get(j, ()))+len(starts.get(j, ())))
            for index in stops.get(j, ()):
                del active[index]
            for index in starts.get(j, ()):
                active[index] = self.tracks[index]
            with h.scope():
                cuts, stacks = _fiber(Ring(h), local, active.values(), x, k, projections)
                cost = 2048+_width((x,))//7+512*n+sum(384+320*len(r) for r in cuts.values())
                cost += sum(512+32*len(row)+_width((t,))//7 for t, row in stacks)
            h.charge(cost)
            size += cost
            self.slices.append(Slice(x, cuts, stacks))
        del starts, stops, active
        projections.clear()
        h.release(projection_bytes)
        for j, (level, _) in enumerate(levels):
            a, b = self.slices[j].cuts, self.slices[j+1].cuts
            h.stress_amount(1+len(a)+len(b)+n*len(self.sites[j]))
            h.charge(512*(1+len(a)+len(b)+n*len(self.sites[j])))
            sites = {}
            for v in self.sites[j]:
                for sheet in sheets(v.marks, n):
                    sites.setdefault(sheet, []).append(v)
            order = {}
            for s in a.keys() | b.keys() | sites.keys():
                with h.scope():
                    h.charge(256+64*(len(a.get(s, ()))+len(b.get(s, ()))))
                    left = tuple(t.at(j) for t in a.get(s, ()))
                    right = tuple(t.at(j) for t in b.get(s, ()))
                    values = _order(Ring(h), level, k, left, right, sites.get(s, ()))
                h.charge(256+64*len(values))
                size += 256+64*len(values)
                order[s] = values
            self.orders.append(order)
        # Keep algebraic endpoints also for levels containing no real site.
        h.charge(512*len(levels))
        self.levels = tuple((p.p, p.a, p.b) for p, _ in levels)
        size += sum(512+_width((p.a, p.b))//3 for p, _ in levels)
        self.size = size+8192+4096*n+1024*len(graphs)+1024*len(self.tracks)
        self.size += 128*sum(len(a.incident) for a in self.tracks)
        self.size += sum(2048+1024*len(row) for row in self.sites)
