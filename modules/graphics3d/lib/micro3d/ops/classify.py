# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ops.classify — модуль пакета micro3d (см. ARCHITECTURE.md)."""
import math

from ..brep.query import _point_in_planar_loop_exact, _face_representative_point, _point_in_brep_solid, _point_in_trimmed_face, _point_on_face_boundary
from ..core.constants import _PMC_ON
from ..core.errors import UnsupportedError, CoreGapError
from ..core.limits import _builder_h
from ..core.linalg import _vec3c

from ..geom.curve import Circle, Ellipse, Line
from ..geom.surface import PlaneSurface, ConeSurface, CylinderSurface, _same_surface
from .periodic import meridian_hits


ALLOW_RIM_CROSSING = False   # S6+ эксперимент: пустить кривую через обод общим путём открытых сегментов


def _wall_witness(face,tol,h,fraction):
    """Interior of a positive-width meridian interval, never a UV centroid.

    The section graph inserted every angular extremum as well as chart
    endpoints. Between consecutive events the ordered intervals persist.
    """
    s = face.surface
    edges = [ce.edge for lp in face.loops for ce in lp.coedges]
    n = len(edges)
    h.stress_amount(1+n*n.bit_length())
    levels = [s.project(e.v_start.point)[1] for e in edges]
    levels.extend(s.project(e.v_end.point)[1] for e in edges)
    levels.sort()
    slabs = sorted(((b-a,a+(b-a)*fraction) for a,b in zip(levels,levels[1:]+[levels[0]+math.tau])
                    if (b-a)*s.radius>2*tol),reverse=True)
    for _,v in slabs:
        h.stress_amount(1+n*n.bit_length())
        p = s.unproject(0.,v)
        heights = [z for z,e in meridian_hits(s,edges,v,h)]
        for a,b in zip(heights[::2],heights[1::2]):
            if b-a>2*tol:
                h.stress_amount(1+n)
                witness = p+s.axis*(a+(b-a)*fraction)
                if _point_in_trimmed_face(witness,face,tol) and not _point_on_face_boundary(face,witness,tol,margin=1.):
                    return witness
    return None


def _interior_point(face, tol, h, fraction=.5):
    """A witness strictly between successive crossings of a regular scan line.

    A centroid can lie in a hole. Use the same analytic crossings as the
    trim predicate. Slab midpoints avoid vertices and circle extrema.
    """
    s = face.surface
    n = sum(len(loop.coedges) for loop in face.loops)
    h.stress_amount(1+n)
    if isinstance(s,CylinderSurface):
        with h.scope():
            h.charge(2048+768*n)
            return _wall_witness(face,tol,h,fraction)
    if not isinstance(s,PlaneSurface) or any(
            ce.edge.curve is not None and not isinstance(ce.edge.curve,(Line,Circle,Ellipse))
            for loop in face.loops for ce in loop.coedges):
        # The general curved-face candidate search also considers vertex pairs.
        h.stress_amount(1+n*n)
        with h.scope():
            h.charge(1024*(1+n*n))
            return _face_representative_point(face)
    with h.scope():
        h.charge(1024*(n+1))
        levels = []
        for loop in face.loops:
            for ce in loop.coedges:
                levels.append(s.project(ce.start_vertex().point)[1])
                curve = ce.edge.curve
                if isinstance(curve,Circle):
                    v = s.project(curve.center)[1]
                    levels.extend((v-curve.radius,v+curve.radius))
                elif isinstance(curve,Ellipse):
                    v = s.project(curve.center)[1]
                    size = math.hypot(curve.semi_u*curve.u_dir.dot(s.v_axis),
                                      curve.semi_v*curve.v_dir.dot(s.v_axis))
                    levels.extend((v-size,v+size))
        h.stress_amount(1+len(levels)*len(levels).bit_length())
        levels.sort()
        slabs = sorted(((b-a,a+(b-a)*fraction) for a,b in zip(levels,levels[1:]) if b-a>2*tol),
                       reverse=True)
        for width,v in slabs:
            h.stress_amount(1+n)
            hits = []
            for loop in face.loops:
                if _point_in_planar_loop_exact((-math.inf,v),loop,s,hits) is None:
                    raise CoreGapError("unsupported planar boundary in classification")
            if len(hits)%2 or not all(map(math.isfinite,hits)):
                raise CoreGapError("ambiguous planar crossings in classification")
            h.stress_amount(1+len(hits)*len(hits).bit_length())
            hits.sort()
            for a,b in zip(hits[::2],hits[1::2]):
                if b-a<=2*tol:
                    continue
                h.stress_amount(1+n)
                p = s.unproject(a+(b-a)*fraction,v)
                if _point_in_trimmed_face(p,face,tol) and not _point_on_face_boundary(face,p,tol,margin=1.):
                    return p
    return None


