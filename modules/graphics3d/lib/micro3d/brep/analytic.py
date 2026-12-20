# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Boundary checks for the supported analytic solid surfaces."""
import math

from ..core.errors import UnsupportedError
from ..geom.curve import Circle, CylinderSection, Ellipse, Line, _at_parameter
from ..geom.surface import ConeSurface, CylinderSurface, PlaneSurface
from .query import _edge_geom, _wall_turn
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
    _require(type(c) in (Line, Circle, Ellipse), "unsupported edge curve %s" % type(c).__name__)
    _require(edge.t0 is not None and edge.t1 is not None, "edge has no trim interval")
    span = edge.t1 - edge.t0
    _require(math.isfinite(span) and span > 0,
             "degenerate or reversed edge parameter interval")
    if type(c) is Line:
        _require(edge.v_start is not edge.v_end and span > tol
                 and abs(c.direction.length() - 1) <= _RESNOR, "degenerate straight edge")
    else:
        major, minor = (c.radius, c.radius) if type(c) is Circle else (c.semi_u, c.semi_v)
        _require(all(math.isfinite(r) and r > tol for r in (major, minor))
                 and abs(c.u_dir.length() - 1) <= _RESNOR
                 and abs(c.v_dir.length() - 1) <= _RESNOR
                 and abs(c.u_dir.dot(c.v_dir)) <= _RESNOR, "invalid conic frame or radii")
        if c.axis is not None:
            _require(abs(c.axis.length() - 1) <= _RESNOR
                     and _circle_axis(c).cross(c.axis).length() <= _RESNOR, "invalid conic normal")
        closed = edge.v_start is edge.v_end
        _require(abs(span - _TAU) <= _RESNOR if closed else
                 span < _TAU and (edge.v_end.point - edge.v_start.point).length() > tol,
                 "conic interval does not match its endpoint topology")
    _require(_at_parameter(c,edge.t0,edge.v_start.point,tol)
             and _at_parameter(c,edge.t1,edge.v_end.point,tol),
             "edge curve misses its topological endpoints")


def _plane_loop_area(face, loop, tol, h):
    """Twice the signed area in the outward frame, including circular arcs."""
    surf = face.surface
    normal = surf.normal
    origin = loop.coedges[0].start_vertex().point
    signed_area = 0.0
    for ce in loop.coedges:
        if h is not None:  # loop_verdict is batched by normalization / validation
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
        elif type(c) is Ellipse:
            _require(abs((c.center - surf.origin).dot(normal)) <= tol
                     and max(abs(c.u_dir.dot(normal)),abs(c.v_dir.dot(normal))) <= _RESNOR,
                     "ellipse is off the face plane")
            area = (c.center-origin).cross(b-a).dot(normal)
            area += c.semi_u*c.semi_v*(edge.t1-edge.t0)*_circle_axis(c).dot(normal)
        elif c is not None and type(c) is not Line:
            raise AnalyticBoundaryError("unsupported planar boundary curve")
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


def _physical_cycles(face, h):
    """Quotient a periodic chart by its paired cut edges, without editing the shell."""
    count = sum(len(loop.coedges) for loop in face.loops)
    h.charge(240 * count)
    boundary = {}
    cuts = set()
    for loop in face.loops:
        for ce in loop.coedges:
            h.stress()
            if ce.mate is not None and ce.mate.loop is not None and ce.mate.loop.face is face:
                _require(ce.mate.mate is ce and ce.mate.edge is ce.edge
                         and ce.mate.orientation != ce.orientation, "invalid paired seam")
                cuts.add(ce)
            else:
                boundary[ce] = None
    cycles = []
    for start in tuple(boundary):
        if start not in boundary:
            continue
        cycle = []
        ce = start
        while True:
            h.stress()
            _require(ce in boundary, "self-intersecting chart boundary")
            del boundary[ce]
            cycle.append(ce)
            following = ce.next
            while following in cuts:
                h.stress()
                cuts.remove(following)
                following = following.mate.next
            _require(following.start_vertex() is ce.next.start_vertex(), "disconnected chart cut")
            if following is start:
                break
            ce = following
        cycles.append(cycle)
    _require(cycles and not cuts, "seam without a physical boundary")
    return cycles


