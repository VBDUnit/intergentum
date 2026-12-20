# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Trim events for ruled charts. No choice of a second spatial curve on the mate."""
import math

from ..core.errors import CoreGapError
from ..brep.query import _branch_height, _section_height
from ..geom.curve import Circle, CylinderSection, Ellipse, Line, _lift_phase
from ..geom.surface import PlaneSurface, CylinderSurface, _surface_residual


def _value(coeff, t):
    v = 0.
    for a in reversed(coeff):
        v = v*t+a
    return v


def _roots(coeff, h):
    """Real roots on [-1,1] of a polynomial of degree at most eight.

    A derivative partitions the compact interval into monotone brackets.
    Use both half-angle charts to avoid unbounded roots near a pole.
    """
    h.stress()
    while coeff and coeff[-1] == 0:
        coeff.pop()
    if not coeff:
        raise CoreGapError("overlapping trim requires a common region")
    if len(coeff)==1:
        return []
    if len(coeff)==2:
        t = -coeff[0]/coeff[1]
        return [t] if -1 < t < 1 else []
    critical = _roots([i*coeff[i] for i in range(1,len(coeff))],h)
    points = [-1.,*critical,1.]
    eps = 32*math.ulp(max(map(abs,coeff)))
    roots = []
    left = -1.
    low = _value(coeff,left)
    for right in points[1:]:
        high = _value(coeff,right)
        if abs(low)>eps and abs(high)>eps and (low<0)!=(high<0):
            h.stress_amount(8)
            a,b = left,right
            for _ in range(56):
                mid = (a+b)*.5
                if (_value(coeff,mid)<0)==(low<0):
                    a = mid
                else:
                    b = mid
            roots.append((a+b)*.5)
        if right<1 and abs(high)<=eps:
            roots.append(right)
        left,low = right,high
    return roots


def _axial_line(c,s,tol):
    delta = c.origin-s.origin
    v = c.direction
    if isinstance(s,PlaneSurface):
        height,rate = delta.dot(s.normal),v.dot(s.normal)
        if abs(rate)<1e-14:
            if abs(height)<=tol:
                raise CoreGapError("boundary generator lies in the cutting plane")
            return ()
        return (-height/rate,)
    # The closest point formulation also works far from the origin of the line.
    d = delta.cross(s.axis)
    w = v.cross(s.axis)
    ss = w.dot(w)
    if ss<1e-26:
        if abs(d.length()-s.radius)<=tol:
            raise CoreGapError("coincident generator on a cylindrical trim")
        return ()
    mid = -d.dot(w)/ss
    dist = (d+w*mid).length()
    if dist>s.radius+tol:
        return ()
    # A double root is ill-conditioned. A last-bit change in the radial
    # distance can split it by sqrt(ulp). Admit only roundoff at the
    # support AND an unresolved interval in physical coordinates.
    noise = min(tol, 32*math.ulp(max(dist, s.radius)))
    if dist > s.radius+noise:
        raise CoreGapError("cannot separate a trim from a nearby cylindrical wall")
    step = math.sqrt(max(0.,(s.radius-dist)*(s.radius+dist)/ss))
    if 2*step*v.length() <= tol:
        if abs(s.radius-dist) > noise:
            raise CoreGapError("two generator events within model precision")
        return (mid,)
    return (mid-step,mid+step)


def _conic_hits(c,s,h):
    """Substitute the old rim in the opposite implicit equation.

    cos(t) = ±(1-q²)/(1+q²), sin(t) = 2q/(1+q²).
    An affine plane gives degree two, a circular cylinder degree four.
    """
    center = c.center-s.origin
    a = c.u_dir*(c.radius if isinstance(c,Circle) else c.semi_u)
    b = c.v_dir*(c.radius if isinstance(c,Circle) else c.semi_v)
    for sign in (1,-1):
        h.stress_amount(3)
        v = (center+a*sign,b*2.,center-a*sign)
        if isinstance(s,PlaneSurface):
            coeff = [p.dot(s.normal) for p in v]
        else:
            d,e,f = [p.cross(s.axis) for p in v]
            r2 = s.radius*s.radius
            coeff = [d.dot(d)-r2,2*d.dot(e),2*d.dot(f)+e.dot(e)-2*r2,2*e.dot(f),f.dot(f)-r2]
        if not all(map(math.isfinite,coeff)):
            raise CoreGapError("non-finite trim polynomial")
        if sign==1:
            for q in (-1.,1.):
                if abs(_value(coeff,q))<=32*math.ulp(max(map(abs,coeff))):
                    yield q*math.pi*.5
        for q in _roots(coeff,h):
            yield math.atan2(2*q,sign*(1-q*q))


