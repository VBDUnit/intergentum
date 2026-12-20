# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Linear sweeps of planar regions. Caps are shared by all boundaries of a region."""
import math
from dataclasses import dataclass

from ..brep.topology import BEdge, BFace, BRep, BVertex
from ..core.errors import UnsupportedError
from ..core.linalg import Vec3
from ..geom.curve import Circle, Line, _at_parameter
from ..geom.surface import PlaneSurface, CylinderSurface
from .boundary import append_faces, cap, line, tag, wire
from .sketch2d import Arc2, Circle2, Seg2
from .contours import Contour
from .datums import WorkPlane


def _ring(contour, plane, offset):
    """The parameter of each edge grows along the oriented sketch traversal."""
    n = plane.normal
    entities = list(zip(contour.entities,contour.reversed_flags))
    vertices = []
    for i,(entity,reverse) in enumerate(entities):
        point = entity.ends()[int(reverse)]
        previous,backwards = entities[i-1]
        # At a line/arc junction the arc fixes the endpoint. The segment
        # can use it exactly in either traversal. Taking the segment's
        # rounded coordinate instead leaves a gap on the cylindrical side.
        vertex = BVertex(plane.to_world(*point)+offset)
        if isinstance(entity,Seg2) and not isinstance(previous,Seg2):
            end = previous.ends()[int(not backwards)]
            if math.dist(end,point) > min(contour.tol,vertex.tol):
                raise UnsupportedError("arc and segment endpoints disagree at CAD precision",
                                       code="SKETCH_OPEN",hint="use the same endpoint for both curves")
            vertex.point = plane.to_world(*end)+offset
        vertices.append(vertex)
    out = []
    for i,(e,rev) in enumerate(entities):
        a,b = vertices[i],vertices[(i+1)%len(vertices)]
        if isinstance(e,Seg2):
            edge = line(a,b)
        else:
            c = plane.to_world(*e.c)+offset
            sweep = (math.tau if isinstance(e,Circle2) else e.sweep())*(-1 if rev else 1)
            u = (a.point-c)*(1/e.r)
            axis = n if sweep > 0 else n*(-1)
            curve = Circle(c,e.r,axis,u,axis.cross(u))
            edge = BEdge(curve,a,b,t1=abs(sweep))
            if not _at_parameter(curve,edge.t1,b.point,edge.tol):
                raise UnsupportedError("arc endpoint misses the adjacent curve at CAD precision",
                                       code="SKETCH_OPEN",hint="make the arc and its neighbour share an endpoint")
        edge.flags.add("sketch")
        out.append(edge)
    return out


def side_faces(base, top, senses, normal, d, forward):
    """Connect paired wires, following the actual use of each edge in its loop."""
    rails = [line(a.v_start,b.v_start) if sense else line(a.v_end,b.v_end)
             for a,b,sense in zip(base,top,senses)]
    if len(rails)==1:
        rails[0].flags.add("seam")
    outward = (d.dot(normal)>0) == forward
    sides = []
    for i,(a,b,sense) in enumerate(zip(base,top,senses)):
        loop = wire(((a,sense),(rails[(i+1)%len(rails)],True),(b,not sense),(rails[i],False)),forward)
        curve = a.curve
        if isinstance(curve,Circle):
            surface = CylinderSurface(origin=curve.center,axis=normal,radius=curve.radius)
            ccw = curve.u_dir.cross(curve.v_dir).dot(normal)*(a.t1-a.t0) > 0
            positive = (ccw == sense) == outward
        else:
            tangent = a.v_end.point-a.v_start.point
            surface = PlaneSurface(origin=a.v_start.point,normal=tangent.cross(normal))
            positive = sense == outward
        sides.append(BFace(surface,[loop],positive))
    return sides


