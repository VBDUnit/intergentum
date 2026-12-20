# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""brep.euler — модуль пакета micro3d (см. ARCHITECTURE.md)."""
from ..core.limits import armed
import math
import array as _array
import contextlib as _contextlib
import warnings as _warnings
import abc as _abc
import enum as _enum
from fractions import Fraction as _Fraction
import zlib as _zlib
import struct as _struct
import base64 as _b64
import lzma as _lzma

from .topology import (BCoEdge, BEdge, BFace, BLoop, BShell, BSolid, BVertex)
from ..core.linalg import (Vec3, _vec3c)
from ..geom.curve import (_lift_phase)
from ..core.errors import GeometryCoreError


def _euler_addhe(edge, vertex, followhe, orientation):
    """
    Хелпер Euler-операторов: вставить новый coedge ПЕРЕД followhe в его циклическом списке.
    Если followhe — dangling (без edge), переиспользуем его. vertex = start-вершина нового coedge.
    """
    if followhe.edge is None:
        he = followhe                     # переиспользуем dangling coedge (из mvfs)
    else:
        he = BCoEdge()
        followhe.prev.next = he
        he.prev = followhe.prev
        he.next = followhe
        followhe.prev = he
    he.edge = edge
    he.vertex = vertex
    he.loop = followhe.loop
    he.orientation = orientation
    edge.coedges.append(he)
    return he


def mvfs(point, surface=None):
    """
    Make Vertex-Face-Solid (B-2.5): старт тела из 1 вершины + 1 пустой грани. V+1,F+1,S+1.
    Возвращает (solid, vertex, face). Инвариант: 1−0+1 = 2(1−0)+0 = 2 ✓.
    """
    v = BVertex(point)
    loop = BLoop([], is_outer=True)
    face = BFace(surface, [loop], orientation=True)
    loop.face = face
    shell = BShell([face], closed=False)
    solid = BSolid([shell])
    he = BCoEdge(edge=None, vertex=v)     # dangling coedge (без ребра)
    he.loop = loop
    he.next = he
    he.prev = he
    loop.coedges = [he]
    v.coedges.append(he)
    return solid, v, face


def lmev(he1, he2, point):
    """
    Make Edge-Vertex (B-2.5): вырастить новое ребро + вершину. V+1,E+1. Отделяет веер coedge
    от he1 до he2 к новой вершине. he1==he2 для начального ребра (веер из одного).
    Возвращает (new_edge, new_vertex). Фиксы Fable: mate новым coedge; v_start=newv (согласовать
    orientation с v_start/v_end); жёсткий raise при обрыве веера (не портить топологию молча).
    """
    newv = BVertex(point)
    old_start = he2.start_vertex()               # зафиксировать ДО обхода веера
    newe = BEdge(None, newv, old_start)          # v_start = НОВАЯ вершина (Баг 2: согласовать)
    # переназначить start у веера coedge (от he1 до he2). При he1==he2 цикл НЕ выполняется (GWB).
    he = he1
    guard = 0
    while he is not he2 and guard < 100000:
        he.vertex = newv
        if he.mate is None or he.mate.next is None:
            raise GeometryCoreError("lmev: vertex fan breaks (mate/next missing) — broken topology")
        he = he.mate.next
        guard += 1
    ce_old = _euler_addhe(newe, old_start, he1, False)
    ce_new = _euler_addhe(newe, newv, he2, True)
    ce_old.mate = ce_new                          # Баг 1: mate новым coedge
    ce_new.mate = ce_old
    # пересобрать список coedge затронутой петли (источник истины — next/prev)
    lp = he1.loop
    if lp is not None:
        lp.coedges = _loop_ring(lp.coedges[0] if lp.coedges else ce_new)
        for ce in lp.coedges:
            ce.loop = lp
    return newe, newv