def _classify_face_vs_body(face, other_body, tol=1e-6, *, h=None):
    return _face_witness(face,other_body,tol,h)[0]


def _face_witness(face,other_body,tol,h):
    """Return the classified point together with its material state."""
    h = _builder_h(h)
    h.stress()
    # A regular interior point of one trim may lie exactly on an isolated
    # tangency or a generator of a different carrier. Only a common sheet
    # licenses a two-sided ON decision. Move the query inside the same
    # open slab when necessary, without changing the model or tolerance.
    for fraction in (.5,1./3,2./3):
        p = _interior_point(face,tol,h,fraction)
        if p is None:
            continue
        for solid in other_body.solids:
            for shell in solid.shells:
                h.stress_amount(1+len(shell.faces)*10)
        state = _point_in_brep_solid(p,other_body,tol)
        if state!=_PMC_ON:
            return state,p
        for mate in other_body.faces():
            h.stress()
            if _same_surface(face.surface,mate.surface,tol) is not None:
                h.stress_amount(1+sum(len(lp.coedges) for lp in mate.loops))
                if _point_in_trimmed_face(p,mate,tol):
                    return state,p
    raise CoreGapError("no strict interior witness between the trimmed boundaries",
                       hint="check unresolved contacts and the local wall thickness")


def _rimmed_side_bounds(face, tol, h):
    """Bound a whole cylindrical or conical band with two full rims and one seam."""
    surface = face.surface
    if not isinstance(surface, (CylinderSurface, ConeSurface)) or len(face.loops) != 1:
        return None
    loop = face.loops[0]
    if not loop.is_outer or len(loop.coedges) != 4:
        return None
    h.stress()
    rims = []
    seams = []
    for index, coedge in enumerate(loop.coedges):
        edge = coedge.edge
        if edge is None:
            return None
        start, end = (edge.v_start, edge.v_end) if coedge.orientation else (edge.v_end, edge.v_start)
        if (coedge.start_vertex() is not start
                or loop.coedges[(index + 1) % 4].start_vertex() is not end):
            return None
        if isinstance(edge.curve, Circle):
            rims.append(edge)
        elif isinstance(edge.curve, Line):
            seams.append(coedge)
        else:
            return None
    if len(rims) != 2 or len(seams) != 2 or rims[0] is rims[1]:
        return None
    seam_a, seam_b = seams
    seam = seam_a.edge
    if (seam_b.edge is not seam or seam_a.orientation == seam_b.orientation
            or seam.v_start is seam.v_end or seam.v_start is None or seam.v_end is None):
        return None

    axis = surface.axis
    axis_sq = axis.dot(axis)
    if not math.isclose(axis_sq, 1.0, rel_tol=0.0, abs_tol=1e-12):
        return None
    pad = max(tol, 1e-4, seam.tol, seam.v_start.tol, seam.v_end.tol,
              *(edge.tol for edge in rims))
    # Keep axial projection and coordinate subtraction conservative at large offsets.
    coordinate_scale = max(abs(value) for point in (
        surface.origin, seam.curve.origin, rims[0].curve.center, rims[1].curve.center)
        for value in point)
    pad += 64 * math.ulp(max(coordinate_scale, abs(seam.t0), abs(seam.t1)))
    if not math.isfinite(pad):
        return None
    if isinstance(surface, CylinderSurface):
        base_radius, slope = surface.radius, 0.0
    else:
        if not math.isfinite(surface.height) or surface.height == 0.0:
            return None
        base_radius = surface.radius1
        slope = (surface.radius2 - base_radius) / surface.height

    axial_bounds = []
    for edge in rims:
        circle = edge.curve
        if (edge.v_start is not edge.v_end
                or edge.v_start not in (seam.v_start, seam.v_end)
                or not abs(abs(edge.t1 - edge.t0) - math.tau) <= 1e-12):
            return None
        delta = circle.center - surface.origin
        height = delta.dot(axis) / axis_sq
        spread = circle.radius * math.hypot(circle.u_dir.dot(axis), circle.v_dir.dot(axis)) / axis_sq
        radius = base_radius + slope * height
        if (not radius > 0.0 or not circle.radius > 0.0 or not spread <= pad
                or not (delta - axis * height).length() <= pad
                or not abs(radius - circle.radius) <= pad):
            return None
        axial_bounds.append((height - spread, height + spread))
    (lo_a, hi_a), (lo_b, hi_b) = axial_bounds
    if rims[0].v_start is rims[1].v_start or max(lo_a, lo_b) - min(hi_a, hi_b) <= pad:
        return None

    # A straight seam has no interior axial extrema. Include its actual trimmed
    # endpoints along with the two circles when bounding the axial interval.
    for t in (seam.t0, seam.t1):
        height = (seam.curve.point(t) - surface.origin).dot(axis) / axis_sq
        if not math.isfinite(height):
            return None
        axial_bounds.append((height, height))
    lo = min(a for a, _ in axial_bounds) - pad
    hi = max(b for _, b in axial_bounds) + pad
    radius_lo, radius_hi = base_radius + slope * lo, base_radius + slope * hi
    if not (radius_lo > 0.0 and radius_hi > 0.0):
        return None

    # Axial extrema of the bounded trim lie on its boundary. Over that interval
    # the side is linear in height at each angle, so its coordinate extrema
    # lie on the two end cross-sections.
    u_dir, v_dir = surface.frame()
    lower, upper = [], []
    for c_lo, c_hi, u, v in zip(surface.origin + axis * lo, surface.origin + axis * hi,
                                u_dir, v_dir):
        radial = math.hypot(u, v)
        d_lo, d_hi = radius_lo * radial, radius_hi * radial
        if not all(math.isfinite(x) for x in (c_lo, c_hi, d_lo, d_hi)):
            return None
        rounding = 64 * math.ulp(max(abs(c_lo), abs(c_hi), d_lo, d_hi,
                                     coordinate_scale, abs(lo), abs(hi),
                                     abs(base_radius), abs(slope * lo), abs(slope * hi)))
        lower.append(min(c_lo - d_lo, c_hi - d_hi) - pad - rounding)
        upper.append(max(c_lo + d_lo, c_hi + d_hi) + pad + rounding)
    return lower, upper


