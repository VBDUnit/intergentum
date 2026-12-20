# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Surface-pair evidence shared by contact checks, trimming and Boolean operations."""
import math

from ..core.errors import CoreGapError, UnsupportedError
from ..geom.conic import _CONIC_EMPTY, _CONIC_LINE, _CONIC_POINT, _CONIC_CIRCLE, _CONIC_ELLIPSE
from ..brep.query import _trim_enclosure
from ..geom.curve import CylinderSection
from ..geom.surface import PlaneSurface, CylinderSurface, SphereSurface, _same_surface, _surface_residual
from .classify import _rimmed_side_bounds
from .section_graph import isolated_junctions
from ..geom.implicit import _direction, _dot, _number, _values, _width
from ..geom._exact import Arithmetic


def _bounds(face, tol, h):
    """Only prune using certified enclosures. An incomplete bound is unusable."""
    s = face.surface
    if not isinstance(s, PlaneSurface):
        return _rimmed_side_bounds(face, tol, h)
    return _trim_enclosure(face,h,margin=tol)


def _check_answer(a,b,curves,tol,h):
    """Empty and unknown are distinct. Test analytic multiplicity independently."""
    if not curves:
        raise CoreGapError("solver supplied no intersection certificate")
    empty = len(curves)==1 and curves[0].kind==_CONIC_EMPTY
    if isinstance(b,PlaneSurface):
        a,b = b,a
    expected = None
    linear = False
    if isinstance(a,PlaneSurface):
        if isinstance(b,PlaneSurface):
            cross = a.normal.cross(b.normal).length()
            linear = True
            expected = 0 if cross <= 32*math.ulp(1.) else 1
        elif isinstance(b,CylinderSurface):
            cosine = abs(a.normal.dot(b.axis))
            if cosine < 1e-9:
                linear = True
                gap = abs((b.origin-a.origin).dot(a.normal))-b.radius
                expected = 0 if gap > 1e-12 else 1 if abs(gap)<=1e-12 else 2
            else:
                expected = 1
        elif isinstance(b,SphereSurface):
            gap = _surface_residual(a,b.center)-b.radius
            expected = 0 if gap>1e-12 else 1
    elif isinstance(a,SphereSurface) and isinstance(b,SphereSurface):
        d = (a.center-b.center).length()
        expected = 0 if d> a.radius+b.radius+1e-12 or d<abs(a.radius-b.radius)-1e-12 else 1
    elif ((isinstance(a,SphereSurface) and isinstance(b,CylinderSurface)) or
          (isinstance(b,SphereSurface) and isinstance(a,CylinderSurface))):
        cyl,sphere = (a,b) if isinstance(a,CylinderSurface) else (b,a)
        radial = cyl._radial(sphere.center).length()
        if abs(radial-cyl.radius)>sphere.radius:
            expected = 0
        elif radial+cyl.radius < sphere.radius-tol:
            expected = 2
        elif empty:
            raise CoreGapError("missing cylinder/sphere intersection")
    elif isinstance(a,CylinderSurface) and isinstance(b,CylinderSurface):
        axis = a.axis.cross(b.axis)
        delta = b.origin-a.origin
        if axis.length() < 1e-9:
            linear = True
            d = delta.cross(a.axis).length()
            if abs(a.radius-b.radius)+tol < d < a.radius+b.radius-tol:
                expected = 2
        else:
            d = abs(delta.dot(axis))/axis.length()
            if d < abs(a.radius-b.radius)-tol:
                expected = 2  # two disjoint loops around the smaller cylinder
            elif d<=tol and abs(a.radius-b.radius)<=tol:
                expected = 2
            elif abs(a.radius-b.radius)+tol < d < a.radius+b.radius-tol:
                expected = 1
            elif empty and d < a.radius+b.radius-tol:
                raise CoreGapError("missing branches on crossing cylinders")
    if expected is not None and (0 if empty else len(curves)) != expected:
        raise CoreGapError("incomplete intersection: expected %d branch(es)" % expected)
    if empty:
        return
    if any(isinstance(c,CylinderSection) for c in curves):
        labels = {c.branch for c in curves if isinstance(c,CylinderSection)}
        if (not isinstance(a,CylinderSurface) or not isinstance(b,CylinderSurface) or
                expected not in (1,2) or labels != ({0} if expected==1 else {-1,1})):
            raise CoreGapError("ambiguous or repeated branches on crossing cylinders")
    # A numerical IntersectionCurve also exposes the legacy LINE tag.
    # Only an analytic generator has a line parametrization.
    straight = all(c.kind == _CONIC_LINE and c.lines is None for c in curves)
    if linear and not straight:
        raise CoreGapError("expected a straight intersection")
    if len(curves)==2 and straight:
        p,q = (c.parametrize(0.) for c in curves)
        axis = curves[0].parametrize(1.) - p
        if not (axis.length()>0 and (q-p).cross(axis).length()>tol*axis.length()):
            raise CoreGapError("unresolved or repeated intersection line")
    for curve in curves:
        h.stress()
        if curve.lines is not None:
            if len(curve.lines) < 2:
                raise CoreGapError("insufficient points on intersection branch")
            points = curve.lines
            h.stress_amount(1+len(points)/4)
            h.charge(192*len(points))
        elif isinstance(curve,CylinderSection):
            h.stress_amount(16)
            points = (curve.point(math.tau*i/16) for i in range(16))
        elif curve.kind in (_CONIC_POINT, _CONIC_LINE, _CONIC_CIRCLE, _CONIC_ELLIPSE):
            points = (curve.parametrize(t) for t in (0.,1.,2.,3.,4.))
        else:
            raise CoreGapError("invalid intersection curve")
        for p in points:
            if p is None or not all(map(math.isfinite,(p.x,p.y,p.z))):
                raise CoreGapError("non-finite intersection")
            err = max(tol,32*max(math.ulp(t) for t in (p.x,p.y,p.z)))
            if not (_surface_residual(a,p)<=err and _surface_residual(b,p)<=err):
                raise CoreGapError("intersection point is off its supporting surfaces")


