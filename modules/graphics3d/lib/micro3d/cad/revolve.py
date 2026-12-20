# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Analytic rotation of a meridian. The positive sweep follows the right-hand rule."""
import math

from ..core.errors import UnsupportedError
from ..core.limits import _builder_h
from ..geom.curve import Circle
from ..geom.surface import PlaneSurface, CylinderSurface, ConeSurface
from ..brep.topology import BRep, BShell, BFace, BVertex, BEdge
from .boundary import append_faces, cap, line, tag, wire
from .planar import extrema, contact, locate
from .sketch2d import Sketch, Seg2, Circle2
from .contours import build_contours

_EPS_AXIS = 1e-9


def _frame(o,d):
    length = math.hypot(*d)
    if not math.isfinite(length) or length < 1e-12 or not all(map(math.isfinite,o)):
        raise UnsupportedError("Revolve: the axis is degenerate",code="AXIS_DEGENERATE",
                               hint="give two different finite axis ends")
    return d[0]/length,d[1]/length


def profile_points(contour, plane, axis_o2, axis_d2, arcs="refuse", arc_seg=None,
                   *, with_side=False, arc_tol=.05, h=None):
    """Project the ordered loop into (positive radius, axial height) without
    losing the side of the axis or discarding poles and radial segments."""
    h = _builder_h(h)
    h.stress()
    h.stress_amount(len(contour.entities))
    dx,dy = _frame(axis_o2,axis_d2)
    ox,oy = axis_o2
    side = 0
    chain = []
    for e,rev in zip(contour.entities,contour.reversed_flags):
        n = 1
        if not isinstance(e,Seg2):
            if arcs != "approximate":
                raise UnsupportedError("Revolve: a curved meridian requires explicit approximation",
                                       code="ARCS_REFUSED",hint='choose arcs="approximate" and a positive arc_tol')
            if not math.isfinite(arc_tol) or arc_tol <= 0:
                raise UnsupportedError("Revolve: arc_tol must be positive",code="ARC_TOLERANCE")
            step = 4*math.asin(math.sqrt(min(.25,.5*arc_tol/e.r)))
            if not step or not math.isfinite(math.tau/step):
                raise UnsupportedError("Revolve: arc tolerance is below precision",code="ARC_TOLERANCE")
            span = math.tau if isinstance(e,Circle2) else abs(e.sweep())
            n = max(2,math.ceil(span/step),int(arc_seg or 0))
        h.bits_cost(n,30)
        h.stress_amount(n)
        h.charge(n*224)
        for x,y in extrema(e,(-dy,dx)):
            r = (y-oy)*dx-(x-ox)*dy
            if abs(r)>_EPS_AXIS:
                sign = 1 if r>0 else -1
                if side and side != sign:
                    raise UnsupportedError("Revolve: the profile crosses the rotation axis",
                                           code="PROFILE_CROSSES_AXIS",
                                           hint="keep a material region on one side of the axis")
                side = sign
        for i in range(n):
            x,y = e.point(1-i/n if rev else i/n)
            r = abs((y-oy)*dx-(x-ox)*dy)
            chain.append((0. if r<=_EPS_AXIS else r,(x-ox)*dx+(y-oy)*dy))
    if not side or len(chain)<3:
        raise UnsupportedError("Revolve: the profile has no resolved area",code="PROFILE_EMPTY")
    # Positive rotation moves towards e_theta. The (r,h) frame points along
    # -e_theta. Use positive orientation for the outer loop, negative for voids.
    if side>0:
        chain.reverse()
    low = min(z for r,z in chain)
    first = min((i for i,(_,z) in enumerate(chain) if z <= low + _EPS_AXIS),
                key=lambda i:chain[i])
    chain = chain[first:]+chain[:first]
    chain.append(chain[0])
    return (chain,side) if with_side else chain


def _closed(chain):
    points = list(chain)
    if len(points)<2:
        raise UnsupportedError("Revolve: incomplete meridian",code="PROFILE_EMPTY")
    if points[0] == points[-1]:
        points.pop()
    else:
        if points[-1][0]:
            points.append((0.,points[-1][1]))
        if points[0][0]:
            points.append((0.,points[0][1]))
    if len(points)<3:
        raise UnsupportedError("Revolve: degenerate meridian",code="PROFILE_EMPTY")
    return points


