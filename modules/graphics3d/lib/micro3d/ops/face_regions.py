# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Walk oriented halfedges of a plane or a cylindrical chart."""
from collections import namedtuple
import math

from ..brep.analytic import _link_loop, _plane_loop_area, _wall_integral, AnalyticBoundaryError
from ..brep.query import _point_in_planar_loop_exact, _cyl_face_contains, _wall_turn
from ..geom.surface import CylinderSurface
from ..geom.curve import Circle, Ellipse, Line, CylinderSection
from .periodic import wall_seam
from ..brep.topology import BCoEdge, BFace
from ..core.errors import CoreGapError

Region = namedtuple("Region", "face area")


def _fail(reason):
    raise CoreGapError("face partition: " + reason, hint="check overlapping and tangent boundaries")


def _area(face,loop,tol,h):
    try:
        if isinstance(face.surface,CylinderSurface):
            return _wall_integral(face,loop,tol,h)
        return .5*_plane_loop_area(face,loop,tol,h)
    except AnalyticBoundaryError as exc:
        _fail(str(exc))


def _order_fan(fan,frame,sign,items):
    """Cyclic order of outgoing arcs by tangent and signed curvature.

    A line and an arc may touch without crossing on a common plane.
    Cutting the circle of directions at its largest gap keeps equal
    directions together even when atan2 would separate them at +/- pi.
    """
    fan.sort()
    eps = 1.e-12
    n = len(fan)
    gaps = [(fan[i][0]-fan[i-1][0])%math.tau for i in range(n)]
    if min(gaps)>eps:
        return
    cut = gaps.index(max(gaps))
    fan[:] = fan[cut:]+fan[:cut]

    def curvature(entry):
        idx,forward = entry[1]
        span = items[idx][0]
        c = span.curve
        if isinstance(c,Line):
            return 0.
        t = span.lo if forward else span.hi
        p = c.point(t)
        if isinstance(c, CylinderSection):
            acc = c.acceleration(t)
        elif isinstance(c, (Circle, Ellipse)):
            acc = c.center-p
        else:
            _fail("unknown curvature at tangent contact")
        # Unrolling a cylinder preserves signed geodesic curvature.
        # Discard the normal curvature of the embedding in 3D.
        normal = frame.normal_at(p, None) if isinstance(frame, CylinderSurface) else frame.normal
        v = c.tangent(t)
        speed = v.length()
        if not math.isfinite(speed) or not speed:
            _fail("singular tangent at contact")
        return (sign if forward else -sign)*normal.dot(v.cross(acc))/speed**3

    start = 0
    for i in range(1,n+1):
        if i<n and gaps[(i+cut)%n]<=eps:
            continue
        if i-start>1:
            group = sorted((curvature(entry),entry) for entry in fan[start:i])
            for (k,_),(j,_) in zip(group,group[1:]):
                if not (math.isfinite(k) and math.isfinite(j)) or math.isclose(k,j,rel_tol=1.e-11):
                    _fail("unresolved higher order contact")
            fan[start:i] = [entry for _,entry in group]
        start = i