def lmef(he1, he2, surface=None):
    """
    Make Edge-Face (B-2.5): расщепить петлю на 2 грани вставкой ребра между he1 и he2 одной петли.
    E+1,F+1. Дуга [he1..he2) уходит в новую грань. Возвращает (new_face, new_edge).
    """
    oldloop = he1.loop
    oldface = oldloop.face
    newface = BFace(surface, [], orientation=True)
    if oldface is not None and oldface.shell is not None:
        oldface.shell.faces.append(newface)
        newface.shell = oldface.shell
    newloop = BLoop([], is_outer=True)
    newloop.face = newface
    newface.loops = [newloop]
    newedge = BEdge(None, he1.start_vertex(), he2.start_vertex())
    # coedge из [he1..he2) → в новую петлю
    he = he1
    arc = []
    guard = 0
    while he is not he2:
        he.loop = newloop
        arc.append(he)
        he = he.next
        guard += 1
        if guard > 200000:
            raise GeometryCoreError("lmef: he2 unreachable from he1 (coedges of different loops?) — bad call")
    # ПАРА КОЭДЖЕЙ ОДНОГО РЕБРА ВСЕГДА РАЗНОНАПРАВЛЕНА — это инвариант B-rep, а не соглашение:
    # ребро между двумя гранями обходится ими в противоположные стороны, иначе оболочка не
    # замкнётся. Для ЗАМКНУТЫХ рёбер (ободы тел вращения) это единственный источник
    # направления: по вершинам их коэджи неразличимы (v_start is v_end).
    nhe1 = _euler_addhe(newedge, he2.start_vertex(), he1, False)
    nhe2 = _euler_addhe(newedge, he1.start_vertex(), he2, True)
    nhe2.prev.next = nhe1
    nhe1.prev.next = nhe2
    temp = nhe1.prev
    nhe1.prev = nhe2.prev
    nhe2.prev = temp
    # mate-пара
    nhe1.mate = nhe2
    nhe2.mate = nhe1
    # перестроить списки coedge петель
    newloop.coedges = _loop_ring(nhe1)
    oldloop.coedges = _loop_ring(nhe2)
    for ce in newloop.coedges:
        ce.loop = newloop
    for ce in oldloop.coedges:
        ce.loop = oldloop
    return newface, newedge


def _loop_ring(start_ce):
    """Собрать список coedge петли обходом next от start_ce (замкнутый цикл)."""
    out = [start_ce]
    ce = start_ce.next
    guard = 0
    while ce is not start_ce and guard < 100000:
        out.append(ce)
        ce = ce.next
        guard += 1
    return out


def kemr(he):
    """
    Kill Edge-Make Ring (B-3.2, по псевдокоду Fable): убить ребро, оба coedge которого лежат в
    ОДНОЙ петле; сегмент между ними отщепляется в новое КОЛЬЦО (внутреннюю петлю) той же грани.
    E−1, R+1. Кольцом становится сегмент ПОСЛЕ he (he.next .. he.mate.prev). Возвращает кольцо.
    """
    mate = he.mate
    loop = he.loop
    face = loop.face
    edge = he.edge
    if mate is None or mate.loop is not loop:
        raise GeometryCoreError("kemr: the coedge pair must be in one loop")
    if he.next is mate or mate.next is he:
        raise GeometryCoreError("kemr: empty segment (ring vertex/spike) — a separate case")
    seg_start, seg_end = he.next, mate.prev       # будущее кольцо
    out_start, out_end = mate.next, he.prev       # остаётся во внешней петле
    seg_end.next = seg_start; seg_start.prev = seg_end     # замкнуть кольцо
    out_end.next = out_start; out_start.prev = out_end     # замкнуть старую петлю
    ring = BLoop([], is_outer=False)
    ring.face = face
    face.loops.append(ring)
    ring.coedges = _loop_ring(seg_start)
    for ce in ring.coedges:
        ce.loop = ring
    loop.coedges = _loop_ring(out_start)
    for ce in loop.coedges:
        ce.loop = loop
    edge.coedges = []                             # ребро-мост удалено (вершины живут)
    return ring


