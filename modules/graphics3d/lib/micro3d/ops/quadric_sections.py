# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Prepare bounded spatial intervals. Does not select regions or install a B-rep.

One input describes one geometric section and its original trim domain.
Faces and BEdges are references for provenance, never targets for mutation.
"""
from dataclasses import dataclass

from ..core.errors import CoreGapError, MalformedError
from ..core.limits import _builder_h
from ..geom._exact import require, width
from ..geom._projection import Ring
from ..geom.implicit import Chart, Form, _number, from_surface
from ..geom.quadric_graph import _condition, _storage, point_box
from ..geom.section_curve import SectionCurve, _numeric
from ..geom.section_events import aligned, align_overlaps, same_arc, same_event, split_in_parent
from .section_graph import Interval, Partition, _Node
from .trim_domain import Trim, combine, edge_supports, face_trim


@dataclass(frozen=True, slots=True, eq=False)
class Request:
    first: object
    second: object
    domain: Trim = None
    faces: tuple = ()
    source: object = None
    parent: SectionCurve = None

    @classmethod
    def faces_with_trims(cls, a, b, *, tolerance=1e-7, h=None):
        """Read verified bounded B-rep domains. Refuse missing trim equations."""
        h = _builder_h(h)
        parts = [p for face in (a, b) if (p := face_trim(face, tolerance=tolerance, h=h))]
        return cls(a.surface, b.surface, combine("all", parts, h=h) if parts else None, (a, b))

    @classmethod
    def old_edge(cls, edge, *, tolerance=1e-7, h=None):
        h = _builder_h(h)
        h.stress()
        if isinstance(edge.curve, SectionCurve):
            if (edge.t0, edge.t1) != (0, 1):
                raise CoreGapError("bounded branch needs its two original event identifiers",
                                   code="SECTION_PARENT")
            return cls.retained(edge.curve, source=edge, h=h)
        a, b, domain = edge_supports(edge, tolerance=tolerance, h=h)
        return cls(a, b, domain, source=edge)

    @classmethod
    def retained(cls, curve, *, source=None, domain=None, faces=(), h=None):
        h = _builder_h(h)
        h.stress()
        if not isinstance(curve, SectionCurve):
            raise MalformedError("expected an isolated branch")
        g = curve.graph
        a, b = (Form(c, g.origin, g.scale, h=h) for c in g.equations)
        return cls(a, b, domain, faces, source, curve)


@dataclass(frozen=True, slots=True)
class BranchUse:
    """Trace in one regular chart of one support, before material orientation."""
    request: Request
    side: int
    chart: Chart
    branch: SectionCurve

    def uv_box(self, parameter, *, h=None):
        box = self.branch.boxes(parameter, h=h)[0]
        return tuple(v for i, v in enumerate(box) if i != self.chart.axis)

    def lift(self, uv, *, tolerance=1e-8, h=None):
        return self.chart.lift(uv, tolerance=tolerance, h=h)


class SpatialPartition(Partition):
    """A partition awaiting the material and region stage.

    Interval.uses is reserved for oriented boundary uses after classification.
    traces contains the two pre-classification chart uses for each request.
    """
    def __init__(self):
        super().__init__()
        self.graphs = {}
        self.spans = {}
        self.sites = {}
        self.traces = {}
        self.origins = {}
        self.common_areas = {}
        self.junctions = ()
        self.paths = ()

    def install(self, h):
        h.stress()
        raise CoreGapError("spatial intervals still need bounded regions and material classification",
                           code="SECTION_NEEDS_REGIONS")

    def parameters(self, point, *, tolerance=None, h=None):
        """Return every use at a multiple node, without choosing a successor."""
        h = _builder_h(h)
        with h.scope():
            h.stress_amount(1+len(self.intervals))
            h.charge(192*len(self.intervals))
            result = []
            for span in self.intervals:
                with h.scope():
                    t = span.curve.locate(point, tolerance=tolerance, h=h)
                if t is not None:
                    result.append((span, t))
        h.charge(128+128*len(result))
        return tuple(result)


def _derivatives(ar, c):
    ar.batch(40, width(c)+1)
    a, b, d, e, f, g, i, j, k, _ = c
    return tuple((0,)*6+row for row in ((2*a, e, f, i), (e, 2*b, g, j), (f, g, 2*d, k)))


class _Row:
    def __init__(self, ar, request, pair, domain, supports):
        self.request = request
        self.pair = pair
        self.columns = {}
        self.watches = []
        self.gradient = []
        h = ar.h
        h.stress_amount(1+len(supports)+len(domain))
        h.charge(3072+256*(len(supports)+len(domain)))

        def column(c):
            # The input pair already vanishes identically.
            if c in pair:
                return None
            if c not in self.columns:
                self.columns[c] = len(self.watches)
                self.watches.append(c)
            return self.columns[c]

        for c in supports:
            column(c)
        self.domain = tuple(column(c) for c in domain)
        for c in pair:
            self.gradient.append(tuple(column(p) for p in _derivatives(ar, c)))
        self.watches = tuple(self.watches)

    def input(self):
        return self.pair, self.watches, self.request.parent

    def on(self, marks, pair):
        return all(c in self.pair or marks[self.columns[c]] == 0 for c in pair)

    def contains(self, marks, h):
        if self.request.domain is None:
            return True
        signs = tuple(marks[i] if i is not None else 0 for i in self.domain)
        return self.request.domain.locate(signs, h) >= 0

    def charts(self, branch, forms, h):
        result = []
        for i, cols in enumerate(self.gradient):
            h.stress()
            signs = tuple(branch.arc.marks[c] if c is not None else 0 for c in cols)
            # Every derivative zero is a watched event. The chosen chart
            # stays regular throughout the open arc, even across a UV seam.
            axis = next((j for j, sign in enumerate(signs) if sign), None)
            if axis is None:
                raise CoreGapError("support singular along an entire branch", code="SECTION_SINGULAR")
            chart = Chart(forms[i], axis, signs[axis])
            result.append(BranchUse(self.request, i, chart, branch))
        return tuple(result)


def _prepare(ar, requests):
    h = ar.h
    seed = next((r.parent.graph for r in requests if r.parent is not None), None)
    if seed is not None:
        origin, scale = seed.origin, seed.scale
    else:
        first = from_surface(requests[0].first, h=h)
        origin, scale = first.origin, first.scale
    pool = {}

    def add(surface):
        form = from_surface(surface, h=h)
        if form.origin != origin or form.scale != scale:
            form = form.in_frame(origin, scale, h=h)
        c = ar.integers(form.coefficients)
        h.charge(192)
        return pool.setdefault(c, len(pool))

    pairs = [(add(r.first), add(r.second)) for r in requests]
    n = len(pool)
    masks = []
    for r in requests:
        h.stress()
        if r.domain is not None:
            h.stress_amount(len(r.domain.forms))
            h.charge(256*len(r.domain.forms))
        masks.append(tuple(add(f) for f in r.domain.forms) if r.domain else ())
    table = tuple(pool)
    if seed is None and len(table) >= 2:
        origin, first, rest = _condition(ar, origin, scale, table[:2], table[2:])
        table = first+rest
    rows = [_Row(ar, r, (table[a], table[b]), tuple(table[i] for i in mask), table[:n])
            for r, (a, b), mask in zip(requests, pairs, masks)]
    data = [row.input() for row in rows]
    graphs = aligned(h, origin, scale, data, frame=seed.frame if seed is not None else None)
    groups = align_overlaps(h, graphs, data, lambda i, arc, j: rows[i].on(arc.marks, rows[j].pair))
    return graphs, rows, groups


def _select(h, row, g):
    parent = row.request.parent
    if parent is not None:
        allowed, ends = split_in_parent(h, parent.graph, parent.index, g)
    else:
        allowed = range(len(g.arcs))
        ends = g.vertices
    h.stress_amount(1+len(allowed)+len(ends))
    h.charge(512*(1+len(allowed)+len(ends)))
    active = [j for j in sorted(allowed) if row.contains(g.arcs[j].marks, h)]
    nodes = set()
    for i, j in ends:
        if 0 <= i < len(g.events) and row.contains(g.events[i].marks[j], h):
            nodes.add((i, j))
    for j in active:
        a = g.arcs[j]
        if a.start[0] < 0 or a.end[0] >= len(g.events):
            raise CoreGapError("unbounded section in finite partition", code="UNBOUNDED_SECTION",
                               hint="Supply the original face limits, including outer contours.")
        require(a.start in nodes and a.end in nodes, "trim rejected an endpoint of a retained interval")
    return active, nodes


def _nodes(h, partition, graphs, rows, selected, tol):
    pending = []
    for i, (_, sites) in enumerate(selected):
        h.stress_amount(1+len(sites))
        h.charge(512*len(sites))
        for key in sites:
            lo, hi = graphs[i].events[key[0]].bounds
            pending.append((lo, hi, i, key))
    h.stress_amount(1+len(pending)*(1+len(pending).bit_length()))
    pending.sort()
    candidates = []
    at = {}
    for lo, hi, i, key in pending:
        h.stress_amount(1+len(candidates))
        h.charge(1792)
        candidates = [p for p in candidates if p[0] > lo]
        g = graphs[i]
        marks = g.events[key[0]].marks[key[1]]
        node = None
        for _, j, other, existing in candidates:
            if j != i and rows[i].on(marks, rows[j].pair) and same_event(h, g, key, graphs[j], other):
                require(node is None or node is existing, "ambiguous exact vertex")
                node = existing
        if node is None:
            with h.scope():
                box = point_box(g, key, tolerance=tol/4, h=h)
                node = _Node(_numeric(box, tol))
            partition.origins[node] = []
            candidates.append((hi, i, key, node))
        partition.origins[node].append((rows[i].request, key))
        at[i, key] = node
    partition.nodes = tuple(partition.origins)
    partition.junctions = tuple(p for p, origins in partition.origins.items() if len(origins) > 1)
    return at


def _paths(h, out):
    """Group consecutive chart pieces for inspection without losing any event.

    A change of incidence, isolated contact or multiway junction is a stop.
    This says nothing about which side of a singular point contains material.
    """
    h.stress_amount(1+len(out.intervals)+len(out.nodes))
    h.charge(896*(1+len(out.intervals)+len(out.nodes)))
    through = set()
    for site in out.nodes:
        if len(site.incident) != 2:
            continue
        a, b = site.incident
        h.stress_amount(1+len(out.origins[site])+len(out.traces[id(a)])+len(out.traces[id(b)]))
        faces = {r for r, _ in out.origins[site]}
        if all({use.request for use in out.traces[id(span)]} == faces for span in (a, b)):
            through.add(site)
    seen = set()
    paths = []
    for closed in (False, True):
        for first in out.intervals:
            if id(first) in seen:
                continue
            if not closed and first.start in through and first.end in through:
                continue
            site = first.end if first.start in through else first.start
            piece = first
            path = []
            while id(piece) not in seen:
                h.stress()
                seen.add(id(piece))
                forward = piece.start is site
                path.append((piece, forward))
                site = piece.end if forward else piece.start
                if site not in through:
                    break
                a, b = site.incident
                piece = b if a is piece else a
            paths.append(tuple(path))
    return tuple(paths)


def _build(h, requests, tol):
    h.charge(6144*len(requests))
    out = SpatialPartition()
    graphs, rows, groups = _prepare(Ring(h), requests)
    selected = [_select(h, row, g) for row, g in zip(rows, graphs)]
    at = _nodes(h, out, graphs, rows, selected, tol)
    by_ends = {}
    for i, (row, g, (active, nodes)) in enumerate(zip(rows, graphs, selected)):
        h.stress()
        r = row.request
        out.graphs[r] = g
        if g.shared:
            out.common_areas[r] = g.shared
        out.sites[r] = tuple(at[i, key] for key in sorted(nodes))
        forms = tuple(Form(c, g.origin, g.scale, h=h) for c in g.equations)
        spans = []
        for j in active:
            h.stress()
            h.charge(4096)
            a = g.arcs[j]
            start, end = at[i, a.start], at[i, a.end]
            candidates = by_ends.setdefault((groups[i], start, end), [])
            h.stress_amount(1+len(candidates))
            span = None
            for other, k, previous in candidates:
                if same_arc(h, g, j, graphs[other], k):
                    require(span is None, "two different uses claim the same branch")
                    span = previous
            curve = SectionCurve(g, j, tolerance=tol, h=h)
            if span is None:
                # A prepared span always uses the branch's normalised parameter.
                # Never reuse the t range of a source BEdge by coincidence.
                span = Interval(curve, 0, 1, start, end, None, [])
                candidates.append((i, j, span))
                start.incident.append(span)
                end.incident.append(span)
                out.intervals.append(span)
                out.traces[id(span)] = []
            out.traces[id(span)].extend(row.charts(curve, forms, h))
            spans.append(span)
        out.spans[r] = tuple(spans)
        if r.source is not None:
            require(r.source not in out.boundaries, "duplicate original edge request")
            out.boundaries[r.source] = tuple(spans)
        for face in r.faces:
            h.stress_amount(1+len(spans))
            h.charge(128+32*len(spans))
            out.cuts.setdefault(face, []).extend(spans)
    out.traces = {k: tuple(v) for k, v in out.traces.items()}
    for span in out.intervals:
        require(len(out.traces[id(span)]) >= 2, "missing chart use")
    out.paths = _paths(h, out)
    return out


def prepare(requests, *, tolerance=1e-8, h=None):
    """Prepare a set of bounded requests atomically, on a single budget."""
    h = _builder_h(h)
    h.stress()
    tol = _number(h, tolerance)
    if tol <= 0 or type(requests) not in (tuple, list) or not requests:
        raise MalformedError("positive tolerance and finite section requests required")
    with h.scope():
        h.stress_amount(1+len(requests))
        h.charge(512*len(requests))
        if not all(isinstance(r, Request) for r in requests) or len(set(requests)) != len(requests):
            raise MalformedError("expected distinct requests")
        result = _build(h, requests, tol)
        size = 4096+3072*len(result.nodes)+8192*len(requests)
        for r, graph in result.graphs.items():
            size += _storage(graph)+16384+192*len(result.sites[r])
            size += (3072+64*len(r.faces))*len(result.spans[r])
    h.charge(size)
    return result