def _next_darts(graph,face,items,h):
    """Sort all germs, including both ends of a periodic arc at one vertex."""
    frame = face.surface
    sign = 1 if face.orientation else -1
    wall = isinstance(frame,CylinderSurface)
    seam = graph.charts.get(face,wall_seam(face)) if wall else None
    corners = {}
    fans = {}
    active = set()
    h.charge(2048*len(items))
    for i,(span,orientation) in enumerate(items):
        h.stress()
        for forward in (True,False):
            dart = (i,forward)
            tangent = span.curve.tangent(span.lo if forward else span.hi)
            node = span.start if forward else span.end
            if not forward:
                tangent = tangent*(-1.)
            uv = frame.project(node.point)
            if wall:
                radial = frame._radial(node.point)
                along = tangent.dot(frame.axis)
                roundwise = frame.axis.dot(radial.cross(tangent))/frame.radius
                theta = math.atan2(sign*along, roundwise)
                if seam is not None:
                    height,angle = uv
                    delta = math.remainder(angle-seam,math.tau)
                    if abs(delta)<1e-12:
                        # Two coedges of the same topological generator are
                        # different sides of the rectangular parameter domain.
                        if isinstance(span.curve,Line):
                            if orientation is None:
                                _fail("section coincides with a chart boundary")
                            high = (along*sign>0)==(forward==orientation)
                        else:
                            if abs(roundwise)<1e-13*tangent.length():
                                _fail("tangent to chart boundary")
                            high = roundwise<0
                        node = (node,high)
                        uv = height,seam+(math.tau if high else 0.)
                    else:
                        uv = height,seam+delta%math.tau
            else:
                theta = math.atan2(sign*tangent.dot(frame.v_axis),tangent.dot(frame.u_axis))
            corners[dart] = node,uv
            fans.setdefault(node,[]).append((theta,dart))
            if orientation is None or orientation == forward:
                active.add(dart)
    successor = {}
    for fan in fans.values():
        n = len(fan)
        h.stress_amount(1+n*max(1,n.bit_length())/4)
        if n<2:
            _fail("unpaired endpoint")
        _order_fan(fan,frame,sign,items)
        for i,(theta,(idx,direction)) in enumerate(fan):
            incoming = (idx,not direction)
            outgoing = fan[i-1][1]
            if incoming in active:
                if outgoing not in active:
                    _fail("cut escapes its source trim")
                successor[incoming] = outgoing
    if len(successor)!=len(active) or set(successor.values())!=active:
        _fail("invalid incidence around a vertex")
    return successor,corners


def _lift_edge(frame,span,forward,uv0,uv1,previous,tol):
    """Continue the angle of a directed coedge on the universal cover.

    A conic section of a circular cylinder projects along the axis to
    the complete circle. Its orientation distinguishes the two arcs.
    Spatial branches have already been split into monotone quarters.
    """
    height,angle = uv0
    if previous is not None:
        gap = math.remainder(angle-previous,math.tau)
        if abs(gap)*frame.radius>tol:
            _fail("inconsistent angular endpoints")
        angle = previous
    delta = _wall_turn(frame,span.curve,forward,uv1[1]-uv0[1],span.start is span.end)
    return (height,angle),(uv1[0],angle+delta)


def _walks(graph,face,items,tol,h,Use):
    successor,corners = _next_darts(graph,face,items,h)
    # A stable pass over a snapshot avoids repeatedly scanning a shrinking map.
    for first in tuple(successor):
        if first not in successor:
            continue
        dart = first
        coedges = []
        # A face may visit the same vertex through different sectors.
        # Regularity is a property of the final 3D link, checked by _shell
        # after edge pairing, and of the retained contact intervals.
        last = None
        frame = face.surface
        while True:
            h.stress()
            i,forward = dart
            span = items[i][0]
            edge = graph.edge(span,face.shell)
            start,end = (edge.v_start,edge.v_end) if forward else (edge.v_end,edge.v_start)
            _,uv0 = corners[dart]
            _,uv1 = corners[i,not forward]
            if isinstance(frame,CylinderSurface):
                uv0,uv1 = _lift_edge(frame,span,forward,uv0,uv1,last,tol)
                last = uv1[1]
            for uv,v in ((uv0,start),(uv1,end)):
                error = (frame.unproject(*uv)-v.point).length()
                if not math.isfinite(error) or error>tol:
                    _fail("boundary misses its image in the surface chart")
            coedges.append(BCoEdge(edge,forward,vertex=start))
            span.uses.append(Use(face,forward,uv0,uv1))
            dart = successor.pop(dart)
            if dart==first:
                break
        if last is not None and abs(last-corners[first][1][1])*frame.radius>tol:
            _fail("nonzero winding on an uncut chart")
        loop = _link_loop(coedges)
        area = _area(face,loop,tol,h)
        loop.is_outer = area>0
        yield loop,area