def _roundoff(a,b,tol):
    # Physical distances are measured in model units. Only arithmetic
    # noise can be erased when identifying equal or tangent supports.
    scale = max(a.origin.length(),b.origin.length(),
                getattr(a,"radius",0.),getattr(b,"radius",0.))
    return min(tol,32*math.ulp(scale))


def _confirm_generator(a,b,tol):
    if isinstance(b,PlaneSurface):
        a,b = b,a
    if isinstance(a,PlaneSurface):
        parallel = abs(a.normal.dot(b.axis))
        error = abs(abs((a.origin-b.origin).dot(a.normal))-b.radius)
    else:
        parallel = a.axis.cross(b.axis).length()
        d = (b.origin-a.origin).cross(a.axis).length()
        error = min(abs(d-a.radius-b.radius),abs(d-abs(a.radius-b.radius)))
    if parallel>32*math.ulp(1.) or error>_roundoff(a,b,tol):
        raise CoreGapError("cannot distinguish tangency from a narrow crossing or a gap")


def _disjoint(left, right):
    return left and right and any(x1<y0 or y1<x0 for x0,x1,y0,y1 in zip(*left,*right))


def _cross(u, v):
    return tuple(u[i-2]*v[i-1]-u[i-1]*v[i-2] for i in range(3))


def _exact_contact(a, b, h, *, crossing=False):
    """Certify a candidate incidence without taking a square root.

    The interval graph identifies the two radial limits at contact. A
    nonzero residual, however small, must not become that identification.
    """
    with h.scope():
        ar = Arithmetic(h)
        plane = isinstance(a, PlaneSurface)
        u = _direction(ar, a, a.normal if plane else a.axis)
        v = _direction(ar, b, b.axis)
        p, q = _values(h, a.origin), _values(h, b.origin)
        r = _number(h, b.radius)
        s = 0 if plane else _number(h, a.radius)
        ar.batch(96, 24*_width(u+v+p+q+(r,s)))
        d = tuple(x-y for x,y in zip(p,q))
        if plane:
            return not _dot(u,v) and _dot(d,u)**2 == r*r*_dot(u,u)
        n = _cross(u,v)
        if crossing:
            return s == r and any(n) and not _dot(n,d)
        if any(n):
            return False
        offset = _cross(d,u)
        return _dot(offset,offset) in ((r-s)**2*_dot(u,u), (r+s)**2*_dot(u,u))