def _on_cylinder(s, e, tol):
    """Certify the entire support, including arcs that share just their endpoints."""
    c = e.curve
    if type(c) is Line:
        _require(c.direction.cross(s.axis).length() <= _RESNOR
                 and (e.t1 - e.t0) * c.direction.cross(s.axis).length() <= tol
                 and all(abs(s._radial(v.point).length() - s.radius) <= tol
                         for v in (e.v_start, e.v_end)), "invalid axial boundary")
        return
    _require(type(c) in (Circle, Ellipse), "unsupported cylinder boundary")
    a, b = (c.radius, c.radius) if type(c) is Circle else (c.semi_u, c.semi_v)
    p = s._radial(c.center)
    u = (c.u_dir - s.axis * c.u_dir.dot(s.axis)) * a
    v = (c.v_dir - s.axis * c.v_dir.dot(s.axis)) * b
    # Sum of absolute Fourier coefficients bounds the squared radial error
    # for every parameter, even on very short or nearly tangent trims.
    uu, vv = u.dot(u), v.dot(v)
    error = (abs(p.dot(p) + .5 * (uu + vv) - s.radius * s.radius)
             + 2 * (abs(p.dot(u)) + abs(p.dot(v))) + .5 * abs(uu - vv) + abs(u.dot(v)))
    _require(math.isfinite(error) and error <= tol * (2 * s.radius - tol), "rim is off the cylinder")


def _cylinder_loops(face, tol, h):
    s = face.surface
    _require(s.radius > tol and math.isfinite(s.radius), "degenerate cylinder radius")
    for loop in face.loops:
        for ce in loop.coedges:
            h.stress()
            _on_cylinder(s, ce.edge, tol)
    cycles = _physical_cycles(face, h)
    # Opposite winding cycles bound one band. A contractible outer cycle
    # may instead enclose holes. Use a single axial datum for the whole wall.
    winding = []
    outer = 0
    areas = []
    for cycle in cycles:
        view = BLoop()
        view.face = face
        view.coedges = cycle
        turn = _chart_turn(view, h)
        order = round(turn / _TAU)
        _require(abs(turn - order * _TAU) * s.radius <= tol * len(cycle)
                 and abs(order) <= 1, "invalid cylinder winding")
        area = _wall_integral(face, view, tol, h, s.origin) / s.radius
        areas.append(area)
        if order:
            winding.append(order)
        else:
            _require(abs(area) > tol * tol, "zero area cylinder boundary")
            outer += area > 0
    _require((not winding and outer == 1) or
             (outer == 0 and len(winding) == 2 and sum(winding) == 0),
             "inconsistent cylinder boundary winding")
    _require(math.fsum(areas) > tol * tol, "cylinder rim has inconsistent winding")
    return cycles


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
                faces[face] = _cylinder_loops(face, tol, h)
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
    _check_fans(stars, next_coedge.__getitem__, h)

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


def _check_fans(stars, successor, h):
    """Walking across an edge and around the next face must visit one ring."""
    for vertex, fan in stars.items():
        h.stress_amount(1+len(fan)/8)
        step = fan[0]
        for i in range(len(fan)):
            _require(step.start_vertex() is vertex and (not i or step is not fan[0]),
                     "shell has a non-manifold vertex at (%.9g, %.9g, %.9g)" % tuple(vertex.point))
            step = successor(step.mate)
        _require(step is fan[0], "shell has an open vertex link")


def _closed_in_chart(loop, h):
    """A winding rim has no independent signed area, even if subdivided."""
    return abs(_chart_turn(loop, h)) < math.pi