def _surface(o,u,p,q):
    r,z = p
    s,t = q
    if abs(t-z)<=_EPS_AXIS:
        return PlaneSurface(origin=o+u*z,normal=u),s<r
    if abs(s-r)<=_EPS_AXIS:
        return CylinderSurface(origin=o+u*min(z,t),axis=u,radius=r),t>z
    lo,hi = (p,q) if z<t else (q,p)
    return ConeSurface(origin=o+u*lo[1],axis=u,radius1=lo[0],radius2=hi[0],
                       height=hi[1]-lo[1]),t>z


def _spin(h,brep,loops,side,plane,o2,d2,angle,name=None,tags=None):
    h.stress()
    n = sum(len(chain) for chain in loops)
    h.bits_cost(n,30)
    h.stress_amount(n+n*n/32.)
    h.charge(6144*n)
    dx,dy = _frame(o2,d2)
    o = plane.to_world(*o2)
    u = plane.xdir*dx+plane.ydir()*dy
    radial = (plane.ydir()*dx-plane.xdir*dy)*side
    tangent = u.cross(radial)
    full = angle == math.tau
    if not 0 < angle <= math.tau:
        raise UnsupportedError("Revolve: invalid sweep angle",code="ANGLE_OUT_OF_RANGE")
    final = radial*math.cos(angle)+tangent*math.sin(angle)
    start = end = None
    shell = None
    for ring,chain in enumerate(loops):
        pts = _closed(chain)
        count = len(pts)
        poles = [r==0 for r,z in pts]
        if any(poles) and (ring or sum(poles[i] != poles[i-1] for i in range(count))!=2
                           or not any(poles[i] and poles[i-1] for i in range(count))):
            raise UnsupportedError("Revolve: isolated contact or multiple intervals on the axis",
                                   code="PROFILE_AXIS_CONTACT",hint="use one continuous edge along the axis")
        first,last,arcs = [],[],[]
        for r,z in pts:
            center = o+u*z
            a = BVertex(center+radial*r)
            b = a if full or not r else BVertex(center+final*r)
            first.append(a)
            last.append(b)
            # Endpoints alone cannot distinguish the two semicircles.
            arcs.append(BEdge(Circle(center,r,u,radial,tangent),a,b,t1=angle) if r else None)
        left,right,sides = [],[],[]
        prefix = ("%s.inner_%d" % (name,ring-1) if ring else name) if name else None
        for i,p in enumerate(pts):
            j = (i+1)%count
            q = pts[j]
            if poles[i] and poles[j]:
                if not full:
                    e = line(first[i],first[j])
                    left.append(e)
                    right.append(e)
                continue
            surface,sense = _surface(o,u,p,q)
            if full and isinstance(surface,PlaneSurface):
                # A complete annulus has two distinct rims, no radial bridge.
                loops_ = []
                for k,forward in ((i,True),(j,False)):
                    if arcs[k] is not None:
                        loops_.append(wire([(arcs[k],forward)],outer=forward==sense))
                loops_.sort(key=lambda lp:not lp.is_outer)
            else:
                a = line(first[i],first[j])
                b = a if full else line(last[i],last[j])
                if full:
                    a.flags.add("seam")
                else:
                    left.append(a)
                    right.append(b)
                loops_ = [wire(((a,False),(arcs[i],True),(b,True),(arcs[j],False)))]
            face = BFace(surface,loops_,sense)
            sides.append(face)
            if prefix:
                tag(tags,face,"%s.seg_%d" % (prefix,i))
        if not full:
            start = cap(PlaneSurface(origin=o,normal=tangent*(-1)),left,True,start)
            end = cap(PlaneSurface(origin=o,normal=u.cross(final)),right,False,end)
            if ring==0:
                sides = [start,end]+sides
                if prefix:
                    tag(tags,start,prefix+".start")
                    tag(tags,end,prefix+".end")
        if not ring:
            append_faces(brep,sides)
            shell = sides[0].shell
        elif full:
            # Closed cavities belong to this solid and have inward walls.
            cavity = BShell(sides)
            cavity.solid = shell.solid
            shell.solid.shells.append(cavity)
        else:
            append_faces(brep,sides,start)
    return brep