def brep_split_edge(edge, point):
    """
    Split-edge / SEMV (B-2.5, критично для imprint): вставить вершину в ребро, сохранив ОБЕ
    смежные грани. Ребро разбивается на edge (до vm) + edge2 (от vm). Симметрично в обе петли
    (грань слева/справа, противоположный порядок next/prev) — иначе рвётся mate (ресёрч: «ломается
    на глаз чаще всего»). V+1,E+1. Возвращает новую вершину vm.
    """
    if len(edge.coedges) < 2:
        raise GeometryCoreError("split_edge: the edge is not manifold (needs 2 coedges)")
    # Фикс 1 (Fable): точка должна лежать СТРОГО ВНУТРИ ребра (между концами), иначе split
    # молча портит геометрию (экстраполяция кривой). Ловим неправильный кусок сразу.
    p = point if isinstance(point, Vec3) else Vec3(*point)
    _a = edge.v_start.point; _b = edge.v_end.point
    _c = edge.curve
    if _c is not None and type(_c).__name__ == "Circle" and edge.v_start is not edge.v_end:
        # ДУГА (3.5.2): интерьер проверяется ПО ФАЗЕ, не по хорде (точка внутри дуги может
        # лежать вне хорды — длинные дуги!)
        _d0 = _a - _vec3c(_c.center); _d1 = _b - _vec3c(_c.center)
        _ta = edge.t0; _tb = edge.t1
        if _ta is None or _tb is None:
            _ta = math.atan2(_d0.dot(_vec3c(_c.v_dir)), _d0.dot(_vec3c(_c.u_dir)))
            _tb = math.atan2(_d1.dot(_vec3c(_c.v_dir)), _d1.dot(_vec3c(_c.u_dir)))
            while _tb <= _ta + 1e-12:
                _tb += 2.0 * math.pi
        _dp = p - _vec3c(_c.center)
        _tp = math.atan2(_dp.dot(_vec3c(_c.v_dir)), _dp.dot(_vec3c(_c.u_dir)))
        if _lift_phase(_tp, _ta + 1e-9, _tb - 1e-9) is None:
            raise GeometryCoreError(
                "split_edge: point outside the arc (phase %.4g outside [%.4g..%.4g]) — another piece is needed"
                % (_tp, _ta, _tb))
    else:
        _seg = _b - _a
        _L2 = _seg.dot(_seg)
        if _L2 > 1e-18:
            _t = (p - _a).dot(_seg) / _L2          # параметр вдоль хорды [0..1]
            if not (1e-6 < _t < 1.0 - 1e-6):
                raise GeometryCoreError(
                    "split_edge: point outside the edge (t=%.4g, edge [%s..%s]) — another piece is needed"
                    % (_t, _a, _b))
    vm = BVertex(point)
    # Фикс ролей (Fable): рецепт перевязки — ПО ФЛАГУ КАЖДОГО coedge индивидуально. Пара может
    # быть и (True,False), и (False,False)/(True,True): при флипе граней через атрибут ориентации
    # (без разворота петли) оба коэджа легитимно смотрят в одну сторону (3.5.2 + sew по геометрии).
    old_v_end = edge.v_end
    # вторая половина ребра: edge2 = [vm, v_end]; edge усечётся до [v_start, vm]
    edge2 = BEdge(edge.curve, vm, old_v_end, tol=edge.tol)
    edge2.flags = set(edge.flags)
    # ПАРАМЕТРЫ ДУГ (B-3.5.2): честно разрезать [t0..t1] в точке vm, а не копировать диапазон
    # (иначе дуги после сплита «помнят» полную кривую и сэмплеры/тесселяция врут).
    c = edge.curve
    if c is not None and type(c).__name__ == "Circle":
        def _ph(q):
            d = q - _vec3c(c.center)
            return math.atan2(d.dot(_vec3c(c.v_dir)), d.dot(_vec3c(c.u_dir)))
        two_pi = 2.0 * math.pi
        if edge.v_start is old_v_end:
            # замкнутая окружность → две дуги от ФАЗЫ ВЕРШИНЫ (t0/t1 конструктора произвольны)
            t_v = _ph(edge.v_start.point)
            t_m = _ph(p)
            while t_m <= t_v + 1e-12:
                t_m += two_pi
            edge.t0, edge.t1 = t_v, t_m
            edge2.t0, edge2.t1 = t_m, t_v + two_pi
        else:
            t_m = _ph(p)
            t_lo = edge.t0 if edge.t0 is not None else 0.0
            t_hi = edge.t1 if edge.t1 is not None else two_pi
            while t_m < t_lo - 1e-12:
                t_m += two_pi
            while t_m > t_hi + 1e-12:
                t_m -= two_pi
            edge2.t0, edge2.t1 = t_m, t_hi
            edge.t1 = t_m
    elif c is not None and type(c).__name__ == "Ellipse":
        # ЭЛЛИПС-ДУГА: честно разрезать [t0..t1] по ЭКСЦЕНТРИЧЕСКОЙ АНОМАЛИИ (param_of_point),
        # иначе куски наследуют полный 0..2π родителя → _edge_geom считает их полными эллипсами
        # → point-in-face двойной счёт у вершин (баг 7-свободных-рёбер тройника).
        two_pi = 2.0 * math.pi
        _pe = c.param_of_point
        if edge.v_start is old_v_end:
            t_v = _pe(edge.v_start.point)
            t_m = _pe(p)
            while t_m <= t_v + 1e-12:
                t_m += two_pi
            edge.t0, edge.t1 = t_v, t_m
            edge2.t0, edge2.t1 = t_m, t_v + two_pi
        else:
            t_m = _pe(p)
            t_lo = edge.t0 if edge.t0 is not None else 0.0
            t_hi = edge.t1 if edge.t1 is not None else two_pi
            while t_m < t_lo - 1e-12:
                t_m += two_pi
            while t_m > t_hi + 1e-12:
                t_m -= two_pi
            edge2.t0, edge2.t1 = t_m, t_hi
            edge.t1 = t_m
    elif c is not None and hasattr(c, "direction") and hasattr(c, "origin"):
        t_m = (p - _vec3c(c.origin)).dot(_vec3c(c.direction))
        edge2.t0, edge2.t1 = t_m, edge.t1
        edge.t1 = t_m
    else:
        edge2.t0 = edge.t0; edge2.t1 = edge.t1
    return _splice_edge(edge, edge2, vm)


