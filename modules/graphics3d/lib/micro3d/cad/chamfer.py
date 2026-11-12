# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""cad.chamfer — ФАСКА ОДНИМ МЕХАНИЗМОМ (S4, Fable; МЕТОДОЛОГИЯ_ОПЕРАЦИЙ II.3).

Определение: заменить ребро e гранью между кривыми, смещёнными от e на d вглубь каждой из двух
его граней. Для ПРЯМОГО ребра (концы A, B) — пять шагов в features._line_edge. Для ЗАМКНУТОГО
(кромка вала, отверстия, цековки — окружность между плоскостью P и цилиндром C) — те же шаги без
концов:
  1'. смещения: на C — окружность на высоте z_e ± d (band-imprint: split шва + lmef); на P —
      концентрическая окружность r ± d (ring-imprint), с вершиной на фазе шва C;
  2'. мост P: lmekr между вершиной e и вершиной смещённой окружности → полоска P = петля
      [окружность_P, радиус, e, радиус'] (щель, как шов);
  3'. lkef(e): полоска C [окружность_C, шов, e, шов] + полоска P сливаются в одну грань —
      будущую фаску: [окружность_C, шов, радиус, окружность_P, радиус', шов'];
  4'. lkev(вершина e): кусок шва и радиус сливаются в одно ребро — образующую конуса;
  5'. геометрия: образующая — Line, грань — ConeSurface через обе окружности; ориентация —
      по биссектрисе наружных нормалей P и C.
Стороны смещений — из коэджей (материал слева): наружная кромка вала и кромка отверстия идут
ОДНИМ правилом, «сторона материала» нигде не вычисляется пробой.
"""
from ..core.limits import armed
import math

from ..core.linalg import Vec3
from ..core.errors import UnsupportedError, MalformedError
from ..geom.curve import Circle, Line
from ..geom.surface import PlaneSurface, CylinderSurface, ConeSurface
from ..brep.euler import lmef, lmekr, lkef, lkev, brep_split_edge
from ..brep.align import align_edge_curve, brep_normalize, ensure_edge_sense
from ..brep.query import _face_normal_at
from ..geom.curve import Ellipse, _conic_to_curve
from ..ops.crossings import _curve_edge_crossings, _curve_geom_desc
from ..geom.conic import _plane_cylinder_conic, _plane_quadric_conic
from ..brep.align import _reversed_curve
from ..geom.ssi import _march_branch
from ..geom.curve import IntersectionCurve
from ..ops.imprint import _imprint_closed_curve_as_ring, merge_arcs_to_circle


def _v(p):
    return p if hasattr(p, "x") else Vec3(*p)


def _left_normal(ce, t=None):
    """Левая нормаль обхода коэджа в грани: n_face × d (материал слева)."""
    e = ce.edge
    c = e.curve
    tm = t if t is not None else 0.5 * (float(e.t0) + float(e.t1))
    p = c.point(tm)
    d = _v(c.tangent(tm)) * (1.0 if ce.orientation else -1.0)
    n = _face_normal_at(ce.loop.face, p)
    return n.cross(d), p, n


def _seam_of(face):
    """Шов периодической грани: ребро-прямая, оба коэджа которого в одной петле этой грани."""
    for lp in face.loops:
        seen = {}
        for ce in lp.coedges:
            e = ce.edge
            if type(e.curve).__name__ != "Line":
                continue
            seen[id(e)] = seen.get(id(e), 0) + 1
            if seen[id(e)] == 2:
                return e
    return None


def _coedge_of(face, edge):
    for lp in face.loops:
        for ce in lp.coedges:
            if ce.edge is edge:
                return ce
    return None


@armed(size_of=lambda *a, **k: 16)
def chamfer_closed_edge(brep, e, d):
    """Фаска d на ЗАМКНУТОМ ребре-окружности между плоскостью и цилиндром. Возвращает грань фаски."""
    c = e.curve
    if not isinstance(c, Circle) or e.v_start is not e.v_end:
        raise UnsupportedError("chamfer: expected a closed circular edge",
                               code="CHAMFER_EDGE_UNSUPPORTED")
    if len(e.coedges) != 2:
        raise MalformedError("chamfer: the edge must have exactly two coedges")
    ceA, ceB = e.coedges
    fA, fB = ceA.loop.face, ceB.loop.face
    tA, tB = type(fA.surface).__name__, type(fB.surface).__name__
    if {tA, tB} != {"PlaneSurface", "CylinderSurface"}:
        raise UnsupportedError(
            "chamfer: the edge between %s and %s — only plane+cylinder for now" % (tA, tB),
            code="CHAMFER_EDGE_UNSUPPORTED",
            hint="cone/sphere at the edge — the next cell of the matrix")
    ceP, ceC = (ceA, ceB) if tA == "PlaneSurface" else (ceB, ceA)
    P, C = ceP.loop.face, ceC.loop.face
    cs = C.surface
    axis = _v(cs.axis); axis = axis * (1.0 / axis.length())
    r = float(c.radius)
    center = _v(c.center)
    # ── стороны смещений — из коэджей ──
    LP, pP, nP = _left_normal(ceP)
    radm = pP - center; radm = radm - axis * radm.dot(axis); radm = radm * (1.0 / radm.length())
    sP = 1.0 if LP.dot(radm) > 0 else -1.0           # +1: вглубь P наружу от оси (отверстие)
    # репер — по ВЕРШИНЕ кромки (фаза шва), а не по середине ребра (она напротив шва)
    Ve = e.v_start
    rad = Ve.point - center; rad = rad - axis * rad.dot(axis); rad = rad * (1.0 / rad.length())
    LC, pC, nC = _left_normal(ceC)
    sC = 1.0 if LC.dot(axis) > 0 else -1.0            # +1: вглубь C вдоль оси
    if sP < 0 and d >= r - 1e-9:
        raise UnsupportedError("chamfer: d ≥ the shaft edge radius", code="CHAMFER_TOO_DEEP",
                               hint="make d smaller (< r)")
    r_P = r + sP * d
    z_C = sC * d                                      # смещение вдоль оси от плоскости e
    # ── 1'а: окружность на C — split шва + lmef ──
    seam = _seam_of(C)
    if seam is None:
        raise UnsupportedError("chamfer: the cylindrical face has no seam", code="CHAMFER_EDGE_UNSUPPORTED")
    # точка шва на высоте z_C от плоскости кромки: шов — образующая через вершину e
    p_seam = Ve.point + axis * z_C
    # кусок шва должен содержать p_seam
    a0, a1 = _v(seam.v_start.point), _v(seam.v_end.point)
    tproj = (p_seam - a0).dot(a1 - a0) / max(1e-18, (a1 - a0).dot(a1 - a0))
    if not (1e-9 < tproj < 1.0 - 1e-9):
        raise UnsupportedError("chamfer: d goes beyond the cylindrical face",
                               code="CHAMFER_TOO_DEEP", hint="make d smaller")
    w = brep_split_edge(seam, (p_seam.x, p_seam.y, p_seam.z))
    hes = [ce for lp in C.loops for ce in lp.coedges if ce.start_vertex() is w]
    if len(hes) != 2:
        raise MalformedError("chamfer: expected 2 coedges at the seam vertex in C")
    # lmef(he_a, he_b): в новую грань уходит дуга [he_a..he_b) — та, где e; нам всё равно, кто
    # «новый», полоску найдём по принадлежности e
    _nf, e_C = lmef(hes[0], hes[1])
    u_ref = rad; v_ref = axis.cross(u_ref)
    e_C.curve = Circle(center + axis * z_C, r, axis, u_ref, v_ref)
    e_C.t0 = e_C.t1 = None
    align_edge_curve(e_C)
    for f_ in (C, _nf):
        if f_.surface is None:
            f_.surface = cs
        f_.orientation = C.orientation
    ensure_edge_sense(e_C)                            # флаг замкнутого ребра — по определению, не 50/50
    S_C = ceC.loop.face                               # полоска C — та, где остался коэдж e
    # ── 1'б: окружность на P ──
    seamP = _seam_of(P)
    if seamP is not None:
        # P — ПОЯС СО ШВОМ (кольцо ступени от cap-stepping: [Line, C_r6, Line, C_r10]): путь тот же,
        # что на цилиндре — split шва в точке радиуса r_P + lmef; мост не нужен (шов уже есть).
        a0, a1 = _v(seamP.v_start.point), _v(seamP.v_end.point)
        p_P = center + rad * r_P
        tq = (p_P - a0).dot(a1 - a0) / max(1e-18, (a1 - a0).dot(a1 - a0))
        if not (1e-9 < tq < 1.0 - 1e-9) or ((a0 + (a1 - a0) * tq) - p_P).length() > 1e-6 * max(1.0, r_P):
            raise UnsupportedError("chamfer: d goes beyond the planar face",
                                   code="CHAMFER_TOO_DEEP", hint="make d smaller")
        VP = brep_split_edge(seamP, (p_P.x, p_P.y, p_P.z))
        hes = [ce for lp in P.loops for ce in lp.coedges if ce.start_vertex() is VP]
        if len(hes) != 2:
            raise MalformedError("chamfer: expected 2 coedges at the plane seam vertex")
        nfP, circle_P_edge = lmef(hes[0], hes[1])
        circle_P_edge.curve = Circle(center, r_P, axis, u_ref, v_ref)
        circle_P_edge.t0 = circle_P_edge.t1 = None
        align_edge_curve(circle_P_edge)
        for f_ in (P, nfP):
            if f_.surface is None:
                f_.surface = P.surface
            f_.orientation = P.orientation
        ensure_edge_sense(circle_P_edge)
        S_P = ceP.loop.face                            # полоска P — где остался коэдж e
        bridge = None
    else:
        phase = math.atan2((Ve.point - center).dot(v_ref), (Ve.point - center).dot(u_ref))
        circ_P = Circle(center, r_P, axis, u_ref, v_ref)
        nf_P, arcs = _imprint_closed_curve_as_ring(brep, P, circ_P, split_params=(phase, phase + math.pi))
        if not arcs:
            raise UnsupportedError("chamfer: the offset circle was not sewn into the planar face",
                                   code="CHAMFER_TOO_DEEP", hint="d is too large for the face")
        # ПЕРЕРАСПРЕДЕЛЕНИЕ КОЛЕЦ ПО ВЛОЖЕННОСТИ (S6): кольца внутри окружности_P — диску nf_P
        for lp_ in list(P.loops):
            if lp_.is_outer or not lp_.coedges:
                continue
            if any(ce.edge is e for ce in lp_.coedges) or any(ce.edge in arcs for ce in lp_.coedges):
                continue
            q = lp_.coedges[0].start_vertex().point
            rq = q - center; rq = rq - axis * rq.dot(axis)
            if rq.length() < r_P - 1e-9:
                P.loops.remove(lp_); lp_.face = nf_P; nf_P.loops.append(lp_)
                for ce in lp_.coedges:
                    ce.loop = lp_
        if sP < 0:
            S_P = P
        else:
            ce_e = _coedge_of(P, e)
            if ce_e is None or ce_e.loop.is_outer:
                raise MalformedError("chamfer: at a hole the edge must be a ring of a planar face")
            lp_e = ce_e.loop
            P.loops.remove(lp_e); lp_e.face = nf_P; nf_P.loops.append(lp_e)
            for ce in lp_e.coedges:
                ce.loop = lp_e
            S_P = nf_P
        circle_P_edge = merge_arcs_to_circle(brep, arcs, keep_near=center + rad * r_P)
        VP = circle_P_edge.v_start
        if (VP.point - (center + rad * r_P)).length() > 1e-6 * max(1.0, r_P):
            VP = circle_P_edge.v_end
        # ── 2': мост P — lmekr между петлями e и окружности_P ──
        he_e = _coedge_of(S_P, e)
        he_P = None
        for lp in S_P.loops:
            for ce in lp.coedges:
                if ce.start_vertex() is VP and lp is not he_e.loop:
                    he_P = ce
                    break
            if he_P is not None:
                break
        if he_P is None:
            raise MalformedError("chamfer: coedge of circle_P not found in the other loop")
        outer_first = he_e if he_e.loop.is_outer else he_P
        other = he_P if outer_first is he_e else he_e
        bridge = lmekr(outer_first, other)
        bridge.curve = Line(Ve.point, VP.point - Ve.point)
        bridge.t0, bridge.t1 = 0.0, (VP.point - Ve.point).length()
    # ── 3': lkef(e): полоски сливаются в грань фаски (остаётся S_C) ──
    he_e_C = _coedge_of(S_C, e)
    lkef(he_e_C, brep)
    face = S_C
    # ── 4': lkev(Ve): кусок шва [Ve→w] и мост → одна образующая ──
    # у Ve ровно два ребра-прямые: кусок шва C (Ve→w) и мост/кусок шва P (Ve→VP); убиваем то,
    # что идёт к w, второе становится образующей (w→VP)
    lines_at_Ve = [ce for lp in face.loops for ce in lp.coedges
                   if (ce.edge.v_start is Ve or ce.edge.v_end is Ve) and type(ce.edge.curve).__name__ == "Line"]
    seam_piece = None
    for ce in lines_at_Ve:
        other_v = ce.edge.v_end if ce.edge.v_start is Ve else ce.edge.v_start
        if other_v is w:
            seam_piece = ce
            break
    if seam_piece is None:
        raise MalformedError("chamfer: seam piece at the edge vertex not found")
    gen = None
    for ce in lines_at_Ve:
        if ce.edge is not seam_piece.edge:
            gen = ce.edge
            break
    he_kill = seam_piece if seam_piece.start_vertex() is Ve else seam_piece.mate
    lkev(he_kill, brep)                                # Ve → w; образующая становится (w → VP)
    if gen is not None:
        gen.curve = Line(w.point, VP.point - w.point)
        gen.t0, gen.t1 = 0.0, (VP.point - w.point).length()
    # ── 5': геометрия и ориентация ──
    z_lo, z_hi = sorted([0.0, z_C])
    r_at = {0.0: r_P, z_C: r}
    face.surface = ConeSurface(origin=center + axis * z_lo, axis=axis,
                               radius1=r_at[z_lo], radius2=r_at[z_hi], height=(z_hi - z_lo))
    # биссектриса — в точке образующей pm: радиальную нормаль C переносим по азимуту
    # (в середине ребра e она смотрит с другой стороны оси)
    pm = (w.point + VP.point) * 0.5
    rad_pm = pm - center; rad_pm = rad_pm - axis * rad_pm.dot(axis); rad_pm = rad_pm * (1.0 / rad_pm.length())
    nC_pm = rad_pm * (1.0 if nC.dot(radm) > 0 else -1.0)
    bis = nP + nC_pm
    face.orientation = True
    n_now = _face_normal_at(face, pm)
    if n_now is not None and n_now.dot(bis) < 0:
        face.orientation = False
    brep_normalize(brep)
    return face


# ═══════════════════════════════════════════════════════════════════════════════════════════
# ОТКРЫТОЕ РЕБРО — прямая ИЛИ дуга — одним механизмом (S6+, Fable)
# ═══════════════════════════════════════════════════════════════════════════════════════════


def _unit(v):
    L = v.length()
    return v * (1.0 / L) if L > 1e-15 else v


def _left_at(ce, t):
    """Левая нормаль обхода коэджа в параметре t (материал слева — I9)."""
    e = ce.edge; c = e.curve
    p = c.point(t)
    d = _v(c.tangent(t)) * (1.0 if ce.orientation else -1.0)
    n = _face_normal_at(ce.loop.face, p)
    return _unit(n.cross(d)), p, n


def _offset_curve(e, ce, d):
    """Кривая в грани коэджа ce, параллельная e на глубине d вглубь грани. Возвращает
    (curve, kind) — kind ∈ {'line','circle'}; None — не поддержано."""
    f = ce.loop.face; s = f.surface
    c = e.curve
    tm = 0.5 * (float(e.t0) + float(e.t1))
    u, pm, n = _left_at(ce, tm)
    if isinstance(c, Line):
        de = _unit(_v(c.direction))
        if type(s).__name__ == "PlaneSurface":
            return Line(pm + u * d, de), "line"
        if type(s).__name__ == "CylinderSurface":
            # образующая: смещённая образующая — поворот вокруг оси на угол ±d/r
            ax = _unit(_v(s.axis)); o = _v(s.origin); r = float(s.radius)
            rad = pm - o - ax * (pm - o).dot(ax)
            ang = d / r * (1.0 if u.dot(ax.cross(_unit(rad))) > 0 else -1.0)
            rp = rad * math.cos(ang) + ax.cross(rad) * math.sin(ang)
            return Line(o + ax * (pm - o).dot(ax) + rp, de), "line"
        return None, None
    if isinstance(c, Circle):
        cen = _v(c.center); ax = _unit(_v(c.axis)); r = float(c.radius)
        if type(s).__name__ == "PlaneSurface":
            radm = _unit(pm - cen)
            sgn = 1.0 if u.dot(radm) > 0 else -1.0
            if sgn < 0 and d >= r - 1e-9:
                raise UnsupportedError("chamfer: d ≥ the arc radius", code="CHAMFER_TOO_DEEP")
            return Circle(cen, r + sgn * d, c.axis, c.u_dir, c.v_dir), "circle"
        if type(s).__name__ == "CylinderSurface":
            sgn = 1.0 if u.dot(ax) > 0 else -1.0
            return Circle(cen + ax * (sgn * d), r, c.axis, c.u_dir, c.v_dir), "circle"
        return None, None
    return None, None


def _nearest_crossing(curve, ed, near, avoid):
    """Крест кривой с ребром ed: точка в окне ed, ближайшая к `near`, не совпадающая с `avoid`."""
    kind, geo = _curve_geom_desc(curve)
    if kind is None:
        return None
    best = None
    for (t, p) in _curve_edge_crossings(kind, geo, ed, 1e-7):
        if (p - avoid).length() < 1e-6 * max(1.0, avoid.length()):
            continue
        dist = (p - near).length()
        if best is None or dist < best[0]:
            best = (dist, p)
    return best[1] if best else None


def _neighbor(v, f, кроме):
    for lp in f.loops:
        for ce in lp.coedges:
            ed = ce.edge
            if ed is None or ed is кроме:
                continue
            if ed.v_start is v or ed.v_end is v:
                return ed
    return None


def _coedge_at(f, v):
    for lp in f.loops:
        for ce in lp.coedges:
            if ce.start_vertex() is v:
                return ce
    return None


def _set_window_near(edge, curve, near):
    """Назначить кривую ребру и выбрать ту из двух дуг (для коник), чья середина ближе к near."""
    edge.curve = curve; edge.t0 = edge.t1 = None
    align_edge_curve(edge)
    if isinstance(curve, (Circle, Ellipse)):
        mid = curve.point(0.5 * (float(edge.t0) + float(edge.t1)))
        rc = _reversed_curve(curve)
        if rc is not None:
            probe = edge.curve; t0, t1 = edge.t0, edge.t1
            edge.curve = rc; edge.t0 = edge.t1 = None
            try:
                align_edge_curve(edge)
                mid2 = rc.point(0.5 * (float(edge.t0) + float(edge.t1)))
                if (mid2 - near).length() >= (mid - near).length():
                    edge.curve = probe; edge.t0, edge.t1 = t0, t1
            except ValueError:
                edge.curve = probe; edge.t0, edge.t1 = t0, t1


def _strip_without_rings(f_old, f_new, e):
    strip = None
    for f_ in (f_old, f_new):
        if any(ce.edge is e for lp in f_.loops for ce in lp.coedges):
            strip = f_
            break
    other = f_new if strip is f_old else f_old
    for lp in list(strip.loops):
        if not lp.is_outer:
            strip.loops.remove(lp); lp.face = other; other.loops.append(lp)
            for ce in lp.coedges:
                ce.loop = lp
    return strip, other


@armed(size_of=lambda *a, **k: 16)
def chamfer_open_edge(brep, e, d):
    """Фаска d на ОТКРЫТОМ ребре (прямая или дуга) между двумя гранями — пять шагов
    (МЕТОДОЛОГИЯ II.3): split×4 соседей по кресту со СМЕЩЁННОЙ КРИВОЙ → lmef×2 → lkef → lkev×2 →
    геометрия (плоскость для прямой, конус для дуги; торцевые рёбра = поверхность фаски ∩ третья
    грань). Возвращает грань фаски."""
    if e.v_start is e.v_end:
        raise UnsupportedError("chamfer_open_edge: the edge is closed", code="CHAMFER_EDGE_UNSUPPORTED")
    if len(e.coedges) != 2:
        raise UnsupportedError("chamfer: the edge has %d coedges instead of two" % len(e.coedges),
                               code="CHAMFER_EDGE_UNSUPPORTED")
    c = e.curve
    if not isinstance(c, (Line, Circle)):
        raise UnsupportedError("chamfer: edge of type %s is not supported" % type(c).__name__,
                               code="CHAMFER_EDGE_UNSUPPORTED", hint="a line or a circular arc")
    ce1, ce2 = e.coedges
    f1, f2 = ce1.loop.face, ce2.loop.face
    A, B = e.v_start, e.v_end
    # ── 0. смещённые кривые и точки — ДО мутаций ──
    C1, k1 = _offset_curve(e, ce1, d)
    C2, k2 = _offset_curve(e, ce2, d)
    if C1 is None or C2 is None:
        raise UnsupportedError(
            'chamfer: pair "%s + %s" for edge %s is not supported' % (type(f1.surface).__name__,
            type(f2.surface).__name__, type(c).__name__), code="CHAMFER_EDGE_UNSUPPORTED",
            hint="plane/cylinder at a line and an arc; cone/sphere — the next cell")
    nb = {}
    for tag, (f, Cf, v) in {"A1": (f1, C1, A), "B1": (f1, C1, B), "A2": (f2, C2, A), "B2": (f2, C2, B)}.items():
        ed = _neighbor(v, f, e)
        if ed is None:
            raise UnsupportedError("chamfer: no neighbor at the vertex", code="CHAMFER_EDGE_UNSUPPORTED")
        p = _nearest_crossing(Cf, ed, v.point, v.point)
        if p is None:
            raise UnsupportedError(
                "chamfer: the chamfer line does not cross the neighbor edge at vertex %s — a concave face corner "
                "(the chamfer would need to extend past the vertex)" % (tuple(round(x, 2) for x in
                (v.point.x, v.point.y, v.point.z)),), code="CHAMFER_REFLEX_CORNER",
                hint="make d smaller or pick another edge")
        nb[tag] = (ed, p)
    # ── 1. split ×4 ──
    V = {}
    for tag in ("A1", "B1", "A2", "B2"):
        ed, p = nb[tag]
        # ЦЕПОЧКА ФАСОК (S6+): крест попал в существующую вершину соседа (торец соседней фаски
        # с тем же d) — переиспользуем её, не расщепляем
        tol_v = 1e-6 * max(1.0, p.length())
        if (ed.v_start.point - p).length() < tol_v:
            V[tag] = ed.v_start
        elif (ed.v_end.point - p).length() < tol_v:
            V[tag] = ed.v_end
        else:
            V[tag] = brep_split_edge(ed, (p.x, p.y, p.z))
    def edge_between(v1, v2):
        for ed in brep.all_edges():
            if {ed.v_start, ed.v_end} == {v1, v2}:
                return ed
        return None
    e_AA1 = edge_between(A, V["A1"]); e_BB1 = edge_between(B, V["B1"])
    # ── 2–3. lmef в f1 и f2 со смещёнными кривыми ──
    nf1, eC1 = lmef(_coedge_at(f1, V["A1"]), _coedge_at(f1, V["B1"]))
    s1, r1 = _strip_without_rings(f1, nf1, e)
    for f_ in (f1, nf1):
        if f_.surface is None:
            f_.surface = f1.surface if f_ is nf1 else f_.surface
        f_.orientation = f1.orientation
    nf2, eC2 = lmef(_coedge_at(f2, V["A2"]), _coedge_at(f2, V["B2"]))
    s2, r2 = _strip_without_rings(f2, nf2, e)
    for f_ in (f2, nf2):
        if f_.surface is None:
            f_.surface = f2.surface
        f_.orientation = f2.orientation
    tm = 0.5 * (float(e.t0) + float(e.t1)); pm = c.point(tm)
    _set_window_near(eC1, C1, pm); _set_window_near(eC2, C2, pm)
    # ── 4. lkef(e) ──
    face = lkef(_coedge_of(s1, e), brep)
    # ── 5. lkev ×2: A → A1, B → B1 ──
    for ed, dead in ((e_AA1, A), (e_BB1, B)):
        if ed is None or not ed.coedges:
            continue
        ce = ed.coedges[0]
        he = ce if ce.start_vertex() is dead else ce.mate
        lkev(he, brep)
    # ── 6. геометрия ──
    if isinstance(c, Line):
        # плоскость фаски: наружная нормаль = биссектриса наружных нормалей f1/f2 (= −(u1+u2))
        p1 = _v(C1.point(0.0))
        nA0 = _face_normal_at(f1, pm) if f1.surface is not None else None
        nB0 = _face_normal_at(f2, pm) if f2.surface is not None else None
        bis0 = _unit(nA0 + nB0) if (nA0 is not None and nB0 is not None) else None
        if bis0 is None or bis0.length() < 1e-9:
            de = _unit(_v(c.direction)); p2 = _v(C2.point(0.0)); bis0 = _unit((p2 - p1).cross(de))
        face.surface = PlaneSurface(origin=p1, normal=bis0)
        face.orientation = True
    else:
        ax = _unit(_v(c.axis)); cen = _v(c.center)
        h1 = (_v(C1.center) - cen).dot(ax); h2 = (_v(C2.center) - cen).dot(ax)
        (hl, rl), (hh, rh) = sorted([(h1, float(C1.radius)), (h2, float(C2.radius))])
        if abs(hh - hl) < 1e-9:
            face.surface = PlaneSurface(origin=cen + ax * hl, normal=ax)
        else:
            face.surface = ConeSurface(origin=cen + ax * hl, axis=ax, radius1=rl, radius2=rh, height=hh - hl)
    # ориентация КОНУСА фаски — по биссектрисе наружных нормалей f1/f2, в точке на конусе
    if isinstance(c, Circle):
        nA = _face_normal_at(f1, pm) if f1.surface is not None else None
        nB = _face_normal_at(f2, pm) if f2.surface is not None else None
        if nA is not None and nB is not None:
            bis = nA + nB
            pc1 = eC1.curve.point(0.5 * (float(eC1.t0) + float(eC1.t1)))
            pc2 = eC2.curve.point(0.5 * (float(eC2.t0) + float(eC2.t1)))
            pf = (pc1 + pc2) * 0.5
            face.orientation = True
            nn = _face_normal_at(face, pf)
            if nn is not None and nn.dot(bis) < 0:
                face.orientation = False
    # торцевые рёбра фаски: поверхность фаски ∩ третья грань
    for lp in face.loops:
        for ce in lp.coedges:
            ed = ce.edge
            if ed is eC1 or ed is eC2:
                continue
            a = _v(ed.v_start.point); b = _v(ed.v_end.point)
            third = None
            for c2 in ed.coedges:
                if c2.loop is not None and c2.loop.face is not face:
                    third = c2.loop.face
            s3 = third.surface if third is not None else None
            crv = None
            try:
                if type(face.surface).__name__ == "PlaneSurface":
                    if type(s3).__name__ == "CylinderSurface":
                        crv = _conic_to_curve(_plane_cylinder_conic(face.surface, s3))
                    elif type(s3).__name__ in ("ConeSurface", "SphereSurface"):
                        crv = _conic_to_curve(_plane_quadric_conic(face.surface, s3))
                elif type(face.surface).__name__ == "ConeSurface" and type(s3).__name__ == "PlaneSurface":
                    # сечение конуса плоскостью через торцевой отрезок a–b — ПРЯМАЯ (образующая),
                    # если плоскость радиальная (содержит ось) ИЛИ касательна конусу вдоль неё
                    # (фаска соседа в касательной цепочке); иначе — гипербола, кривой нет
                    ax = _unit(_v(face.surface.axis)); o = _v(face.surface.origin)
                    n3 = _unit(_v(s3.normal))
                    radial = abs(n3.dot(ax)) < 1e-6 and abs((o - _v(s3.origin)).dot(n3)) < 1e-6 * max(1.0, o.length())
                    nc = _face_normal_at(face, (a + b) * 0.5)
                    tangent = nc is not None and _unit(nc).cross(n3).length() < 1e-3
                    if radial or tangent:
                        crv = None                     # прямая — назначится ниже
                    else:
                        # гипербола/парабола: аналитической кривой нет → маршированная кривая
                        # плоскость × конус (тот же путь, что у булеана: _plane_quadric_conic
                        # даёт маршинг для незамкнутых коник)
                        # маршинг ОДНОЙ ветви от торцевой точки a до b (плоскость × конус), в
                        # коробке вокруг отрезка — без глобального перебора ветвей
                        crv = None
                        try:
                            half = (b - a).length() * 1.5 + 1e-3
                            cbox = ((a.x + b.x) * 0.5, (a.y + b.y) * 0.5, (a.z + b.z) * 0.5, half)
                            pts = _march_branch(s3, face.surface, a, step=max(1e-3, (b - a).length() / 40.0), box=cbox)
                            if pts and len(pts) >= 3:
                                # оставить кусок от a до ближайшей к b точки
                                k_b = min(range(len(pts)), key=lambda i: (_v(pts[i]) - b).length())
                                seg_pts = [_v(q) for q in pts[:k_b + 1]]
                                if (seg_pts[-1] - b).length() > 1e-6 * max(1.0, b.length()):
                                    seg_pts.append(b)
                                seg_pts[0] = a
                                crv = IntersectionCurve(s3, face.surface, polyline=seg_pts, closed=False)
                        except Exception:
                            crv = None
                        if crv is None or not hasattr(crv, "param_of_point"):
                            raise UnsupportedError(
                                "arc chamfer: the cone section by the end plane was not built",
                                code="CHAMFER_EDGE_UNSUPPORTED", hint="another edge or a smaller d")
            except UnsupportedError:
                raise
            except Exception:
                crv = None
            if crv is not None and hasattr(crv, "param_of_point") and type(crv).__name__ != "Line":
                ok_ = (crv.point(crv.param_of_point(a)) - a).length() < 1e-6 * max(1.0, a.length()) and \
                      (crv.point(crv.param_of_point(b)) - b).length() < 1e-6 * max(1.0, b.length())
                if ok_:
                    _set_window_near(ed, crv, (a + b) * 0.5)
                    continue
            ed.curve = Line(a, b - a); ed.t0, ed.t1 = 0.0, (b - a).length()
    # остатки полосок без поверхности — плоскость исходной грани уже унаследована выше
    brep_normalize(brep)
    return face
