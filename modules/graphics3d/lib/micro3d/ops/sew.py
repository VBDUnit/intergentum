# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ops.sew — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..brep.euler import brep_split_edge
from ..brep.query import (_edge_geom)
from ..core.linalg import (_vec3c)


def _brep_sew_edges(e_keep, e_kill, tol=1e-5):
    """
    Сшить два граничных ребра (B-3.4, по Fable): перенести выживший coedge e_kill на e_keep,
    сделать mate-пару. Слияние совпадающих вершин — отдельным проходом _brep_weld_vertices после
    всех sew (ловушка №1). Возвращает True при успехе.
    """
    if not e_kill.coedges or not e_keep.coedges:
        return False
    ce_kill = e_kill.coedges[0]           # свободное ребро → единственный coedge
    ce_keep = e_keep.coedges[0]
    ce_kill.edge = e_keep
    e_keep.coedges.append(ce_kill)
    ce_keep.mate = ce_kill
    ce_kill.mate = ce_keep
    # Ориентация переносимого coedge — ПО ГЕОМЕТРИИ концов e_keep: рёбра двух тел, построенные
    # вдоль ОДНОЙ кривой (3.5.2-сегменты), со-направлены, и слепой флип даёт скрэмбл I6.
    if e_keep.v_start is e_keep.v_end or e_keep.v_start is None or e_keep.v_end is None:
        # ЗАМКНУТОЕ РЕБРО (S2, Fable): усыновлённый коэдж СОХРАНЯЕТ геометрическое направление
        # обхода: оно задано флагом относительно СВОЕЙ кривой (I8). Если смыслы кривых e_kill и
        # e_keep совпадают (касательные в общей точке сонаправлены) — флаг остаётся, иначе —
        # переворачивается. Прежнее «если равны — перевернуть» игнорировало смыслы кривых: кольцо
        # трубы получало обе окружности в одну сторону (полигон самоперекрывался, 62 граничных).
        # Пара при верных петлях получается разнонаправленной сама; если нет — это I9, не sew.
        same_sense = True
        try:
            ck, cl = e_keep.curve, e_kill.curve
            if ck is not None and cl is not None and e_keep.t0 is not None and e_kill.t0 is not None:
                tk = ck.tangent(float(e_keep.t0)); tl = cl.tangent(float(e_kill.t0))
                same_sense = tk.dot(tl) >= 0
        except Exception:
            same_sense = True
        if not same_sense:
            ce_kill.orientation = not ce_kill.orientation
    else:
        sv = ce_kill.vertex
        d_start = (sv.point - e_keep.v_start.point).length() if sv is not None else None
        d_end = (sv.point - e_keep.v_end.point).length() if sv is not None else None
        if d_start is not None and d_start < tol and not (d_end is not None and d_end < d_start):
            ce_kill.orientation = True
        elif d_end is not None and d_end < tol:
            ce_kill.orientation = False
        elif ce_kill.orientation == ce_keep.orientation:
            ce_kill.orientation = not ce_keep.orientation
    return True


def _brep_weld_vertices(brep, tol=1e-5):
    """
    Слить вершины с совпадающими координатами (B-3.4, ловушка №1 Fable). После sew вершины концов
    у разных тел — разные объекты с одинаковыми координатами. Обходит ВСЕ coedge, заменяет
    дубли-вершины на канонические (первую по каждой позиции). Возвращает число слитых.
    """
    canon = {}                              # round(координаты) → каноническая BVertex
    welded = 0
    all_ces = []
    for f in brep.faces():
        for lp in f.loops:
            for ce in lp.coedges:
                all_ces.append(ce)
    for ce in all_ces:
        v = ce.vertex
        if v is None:
            continue
        key = (round(v.point.x, 5), round(v.point.y, 5), round(v.point.z, 5))
        cv = canon.get(key)
        if cv is None:
            canon[key] = v
        elif cv is not v:
            ce.vertex = cv
            welded += 1
    # обновить v_start/v_end рёбер
    for e in brep.all_edges():
        for attr in ("v_start", "v_end"):
            v = getattr(e, attr)
            if v is not None:
                key = (round(v.point.x, 5), round(v.point.y, 5), round(v.point.z, 5))
                cv = canon.get(key)
                if cv is not None and cv is not v:
                    setattr(e, attr, cv)
    return welded


