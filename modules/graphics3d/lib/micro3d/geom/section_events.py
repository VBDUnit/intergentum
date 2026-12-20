# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Incidence certificates for multiple implicit sections in a common sweep.

Two overlapping coordinate boxes are only candidates. Equality needs the
same algebraic level, both carrier equations and the same separated root.
No spatial snapping and no dependence on the choice of angular seam.
"""

from fractions import Fraction as Q
from math import lcm

from ..core.errors import CoreGapError
from .implicit import _dot, _width
from ._exact import ONE, Root, require
from ._projection import Ring, View
from .quadric_graph import _compute, _storage


def _share_level(ar, p, a, q, b):
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    if lo >= hi:
        return False
    # Open isolators, both squarefree. At most one common root inside.
    d = p if p == q else ar.common(p, q)
    return len(d) > 1 and (ar.at(d, lo) > 0) != (ar.at(d, hi) > 0)


def _line(k, value):
    n, d = value.numerator, value.denominator
    return (0,)*7+(d, k*d, -n)


def _same_frame(a, b):
    require((a.origin, a.scale, a.frame) == (b.origin, b.scale, b.frame),
            "different spatial sweep frames")


def same_event(h, a, va, b, vb):
    """Exact comparison. Separators may come from different t projections."""
    h.stress()
    if a is b:
        return va == vb
    _same_frame(a, b)
    i, j = va
    l, m = vb
    e, f = a.events[i], b.events[l]
    with h.scope():
        ar = Ring(h)
        if not _share_level(ar, e.factor, e.bounds, f.factor, f.bounds):
            return False
        view = View(ar, a.frame, e.k, ar.eliminate(*a.carriers, a.frame, e.k))
        x = e.root(ar)
        # If both carriers vanish and the point is between these two
        # barriers, separation on b guarantees the same spatial point.
        tests = list(b.carriers)
        expected = [0, 0]
        if m:
            tests.append(_line(f.k, f.cuts[m-1]))
            expected.append(1)
        if m < len(f.cuts):
            tests.append(_line(f.k, f.cuts[m]))
            expected.append(-1)
        for row, sign in zip(view.event_signs(tests, x, e.rank, len(e.kept), e.cuts), expected):
            if row[j] != sign:
                return False
        return True


def same_arc(h, a, ia, b, ib):
    """Compare open branches on an aligned slab, including parallel arcs
    with the very same two endpoints. The watches must include the carriers
    of the other request, so incidence is constant in the open interval.
    """
    h.stress()
    if a is b:
        return ia == ib
    _same_frame(a, b)
    u, v = a.arcs[ia], b.arcs[ib]
    if u.start[0] != v.start[0] or u.end[0] != v.end[0]:
        return False
    require(a.levels == b.levels or a.levels == tuple(-v for v in b.levels), "coincident carriers require aligned events")
    with h.scope():
        ar = Ring(h)
        first = View(ar, a.frame, a.k, ar.eliminate(*a.carriers, a.frame, a.k))
        other = View(ar, b.frame, b.k, ar.eliminate(*b.carriers, b.frame, b.k))
        x = u.x
        root = Root(ar, ar.squarefree(ar.evaluate_x(first.r, x)), *u.t_bounds)
        other_root = ar.roots(ar.evaluate_x(other.r, x))[v.order]
        _, _, alt = first.lift(x, root)
        tests = (*b.carriers, _line(b.k, other_root.a), _line(b.k, other_root.b))
        for weights, expected in zip(first.weights(tests), (0, 0, 1, -1)):
            if root.sign(ar.evaluate_x(weights[alt], x)) != expected:
                return False
        return True


def split_in_parent(h, original, index, section):
    """Return subarcs and nodes on just the old bounded branch.

    The new decomposition contains all old levels and has the same ordered
    lift. A clipped-away branch with the same x range cannot be resurrected.
    """
    if (original.origin, original.scale, original.frame) != (section.origin, section.scale, section.frame):
        return _transfer(h, original, index, section)
    arc = original.arcs[index]
    require((original.k, original.carriers) == (section.k, section.carriers),
            "old branch projection changed")
    with h.scope():
        ar = Ring(h)

        def find(key):
            event = original.events[key[0]]
            for i, current in enumerate(section.events):
                ar.h.stress()
                if _share_level(ar, event.factor, event.bounds, current.factor, current.bounds):
                    return i
            require(False, "missing original trim end")

        lo, hi = find(arc.start), find(arc.end)
        h.stress_amount(1+len(section.arcs))
        h.charge(192*(hi-lo+1))
        spans = {j for j, a in enumerate(section.arcs)
                 if lo <= a.start[0] < hi and a.order == arc.order}
        nodes = {p for j in spans for p in (section.arcs[j].start, section.arcs[j].end)}
        require(len(spans) == hi-lo and len(nodes) == hi-lo+1, "old trim not covered exactly once")
        for key in (arc.start, arc.end):
            require(any(same_event(h, original, key, section, site) for site in nodes),
                    "old trim endpoints changed")
    h.charge(384*(hi-lo+1))
    return spans, nodes


def _coordinate(ar, origin, scale, original, vector, q=0):
    """D>0 and affine form L such that L/D is the old coordinate minus q."""
    ar.batch(64, 6*_width(origin+(scale,)+original.origin+(original.scale, q)))
    d = tuple((b-a)/original.scale for a, b in zip(original.origin, origin))
    c = _dot(vector, d)-q
    a = tuple(Q(v)*scale/original.scale for v in vector)
    common = lcm(*(v.denominator for v in a+(c,)))
    return (0,)*6+tuple(int(v*common) for v in a+(c,)), common


def _sweep(g):
    a, b = g.frame
    return 1, -a, -b


def _window(ar, origin, scale, old, curve):
    """The witness fixes the connected branch between the two old event levels."""
    arc = curve.arc
    plane = _sweep(old)
    direction = (0, 1, old.k)
    return tuple(_coordinate(ar, origin, scale, old, vector, q)[0] for vector, q in
                 ((plane, arc.x), (direction, arc.t_bounds[0]), (direction, arc.t_bounds[1])))


def _foreign_node(ar, origin, scale, view, root, event, j, original, key):
    """Compare levels and the separating t bucket in a different sweep frame.

    The caller already proved both carrier equations. Rational affine
    transformations are cleared with a positive common denominator.
    """
    i, m = key
    target = original.events[i]
    normal = _sweep(original)
    axis = 0, 1, target.k
    tests = [(normal, target.bounds[0], 1), (normal, target.bounds[1], -1)]
    if m:
        tests.append((axis, target.cuts[m-1], 1))
    if m < len(target.cuts):
        tests.append((axis, target.cuts[m], -1))
    forms = [_coordinate(ar, origin, scale, original, vec, q)[0] for vec, q, _ in tests]
    for col, test in zip(view.event_signs(forms, root, event.rank, len(event.kept), event.cuts), tests):
        if col[j] != test[2]:
            return False
    alt = not view.signs(view.u, root, event.rank, event.cuts)[j]
    pred = _coordinate(ar, origin, scale, original, normal)
    weight = view.level_weight(pred, original.levels, alt)
    return not view.signs(weight, root, event.rank, event.cuts)[j]


def _transfer(h, old, index, section):
    """Follow a certified old open branch after changing the sweep.

    It contains no singularities or splits in its interior. Projection-only
    events on that path must be bivalent. The end tests are exact even if
    another old point shares the same sweep level.
    """
    with h.scope():
        ar = Ring(h)
        arc = old.arcs[index]
        h.stress_amount(1+len(section.vertices)+len(section.arcs))
        h.charge(896*(1+len(section.vertices)+len(section.arcs)))
        links = {}
        for j, a in enumerate(section.arcs):
            links.setdefault(a.start, []).append((j, a.end))
            links.setdefault(a.end, []).append((j, a.start))
        seed = []
        for i, event in enumerate(section.events):
            for j, row in enumerate(event.marks):
                if row[-3:] == (0, 1, -1):
                    seed.append((i, j))
        require(len(seed) == 1, "old branch witness did not transfer uniquely")
        spans, nodes, ends = set(), set(), set()
        pending = [seed[0]]
        while pending:
            h.stress()
            site = pending.pop()
            if site in nodes:
                continue
            nodes.add(site)
            i, j = site
            require(0 <= i < len(section.events), "old interval escaped its finite endpoints")
            event = section.events[i]
            with h.scope():
                trial = Ring(h)
                view = View(trial, section.frame, event.k,
                            trial.eliminate(*section.carriers, section.frame, event.k))
                x = event.root(trial)
                match = next((key for key in (arc.start, arc.end) if
                              _foreign_node(trial, section.origin, section.scale, view,
                                            x, event, j, old, key)), None)
            if match is not None:
                ends.add(match)
                continue
            require(len(links.get(site, ())) == 2, "ambiguous continuation of the old interval")
            for number, other in links[site]:
                spans.add(number)
                pending.append(other)
        require(ends == {arc.start, arc.end} and len(nodes) == len(spans)+1,
                "incomplete interval after projection change")
    h.charge(384*(len(nodes)+len(spans)))
    return spans, nodes


def _rebuild(h, origin, scale, frame, row, levels=ONE):
    pair, watches, parent = row
    ar = Ring(h)
    transfer = None
    if parent is not None:
        g = parent.graph
        if (origin, scale, frame) == (g.origin, g.scale, g.frame):
            levels = ar.union(levels, g.levels)
        else:
            watches += _window(ar, origin, scale, g, parent)
            transfer = _coordinate(ar, origin, scale, g, _sweep(g)), g.levels
    h.charge(8192*(1+len(watches)))
    return _compute(ar, origin, scale, pair, (), watches, frame_hint=frame,
                    extra=levels, transfer=transfer)


def _directions(h, preferred):
    if preferred is not None:
        yield preferred
    for candidate in _frames(h):
        if candidate != preferred:
            yield candidate



def _frames(h):
    # Enumerate rationally independent choices of the sweep plane normal
    # (1,-a,-b). Every proper pair excludes only a proper algebraic set.
    # Refusals due to resource limits always propagate.
    radius = 0
    while True:
        h.stress()
        if not radius:
            yield 0, 0
        else:
            for i in range(-radius, radius):
                h.stress()
                yield radius, i
                yield -i, radius
                yield -radius, -i
                yield i, -radius
        radius += 1


def aligned(h, origin, scale, rows, frame=None):
    """Prepare requests (pair, watches, old branch) without editing a shell."""
    h.stress()
    h.charge(1024*len(rows))
    for candidate in _directions(h, frame):
        try:
            with h.scope():
                graphs = []
                for row in rows:
                    h.stress()
                    graphs.append(_rebuild(h, origin, scale, candidate, row))
                size = sum(_storage(g) for g in graphs)
            h.charge(size)
            return graphs
        except CoreGapError as exc:
            if exc.code != "SECTION_PROJECTION":
                raise
            # A direction can be good for one pair and parallel to another.
            # Discard the whole attempt, including all its provisional nodes.


def align_overlaps(h, graphs, rows, common):
    """Unify event polynomials only for groups sharing an open component.

    common(i, arc, j) tests exact, constant signs on the open arc. A single
    meeting point does not force the rest of the two curves to share levels.
    """
    h.stress()
    count = len(graphs)
    h.charge(512*count)
    groups = list(range(count))

    def root(i):
        while groups[i] != i:
            h.stress()
            groups[i] = groups[groups[i]]
            i = groups[i]
        return i

    for i, a in enumerate(graphs):
        h.stress_amount(1+i)
        if not a.arcs:
            continue
        for j in range(i):
            if not graphs[j].arcs or root(i) == root(j):
                continue
            h.stress_amount(1+len(a.arcs))
            if any(common(i, arc, j) for arc in a.arcs):
                groups[root(i)] = root(j)
    data = {}
    for i in range(count):
        data.setdefault(root(i), []).append(i)
    for indices in data.values():
        if len(indices) < 2:
            continue
        ar = Ring(h)
        levels = ONE
        for i in indices:
            levels = ar.union(levels, graphs[i].levels)
        for i in indices:
            g = graphs[i]
            if g.levels != levels:
                with h.scope():
                    new = _rebuild(h, g.origin, g.scale, g.frame, rows[i], levels)
                    # Normalise the sign of the primitive squarefree polynomial.
                    require(new.levels == levels or new.levels == tuple(-v for v in levels),
                            "inconsistent overlap levels")
                    size = _storage(new)
                h.charge(size)
                graphs[i] = new
    return tuple(root(i) for i in range(count))
