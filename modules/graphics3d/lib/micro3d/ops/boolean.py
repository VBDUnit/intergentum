# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ops.boolean — модуль пакета micro3d (см. ARCHITECTURE.md)."""
import math

from ..core.limits import _builder_h
from ..brep.align import brep_normalize
from ..brep.validate import require_brep
from ..brep.primitives import make_cylinder_brep
from ..brep.topology import brep_clone, brep_translate
from ..core.constants import _PMC_IN, _PMC_OUT
from ..geom.conic import _CONIC_EMPTY
from ..geom.curve import Circle, Ellipse, CylinderSection, Line, _conic_to_curve
from .classify import _classify_face_vs_body
from .sections import Sections, interval_charts
from .assembly import components, boundary_sense, reverse_face, select, _material
from .section_graph import Section, partition, _generator_overlap, tangent_limits, material_cuts
from .quadric_assembly import strict_relation
from .solid_domain import SolidPlan
from ..core.errors import CoreGapError, MalformedError, UnsupportedError


def _brep_face_intersections(faces_a, faces_b, *, h=None):
    """Bounded-chart candidates. Trimming decides which intervals are material."""
    return _pairs_for_boolean(faces_a, faces_b, h=h)


def brep_cut_cylinder_hole(box_brep, axis_z_radius, z_top, z_bot, hole_z_top, hole_z_bot, *, h=None):
    """Through drill along Z using the same transaction as any other cut."""
    h = _builder_h(h)
    h.stress()
    if not (z_bot <= hole_z_bot < hole_z_top <= z_top and axis_z_radius > 0):
        raise MalformedError("positive drill radius and ordered limits covering the hole required")
    with h.transaction():
        tool = make_cylinder_brep(axis_z_radius, z_top-z_bot, h=h)
        brep_translate(tool, (0, 0, z_bot))
        result = brep_boolean(box_brep, tool, "difference", h=h)
        h._retain((), tool._storage)
        return result


def _fear_boolean(h, faces_a, faces_b):
    """Reserve the full face-pair work before material or section search."""
    h.stress()
    fa = len(faces_a)
    fb = len(faces_b)
    h.stress_amount(fa * fb * 2.5)


def brep_boolean(body_a, body_b, op="difference", tol=1e-6, h=None, *, with_effect=False, face_sources=None):
    """Commit a valid result to body_a. Inputs survive failure with their identities.

    With with_effect=True return (body_a, changed). An identity is a valid set
    operation. Commands which require a change can reject it without mutation.
    Optional empty face_sources receives result face -> (operand, original
    face id). Operand 0 is the target, 1 the tool. An ambiguous source
    has a missing id. No failed partition can be retried by a different solver.
    """
    h = _builder_h(h)
    h.stress()
    if op not in ("union","difference","intersection") or not math.isfinite(tol) or tol<=0:
        raise MalformedError("invalid Boolean operation or tolerance")
    if face_sources is not None and (type(face_sources) is not dict or face_sources):
        raise MalformedError("face_sources must be an empty dictionary")
    with h.scope():
        copies = {}
        a = brep_clone(body_a,h,face_map=copies)
        tools = {} if face_sources is not None else None
        b = brep_clone(body_b,h,face_map=tools)
        origins = None
        if tools is not None:
            count = len(copies)+len(tools)
            h.stress_amount(1+count)
            h.charge(384*(count+1))
            origins = {f:(side,k) for side,group in enumerate((copies,tools)) for k,f in group.items()}
        separate = []
        result,changed = _brep_boolean_core(a,b,op,tol,h,originals=(body_a,body_b),
                                            origins=origins,separate=separate)
        for face in result.faces():
            h.stress()
            for loop in face.loops:
                h.stress_amount(1+len(loop.coedges)/16)
                if any(ce.edge is None or len(ce.edge.coedges)!=2 for ce in loop.coedges):
                    raise CoreGapError("Boolean result has open or non-manifold edges")
        if changed and result.regions is None:
            components(result,tol,h,separate=separate)
        require_brep(result,h,"Boolean "+op)
        if changed:
            changes, history = _prepare_publication(body_a, result, copies, h, origins)
            storage = result._boundary_storage()
        elif face_sources is not None:
            h.stress_amount(1+len(copies))
            face_sources.update((face,(0,id(face))) for face in body_a.faces())
    if changed:
        with h.transaction():
            _publish(body_a, result, changes, history, h, storage, face_sources)
    return (body_a,changed) if with_effect else body_a