def sweep_region(h,brep,region,plane,d,*,host=None,exit_face=None,cut=False,
                 tags=None,name=None,side_tag=None,retained=None):
    """Splice complete wires at known caps. No intersection is inferred here.

    At a blind cut an inner boundary is a hole in the bottom and bounds a
    separate top face. At a through cut it bounds a separate positive solid.
    """
    rings = [region,*region.holes]
    size = sum(len(c.entities) for c in rings)
    h.stress()
    h.stress_amount(2*size)
    h.charge(size*6656+len(rings)*2048)
    forward = (d.dot(plane.normal)>0) != cut
    normal = plane.normal*(1 if forward else -1)
    end = None
    caps = []
    for k,c in enumerate(rings):
        base = _ring(c,plane,d*0.)
        top = _ring(c,plane,d)
        sides = side_faces(base,top,[True]*len(base),plane.normal,d,forward)
        start_host = host if k==0 or host is None else None
        end_host = exit_face if k==0 or exit_face is None else None
        if k and host is None:
            start_host = caps[0]
        if k and exit_face is None:
            end_host = end
        a = cap(PlaneSurface(origin=plane.origin,normal=normal*(1 if k else -1)),base,not forward,start_host)
        b = cap(PlaneSurface(origin=plane.origin+d,normal=normal*(-1 if k else 1)),top,forward,end_host)
        if not k:
            caps = [a,b]
            end = b
        if k and retained is not None:
            retained[c] = (a,b if exit_face is not None else None,d.length())
        faces = []
        prefix = (name if not k else "%s.inner_%d" % (name,k-1)) if name else None
        if end_host is None:
            faces.append(b)
            if prefix:
                tag(tags,b,prefix+".end")
        if start_host is None:
            faces.append(a)
            if prefix:
                tag(tags,a,prefix+".start")
        for i,sf in enumerate(sides):
            if prefix:
                tag(tags,sf,"%s.side_%d" % (prefix,i))
            tag(tags,sf,side_tag)
        # Only an island isolated by a through cut starts another component.
        anchor = start_host if start_host is not None else end_host
        append_faces(brep,faces+sides,anchor)
    return end


def _geometry(value):
    # Only native sweep geometry. Include the sources of projective
    # directions, not just the rounded normals used by the viewer.
    if type(value) not in (PlaneSurface, CylinderSurface, Line, Circle):
        return None
    return type(value), tuple(tuple(v) if isinstance(v,Vec3) else v
                              for v in (getattr(value,k,None) for k in value.__slots__))


def _boundary(h, body):
    """Value comparison survives a clone. A topological edit invalidates the chart."""
    result = []
    ids = {}
    for solid in body.solids:
        h.stress_amount(1+len(solid.shells))
        result.append(len(solid.shells))
        for shell in solid.shells:
            h.stress_amount(1+len(shell.faces))
            h.charge(1536*len(shell.faces))
            result.append(len(shell.faces))
            for face in shell.faces:
                result.append((_geometry(face.surface), face.orientation, len(face.loops)))
                for loop in face.loops:
                    h.stress_amount(1+len(loop.coedges))
                    h.charge(1536*len(loop.coedges))
                    result.append(len(loop.coedges))
                    for use in loop.coedges:
                        e = use.edge
                        a, b = e.v_start, e.v_end
                        result.append((ids.setdefault(e,len(ids)), use.orientation,
                                       ids.setdefault(a,len(ids)), ids.setdefault(b,len(ids)),
                                       tuple(a.point), tuple(b.point), e.t0, e.t1, _geometry(e.curve),
                                       "seam" in e.flags))
    return tuple(result)


@dataclass(frozen=True, slots=True)
class _Sweep:
    """Independent sketch values. No mutable feature or live B-rep references."""
    origin: tuple
    axes: tuple
    depth: float
    regions: tuple
    boundary: tuple
    size: int

    def chart(self, h, body):
        with h.scope():
            if self.boundary != _boundary(h, body):
                return None
        h.charge(self.size)
        plane = WorkPlane("", (0,0,0), (0,0,1), (1,0,0))
        local = BRep()
        for region in self.regions:
            rings = []
            for flags, tol, items in region:
                h.stress_amount(1+len(items))
                c = Contour([kind(*args) for kind,args in items], flags, bool(rings))
                c.tol = tol
                rings.append(c)
            rings[0].holes = rings[1:]
            sweep_region(h, local, rings[0], plane, Vec3(0,0,self.depth))
        return local, self.origin, tuple(zip(*self.axes))


def _construction(h, body, cs, plane, depth):
    # Partial arcs have a second representation on the caps, including
    # finite straight or curved neighbours. Keep that common frame.
    count = sum(len(c.entities) for r in cs for c in (r,*r.holes))
    h.stress_amount(1+count)
    if not any(isinstance(e,Arc2) for r in cs for c in (r,*r.holes) for e in c.entities):
        return None
    start = h.live_bytes
    h.charge(2048+count*1024)
    def ring(c):
        return (tuple(c.reversed_flags), c.tol,
                tuple((type(e),tuple(getattr(e,k) for k in e.persist)) for e in c.entities))
    regions = tuple(tuple(ring(c) for c in (r,*r.holes)) for r in cs)
    frame = tuple(map(tuple,(plane.xdir,plane.ydir(),plane.normal)))
    boundary = _boundary(h,body)
    return _Sweep(tuple(plane.origin), frame, depth, regions, boundary, h.live_bytes-start)


def prism(h,cs,plane,d,*,name=None,tags=None,depth=None):
    brep = BRep()
    for c in cs:
        sweep_region(h,brep,c,plane,d,name=name,tags=tags)
    if depth is not None:
        brep._construction = _construction(h,brep,cs,plane,depth)
    return brep