def _overlap(first,second,tol,h):
    def segments(group):
        return [[Seg2(p,q) for p,q in zip(loop,loop[1:])] for loop in group]
    n, m = sum(map(len,first)), sum(map(len,second))
    h.stress()
    h.stress_amount(n*m)
    h.charge((n+m)*240)
    a,b = segments(first),segments(second)
    if any(contact(x,y,tol) is not None for aa in a for bb in b for x in aa for y in bb):
        return True
    def inside(p,rings):
        return sum(locate(r,p,tol)>0 for r in rings)%2
    return inside(a[0][0].a,b) or inside(b[0][0].a,a)


def _check_chords(h, projected, tol):
    """Check that the sampled curves still bound the selected regions.

    A chord can run through a smaller hole despite satisfying the local
    distance tolerance. Check the complete, signed section before sweeping it.
    """
    h.stress()
    count = sum(len(chain) for side,chain in projected.values())
    h.stress_amount(count)
    h.charge(400*count)
    chord_sketch = Sketch("meridian", None, tol_sketch=tol)
    owners = {}
    for ring,(side,chain) in projected.items():
        for (r,z),(s,t) in zip(chain,chain[1:]):
            edge = Seg2((side*r,z),(side*s,t))
            owners[edge] = ring
            chord_sketch.add(edge)
    try:
        sections = build_contours(chord_sketch,h)
    except UnsupportedError as exc:
        raise UnsupportedError("Revolve: approximation changed the profile (%s)" % exc,
                               code="ARC_TOPOLOGY",hint="reduce the chord tolerance or increase clearance") from exc
    seen = set()
    for region in sections:
        for loop in (region,*region.holes):
            source = owners[loop.entities[0]]
            parent = source.parent
            while parent is not None and parent not in projected:
                parent = parent.parent
            actual = owners[loop.parent.entities[0]] if loop.parent is not None else None
            if (source in seen or source.is_hole != loop.is_hole or actual is not parent
                    or any(owners[e] is not source for e in loop.entities)):
                raise UnsupportedError("Revolve: approximation changed the nesting of the profile",
                                       code="ARC_TOPOLOGY",hint="reduce the chord tolerance")
            seen.add(source)
    if len(seen)!=len(projected):
        raise UnsupportedError("Revolve: lost a boundary in approximation",code="ARC_TOPOLOGY")


def revolve_regions(h,regions,plane,o2,d2,angle,arcs,arc_tol,name,tags):
    result = BRep()
    prepared = []
    projected = {}
    curved = False
    for region in regions:
        loops = []
        for c in (region,*region.holes):
            chain,side = profile_points(c,plane,o2,d2,arcs,with_side=True,arc_tol=arc_tol,h=h)
            projected[c] = side,chain
            curved |= any(not isinstance(e,Seg2) for e in c.entities)
            loops.append(chain)
        for other,old in prepared:
            if side!=other and angle >= math.pi:
                with h.scope():
                    if _overlap(loops,old,region.tol,h):
                        raise UnsupportedError("Revolve: mirrored profiles sweep overlapping volumes",
                                               code="PROFILE_OVERLAP",hint="select one material region")
        prepared.append((side,loops))
    if curved:
        with h.scope():
            _check_chords(h,projected,regions[0].tol)
    for side,loops in prepared:
        _spin(h,result,loops,side,plane,o2,d2,angle,name,tags)
    return result


def revolve_360(chain,plane,axis_o2,axis_d2,*,side=1,h=None):
    return _spin(_builder_h(h),BRep(),[chain],side,plane,axis_o2,axis_d2,math.tau)


def revolve_sector(chain,plane,axis_o2,axis_d2,angle,seg=None,*,side=1,h=None):
    return _spin(_builder_h(h),BRep(),[chain],side,plane,axis_o2,axis_d2,float(angle))
