# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Boundary checks for the supported analytic solid surfaces."""
import math

from ..core.errors import UnsupportedError
from ..geom.curve import Circle, Line
from ..geom.surface import ConeSurface, CylinderSurface, PlaneSurface
from .query import _edge_geom
from .topology import BCoEdge, BLoop


_RESNOR = 1e-10
_TAU = math.tau


class AnalyticBoundaryError(UnsupportedError):
    """A boundary is outside the supported analytic solid subset."""


def _require(condition, reason):
    if not condition:
        raise AnalyticBoundaryError(reason)


def _circle_axis(curve):
    # The parametric sense is set by Circle.point's u and v basis. A CAD
    # intersection circle may carry the supporting normal with opposite sense.
    return curve.u_dir.cross(curve.v_dir)


def _new_coedge(edge, forward):
    vertex = edge.v_start if forward else edge.v_end
    coedge = BCoEdge(edge, forward, vertex=vertex)
    edge.coedges.append(coedge)
    vertex.coedges.append(coedge)
    return coedge


def _link_loop(coedges, outer=True):
    loop = BLoop(coedges, is_outer=outer)
    for i, coedge in enumerate(coedges):
        coedge.next = coedges[(i + 1) % len(coedges)]
        coedge.prev = coedges[i - 1]
    return loop


def _check_edge(edge, tol):
    c = edge.curve
    _require("degenerate" not in edge.flags, "degenerate edge")
    if c is None:
        # Euler-built planar bodies store straight segments by their vertices.
        line = _edge_geom(edge)
        _require(line is not None and math.isfinite(line[4]) and line[4] > tol,
                 "degenerate straight edge")
        return
    _require(type(c) in (Line, Circle), "unsupported edge curve %s" % type(c).__name__)
    _require(edge.t0 is not None and edge.t1 is not None, "edge has no trim interval")
    span = edge.t1 - edge.t0
    _require(math.isfinite(span) and span > 0,
             "degenerate or reversed edge parameter interval")
    if type(c) is Line:
        _require(edge.v_start is not edge.v_end and span > tol
                 and abs(c.direction.length() - 1) <= _RESNOR, "degenerate straight edge")
    else:
        _require(math.isfinite(c.radius) and c.radius > tol and abs(c.u_dir.length() - 1) <= _RESNOR
                 and abs(c.v_dir.length() - 1) <= _RESNOR
                 and abs(c.axis.length() - 1) <= _RESNOR
                 and _circle_axis(c).cross(c.axis).length() <= _RESNOR
                 and abs(c.u_dir.dot(c.v_dir)) <= _RESNOR, "invalid circle frame or radius")
        closed = edge.v_start is edge.v_end
        _require(abs(span - _TAU) <= _RESNOR if closed else tol < c.radius * min(span, _TAU - span),
                 "circle interval does not match its endpoint topology")
    _require((c.point(edge.t0) - edge.v_start.point).length() <= tol
             and (c.point(edge.t1) - edge.v_end.point).length() <= tol,
             "edge curve misses its topological endpoints")


def _plane_loop_area(face, loop, tol, h):
    """Twice the signed area in the outward frame, including circular arcs."""
    surf = face.surface
    normal = surf.normal
    origin = loop.coedges[0].start_vertex().point
    signed_area = 0.0
    for ce in loop.coedges:
        h.stress()
        edge = ce.edge
        a, b = edge.v_start.point, edge.v_end.point
        _require(abs((a - surf.origin).dot(normal)) <= tol, "boundary vertex is off the face plane")
        c = edge.curve
        if type(c) is Circle:
            _require(abs((c.center - surf.origin).dot(normal)) <= tol
                     and normal.cross(c.axis).length() <= _RESNOR, "circle is off the face plane")
            area = (c.center - origin).cross(b - a).dot(normal)
            area += c.radius * c.radius * (edge.t1 - edge.t0) * _circle_axis(c).dot(normal)
        else:
            area = (a - origin).cross(b - origin).dot(normal)
        signed_area += area if ce.orientation == face.orientation else -area
    _require(math.isfinite(signed_area) and abs(signed_area) > tol * tol, "planar boundary has zero area")
    return signed_area


def _plane_loops(face, tol, h):
    loops = []
    outer = 0
    for loop in face.loops:
        area = _plane_loop_area(face, loop, tol, h)
        _require((area > 0.0) == loop.is_outer, "planar boundary has inconsistent winding")
        if loop.is_outer:
            _require(not outer, "a planar face has multiple outer loops")
            loops.insert(0, loop.coedges)
            outer += 1
        else:
            loops.append(loop.coedges)
    _require(outer == 1, "a planar face needs one outer loop")
    return loops


