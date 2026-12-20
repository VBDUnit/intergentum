# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Closed trim domains on implicit sections.

Each predicate declares *all* its boundary equations. Evaluate the program on
the certified signs on a vertex or open branch, never on a sampled polyline.
A negative sign is exterior, zero is boundary and a positive sign is interior.
"""
from dataclasses import dataclass
import math

from ..core.errors import CoreGapError, MalformedError
from ..core.limits import _builder_h
from ..geom._exact import Arithmetic, require
from ..geom.curve import Circle, CylinderSection, Ellipse, Line
from ..geom.implicit import AXES, Form, _direction, _gradient, _dot, _values, _width, _number, from_surface
from ..geom.surface import PlaneSurface


@dataclass(frozen=True, slots=True)
class Trim:
    forms: tuple
    program: tuple

    def locate(self, signs, h):
        require(len(signs) == len(self.forms), "incomplete boundary sign vector")
        return evaluate_signs(self.program, signs, h)


def evaluate_signs(program, signs, h):
    """Evaluate the same logic on original signs or verified open-subtree values."""
    h.stress_amount(1+len(program)+len(signs))
    with h.scope():
        h.charge(160*(1+len(program)+len(signs)))
        pos = 0
        stack = []
        for op, arg in program:
            if op == "side":
                value = signs[pos]*arg
                pos += 1
            elif op == "turn":
                # A generator through an endpoint is taken just after
                # that angle for every incident trim, including its mate.
                value = signs[pos] or signs[pos+1]
                pos += 2
            elif op == "edge":
                # Oriented ray crossing with a common infinitesimal offset
                # (eps², eps). On curved edges XOR the chord crossing with
                # membership of its elliptic segment. The chord is internal.
                y0, y1, along, side = signs[pos:pos+4]
                pos += 4
                direction, perturb, cap = arg
                test = side or perturb
                crossed = ((y0 < 0) != (y1 < 0)) and test == direction
                border = not side and along <= 0
                if cap:
                    ellipse = signs[pos]
                    pos += 1
                    border = not ellipse and side in (0, cap)
                    crossed ^= ellipse < 0 and test == cap
                value = 0 if border else 1 if crossed else -1
            else:
                require(0 < arg <= len(stack), "invalid domain program")
                parts = stack[-arg:]
                del stack[-arg:]
                if op == "all":
                    value = min(parts)
                elif op == "any":
                    value = max(parts)
                elif op == "difference" and arg == 2:
                    # Keep the interface. Solid regularization uses open cells.
                    value = min(parts[0], -parts[1])
                elif op == "parity":
                    value = 0 if 0 in parts else (1 if parts.count(1)%2 else -1)
                else:
                    raise MalformedError("unknown trim operator")
            stack.append(value)
        require(pos == len(signs) and len(stack) == 1, "invalid boundary expression")
        return stack[0]


def side(surface, sign=1, *, h=None):
    """Select sign * F >= 0."""
    h = _builder_h(h)
    h.stress()
    if sign not in (-1, 1):
        raise MalformedError("trim orientation must be +1 or -1")
    form = from_surface(surface, h=h)
    h.charge(256)
    return Trim((form,), (("side", sign),))


def combine(op, parts, *, h=None):
    """Closed constraints. Difference means first inside and second outside or on."""
    h = _builder_h(h)
    h.stress()
    if (op not in ("all", "any", "parity", "difference") or type(parts) not in (tuple, list)
            or not parts or (op == "difference" and len(parts) != 2)):
        raise MalformedError("expected nonempty trim combination")
    h.stress_amount(len(parts))
    size = sum(len(p.forms)+len(p.program) for p in parts)
    h.stress_amount(size)
    h.charge(256+32*size)
    return Trim(tuple(f for p in parts for f in p.forms),
                tuple(q for p in parts for q in p.program)+((op, len(parts)),))


def _cross(a, b):
    return tuple(a[i-2]*b[i-1]-a[i-1]*b[i-2] for i in range(3))


def _sub(a, b):
    return tuple(x-y for x, y in zip(a, b))


def _plane(ar, origin, n):
    return Form((0,)*6+tuple(n)+(0,), origin, h=ar.h)


def _square(v):
    x, y, z = v
    return x*x, y*y, z*z, 2*x*y, 2*x*z, 2*y*z


def _ellipse(ar, curve):
    """Dual coordinates preserve both semi-axes, including a non-unit input basis."""
    h = ar.h
    c = _values(h, curve.center)
    a, b = _values(h, curve.u_dir), _values(h, curve.v_dir)
    r, s = ((curve.radius, curve.radius) if isinstance(curve, Circle)
            else (curve.semi_u, curve.semi_v))
    r, s = _number(h, r), _number(h, s)
    ar.batch(224, 18*_width(c+a+b+(r, s)))
    n = _cross(a, b)
    d = _dot(n, n)
    require(d and r > 0 and s > 0, "degenerate conic trim")
    u = tuple(x/(r*d) for x in _cross(b, n))
    v = tuple(x/(s*d) for x in _cross(n, a))
    q = tuple(i+j for i, j in zip(_square(u), _square(v)))
    return _plane(ar, c, n), Form(q+(0, 0, 0, -1), c, h=h)


def _ends(ar, edge, tol):
    h = ar.h
    p, q = _values(h, edge.v_start.point), _values(h, edge.v_end.point)
    ar.batch(96, 6*_width(p+q+(tol,)))
    if edge.curve is not None:
        # A complete periodic rim has no distinguished phase. A chart
        # rotation can move its one vertex around the same closed support.
        full = (isinstance(edge.curve, (Circle, Ellipse)) and edge.v_start is edge.v_end
                and abs(abs(edge.t1-edge.t0)-math.tau) <= 1e-12)
        for t, v in ((edge.t0, edge.v_start), (edge.t1, edge.v_end)):
            if full:
                t = edge.curve.param_of_point(v.point)
            if not (edge.curve.point(t)-v.point).length() <= tol:
                raise CoreGapError("trim parameter misses its B-rep vertex", code="SECTION_TRIM")
    return p, q


def _arc_side(ar, edge, p, q, normal, *, reverse=False, origin=None):
    """A chord of a convex conic selects one complete arc, even across a seam."""
    size = abs(edge.t1-edge.t0)
    require(0 < size <= math.tau+1e-12, "invalid periodic trim")
    if p == q:
        require(abs(size-math.tau) <= 1e-12, "coincident partial arc ends")
        return None, 0
    require(size < math.tau, "open ends on a complete ellipse")
    # Positive progression on an ellipse has the orientation of its
    # ordered basis. A projection preserves or reverses that orientation
    # according to its determinant. A sagitta may be arbitrarily small.
    c = edge.curve
    if isinstance(c,CylinderSection):
        # The caller partitions at every chart turn. The sign of angular
        # velocity is constant in the open interval on this wall.
        t = edge.t0+(edge.t1-edge.t0)/2
        require(min(edge.t0,edge.t1)<t<max(edge.t0,edge.t1), "unresolved spatial trim phase")
        u = _sub(_values(ar.h,c.point(t)),origin)
        v = _values(ar.h,c.tangent(t))
    else:
        u,v = _values(ar.h,c.u_dir),_values(ar.h,c.v_dir)
    ar.batch(96, 6*_width(p+q+u+v+normal))
    direction = _cross(normal, _sub(q, p))
    sense = _dot(normal,_cross(u,v))
    require(sense and any(direction), "stationary or collapsed conic projection")
    forward = (edge.t1>edge.t0) != reverse
    return _plane(ar,p,direction), -1 if (sense>0)==forward else 1


def edge_supports(edge, *, tolerance=1e-7, h=None):
    """Convert a bounded BEdge into two carriers and its true parameter window."""
    h = _builder_h(h)
    ar = Arithmetic(h)
    tol = _number(h, tolerance)
    if tol <= 0:
        raise MalformedError("positive trim tolerance required")
    c = edge.curve
    if c is not None and not isinstance(c, (Line, Circle, Ellipse)):
        raise CoreGapError("edge needs its original algebraic branch", code="SECTION_TRIM")
    p, q = _ends(ar, edge, tol)
    if isinstance(c, (Circle, Ellipse)):
        plane, wall = _ellipse(ar, c)
        chord, sign = _arc_side(ar, edge, p, q, plane.coefficients[6:9])
        return plane, wall, side(chord, sign, h=h) if chord else None
    d = _sub(q, p)
    i = max(range(3), key=lambda j: abs(d[j]))
    require(d[i], "collapsed segment")
    normals = [tuple(d[i]*(k == j)-d[j]*(k == i) for k in range(3))
               for j in range(3) if j != i]
    limits = combine("all", (side(_plane(ar, p, d), h=h), side(_plane(ar, q, d), -1, h=h)), h=h)
    return _plane(ar, p, normals[0]), _plane(ar, p, normals[1]), limits


def planar_trim(face, *, tolerance=1e-7, h=None, paired=False):
    """Boundary-inclusive odd/even region of closed planar loops at any depth."""
    h = _builder_h(h)
    ar = Arithmetic(h)
    tol = _number(h, tolerance)
    if tol <= 0 or not isinstance(face.surface, PlaneSurface) or not face.loops:
        raise MalformedError("bounded planar face and positive tolerance required")
    surf = face.surface
    u, v = _values(h, surf.u_axis), _values(h, surf.v_axis)
    n = _cross(u, v)
    regions = []
    for loop in face.loops:
        h.stress()
        require(loop.coedges, "empty contour")
        h.charge(512*len(loop.coedges))
        h.stress_amount(len(loop.coedges))
        pieces = []
        previous = loop.coedges[-1].end_vertex()
        for use in loop.coedges:
            edge = use.edge
            require(edge and previous is use.start_vertex(), "disconnected trim")
            previous = use.end_vertex()
            c = edge.curve
            if c is not None and not isinstance(c, (Line, Circle, Ellipse)):
                raise CoreGapError("planar loop needs algebraic boundary data", code="SECTION_TRIM")
            p, q = _ends(ar, edge, tol)
            require(all(abs(surf.signed_distance(w.point)) <= tol
                        for w in (edge.v_start, edge.v_end)), "edge outside support plane")
            if not use.orientation:
                p, q = q, p
            cap = 0
            if isinstance(c, (Circle, Ellipse)):
                _, wall = _ellipse(ar, c)
                require(abs(surf.signed_distance(c.center)) <= tol and
                        max(abs(surf.normal.dot(c.u_dir)), abs(surf.normal.dot(c.v_dir))) <= 1e-12,
                        "conic outside support plane")
                chord, cap = _arc_side(ar, edge, p, q, n, reverse=not use.orientation)
                if not cap:
                    require(len(loop.coedges) == 1, "full ellipse in a composite loop")
                    if paired:
                        # The adjacent band verifies the complete conic against
                        # both carriers. Use that very equation on the cap.
                        other = use.mate.loop.face.surface
                        if not isinstance(other, PlaneSurface):
                            wall = from_surface(other, h=h)
                    pieces.append(side(wall, -1, h=h))
                    continue
            d = _sub(q, p)
            dx, dy = _dot(d, u), _dot(d, v)
            require(dx or dy, "degenerate chord")
            chord = _plane(ar, p, _cross(n, d))
            # On the chord, (D·(X-P)) (D·(X-Q)) <= 0 selects the segment.
            along = Form(_square(d)+tuple(-_dot(d, d)*x for x in d)+(0,), p, h=h)
            forms = (_plane(ar, p, v), _plane(ar, q, v), along, chord)
            direction = (dy > 0)-(dy < 0)
            perturb = (1 if dx > 0 else -1) if dx else -direction
            pieces.append(Trim(forms+((wall,) if cap else ()),
                               (("edge", (direction, perturb, cap)),)))
        regions.append(combine("parity", pieces, h=h))
    return combine("parity", regions, h=h)


def _paired_rim(ar, form, plane, p, u, v, tol):
    """Certify the entire rounded ellipse against an actual planar neighbour.

    Project the stored ellipse to that plane. In its coordinates the exact
    section on each ray has P(r)=A*r²+B*r+C. If C<0 and A>|B| there is one
    positive root and |r-1| <= |P(1)|/(A-|B|). Bound both the projection
    distance and this radial correction uniformly for all angles.
    """
    o = _values(ar.h, plane.origin)
    n = _direction(ar, plane, plane.normal)
    ar.batch(384, 20*_width(p+u+v+o+n))
    den = _dot(n, n)
    require(den, "missing plane normal")
    offsets = tuple(_dot(q, n)/den for q in (_sub(p,o), u, v))
    error = sum(map(abs, offsets))*sum(map(abs, n))
    a, b, c = (_sub(q, tuple(x*d for x in n)) for q,d in zip((p,u,v), offsets))
    q = form.pullback(a, (b,c,n), h=ar.h).coefficients
    ar.batch(192, 12*_width(q+a+b+c+(tol,error)))
    mixed = abs(q[3])/2+abs(q[6])+abs(q[7])
    minimum = min(q[0], q[1])-mixed
    residual = max(abs(q[0]+q[9]), abs(q[1]+q[9]))+mixed
    require(q[9] < 0 and minimum > 0 and error <= tol and
            residual*sum(map(abs,b+c)) <= (tol-error)*minimum,
            "rim does not match the two supporting equations within tolerance")
    return a, n


def face_trim(face, *, tolerance=1e-7, h=None, paired=False):
    """Read an existing face without ever treating a UV seam as a boundary.

    A complete transverse conic of an implicit form is a level boundary. Two
    parallel ones bound a band, a singular tip may replace one end. Verify
    the restriction of F to the *entire* conic by polynomial identity.
    More general boundaries need explicit domains and their old branches.
    """
    h = _builder_h(h)
    h.stress()
    if isinstance(face.surface, PlaneSurface):
        return planar_trim(face, tolerance=tolerance, h=h, paired=paired)
    ar = Arithmetic(h)
    tol = _number(h, tolerance)
    if tol <= 0 or not face.loops:
        raise MalformedError("invalid face or tolerance")
    form = from_surface(face.surface, h=h)
    rims, seams = [], {}
    for loop in face.loops:
        h.stress_amount(1+len(loop.coedges))
        h.charge(512*(1+len(loop.coedges)))
        require(loop.coedges, "empty surface contour")
        for coedge in loop.coedges:
            e = coedge.edge
            if e is None:
                raise CoreGapError("missing boundary edge", code="SECTION_TRIM")
            if "seam" in e.flags:
                seams.setdefault(e, []).append(coedge.orientation)
                continue
            c = e.curve
            if not (isinstance(c, (Circle, Ellipse)) and e.v_start is e.v_end and
                    abs(abs(e.t1-e.t0)-math.tau) <= 1e-12):
                raise CoreGapError("provide the original bounded section and its trim domain",
                                   code="SECTION_TRIM")
            _ends(ar, e, tol)
            r, s = ((c.radius, c.radius) if isinstance(c, Circle) else (c.semi_u, c.semi_v))
            p = _values(h, c.center)
            u = tuple(x*_number(h, r) for x in _values(h, c.u_dir))
            v = tuple(x*_number(h, s) for x in _values(h, c.v_dir))
            ar.batch(160, 10*_width(u+v+p))
            n = _cross(u, v)
            require(any(n), "zero area transverse conic")
            if paired and isinstance(coedge.mate.loop.face.surface, PlaneSurface):
                rims.append(_paired_rim(ar, form, coedge.mate.loop.face.surface, p, u, v, tol))
                continue
            q = form.pullback(p, (u, v, n), h=h).coefficients
            require(q[0] and q[0] == q[1] == -q[9] and not (q[3] or q[6] or q[7]),
                    "boundary conic not verified on the support")
            rims.append((p, n))
    require(all(sorted(s) == [False, True] for s in seams.values()), "unpaired chart seam")
    if not rims:
        require(form.describe(h=h).kind == "ellipsoid", "unbounded face with no verified rim")
        return None
    if len(rims) == 1:
        tips = set()
        for edge in seams:
            for endpoint in (edge.v_start, edge.v_end):
                value, grad = form.evaluate(endpoint.point, h=h)
                if not value and not any(grad):
                    tips.add(_values(h, endpoint.point))
        require(len(tips) == 1, "one rim without a unique singular end")
        rims.append((tips.pop(), rims[0][1]))
    require(len(rims) == 2, "multiple bands need explicit domain data")
    (a, n), (b, m) = rims
    ar.batch(64, 6*_width(a+b+n+m))
    d = _dot(n, _sub(b, a))
    require(d and not any(_cross(n, m)), "expected distinct parallel end contours")
    sign = 1 if d > 0 else -1
    return combine("all", (side(_plane(ar, a, n), sign, h=h),
                           side(_plane(ar, b, n), -sign, h=h)), h=h)


def _angular_interval(ar, axis, origin, p, q, which):
    """Oriented radial half-planes, independent of the seam and radius."""
    # _arc_side uses axis cross chord, positive on clockwise arcs.
    if which > 0:
        p,q = q,p
    ar.batch(160, 10*_width(axis+origin+p+q))
    a,b = _sub(p,origin),_sub(q,origin)
    left,right = _cross(axis,a),_cross(b,axis)
    span = _dot(left,b)
    require(span or _dot(left,right)>0, "collapsed angular trim")
    def turn(n):
        derivative = _cross(n,axis)
        return Trim((_plane(ar,origin,n),_plane(ar,origin,derivative)), (("turn",2),))
    return combine("all" if span >= 0 else "any", (turn(left), turn(right)), h=ar.h)


def _branch_plane(ar, wall, axis, neighbour):
    """Separate the two sides of the common normal in an axial chart.

    In a transverse section the two intersections of a round support
    with a straight or a round boundary are exchanged by reflection
    about their common normal. At tangency that same line separates
    the two germs with identical carrier signs. Construct its lift
    from the *supports*, not a rounded end point of a periodic arc.
    """
    h = ar.h
    origin = _values(h, wall.origin)
    if isinstance(neighbour, PlaneSurface):
        normal = _direction(ar, neighbour, neighbour.normal)
    elif getattr(neighbour, "section_chart", None) == "axial":
        other = _values(h, neighbour.origin)
        ar.batch(8, 2*_width(other+origin))
        normal = _sub(other, origin)
    else:
        return None
    ar.batch(48, 4*_width(axis+normal))
    n = _cross(axis, normal)
    return _plane(ar, origin, n) if any(n) else None


def _axial_window(ar, face, tol):
    """Odd/even crossings on a generator of a previously cut axial chart.

    The native graph splits a returning branch into monotone angular
    intervals. Radial half-planes select each angular interval.
    On a generator through X the other equation is A*t²+B(X)*t+C(X).
    All crossing tests below are signs at X. Neither a sample of the
    section nor a polygonal approximation determines containment.
    """
    h = ar.h
    axis = _direction(ar, face.surface, face.surface.axis)
    crossings = []
    separators = []
    for loop in face.loops:
        h.stress_amount(1+len(loop.coedges))
        h.charge(192*len(loop.coedges))
        for use in loop.coedges:
            edge = use.edge
            if "seam" in edge.flags:
                continue
            p, q = _ends(ar, edge, tol)
            c = edge.curve
            if c is None or isinstance(c, Line):
                d = _cross(axis, _sub(q, p))
                ar.batch(32, 4*_width(d+axis+(tol,)))
                require(_dot(d,d) <= tol*tol*_dot(axis,axis), "non-axial straight trim")
                neighbour = use.mate.loop.face
                if neighbour is not face:
                    guard = _branch_plane(ar, face.surface, axis, neighbour.surface)
                    if guard is not None:
                        h.charge(96)
                        separators.append(guard)
                continue
            if not isinstance(c,(Circle,Ellipse,CylinderSection)):
                raise CoreGapError("missing algebraic trim branch", code="SECTION_TRIM")
            if isinstance(c,CylinderSection):
                # Returning branches must already be split at the turns.
                start, stop = sorted((edge.t0,edge.t1))
                quarter = math.pi/2
                k = math.floor(start/quarter+1e-12)+1
                require(stop <= k*quarter+1e-12, "spatial branch crosses a chart turn")
            chord, which = _arc_side(ar, edge, p, q, axis, origin=_values(h,face.surface.origin))
            carrier = from_surface(use.mate.loop.face.surface, h=h)
            row = carrier.coefficients
            ar.batch(160, 10*_width(row+axis))
            # The derivative with respect to the generator coordinate is
            # affine in the local coordinates of the neighbouring support.
            constant = _dot(axis,row[6:9])
            slopes = tuple(_dot(axis,_gradient(row,unit))-constant for unit in AXES)
            leading = _dot(slopes,axis)
            # Select the recorded branch once in the open parameter window.
            # Its derivative sign cannot change before the next turning point.
            mid = c.point((edge.t0+edge.t1)/2)
            _, grad = carrier.evaluate(mid,h=h)
            ar.batch(48, 4*_width(grad+axis))
            derivative = _dot(grad,axis)
            require(derivative, "stationary lift inside an axial trim")
            sign = 1 if derivative > 0 else -1
            if not leading:
                above = side(carrier,-sign,h=h)
            else:
                scale = 1 if leading > 0 else -1
                linear = Form((0,)*6+slopes+(constant,), carrier.origin, carrier.scale, h=h)
                # With A positive, the upper root is positive iff C<0
                # or B<0. The lower is positive iff C>0 and B<0.
                upper = sign == scale
                above = combine("any" if upper else "all",
                                (side(carrier,-sign,h=h),side(linear,-scale,h=h)), h=h)
            if chord is not None:
                window = _angular_interval(ar,axis,_values(h,face.surface.origin),p,q,which)
                above = combine("all",(above,window),h=h)
            crossings.append(above)
    require(crossings, "axial chart has no transverse boundaries")
    return combine("parity",crossings,h=h), tuple(separators)


def _incident_plane(ar, face, form, tol):
    """Preserve exact incidence of straight polygon edges when possible.

    Normalizing a direction in binary floating point can make even integer
    vertices lie on opposite sides of the resulting equation. Restore the
    projective normal only if *all* stored endpoints certify one plane
    and its orientation agrees with the declared support to roundoff.
    """
    h = ar.h
    original = form.coefficients[6:9]
    if sum(bool(c) for c in original) == 1:
        return form
    points = []
    for loop in face.loops:
        h.stress_amount(1+len(loop.coedges))
        h.charge(896*len(loop.coedges))
        for use in loop.coedges:
            if use.edge.curve is not None and not isinstance(use.edge.curve, Line):
                return form
            points.append(_values(h, use.start_vertex().point))
    p = points[0]
    vector = normal = None
    for q in points[1:]:
        ar.batch(64, 12*_width(p+q+(vector or ())+(normal or ())))
        direction = _sub(q, p)
        if normal is not None:
            if _dot(normal, direction):
                return form
        elif vector is not None:
            n = _cross(vector, direction)
            if any(n):
                normal = n
        elif any(direction):
            vector = direction
    if normal is None:
        return form
    ar.batch(128, 12*_width(normal+original+form.origin+p+(tol,)))
    skew = _cross(original, normal)
    if _dot(skew, skew)*2**90 > _dot(original, original)*_dot(normal, normal):
        return form
    # Planar trim validation checks membership of each edge endpoint too.
    if abs(_dot(_sub(p,form.origin), original)) > tol:
        return form
    if _dot(normal, original) < 0:
        normal = tuple(-c for c in normal)
    return _plane(ar, p, normal)


@dataclass(frozen=True, slots=True)
class _Contour:
    coedges: tuple


@dataclass(frozen=True, slots=True)
class _Patch:
    surface: object
    loops: tuple


def patch_window(h, faces, tolerance):
    """Read the exterior cycles of a connected patch without editing the B-rep.

    Skipping a pair of opposed uses continues at the mate's successor.
    Purely internal vertex fans need no boundary walk. Keep a face's own
    periodic seam for the chart reader, including singular end data.
    """
    h.stress_amount(1+len(faces))
    h.charge(1024+128*len(faces))
    members = set(faces)
    boundary, internal = {}, set()
    for f in faces:
        h.stress_amount(1+len(f.loops))
        for loop in f.loops:
            h.stress_amount(1+len(loop.coedges))
            h.charge(384*len(loop.coedges))
            for use in loop.coedges:
                other = use.mate.loop.face
                if other is not f and other in members:
                    require(use.orientation != use.mate.orientation, "inconsistent patch orientation")
                    internal.add(use)
                else:
                    boundary[use] = None
    require(boundary, "closed patch without a certified chart")
    loops = []
    while boundary:
        start, _ = boundary.popitem()
        chain = [start]
        use = start.next
        while use is not start:
            h.stress()
            if use in internal:
                internal.remove(use)
                use = use.mate.next
            else:
                require(use in boundary, "broken patch boundary")
                del boundary[use]
                chain.append(use)
                use = use.next
        loops.append(_Contour(tuple(chain)))
    return solid_window(_Patch(faces[0].surface, tuple(loops)), tolerance, h)[1]


def solid_window(face, tolerance, h):
    """The trim and supporting planes that distinguish its branches."""
    form = from_surface(face.surface,h=h)
    if getattr(face.surface, "section_chart", None) == "axial":
        for loop in face.loops:
            h.stress_amount(1+len(loop.coedges))
            if any("seam" not in ce.edge.flags and ce.edge.v_start is not ce.edge.v_end
                   for ce in loop.coedges):
                window, guards = _axial_window(Arithmetic(h), face, _number(h,tolerance))
                return form, window, guards
    window = face_trim(face,tolerance=tolerance,h=h,paired=True)
    if isinstance(face.surface, PlaneSurface):
        form = _incident_plane(Arithmetic(h), face, form, _number(h,tolerance))
    guards = window.forms if any(form.coefficients[:6]) and window is not None else ()
    return form,window,guards