def _chart_turn(loop, h):
    frame = loop.face.surface
    def turns():
        for ce in loop.coedges:
            if h is not None:
                h.stress()
            edge = ce.edge
            if edge is None or edge.v_start is None or edge.v_end is None:
                raise AnalyticBoundaryError("missing cylindrical trim")
            _require(isinstance(edge.curve, (Line, Circle, Ellipse, CylinderSection)),
                     "unsupported cylindrical trim")
            start = frame.project(edge.v_start.point)[1]
            end = frame.project(edge.v_end.point)[1]
            yield _wall_turn(frame, edge.curve, ce.orientation,
                             end-start if ce.orientation else start-end,
                             edge.v_start is edge.v_end)
    return math.fsum(turns())


# Positive half of the 8-point Gauss-Legendre rule on [-1,1].
_RULE = ((.1834346424956498,.362683783378362),
         (.525532409916329,.3137066458778873),
         (.7966664774136267,.2223810344533745),
         (.9602898564975363,.1012285362903763))


def _integral(f, a, b, eps, h):
    """Bounded adaptive quadrature on one smooth angular window."""
    def value(x,y):
        if h is not None:
            h.stress_amount(4)
        mid,half = (x+y)*.5,(y-x)*.5
        return half*math.fsum(w*(f(mid-half*t)+f(mid+half*t)) for t,w in _RULE)
    pending = [(a,b,value(a,b),0)]
    total = 0.
    while pending:
        lo,hi,coarse,depth = pending.pop()
        mid = (lo+hi)*.5
        left,right = value(lo,mid),value(mid,hi)
        if abs(left+right-coarse)<=max(eps,2e-13*(abs(left)+abs(right))):
            total += left+right
        else:
            _require(depth<12,"unresolved cylindrical boundary integral")
            pending.extend(((lo,mid,left,depth+1),(mid,hi,right,depth+1)))
    return total


def _wall_integral(face, loop, tol, h, pivot=None):
    """Green's theorem in (angle,height), independent of the cut meridian.

    For area integrate -height*R d(angle). For volume flux multiply the
    integrand by the signed radial distance from the reference point. Each
    lifted cycle with zero winding admits an arbitrary constant datum.
    A pair of winding rims instead requires one common height datum.
    """
    if h is None:
        return _wall_terms(face,loop,tol,h,pivot)
    h.stress()
    with h.scope():
        h.charge(6144+64*len(loop.coedges))
        return _wall_terms(face,loop,tol,h,pivot)


def _wall_terms(face,loop,tol,h,pivot):
    s = face.surface
    # For flux, a single datum for the *whole* wall is essential. Two
    # closed rims can have nonzero (opposite) angular winding individually.
    base = loop if pivot is None else face.loops[0]
    datum = base.coedges[0].start_vertex().point
    r = s.radius
    offset = s.origin-pivot if pivot is not None else None
    scale = max(r,offset.length()) if offset is not None else 1.
    result = []
    for ce in loop.coedges:
        if h is not None:
            h.stress()
        e = ce.edge
        c = e.curve
        sense = 1 if ce.orientation == face.orientation else -1
        if isinstance(c,(Circle,Line)):
            _check_edge(e,tol)
        if isinstance(c,Line):
            _require(c.direction.cross(s.axis).length()<=_RESNOR and
                     abs(s._radial(e.v_start.point).length()-r)<=tol and
                     abs(s._radial(e.v_end.point).length()-r)<=tol, "invalid axial boundary")
            continue
        if isinstance(c,Circle):
            normal = _circle_axis(c)
            _require(s._radial(c.center).length() <= tol and abs(c.radius-r) <= tol
                     and normal.cross(s.axis).length() <= _RESNOR, "rim is off the cylinder")
            dz = (c.center-datum).dot(s.axis)
            angle = (e.t1-e.t0)*normal.dot(s.axis)
            weight = r*angle
            if offset is not None:
                # Integral of the unit radial vector over a directed arc.
                # A complete revolution contributes zero, even at a seam.
                chord = e.v_start.point-e.v_end.point
                weight = r*weight+offset.dot(s.axis.cross(chord))
            result.append(-sense*dz*weight)
            continue
        _require(isinstance(c,(Ellipse,CylinderSection)),"unsupported cut cylinder boundary")
        def integrand(t):
            p = c.point(t)
            radial = s._radial(p)
            weight = 1. if offset is None else r+offset.dot(radial)/r
            return -(p-datum).dot(s.axis)*weight*s.axis.dot(radial.cross(c.tangent(t)))/r
        result.append(sense*_integral(integrand,e.t0,e.t1,
                                      max(1e-14*r*r,tol*tol*.01)*scale,h))
    return math.fsum(result)