def _prepare_publication(target, result, copies, h, origins):
    # CAD tags and feature selectors refer to surviving faces by identity.
    # Prepare links on the detached copy, including all potentially failing work.
    h.stress_amount(1+len(copies))
    h.charge(384*len(copies))
    original = {copies[id(face)]:face for face in target.faces()}
    changes = []
    history = {}
    for solid in result.solids:
        for shell in solid.shells:
            for i,face in enumerate(shell.faces):
                h.stress()
                old = original.get(face)
                if origins is not None:
                    h.charge(128)
                    history[old if old is not None else face] = origins[face]
                if old is not None:
                    shell.faces[i] = old
                    for loop in face.loops:
                        loop.face = old
                    changes.append((old,face))
    h.stress_amount(1+len(changes))
    return changes, history


def _publish(target, result, changes, history, h, storage, face_sources):
    # This is the last fallible reservation. No charge or stress between
    # exposing a face identity and committing the whole boundary.
    h._retain(storage, target._storage)
    if face_sources is not None:
        face_sources.update(history)
    for old,new in changes:
        old.surface,old.loops,old.shell,old.orientation = new.surface,new.loops,new.shell,new.orientation
    target.solids, target._next_id, target.regions = result.solids, result._next_id, result.regions
    target._construction = None
    target._storage = storage


def _interval_plan(pairs, tol, h, *, overlay=False, limits=(), sectors=None):
    """Clip simple straight tracks early. The incidence test is identical."""
    h.stress_amount(1+len(pairs))
    h.charge(512*len(pairs))
    tracks = []
    periodic = overlay
    for fa, fb, curve in pairs:
        h.stress()
        if isinstance(curve, Line):
            lo,hi = -math.inf,math.inf
        elif isinstance(curve, (CylinderSection, Circle, Ellipse)):
            lo,hi = 0., math.tau
            periodic = True
        else:
            raise CoreGapError("no certified parameter interval for section branch")
        for face in (fa,fb):
            periodic |= face.surface.section_chart != "affine"
            if not periodic:
                for loop in face.loops:
                    h.stress_amount(1+len(loop.coedges)/8)
                    if any(not isinstance(ce.edge.curve, (Line,Circle,type(None))) for ce in loop.coedges):
                        periodic = True
                        break
        tracks.append(Section(curve, lo, hi, (fa,fb)))
    tracks.extend(limits)
    graph = partition(tracks, tol, h, periodic=periodic, sectors=sectors)
    for span in graph.intervals:
        h.stress()
        if span.source is not None:
            continue
        if len(span.uses)!=4 or len({(u.face,u.forward) for u in span.uses})!=4:
            raise CoreGapError("missing or repeated use of a common interval")
    return graph


def _periodic_plan(pairs, tol, h):
    return _interval_plan(pairs, tol, h, overlay=True)


def _prepare_boolean(a, b, tol, h, op=None):
    """Choose a representation before any cut. Reading the plan never edits a face."""
    h.stress()
    fa, fb = a.faces(), b.faces()
    _fear_boolean(h, fa, fb)
    if not fa or not fb or any(f.surface is None for group in (fa, fb) for f in group):
        raise MalformedError("Boolean operands require closed solids with surface geometry")
    charts = None
    if a.regions is None and b.regions is None:
        charts = interval_charts(fa, fb, tol, h)
    if charts is None:
        return SolidPlan(h, a, b, tol), None
    sections = Sections(fa, fb, tol, h, charts)
    pairs = _pairs_for_boolean(fa, fb, tol, h=h, sections=sections)
    limits = list(tangent_limits(sections,h))
    sectors = {}
    if op is not None:
        for f,g in sections.tangent:
            h.stress()
            line = _conic_to_curve(sections.get(f,g)[0])
            for span,states in material_cuts(f,g,line,tol,h,lambda x,y: _material(op,x,y)):
                limits.append(span)
                sectors[id(line)] = states
    return _interval_plan(pairs, tol, h, overlay=sections.overlay,
                          limits=limits,sectors=sectors), sections


def _brep_boolean_core(body_a, body_b, op, tol, h, *, originals, origins, separate):
    """Classify and select only after both working boundaries are partitioned."""
    boundary, sections = _prepare_boolean(body_a, body_b, tol, h, op)
    if isinstance(boundary, SolidPlan):
        result = boundary.select(h, op, origins)
        return (body_a, False) if result is None else (result, True)
    if not (boundary.cuts or boundary.overlays or sections.overlay):
        return _no_crossing_result(body_a, body_b, op, tol, h)
    boundary.install(h)
    if origins is not None:
        for source,regions in boundary.regions.items():
            h.stress_amount(1+len(regions))
            h.charge(128*len(regions))
            for region in regions:
                origins[region.face] = origins[source]
    if not select(boundary,body_a,body_b,originals,op,tol,h):
        return body_a,False
    boundary.join(body_a,tol,h,separate=separate)
    if sections.tangent or boundary.ridges:
        contacts = ((f,g,_conic_to_curve(sections.get(f,g)[0])) for f,g in sections.tangent)
        boundary.require_separation(body_a,contacts,separate,tol,h)
    try:
        brep_normalize(body_a, h=h)
    except h.interruption_errors:
        raise
    except ValueError as ex:
        raise UnsupportedError("Boolean %s: output normalization failed: %s" % (op, ex),
                               code="BOOLEAN_NORMALIZATION",
                               hint="check the intersection curves and coincident boundaries") from ex
    return body_a, True