def _product(a,b):
    v = [0.]*(len(a)+len(b)-1)
    for i,x in enumerate(a):
        for j,y in enumerate(b):
            v[i+j] += x*y
    return v


def _minor(a,b,c,d):
    left,right = _product(a,b),_product(c,d)
    return [(left[i] if i<len(left) else 0.)-(right[i] if i<len(right) else 0.)
            for i in range(max(len(left),len(right)))]


def _on_chart(s,origin,axis,u,v):
    """Polynomial in scaled height w on a common half-angle chart.

    X = origin + ((1-q²)u + 2q v + w axis)/(1+q²).
    Return the coefficients A, B(q), C(q) of A w² + B w + C.
    """
    base = origin-s.origin
    terms = (base+u,v*2.,base-u)
    if isinstance(s,PlaneSurface):
        return [0.],[axis.dot(s.normal)],[d.dot(s.normal) for d in terms]
    normal = axis.cross(s.axis)
    a,b,c = [d.cross(s.axis) for d in terms]
    r2 = s.radius**2
    return ([normal.dot(normal)], [2*normal.dot(d) for d in (a,b,c)],
            [a.dot(a)-r2,2*a.dot(b),b.dot(b)+2*a.dot(c)-2*r2,2*b.dot(c),c.dot(c)-r2])


def _spatial_hits(old,face,s,tol,h):
    """Intersect a previously cut interval with a third carrier.

    Use the two surfaces incident to the old edge. Eliminate height on their
    shared cylinder by a quadratic resultant, then discard roots belonging
    to the other sheet. Each old interval is monotone and spans at most pi.
    """
    wall = face.surface
    edge = old.source
    others = [ce.loop.face.surface for ce in edge.coedges if ce.loop.face is not face]
    if (not isinstance(wall,CylinderSurface) or len(others)!=1 or
            not isinstance(others[0],CylinderSurface)):
        raise CoreGapError("missing second carrier of the previous cut")
    h.stress_amount(16)
    p = old.curve.point((old.lo+old.hi)*.5)
    origin = wall.origin+wall.axis*wall.project(p)[0]
    v0,v1 = (wall.project(vertex.point)[1] for vertex in (edge.v_start,edge.v_end))
    width = math.remainder(v1-v0,math.tau)
    center = v0+width*.5
    u = wall._radial(wall.unproject(0.,center))
    v = wall.axis.cross(u)
    a,b,c = _on_chart(others[0],origin,wall.axis,u,v)
    d,e,f = _on_chart(s,origin,wall.axis,u,v)
    if d==[0.] and e==[0.]:
        coeff = f
    else:
        af = _minor(a,f,d,c)
        coeff = _minor(af,af,_minor(a,e,d,b),_minor(b,f,e,c))
    if not all(map(math.isfinite,coeff)):
        raise CoreGapError("non-finite resultant at an earlier cut")
    # Install both endpoints before testing the strict interior. An
    # angle recovered from a resultant can round back onto either end
    # when added to the chart center, including across the periodic seam.
    ends = {}
    for t in (old.lo,old.hi):
        p = old.anchor(t)
        if _surface_residual(s,p)<=tol:
            ends[t] = p
            yield t
    for q in _roots(coeff,h):
        delta = 2*math.atan(q)
        if abs(delta)>=abs(width)*.5:
            continue
        angle = center+delta
        u = math.remainder(angle-v0,math.tau)
        v = math.remainder(v1-angle,math.tau)
        if not (u*width>0 and v*width>0):
            continue
        x = wall.unproject(_branch_height(edge,wall,angle),angle)
        if any((x-p).length()<=tol for p in ends.values()):
            continue
        if _surface_residual(s,x)<=tol:
            yield old.curve.param_of_point(x)