def _regular_generators(fa, fb, sine, tol, h):
    """Can the line solver represent a transverse cut on both finite walls?

    A rotation of the axis changes radial distance by at most
    sin(angle) * distance to its origin. Axial height has no interior
    extremum on a regular cylinder, so all trim loops bound this reach.
    Near either tangency, small radial errors move the lines much further.
    """
    if sine > 64*math.ulp(1.):
        return False  # outside the parallel branch of the surface solver
    with h.scope():
        h.stress_amount(16)
        h.charge(2048)
        for wall, other in ((fa,fb),(fb,fa)):
            a,b = wall.surface,other.surface
            interval = _trim_enclosure(wall,h,frame=(a.origin,(a.axis,)),margin=tol)
            if interval is None:
                return False
            lo,hi = interval
            reach = math.hypot(max(abs(lo[0]),abs(hi[0])), a.radius+tol)
            delta = a.origin-b.origin
            d = delta.cross(b.axis).length()
            inner,outer = abs(a.radius-b.radius), a.radius+b.radius
            drift = reach*(sine+8*math.ulp(1.)) + 32*math.ulp(max(delta.length(),outer))
            gap = min(abs(d-inner),abs(d-outer))
            if not (math.isfinite(drift) and gap > tol+drift and drift < tol):
                return False
            # By the cosine law sin(crossing angle) >= gap/(r1+r2).
            # Retain clearance throughout the band, including roundoff.
            if inner < d < outer and drift >= tol*((gap-drift)/outer):
                return False
    return True


def _separate_trims(plane, wall, tol, h):
    """Prove separation of two finite patches in the wall's local frame.

    Linear extrema on a bounded plane patch occur on its trim. On the
    cylinder height has no interior extremum, and each radial projection
    is constant along a generator reaching the trim. This last property
    does not extend to an arbitrary direction or to a tapered surface.
    """
    with h.scope():
        h.stress_amount(12)
        h.charge(4096)
        b = wall.surface
        if not isinstance(b,CylinderSurface):
            return False
        tangent = b.axis.cross(plane.surface.normal)
        if not .5 < tangent.length() < 2:
            return False
        frame = b.origin,(b.axis,tangent,tangent.cross(b.axis))
        a_box = _trim_enclosure(plane,h,frame=frame,margin=tol,bounded_arcs=True)
        b_box = _trim_enclosure(wall,h,frame=frame,margin=tol,bounded_arcs=True)
        if a_box is None or b_box is None:
            return False
        # The computed radial axes may have a small axial component.
        # Allow its drift over the entire height, even for long walls.
        low,high = b_box
        drift = 128*math.ulp(max(abs(low[0]),abs(high[0]),b.radius))
        for i in (1,2):
            low[i] -= drift
            high[i] += drift
        return _disjoint(a_box,b_box)


