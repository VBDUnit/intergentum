# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Common spatial events and bounded intervals on trimmed surface charts.

Each curve is split once, before either operand is edited. Old BEdges are
tracked by identity, even when two faces use opposite parameter directions.
"""
import math
from collections import namedtuple

from ..brep.query import _point_in_planar_loop_exact, _face_normal_at, _point_on_face_boundary
from ..brep.topology import BVertex, BEdge
from ..core.errors import CoreGapError
from ..geom.curve import Line, Circle, CylinderSection, Ellipse, _at_parameter, _curve_enclosure
from ..brep.query import _cyl_face_contains
from .periodic import alternate_chart, boundary_events, cylinder_nodes
from ..geom.surface import CylinderSurface, PlaneSurface
from .face_regions import build_regions, install


Section = namedtuple("Section", "curve lo hi faces")
Use = namedtuple("Use", "face forward uv0 uv1")
Interval = namedtuple("Interval", "curve lo hi start end source uses")


def _speed(curve):
    if isinstance(curve,CylinderSection):
        return curve.r
    if isinstance(curve,Ellipse):
        return min(curve.semi_u,curve.semi_v)
    return curve.radius if isinstance(curve,Circle) else 1.


def _position(curve, p):
    if isinstance(curve,Line):
        return (p-curve.origin).dot(curve.direction)
    return curve.param_of_point(p)


def _require(test, reason):
    if not test:
        raise CoreGapError("section graph: " + reason, hint="check trim intervals and boundary contacts")


class _Node:
    __slots__ = ("point","vertices","incident")

    def __init__(self,point):
        self.point = point
        self.vertices = {}
        self.incident = []

    def vertex(self,owner):
        if owner not in self.vertices:
            self.vertices[owner] = BVertex(self.point)
        return self.vertices[owner]


class _Sites:
    """Cells only index candidates. An event must agree with the anchor itself."""
    def __init__(self,tol,h):
        self.tol = tol
        self.h = h
        self.buckets = {}
        self.nodes = []
        self.contacts = {}
        self.parameters = {}

    def bind(self,track,t,site):
        self.h.stress()
        self.h.charge(192)
        _require(_at_parameter(track.curve,t,site.point,self.tol),
                 "contact misses its curve at the recorded parameter")
        key = (track,track.event_key(t))
        _require(self.contacts.setdefault(key,site) is site,
                 "conflicting nodes at the same curve parameter")

    def contact(self,track,t,old,u):
        """One incidence. A different root on the same edge stays distinct."""
        self.h.stress()
        key = (old,old.event_key(u))
        site = self.contacts.get(key)
        if site is None:
            site = self.contacts.get((track,track.event_key(t)))
            if site is None or (old,site) in self.parameters:
                site = self.at(old.anchor(u))
            self._source(old,u,site)
        self.bind(track,t,site)

    def _source(self,old,u,site):
        self.bind(old,u,site)
        key = (old,site)
        if key in self.parameters:
            previous = self.parameters[key]
            _require(old.event_key(previous)==old.event_key(u) or
                     abs(previous-u)<=128*math.ulp(max(1.,abs(previous),abs(u))),
                     "indistinguishable roots on the same edge")
            return
        self.h.charge(192)
        self.parameters[key] = u
        if old.lo<u<old.hi:
            old.events.append(u)

    def resolve(self,witnesses,rims):
        """Identify incidences by original edge parameters before lifting XYZ.

        Two independently clipped sections can meet through a third one.
        Traverse the bipartite graph of section and trim keys first. The
        projected endpoint of an overlap is secondary evidence: if its
        source parameter is already known, never schedule another split.
        """
        h = self.h
        h.stress_amount(1+len(witnesses)+len(rims))
        # Only the adjacency is scratch. The site table and cut parameters
        # stay live for region construction, even when this phase returns.
        scratch = 1024+1792*len(witnesses)
        h.charge(scratch)
        try:
            self._components(witnesses)
        finally:
            h.release(scratch)
        for track,t,old,u in rims:
            h.stress()
            site = self.contacts.get((track,track.event_key(t)))
            if site is not None and (old,site) in self.parameters:
                _require(_at_parameter(old.curve,u,site.point,self.tol),
                         "overlap endpoint misses the witnessed trim")
                continue
            self.contact(track,t,old,u)

    def _components(self,witnesses):
        h = self.h
        links = {}
        for track,t,old,u in witnesses:
            a,b = (track,track.event_key(t)),(old,old.event_key(u))
            links.setdefault(a,[]).append(b)
            links.setdefault(b,[]).append(a)
        visited = set()
        for start in links:
            if start in visited:
                continue
            group = [start]
            visited.add(start)
            anchor = None
            for item in group:
                h.stress_amount(1+len(links[item]))
                tr,t = item
                # Prefer an actual source vertex over a computed lift.
                if tr.source is not None and (anchor is None or t in (tr.lo,tr.hi)):
                    anchor = item
                for other in links[item]:
                    if other not in visited:
                        visited.add(other)
                        group.append(other)
            old,u = anchor
            site = self.at(old.anchor(u))
            for tr,t in group:
                if tr.source is None:
                    self.bind(tr,t,site)
                else:
                    self._source(tr,t,site)

    def endpoint(self,track,t):
        site = self.contacts.get((track,track.event_key(t)))
        if site is None:
            site = self.at(track.anchor(t))
        _require(_at_parameter(track.curve,t,site.point,self.tol),
                 "interval endpoint misses its contact")
        return site

    def at(self,p,*,create=True):
        h,tol = self.h,self.tol
        h.stress()
        coords = (p.x,p.y,p.z)
        _require(all(math.isfinite(x/tol) for x in coords), "non-finite coordinates")
        err = 64*math.ulp(max(1.,*map(abs,coords)))
        _require(err < tol/2, "insufficient precision at world origin offset")
        i,j,k = (math.floor(x/tol) for x in coords)
        match = None
        for a in range(i-1,i+2):
            for b in range(j-1,j+2):
                for c in range(k-1,k+2):
                    for node in self.buckets.get((a,b,c),()):
                        distance = (node.point-p).length()
                        if distance <= tol:
                            _require(match is None and distance <= err,"indistinguishable events")
                            match = node
        if match is None and create:
            h.charge(1152)
            match = _Node(p)
            self.nodes.append(match)
            self.buckets.setdefault((i,j,k),[]).append(match)
        return match


class _Track:
    __slots__ = ("curve","lo","hi","faces","source","events","intervals","box")

    def __init__(self, section, source=None):
        self.curve,self.lo,self.hi,self.faces = section
        c = self.curve
        _require(isinstance(c,(Line,Circle,Ellipse,CylinderSection)), "unsupported trim curve")
        _require(self.lo < self.hi and _speed(c)>0, "empty parameter range")
        self.source = source
        self.intervals = []
        self.events = []
        if c.is_closed():
            _require(0 < self.hi-self.lo <= math.tau+1e-10,"invalid periodic range")
            self.box = _curve_enclosure(c)
        elif math.isfinite(self.lo) and math.isfinite(self.hi):
            self.box = _curve_enclosure(c,c.point(self.lo),c.point(self.hi))
        else:
            self.box = ((-math.inf,math.inf),)*3
        _require(self.box is not None,"invalid section bounds")

    def parameter(self,p,tol):
        c = self.curve
        t = _position(c,p)
        eps = tol/_speed(c)
        periodic = c.is_closed()
        if periodic:
            t += math.tau*math.ceil((self.lo-t)/math.tau)
        # Parameter speed is not uniform on an ellipse or a spatial branch.
        # A nearby phase only identifies a candidate, not an endpoint.
        for end in (self.lo,self.hi):
            gap = math.remainder(t-end,math.tau) if periodic else t-end
            if abs(gap)<=eps and _at_parameter(c,end,p,tol):
                return end
        if not self.lo<=t<=self.hi:
            return None
        _require(_at_parameter(c,t,p,tol), "event off curve")
        return t

    def anchor(self,t):
        """Use an existing vertex even when no new cut reaches this end.

        A replacement seam uses a different line and has new endpoints.
        """
        edge = self.source
        if edge is not None and (edge.curve is None or edge.curve is self.curve and self.lo==edge.t0):
            if t==self.lo:
                return edge.v_start.point
            if t==self.hi:
                return edge.v_end.point
        return self.curve.point(t)

    def event_key(self,t):
        # The two ends of a full turn are the same contact. Do not equate
        # the endpoints of an open arc that happens to be almost closed.
        if t==self.hi and self.curve.is_closed() and (
                self.source is None and self.hi-self.lo==math.tau or
                self.source is not None and self.source.v_start is self.source.v_end):
            return self.lo
        return t

    def windows(self,tol,h,aliases=None):
        n = len(self.events)
        h.stress_amount(1+n*max(1,n.bit_length())/8)
        h.charge(256*(n+1))
        previous = None
        for t in sorted(self.events):
            if previous is not None:
                dt = t-previous
                if dt==0:
                    continue
                if dt*_speed(self.curve)<=tol:
                    h.stress()
                    distance = (self.curve.point(t)-self.curve.point(previous)).length()
                    eps = 128*math.ulp(max(1.,abs(t),abs(previous)))
                    if dt<=eps:
                        _require(distance<=tol,"unresolved parameters on a fast branch")
                        if aliases is not None:
                            aliases[t] = previous
                        continue
                    _require(distance>tol,"two cuts closer than model precision")
                yield previous,t
            previous = t


def _crossings(a,b,tol):
    """Coplanar line and circle supports. Both parameter windows are checked later."""
    c,d = a.curve,b.curve
    if isinstance(d,Line) and not isinstance(c,Line):
        return _crossings(b,a,tol)
    if isinstance(c,Line):
        v = c.direction
        if isinstance(d,Line):
            normal = v.cross(d.direction)
            delta = d.origin-c.origin
            den = normal.dot(normal)
            if den < 1e-26:
                if delta.cross(v).length() <= tol:
                    ends = sorted((_position(c,d.point(b.lo)),_position(c,d.point(b.hi))))
                    lo,hi = max(ends[0],a.lo),min(ends[1],a.hi)
                    _require(hi<=lo,"overlapping line intervals")
                    return [c.point(lo)] if lo==hi else []
                return []
            t = delta.cross(d.direction).dot(normal)/den
            return [c.point(t)]
        foot = c.point(_position(c,d.center))
        dist = (foot-d.center).length()
        height = (d.radius-dist)*(d.radius+dist)
        if dist>d.radius+tol:
            return []
        step = v*math.sqrt(max(0.,height))
        return [foot-step,foot+step]
    delta = d.center-c.center
    distance = delta.length()
    if distance <= tol:
        if abs(c.radius-d.radius) <= tol:
            # Consecutive subarcs of a circle are legal. A shared interval
            # requires an overlap relation, never an arbitrary order at a node.
            ends = [c.point(a.lo),c.point(a.hi),d.point(b.lo),d.point(b.hi)]
            for u,v in ((a,b),(b,a)):
                for t in (u.lo,(u.lo+u.hi)*.5,u.hi):
                    q = v.parameter(u.curve.point(t),tol)
                    _require(q is None or q in (v.lo,v.hi),"coincident arcs")
            return ends
        return []
    if distance>c.radius+d.radius+tol or distance<abs(c.radius-d.radius)-tol:
        return []
    axis = delta*(1./distance)
    x = .5*(distance+(c.radius-d.radius)*(c.radius+d.radius)/distance)
    foot = c.center+axis*x
    dy = c.u_dir.cross(c.v_dir).cross(axis)*math.sqrt(max(0.,(c.radius-x)*(c.radius+x)))
    return [foot-dy,foot+dy]


def _pairs(tracks,tol,h):
    """Sweep one axis. Test other axes and charge misses as well as hits."""
    n = len(tracks)
    h.stress_amount(1+n*max(1,n.bit_length())/4)
    h.charge(480*n)
    events = []
    for i,track in enumerate(tracks):
        lo,hi = track.box[0]
        events.extend(((lo-tol,0,i),(hi+tol,1,i)))
    active = set()
    for _,end,i in sorted(events):
        if end:
            active.remove(i)
            continue
        a = tracks[i]
        h.stress_amount(1+len(active)/4)
        for j in active:
            b = tracks[j]
            if a.source is not None and b.source is not None:
                continue
            if all(x1+tol>=y0 and y1+tol>=x0 for (x0,x1),(y0,y1) in zip(a.box,b.box)):
                yield a,b
        active.add(i)


def _inside(point,face,h,tol):
    if not isinstance(face.surface, PlaneSurface):
        h.stress_amount(1+sum(len(lp.coedges) for lp in face.loops))
        return _cyl_face_contains(face,point,tol)
    uv = face.surface.project(point)
    outer = False
    for loop in face.loops:
        h.stress_amount(1+len(loop.coedges)/4)
        hit = _point_in_planar_loop_exact(uv,loop,face.surface)
        _require(hit is not None,"unresolved point-in-trim query")
        if hit:
            if not loop.is_outer:
                return False
            outer = True
    return outer


def _track_edge(edge):
    if edge.curve is None:
        delta = edge.v_end.point-edge.v_start.point
        return _Track(Section(Line(edge.v_start.point,delta),0.,delta.length(),()),edge)
    return _Track(Section(edge.curve,edge.t0,edge.t1,()),edge)


def isolated_junctions(fa, fb, tol, h):
    """Can each double point be owned by a single pair of open charts?

    A cut through a physical trim distributes the four branches between
    patches. The pairwise graph has no representation for that fan. A
    parameter seam with the *same* incident face does not divide a patch.
    """
    with h.scope():
        h.charge(6144)
        nodes = cylinder_nodes(fa, fb, tol, h)
        if not nodes:
            return False
        for face in (fa, fb):
            h.stress_amount(1+len(face.loops))
            for loop in face.loops:
                h.stress_amount(1+len(nodes)*len(loop.coedges))
                for use in loop.coedges:
                    if use.mate is not None and use.mate.loop.face is face:
                        continue
                    edge = use.edge
                    # Inversion of a spatial branch is only defined on it.
                    # Without a total projection we cannot certify exclusion.
                    if edge.curve is not None and not isinstance(edge.curve, (Line, Circle, Ellipse)):
                        return False
                    track = _track_edge(edge)
                    curve = track.curve
                    for p in nodes:
                        if any((v.point-p).length() <= tol for v in (edge.v_start, edge.v_end)):
                            return False
                        if (_at_parameter(curve, _position(curve,p), p, tol)
                                and track.parameter(p,tol) is not None):
                            return False
    return True


def tangent_limits(sections, h):
    """Boundaries between a coincident patch and a tangent neighbour.

    A generator alone has no side switch. But where an original edge
    ends a coincident patch, the opposite face must receive that *finite*
    trim even for a smooth transition. The two supports and the mate
    incidence certify it before any region is cut.
    """
    if not sections.coincident:
        return
    for a,b in sections.tangent:
        h.stress()
        for side,face in enumerate((a,b)):
            for loop in face.loops:
                h.stress_amount(1+len(loop.coedges))
                for ce in loop.coedges:
                    if ce.mate is None:
                        continue
                    neighbour = ce.mate.loop.face
                    pair = (a,neighbour) if side else (neighbour,b)
                    if pair not in sections.coincident:
                        continue
                    h.charge(1536)
                    rim = _track_edge(ce.edge)
                    _require(isinstance(rim.curve,Line), "nonlinear tangent generator")
                    yield Section(rim.curve,rim.lo,rim.hi,(a,b))


def _curvature(surface,p,n):
    if isinstance(surface,PlaneSurface):
        return 0.
    if isinstance(surface,CylinderSurface):
        # Acceleration of the normal section in a common unit normal.
        return -surface._radial(p).dot(n)/(surface.radius*surface.radius)
    raise CoreGapError("no transverse curvature certificate for this chart")


def _joint_sector(a,b,ce,p,h):
    """Classify a sewn generator in a plane perpendicular to the edge.

    There must be exactly two opposed uses. At a cusp both inward
    tangents point the same way. The signed second derivatives in the
    first outward normal order the two arcs on that half-ray. A single
    connected sector remains, either between the arcs or around the
    exterior notch. Detached touches are checked by shell ownership.
    """
    h.stress_amount(12)
    mate = ce.mate
    if (mate is None or mate.mate is not ce or ce.orientation==mate.orientation
            or len(ce.edge.coedges)!=2 or mate.edge is not ce.edge):
        return False
    n,m = _face_normal_at(a,p),_face_normal_at(b,p)
    if n.dot(m)>0:
        return True
    t = ce.edge.curve.direction
    if not ce.orientation:
        t = t*(-1.)
    u,v = n.cross(t),m.cross(t*(-1.))
    if u.dot(v)<=0:
        return False

    left,right = _curvature(a.surface,p,n),_curvature(b.surface,p,n)
    # Coincident or numerically indistinguishable jets do not certify
    # two distinct arcs. Their common area needs an overlay.
    return abs(left-right)>16*max(math.ulp(left),math.ulp(right))


def _generator_overlap(line,a,b,tol,h):
    return next(_generator_spans(line,a,b,tol,h),None)


def _generator_spans(line,a,b,tol,h,*,interior=False):
    """Clip a contact generator to both retained trims.

    Intersect edges with a transverse plane through the line. The original
    tangent surfaces would produce double roots. An axial edge on the line
    contributes its actual endpoints, including those of a split chart.
    """
    h.stress()
    h.charge(2048)
    track = _Track(Section(line,-math.inf,math.inf,(a,b)))
    plane = PlaneSurface(line.origin,line.direction.cross(_face_normal_at(a,line.origin)))
    ends = []
    sewn = []
    borders = []
    sizes = []
    for face in (a,b):
        size = 0
        for loop in face.loops:
            size += len(loop.coedges)
            for ce in loop.coedges:
                h.stress()
                with h.scope():
                    h.charge(16384)
                    old = _track_edge(ce.edge)
                    same = isinstance(old.curve,Line) and _same_line_interval(line,old,tol)
                    if same:
                        hits = list(_rim_events(track,old,tol))
                    elif isinstance(old.curve,Line) and old.curve.direction.cross(line.direction).length()<1.e-14:
                        hits = []
                    else:
                        hits = list(boundary_events(track,old,face,tol,h,transverse=plane))
                h.charge(128*len(hits))
                ends.extend(t for t,u in hits)
                if (face is a and ce.mate is not None and ce.mate.loop.face is b
                        and same and len(hits)==2):
                    h.charge(256)
                    sewn.append((*sorted(t for t,u in hits),ce))
                if (interior and same and len(hits)==2 and
                        not (ce.mate and ce.mate.loop.face is face)):
                    h.charge(192)
                    borders.append(tuple(sorted(t for t,u in hits)))
        sizes.append(size)
    h.stress_amount(1+len(ends)*max(1,len(ends).bit_length()))
    ends.sort()
    for lo,hi in zip(ends,ends[1:]):
        if hi-lo<=tol:
            continue
        p = line.point(.5*(lo+hi))
        h.stress_amount(1+sum(sizes)+len(sewn)+len(borders))
        if any(u<=lo and hi<=v for u,v in borders):
            continue
        # Certify only the span actually covered by this mated pair.
        if any(u<=lo and hi<=v and _joint_sector(a,b,ce,p,h) for u,v,ce in sewn):
            continue
        if all(_point_on_face_boundary(f,p,tol,margin=1.) or _inside(p,f,h,tol) for f in (a,b)):
            h.charge(256)
            yield Section(line,lo,hi,(a,b))


def material_cuts(a,b,line,tol,h,keep):
    """Split both charts precisely where the *open* middle sector is material.

    Heights along the first outward normal are k*u²/2 + O(u³). Parallel
    normals and unequal curvatures give three sectors on either side of
    the generator. Only the pattern outside, inside, outside can separate
    material that previously ran across both source charts.
    """
    h.stress_amount(12)
    p = line.origin
    n,m = _face_normal_at(a,p),_face_normal_at(b,p)
    aligned = n.dot(m)>0
    if keep(True,aligned) or keep(False,not aligned):
        return
    left,right = _curvature(a.surface,p,n),_curvature(b.surface,p,n)
    _require(abs(left-right)>16*max(math.ulp(left),math.ulp(right)),
             "indeterminate order of tangent carriers")
    inside_a = left>right
    inside_b = inside_a!=aligned
    if keep(inside_a,inside_b):
        for span in _generator_spans(line,a,b,tol,h,interior=True):
            h.charge(512)
            yield span,{a:inside_b,b:inside_a}


def _ridge_contact(span, other, point, h):
    """Does the old edge touch a face without crossing it?

    Test the two inward directions at an open station. Only strictly
    transverse directions on the same side prove a non-switching ridge.
    Coplanar contacts still require the regular trim overlay.
    """
    if not isinstance(span.curve, Line) or not isinstance(other.surface, PlaneSurface):
        return False
    h.stress_amount(1+len(span.source.coedges))
    if len(span.source.coedges) != 2:
        return False
    tangent = span.curve.direction
    normal = _face_normal_at(other,point)
    sides = []
    for ce in span.source.coedges:
        across = _face_normal_at(ce.loop.face,point).cross(tangent)
        d = normal.dot(across)
        if abs(d) <= 1.e-12:
            return False
        sides.append((d > 0) == ce.orientation)
    return sides[0] == sides[1]


class Partition:
    """Prepared local regions. No input incidence changes until install()."""
    def __init__(self):
        self.nodes = ()
        self.intervals = []
        self.regions = {}
        self.edges = {}
        self.boundaries = {}
        self.cuts = {}
        self.charts = {}
        self.bridges = {}
        self.retired = set()
        self.shared = {}
        self.overlays = False
        self.ridges = {}
        self.sectors = {}

    def trim(self,face):
        for loop in face.loops:
            for ce in loop.coedges:
                if ce.edge not in self.retired:
                    yield ce.edge,ce.orientation
        for edge in self.bridges.get(face,()):
            yield edge,True
            yield edge,False

    def change_chart(self,face,plan,original,tol,h):
        angle,seams,hits = plan
        self.charts[face] = angle
        self.retired.update(seams)
        lifts = self.bridges[face] = []
        h.charge(6144*len(hits))
        for low,high in zip(hits[::2],hits[1::2]):
            h.stress()
            ends = []
            for z,e in (low,high):
                p = face.surface.unproject(z,angle)
                if e not in original:
                    original[e] = _track_edge(e)
                old = original[e]
                t = old.parameter(p,tol)
                _require(t is not None,"alternate seam endpoint missing on trim")
                # A closed rim with no other incidents can start in the
                # new chart. Do not retain the old seam as an extra vertex.
                v = e.v_start
                h.stress_amount(1+len(v.coedges))
                if (v is e.v_end and not old.events and
                        all(ce.edge is e or ce.edge in seams for ce in v.coedges)):
                    old.lo,old.hi = t,t+math.tau
                old.events.append(t)
                ends.append(BVertex(old.anchor(t)))
            a,b = ends
            d = b.point-a.point
            _require(d.length()>tol,"collapsed chart bridge")
            edge = BEdge(Line(a.point,d),a,b,0.,d.length())
            edge.flags.add("seam")
            lifts.append(edge)

    def edge(self,interval,shell):
        key = (id(interval),shell)
        if key not in self.edges:
            original = interval.source
            start,end = interval.start.vertex(shell),interval.end.vertex(shell)
            if original is not None and original.v_start is start and original.v_end is end:
                edge = original
            else:
                edge = BEdge(interval.curve,start,end,interval.lo,interval.hi)
                if original is not None:
                    edge.tol = original.tol
                    edge.flags = original.flags.copy()
            self.edges[key] = edge
        return self.edges[key]

    def overlay(self,track,lo,hi,rims,tol,h):
        """Use the existing trim as the shared geometry of a contact.

        The opposite trim may be a subdivision or run backwards. The
        intersection with a side face already provided its exact support.
        Project only *open* representatives after clipping both sets of
        ends. Two uses on a boundary must not introduce a second cut there.
        """
        carrier = next(iter(rims.values()))
        other = next(f for f in track.faces if rims.get(f) is not carrier)
        opposite = rims.get(other)
        spans = self.boundaries[carrier.source]
        h.stress_amount(1+len(spans))
        count = 0
        for span in spans:
            mid = span.curve.point((span.lo+span.hi)*.5)
            t = track.parameter(mid,tol)
            if t is None or not lo<t<hi:
                continue
            count += 1
            h.charge(384)
            key = id(span)
            if opposite is None:
                if _ridge_contact(span, other, mid, h):
                    self.ridges[key,other] = span, span.source.coedges[0].loop.face.shell
                    continue
                rows = self.cuts.setdefault(other,[])
                h.stress_amount(1+len(rows))
                if not any(item is span for item in rows):
                    rows.append(span)
                partner = key
            else:
                u = opposite.parameter(mid,tol)
                candidates = self.boundaries[opposite.source]
                h.stress_amount(1+len(candidates))
                mate = next((p for p in candidates if u is not None and p.lo<u<p.hi),None)
                _require(mate is not None and {span.start,span.end}=={mate.start,mate.end},
                         "unmatched endpoints of shared trims")
                partner = id(mate)
            _require(self.shared.setdefault(key,partner)==partner and
                     self.shared.setdefault(partner,key)==key,"ambiguous trim correspondence")
        _require(count,"missing trim at a contact")
        self.overlays = True

    def close_sectors(self,h):
        """Only paths with support on *both* charts can separate material.

        An open tip strictly inside a chart can be walked around. Remove
        that proposed split from both charts and propagate to the next
        unsupported tip. The generator is still checked as a contact after
        selection, including contacts of an inner and an outer shell.
        """
        h.stress()
        h.charge(1024)
        incident = {}
        fixed = set()
        paths = {}
        for face,rows in self.cuts.items():
            h.stress_amount(1+len(rows))
            h.charge(512+1024*len(rows))
            if not any(id(s.curve) in self.sectors for s in rows):
                continue
            for edge,_ in self.trim(face):
                pieces = self.boundaries[edge]
                h.stress_amount(1+len(pieces))
                h.charge(384*len(pieces))
                for piece in pieces:
                    fixed.update(((face,piece.start),(face,piece.end)))
            for s in rows:
                for tip in ((face,s.start),(face,s.end)):
                    if id(s.curve) in self.sectors:
                        incident.setdefault(tip,set()).add(id(s))
                        paths.setdefault(id(s),[]).append(tip)
                    else:
                        fixed.add(tip)
        h.stress_amount(1+len(incident))
        h.charge(512*(1+len(incident)))
        queue = [k for k in incident if k not in fixed and len(incident[k])==1]
        removed = set()
        for tip in queue:
            h.stress()
            if not incident[tip]:
                continue
            key, = incident[tip]
            removed.add(key)
            for k in paths[key]:
                incident[k].remove(key)
                if k not in fixed and len(incident[k])==1:
                    queue.append(k)
        if removed:
            h.stress_amount(1+len(self.intervals))
            h.charge(64*len(self.intervals))
            self.intervals[:] = [s for s in self.intervals if id(s) not in removed]
            for rows in self.cuts.values():
                h.stress_amount(1+len(rows))
                rows[:] = [s for s in rows if id(s) not in removed]

    def install(self,h):
        install(self.regions,h)

    def require_separation(self,body,contacts,separate,tol,h):
        """A contact without a switch of sides may join distinct solids only."""
        faces = body.faces()
        h.stress_amount(1+len(faces))
        h.charge(1024+160*len(faces))
        kept = set(faces)

        def patches(source):
            parts = self.regions.get(source)
            if not parts:
                return [source] if source in kept else []
            # install() assigned the largest region to the original face.
            h.stress_amount(1+len(parts))
            h.charge(128*len(parts))
            return [r.face.loops[0].face for r in parts if r.face.loops[0].face in kept]

        # A tangent ridge does not partition the opposite patch. After
        # selection, check the exact clipped interval against all surviving
        # patches. Ownership can only be decided after shell nesting.
        for (key,other), (span,shell) in self.ridges.items():
            h.stress()
            edge = self.edges[key, shell]
            if not edge.coedges:
                continue
            _require(len(edge.coedges) == 2, "one-sided ridge contact")
            mid = span.curve.point((span.lo+span.hi)*.5)
            for patch in patches(other):
                h.stress()
                if _inside(mid,patch,h,tol):
                    h.charge(256)
                    separate.append(Section(span.curve,span.lo,span.hi,
                                            (edge.coedges[0].loop.face,patch)))
        for first,second,line in contacts:
            h.stress()
            left,right = patches(first),patches(second)
            for a in left:
                for b in right:
                    with h.scope():
                        overlap = _generator_overlap(line,a,b,tol,h)
                    if overlap is not None:
                        h.charge(256)
                        separate.append(overlap)

    def join(self,body,tol,h,*,separate=None):
        """Pair the two remaining uses of each cut by interval identity.

        Never search for a nearby edge or quantize the vertex coordinates.
        Copies in different shells can share a vertex only via the same event.
        """
        pairs = {}
        h.stress_amount(1+len(self.edges))
        h.charge(896*(1+len(self.edges)))
        for (key,shell),edge in self.edges.items():
            pairs.setdefault(key,[]).append(edge)
        vertices = {}
        h.charge(256*(1+len(self.intervals)))
        index = {id(span):span for span in self.intervals}
        visited_pairs = set()
        for span in self.intervals:
            h.stress()
            key = id(span)
            partner = self.shared.get(key)
            if span.source is not None and partner is None:
                continue
            edges = pairs[key]
            mate = span
            if partner is not None:
                if partner!=key:
                    if partner in visited_pairs:
                        continue
                    visited_pairs.add(key)
                    mate = index[partner]
                    edges = edges+pairs[partner]
                _require(len(edges)==2,"missing trim correspondence")
                if all(len(e.coedges)!=1 for e in edges):
                    # Neither face switched solids across this edge.
                    # Both halves of a discarded patch may also be absent.
                    if separate is not None and all(len(e.coedges)==2 for e in edges):
                        h.charge(256)
                        faces = tuple(e.coedges[0].loop.face for e in edges)
                        separate.append(Section(span.curve,span.lo,span.hi,faces))
                    continue
            if id(span.curve) in self.sectors:
                # The two orientations of a source belong to different
                # sectors. Opposite final normals make opposite coedge
                # directions bound the same sector on the other sheet.
                _require(len(edges)==2 and all(len(e.coedges)==2 for e in edges),
                         "incomplete tangent sector")
                h.charge(768)
                first,second = edges
                for e in edges:
                    for site,vertex in ((span.start,e.v_start),(span.end,e.v_end)):
                        canonical = vertices.setdefault(site,vertex)
                        _require(vertices.setdefault(vertex,canonical) is canonical,"ambiguous endpoint")
                u,v = first.coedges
                w,z = second.coedges
                _require(u.orientation!=v.orientation and w.orientation!=z.orientation,
                         "tangent contact has no opposite uses")
                if u.orientation==w.orientation:
                    w,z = z,w
                for e,one,two in ((first,u,w),(second,v,z)):
                    e.coedges[:] = [one,two]
                    e.flags.add("intersection")
                    one.edge = two.edge = e
                    one.mate,two.mate = two,one
                if separate is not None:
                    separate.append(Section(span.curve,span.lo,span.hi,(u.loop.face,z.loop.face)))
                continue
            _require(len(edges)==2 and all(len(e.coedges)==1 for e in edges),
                     "inconsistent selection on a common section")
            first,second = edges
            left,right = first.coedges[0],second.coedges[0]
            reverse = mate.start is not span.start
            if mate.start is mate.end:
                reverse = span.curve.tangent(span.lo).dot(mate.curve.tangent(mate.lo))<0
            _require((left.orientation!=right.orientation)!=reverse,
                     "section orientation mismatch")
            for part,edge in ((span,first),(mate,second)):
                for site,vertex in ((part.start,edge.v_start),(part.end,edge.v_end)):
                    _require((site.point-vertex.point).length()<=tol, "section endpoint mismatch")
                    canonical = vertices.setdefault(site,vertex)
                    _require(vertices.setdefault(vertex,canonical) is canonical, "ambiguous endpoint")
            first.flags.add("intersection")
            if reverse:
                right.orientation = not right.orientation
            right.edge = first
            first.coedges.append(right)
            second.coedges.clear()
            left.mate,right.mate = right,left
        # Refresh the vertex index after discarding faces and reversing loops.
        visited = set()
        for face in body.faces():
            for loop in face.loops:
                h.stress_amount(1+len(loop.coedges))
                for ce in loop.coedges:
                    edge = ce.edge
                    edge.v_start = vertices.get(edge.v_start,edge.v_start)
                    edge.v_end = vertices.get(edge.v_end,edge.v_end)
                    v = ce.vertex = vertices.get(ce.vertex,ce.vertex)
                    if v not in visited:
                        h.charge(192)
                        visited.add(v)
                        v.coedges.clear()
                    v.coedges.append(ce)


def _interval(track,lo,hi,sites,h):
    h.charge(2048)
    a = sites.endpoint(track,lo)
    b = sites.endpoint(track,hi)
    _require(a is not b or track.curve.is_closed() and
             abs(hi-lo-math.tau)<=1e-10,"collapsed interval")
    span = Interval(track.curve,lo,hi,a,b,track.source,[])
    a.incident.append(span)
    b.incident.append(span)
    return span


def _clip_lines(sections,tol,h):
    """Bound carrier lines *before* grouping coincident segments on a face.

    Two disjoint pockets can have walls on exactly the same plane. It is
    the overlap of their finite windows that matters.
    """
    for section in sections:
        if math.isfinite(section.lo) and math.isfinite(section.hi):
            yield section, False
            continue
        c = section.curve
        _require(isinstance(c,Line),"unbounded non-linear section")
        h.charge(896)
        track = _Track(section)
        on_edge = []
        for face in section.faces:
            for loop in face.loops:
                h.stress_amount(1+len(loop.coedges))
                for ce in loop.coedges:
                    h.stress()
                    old = _track_edge(ce.edge)
                    if isinstance(old.curve,Line):
                        if _same_line_interval(c,old,tol):
                            h.charge(256)
                            ends = sorted((_position(c,ce.edge.v_start.point),_position(c,ce.edge.v_end.point)))
                            on_edge.append((face,*ends))
                            track.events.extend(ends)
                            continue
                        if c.direction.cross(old.curve.direction).length()<1e-13:
                            _require((old.curve.origin-c.origin).cross(c.direction).length()>tol,
                                     "parallel trims closer than model precision")
                            continue
                    for p in _crossings(track,old,tol):
                        if old.parameter(p,tol) is not None:
                            h.charge(96)
                            track.events.append(_position(c,p))
        for lo,hi in track.windows(tol,h):
            mid = (lo+hi)*.5
            h.stress_amount(1+len(on_edge))
            boundary = {f for f,l,r in on_edge if l<=mid<=r}
            if all(f in boundary or _inside(c.point(mid),f,h,tol) for f in section.faces):
                # A nonempty common interval must use the original edge.
                # Preserve both ends for the shared trim overlay below.
                h.charge(480)
                yield Section(c,lo,hi,section.faces), bool(boundary)


def _check_junctions(junctions, sites, tol, h):
    """Both bisectors must pass through each retained physical node.

    A cut at the end of a trimmed patch cannot be continued through an
    unverified neighbouring face. A seam by itself adds no physical branch.
    """
    for faces,points in junctions.items():
        for point in points:
            h.stress()
            site = sites.at(point,create=False)
            incident = () if site is None else site.incident
            h.stress_amount(1+len(incident))
            arcs = [span for span in incident if span.source is None and
                    all(any(use.face is face for use in span.uses) for face in faces)]
            if not arcs:
                if all(_inside(point,face,h,tol) for face in faces):
                    _require(False,"missing degree-four node inside both trims")
                continue
            _require(len(arcs)==4 and len({id(edge) for edge in arcs})==4,
                     "incomplete degree-four neighbourhood")
            branches = {}
            for arc in arcs:
                _require(isinstance(arc.curve,Ellipse),"unexpected branch at a double point")
                branches.setdefault(arc.curve,[]).append(arc.start is site)
            _require(len(branches)==2 and all(set(ends)=={True,False} for ends in branches.values()),
                     "unpaired bisector branches at a degree-four node")


def _same_line_interval(line, old, tol):
    """Compare the whole bounded segment in length units.

    Normalizing a short difference magnifies endpoint roundoff in its
    direction. Distance to the support is convex along a segment, so the
    maximum occurs at one of the two ends. Require roundoff-scale
    residuals on both the edge and its actual topological endpoints.
    """
    if old.source is None:
        return False
    points = (old.anchor(old.lo),old.anchor(old.hi),
              old.curve.point(old.lo),old.curve.point(old.hi))
    scale = max(1.,line.origin.length(),old.curve.origin.length(),*(p.length() for p in points))
    error = min(tol,64*math.ulp(scale))
    return ((points[1]-points[0]).length()>2*error and
            all((p-line.origin).cross(line.direction).length()<=error for p in points))


def _common_support(c,d,tol):
    """Recognize the same closed conic independently of phase and sense.

    The two ellipse generators determine a positive shape tensor in 3D.
    Comparing tensors eliminates both the choice of the first axis and
    the arbitrary basis within the plane of a circle.
    """
    if not (isinstance(c,(Circle,Ellipse)) and isinstance(d,(Circle,Ellipse))):
        return False
    if (c.center-d.center).length()>tol:
        return False
    def axes(q):
        if isinstance(q,Circle):
            return q.u_dir*q.radius,q.v_dir*q.radius
        return q.u_dir*q.semi_u,q.v_dir*q.semi_v
    x,y = axes(c)
    u,v = axes(d)
    scale = max(x.length(),y.length(),u.length(),v.length())
    return all(abs(a*b+e*f-i*j-k*l)<=tol*scale
               for a,e,i,k in zip(x,y,u,v) for b,f,j,l in zip(x,y,u,v))


def _rim_events(track,old,tol):
    for u in (old.lo,old.hi):
        t = track.parameter(old.anchor(u),tol)
        if t is not None:
            yield t,u


def partition(sections,tol,h,*,periodic=False,sectors=None):
    """Resolve all cuts of both operands, then construct the local maps."""
    h.stress()
    h.charge(1536)
    _require(math.isfinite(tol) and tol>0,"invalid model precision")
    graph = Partition()
    if sectors:
        graph.sectors = sectors
    sites = _Sites(tol,h)
    local,original = {},{}
    junctions = {}
    tracks = []
    if not periodic:
        clipped = []
        for piece, shared in _clip_lines(sections,tol,h):
            clipped.append(piece)
            periodic |= shared
        sections = clipped
    for section in sections:
        h.stress()
        h.charge(1536)
        track = _Track(section)
        tracks.append(track)
        for face in section.faces:
            if periodic or isinstance(face.surface,PlaneSurface):
                local.setdefault(face,[]).append(track)
        # On both cylinders each quarter of this parametrization is
        # monotone in angular coordinate, including the two turning points.
        if periodic and isinstance(track.curve,Ellipse):
            points = cylinder_nodes(*track.faces,tol,h)
            if points:
                junctions[track.faces] = points
            for point in points:
                t = track.parameter(point,tol)
                _require(t is not None, "missing common node of two branches")
                track.events.append(t)
        if isinstance(track.curve,CylinderSection):
            track.events.extend((math.pi*.5,math.pi,math.pi*1.5))
        for t in (track.lo,track.hi):
            if math.isfinite(t):
                track.events.append(t)

    # Clip each support by both *original* trims. Retain the source edge
    # involved in each event so an unused extension cannot split a neighbour.
    contacts = {}
    matching = {}
    if periodic:
        for face,items in local.items():
            if isinstance(face.surface,PlaneSurface):
                continue
            plan = alternate_chart(face,items,tol,h)
            if plan is not None:
                graph.change_chart(face,plan,original,tol,h)
    for face,items in local.items():
        h.stress()
        seen = set()
        for e,_ in graph.trim(face):
            h.stress()
            if e in seen:
                continue
            h.charge(128)
            seen.add(e)
            if e not in original:
                h.charge(1024)
                original[e] = _track_edge(e)
            items.append(original[e])
            for v in (e.v_start,e.v_end):
                site = sites.at(v.point)
                _require(site.vertices.setdefault(face.shell,v) is v,
                         "distinct source vertices in a tolerance cell")
        for a,b in _pairs(items,tol,h):
            h.stress()
            if periodic:
                if a.source is None and b.source is None:
                    continue
                track,old = (a,b) if b.source is not None else (b,a)
                with h.scope():
                    h.charge(16384 if isinstance(old.curve,CylinderSection) else 8192)
                    if ((isinstance(track.curve,Line) and isinstance(old.curve,Line)
                         and _same_line_interval(track.curve,old,tol))
                            or _common_support(track.curve,old.curve,tol)):
                        events = list(_rim_events(track,old,tol))
                        matching.setdefault(track,[]).append((face,old))
                    elif (isinstance(track.curve,Line) and isinstance(old.curve,Line)
                          and track.curve.direction.cross(old.curve.direction).length()<1e-14):
                        continue
                    else:
                        plane = None
                        if id(track.curve) in graph.sectors:
                            c = track.curve
                            plane = PlaneSurface(c.origin,c.direction.cross(_face_normal_at(face,c.origin)))
                        events = list(boundary_events(track,old,face,tol,h,transverse=plane))
                h.charge(384*len(events)+(192 if track in matching else 0))
                for t,u in events:
                    track.events.append(t)
                    contacts.setdefault(track,[]).append((t,old,u))
                continue
            for p in _crossings(a,b,tol):
                t,u = a.parameter(p,tol),b.parameter(p,tol)
                if t is None or u is None:
                    continue
                h.charge(640)
                for line,value,other,param in ((a,t,b,u),(b,u,a,t)):
                    if line.source is None:
                        line.events.append(value)
                        if other.source is not None:
                            contacts.setdefault(line,[]).append((value,other,param))

    # Resolve witnessed contacts before constructing *any* endpoint. Only
    # a retained section may schedule a split on the opposite source face.
    retained = []
    witnesses,projected = [],[]
    overlays = []
    for track in tracks:
        h.stress()
        h.charge(512+320*len(track.events))
        kept,aliases = set(),{}
        for lo,hi in track.windows(tol,h,aliases):
            point = track.curve.point((lo+hi)*.5)
            rims = {}
            if track in matching:
                h.stress_amount(1+len(matching[track]))
                for face,old in matching[track]:
                    if old.parameter(point,tol) is not None:
                        _require(rims.setdefault(face,old) is old,"overlapping trims on one face")
            if not all(f in rims or _inside(point,f,h,tol) for f in track.faces
                       if periodic or isinstance(f.surface,PlaneSurface)):
                continue
            if rims:
                h.charge(768)
                overlays.append((track,lo,hi,rims))
                for old in rims.values():
                    for t in (lo,hi):
                        u = old.parameter(track.curve.point(t),tol)
                        _require(u is not None,"contact ends outside its source trim")
                        h.charge(128)
                        projected.append((track,t,old,u))
            else:
                retained.append((track,lo,hi))
            kept.update((track.event_key(lo),track.event_key(hi)))
        for value,old,param in contacts.get(track,()):
            h.stress()
            t = aliases.get(value,value)
            if track.event_key(t) in kept:
                h.charge(128)
                witnesses.append((track,t,old,param))
    sites.resolve(witnesses,projected)
    for track,lo,hi in retained:
        h.stress()
        piece = _interval(track,lo,hi,sites,h)
        graph.intervals.append(piece)
        for f in track.faces:
            if periodic or isinstance(f.surface,PlaneSurface):
                graph.cuts.setdefault(f,[]).append(piece)
    # A split of an old edge also changes the face using its opposite coedge.
    # Insertion order is part of reproducible history and face numbering.
    affected = dict.fromkeys(graph.cuts)
    affected.update(dict.fromkeys(graph.charts))
    for track,lo,hi,rims in overlays:
        h.stress()
        affected.update(dict.fromkeys(track.faces))
        for old in rims.values():
            affected.update(dict.fromkeys(ce.loop.face for ce in old.source.coedges))
    for edge,track in original.items():
        if track.events:
            affected.update(dict.fromkeys(ce.loop.face for ce in edge.coedges))
    for face in affected:
        h.stress()
        _require(periodic or isinstance(face.surface,PlaneSurface),"a cut reaches a periodic face trim")
        for e,_ in graph.trim(face):
            h.stress()
            if e in graph.boundaries:
                continue
            track = original.get(e)
            if track is None:
                h.charge(1024)
                track = _track_edge(e)
                for v in (e.v_start,e.v_end):
                    sites.at(v.point).vertices[face.shell] = v
            track.events.extend((track.lo,track.hi))
            spans = [_interval(track,a,b,sites,h) for a,b in track.windows(tol,h)]
            graph.boundaries[e] = spans
            graph.intervals.extend(spans)
    for track,lo,hi,rims in overlays:
        graph.overlay(track,lo,hi,rims,tol,h)
    if graph.sectors:
        graph.close_sectors(h)
    graph.nodes = tuple(sites.nodes)
    for face in affected:
        graph.regions[face] = build_regions(graph,face,tol,h,Use)
    _check_junctions(junctions,sites,tol,h)
    return graph