def _round_trim(loops, kind):
    """Find the circular and straight uses of a band before checking its support."""
    if len(loops) == 2 and all(len(loop.coedges) == 1 for loop in loops):
        sides = ()
        rims = [loop.coedges[0] for loop in loops]
    else:
        _require(len(loops) == 1 and len(loops[0].coedges) == 4,
                 "unsupported %s trim: expected two rims and optional straight sides" % kind)
        cycle = loops[0].coedges
        rims = [ce for ce in cycle if type(ce.edge.curve) is Circle]
        sides = [ce for ce in cycle if type(ce.edge.curve) is Line]
        _require(len(rims) == len(sides) == 2 and all(ce.next in sides for ce in rims),
                 "%s trim must alternate arcs and straight sides" % kind)
    _require(all(type(ce.edge.curve) is Circle for ce in rims), "%s rim is not circular" % kind)
    return rims, sides


def _rim_forward(ce, axis, forward):
    return (_circle_axis(ce.edge.curve).dot(axis) > 0) == (ce.orientation == forward)


def _cylinder_loops(face, tol):
    """Circumferential rims and axial boundaries, including artificial full-turn seams."""
    s = face.surface
    _require(s.radius > tol and math.isfinite(s.radius), "degenerate cylinder radius")
    rims, sides = _round_trim(face.loops, "cylinder")
    for ce in sides:
        _require(ce.edge.curve.direction.cross(s.axis).length() <= _RESNOR,
                 "cylinder side does not follow the axis")

    def height(ce):
        return (ce.edge.curve.center - s.origin).dot(s.axis)

    rims.sort(key=height)
    _require(height(rims[1]) - height(rims[0]) > tol, "coincident cylinder rims")
    spans = []
    for ce, forward in zip(rims, (face.orientation, not face.orientation)):
        e = ce.edge
        c = e.curve
        _require(s._radial(c.center).length() <= tol and abs(c.radius - s.radius) <= tol
                 and c.axis.cross(s.axis).length() <= _RESNOR, "rim is off the cylinder")
        _require(_rim_forward(ce, s.axis, forward), "cylinder rim has inconsistent winding")
        spans.append(e.t1 - e.t0)
    _require(abs(spans[0] - spans[1]) * s.radius <= tol, "cylinder rim arcs have different sweeps")

    # ACIS represents a full cylinder with two circular loops. A repeated axial
    # edge internal to this face serves only to connect the loops in micro3d.
    full = all(ce.edge.v_start is ce.edge.v_end for ce in rims)
    if full:
        _require(not sides or (sides[0].edge is sides[1].edge and sides[0].mate is sides[1]),
                 "full cylindrical side has an ambiguous seam")
        return [(ce,) for ce in rims]
    _require(sides and sides[0].edge is not sides[1].edge, "unbounded or ambiguous partial cylinder")
    return [face.loops[0].coedges]


def _cone_trim(loops, origin, axis, radius, slope, tol):
    """Check two full rims against one nappe of a circular conical surface."""
    _require(math.isfinite(radius) and math.isfinite(slope) and slope != 0,
             "invalid cone radius or slope")
    rims, sides = _round_trim(loops, "cone")
    sections = []
    for ce in rims:
        edge = ce.edge
        _require(edge.v_start is edge.v_end, "unsupported cone sector: expected full circular rims")
        c = edge.curve
        d = c.center - origin
        z = d.dot(axis)
        r = radius + slope * z
        _require(math.isfinite(r) and r > tol, "conical trim reaches or crosses the apex")
        _require((d - axis * z).length() <= tol and abs(c.radius - r) <= tol
                 and c.axis.cross(axis).length() <= _RESNOR, "rim is off the cone")
        sections.append((z, r, ce))
    sections.sort(key=lambda section: section[0])
    _require(sections[1][0] - sections[0][0] > tol, "coincident cone rims")
    return sections, sides


def _cone_loops(face, tol):
    s = face.surface
    _require(math.isfinite(s.height) and s.height > 0 and math.isfinite(s.radius2),
             "invalid cone dimensions")
    slope = (s.radius2 - s.radius1) / s.height
    sections, sides = _cone_trim(face.loops, s.origin, s.axis, s.radius1, slope, tol)
    rims = [section[2] for section in sections]
    for ce, forward in zip(rims, (face.orientation, not face.orientation)):
        _require(_rim_forward(ce, s.axis, forward), "cone rim has inconsistent winding")
    if sides:
        _require(sides[0].edge is sides[1].edge and sides[0].mate is sides[1],
                 "full conical side has an ambiguous seam")
        a, b = (ce.edge for ce in rims)
        # On a single nappe a generator connects the same azimuth at both rims.
        da = a.v_start.point - a.curve.center
        db = b.v_start.point - b.curve.center
        scale = max(a.curve.radius, b.curve.radius)
        _require((da * (scale / a.curve.radius) - db * (scale / b.curve.radius)).length() <= tol,
                 "cone seam does not follow a generatrix")
    return [(ce,) for ce in rims]