def _generator_hits(old, wall, line, tol, h):
    """Intersect one bounded spatial branch with a generator of its support.

    The angle is fixed by the generator. Lift that angle on the recorded
    monotone branch, even between removal of a mate and sewing. Interior
    ray crossings are half-open, but edge contacts include *both* ends.
    """
    h.stress_amount(12)
    if (wall.axis.cross(line.direction).length()>1.e-12 or
            abs(wall._radial(line.origin).length()-wall.radius)>tol):
        raise CoreGapError("line is not a generator of the incident support")
    for t in (old.lo,old.hi):
        if (old.anchor(t)-line.origin).cross(line.direction).length()<=tol:
            yield t
            return
    angle = wall.project(line.origin)[1]
    z = _section_height(old.source,wall,angle)
    if z is not None:
        p = wall.unproject(z,angle)
        t = old.parameter(p,tol)
        if t is None:
            raise CoreGapError("generator leaves its recorded spatial branch")
        yield t


def boundary_events(track, old, face, tol, h, *, transverse=None):
    """Only original trim edges can end a regular section of two solids.

    If two active sections meet on a face, that point is also on the
    opposite body's edge. Register the event from both of its uses.
    """
    s = transverse if transverse is not None else next(f.surface for f in track.faces if f is not face)
    # The bisector planes remain transverse at a double point of two
    # cylinders. Using the quadratic there would split a single node into
    # two spurious roots separated by the square root of roundoff.
    if isinstance(track.curve,Ellipse) and isinstance(s,CylinderSurface) and isinstance(face.surface,CylinderSurface):
        section = track.curve
        s = PlaneSurface(section.center,section.u_dir.cross(section.v_dir))
    c = old.curve
    if isinstance(c,Line):
        values = _axial_line(c,s,tol)
    elif isinstance(c,(Circle,Ellipse)):
        values = _conic_hits(c,s,h)
    elif isinstance(c,CylinderSection):
        if isinstance(track.curve,Line) and isinstance(face.surface,CylinderSurface):
            values = _generator_hits(old,face.surface,track.curve,tol,h)
        else:
            values = _spatial_hits(old,face,s,tol,h)
    else:
        raise CoreGapError("intersection with a previously cut spatial curve is unresolved")
    for t in values:
        h.stress()
        p = c.point(t)
        u = old.parameter(p,tol)
        if u is None:
            continue
        curve = track.curve
        # The same two supports may have another generator or a second circuit.
        if isinstance(curve,Line) and (p-curve.origin).cross(curve.direction).length()>tol:
            continue
        if isinstance(curve,Ellipse) and abs((p-curve.center).dot(curve.u_dir.cross(curve.v_dir)))>tol:
            continue
        if isinstance(curve,CylinderSection) and curve.branch:
            z = (p-curve.origin).dot(curve.axis.cross(curve.u_dir))
            if z*curve.branch*curve.v_dir.dot(curve.axis.cross(curve.u_dir)) < 0:
                continue
        v = track.parameter(p,tol)
        if v is not None:
            yield v,u


def cylinder_nodes(fa,fb,tol,h):
    """The two bisector ellipses meet at both ends of a common diameter."""
    a,b = fa.surface,fb.surface
    if not isinstance(a,CylinderSurface) or not isinstance(b,CylinderSurface):
        return ()
    h.stress()
    cross = a.axis.cross(b.axis)
    size = cross.length()
    if size < 1e-9 or abs(a.radius-b.radius)>tol:
        return ()
    delta = b.origin-a.origin
    if abs(delta.dot(cross))>tol*size:
        return ()
    center = a.origin + a.axis*(delta.cross(b.axis).dot(cross)/(size*size))
    offset = cross*(a.radius/size)
    return center+offset,center-offset


def wall_seam(face):
    """Parameter of a topological cut in a full turn, independent of frame()."""
    for loop in face.loops:
        for ce in loop.coedges:
            if "seam" in ce.edge.flags and isinstance(ce.edge.curve,Line):
                return face.surface.project(ce.start_vertex().point)[1]
    return None


