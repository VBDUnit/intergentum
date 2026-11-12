# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""cad.face_builder — контуры эскиза + WorkPlane → плоская грань B-rep (ТЗ v2.1 §8).

Рёбра получают АНАЛИТИЧЕСКУЮ геометрию:
- `Seg2`  → `Line`
- `Arc2`  → `Circle` (дуга: t0/t1 — углы)
- `Circle2` → ОДНО ЗАМКНУТОЕ ребро (`v_start is v_end`), как торцы `make_cylinder_brep`,
  а не «дуга 360°» (§3.5).

Образцы построения — `make_box_brep` (ламина: mvfs + lmev·n + lmef) и `make_cylinder_brep`
(замкнутое ребро через `lmef(he, he)` с пустой дугой).
"""
from ..core.limits import armed
import math

from ..core.errors import UnsupportedError
from ..core.linalg import Vec3
from ..geom.curve import Line, Circle
from ..geom.surface import PlaneSurface
from ..brep.topology import BRep
from ..brep.euler import mvfs, lmev, lmef, kemr
from ..brep.align import align_edge_curve, ensure_loop_sense
from .sketch2d import Seg2, Arc2, Circle2


def _ce_from(loop, vertex, prefer_second=False):
    """Коэдж петли, стартующий в вершине (второй — если просят и есть)."""
    hits = [ce for ce in loop.coedges if ce.start_vertex() is vertex]
    if not hits:
        return None
    return hits[1] if (prefer_second and len(hits) > 1) else hits[0]


def _last_vertex(loop, p, tol=1e-9):
    for ce in loop.coedges:
        v = ce.start_vertex()
        if (v.point - Vec3(*p)).length() < tol:
            return v
    return None


def _world_pts(contour, plane):
    """Вершины контура в мире: концы сущностей по порядку обхода."""
    pts = []
    for e, rev in zip(contour.entities, contour.reversed_flags):
        a, b = e.ends()
        start = b if rev else a
        pts.append(plane.to_world(start[0], start[1]))
    return pts


def _assign_curve(edge, entity, rev, plane):
    """Навесить аналитическую кривую на ребро по 2D-сущности."""
    n = plane.normal
    if isinstance(entity, Seg2):
        a, b = entity.ends()
        if rev:
            a, b = b, a
        pa = plane.to_world(a[0], a[1])
        pb = plane.to_world(b[0], b[1])
        edge.curve = Line(pa, pb)
        edge.t0 = 0.0
        edge.t1 = (pb - pa).length()
        return
    if isinstance(entity, (Arc2, Circle2)):
        c = plane.to_world(entity.c[0], entity.c[1])
        # u_dir/v_dir плоскости эскиза → окружность в её системе
        u_dir = plane.xdir
        v_dir = plane.ydir()
        # Circle/Line ядра работают с Vec3 (умножение на скаляр) — кортежи не годятся
        edge.curve = Circle(c, entity.r, n, u_dir, v_dir)
        if isinstance(entity, Circle2):
            edge.t0, edge.t1 = 0.0, 2 * math.pi
        else:
            a0, a1 = (entity.a1, entity.a0) if rev else (entity.a0, entity.a1)
            edge.t0, edge.t1 = a0, a1
        return
    raise UnsupportedError("entity %s does not become an edge" % type(entity).__name__,
                           code="SKETCH_UNSUPPORTED_ENTITY",
                           hint="allowed: Seg2, Arc2, Circle2")


@armed(size_of=lambda c, *a, **k: (len(getattr(c, 'entities', ())) + sum(len(getattr(x, 'entities', ())) for x in getattr(c, 'holes', ()))))
def build_face(contour, plane):
    """Один ВНЕШНИЙ контур (с дырками) → (BRep, грань-ламина).

    Возвращает тело с ОДНОЙ гранью (ламина: две стороны одной поверхности). Дальше её
    выдавливает `sweep_face`, и она становится верхом.
    """
    ents = contour.entities
    flags = contour.reversed_flags
    if not ents:
        raise UnsupportedError("the contour is empty", code="CONTOURS_EMPTY",
                               hint="the contour has no entities")

    # ── частный случай: полная окружность → замкнутое ребро (как торец цилиндра) ──
    if len(ents) == 1 and isinstance(ents[0], Circle2):
        cir = ents[0]
        p0 = plane.to_world(cir.c[0] + cir.r, cir.c[1])
        solid, v1, face = mvfs((p0.x, p0.y, p0.z))
        brep = BRep([solid])
        he0 = face.loops[0].coedges[0]
        _nf, edge = lmef(he0, he0)          # пустая дуга → ребро v→v (замкнутое)
        _assign_curve(edge, cir, False, plane)
        edge.flags.add("sketch")
        _assign_plane(brep, plane)
        return brep, face

    # ── общий случай: ламина по вершинам контура ──
    pts = _world_pts(contour, plane)
    if len(pts) < 2:
        raise UnsupportedError(
            "a contour of %d vertices — no face can be built" % len(pts),
            code="CONTOURS_EMPTY",
            hint="needs at least two vertices (a lens of two arcs) or one full circle")
    solid, v1, face = mvfs((pts[0].x, pts[0].y, pts[0].z))
    brep = BRep([solid])
    lp = face.loops[0]
    prev_v = v1
    chain_edges = []                      # рёбра ПО ПОСТРОЕНИЮ: сегмент k ↔ ребро P_k→P_{k+1}
    for p in pts[1:]:
        he = _ce_from(lp, prev_v)
        e, _v_ = lmev(he, he, (p.x, p.y, p.z))
        chain_edges.append(e)
        prev_v = _last_vertex(lp, (p.x, p.y, p.z))
    # замкнуть петлю: последняя вершина → первая
    he_last = _ce_from(lp, prev_v, prefer_second=True) or _ce_from(lp, prev_v)
    _nf, e_close = lmef(he_last, _ce_from(lp, v1))
    chain_edges.append(e_close)

    # кривые — по построению (S3, Fable): у линзы из двух дуг оба ребра между ОДНОЙ парой
    # вершин, поиск «по концам» отдавал одну и ту же дугу обоим
    ents = list(contour.entities); flags = list(contour.reversed_flags)
    for k, e in enumerate(chain_edges):
        _assign_curve(e, ents[k], flags[k], plane)
        e.flags.add("sketch")
    A2 = 0.0
    cp = contour.points()
    for i in range(len(cp)):
        x1, y1 = cp[i]; x2, y2 = cp[(i + 1) % len(cp)]
        A2 += x1 * y2 - x2 * y1
    _assign_plane(brep, plane, front=face, ccw=(A2 > 0))
    return brep, face


def _attach_curves(brep, contour, plane, pts):
    """Сопоставить рёбра тела сущностям контура (по концам) и навесить геометрию."""
    n = len(pts)
    for i, (e, rev) in enumerate(zip(contour.entities, contour.reversed_flags)):
        a = pts[i]
        b = pts[(i + 1) % n]
        edge = _find_edge(brep, a, b)
        if edge is None:
            continue
        _assign_curve(edge, e, rev, plane)
        edge.flags.add("sketch")


def _find_edge(brep, a, b, tol=1e-7):
    for e in brep.all_edges():
        p, q = e.v_start.point, e.v_end.point
        if ((p - a).length() < tol and (q - b).length() < tol) or \
           ((p - b).length() < tol and (q - a).length() < tol):
            return e
    return None


def _assign_plane(brep, plane, front=None, ccw=True):
    """Обеим сторонам ламины — PlaneSurface плоскости эскиза. ОРИЕНТАЦИЯ — по обходу контура
    (S6, Fable): петля передней грани идёт в порядке контура; если контур CCW в кадре плоскости
    (площадь > 0), материал слева относительно +normal → front.orientation=True, иначе False;
    задняя грань — наоборот. Прежде ориентация не зависела от обхода — у slot() (контур по
    часовой) ламина выходила с материалом справа, и это чинил только репар."""
    o, nn = plane.origin, plane.normal
    for f in brep.faces():
        if f.surface is None:
            f.surface = PlaneSurface(origin=(o.x, o.y, o.z), normal=(nn.x, nn.y, nn.z))
        if front is not None:
            f.orientation = bool(ccw) if f is front else (not bool(ccw))


@armed(size_of=lambda cs, *a, **k: sum((len(getattr(c, 'entities', ())) + sum(len(getattr(x, 'entities', ())) for x in getattr(c, 'holes', ()))) for c in cs))
def build_profile(contours, plane):
    """Несколько внешних контуров → список (BRep, грань). Дырки пока не вшиваются в
    грань — это делает `Extrude` через imprint (следующий этап)."""
    return [build_face(c, plane) for c in contours]


@armed(size_of=lambda br, host, c, *a, **k: (len(getattr(c, 'entities', ())) + sum(len(getattr(x, 'entities', ())) for x in getattr(c, 'holes', ()))))
def imprint_contour_ring(brep, host, contour, plane):
    """ВШИТЬ ЗАМКНУТЫЙ КОНТУР ИЗ N СЕГМЕНТОВ (Seg2/Arc2, ≥2) В ПЛОСКУЮ ГРАНЬ КАК КОЛЬЦО (S3, Fable).

    Одна конструкция для любого контура — прямоугольник, паз, скруглённый прямоугольник,
    линза из двух дуг: окружность (одно замкнутое ребро) остаётся частным случаем в
    `_imprint_closed_curve_as_ring`. Схема (GWB):
      1. мост: спур из вершины внешней петли host в P0;
      2. цепочка спуров P0→P1→…→P_{n-1};
      3. lmef(коэдж@P_{n-1}, коэдж P0→мост) — замыкающее ребро P_{n-1}→P0, новая грань = ДИСК
         контура (по контракту lmef, Fable #4: в новую грань уходит дуга [he1..he2) — обратная
         цепочка), host остаётся мясом;
      4. kemr(мост) — цепочка + замыкающее ребро становятся КОЛЬЦОМ host'а.
    Кривые — по сущностям контура (`_assign_curve`), окна выравнивает I8, обход петель — I9.
    Возвращает грань-диск (её и выдавливают ADD/CUT), у диска — своя копия плоскости host'а.
    """
    ents = list(contour.entities)
    flags = list(contour.reversed_flags)
    n = len(ents)
    if n < 2:
        raise UnsupportedError("contour imprint: needs a contour of ≥2 segments",
                               code="IMPRINT_UNSUPPORTED_CONTOUR",
                               hint="a single circle is Circle2; otherwise ≥2 entities")
    pts = _world_pts(contour, plane)
    outer = host.outer_loop()
    if outer is None or not outer.coedges:
        raise UnsupportedError("contour imprint: the face has no outer loop", code="IMPRINT_FAILED")
    he_h = outer.coedges[0]
    v_h = he_h.start_vertex()
    p0 = pts[0]
    e_bridge, P = lmev(he_h, he_h, (p0.x, p0.y, p0.z))
    lp = P.coedges[0].loop if hasattr(P, "coedges") and P.coedges else host.outer_loop()
    lp = host.outer_loop()
    verts = [P]
    chain_edges = []
    for k in range(1, n):
        he = _ce_from(lp, verts[-1])
        if he is None:
            raise UnsupportedError("contour imprint: the spur chain broke off", code="IMPRINT_FAILED")
        p = pts[k]
        e, v = lmev(he, he, (p.x, p.y, p.z))
        chain_edges.append(e)
        verts.append(v)
    # замыкание: he1 — единственный коэдж из острия P_{n-1}; he2 — коэдж P0→v_h (обратно по мосту)
    he1 = _ce_from(lp, verts[-1])
    he2 = None
    for ce in lp.coedges:
        if ce.start_vertex() is verts[0] and ce.next is not None and ce.next.start_vertex() is v_h:
            he2 = ce
            break
    if he1 is None or he2 is None:
        raise UnsupportedError("contour imprint: closing coedges not found", code="IMPRINT_FAILED")
    nf, e_close = lmef(he1, he2)
    # кольцо: убить мост; кольцом становится сегмент ПОСЛЕ he — берём коэдж моста v_h→P0
    he_bridge = None
    for ce in host.outer_loop().coedges:
        if ce.edge is e_bridge and ce.start_vertex() is v_h:
            he_bridge = ce
            break
    if he_bridge is None:
        raise UnsupportedError("contour imprint: bridge not found", code="IMPRINT_FAILED")
    kemr(he_bridge)
    # геометрия: сегмент k ↔ ребро P_k→P_{k+1}; замыкающее ↔ сегмент n−1
    for k, e in enumerate(chain_edges):
        _assign_curve(e, ents[k], flags[k], plane)
    _assign_curve(e_close, ents[n - 1], flags[n - 1], plane)
    hs = host.surface
    nf.surface = PlaneSurface(origin=Vec3(hs.origin.x, hs.origin.y, hs.origin.z),
                              normal=Vec3(hs.normal.x, hs.normal.y, hs.normal.z))
    nf.orientation = host.orientation
    # обход диска и кольца — по определению (I9) СРАЗУ: lmef отдал диску обратную цепочку, и
    # sweep неверно обходимого диска дал бы боковины против материала (REPAIR_COUNT → 0)
    for e in chain_edges + [e_close]:
        align_edge_curve(e)
    ensure_loop_sense(nf.loops[0])
    for lp_ in host.loops:
        if not lp_.is_outer:
            ensure_loop_sense(lp_)
    return nf