def _check_curve_crosses_rim(body_a, body_b, tol=1e-6, *, h=None, sections=None):
    """ЗАХОД 3 (п.2 + контракт п.5): кривая пересечения, ПЕРЕСЕКАЮЩАЯ ОБОД цилиндра (переходит
    с боковины на крышку), требует разрезки кривой по граням и вершины степени 3 на ободе.
    Машинерия открытых путей это в общем случае не проводит: замер показал, что до z=3.4 всё
    чисто (CSG 0/800), а с z=3.5 идут либо `NotImplementedError` из глубины imprint, либо
    МОЛЧАЛИВОЕ битое тело (free=1). Пока путь не реализован — честный отказ до мутации тел."""
    h = _builder_h(h)
    with h.scope():
        h.charge(4096)  # two face boxes and fixed-size analytic scratch space
        _check_curve_crosses_rim_scoped(body_a, body_b, tol, h, sections)


def _check_curve_crosses_rim_scoped(body_a, body_b, tol, h, sections):
    h.stress()
    for own, other in ((body_a, body_b), (body_b, body_a)):
        cyl_faces = [f for f in own.faces()
                     if f.surface is not None and isinstance(f.surface, CylinderSurface)]
        oth_faces = [f for f in other.faces() if f.surface is not None]
        for cf in cyl_faces:
            surf = cf.surface
            ax = _vec3c(surf.axis)
            al = ax.length()
            if al < 1e-12:
                continue
            ax = ax * (1.0 / al)
            o = _vec3c(surf.origin)
            # осевой диапазон грани = положение ободов
            hs = []
            for lp in cf.loops:
                for ce in lp.coedges:
                    v = ce.start_vertex()
                    if v is not None:
                        hs.append((v.point - o).dot(ax))
            if not hs:
                continue
            lo, hi = min(hs), max(hs)
            bounds = _rimmed_side_bounds(cf, tol, h)
            if bounds is not None:
                h.stress_amount(len(oth_faces))
            for of in oth_faces:
                with h.scope():
                    if bounds is not None:
                        other_bounds = _rimmed_side_bounds(of, tol, h)
                        if other_bounds is not None and any(
                                hi_a < lo_b or hi_b < lo_a
                                for lo_a, hi_a, lo_b, hi_b in zip(*bounds, *other_bounds)):
                            continue
                    curves = sections.get(cf,of) if sections is not None else surf.intersect(of.surface, h=h)
                    for cu in curves or ():
                        sf = getattr(cu, "sample_full", None)
                        if not callable(sf):
                            continue
                        try:
                            pts = [p for p in sf(64) if p is not None]
                        except (UnsupportedError, ArithmeticError, ValueError):
                            continue
                        if not pts:
                            continue
                        # кривая интересна, только если реально лежит на этой грани (хоть частью)
                        if not any(_point_in_trimmed_face(p, cf, max(tol, 1e-5))
                                   or _point_on_face_boundary(cf, p, max(tol, 1e-4)) for p in pts):
                            continue
                        us = [(p - o).dot(ax) for p in pts]
                        umin, umax = min(us), max(us)
                        # зона обода: не только пересечение, но и КАСАНИЕ края (там imprint уже
                        # не строит путь — падает «грань для пути не найдена»). Порог берём от
                        # размера кривой, а не абсолютный: у касания запас должен быть заметным.
                        span = max(umax - umin, 1e-9)
                        # СТРОГОЕ пересечение обода: часть кривой внутри осевого окна грани,
                        # часть — снаружи. Прежнее условие ловило и «кривая просто близко к
                        # ободу», из-за чего отказ получали ЛЕГИТИМНЫЕ операции (конический
                        # инструмент внутри боковины, фаска). Касание края само по себе не
                        # повод для отказа — imprint падает не на нём, а на переходе через обод.
                        rim = max(max(tol, 1e-6) * 10, span * 0.02)
                        crosses_lo = (umin < lo - rim) and (umax > lo + rim)
                        crosses_hi = (umin < hi - rim) and (umax > hi + rim)
                        if (crosses_lo or crosses_hi) and not ALLOW_RIM_CROSSING:
                            raise UnsupportedError(
                                "brep_boolean: the intersection curve touches the cylinder RIM (curve axial range [%.4g..%.4g] with "
                                "rims %.4g/%.4g) — a curve passing from the side to the cap is not supported. Move the body along "
                                "the axis so that the intersection lies entirely on the side, or make the cylinder longer." % (umin, umax, lo, hi))
                    curves = cu = sf = pts = us = None
