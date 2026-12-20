# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ops.imprint — модуль пакета micro3d (см. ARCHITECTURE.md)."""
import math

from ..brep.align import ensure_loop_sense, align_edge_curve
from ..brep.euler import lkev, kemr, lmef, lmev
from ..core.linalg import Vec3, _vec3c
from ..geom.curve import IntersectionCurve, Line


def _split_face(first, second):
    """Both descendants of an imprint keep the same material side.

    Unlike a general Euler operation an imprint never creates a new
    support surface. Preserve reversed surfaces, including inner walls.
    """
    parent = first.loop.face
    child, edge = lmef(first, second, surface=parent.surface)
    child.orientation = parent.orientation
    return child, edge


def _imprint_closed_curve_as_ring(body, face, curve, tol=1e-6, split_params=None):
    """
    Вшить ЗАМКНУТУЮ кривую, целиком лежащую ВНУТРИ грани (шва не касается), как ВНУТРЕННЮЮ
    петлю-кольцо. Классический GWB-путь (операторы уже в ядре):
      lmev (мост граница→кривая) → lmev (первая дуга) → lmef (замкнуть вторую дугу, +грань)
      → kemr (убить мост; сегмент отщепляется в кольцо, E−1 R+1).
    Нужен, когда кривая пересечения НЕ пересекает шов боковины (у неравных цилиндров квартика
    лежит на противоположной от шва стороне) — путь тройника «split(шов)→lmef» там неприменим.
    split_params: (ta, tb) — ГДЕ резать кривую. По умолчанию (0.0, 0.5), но если на ДРУГОМ теле
    та же кривая режется швом в иных точках, куски рёбер не совпадут и sew не спарит их
    (принцип Fable: разбиение — общее достояние обоих тел).
    Возвращает (new_face, [arc1, arc2]) либо (None, []) при неуспехе.
    """
    lp = face.outer_loop()
    if lp is None or not lp.coedges:
        return None, []
    ta, tb = (0.0, 0.5) if not split_params else split_params
    p1 = curve.point(ta)
    p2 = curve.point(tb)
    if p1 is None or p2 is None:
        return None, []
    # Стартовый коэдж моста — БЛИЖАЙШИЙ к точке входа кривой. Иначе (при coedges[0]) мост
    # тянется через всю грань и, если в ней уже есть кольцо от предыдущей петли, lmef
    # отщепляет не тот кусок — новое кольцо оказывается внутри чужой заплатки.
    he0 = lp.coedges[0]
    best = None
    for ce in lp.coedges:
        v = ce.start_vertex()
        if v is None:
            continue
        d = (v.point - p1).length()
        if best is None or d < best:
            best = d
            he0 = ce
    bridge, v1 = lmev(he0, he0, p1)
    he_v1 = [ce for ce in bridge.coedges if ce.start_vertex() is v1]
    if not he_v1:
        return None, []
    arc1, v2 = lmev(he_v1[0], he_v1[0], p2)
    he_v2 = [ce for ce in arc1.coedges if ce.start_vertex() is v2]
    he_v1b = [ce for ce in arc1.coedges if ce.start_vertex() is v1]
    if not he_v2 or not he_v1b:
        return None, []
    # ПОРЯДОК АРГУМЕНТОВ lmef ЗАДАЁТ РОЛИ (Fable #4): в новую грань уходит дуга [he1..he2).
    # lmef(he_v1b, he_v2): [arc1_out .. arc1_back) = ОДИН коэдж → новая грань = ДИСК петли
    # (arc1 + arc2), а host остаётся МЯСОМ со ВСЕМИ своими кольцами (lmef петли не переносит —
    # ему и не надо: они уже там, где должны быть). Обратный порядок делал новой гранью мясо,
    # и прежние кольца host'а оседали в диске.
    nf, arc2 = _split_face(he_v1b[0], he_v2[0])
    # ПЕРИОД параметризации: у маршированной кривой t∈[0,1], у коник — 2π. Зашитая 1.0
    # давала окружности arc2.t1 = ta+1.0 вместо ta+2π: грань с двумя дугами переставала
    # триммиться (rep-точка не находилась) при полностью верной топологии.
    _per = 1.0 if isinstance(curve, IntersectionCurve) else 2.0 * math.pi
    _t2 = tb if tb > ta else tb + _per
    arc1.curve = curve; arc1.t0 = ta; arc1.t1 = _t2; arc1.flags.add("intersection")
    arc2.curve = curve; arc2.t0 = _t2; arc2.t1 = ta + _per; arc2.flags.add("intersection")
    # kemr: кольцом становится сегмент ПОСЛЕ he. Нужен тот коэдж моста, за которым идёт
    # кривая (arc2 → arc1_back), а не тот, за которым идёт старый контур. Выбираем ЯВНО
    # по next.edge, а не по coedges[0] (порядок аппенда в lmev — не контракт, см. письмо 4).
    he_kill = None
    for ce in bridge.coedges:
        if ce.next is not None and ce.next.edge in (arc1, arc2):
            he_kill = ce
            break
    if he_kill is None or he_kill.mate is None or he_kill.mate.loop is not he_kill.loop:
        return None, []
    ring = kemr(he_kill)                  # мост убит → петля кривой стала кольцом host'а
    # ОРИЕНТАЦИЯ ДИСКА И КОЛЬЦА — ПО ОПРЕДЕЛЕНИЮ (S1): петля из двух дуг — открытые рёбра, обход
    # задан топологией lmef; если он против материала — развернуть петлю (диск и кольцо — mate-пары,
    # проверяются каждая своей гранью)
    try:
        for _e in (arc1, arc2):
            align_edge_curve(_e)
        if nf is not None and nf.loops:
            ensure_loop_sense(nf.loops[0])
        if ring is not None:
            ensure_loop_sense(ring)
    except Exception:
        pass
    # Инварианты после операции (дёшево, ловит регресс роли/привязки сразу):
    assert ring.face is face and not ring.is_outer
    assert len(nf.loops) == 1 and len(nf.loops[0].coedges) == 2
    return nf, [arc1, arc2]


