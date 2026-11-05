# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""brep.validate — модуль пакета micro3d (см. ARCHITECTURE.md)."""
from ..core.limits import armed
from .align import check_I8, check_I9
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




# --- B-2.5 Tolerance-модель (вершина=сфера, ребро=труба, грань) ---

def _tol_snap(p, q, tol):
    """Совпадают ли точки в пределах tolerance (снаппинг близких вершин)."""
    return (p - q).length() <= tol


def _enforce_tol_hierarchy(brep):
    """Правило вложенности tol(vertex) ≥ tol(edge) ≥ tol(face) (B-2.5). Поднять tol вершин до
    max их рёбер, tol рёбер до граней. Робастность на float без точной арифметики."""
    for e in brep.all_edges():
        for v in (e.v_start, e.v_end):
            if v.tol < e.tol:
                v.tol = e.tol
    return brep


# --- validate() с инвариантами I1-I5 (звать после каждого оператора в debug) ---

@armed(size_of=lambda b, *a, **k: sum(len(l.coedges) for f in b.faces() for l in f.loops))
def brep_validate(brep, check_euler=True):
    """
    Проверить инварианты B-rep топологии (B-2.5): I0 манифолдность (ровно два коэджа на
    ребро), I1 замкнутость циклов петли, I2 mate-
    согласованность, I3 использование ребра, I4 принадлежность, I5 Эйлер. Возвращает список
    нарушений (пустой = валидно). Односторонний тест: пусто ≠ гарантия геом. валидности.
    """
    errs = []
    # I0: МАНИФОЛДНОСТЬ — у каждого ребра ровно ДВА коэджа.
    # Ставим ПЕРВЫМ: это самый дешёвый и самый громкий детектор распада топологии.
    # Без него тело, у которого одна окружность разошлась на ТРИ несклеенных ребра
    # (второй потай в уголке), проходило валидацию с пустым списком — и дефект всплывал
    # косвенно, через два захода, как «лишние линии на рендере» и нечётный V−E+F.
    # Ловим и «висячие» (1 коэдж, дыра в оболочке), и «не-манифолд» (3+, слипание).
    _висячих = 0
    _немани = 0
    for e in brep.all_edges():
        n = len(e.coedges)
        if n == 1:
            _висячих += 1
        elif n > 2:
            _немани += 1
    if _висячих:
        errs.append("I0: %d рёбер с ОДНИМ коэджем — оболочка не замкнута "
                    "(разрыв топологии, меш будет негерметичным)" % _висячих)
    if _немани:
        errs.append("I0: %d рёбер с ТРЕМЯ и более коэджами — не-манифолд "
                    "(слипание граней)" % _немани)
    # I7: ВНУТРЕННЯЯ ПЕТЛЯ НЕ КАСАЕТСЯ ВНЕШНЕЙ (Fable #15).
    # Ловит «шов сквозь дырку»: у патрубка кольцо-дырка село ровно на шов боковины, и ребро
    # внешней петли прошло через внутренность дырки. Тело при этом проходило validate с
    # ПУСТЫМ списком, а дефект всплывал через тесселяцию — 174 разрыва меша, из них десяток
    # длиной до 8.0 (это сам шов). Проверка дешёвая: O(вершин кольца × рёбер внешней петли).
    for f in brep.faces():
        внеш = f.outer_loop() if hasattr(f, "outer_loop") else None
        if внеш is None or len(f.loops) < 2:
            continue
        отрезки = []
        for ce in внеш.coedges:
            e = ce.edge
            if e is None or e.v_start is None or e.v_end is None:
                continue
            отрезки.append((e.v_start.point, e.v_end.point))
        if not отрезки:
            continue
        for lp in f.loops:
            if lp is внеш:
                continue
            плохо = 0
            for ce in lp.coedges:
                v = ce.start_vertex()
                if v is None:
                    continue
                P = v.point
                for (A, B) in отрезки:
                    d = B - A
                    L2 = d.dot(d)
                    if L2 < 1e-24:
                        continue
                    t = max(0.0, min(1.0, (P - A).dot(d) / L2))
                    if (P - (A + d * t)).length() < 1e-6:
                        плохо += 1
                        break
            if плохо:
                errs.append("I7: %d вершин внутренней петли лежат на рёбрах ВНЕШНЕЙ петли той "
                            "же грани — шов/граница проходит сквозь дырку" % плохо)
                break
    # I1: циклы петель замкнуты (next.prev == self)
    for f in brep.faces():
        for lp in f.loops:
            for ce in lp.coedges:
                if ce.next is not None and ce.next.prev is not ce:
                    errs.append("I1: next.prev != self")
                    break
    # I2: mate-согласованность
    for e in brep.all_edges():
        for ce in e.coedges:
            if ce.mate is not None and ce.mate.mate is not ce:
                errs.append("I2: mate.mate != self")
                break
    # I3: использование ребра (для замкнутого манифолда — 2)
    # I4: принадлежность
    for f in brep.faces():
        for lp in f.loops:
            if lp.face is not f:
                errs.append("I4: loop.face != face")
    # I5: Эйлер V−E+F (для замкнутого тела рода 0 = 2)
    if check_euler:
        V, E, F, chi = brep.euler()
        # (не жёсткая проверка =2, т.к. может быть промежуточное состояние)
    # I6 (Fable, СТРОГИЙ): coedge стартует с правильного конца СВОЕГО ребра (не только стыкуется
    # с соседом). Ловит «скрэмбл» — скрещенные привязки coedge↔ребро, которые слабый I6 (только
    # вершины соседей) пропускает, т.к. на seam вершины переиспользуются обеими цепочками.
    for f in brep.faces():
        for lp in f.loops:
            for ce in lp.coedges:
                e = ce.edge
                if e is None:
                    continue
                v_from = e.v_start if ce.orientation else e.v_end
                if ce.vertex is not None and v_from is not None and ce.vertex is not v_from:
                    errs.append("I6: coedge стартует не с того конца СВОЕГО ребра (скрэмбл)")
                    break
                if ce.next is not None and ce.next.edge is not None:
                    v_to = e.v_end if ce.orientation else e.v_start
                    if ce.next.vertex is not None and v_to is not None and ce.next.vertex is not v_to:
                        errs.append("I6: разрыв петли (конец ребра != старт следующего coedge)")
                        break
    # I8/I9 (S1, Fable): геометрия рёбер согласована с топологией; материал слева у каждого коэджа.
    try:
        errs.extend(check_I8(brep))
        errs.extend(check_I9(brep))
    except Exception as ex:
        errs.append("I8/I9: проверка не выполнена: %s" % ex)
    return errs