def _edges_coincident(e1, e2, tol=1e-5):
    """Совпадают ли два ребра геометрически. Планарные коники (окружность/эллипс) — центр +
    плоскость + размер + концы + СЕРЕДИНА ПО ПАРАМЕТРУ (различает две дуги между теми же
    концами; ревью Fable #2). Прочие (линии) — по совпадению концов."""
    c1, c2 = e1.curve, e2.curve
    if (c1 is not None and c2 is not None and hasattr(c1, "center") and hasattr(c2, "center")
            and hasattr(c1, "param_of_point") and hasattr(c2, "param_of_point")):
        # геометрия коники: центр совпал
        if (_vec3c(c1.center) - _vec3c(c2.center)).length() >= tol:
            return False
        # плоскость совпала (нормали ∥)
        n1 = _vec3c(c1.axis); n2 = _vec3c(c2.axis)
        if n1.cross(n2).length() >= tol:
            return False
        # размер: окружность → (r,r); эллипс → отсортированные полуоси (гасит swap u/v)
        def _sizes(c):
            su = getattr(c, "semi_u", None)
            if su is None:
                return (c.radius, c.radius)
            return tuple(sorted((c.semi_u, c.semi_v)))
        s1, s2 = _sizes(c1), _sizes(c2)
        if abs(s1[0] - s2[0]) >= tol or abs(s1[1] - s2[1]) >= tol:
            return False
        closed1 = e1.v_start is e1.v_end
        closed2 = e2.v_start is e2.v_end
        if closed1 and closed2:
            return True
        if closed1 != closed2:
            return False
        a0, a1 = e1.v_start.point, e1.v_end.point
        b0, b1 = e2.v_start.point, e2.v_end.point
        same = ((a0 - b0).length() < tol and (a1 - b1).length() < tol)
        swap = ((a0 - b1).length() < tol and (a1 - b0).length() < tol)
        if not (same or swap):
            return False
        # концы совпали — СЕРЕДИНА ПО ПАРАМЕТРУ (две дуги между теми же концами различаются серединой)
        def _mid(e):
            g = _edge_geom(e)
            if g is None or g[0] not in ("circle", "ellipse"):
                return None
            return g[1].point((g[2] + g[3]) / 2)
        m1 = _mid(e1); m2 = _mid(e2)
        if m1 is not None and m2 is not None:
            return (m1 - m2).length() < tol * 100 + 1e-4
        return True
    # прочие рёбра — по концам; для КРИВЫХ (маршированные IntersectionCurve и любые с
    # point()/t0/t1) — ещё и СЕРЕДИНА ПО ПАРАМЕТРУ (Fable #4): две половины ОДНОЙ замкнутой
    # петли имеют одинаковые оба конца, и по концам sew склеивал их друг с другом (одно ребро
    # дважды в петле, грань-мясо вырождалась → тримм-тест/ray-cast врали в дырке).
    a0, a1 = e1.v_start.point, e1.v_end.point
    b0, b1 = e2.v_start.point, e2.v_end.point
    same = ((a0 - b0).length() < tol and (a1 - b1).length() < tol)
    swap = ((a0 - b1).length() < tol and (a1 - b0).length() < tol)
    if not (same or swap):
        return False

    def _pmid(e):
        c = e.curve
        if c is None or not hasattr(c, "point") or hasattr(c, "direction"):
            return None                       # линия/None — концов достаточно
        if e.t0 is None or e.t1 is None:
            return None
        try:
            return c.point((e.t0 + e.t1) / 2.0)
        except Exception:
            return None
    m1 = _pmid(e1); m2 = _pmid(e2)
    if m1 is not None and m2 is not None:
        return (m1 - m2).length() < tol * 100 + 1e-4
    if m1 is None and m2 is None:
        return True                           # две прямые с общими концами — один отрезок
    # ПРЯМАЯ + КРИВАЯ с общими концами (S2, Fable): совпадают только если середина кривой
    # лежит на отрезке. Прежнее «концов достаточно» склеивало линию (пересечение двух плоскостей)
    # с ЭЛЛИПСОМ между теми же двумя вершинами (косой срез: клин с двумя вершинами, все рёбра —
    # между ними) → петли граней перепутывались, 3 граничных.
    mid = m1 if m1 is not None else m2
    d = a1 - a0
    L2 = d.dot(d)
    if L2 < 1e-24:
        return False
    t = (mid - a0).dot(d) / L2
    dist = ((mid - a0) - d * t).length()
    return dist < tol * 100 + 1e-4


def _split_free_edges_at_vertices(brep, tol=1e-4):
    """ПЕРЕД sew (S5, Fable): свободное ребро, на которое попадает ЧУЖАЯ вершина (внутри окна),
    расщепляется в ней. Обобщение «крестов с чужим швом» (для окружностей — #12) на любую
    кривую: у патрубка маршированное кольцо на A цельное, а на B оно разрезано швом B —
    без расщепления полилинии рёбер расходятся на 0.004 (3 граничных)."""
    changed = True
    rounds = 0
    while changed and rounds < 8:
        changed = False; rounds += 1
        free = [e for e in brep.all_edges() if len(e.coedges) == 1 and e.curve is not None
                and e.t0 is not None and e.t1 is not None]
        verts = list(brep.all_vertices())
        for e in free:
            c = e.curve
            pa, pb = e.v_start.point, e.v_end.point
            scale = max(1.0, pa.length(), pb.length())
            for v in verts:
                if v is e.v_start or v is e.v_end:
                    continue
                q = v.point
                if (q - pa).length() < tol * scale or (q - pb).length() < tol * scale:
                    continue
                try:
                    t = float(c.param_of_point(q))
                except Exception:
                    continue
                per = 2.0 * math.pi if type(c).__name__ in ("Circle", "Ellipse") else \
                    (1.0 if getattr(c, "_closed", False) else None)
                t0, t1 = float(e.t0), float(e.t1)
                if per:
                    while t < t0: t += per
                    while t >= t0 + per: t -= per
                if not (t0 + 1e-9 < t < t1 - 1e-9):
                    continue
                if (c.point(t) - q).length() > tol * scale:
                    continue
                brep_split_edge(e, (q.x, q.y, q.z))
                changed = True
                break
            if changed:
                break


def _brep_sew_coincident(brep, tol=1e-4):
    """Сшить все пары совпадающих свободных рёбер (общий merge, этап 3.5.1)."""
    _split_free_edges_at_vertices(brep, tol)
    free = [e for e in brep.all_edges() if len(e.coedges) == 1]
    used = set()
    for i in range(len(free)):
        if id(free[i]) in used:
            continue
        for j in range(i + 1, len(free)):
            if id(free[j]) in used:
                continue
            if _edges_coincident(free[i], free[j], tol):
                _brep_sew_edges(free[i], free[j])
                used.add(id(free[i])); used.add(id(free[j]))
                break
    return brep