def _shell_loops(shell, tol, h):
    """Check actual manifold incidence. The Euler builder's closed flag may be stale."""
    _require(bool(shell.faces), "empty shell")
    faces = {}
    uses = {}
    for index, face in enumerate(shell.faces, 1):
        h.stress()
        h.charge(168)
        surface = face.surface
        kind = type(surface)
        _require(face.shell is shell and face not in faces and face.loops,
                 "face %d has no valid shell or boundary loops" % index)
        _require(kind in (PlaneSurface, CylinderSurface, ConeSurface),
                 "face %d has unsupported surface %s" % (index, kind.__name__))
        try:
            for loop in face.loops:
                cycle = loop.coedges
                _require(loop.face is face and cycle, "empty or detached boundary loop")
                for i, ce in enumerate(cycle):
                    h.stress()
                    h.charge(112)
                    edge = ce.edge
                    following = cycle[(i + 1) % len(cycle)]
                    _require(edge is not None and edge.v_start is not None and edge.v_end is not None,
                             "incomplete boundary edge")
                    start, end = (edge.v_start, edge.v_end) if ce.orientation else (edge.v_end, edge.v_start)
                    _require(ce.loop is loop and ce.next is following and ce.prev is cycle[i - 1]
                             and ce.start_vertex() is start and following.start_vertex() is end,
                             "boundary loop is disconnected")
                    if edge not in uses:
                        _check_edge(edge, tol)
                        uses[edge] = []
                    uses[edge].append(ce)
            if kind is PlaneSurface:
                faces[face] = _plane_loops(face, tol, h)
            elif kind is ConeSurface:
                faces[face] = _cone_loops(face, tol)
            else:
                faces[face] = _cylinder_loops(face, tol)
        except AnalyticBoundaryError as exc:
            raise AnalyticBoundaryError("face %d: %s" % (index, exc)) from None

    for edge, pair in uses.items():
        h.stress()
        _require(len(pair) == len(edge.coedges) == 2, "shell has an open or non-manifold edge")
        a, b = pair
        _require(a is not b and a.mate is b and b.mate is a and a.orientation != b.orientation
                 and a in edge.coedges and b in edge.coedges, "edge uses disagree on adjacency or orientation")
        if a.loop.face is b.loop.face:
            _require(all(a not in loop and b not in loop for loop in faces[a.loop.face]),
                     "self-adjacent edge requires an unsupported seam trim")

    # A manifold vertex has one fan of incident faces. Two fans can otherwise
    # share a point even when every edge is paired and the shell is connected.
    next_coedge = {}
    stars = {}
    for loops in faces.values():
        for loop in loops:
            h.stress_amount(len(loop) / 16)
            h.charge(128 * len(loop))
            for i, ce in enumerate(loop):
                next_coedge[ce] = loop[(i + 1) % len(loop)]
                stars.setdefault(ce.start_vertex(), []).append(ce)
    for fan in stars.values():
        h.stress()
        step = next_coedge[fan[0].mate]
        reached = 1
        while step is not fan[0] and reached < len(fan):
            step = next_coedge[step.mate]
            reached += 1
        _require(step is fan[0] and reached == len(fan), "shell has a non-manifold vertex")

    pending = [shell.faces[0]]
    visited = {pending[0]}
    while pending:
        face = pending.pop()
        h.stress()
        for loop in faces[face]:
            for ce in loop:
                other = ce.mate.loop.face
                if other not in visited:
                    visited.add(other)
                    pending.append(other)
    _require(len(visited) == len(faces), "shell contains disconnected components")
    return faces


def _signed_volume(shell, tol, h):
    """Volume sign from the exact face flux, independent of the display tessellation."""
    pivot = shell.faces[0].loops[0].coedges[0].start_vertex().point
    flux = 0.0
    for face in shell.faces:
        h.stress()
        s = face.surface
        sign = 1 if face.orientation else -1
        if type(s) is PlaneSurface:
            area = sum(_plane_loop_area(face, loop, tol, h) for loop in face.loops) * 0.5
            flux += sign * (s.origin - pivot).dot(s.normal) * area
        elif type(s) is ConeSurface:
            low, high = (loop[0].edge.curve for loop in _cone_loops(face, tol))
            height = (high.center - low.center).dot(s.axis)
            slope = (s.radius2 - s.radius1) / s.height
            r0 = s._radius_at_axial((low.center - s.origin).dot(s.axis))
            r1 = s._radius_at_axial((high.center - s.origin).dot(s.axis))
            # The radial term containing the pivot integrates to zero over 2π.
            flux += sign * math.pi * height * (r0 + r1) * (r0 - slope * (low.center - pivot).dot(s.axis))
        else:
            rims = [ce.edge for loop in _cylinder_loops(face, tol) for ce in loop if type(ce.edge.curve) is Circle]
            a, b = rims
            height = abs((a.curve.center - b.curve.center).dot(s.axis))
            span = a.t1 - a.t0
            term = s.radius * span
            if a.v_start is not a.v_end:
                # ∫r̂ dθ = axis × (r̂_start − r̂_end), with θ directed about the surface axis.
                along = 1 if a.curve.axis.dot(s.axis) > 0 else -1
                radial_integral = s.axis.cross(a.v_start.point - a.v_end.point) * (along / a.curve.radius)
                term += (s.origin - pivot).dot(radial_integral)
            flux += sign * height * s.radius * term
    return flux / 3