def _shell_inside(shell, other, tol, h):
    """Оболочка внутри другого тела? Границы не пересекаются — решает одна грань; грань «на» (касание
    без пересечения) — следующая; все «на» — честный отказ (касание вне v0)."""
    for f in shell.faces:
        if f.surface is None:
            continue
        c = _classify_face_vs_body(f, other, tol, h=h)
        if c == _PMC_IN:
            return True
        if c == _PMC_OUT:
            return False
    raise CoreGapError("cannot establish a strict relation between touching shells")


def _shells(body):
    return [sh for sol in body.solids for sh in sol.shells]


def _relation_of(body_a, body_b, tol, h):
    sa = [(sh, _shell_inside(sh, body_b, tol, h)) for sh in _shells(body_a)]
    sb = [(sh, _shell_inside(sh, body_a, tol, h)) for sh in _shells(body_b)]
    return sa, sb


def _no_crossing_result(body_a, body_b, op, tol, h):
    """Each closed boundary separates material from air, even in a compound."""
    sa, sb = _relation_of(body_a, body_b, tol, h)
    keep = []
    for first,shells in ((True,sa),(False,sb)):
        for shell,inside in shells:
            h.stress()
            sense = boundary_sense(op,first,inside)
            if sense < 0:
                for face in shell.faces:
                    h.stress_amount(1+sum(len(lp.coedges) for lp in face.loops))
                    reverse_face(face)
            if sense:
                keep.append(shell)
    if not keep:
        raise UnsupportedError("Boolean %s: the result contains no material" % op,
                               code="BOOLEAN_EMPTY", hint="check overlap and operand order")
    # A subset relation is a proof of identity. Equal volumes or equal vertex
    # counts alone would also accept a cut in the wrong place.
    if len(keep) == len(sa) and all(sh is orig for sh, (orig, _) in zip(keep, sa)):
        return body_a, False
    sol = body_a.solids[0]
    for sh in keep:
        sh.solid = sol
    sol.shells = keep
    body_a.solids = [sol]
    return body_a, True


def brep_relation(body_a, body_b, tol=1e-6, h=None):
    """Compare boundaries on private copies.

    A shared trim interval or overlapping patch, including contact along
    a generator, counts as crossing for strict containment queries.
    Coincident infinite carriers on their own imply no such contact.
    """
    h = _builder_h(h)
    with h.scope():
        a = brep_clone(body_a, h)
        b = brep_clone(body_b, h)
        plan, sections = _prepare_boolean(a, b, tol, h)
        if isinstance(plan, SolidPlan):
            return strict_relation(h, plan.graph)
        crossing = bool(plan.cuts or plan.overlays)
        if not crossing:
            for f,g in sections.tangent:
                with h.scope():
                    line = _conic_to_curve(sections.get(f,g)[0])
                    if _generator_overlap(line,f,g,tol,h):
                        crossing = True
                        break
        if crossing:
            return {"crossing": True, "a_in_b": False, "b_in_a": False, "shells_a_in_b": 0, "shells_b_in_a": 0}
        sa, sb = _relation_of(a, b, tol, h)
        na = sum(1 for _, ins in sa if ins)
        nb = sum(1 for _, ins in sb if ins)
        return {"crossing": False, "a_in_b": bool(sa) and na == len(sa) and not nb,
                "b_in_a": bool(sb) and nb == len(sb) and not na,
                "shells_a_in_b": na, "shells_b_in_a": nb}

def _pairs_for_boolean(faces_a, faces_b, tol=1e-6, *, h=None, sections=None):
    """Translate certified branches without excluding narrow trims by sampling."""
    h = _builder_h(h)
    h.stress()
    if sections is None:
        _fear_boolean(h, faces_a, faces_b)
        sections = Sections(faces_a,faces_b,tol,h)
    out = []
    for (fa,fb),conics in sections.answers.items():
        h.stress_amount(1+len(conics))
        h.charge(512*len(conics))
        if (fa,fb) in sections.tangent:
            continue
        for cn in conics:
            if cn.kind == _CONIC_EMPTY:
                continue
            if isinstance(cn,CylinderSection):
                out.append((fa,fb,cn))
            elif cn.lines is not None:
                raise CoreGapError("a polyline cannot certify a Boolean section")
            else:
                c = _conic_to_curve(cn)
                if c is not None:
                    out.append((fa, fb, c))
    return out