def _signed_volume(shell, tol, h):
    """Oriented face flux, independent of the display tessellation."""
    return _shell_integrals(shell,tol,h,False)[0]


def _shell_integrals(shell, tol, h, with_area):
    pivot = shell.faces[0].loops[0].coedges[0].start_vertex().point
    flux = area_sum = 0.0
    for face in shell.faces:
        h.stress()
        s = face.surface
        sign = 1 if face.orientation else -1
        if type(s) is PlaneSurface:
            area = sum(_plane_loop_area(face, loop, tol, h) for loop in face.loops) * 0.5
            flux += sign * (s.origin - pivot).dot(s.normal) * area
            if with_area:
                area_sum += abs(area)
        elif type(s) is ConeSurface:
            low, high = (loop[0].edge.curve for loop in _cone_loops(face, tol))
            height = (high.center - low.center).dot(s.axis)
            slope = (s.radius2 - s.radius1) / s.height
            r0 = s._radius_at_axial((low.center - s.origin).dot(s.axis))
            r1 = s._radius_at_axial((high.center - s.origin).dot(s.axis))
            if with_area:
                area_sum += math.pi*(r0+r1)*math.hypot(height,r1-r0)
            # The radial term containing the pivot integrates to zero over 2π.
            flux += sign * math.pi * height * (r0 + r1) * (r0 - slope * (low.center - pivot).dot(s.axis))
        else:
            _require(isinstance(s,CylinderSurface) and math.isfinite(s.radius) and s.radius>tol,
                     "expected a regular cylindrical wall")
            # Sum oriented boundary flux over every component. The encoding
            # of a two-rim band for exchange is not a geometric invariant.
            flux += sign * math.fsum(_wall_integral(face,lp,tol,h,pivot) for lp in face.loops)
            if with_area:
                # A pivot on the axis gives constant radial weight R and
                # a common height datum even for separate winding rims.
                wall = math.fsum(_wall_integral(face,lp,tol,h,s.origin) for lp in face.loops)
                area_sum += abs(wall)/s.radius
    return flux / 3, area_sum


def boundary_measures(body, h, tol=1e-6):
    """Integrate a complete supported boundary or defer both measures.

    The caller has validated the CAD stack and the indexed solid. Signed
    flux subtracts cavities, while both sides of a wall contribute area.
    Numerical limits and arithmetic failures must reach the caller.
    """
    h.stress()
    with h.scope():
        volumes,areas = [],[]
        for solid in body.solids:
            h.stress_amount(1+len(solid.shells))
            h.charge(384+144*len(solid.shells))
            for shell in solid.shells:
                try:
                    v,a = _shell_integrals(shell,tol,h,True)
                except AnalyticBoundaryError:
                    return None
                if not (math.isfinite(v) and math.isfinite(a) and a>0):
                    return None
                volumes.append(v)
                areas.append(a)
        v,a = math.fsum(volumes),math.fsum(areas)
    if v<=0:
        return None
    h.charge(512)
    return dict(volume=v,area=a,method="boundary")