def rotate_seam(brep, face, angle, tol=1e-9):
    """Повернуть ШОВ боковой грани вокруг её оси на `angle` — БЕЗ изменения топологии.

    Зачем (Fable #15): ring-путь вшивает замкнутую кривую как стягиваемую петлю, но не смотрит,
    пересекает ли она шов носителя. У патрубка кольцо садится РОВНО на шов (расстояние 0.00) —
    получается ребро внешней петли, проходящее сквозь дырку: инвариант I7, 174 разрыва меша,
    из них десяток длиной с само тело. Класс «кривая через шов» мы в Заходе 3 договорились не
    обрабатывать топологически, а СДВИГАТЬ шов — один поворот, ноль новой топологии.

    Двигаются только координаты двух вершин шва и его кривая; рёбра, петли и коэджи не трогаются.
    """
    s = face.surface
    ax = getattr(s, "axis", None)
    if ax is None:
        return False
    o = _vec3c(getattr(s, "origin", None) or Vec3(0, 0, 0))
    ax = _vec3c(ax)
    al = ax.length()
    if al < 1e-12:
        return False
    ax = ax * (1.0 / al)
    шов = None
    for lp in face.loops:
        for ce in lp.coedges:
            e = ce.edge
            if e is not None and "seam" in getattr(e, "flags", ()):
                шов = e
                break
        if шов is not None:
            break
    if шов is None:
        return False

    def поворот(p):
        d = p - o
        h = d.dot(ax)
        r = d - ax * h
        return o + ax * h + r * math.cos(angle) + ax.cross(r) * math.sin(angle)

    # вершины шва общие с ободами — поворот по окружности обода их не уводит с него
    for v in (шов.v_start, шов.v_end):
        if v is not None:
            v.point = поворот(v.point)
    c = getattr(шов, "curve", None)
    if c is not None and type(c).__name__ == "Line":
        a = шов.v_start.point
        b = шов.v_end.point
        шов.curve = Line(a, b - a)
        шов.t0, шов.t1 = 0.0, (b - a).length()
    return True


def merge_arcs_to_circle(brep, arcs, keep_near=None):
    """Две дуги одной окружности (ring-imprint строит кольцо двумя дугами) → ОДНО замкнутое
    ребро (S4, Fable): вершина между ними степени 2 убивается lkev, окно выставляет align
    (полный период от вершины). Канонический вид кольца — как у ободов примитивов: одна
    вершина на фазе шва. Возвращает выжившее ребро (или первую дугу, если слить нельзя)."""
    if len(arcs) != 2:
        return arcs[0] if arcs else None
    a1, a2 = arcs
    shared = [v for v in (a2.v_start, a2.v_end) if v in (a1.v_start, a1.v_end)]
    if keep_near is not None:
        # убиваем ту вершину, что ДАЛЬШЕ от keep_near (сохраняем вершину на фазе шва)
        shared.sort(key=lambda v: -(v.point - keep_near).length())
    # обе дуги делят ОБЕ вершины; сливаем ту, у которой ровно два ребра (нет моста/шва)
    for v in shared:
        deg = sum(1 for e in brep.all_edges() if e.v_start is v or e.v_end is v)
        if deg != 2:
            continue
        he = None
        for ce in a2.coedges:
            if ce.start_vertex() is v:
                he = ce
                break
        if he is None:
            continue
        lkev(he, brep)
        a1.t0 = a1.t1 = None
        align_edge_curve(a1)
        return a1
    return a1