def _split_at_parameter(edge, t):
    """Split a shared trimmed edge at an already resolved intrinsic parameter."""
    if len(edge.coedges) != 2 or not (edge.t0 < t < edge.t1):
        raise GeometryCoreError("invalid manifold edge split")
    vertex = BVertex(edge.curve.point(t), edge.tol)
    right = BEdge(edge.curve, vertex, edge.v_end, t, edge.t1, edge.tol)
    right.flags = set(edge.flags)
    edge.t1 = t
    return _splice_edge(edge, right, vertex)


def _splice_edge(edge, edge2, vm):
    old_v_end = edge.v_end
    new_ces = []
    touched_loops = []
    originals = list(edge.coedges)
    for ce in originals:
        if ce.orientation:
            # FORWARD (v_start→v_end): остаётся на edge [v_start,vm]; продолжение vm→v_end
            # вставляется ПОСЛЕ него
            d = BCoEdge(edge2, orientation=True, vertex=vm)
            d.loop = ce.loop
            d.next = ce.next
            ce.next.prev = d
            ce.next = d
            d.prev = ce
            new_ces.append(d)
            vm.coedges.append(d)
        else:
            # REVERSED (v_end→v_start): сначала проходит edge2 (v_end→vm) — вставка ПЕРЕД ним;
            # сам стартует теперь в vm
            dm = BCoEdge(edge2, orientation=False, vertex=old_v_end)
            dm.loop = ce.loop
            dm.prev = ce.prev
            ce.prev.next = dm
            ce.prev = dm
            dm.next = ce
            ce.vertex = vm
            if ce in old_v_end.coedges:
                old_v_end.coedges.remove(ce)
            old_v_end.coedges.append(dm)
            vm.coedges.append(ce)
            new_ces.append(dm)
        touched_loops.append(ce.loop)
    edge2.coedges = new_ces
    if len(new_ces) == 2:
        new_ces[0].mate = new_ces[1]
        new_ces[1].mate = new_ces[0]
    # первая половина ребра теперь до vm
    edge.v_end = vm
    edge.coedges = originals
    # обновить списки coedge затронутых петель
    for lp in touched_loops:
        if lp is not None and lp.coedges:
            lp.coedges = _loop_ring(lp.coedges[0])
            for ce in lp.coedges:
                ce.loop = lp
    return vm


