# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""brep.align — ГЕОМЕТРИЯ РЁБЕР СОГЛАСОВАНА С ТОПОЛОГИЕЙ (S1, Fable).

КОНТРАКТ I8: у каждого ребра с кривой  curve.point(t0) == v_start.point,  curve.point(t1) == v_end.point,
t0 < t1;  у ЗАМКНУТОГО ребра (v_start is v_end)  point(t0) == v_start.point,  t1 == t0 + период.
СЛЕДСТВИЕ: коэдж с orientation=True обходит ребро ПО РОСТУ параметра, False — против. Направление
обхода читается из данных; ни один потребитель больше не угадывает его (солвер дрейфа, эвристика
площади, проба точки, «какая вершина ближе к point(t0)» — всё это снесено или стало проверкой).

КОНТРАКТ I9: петля обходит грань так, что материал слева относительно нормали грани: знак
uv-площади внешней петли совпадает с ориентацией uv-репера поверхности, у внутренних — обратный.

`brep_align_geometry(brep)` — единственная точка нормализации: зовётся на выходе каждой операции.
`check_I8/check_I9` — проверки для validate. Нарушение I8 после нормализации = кривая не проходит
через вершины = MalformedError операции, не тела.
"""
from ..core.limits import armed
import math

from ..core.linalg import Vec3, _vec3c
from ..geom.curve import Line, Circle, Ellipse, IntersectionCurve, _at_parameter
from .analytic import _plane_loop_area, _closed_in_chart, _wall_integral, AnalyticBoundaryError
from ..geom.surface import PlaneSurface, CylinderSurface
from .query import _face_normal_at, _point_in_trimmed_face, _surface_v_period
from ..core.errors import GeometryCoreError


def _period(c):
    n = type(c).__name__
    if n in ("Circle", "Ellipse", "CylinderSection"):
        return 2.0 * math.pi
    if n == "IntersectionCurve":
        return 1.0 if c._closed else None
    return None


def _reversed_curve(c):
    """Та же кривая с обратным направлением параметра."""
    n = type(c).__name__
    if n == "Circle":
        r = Circle(c.center, c.radius, _vec3c(c.axis) * -1.0, c.u_dir, _vec3c(c.v_dir) * -1.0)
        return r
    if n == "Ellipse":
        r = Ellipse.__new__(Ellipse)
        for s in Ellipse.__slots__:
            setattr(r, s, getattr(c, s))
        r.v_dir = _vec3c(c.v_dir) * -1.0
        if hasattr(r, "axis") and r.axis is not None:
            r.axis = _vec3c(r.axis) * -1.0
        return r
    if n == "IntersectionCurve":
        pl = list(reversed(c.polyline()))
        r = IntersectionCurve(c.surfA, c.surfB, polyline=pl, closed=c._closed, tol=c.tol)
        return r
    return None


def _lift(t, base, per):
    """Поднять параметр t в (base, base+per]."""
    while t <= base + 1e-12:
        t += per
    while t > base + per + 1e-12:
        t -= per
    return t


def align_edge_curve(edge, tol=1e-6):
    """Нормализовать (curve, t0, t1) ребра под I8. Возвращает True, если что-то менялось.
    Бросает ValueError, если кривая не проходит через вершины (тогда это баг операции)."""
    c = edge.curve
    if c is None or edge.v_start is None or edge.v_end is None:
        return False
    vs, ve = edge.v_start.point, edge.v_end.point
    closed = edge.v_start is edge.v_end
    # A translation must not enlarge the allowed gap at an edge endpoint.
    changed = False
    n = type(c).__name__

    if n == "Line":
        d = ve - vs
        L = d.length()
        if closed or L < 1e-12:
            raise GeometryCoreError("align: closed or zero line")
        if not _at_parameter(c,0.,vs,tol) or not _at_parameter(c,L,ve,tol) or \
                edge.t0 is None or edge.t1 is None or abs(edge.t0) > 1e-12 or abs(edge.t1 - L) > tol:
            edge.curve = Line(vs, d)
            edge.t0, edge.t1 = 0.0, L
            changed = True
        return changed

    per = _period(c)
    if not hasattr(c, "param_of_point"):
        return False

    def ok(cc, a, b):
        return _at_parameter(cc,a,vs,tol) and _at_parameter(cc,b,ve,tol)

    if closed:
        if per is None:
            raise GeometryCoreError("align: closed edge on an open curve")
        t0 = float(c.param_of_point(vs))
        t1 = t0 + per
        if edge.t0 is None or edge.t1 is None or abs(edge.t0 - t0) > 1e-9 or abs(edge.t1 - t1) > 1e-9:
            if not ok(c, t0, t1):
                raise GeometryCoreError("align: the curve of a closed edge does not pass through the vertex")
            edge.t0, edge.t1 = t0, t1
            changed = True
        return changed

    # открытое ребро: окно от vs к ve; направление — то, при котором середина СТАРОГО окна лежит на дуге
    old_t0, old_t1 = edge.t0, edge.t1
    mid = None
    if old_t0 is not None and old_t1 is not None:
        try:
            mid = c.point(0.5 * (float(old_t0) + float(old_t1)))
        except Exception:
            mid = None

    for cc in (c, _reversed_curve(c)):
        if cc is None:
            continue
        ta = float(cc.param_of_point(vs))
        tb = float(cc.param_of_point(ve))
        if per is not None:
            tb = _lift(tb, ta, per)
        elif tb <= ta:
            continue
        if not ok(cc, ta, tb):
            continue
        if mid is not None and per is not None:
            tm = _lift(float(cc.param_of_point(mid)), ta, per)
            if tm > tb + 1e-9:          # середина старой дуги не на этой — не тот из двух вариантов
                continue
        if cc is not c or edge.t0 is None or edge.t1 is None or \
                abs(float(edge.t0) - ta) > 1e-9 or abs(float(edge.t1) - tb) > 1e-9:
            edge.curve = cc
            edge.t0, edge.t1 = ta, tb
            changed = True
        return changed
    raise GeometryCoreError("align: the edge curve does not pass through its vertices (%s)" % n)


def brep_align_geometry(brep, tol=1e-6):
    """Нормализовать все рёбра тела под I8. Возвращает число изменённых рёбер."""
    if brep.regions is not None:
        brep.regions.check(brep)
        return 0
    n = 0
    for e in brep.all_edges():
        try:
            if align_edge_curve(e, tol):
                n += 1
        except ValueError as ex:
            raise GeometryCoreError("brep_align_geometry: %s" % ex)
    return n


def check_I8(brep, tol=1e-6):
    errs = []
    for e in brep.all_edges():
        c = e.curve
        if c is None or e.t0 is None or e.t1 is None:
            continue
        vs, ve = e.v_start.point, e.v_end.point
        try:
            fits = _at_parameter(c,float(e.t0),vs,tol) and _at_parameter(c,float(e.t1),ve,tol)
        except Exception:
            errs.append("I8: point(t) of the edge cannot be computed"); continue
        if not fits:
            errs.append("I8: the edge curve does not run from v_start to v_end with increasing parameter (%s)" % type(c).__name__)
            continue
        if e.v_start is e.v_end:
            per = _period(c)
            if per is None or abs((float(e.t1) - float(e.t0)) - per) > 1e-9:
                errs.append("I8: the window of a closed edge is not the period")
        elif float(e.t1) <= float(e.t0):
            errs.append("I8: t1 <= t0")
    return errs


def _loop_uv_signed_area(loop, surf, per, samples=8):
    """Знаковая площадь петли в uv, обход ПО ФЛАГАМ коэджей (без угадывания), с размоткой по v."""
    pts = []
    for ce in loop.coedges:
        e = ce.edge
        if e is None or e.curve is None or e.t0 is None or e.t1 is None:
            return None
        t0, t1 = float(e.t0), float(e.t1)
        n = samples if type(e.curve).__name__ != "Line" else 1
        for i in range(n):
            t = t0 + (t1 - t0) * i / n
            if not ce.orientation:
                t = t1 - (t1 - t0) * i / n
            try:
                u, v = surf.project(e.curve.point(t))
            except Exception:
                return None
            if per and pts:
                while v - pts[-1][1] > per * 0.5: v -= per
                while pts[-1][1] - v > per * 0.5: v += per
            pts.append((u, v))
    if len(pts) < 3:
        return None
    a = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]; x2, y2 = pts[(i + 1) % len(pts)]
        a += x1 * y2 - x2 * y1
    return 0.5 * a


def _uv_handedness(face, surf, u, v, h=1e-4):
    """+1, если (∂u × ∂v) сонаправлен нормали грани в точке (u,v), иначе −1."""
    try:
        p = surf.unproject(u, v)
        pu = surf.unproject(u + h, v); pv = surf.unproject(u, v + h)
        n_uv = (pu - p).cross(pv - p)
        nf = _face_normal_at(face, p)
    except Exception:
        return None
    if n_uv.length() < 1e-18 or nf is None:
        return None
    return 1.0 if n_uv.dot(nf) > 0 else -1.0


def _uv_of(surf, p, ref_v=None, per=None):
    u, v = surf.project(p)
    if per and ref_v is not None:
        while v - ref_v > per * 0.5: v -= per
        while ref_v - v > per * 0.5: v += per
    return u, v


def _loop_centroid_uv(lp, surf, v0=None, per=None):
    """Центроид вершин и середин рёбер петли в uv (с размоткой относительно v0 для периодики).

    Вынесено из `coedge_material_left`: прежде считался ЗАНОВО для КАЖДОГО коэджа петли —
    O(E·|петля|). У грани-многоугольника на 400 сторон это 1.32 млн проекций на одну
    нормализацию, а нормализация идёт после КАЖДОЙ операции (замер: эскиз 100/400/1600 сегментов
    — 0.4 / 5.2 / 80 с, квадратично). Для непериодической поверхности центроид инвариантен петле
    (размотка при per=None не работает — см. `_uv_of`) и считается один раз на петлю.
    По канону вегетативки это Случай C: честное не влезало по ВРЕМЕНИ, и лечится ДЕШЕВИЗНОЙ
    операции, а не страхом n², который задушил бы честный логотип.
    """
    us = []; vs = []
    for oc in lp.coedges:
        q = oc.start_vertex().point
        uq, vq = _uv_of(surf, q, ref_v=v0, per=per)
        us.append(uq); vs.append(vq)
        oe = oc.edge
        if oe is not None and oe.curve is not None and oe.t0 is not None:
            try:
                qm = oe.curve.point(0.5 * (float(oe.t0) + float(oe.t1)))
                um, vm = _uv_of(surf, qm, ref_v=v0, per=per)
                us.append(um); vs.append(vm)
            except Exception:
                pass
    return sum(us) / len(us), sum(vs) / len(vs)


def _shared_centroid(lp):
    """Центроид для ВСЕЙ петли разом — только у непериодической грани, иначе None."""
    f = lp.face if lp is not None else None
    if f is None or f.surface is None or not lp.coedges:
        return None
    try:
        per = _surface_v_period(f.surface)
    except Exception:
        per = None
    if per:
        return None
    try:
        return _loop_centroid_uv(lp, f.surface, None, None)
    except (ZeroDivisionError, Exception):
        return None


def coedge_material_left(ce, h=1e-3, centroid=None):
    """Локальный тест по определению, НЕЗАВИСИМЫЙ ОТ ФЛАГОВ ПЕТЛИ: левая нормаль обхода n×d
    должна смотреть внутрь грани. «Внутрь» = к центроиду вершин ВНЕШНЕЙ петли грани в uv
    (для кольца — тоже к внешней: от дырки к материалу). Тримм-тест здесь не годится: uv-полигон
    грани строится по тем же флагам, что проверяются, и у петли с неверным флагом он сложен.
    Возвращает True/False или None (неразрешимо: шов пояса — центроид ровно напротив)."""
    e = ce.edge
    if e is None or e.curve is None or e.t0 is None or e.t1 is None or ce.loop is None:
        return None
    f = ce.loop.face
    if f is None or f.surface is None:
        return None
    surf = f.surface
    try:
        per = _surface_v_period(surf)
    except Exception:
        per = None
    try:
        tm = 0.5 * (float(e.t0) + float(e.t1))
        p = e.curve.point(tm)
        d = _vec3c(e.curve.tangent(tm))
        if not ce.orientation:
            d = d * -1.0
        if d.length() < 1e-15:
            return None
        d = d * (1.0 / d.length())
        n = _face_normal_at(f, p)
        if n is None:
            return None
        L = n.cross(d)
        if L.length() < 1e-12:
            return None
        L = L * (1.0 / L.length())
        scale = max(1.0, p.length())
        # uv-точка и uv-направление «влево» (конечная разность вдоль L, потом на поверхность)
        u0, v0 = _uv_of(surf, p)
        uL, vL = _uv_of(surf, p + L * (h * scale), ref_v=v0, per=per)
        du, dv = uL - u0, vL - v0
        if abs(du) < 1e-15 and abs(dv) < 1e-15:
            return None
        # «внутрь»: внешняя петля — к центроиду СВОИХ вершин; внутренняя — ОТ своего центроида
        # (от дырки к материалу). uv с размоткой относительно v0.
        lp = ce.loop
        if centroid is not None and not per:
            # непериодическая грань: размотка не участвует → центроид ИНВАРИАНТЕН петле и
            # посчитан один раз вызывающим (см. `_loop_centroid_uv`)
            cu, cv = centroid
        else:
            cu, cv = _loop_centroid_uv(lp, surf, v0, per)
        iu, iv = cu - u0, cv - v0
        if not lp.is_outer:
            iu, iv = -iu, -iv
        # направление обхода в uv — для теста на параллельность (шов: обход и «внутрь» вдоль u)
        uD, vD = _uv_of(surf, p + d * (h * scale), ref_v=v0, per=per)
        tu, tv = uD - u0, vD - v0
        cross = tu * iv - tv * iu
        norm = math.hypot(tu, tv) * math.hypot(iu, iv)
        if norm < 1e-18 or abs(cross) < 1e-3 * norm:
            return None                     # «внутрь» параллельно обходу — неразрешимо (шов)
        dot = du * iu + dv * iv
        if abs(dot) < 1e-14:
            return None
        return dot > 0
    except Exception:
        return None


def loop_verdict(loop, h=None):
    """Use oriented planar area when available, otherwise vote on coedge orientation."""
    face = loop.face
    if (face is not None and isinstance(face.surface,CylinderSurface) and
            loop.coedges):
        try:
            if _closed_in_chart(loop,h):
                return (_wall_integral(face,loop,1e-7,h)>0) == loop.is_outer
        except AnalyticBoundaryError:
            return None
    # A vertex average can lie in the missing portion of a concave loop.
    # Integrate bounded planar lines and arcs in the outward frame instead.
    if (face is not None and isinstance(face.surface,PlaneSurface) and loop.coedges
            and all(ce.edge is not None and isinstance(ce.edge.curve,(Line,Circle,Ellipse))
                    and ce.edge.t0 is not None and ce.edge.t1 is not None
                    and ce.edge.v_start is not None and ce.edge.v_end is not None
                    for ce in loop.coedges)):
        try:
            return (_plane_loop_area(face,loop,1e-7,None)>0) == loop.is_outer
        except AnalyticBoundaryError:
            pass
    good = bad = 0
    cen = _shared_centroid(loop)
    for ce in loop.coedges:
        v = coedge_material_left(ce, centroid=cen)
        if v is None:
            continue
        if v:
            good += 1
        else:
            bad += 1
    if good + bad == 0 or good == bad:
        return None
    return good > bad          # простое большинство: петля с 3 против / 2 за — против


def check_I9(brep, h=None):
    """I9: петля обходит грань с материалом слева (кворум ≥ 2/3 решённых коэджей)."""
    errs = []
    for f in brep.faces():
        for lp in f.loops:
            if loop_verdict(lp,h) is False:
                errs.append("I9: the loop goes around the face with the material on the RIGHT (%s, %s)" % (
                    type(f.surface).__name__ if f.surface else "None",
                    "outer" if lp.is_outer else "inner"))
    return errs


def ensure_edge_sense(edge, tol=1e-6):
    """ЗАМКНУТОЕ ребро: флаг коэджа кольцом не фиксируется (v_start is v_end) — закрепляем по
    определению I9 через ОБА коэджа пары: пара обязана быть разнонаправленной, и каждый коэдж —
    с материалом слева. Кривая не трогается (её объект разделяют дуги того же и другого тела).
    Возвращает True, если флаги менялись."""
    if edge is None or edge.curve is None or not edge.coedges or edge.v_start is not edge.v_end:
        return False
    try:
        align_edge_curve(edge, tol)
    except ValueError:
        return False
    ces = list(edge.coedges)
    verdicts = [coedge_material_left(ce) for ce in ces]
    changed = False
    if len(ces) == 2 and ces[0].orientation == ces[1].orientation:
        # пара одинаковая — неверна по построению: перевернуть тот, у кого материал справа
        for ce, v in zip(ces, verdicts):
            if v is False:
                ce.orientation = not ce.orientation
                changed = True
                break
        else:
            ces[1].orientation = not ces[1].orientation
            changed = True
        verdicts = [coedge_material_left(ce) for ce in ces]
    if all(v is False for v in verdicts if v is not None) and any(v is False for v in verdicts):
        for ce in ces:
            ce.orientation = not ce.orientation
        changed = True
    return changed


def reverse_loop(loop):
    """Развернуть обход петли: порядок коэджей и их флаги. Топология (mate, edge) не меняется;
    после разворота коэджи стартуют с противоположных концов своих рёбер."""
    ces = list(loop.coedges)
    if not ces:
        return
    starts = {}
    for ce in ces:
        nxt = ce.next
        starts[ce] = nxt.vertex if nxt is not None else ce.vertex
    for ce in ces:
        ce.next, ce.prev = ce.prev, ce.next
        ce.orientation = not ce.orientation
        ce.vertex = starts[ce]
    loop.coedges = list(reversed(ces))
    for ce in loop.coedges:
        ce.loop = loop


def ensure_loop_sense(loop, h=None):
    """Петля из ОТКРЫТЫХ рёбер: если по кворуму она обходит грань против материала — развернуть."""
    if loop_verdict(loop,h) is False:
        reverse_loop(loop)
        return True
    return False


REPAIR_COUNT = {"loops": 0, "closed": 0}     # гейт: после S2–S4 обе цифры обязаны быть 0


@armed(size_of=lambda b, *a, **k: sum(len(l.coedges) for f in b.faces() for l in f.loops), pass_h=True)
def brep_normalize(brep, tol=1e-6, *, h=None):
    """Полная нормализация под I8/I9 на выходе операции: (1) окна кривых по вершинам; (2) смысл
    обхода замкнутых рёбер — по определению (смена флагов пары); (3) петли из открытых рёбер,
    обходящие грань против материала, — разворот. Пункты 2–3 — переходная страховка для
    конструкций, которые ещё не строят обход правильно (карман sweep'ом внутрь, seam-circles);
    счётчик REPAIR_COUNT — гейт: после переписывания операций (S2–S4) он обязан быть нулевым."""
    if brep.regions is not None:
        brep.regions.check(brep, h)
        return 0, 0, 0
    n_align = brep_align_geometry(brep, tol)
    # (а) петли целиком против материала — разворот (в том числе с замкнутыми рёбрами в составе:
    #     разворот меняет и их флаг, mate в соседней грани проверяется своей петлёй)
    n_loops = 0
    for f in brep.faces():
        for lp in f.loops:
            if len(lp.coedges) <= 1:
                continue
            # (петля с замкнутым ребром тоже разворачивается: пару замкнутого коэджа затем
            #  чинит (б) — оно умеет исправлять одинаковые пары)
            if ensure_loop_sense(lp,h):
                n_loops += 1
    # (б) замкнутые рёбра: смысл обхода — сменой флагов пары (после (а) обычно уже верно)
    n_closed = 0
    for e in brep.all_edges():
        if e.v_start is e.v_end and ensure_edge_sense(e, tol):
            n_closed += 1
    REPAIR_COUNT["closed"] += n_closed
    REPAIR_COUNT["loops"] += n_loops
    return n_align, n_closed, n_loops
