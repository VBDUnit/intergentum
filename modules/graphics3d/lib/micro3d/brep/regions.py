# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Keep the analytic partition and its ownership with the assembled B-rep.

Only the assembler can establish the correspondence. A B-rep modified by
unrelated Euler edits must not be sampled or saved using the former cells.
"""
from ..core.errors import CoreGapError
from ..core.limits import _builder_h


def _snapshot(body, h):
    # The orientation and endpoints certified by assembly are stronger than
    # a majority vote over sampled coedges, especially at a singular vertex.
    for solid in body.solids:
        h.stress()
        yield solid
        for shell in solid.shells:
            h.stress()
            yield shell, shell.closed, shell.solid
            for face in shell.faces:
                h.stress()
                s = face.surface
                yield face, face.shell, face.orientation, s, s.form, s.chart, s.frame, s.k
                for loop in face.loops:
                    h.stress_amount(1+len(loop.coedges))
                    yield loop, loop.face, loop.is_outer
                    for ce in loop.coedges:
                        e = ce.edge
                        c = e.curve
                        v = ce.vertex
                        h.charge(896+16*(len(e.coedges)+len(v.coedges)))
                        yield (ce, ce.next, ce.prev, ce.loop, ce.mate, ce.orientation,
                               e, e.v_start, e.v_end, e.t0, e.t1, e.tol, tuple(e.coedges),
                               v, tuple(v.point), v.tol, tuple(v.coedges),
                               c, c.graph, c.index, c.tol)


class RegionMap:
    __slots__ = ("sweep", "cells", "points", "domain", "tol", "_seal", "size", "sources", "_integrals",
                 "open_cells")

    def __init__(self, body, sweep, patches, vertices, tol, h):
        self.domain = None
        self.open_cells = None
        self.sources = ()
        self.sweep = sweep
        self.tol = tol
        self.size = 0
        self._bind(body, patches, vertices, h)

    def _bind(self, body, patches, vertices, h):
        start = h.live_bytes
        h.stress_amount(1+len(patches)+len(vertices))
        # A fixed slot for one successful default quadrature belongs to
        # this exact binding. Include it in size before any read or clone.
        h.charge(1536+256*(len(patches)+len(vertices)))
        self._integrals = None
        self.cells = {f: tuple(cs) for f, cs in patches.items()}
        self.points = {site: v.point for site, v in vertices.items()}
        self._seal = tuple(_snapshot(body, h))
        self.size = h.live_bytes-start

    def check(self, body, h=None):
        h = _builder_h(h)
        with h.scope():
            h.stress()
            try:
                valid = self._seal == tuple(_snapshot(body, h))
            except (AttributeError, TypeError):
                valid = False
            if not valid:
                raise CoreGapError("the boundary no longer matches its analytic regions",
                                   code="REGIONS_CHANGED",
                                   hint="Rebuild from the solid definition before editing or saving.")

    def connected_supports(self, faces, h):
        """Count named regions independently of polar and auxiliary cuts.

        Passing through a vertex alone is insufficient. Both incident faces
        must also have the same carrier and the same outward gradient sign.
        """
        h.stress_amount(1+len(self.cells))
        h.charge(1024+384*len(self.cells))
        remaining = {}
        for f in faces:
            i, sign = self.cells[f][0].sheet
            remaining[f] = (i, sign if f.orientation else -sign)
        count = 0
        while remaining:
            h.stress()
            f, sheet = remaining.popitem()
            count += 1
            stack = [f]
            while stack:
                h.stress()
                for loop in stack.pop().loops:
                    h.stress_amount(1+len(loop.coedges))
                    for ce in loop.coedges:
                        other = ce.mate.loop.face
                        if remaining.get(other) == sheet:
                            del remaining[other]
                            stack.append(other)
        return count

    def remap(self, body, lookup, h):
        # The partition itself is read-only. Topology and validation are local.
        h.stress_amount(1+len(self.cells))
        h.charge(self.size)
        obj = object.__new__(type(self))
        obj.sweep, obj.domain, obj.tol = self.sweep, self.domain, self.tol
        obj.points = {site: lookup[id(p)][1] for site,p in self.points.items()}
        obj.sources = self.sources
        obj.open_cells = self.open_cells
        obj._integrals = None
        obj.cells = {lookup[id(f)][1]: cs for f, cs in self.cells.items()}
        with h.scope():
            obj._seal = tuple(_snapshot(body, h))
        obj.size = self.size
        return obj