def meridian_hits(surface, edges, angle, h):
    """Ordered crossings on a regular generator, including all trim loops.

    A generator between consecutive vertex angles misses all axial edges.
    Spatial branches have already been split into monotone angular windows.
    The two uses of a self seam never contribute a material crossing.
    """
    n = len(edges)
    h.stress_amount(1+n*max(1,n.bit_length()))
    foot = surface.unproject(0.,angle)
    hits = []
    for edge in edges:
        c = edge.curve
        if isinstance(c,Line):
            continue
        if isinstance(c,CylinderSection):
            z = _section_height(edge,surface,angle)
            if z is None:
                continue
        elif isinstance(c,(Circle,Ellipse)):
            normal = c.u_dir.cross(c.v_dir)
            den = surface.axis.dot(normal)
            if abs(den)<1e-14:
                raise CoreGapError("non-transverse conic boundary on cylinder")
            z = (c.center-foot).dot(normal)/den
            t = c.param_of_point(foot+surface.axis*z)
            if edge.v_start is not edge.v_end and _lift_phase(t,edge.t0,edge.t1) is None:
                continue
        else:
            raise CoreGapError("unsupported meridian crossing")
        if not math.isfinite(z):
            raise CoreGapError("invalid meridian height")
        hits.append((z,edge))
    if len(hits)%2:
        raise CoreGapError("ambiguous meridian intervals")
    return sorted(hits,key=lambda entry:entry[0])


def alternate_chart(face, tracks, tol, h):
    """Replace only an active self seam, on a regular meridian of the trim.

    The angular projection of an infinite carrier is insufficient. A seam
    may have disjoint height windows after earlier cuts. A physical boundary
    between distinct faces is never moved, even if it carries an old flag.
    """
    s = face.surface
    n = sum(len(loop.coedges) for loop in face.loops)
    h.stress_amount(1+n+len(tracks))
    h.charge(768*(1+n+len(tracks)))
    edges = [ce.edge for loop in face.loops for ce in loop.coedges]
    seams = {e for e in edges if "seam" in e.flags and isinstance(e.curve,Line)
             and len(e.coedges)==2 and all(u.loop.face is face for u in e.coedges)}
    if not seams:
        return None
    windows = []
    for e in seams:
        (a,angle),(b,_) = (s.project(x.point) for x in (e.v_start,e.v_end))
        windows.append((angle,min(a,b),max(a,b)))
    values = [s.project(e.v_start.point)[1]%math.tau for e in edges]
    values.extend(s.project(e.v_end.point)[1]%math.tau for e in edges)
    singular = False
    for track in tracks:
        c = track.curve
        if isinstance(c,CylinderSection):
            points = [c.point(i*math.pi*.5) for i in range(4)]
        elif isinstance(c,Line):
            points = [c.origin]
        else:
            continue
        h.stress_amount(1+len(points)*len(windows))
        for p in points:
            z,angle = s.project(p)
            values.append(angle%math.tau)
            if isinstance(c,CylinderSection):
                speed = s.axis.dot(s._radial(p).cross(c.tangent(c.param_of_point(p))))
                if abs(speed)>1e-12*s.radius*c.r:
                    continue
            for meridian,lo,hi in windows:
                if abs(math.remainder(angle-meridian,math.tau))*s.radius>4*tol:
                    continue
                if isinstance(c,Line) or lo-tol<=z<=hi+tol:
                    singular = True
    if not singular:
        return None
    h.stress_amount(1+len(values)*len(values).bit_length())
    values.sort()
    slabs = sorted(((b-a,(a+b)*.5) for a,b in zip(values,values[1:]+[values[0]+math.tau])
                    if (b-a)*s.radius>8*tol),reverse=True)
    # Prefer the fewest artificial intervals. A single bridge is optimal.
    best = None
    for _,angle in slabs:
        hits = meridian_hits(s,edges,angle,h)
        if not hits or any(b[0]-a[0]<=2*tol for a,b in zip(hits,hits[1:])):
            continue
        if best is None or len(hits)<len(best[2]):
            best = angle,seams,hits
        if len(hits)==2:
            break
    if best is None:
        raise CoreGapError("no regular chart within model tolerance")
    return best