def interval_charts(faces_a, faces_b, tol, h):
    """Sufficient conditions for the bounded line/conic interval algorithm.

    A pair of axial charts has two radial windows on the common normal.
    Simple endpoints are regular. Two identical windows factor into two
    conics. A single shared endpoint requires the full local sector order.
    Decide this *before* solving any sections, never after a failed solve.
    """
    h.stress_amount(1+len(faces_a)+len(faces_b))
    h.charge(1024+704*(len(faces_a)+len(faces_b)))
    bounds = {f:_bounds(f,tol,h) for group in (faces_a,faces_b) for f in group}
    excluded = set()
    active = []
    for faces, others in ((faces_a, faces_b), (faces_b, faces_a)):
        axes = []
        for f in faces:
            chart = getattr(f.surface, "section_chart", None)
            if chart == "axial":
                axes.append(f)
            elif chart != "affine":
                # A certified enclosure may exclude a whole trimmed face from
                # every cut. It still participates in solid classification.
                h.stress_amount(1+len(others))
                if not all(_disjoint(bounds[f], bounds[g]) for g in others):
                    return None
        active.append(axes)
        # A generator can also be the common trim of a plane and a wall.
        if axes:
            h.stress_amount(1+len(others))
            planes = [f for f in others if isinstance(f.surface, PlaneSurface)]
            for wall in axes:
                h.stress_amount(1+len(planes))
                b = wall.surface
                for face in planes:
                    a = face.surface
                    if abs(a.normal.dot(b.axis)) >= 1e-9 or _disjoint(bounds[wall],bounds[face]):
                        continue
                    d = abs((a.origin-b.origin).dot(a.normal))
                    if abs(d-b.radius) <= max(tol,64*math.ulp(max(d,b.radius)),1e-12):
                        if not _exact_contact(a,b,h):
                            if not _separate_trims(face,wall,tol,h):
                                return None
                            h.charge(192)
                            excluded.add((face,wall))
    for fa in active[0]:
        h.stress_amount(1+len(active[1]))
        for fb in active[1]:
            if _disjoint(bounds[fa], bounds[fb]):
                continue
            a, b = fa.surface, fb.surface
            n = a.axis.cross(b.axis)
            length = n.length()
            inner, outer = abs(a.radius-b.radius), a.radius+b.radius
            delta = a.origin-b.origin
            if length < 1e-9:
                d = delta.cross(a.axis).length()
                eps = max(tol,64*math.ulp(max(a.radius,b.radius,d)),1e-12)
                if min(abs(d-inner),abs(d-outer)) <= eps:
                    if not _exact_contact(a,b,h):
                        return None
                elif length and not _regular_generators(fa,fb,length,tol,h):
                    return None
                continue
            d = abs(delta.dot(n))/length
            eps = 64*math.ulp(max(a.radius, b.radius, d))
            if d <= eps and inner <= eps:
                if not _exact_contact(a,b,h,crossing=True) or not isolated_junctions(fa, fb, tol, h):
                    return None
                continue
            if min(abs(d-inner), abs(d-outer)) <= max(eps, tol):
                return None
    return bounds,excluded


class Sections:
    """One result per candidate face pair. Retained until both operands are cut."""
    def __init__(self, faces_a, faces_b, tol, h, charts=None):
        h.stress()
        if charts is None:
            charts = interval_charts(faces_a, faces_b, tol, h)
            if charts is None:
                raise CoreGapError("bounded intervals unavailable, supply complete solid operands")
        boxes,excluded = charts
        self.tangent = {}
        self.answers = {}
        self.coincident = set()
        for fa in faces_a:
            h.stress_amount(1+len(faces_b)/8)
            for fb in faces_b:
                if (_disjoint(boxes[fa],boxes[fb]) or
                        (excluded and ((fa,fb) in excluded or (fb,fa) in excluded))):
                    continue
                a,b = fa.surface,fb.surface
                h.stress()
                h.charge(1536)
                try:
                    if _same_surface(a,b,tol) is not None:
                        if _same_surface(a,b,_roundoff(a,b,tol)) is None:
                            raise CoreGapError("distinct surface separation within model tolerance")
                        self.coincident.add((fa,fb))
                        continue
                    curves = a.intersect(b,h=h)
                    _check_answer(a,b,curves,tol,h)
                except h.interruption_errors:
                    raise
                except (UnsupportedError, ValueError, ArithmeticError) as exc:
                    raise CoreGapError("surface intersection %s / %s: %s" %
                                       (type(a).__name__, type(b).__name__, exc or type(exc).__name__),
                                       hint="intersection incomplete, check surface types and contact") from exc
                if (len(curves)==1 and curves[0].kind==_CONIC_LINE and
                        curves[0].lines is None and
                        (isinstance(a,CylinderSurface) or isinstance(b,CylinderSurface))):
                    # An isolated generator of two parallel walls, or of a
                    # wall and a plane, is a contact without a change of side.
                    _confirm_generator(a,b,tol)
                    self.tangent[fa,fb] = None
                if curves[0].kind != _CONIC_EMPTY:
                    h.charge(512 * len(curves))
                    self.answers[fa,fb] = tuple(curves)

    @property
    def overlay(self):
        return bool(self.coincident or self.tangent)

    def get(self,fa,fb):
        return self.answers.get((fa,fb)) or self.answers.get((fb,fa),())