@armed(size_of=lambda f, *a, **k: sum(len(l.coedges) for l in f.loops))
def sweep_face(face, d):
    """
    Выдавить грань face на вектор d (B-2.5, канон GWB — sweep поверх lmev/lmef). Поднимает
    шпильки в вершинах петли и СРАЗУ замыкает боковые грани — (he1,he2) для mef берутся
    локальными указателями (scan.prev, he_keep), БЕЗ поиска по вершинам. face становится
    верхней гранью (её поверхность переносится на d). Возвращает список созданных боковых граней.
    Ключ: he_keep захватывается ДО lmef (после lmef scan уезжает в боковую грань).
    """
    # `d` — вектор ЛИБО функция вершины (Vec3 → Vec3). Второе нужно для ВРАЩАТЕЛЬНОГО sweep:
    # сектор тела вращения — тот же самый sweep, только вершины уезжают ПОВОРОТОМ, а не
    # сдвигом (Fable #18). Ни швов, ни замкнутых рёбер, ни булеанов — замыкания здесь нет,
    # а именно на замыкании мы горели трижды.
    if callable(d):
        сместить = d
    else:
        dv = d if isinstance(d, Vec3) else Vec3(*d)
        def сместить(p, _dv=dv):
            return p + _dv
    side_faces = []
    for loop in list(face.loops):
        first = loop.coedges[0]
        scan = first.next
        # поднять ПЕРВУЮ шпильку (в вершине scan.start)
        lmev(scan, scan, сместить(scan.start_vertex().point))
        while scan is not first:
            # поднять шпильку в следующей base-вершине
            nxt = scan.next
            lmev(nxt, nxt, сместить(nxt.start_vertex().point))
            he_keep = scan.next.next          # coedge «спуск со шпильки» — ОСТАНЕТСЯ в верхней петле
            nf, ne = lmef(scan.prev, he_keep) # закрыть боковую грань
            side_faces.append(nf)
            scan = he_keep.next               # сдвиг: снова удовлетворяет инварианту
        nf, ne = lmef(scan.prev, scan.next.next)  # последняя боковая грань
        side_faces.append(nf)
    return side_faces


def kfmrh(f_keep, f_kill):
    """
    Kill Face – Make Ring – make Hole (S2, Fable): убить грань f_kill, её внешняя петля
    становится КОЛЬЦОМ (внутренней петлёй) грани f_keep. F−1, R+1, H+1 (Эйлер: V−E+F = 2(S−H)+R
    сходится ровно этим). Единственный оператор, меняющий род; нужен для тела вращения
    ЗАМКНУТОГО профиля (труба): две крышки открытой цепочки → одна грань с кольцом → мост lmekr.
    Геометрии не трогает. Возвращает перенесённую петлю.
    """
    if f_keep is f_kill or not f_kill.loops:
        raise GeometryCoreError("kfmrh: needs two different faces, the killed one must have a loop")
    lp = f_kill.outer_loop() if hasattr(f_kill, "outer_loop") else f_kill.loops[0]
    f_kill.loops.remove(lp)
    lp.is_outer = False
    lp.face = f_keep
    for ce in lp.coedges:
        ce.loop = lp
    f_keep.loops.append(lp)
    sh = getattr(f_kill, "shell", None)
    if sh is not None and f_kill in sh.faces:
        sh.faces.remove(f_kill)
    f_kill.loops = []
    return lp


