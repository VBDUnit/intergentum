# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Glue selected lifted strips, verify vertex links, then remove sweep cuts.

The two transverse orders at a critical value determine all incident
sectors, including zero-angle sectors. Temporary edges along x = constant
are kept until every vertex link is checked. An isolated contact can lie
strictly inside a face that will have no physical edge at that position.
"""
from dataclasses import dataclass

from ..brep.analytic import AnalyticBoundaryError
from ..brep.regions import RegionMap
from ..brep.topology import BCoEdge, BEdge, BFace, BLoop, BRep, BSolid, BVertex
from ..core.errors import CoreGapError
from ..geom._exact import require
from ..geom.implicit_sheet import SheetSurface
from ..geom.quadric_graph import point_box
from ..geom.section_curve import SectionCurve, _numeric
from .assembly import _connected, _manifold, _shell


@dataclass(eq=False, slots=True)
class _Dart:
    cell: object
    start: tuple
    end: tuple
    track: object
    forward: bool
    following: object = None
    mate: object = None


class _Groups:
    def __init__(self, h, items):
        h.stress_amount(1+len(items))
        h.charge(192*len(items))
        self.h = h
        self.parents = {c: c for c in items}

    def find(self, cell):
        parent = self.parents
        while parent[cell] is not cell:
            self.h.stress()
            parent[cell] = parent[parent[cell]]
            cell = parent[cell]
        return cell

    def join(self, a, b):
        self.parents[self.find(b)] = self.find(a)


def _sides(h, sweep, cell, index):
    """Oriented chart boundary. At a collapsed end the two arcs meet directly."""
    j, s = cell.slab, cell.sheet
    low, high = cell.low, cell.high

    def across(level, increasing):
        key = level, s
        order = sweep.orders[level].get(s, ())
        if key not in index:
            h.stress_amount(1+len(order))
            h.charge(256+144*len(order))
            index[key] = {node: i for i, node in enumerate(order)}
        start = index[key].get(low.at(level))
        end = index[key].get(high.at(level))
        require(start is not None and end is not None and start <= end, "missing strip end")
        for i in (range(start, end) if increasing else range(end-1, start-1, -1)):
            a, b = (level, order[i]), (level, order[i+1])
            yield (level, s, i), a, b, None, increasing

    def along(track, increasing):
        return (track, j), (j-1, track.at(j-1)), (j, track.at(j)), track, increasing

    yield along(low, True)
    yield from across(j, True)
    yield along(high, False)
    yield from across(j-1, False)


def _sectors(h, edge, rays, selected):
    """Cyclic order around an open track in a transverse (t,z) section.

    Immediately to the right of t0 walk up in z, on the left walk down.
    The adjacent regular stack contains every incident root on that side.
    Their order persists to the limit, including tangent branches. Pair
    the two sides of each material sector, then check global ownership.
    """
    if len(edge) == 2:
        yield edge
        return
    track = edge[0].track
    require(track is not None, "invalid incidence on an artificial cut")
    cyclic = []
    for right in (True, False):
        group = {d.cell: d for d in edge if (d.cell.low is track) == right}
        if not group:
            continue
        for row in rays:
            h.stress_amount(1+len(row))
            if row[0].slab != edge[0].cell.slab:
                continue
            ordered = [group[c] for c in row if c in group]
            if len(ordered) == len(group):
                break
        else:
            require(False, "no complete transverse order at a shared track")
        for d in (ordered if right else reversed(ordered)):
            entering = (selected[d.cell] < 0) == right
            cyclic.append((d, entering))
    _manifold(len(cyclic) == len(edge) and not len(edge)%2, "odd radial incidence")
    for i, (dart, enter) in enumerate(cyclic):
        other, leaves = cyclic[(i+1)%len(cyclic)]
        require(enter != leaves, "nonalternating material sectors")
        if enter:
            yield dart, other



def _complex(h, sweep, selected, rays):
    regions = _Groups(h, selected)
    shells = _Groups(h, selected)
    uses, index = {}, {}
    for c, sense in selected.items():
        h.stress()
        ring = []
        for key, a, b, track, positive in _sides(h, sweep, c, index):
            h.stress()
            h.charge(1280)
            forward = positive == (sense > 0)
            dart = _Dart(c, a if forward else b, b if forward else a, track, forward)
            uses.setdefault(key, []).append(dart)
            ring.append(dart)
        if sense < 0:
            ring.reverse()
        for i, d in enumerate(ring):
            before = ring[i-1]
            require(before.end == d.start, "open sweep cell")
            before.following = d
    for edge in uses.values():
        h.stress()
        h.stress_amount(1+len(edge))
        with h.scope():
            h.charge(1024*len(edge))
            for a, b in _sectors(h, edge, rays, selected):
                require(a.start == b.end and a.end == b.start, "inconsistent orientations across a boundary")
                a.mate, b.mate = b, a
                shells.join(a.cell, b.cell)
                if a.track is None:
                    regions.join(a.cell, b.cell)
    return uses, regions, shells


def _links(h, uses, shells):
    """The star of a disk has one cycle per vertex within a connected shell."""
    h.stress_amount(1+len(uses))
    h.charge(1024*(1+len(uses)))
    seen = set()
    stars = {}
    for edge in uses.values():
        for d in edge:
            if d in seen:
                continue
            root = shells.find(d.cell)
            star = stars.setdefault(d.start, set())
            _manifold(root not in star, "a pinched vertex has several links on a single shell")
            star.add(root)
            step = d
            while step not in seen:
                h.stress()
                require(step.start == d.start, "disconnected sector in a vertex link")
                seen.add(step)
                step = step.mate.following
            require(step is d, "open vertex link")
    return tuple((v, group) for v, group in stars.items() if len(group) > 1)


def _nest(h, rays, selected, shells, contacts):
    """Containment by parity in certified regular stacks, without volume heuristics."""
    enclosing = {}
    outward = {}
    for row in rays:
        h.stress_amount(1+len(row))
        active = set()
        for c in row:
            sign = selected.get(c)
            if not sign:
                continue
            shell = shells.find(c)
            entering = shell not in active
            if not entering:
                active.remove(shell)
            h.stress_amount(1+len(active))
            if shell not in enclosing:
                h.charge(768+128*len(active))
                enclosing[shell] = active.copy()
                outward[shell] = (sign < 0) == entering
            require(enclosing[shell] == active, "shell containment changes across the sweep")
            require(outward[shell] == ((sign < 0) == entering), "shell orientation changes on a ray")
            if entering:
                active.add(shell)
        require(not active, "odd number of crossings in a shell")
    owner, voids = {}, {}
    for sh, containers in enclosing.items():
        h.stress_amount(1+len(containers))
        require(outward[sh] == (len(containers)%2 == 0), "shell orientation disagrees with depth")
        if containers:
            parent = max(containers, key=lambda a: len(enclosing[a]))
            require(containers-{parent} == enclosing[parent], "containment is not a forest")
        if outward[sh]:
            owner[sh] = sh
            voids.setdefault(sh, [])
        else:
            owner[sh] = parent
            voids.setdefault(parent, []).append(sh)
    for _, group in contacts:
        h.stress_amount(1+len(group))
        _manifold(len({owner[v] for v in group}) == len(group),
                  "tangent boundaries create a wall of zero thickness within one solid")
    return voids


def _cycles(h, uses, regions):
    """Cancel only auxiliary transverse edges. Keep true cuts and chart rims."""
    seen, cycles = set(), {}
    for edges in uses.values():
        for start in edges:
            if start.track is None or start in seen:
                continue
            first = start
            loop = []
            while first not in seen:
                h.stress()
                seen.add(first)
                loop.append(first)
                d = first.following
                while d.track is None:
                    h.stress()
                    d = d.mate.following
                require(first.end == d.start, "artificial cut changed the vertex")
                if first.end[1] is first.track:
                    require(d.track is first.track and d.forward == first.forward,
                            "broken through-track at a transverse level")
                first = d
            require(first is start, "open face cycle")
            # At the leftmost extent, the lowest arc of the cycle bounds
            # material above it exactly for an outer loop in this chart.
            j = min(d.cell.slab for d in loop)
            chart = start.cell.sheet
            arcs = [d for d in loop if d.cell.slab == j]
            short = [d for d in loop if d.start[1] is not d.track]
            require(short and all(d.cell.sheet == chart for d in loop), "incomplete chart cycle")
            cycles.setdefault(regions.find(start.cell), []).append((j, arcs, short))
    return cycles


def _topology(h, plan, selected, uses, regions, shells, voids, tol):
    sweep = plan.sweep
    vertices, edges, faces, surfaces = {}, {}, {}, {}
    cycles = _cycles(h, uses, regions)

    def vertex(site):
        if site not in vertices:
            require(site is not None, "unbounded edge in a closed shell")
            with h.scope():
                box = point_box(site.graph, site.key, tolerance=tol/4, h=h)
                p = _numeric(box, tol)
            h.charge(512)
            vertices[site] = BVertex(p, float(tol))
        return vertices[site]

    def edge(track, component):
        # Distinct solids can share a geometric track. Each still needs
        # its own topological edge and exactly two opposite coedges.
        key = track, component
        if key not in edges:
            h.charge(2048)
            curve = SectionCurve(track.graph, track.index, tolerance=tol, h=h)
            a, b = vertex(track.start), vertex(track.end)
            edges[key] = BEdge(curve, a, b, 0, 1, float(tol))
        return edges[key]

    for root, boundaries in cycles.items():
        h.stress_amount(1+len(boundaries))
        h.charge(1536+640*len(boundaries))
        sheet = root.sheet
        if sheet not in surfaces:
            surfaces[sheet] = SheetSurface(sweep, sheet, tol, h)
        loops = []
        for j, arcs, chain in boundaries:
            order = sweep.slices[j].cuts[sheet]
            h.stress_amount(1+len(order)+len(arcs)+len(chain))
            h.charge(256*len(order)+1024*len(chain))
            rank = {a: i for i, a in enumerate(order)}
            low = min(arcs, key=lambda d: rank[d.track])
            outer = low.track is low.cell.low
            links = []
            for d in chain:
                e = edge(d.track, shells.find(root))
                ce = BCoEdge(e, d.forward)
                links.append(ce)
                e.coedges.append(ce)
            for i, ce in enumerate(links):
                ce.prev, ce.next = links[i-1], links[(i+1)%len(links)]
            loops.append(BLoop(links, is_outer=outer))
        require(sum(lp.is_outer for lp in loops) == 1, "chart has no unique outer loop")
        loops.sort(key=lambda lp: not lp.is_outer)
        faces[root] = BFace(surfaces[sheet], loops, selected[root] > 0)
    for e in edges.values():
        h.stress()
        require(len(e.coedges) == 2, "lost mate while removing artificial cuts")
        a, b = e.coedges
        a.mate, b.mate = b, a
    patches = {}
    origin = {}
    for c in selected:
        h.stress()
        root = regions.find(c)
        f = faces.get(root)
        require(f is not None, "omitted closed patch")
        require(root.sheet == c.sheet and selected[root] == selected[c],
                "a joined patch changes carrier or orientation")
        patches.setdefault(f, []).append(c)
        origin[f] = shells.find(c)
    owned = set()
    built = {}
    try:
        for group in _connected(list(patches), h):
            key = origin[group[0]]
            require(key not in built and all(origin[f] is key for f in group), "changed shell connectivity")
            built[key] = _shell(group, owned, tol, h)
    except AnalyticBoundaryError as exc:
        raise CoreGapError("invalid assembled sheet: "+str(exc), code="BOOLEAN_NONMANIFOLD") from exc
    require(len(built) == len(voids)+sum(map(len, voids.values())), "lost closed shell")
    solids = [BSolid([built[k]]+[built[s] for s in v]) for k, v in voids.items()]
    body = BRep(solids)
    body.regions = RegionMap(body, sweep, patches, vertices, tol, h)
    return body, body.regions.cells.copy(), len(edges)


def strict_relation(h, plan):
    """Test the closures too. A common vertex can join disjoint open strips."""
    h.stress_amount(1+len(plan.cells))
    h.charge(1024+512*len(plan.cells))
    shared = dict(crossing=True, a_in_b=False, b_in_a=False, shells_a_in_b=0, shells_b_in_a=0)
    seen, counts, inside = set(), [], []
    for side in (0, 1):
        chosen = {c: int(c.below[side])-int(c.above[side]) for c in plan.cells
                  if c.below[side] != c.above[side]}
        uses, _, shells = _complex(h, plan.sweep, chosen, plan.rays)
        _links(h, uses, shells)
        state = {}
        for edge in uses.values():
            h.stress_amount(1+len(edge))
            h.charge(256*len(edge))
            for d in edge:
                if not side:
                    seen.add(d.start)
                elif d.start in seen:
                    return shared
                c = d.cell
                value = c.below[1-side]
                if value != c.above[1-side]:
                    return shared
                if state.setdefault(shells.find(c), value) != value:
                    return shared
        counts.append(len(state))
        inside.append(sum(state.values()))
    a,b = inside
    return dict(crossing=False, a_in_b=bool(a) and a == counts[0] and not b,
                b_in_a=bool(b) and b == counts[1] and not a, shells_a_in_b=a, shells_b_in_a=b)


def assemble(h, plan, operation, tol):
    h.stress_amount(1+len(plan.cells))
    h.charge(512+192*len(plan.cells))
    selected = {c: sign for c in plan.cells if (sign := c.sense(operation))}
    if not selected:
        return BRep(), {}, (), 1024
    uses, regions, shells = _complex(h, plan.sweep, selected, plan.rays)
    contacts = _links(h, uses, shells)
    voids = _nest(h, plan.rays, selected, shells, contacts)
    body, patches, count = _topology(h, plan, selected, uses, regions, shells, voids, tol)
    size = body.regions.size+8192+1024*len(selected)+8192*count+16384*len(patches)
    return body, patches, contacts, size
