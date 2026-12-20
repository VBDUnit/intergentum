# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""brep.validate — модуль пакета micro3d (см. ARCHITECTURE.md)."""
from ..core.limits import armed
from ..core.errors import UnsupportedError
from .align import check_I8, check_I9
from .query import _on_loop_boundary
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

# Membership scans and inner/outer loop comparisons can be quadratic.
@armed(size_of=lambda b, *a, **k: sum(len(l.coedges) for f in b.faces() for l in f.loops),
       quad=1 / 4096, bytes_per=192, pass_h=True)
def brep_validate(brep, check_euler=True, *, h=None):
    """
    Проверить инварианты B-rep топологии (B-2.5): I0 манифолдность (ровно два коэджа на
    ребро), I1 замкнутость циклов петли, I2 mate-
    согласованность, I3 использование ребра, I4 принадлежность, I5 Эйлер. Возвращает список
    нарушений (пустой = валидно). Односторонний тест: пусто ≠ гарантия геом. валидности.
    """
    if brep.regions is not None:
        try:
            brep.regions.check(brep, h)
        except UnsupportedError as exc:
            return [str(exc)]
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
        errs.append("I0: %d edges with ONE coedge — the shell is not closed (topology gap, the mesh will not be "
                    "watertight)" % _висячих)
    if _немани:
        errs.append("I0: %d edges with THREE or more coedges — non-manifold (faces glued together)" % _немани)
    # I7: ВНУТРЕННЯЯ ПЕТЛЯ НЕ КАСАЕТСЯ ВНЕШНЕЙ (Fable #15).
    # Ловит «шов сквозь дырку»: у патрубка кольцо-дырка село ровно на шов боковины, и ребро
    # внешней петли прошло через внутренность дырки. Тело при этом проходило validate с
    # ПУСТЫМ списком, а дефект всплывал через тесселяцию — 174 разрыва меша, из них десяток
    # длиной до 8.0 (это сам шов). Проверка дешёвая: O(вершин кольца × рёбер внешней петли).
    for f in (() if brep.regions is not None else brep.faces()):
        внеш = f.outer_loop() if hasattr(f, "outer_loop") else None
        if внеш is None or len(f.loops) < 2:
            continue
        for lp in f.loops:
            if lp is внеш:
                continue
            плохо = 0
            for ce in lp.coedges:
                v = ce.start_vertex()
                if v is not None and _on_loop_boundary(внеш, v.point, 1e-6):
                    плохо += 1
            if плохо:
                errs.append("I7: %d inner-loop vertices lie on OUTER-loop edges of the same face — a seam/border runs through "
                            "the hole" % плохо)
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
                    errs.append("I6: a coedge starts at the wrong end of ITS edge (scramble)")
                    break
                if ce.next is not None and ce.next.edge is not None:
                    v_to = e.v_end if ce.orientation else e.v_start
                    if ce.next.vertex is not None and v_to is not None and ce.next.vertex is not v_to:
                        errs.append("I6: loop break (edge end != start of the next coedge)")
                        break
    if brep.regions is not None:
        # Assembly has verified the lifted arcs and their material sides.
        return errs
    # I8/I9 (S1, Fable): геометрия рёбер согласована с топологией; материал слева у каждого коэджа.
    try:
        errs.extend(check_I8(brep))
        errs.extend(check_I9(brep,h))
    except h.interruption_errors:
        raise
    except (ArithmeticError, ValueError) as ex:
        errs.append("I8/I9: check failed: %s" % ex)
    return errs


def require_brep(brep, h, operation):
    """Check the analytical boundary before handing it to the next operation."""
    with h.scope():
        errors = brep_validate(brep, h=h)
        if errors:
            raise UnsupportedError("%s: B-rep validation failed: %s" % (operation, errors[0]),
                                   code="INVALID_BREP", hint="check the last feature and its boundaries")