def lmekr(he1, he2):
    """
    Make Edge – Kill Ring (B-3.5.2): ребро-мост между коэджами ДВУХ РАЗНЫХ петель одной грани;
    петля he2 вливается в петлю he1. E+1, петель−1, граней 0. Сплайс тот же, что в lmef (одна
    операция: на одной петле — режет, на разных — сливает). Возвращает new_edge.
    """
    la = he1.loop
    lb = he2.loop
    if la is lb:
        raise GeometryCoreError("lmekr: coedges of one loop — that is lmef")
    face = la.face
    newedge = BEdge(None, he1.start_vertex(), he2.start_vertex())
    nh1 = _euler_addhe(newedge, he2.start_vertex(), he1, False)
    nh2 = _euler_addhe(newedge, he1.start_vertex(), he2, True)
    nh2.prev.next = nh1
    nh1.prev.next = nh2
    tmp = nh1.prev
    nh1.prev = nh2.prev
    nh2.prev = tmp
    nh1.mate = nh2
    nh2.mate = nh1
    la.coedges = _loop_ring(nh1)
    for ce in la.coedges:
        ce.loop = la
    if face is not None and lb in face.loops:
        face.loops.remove(lb)
    return newedge


def lkef(he, brep):
    """Kill Edge – Merge Faces (инверс `lmef`): убить ребро, коэджи которого в ДВУХ РАЗНЫХ
    гранях; петли обеих сшиваются в одну, вторая грань удаляется. E−1, F−1.

    Нужен для фаски прямого ребра (Fable #19, шаг 4): исходное ребро между полосками strip1 и
    strip2 убивается, и они сливаются в грань-шестиугольник. `kemr` не подходит — он для двух
    коэджей ОДНОЙ петли. Кольца второй грани переезжают в первую.
    """
    mate = he.mate
    if mate is None:
        raise GeometryCoreError("lkef: the edge has no mate")
    l1 = he.loop
    l2 = mate.loop
    if l1 is l2:
        raise GeometryCoreError("lkef: both coedges in one loop — that is kemr, not lkef")
    f1 = l1.face
    f2 = l2.face
    # сшить: в петле l1 коэдж he заменяется цепочкой петли l2 от mate.next до mate.prev
    p1, n1 = he.prev, he.next
    p2, n2 = mate.prev, mate.next
    p1.next = n2
    n2.prev = p1
    p2.next = n1
    n1.prev = p2
    l1.coedges = _loop_ring(n1)
    for ce in l1.coedges:
        ce.loop = l1
    # кольца f2 (внутренние петли) переезжают в f1
    for lp in list(f2.loops):
        if lp is l2:
            continue
        lp.face = f1
        f1.loops.append(lp)
    # удалить грань f2 из оболочки и ребро
    for sol in brep.solids:
        for sh in sol.shells:
            if f2 in sh.faces:
                sh.faces.remove(f2)
    he.edge.coedges = []
    return f1


def lkev(he, brep):
    """Kill Edge and Vertex (инверс `mev`): убить ребро `he.edge = (v, w)` и вершину `v = he.start`,
    влив её в `w`. Остальные рёбра v перецепляются на w, коэджи ребра вырезаются из петель.
    V−1, E−1.

    Нужен для фаски (Fable #19, шаг 5): после `lkef` шестиугольник (A1,A,A2,B2,B,B1) сводится к
    четырёхугольнику — вершины A и B вливаются в A1 и B1.
    """
    edge = he.edge
    mate = he.mate
    if mate is None:
        raise GeometryCoreError("lkev: the edge has no mate")
    v = he.start_vertex()          # УБИВАЕМ
    w = mate.start_vertex()        # ОСТАЁТСЯ
    if v is w:
        raise GeometryCoreError("lkev: the edge is closed (v is w)")
    # перецепить: у всех коэджей тела, стартующих в v, ЯВНО проставить start-вершину w.
    # Плюс концы самих рёбер: ребро (v, x) становится (w, x).
    for sol in brep.solids:
        for sh in sol.shells:
            for f in sh.faces:
                for lp in f.loops:
                    for ce in lp.coedges:
                        if ce.start_vertex() is v:
                            ce.vertex = w
    for ed in list(brep.all_edges()):
        if ed is edge:
            continue
        if ed.v_start is v:
            ed.v_start = w
        if ed.v_end is v:
            ed.v_end = w
    # вырезать коэджи ребра из их петель
    for c in (he, mate):
        pr, nx = c.prev, c.next
        if pr is not None and nx is not None:
            pr.next = nx
            nx.prev = pr
            c.loop.coedges = _loop_ring(nx)
            for x in c.loop.coedges:
                x.loop = c.loop
    edge.coedges = []
    return w