def build_regions(graph,face,tol,h,Use):
    """Every old oriented interval occurs once and every cut has two sides."""
    h.stress()
    h.charge(1024)
    items = []
    original = []
    for loop in face.loops:
        area = _area(face,loop,tol,h)
        if (area>0)!=loop.is_outer:
            _fail("invalid orientation in source loop")
        original.append(area)
    for edge,orientation in graph.trim(face):
        items.extend((piece,orientation) for piece in graph.boundaries[edge])
    items.extend((piece,None) for piece in graph.cuts.get(face,()))
    walks = list(_walks(graph,face,items,tol,h,Use))
    holes = {lp:[] for lp,a in walks if lp.is_outer}
    for loop,area in walks:
        if loop.is_outer:
            continue
        # A point on a negative walk is interior to its strict ancestors.
        # Its positive twin is explicitly excluded, so no epsilon offset is needed.
        edge = loop.coedges[0].edge
        if edge.curve is None:
            p = (edge.v_start.point+edge.v_end.point)*.5
        else:
            p = edge.curve.point((edge.t0+edge.t1)*.5)
        uv = face.surface.project(p)
        owner = None
        best = math.inf
        for other,value in walks:
            h.stress()
            if value<=-area or value>=best:
                continue
            h.stress_amount(1+len(other.coedges)/4)
            if any(ce.edge is edge for ce in other.coedges):
                continue
            if isinstance(face.surface,CylinderSurface):
                hit = _cyl_face_contains(face,p,tol,only_loops=(other,))
            else:
                hit = _point_in_planar_loop_exact(uv,other,face.surface)
            if hit is None:
                _fail("unresolved containment")
            if hit:
                owner,best = other,value
        if owner is None:
            _fail("inner boundary has no enclosing region")
        holes[owner].append((loop,area))
    regions = []
    for loop,area in walks:
        if loop.is_outer:
            contents = holes[loop]
            size = math.fsum([area]+[a for lp,a in contents])
            if not math.isfinite(size) or size <= tol*tol:
                _fail("empty or negative region")
            loops = [loop]+[lp for lp,a in contents]
            patch = BFace(face.surface,loops,face.orientation)
            regions.append(Region(patch,size))
    if not regions or not math.isclose(math.fsum(original),math.fsum(r.area for r in regions),
                                       abs_tol=tol*tol,rel_tol=1e-11):
        _fail("region areas do not cover the original face")
    return tuple(regions)


def install(regions,h):
    """Publish a validated partition to the *working* topology, never to the inputs."""
    h.stress()
    touched = set()
    for face in regions:
        for loop in face.loops:
            for ce in loop.coedges:
                h.stress()
                ce.edge.coedges.remove(ce)
                if ce.vertex is not None and ce in ce.vertex.coedges:
                    ce.vertex.coedges.remove(ce)
                if ce.mate is not None:
                    ce.mate.mate = None
    for face,parts in regions.items():
        h.stress_amount(1+len(parts))
        principal = max(parts,key=lambda r:r.area)
        for region in parts:
            patch = region.face
            if region is principal:
                face.loops = patch.loops
                patch = face
            else:
                patch.shell = face.shell
                face.shell.faces.append(patch)
            for loop in patch.loops:
                loop.face = patch
                for ce in loop.coedges:
                    h.stress()
                    ce.edge.coedges.append(ce)
                    ce.vertex.coedges.append(ce)
                    touched.add(ce.edge)
    for edge in touched:
        h.stress()
        if len(edge.coedges)!=2:
            _fail("open boundary after partition")
        first,second = edge.coedges
        if first.orientation==second.orientation:
            _fail("non-opposite uses of a boundary")
        first.mate,second.mate = second,first
