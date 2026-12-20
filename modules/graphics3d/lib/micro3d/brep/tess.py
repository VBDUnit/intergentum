# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""brep.tess — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.limits import _builder_h
from ..core.errors import MalformedError, EffortExhaustedError
from .monotone import triangulate_with_holes
from .section_tess import sample_regions
from ..geom.curve import CylinderSection
from .query import (_edge_geom, _face_normal_at, _loop_uv_polygon_spanfix, _point_in_trimmed_face, _surface_v_period)


# ─────────────────────────────────────────────────────────────────────────────
# B-3.6: Тесселяция trimmed-граней B-rep → треугольники (для рендера/экспорта).
# Плотность квадриков: ang_step (радианный шаг дуги) глобально в brep_tessellate
# или пер-грань атрибутом face.tess_ang_step.
# ─────────────────────────────────────────────────────────────────────────────

def _tess_dedup(poly, eps=1e-9):
    out = []
    for q in poly:
        if not out or abs(q[0] - out[-1][0]) > eps or abs(q[1] - out[-1][1]) > eps:
            out.append(q)
    while len(out) > 1 and abs(out[0][0] - out[-1][0]) <= eps and \
            abs(out[0][1] - out[-1][1]) <= eps:
        out.pop()
    return out


def _tess_area2(poly):
    s = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return s


def _tess_cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _tess_pt_in_tri(p, a, b, c, eps=1e-12):
    """СТРОГО внутри CCW-треугольника. Точки на границе НЕ блокируют ухо (Eberly):
    иначе коллинеарные цепочки развёрток (края лент!) блокируют все уши."""
    d1 = _tess_cross(a, b, p)
    d2 = _tess_cross(b, c, p)
    d3 = _tess_cross(c, a, p)
    return d1 > eps and d2 > eps and d3 > eps


def _tess_seg_isect(a, b, c, d, eps=1e-12):
    """Строгое пересечение отрезков ab и cd (без касаний концами)."""
    d1 = _tess_cross(c, d, a)
    d2 = _tess_cross(c, d, b)
    d3 = _tess_cross(a, b, c)
    d4 = _tess_cross(a, b, d)
    return ((d1 > eps and d2 < -eps) or (d1 < -eps and d2 > eps)) and \
           ((d3 > eps and d4 < -eps) or (d3 < -eps and d4 > eps))


def _tess_merge_holes(outer, holes):
    """Вшить дыры в внешний полигон мостами (для ear clipping). outer CCW, дыры CW."""
    poly = list(outer)
    for hole in holes:
        if len(hole) < 3:
            continue
        # мост: кратчайшая непересекающая пара (вершина дыры, вершина полигона)
        best = None
        for hi, hv in enumerate(hole):
            for pi, pv in enumerate(poly):
                d2 = (hv[0] - pv[0]) ** 2 + (hv[1] - pv[1]) ** 2
                if best is not None and d2 >= best[0]:
                    continue
                blocked = False
                for ring in [poly] + [hole]:
                    nn = len(ring)
                    for k in range(nn):
                        if _tess_seg_isect(hv, pv, ring[k], ring[(k + 1) % nn]):
                            blocked = True
                            break
                    if blocked:
                        break
                if not blocked:
                    best = (d2, hi, pi)
        if best is None:
            continue                                  # дыру не вшить — пропустить (деградация)
        _, hi, pi = best
        rot = hole[hi:] + hole[:hi]
        poly = poly[:pi + 1] + rot + [rot[0], poly[pi]] + poly[pi + 1:]
    return poly


def _tess_ear_clip(poly):
    """Ear clipping простого полигона (CCW) → список троек ИНДЕКСОВ вершин poly."""
    n = len(poly)
    if n < 3:
        return []
    idx = list(range(n))
    tris = []
    guard = 0
    while len(idx) > 3 and guard < 20000:
        guard += 1
        n0 = len(idx)
        ear_found = False
        for k in range(n0):
            i0, i1, i2 = idx[(k - 1) % n0], idx[k], idx[(k + 1) % n0]
            a, b, c = poly[i0], poly[i1], poly[i2]
            cr = _tess_cross(a, b, c)
            if cr <= 1e-14:
                continue                              # рефлексная/вырожденная вершина
            ok = True
            for j in idx:
                if j in (i0, i1, i2):
                    continue
                pj = poly[j]
                if _tess_pt_in_tri(pj, a, b, c):
                    ok = False
                    break
                # ГРАНИЧНАЯ ВЕРШИНА НА ДИАГОНАЛИ (a,c) (Fable #13): зарегистрированные точки
                # разрезов лежат на хордах → коллинеарные ряды; ухо, чья диагональ проходит через
                # такую вершину, «проглатывает» граничный сегмент, которого нет у соседа
                dx, dy = c[0] - a[0], c[1] - a[1]
                L2 = dx * dx + dy * dy
                if L2 > 0.0:
                    t = ((pj[0] - a[0]) * dx + (pj[1] - a[1]) * dy) / L2
                    if 1e-9 < t < 1.0 - 1e-9:
                        ex, ey = pj[0] - (a[0] + dx * t), pj[1] - (a[1] + dy * t)
                        if ex * ex + ey * ey <= 1e-18 * max(1.0, L2):
                            ok = False
                            break
            if ok:
                tris.append((i0, i1, i2))
                idx.pop(k)
                ear_found = True
                break
        if not ear_found:
            # дегенеративный остаток: форс-отрез наименее вырожденного угла (гарантия завершения)
            bk, bcr = 0, -1e30
            for k in range(len(idx)):
                i0, i1, i2 = idx[(k - 1) % len(idx)], idx[k], idx[(k + 1) % len(idx)]
                cr = _tess_cross(poly[i0], poly[i1], poly[i2])
                if cr > bcr:
                    bcr, bk = cr, k
            i0 = idx[(bk - 1) % len(idx)]
            i1 = idx[bk]
            i2 = idx[(bk + 1) % len(idx)]
            tris.append((i0, i1, i2))
            idx.pop(bk)
    if len(idx) == 3:
        if abs(_tess_cross(poly[idx[0]], poly[idx[1]], poly[idx[2]])) > 1e-14:
            tris.append((idx[0], idx[1], idx[2]))
    return tris


def _tess_clip_halfplane(poly, v0, keep_ge):
    """Sutherland–Hodgman: клиппинг полигона полуплоскостью v>=v0 (keep_ge) или v<=v0."""
    out = []
    n = len(poly)
    for i in range(n):
        A = poly[i]
        B = poly[(i + 1) % n]
        ina = (A[1] >= v0 - 1e-12) if keep_ge else (A[1] <= v0 + 1e-12)
        inb = (B[1] >= v0 - 1e-12) if keep_ge else (B[1] <= v0 + 1e-12)
        if ina:
            out.append(A)
        if ina != inb:
            t = (v0 - A[1]) / (B[1] - A[1])
            out.append((A[0] + t * (B[0] - A[0]), v0))
    return out


def _tess_trapezoids(rings, extra_cols=None):
    """
    Even-odd трапецеидация сканлайном по u (B-3.6): rings — контуры (outer+дыры, ориентация
    неважна). Колонки между соседними u-координатами вершин (+ extra_cols — дополнительные
    линии колонок, напр. сетка кривизны); в середине колонки рёбра, пересекающие её,
    сортируются по v; ПАРЫ (even-odd) → трапеции → треугольники.
    Никаких мостов: дыры и рассекающие вырезы обрабатываются чётностью автоматически.
    """
    us = sorted(set(q[0] for ring in rings for q in ring))
    if extra_cols and us:
        # СНАП колонок сетки к существующим вершинам (Fable #13): 2.6 и 2.5999999999999996 — две
        # колонки в 4e-16 друг от друга → слайвер + вершина, которой нет у соседа. Колонка через
        # вершину — это САМА вершина (её float), а не значение сетки.
        lo = us[0]; hi = us[-1]
        tol_c = 1e-9 * max(1.0, abs(lo), abs(hi))
        merged = list(us)
        for x in extra_cols:
            if not (lo < x < hi):
                continue
            if any(abs(x - u) <= tol_c for u in us):
                continue
            merged.append(x)
        us = sorted(merged)
    # склейка ulp-дублей и среди самих вершин (разные рёбра, одна линия)
    _us = []
    for x in us:
        if _us and abs(x - _us[-1]) <= 1e-9 * max(1.0, abs(x)):
            continue
        _us.append(x)
    us = _us
    tris = []
    for i in range(len(us) - 1):
        u1, u2 = us[i], us[i + 1]
        if u2 - u1 < 1e-12:
            continue
        um = (u1 + u2) * 0.5
        cuts = []
        for ring in rings:
            n = len(ring)
            for j in range(n):
                a = ring[j]
                b = ring[(j + 1) % n]
                du = b[0] - a[0]
                if abs(du) < 1e-12:
                    continue                          # вертикаль скана — граница колонок
                if not (min(a[0], b[0]) <= um <= max(a[0], b[0])):
                    continue
                t1 = (u1 - a[0]) / du
                t2 = (u2 - a[0]) / du
                tm = (um - a[0]) / du
                # ТОЧНЫЕ КОНЦЫ (Fable #13): линия колонки через вершину хорды даёт саму вершину,
                # а не a + (b−a)·1.0 (отличается на ulp → у соседа другая точка)
                def _v_at(t):
                    if t <= 1e-12:
                        return a[1]
                    if t >= 1.0 - 1e-12:
                        return b[1]
                    return a[1] + t * (b[1] - a[1])
                cuts.append((a[1] + tm * (b[1] - a[1]), _v_at(t1), _v_at(t2)))
        cuts.sort()
        for k in range(0, len(cuts) - 1, 2):
            lo = cuts[k]
            hi = cuts[k + 1]
            if hi[0] - lo[0] < 1e-12:
                continue
            q0 = (u1, lo[1]); q1 = (u2, lo[2]); q2 = (u2, hi[2]); q3 = (u1, hi[1])
            if abs(_tess_cross(q0, q1, q2)) > 1e-14:
                tris.append((q0, q1, q2))
            if abs(_tess_cross(q0, q2, q3)) > 1e-14:
                tris.append((q0, q2, q3))
    return tris


def _tess_refine_axis(tris, ang_step, axis=1, max_rounds=12, boundary=None):
    """Измельчение uv-треугольников по v (угол — кривизна): ребро с |Δv| > ang_step делится
    в середине, ОДИНАКОВО для обоих треугольников, разделяющих это ребро (ключ — пара точек).

    ВТОРОЙ ЗАПРЕТ (план Fable #12): ГРАНИЧНЫЕ рёбра НЕ ДЕЛЯТСЯ НИКОГДА. Прежний комментарий
    утверждал, что они и так ≤ ang_step «по сэмплингу», но это верно только при равномерной
    проекции: эллипс косого среза ложится в uv неравномерно, Δv между соседними точками
    превышает порог — и граница резалась там, где у соседней грани точек нет. Отсюда были
    68 разрывов на теле из трёх граней. Плотность границы задаёт ребро (по хордовому допуску
    СВОЕЙ кривой) и только оно.

    `boundary` — множество ключей граничных рёбер (пары uv-точек в каноническом порядке).
    """
    thr = 1.1 * ang_step
    bnd = boundary or frozenset()
    for _ in range(max_rounds):
        mids = {}
        for (a, b, c) in tris:
            for p, q in ((a, b), (b, c), (c, a)):
                if abs(p[axis] - q[axis]) > thr:
                    k = (p, q) if p <= q else (q, p)
                    if k in bnd:
                        continue                 # ГРАНИЦА — не трогаем
                    if k not in mids:
                        mids[k] = ((p[0] + q[0]) * 0.5, (p[1] + q[1]) * 0.5)
        if not mids or len(tris) > 200000:
            return tris
        out = []
        for (a, b, c) in tris:
            ring = []
            for p, q in ((a, b), (b, c), (c, a)):
                ring.append(p)
                k = (p, q) if p <= q else (q, p)
                if k in mids:
                    ring.append(mids[k])
            if len(ring) == 3:
                out.append((a, b, c))
            elif len(ring) == 4:
                # одна середина: веер ОТ НЕЁ (иначе (A, m_ab, B) вырожден — коллинеарен)
                orig = (a, b, c)
                shift = next((k for k in range(4) if ring[k] not in orig), None)
                if shift is None:
                    out.append((a, b, c)); continue
                r2 = ring[shift:] + ring[:shift]
                out.append((r2[0], r2[1], r2[2])); out.append((r2[0], r2[2], r2[3]))
            elif len(ring) == 5:
                # два ребра с серединами: повернуть кольцо так, чтобы оно начиналось с СЕРЕДИНЫ,
                # и веер от неё — все три треугольника невырождены (mab-B-mbc, mab-mbc-C, mab-C-A)
                orig = (a, b, c)
                shift = next((k for k in range(5) if ring[k] not in orig), None)
                if shift is None:
                    out.append((a, b, c)); continue
                r2 = ring[shift:] + ring[:shift]
                out.append((r2[0], r2[1], r2[2])); out.append((r2[0], r2[2], r2[3])); out.append((r2[0], r2[3], r2[4]))
            else:   # 6: все три ребра — 4 треугольника (середины m_ab, m_bc, m_ca)
                A, mab, B, mbc, C, mca = ring
                out.append((A, mab, mca)); out.append((mab, B, mbc)); out.append((mca, mbc, C)); out.append((mab, mbc, mca))
        tris = out
    return tris



def _tess_refine_v(tris, ang_step, max_rounds=12, boundary=None):
    return _tess_refine_axis(tris, ang_step, 1, max_rounds, boundary)

def _tess_face(face, ang_step=0.2, ctx=None, *, h=None):
    """Треугольники одной trimmed-грани: [(Vec3,Vec3,Vec3), ...].

    При переданном `ctx` (фазовая тесселяция, план Fable #12) границы берутся ИЗ ГОТОВЫХ
    полилиний рёбер — грань не сэмплирует их сама и не может добавить на границу ни одной
    вершины. Без `ctx` работает прежний путь (совместимость).
    """
    surf = face.surface
    _особая_грань = False
    if surf is None:
        return []
    outer = face.outer_loop()
    if outer is None or not outer.coedges:
        return []
    samples = max(8, int(round(2.0 * math.pi / max(1e-3, ang_step))))
    op = None
    uv3d = {}                                 # uv-вершина полигона → 3D-точка РЕБРА (Fable #13)
    if ctx is not None:
        пр = _project_loop(outer, surf, ctx)
        if пр is not None:
            for _q, _p in zip(пр[0], пр[1]):
                uv3d[_q] = _p
            # ОСОБАЯ ВЕРШИНА: соседние точки петли дают ОДНУ 3D-точку. Проверять надо ЗДЕСЬ,
            # до `_tess_dedup` — он убирает дубли по uv, и совпадение соседей теряется.
            _p3 = пр[1]
            for _i in range(len(_p3)):
                if (_p3[_i] - _p3[(_i + 1) % len(_p3)]).length() < 1e-9:
                    _особая_грань = True
                    break
            op = _tess_dedup(пр[0])
    if op is None:
        op = _tess_dedup(_loop_uv_polygon_spanfix(outer, surf, samples))
    if len(op) < 3:
        return []
    if _tess_area2(op) < 0:
        op.reverse()                                  # внешний → CCW
    holes = []
    for lp in face.loops:
        if lp is outer or not lp.coedges:
            continue
        hp = None
        if ctx is not None:
            пр = _project_loop(lp, surf, ctx)
            if пр is not None:
                for _q, _p in zip(пр[0], пр[1]):
                    uv3d[_q] = _p
                hp = _tess_dedup(пр[0])
        if hp is None:
            hp = _tess_dedup(_loop_uv_polygon_spanfix(lp, surf, samples))
        if len(hp) < 3:
            continue
        if _tess_area2(hp) > 0:
            hp.reverse()                              # дыра → CW
        # дыру на периодической поверхности сдвинуть в окно внешнего полигона
        per = None
        try:
            per = _surface_v_period(surf)
        except Exception:
            per = None
        if per:
            vmin = min(q[1] for q in op)
            vmax = max(q[1] for q in op)
            hc = sum(q[1] for q in hp) / len(hp)
            # Lift UV and the corresponding edge sample together. Looking up
            # (v + period) - period in a float-keyed map loses shared points.
            shift = 0.
            if hc < vmin - 1e-9:
                shift = math.ceil((vmin-1e-9-hc)/per)*per
            elif hc > vmax + 1e-9:
                shift = -math.ceil((hc-vmax-1e-9)/per)*per
            if shift:
                moved = [(u,v+shift) for u,v in hp]
                uv3d.update({q:uv3d[p] for p,q in zip(hp,moved) if p in uv3d})
                hp = moved
        holes.append(hp)
    periodic = False
    try:
        periodic = bool(_surface_v_period(surf))
    except Exception:
        periodic = False
    tris_uv = []
    if periodic:
        # ПЕРИОДИЧЕСКАЯ ГРАНЬ — скан ПО V (Fable #10). Скан по u делал обод (u=const) «вертикалью»,
        # которую трапеции игнорируют: обод собирался из кусков между линиями сетки МИМО сэмплов,
        # и отрезок (V_k, V_k+1) срезал угол при сэмпле A — не лежал ни на одной хорде, крышка
        # его не могла сшить. При скане по v колонки идут по v-координатам ВСЕХ вершин (сэмплы
        # обода, эллипса, колец) + сетка кривизны k·ang_step; стороны трапеций ложатся ровно на
        # хорды между сэмплами, а разрезы сеткой — на хорды (to3d ниже) → сшиваются.
        vmin = min(q[1] for q in op); vmax = max(q[1] for q in op)
        k0 = int(math.floor(vmin / ang_step)); k1 = int(math.ceil(vmax / ang_step))
        grid = [k * ang_step for k in range(k0, k1 + 1)]
        sw = [[(q[1], q[0]) for q in ring] for ring in [op] + holes]
        # ЗАЛИВКА — МОНОТОННОЕ РАЗБИЕНИЕ (Fable #17, де Берг гл.3). Диагонали проводятся
        # ТОЛЬКО между существующими вершинами, поэтому «грань не добавляет вершин на границу»
        # выполняется ПО ПОСТРОЕНИЮ, а не компенсируется глобальной сшивкой. Заменяет разом
        # трапеции, полосы и клип: те методы на грани с несколькими петлями давали кусок,
        # который уже не простой полигон, и ear clip на нём ломался (замер: 1011/208).
        tris_sw = None
        tris_uv = None
        if MONOTONE_FILL:
            FILL_STATS["monotone"] += 1
            tris_uv = triangulate_with_holes([op] + holes, h=h)
        if tris_uv is None:
            FILL_STATS["fallback"] += 1      # монотонная не справилась — считаем (гейт «0»)
            if STRIP_FILL is True:
                tris_uv = _tess_strips([op] + holes, grid)
            else:
                tris_sw = _tess_trapezoids(sw, extra_cols=grid)
                tris_uv = [((a[1], a[0]), (b[1], b[0]), (c[1], c[0])) for (a, b, c) in tris_sw]
        # СФЕРА кривая и по u (широта): скан по v даёт трапеции от полюса до полюса; измельчаем
        # ВНУТРЕННИЕ рёбра по u до ang_step (Fable #14). Границы (меридианы) уже с шагом ang_step.
        if type(surf).__name__ == "SphereSurface":
            tris_uv = _tess_refine_axis(tris_uv, ang_step, 0)
        # СНАП вершин заливки к вершинам полигона (Fable #13): колонка через вершину другого ребра
        # отличается от этой вершины на ulp (0.8000000000000003 vs 0.7999999999999998) — кортеж
        # не совпадает, uv→3D не находит, точка уезжает на поверхность. Снапим по uv в 1e-9.
        _pv = set(q for ring in [op] + holes for q in ring)
        _scale = max(1.0, max(abs(q[0]) for q in _pv), max(abs(q[1]) for q in _pv))
        _tolp = 1e-9 * _scale
        _snap_cache = {}

        def _snap(pt):
            if pt in _pv:
                return pt
            if pt in _snap_cache:
                return _snap_cache[pt]
            best = pt
            for q in _pv:
                if abs(q[0] - pt[0]) <= _tolp and abs(q[1] - pt[1]) <= _tolp:
                    best = q
                    break
            _snap_cache[pt] = best
            return best
        tris_uv = [(_snap(a), _snap(b), _snap(c)) for (a, b, c) in tris_uv]
        tris_uv = [t for t in tris_uv if not (t[0] == t[1] or t[1] == t[2] or t[0] == t[2])]
    else:
        # ПЛОСКОСТЬ: ear clipping с вшитыми дырами (Fable #10). Трапецеидация вела горизонтали
        # через КАЖДУЮ вершину каждого кольца насквозь: трапеции слева и справа от дырки делили
        # линию в разных точках → T-вершины → сотни граничных рёбер на крышке с отверстиями
        # (то, что Дмитрий видел как «линии от края через отверстия»). Ear clip рождает
        # только вершины контура → шов согласован по построению.
        # ПЛОСКИЕ ГРАНИ — тоже монотонным разбиением: путь заливки должен быть ОДИН.
        # Ear clip с мостами (`_tess_merge_holes`) работал, но у него свои пределы (мосты
        # между дырками, коллинеарные ряды) и своя ветка fallback — то есть три алгоритма на
        # два случая. Монотонное разбиение покрывает оба и не добавляет вершин по построению.
        tris_uv = None
        if MONOTONE_FILL:
            FILL_STATS["monotone"] += 1
            tris_uv = triangulate_with_holes([op] + holes, h=h)
        if not tris_uv:
            FILL_STATS["fallback"] += 1
            merged = _tess_merge_holes(op, holes) if holes else list(op)
            idx = _tess_ear_clip(merged)
            ok = bool(idx) and all(abs(_tess_cross(merged[a], merged[b], merged[c])) > 1e-14
                                   for (a, b, c) in idx)
            if ok:
                tris_uv = [(merged[a], merged[b], merged[c]) for (a, b, c) in idx]
            else:
                tris_uv = _tess_trapezoids([op] + holes)
    # 3D: вершины полигона и внутренние точки — на поверхность (unproject); точки НА ГРАНИЧНОМ
    # ребре полигона (рождены клипом/трапециями) — линейно на 3D-ХОРДУ этого ребра.
    bsegs = []
    for ring in [op] + holes:
        n_ = len(ring)
        for ii in range(n_):
            pu, qu = ring[ii], ring[(ii + 1) % n_]
            try:
                P3 = surf.unproject(pu[0], pu[1]); Q3 = surf.unproject(qu[0], qu[1])
            except Exception:
                continue
            bsegs.append((pu, qu, P3, Q3))
    poly_pts = set(q for ring in [op] + holes for q in ring)
    cache = {}

    def to3d(pt):
        if pt in cache:
            return cache[pt]
        if pt in uv3d and uv3d[pt] is not None:
            cache[pt] = uv3d[pt]              # вершина границы — 3D-точка ребра, ТОЧНО, а не
            return uv3d[pt]                   # unproject(uv) (та кладёт точку хорды на поверхность)
        res = None
        if pt not in poly_pts:
            for (pu, qu, P3, Q3) in bsegs:
                du, dv = qu[0] - pu[0], qu[1] - pu[1]
                L2 = du * du + dv * dv
                if L2 < 1e-24:
                    continue
                t = ((pt[0] - pu[0]) * du + (pt[1] - pu[1]) * dv) / L2
                if t <= 1e-9 or t >= 1.0 - 1e-9:
                    continue
                ex, ey = pt[0] - (pu[0] + du * t), pt[1] - (pu[1] + dv * t)
                if ex * ex + ey * ey < 1e-18 * max(1.0, L2):
                    res = P3 + (Q3 - P3) * t
                    break
        if res is None:
            res = surf.unproject(pt[0], pt[1])
        cache[pt] = res
        return res

    out = []
    # ФИЛЬТР ВЫРОЖДЕННЫХ — по ОТНОСИТЕЛЬНОЙ 3D-площади (Fable #17): абсолютный порог ломал
    # плиту с потаями (выбрасывал нужные треугольники в узких местах у цековки).
    сырые = []
    for (pa, pb, pc) in tris_uv:
        try:
            A = to3d(pa)
            B = to3d(pb)
            C = to3d(pc)
        except Exception:
            continue
        cr = (B - A).cross(C - A)
        la, lb = (B - A).length(), (C - A).length()
        if cr.length() < 1e-9 * max(1e-30, la * lb):
            continue                      # вырожден в 3D (в uv нормальный) — две точки в полюсе
        сырые.append((A, B, C, cr))
    if not сырые:
        return []
    # ОРИЕНТАЦИЯ — ОДНИМ БИТОМ НА ГРАНЬ (Fable #17). Знак отображения uv→3D постоянен по грани,
    # поэтому определяем его РАЗ на самом КРУПНОМ треугольнике и разворачиваем все одинаково.
    # Per-triangle проверка разворачивала slivers по шуму: у сферы 8 вывернутых из 5120,
    # площадь ~1e-4 при средней 5.5e-3, все у полюсов.
    крупный = max(сырые, key=lambda q: q[3].length())
    развернуть = False
    try:
        A0, B0, C0, cr0 = крупный
        n0 = _face_normal_at(face, (A0 + B0 + C0) * (1.0 / 3.0))
        развернуть = cr0.dot(n0) < 0
    except Exception:
        развернуть = False
    # ГИБРИД (замер CAD-48): у сферы знак отображения uv→3D непостоянен по грани, и один бит
    # оставляет 62 вывернутых. Но у ТОНКИХ треугольников собственный кросс — шум, им бит нужен.
    # Поэтому: треугольник с хорошей формой (площадь заметна относительно сторон) ориентируется
    # ПО СЕБЕ, тонкий — по биту грани.
    for (A, B, C, cr) in сырые:
        # NB (CAD-59): пробовал критерий «надёжность знака» — доверять собственному кроссу
        # только при |cos(cross, normal)| > 0.5. Получился РАЗМЕН: у сферы вывернутых стало 40
        # вместо 10, зато объём +1.83 % вместо +5.33 %. Ни один вариант не лучше по обоим,
        # поэтому оставлен прежний (меньше вывернутых — важнее для рендера и для гейта).
        качество = cr.length() / max(1e-30, (B - A).length() * (C - A).length())
        свой = None
        if качество > 1e-3:
            try:
                n = _face_normal_at(face, (A + B + C) * (1.0 / 3.0))
                свой = cr.dot(n) < 0
            except Exception:
                свой = None
        флип = развернуть if свой is None else свой
        out.append((A, C, B) if флип else (A, B, C))
    return out


STITCH_STATS = {"calls": 0, "splits": 0}
FILL_STATS = {"monotone": 0, "fallback": 0}


def _stitch_tjunctions(tris, rel_eps=1e-7, max_rounds=10, *, owners=None, h=None):
    """Сшивка T-вершин (Fable #10): вершина, лежащая НА ребре чужого треугольника (не в его
    концах), расщепляет это ребро — треугольник делится веером. Источник T-вершин —
    трапецеидация внутри полос: скан по u режет линию стыка соседних полос в u-координатах
    вершин СВОЕЙ полосы. Полосование нужно (кривизна), поэтому чиним результат, а не метод.
    Линии стыка — образующие (прямые в 3D), «лежит на ребре» проверяется точно. Работает только
    с граничными рёбрами (count == 1): для герметичного тела их ноль и проход пуст."""
    def key(p, eps):
        return (round(p.x / eps), round(p.y / eps), round(p.z / eps))
    STITCH_STATS["calls"] += 1
    h = _builder_h(h)
    h.stress()
    for _ in range(max_rounds):
        h.stress_amount(len(tris)/32)
        h.charge(len(tris)*1024)
        if not tris:
            return tris
        xs = [q.x for t in tris for q in t]; ys = [q.y for t in tris for q in t]; zs = [q.z for t in tris for q in t]
        L = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), 1e-12)
        eps = rel_eps * L
        cnt = {}
        for (a, b, c) in tris:
            for p, q in ((a, b), (b, c), (c, a)):
                k = tuple(sorted((key(p, eps), key(q, eps))))
                cnt[k] = cnt.get(k, 0) + 1
        bnd = [k for k, v in cnt.items() if v == 1]
        if not bnd:
            return tris
        verts = {}
        for t in tris:
            for q in t:
                verts.setdefault(key(q, eps), q)
        vitems = list(verts.items())
        splits = {}
        h.stress_amount(len(bnd)*len(vitems)/128)
        for k in bnd:
            (ka, kb) = k
            A = verts[ka]; B = verts[kb]
            AB = B - A; L2 = AB.dot(AB)
            if L2 < eps * eps:
                continue
            lo = (min(A.x, B.x) - eps, min(A.y, B.y) - eps, min(A.z, B.z) - eps)
            hi = (max(A.x, B.x) + eps, max(A.y, B.y) + eps, max(A.z, B.z) + eps)
            found = []
            for kv, V in vitems:
                if kv == ka or kv == kb:
                    continue
                if V.x < lo[0] or V.x > hi[0] or V.y < lo[1] or V.y > hi[1] or V.z < lo[2] or V.z > hi[2]:
                    continue
                AV = V - A
                t = AV.dot(AB) / L2
                if t <= 1e-9 or t >= 1.0 - 1e-9:
                    continue
                d = AV - AB * t
                if d.dot(d) < eps * eps:
                    found.append((t, V))
            if found:
                found.sort(key=lambda x: x[0])
                splits[k] = found
        if not splits:
            return tris
        # расщепление ПО ОДНОЙ ТОЧКЕ: (P,Q,R) + V на PQ → (P,V,R), (V,Q,R). Всегда невырождено,
        # под-рёбра (P,V),(V,Q) наследуют оставшиеся точки по параметру. (Веер от вершины,
        # лежащей на разрезанном ребре, давал коллинеарные треугольники — граничных рёбер
        # становилось больше, а не меньше.)
        def ekey(p, q):
            return tuple(sorted((key(p, eps), key(q, eps))))
        pending = {}
        for k, lst in splits.items():
            pending[k] = [V for (_, V) in lst]      # отсортированы от verts[ka] к verts[kb]
        work = list(tris)
        source = list(owners) if owners is not None else []
        children = []
        out = []
        guard = 0
        while work and guard < 10 * len(tris) + 100000:
            guard += 1
            a, b, c = work.pop()
            if owners is not None:
                owner = source.pop()
            done = True
            for (P, Q, R) in ((a, b, c), (b, c, a), (c, a, b)):
                k = ekey(P, Q)
                lst = pending.get(k)
                if not lst:
                    continue
                ka, kb = k
                # порядок точек вдоль P→Q
                seq = lst if key(P, eps) == ka else list(reversed(lst))
                V = seq[0]
                h.stress()
                h.stress_amount(len(seq)/64)
                h.charge(240 + len(seq)*8)
                rest = seq[1:]
                del pending[k]
                if rest:
                    # оставшиеся точки лежат на (V,Q)
                    kk = ekey(V, Q)
                    pending[kk] = rest if key(V, eps) == kk[0] else list(reversed(rest))
                if owners is not None:
                    source.extend((owner, owner))
                work.append((P, V, R)); work.append((V, Q, R))
                STITCH_STATS["splits"] += 1   # гейт «0 срабатываний» (Fable #17)
                done = False
                break
            if done:
                out.append((a, b, c))
                if owners is not None:
                    children.append(owner)
        if work:
            raise MalformedError("tessellation: unresolved edge subdivision")
        if owners is not None:
            owners[:] = children
        tris = out
    return tris


# Заливка периодических граней. "boundary" — колонки = вершины ВНЕШНЕЙ петли + экстремумы
# колец по v, БЕЗ сетки кривизны. Тогда ни одна колонка не режет граничный сегмент (она в его
# конце) — второй запрет плана Fable #12 («грань не добавляет вершин на границу») соблюдён ПО
# ПОСТРОЕНИЮ, а не компенсируется глобальной сшивкой постфактум.
# Замер инварианта Ф5 (лишних/недостаёт граничных сегментов) до и после:
#   трапеции:  цилиндр 120/60 · конус 60/30 · патрубок 1106/324 · тройник 556/248
#   boundary:  все примитивы 0/0 · патрубок 331/90 · тройник 67/3
# Разрывы меша: патрубок 174 → 121, тройник 40 → 43, всё остальное 0 → 0.
# ⏸ "boundary" (колонки = граница) даёт инвариант Ф5 = 0/0 на всех примитивах и патрубок
# 174 → 121, но у сферы порождает 8 тонких вывернутых треугольников у полюсов. Исключение
# ПОЛЮСНЫХ колонок сферу лечит, но убивает её заливку целиком (0 треугольников) и рвёт конус
# (4 ребра): без колонки у полюса полоса не замыкается. Нужен веер к особой вершине как
# ОТДЕЛЬНЫЙ случай, а не исключение колонки. Замеры — в журнале CAD-40…42.
MONOTONE_FILL = True     # монотонное разбиение (Fable #17) — основной путь заливки
STRIP_FILL = "boundary"
REGISTER_CUTS = False    # Fable #13: регистрация колонок между гранями каскадирует (63→70420 точек
                         # за 4 раунда на тройнике). Рёбра остаются владельцами (фаза 1), разрезы
                         # граней ложатся НА 3D-ХОРДЫ, стык доводит точная сшивка T-вершин.


def _prepare_ctx(brep, ang_step):
    """Фазы 1(–3) плана (Fable #12/#13): полилинии рёбер — единый владелец границы.
    Регистрация разрезов (фаза 2) отключена: см. REGISTER_CUTS."""
    ctx = TessContext(ang_step).build_edges(brep)
    for _round in range(6 if REGISTER_CUTS else 0):
        for f in brep.faces():
            if f.surface is None:
                continue
            register_grid_cuts(f, ctx, getattr(f, "tess_ang_step", None) or ang_step)
        changed = False
        for pl in ctx.edges.values():
            if pl.merge():
                changed = True
        if not changed:
            break
    return ctx


#: Классы поверхностей по МАСШТАБУ тесселяции от числа сегментов n (грубо, в сторону опасности).
#: Не бухгалтерия, а самый дешёвый показатель масштаба (канон §3): тип грани виден сразу.
#: Плоскость — по контуру, от n не зависит; цилиндр/конус — одна развёртка по окружности ~n;
#: сфера/тор — сетка по двум угловым направлениям ~n².
_TESS_SCALE_N1 = ("CylinderSurface", "ConeSurface")
_TESS_SCALE_N2 = ("SphereSurface", "TorusSurface")


def _fear_tessellation(h, brep, ang_step):
    """Испугаться тесселяции ДО работы (канон §5), по прикидке от шага.

    ВРАЖДЕБНЫЙ ВХОД — `ang_step`: крошечный шаг = миллиарды сегментов на окружность, а время
    растёт линейно по их числу (замер: 0.01 → 0.11 → 1.18 с на каждое деление шага на 10).

    КАЛИБРОВКА (метод §10, не число с потолка):
      типично          ang_step 0.2   ~32 сегмента на круг  (предпросмотр, экспорт)
      тяжело-честно    ang_step 0.01  ~630                  (рендер крупно, STL для печати,
                                                             деталь на ~500 граней)
      ×10 = точка      ang_step 0.001 ~6300
    Формула ПО КЛАССУ поверхности, потому что n² для цилиндра душит честного (Случай C):
    деталь на 90 цилиндров с шагом 0.01 по «F·n²» требовала бы ~40 ГБ кортизола — ложный отказ.
      цилиндр/конус (~n)  честно — даром; точка — даром (реально дёшев); абсурд — кортизол.
      сфера (~n²)         честно — ~250к серотонина; точка — ~50 % серотонина (кусает);
                          абсурд — серотонин насмерть.
    Кортизол НЕ отпускается: треугольники — результат, он живёт дальше.
    """
    h.stress()                                         # §1 пол + §2 упорство
    step = float(ang_step)
    if not (step > 0.0) or step != step or step == float("inf"):
        # битый вход, НЕ гормон (§28: «вход битый» отличим от «бомба»)
        raise MalformedError("ang_step must be a finite positive number, given %r"
                             % (ang_step,))
    # худший шаг по граням (face.tess_ang_step может быть мельче общего) — в сторону опасности
    k1 = 0
    k2 = 0
    for f in brep.faces():
        s = getattr(f, "tess_ang_step", None)
        if s is not None:
            try:
                s = float(s)
            except (TypeError, ValueError):
                raise MalformedError("face.tess_ang_step is not a number: %r" % (s,))
            if not (s > 0.0) or s != s:
                raise MalformedError("face.tess_ang_step must be > 0, given %r" % (s,))
            if s < step:
                step = s
        kind = type(f.surface).__name__ if f.surface is not None else ""
        if kind in _TESS_SCALE_N1:
            k1 += 1
            for loop in f.loops:
                h.stress_amount(1+len(loop.coedges)/8)
                for ce in loop.coedges:
                    if ce.edge is not None and isinstance(ce.edge.curve,CylinderSection):
                        k1 += (ce.edge.t1-ce.edge.t0)*2/math.tau
        elif kind in _TESS_SCALE_N2:
            k2 += 1
    n = 2.0 * math.pi / step                           # float: абсурдный шаг даёт inf → паника
    # §3: списал → чек, раздельно; stress_amount сам ловит inf/NaN (§14 страж)
    h.stress_amount(k1 * n / 8.0)                      # дискретизация развёрток ~n
    h.stress_amount(k2 * n * n / 16.0)                 # сетки сфер ~n²
    # кортизол ДО выделения (§16), по классу; ~256 байт на треугольник (3×Vec3 + tuple),
    # округлено вверх — перебдеть дёшево (§4)
    h.charge(_ceil_int(k1 * n * 4.0 * 256.0))
    h.charge(_ceil_int(k2 * n * n * 256.0))


def _ceil_int(x):
    """Вверх до int для кортизола; inf/NaN — паника защиты учёта (§14)."""
    if x != x or x == float("inf"):
        raise EffortExhaustedError("tessellation memory estimate failed (inf/NaN)")
    xi = int(x)
    return xi + 1 if x > xi else xi


def brep_tessellate(brep, ang_step=0.2, ctx=None, h=None):
    """
    Тесселяция всех trimmed-граней тела → список треугольников [(Vec3,Vec3,Vec3), ...].
    ang_step — радианный шаг дискретизации дуг/квадриков (0.2 ≈ 32 сегмента на круг).
    Пер-грань переопределение: face.tess_ang_step.

    `h` — существо процесса (канон §8). Не передано — вызов сам себе процесс (§20).
    """
    h = _builder_h(h)
    if brep.regions is not None:
        return [tri for _,tri,_ in sample_regions(brep,ang_step,h)]
    _fear_tessellation(h, brep, ang_step)              # §5: испугаться ДО работы
    if ctx is None:
        ctx = _prepare_ctx(brep, ang_step)
    tris = []
    for f in brep.faces():
        if f.surface is None:
            continue
        h.stress()                                     # §22: батч = грань, пол за каждую
        step = getattr(f, "tess_ang_step", None) or ang_step
        tris.extend(_tess_face(f, step, ctx, h=h))
    return _stitch_tjunctions(tris, h=h)


def brep_edge_polylines(brep, ang_step=0.2, h=None):
    """
    Полилинии рёбер тела для wireframe/feature-линий: [(Vec3,Vec3), ...] сегменты.
    Дуги — ДУГО-ОСОЗНАННО по окну [t0..t1] (полный круг только у реально замкнутых рёбер);
    прямые — по вершинам. ang_step — радианный шаг дуг (как в brep_tessellate).

    Прежде шаг зажимался ЖЁСТКИМ КАПОМ `max(1e-3, ang_step)` — канон §6: захотелось капа —
    99.9999 % надо лучше подобрать формулу. Кап молча менял смысл параметра (просили 1e-5 —
    получили 1e-3) и не защищал от главного: числа рёбер. Теперь — страх ДО работы по прикидке
    «рёбра × сегменты», а шаг уважается как есть.
    """
    h = _builder_h(h)
    h.stress()                                         # §1 пол + §2 упорство
    step = float(ang_step)
    if not (step > 0.0) or step != step or step == float("inf"):
        raise MalformedError("ang_step must be a finite positive number, given %r"
                             % (ang_step,))
    if brep.regions is not None:
        return sample_regions(brep, step, h, wire=True)
    n_edges = 0
    for _e in brep.all_edges():
        n_edges += 1
    n = 2.0 * math.pi / step
    # линии рёбер — ~n сегментов на ребро; ~96 байт на пару точек (tuple из 2 Vec3), вверх
    h.stress_amount(n_edges * n / 64.0)
    h.charge(_ceil_int(n_edges * n * 96.0))
    segs = []
    for e in brep.all_edges():
        g = _edge_geom(e)
        if g is None:
            if e.v_start is not None and e.v_end is not None:
                segs.append((e.v_start.point, e.v_end.point))
            continue
        if g[0] == "circle":
            c, t0g, t1g, closed = g[1], g[2], g[3], g[4]
            span = (2.0 * math.pi) if closed else (t1g - t0g)
            n = max(4, int(math.ceil(abs(span) / step)))   # шаг уважается (кап снят)
            prev = None
            for i in range(n + 1):
                t = t0g + span * i / n
                p = c.point(t)
                if prev is not None:
                    segs.append((prev, p))
                prev = p
        else:
            if e.v_start is not None and e.v_end is not None:
                segs.append((e.v_start.point, e.v_end.point))
    return segs

def brep_tessellate_with_normals(brep, ang_step=0.2, ctx=None, h=None):
    """Тесселяция с аналитическими нормалями: [(треугольник, (n0, n1, n2)), ...]. См.
    `brep_tessellate_faces` — то же с гранью-владельцем каждого треугольника."""
    return [(tri, ns) for (_f, tri, ns) in brep_tessellate_faces(brep, ang_step, ctx, h=h)]


def brep_tessellate_faces(brep, ang_step=0.2, ctx=None, h=None):
    """Тесселяция с ГРАНЬЮ-ВЛАДЕЛЬЦЕМ и АНАЛИТИЧЕСКИМИ нормалями: [(грань, треугольник,
    (n0, n1, n2)), ...]. Владелец нужен рендеру (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §3.2): по нему
    треугольник знает свою грань — её имя, id и поверхность (для UV).

    `brep_tessellate` отдаёт только точки, и потребитель считает нормали ПО ТРЕУГОЛЬНИКАМ —
    из-за этого цилиндр выглядит гранёным, а детектор острых кромок (edges="hard") видит
    ложные рёбра между сегментами аппроксимации. Нормаль берём из САМОЙ ПОВЕРХНОСТИ грани:
    на плоскости она постоянна (грань останется плоской), на цилиндре/конусе/сфере — радиальна
    (грань станет гладкой), и никакие пороги подбирать не нужно.
    """
    # ФАЗЫ 1–3 к этому пути НЕ подключены: см. журнал ЭТАП CAD-27/28 — существующая заливка
    # (трапеции по сетке) требует РАВНОМЕРНОЙ границы, а фазы дают неравномерную. Механика фаз
    # готова и проверена отдельно (test_tess_phases), включается вместе с новой заливкой.
    # Сшивка T-вершин — ПО ВСЕМУ ТЕЛУ (стыки полос внутри грани и стыки соседних граней), потом
    # нормали — аналитические, по грани-владельцу вершины (Fable #10).
    h = _builder_h(h)                                  # §8/§20: процесс или свой
    if brep.regions is not None:
        return sample_regions(brep, ang_step, h)
    _fear_tessellation(h, brep, ang_step)              # §5: испугаться ДО работы
    if ctx is None:
        ctx = _prepare_ctx(brep, ang_step)
    owners = []
    all_tris = []
    for f in brep.faces():
        if f.surface is None:
            continue
        step = getattr(f, "tess_ang_step", None) or ang_step
        ft = _tess_face(f, step, ctx, h=h)
        h.stress()
        h.stress_amount(len(ft)/64)
        h.charge(len(ft)*32)
        owners.extend([f]*len(ft))
        all_tris.extend(ft)
    # Subdivision inherits the owner even where several trimmed faces share a surface.
    all_tris = _stitch_tjunctions(all_tris, owners=owners, h=h)
    out = []
    for f,tri in zip(owners, all_tris, strict=True):
        ns = []
        for v in tri:
            try:
                n = _face_normal_at(f, v)
            except Exception:
                n = None
            if n is None:
                a, b, c = tri
                n = (b - a).cross(c - a)
            nl = n.length()
            ns.append(n * (1.0 / nl) if nl > 1e-12 else Vec3(0.0, 0.0, 1.0))
        out.append((f, tri, tuple(ns)))
    return out

# ─────────────────────────────────────────────────────────────────────────────
# ФАЗЫ ТЕССЕЛЯЦИИ (план Fable #12). Два запрета, на которых всё держится:
#   1. Ребро дискретизируется ОДИН раз — владелец точек ребро, а не грань.
#   2. Грань НЕ ИМЕЕТ ПРАВА добавлять вершины на границу. Ни одной.
# Второй запрет и есть то, чего не хватало: раньше грань при заливке резала граничные хорды
# там, где у соседа точек нет (косой срез: 68 разрывов на эллипсе при полностью согласованной
# кривой). Теперь линии заливки регистрируют свои разрезы НА РЕБРЕ до того, как хоть одна
# грань триангулируется, поэтому расхождение невозможно ПО ПОСТРОЕНИЮ.
# ─────────────────────────────────────────────────────────────────────────────


class EdgePolyline:
    """Дискретизация ОДНОГО ребра: 3D-точки и их параметры вдоль кривой (t0→t1).

    Хранится в контексте прохода, НЕ в `BEdge`. После merge() каждая точка помечена: сэмпл кривой
    (ref=None) или точка-разрез НА ХОРДЕ между базовыми сэмплами i,i+1 в доле k (ref=(i,k)).
    Грани получают uv точки-разреза ЛЕРПОМ uv соседних сэмплов в той же доле k — не проекцией:
    проекция 3D-точки хорды на цилиндр даёт v ≠ линии колонки (на R=60 ≈ 2e-5 рад), и колонка
    режет хорду второй раз (Fable #13, эксперимент A).
    """

    __slots__ = ("edge", "points", "params", "ref", "base_points", "base_params", "_extra")

    def __init__(self, edge, points, params):
        self.edge = edge
        self.base_points = list(points)
        self.base_params = list(params)
        self.points = list(points)
        self.params = list(params)
        self.ref = [None] * len(self.points)
        self._extra = []                     # запросы граней (фаза 2), сливаются в фазе 3

    def request(self, t, point=None):
        """Фаза 2: грань регистрирует точку разреза на этом ребре (по параметру)."""
        self._extra.append((float(t), point))

    def _locate(self, t):
        ps = self.base_params
        for i in range(len(ps) - 1):
            a, b = ps[i], ps[i + 1]
            if (a - 1e-12) <= t <= (b + 1e-12) and abs(b - a) > 1e-15:
                k = (t - a) / (b - a)
                return i, min(1.0, max(0.0, k))
        return None

    def merge(self, tol=1e-9):
        """Фаза 3: сэмплы ∪ запросы обеих граней, по параметру, без дублей; хорды помечены."""
        if not self._extra:
            return False
        items = [(t, p, r) for t, p, r in zip(self.params, self.points, self.ref)]
        added = 0
        for t, p in self._extra:
            loc = self._locate(t)
            if loc is None:
                continue
            i, k = loc
            if k < 1e-9 or k > 1.0 - 1e-9:
                continue                     # это сэмпл, не разрез
            p0, p1 = self.base_points[i], self.base_points[i + 1]
            q = p if p is not None else p0 + (p1 - p0) * k
            items.append((t, q, (i, k)))
            added += 1
        self._extra = []
        items.sort(key=lambda x: x[0])
        ps, pts, refs = [], [], []
        for t, p, r in items:
            if ps and abs(t - ps[-1]) <= tol:
                continue
            ps.append(t); pts.append(p); refs.append(r)
        changed = (len(pts) != len(self.points))
        self.params, self.points, self.ref = ps, pts, refs
        return changed

    def _at(self, t):
        loc = self._locate(t)
        if loc is None:
            return self.base_points[-1] if self.base_points else None
        i, k = loc
        p0, p1 = self.base_points[i], self.base_points[i + 1]
        return p0 + (p1 - p0) * k

    def segments(self):
        return [(self.points[i], self.points[i + 1]) for i in range(len(self.points) - 1)]


class TessContext:
    """Контекст одного прохода тесселяции: карта `id(edge) → EdgePolyline`.

    Живёт ровно один проход. Порядок обхода граней перестаёт влиять на результат — это само
    по себе снимает класс багов «зависит от порядка faces()».
    """

    __slots__ = ("ang_step", "tol", "edges")

    def __init__(self, ang_step=0.2, tol=1e-9):
        self.ang_step = float(ang_step)
        self.tol = float(tol)
        self.edges = {}

    # ── ФАЗА 1 ──────────────────────────────────────────────────────────────
    def build_edges(self, brep):
        """Дискретизировать ВСЕ рёбра тела. Шаг — свойство КРИВОЙ, не грани."""
        for e in brep.all_edges():
            if id(e) in self.edges:
                continue
            pts, prm = self._sample_edge(e)
            if len(pts) >= 2:
                self.edges[id(e)] = EdgePolyline(e, pts, prm)
        return self

    def get(self, edge):
        return self.edges.get(id(edge))

    def _sample_edge(self, e):
        """Полилиния ребра по хордовому допуску его СОБСТВЕННОЙ кривой.
        Концы ОТКРЫТОГО ребра — всегда точки его вершин (точно, не c.point(t): у Line параметр
        не нормирован на длину — шов высотой 8 получал точки на u=0 и u=1; у коник c.point(t0)
        отличается от вершины на ulp — стык с соседним ребром расходится). Маршированная
        кривая ОБРЕЗАЕТСЯ по окну [t0,t1] ребра (после разрезов ребро — кусок кривой)."""
        c = getattr(e, "curve", None)
        vs_ = e.v_start.point if e.v_start is not None else None
        ve_ = e.v_end.point if e.v_end is not None else None
        замкн = (e.v_start is e.v_end)
        if c is None or vs_ is None or ve_ is None:
            if vs_ is not None and ve_ is not None:
                return [vs_, ve_], [0.0, 1.0]
            return [], []
        t0 = getattr(e, "t0", None)
        t1 = getattr(e, "t1", None)
        if type(c).__name__ == "Line" or t0 is None or t1 is None:
            if not замкн:
                a = float(t0) if t0 is not None else 0.0
                b = float(t1) if t1 is not None else 1.0
                return [vs_, ve_], [a, b]
        t0 = float(t0); t1 = float(t1)
        if t1 < t0:
            t0, t1 = t1, t0
        # ОКНО ПАРАМЕТРА НЕ СОВПАДАЕТ С ВЕРШИНАМИ (Fable #14): у меридиана make_sphere_brep
        # t=[0,1] при кривой в радианах (полукруг 0..π) → полилиния покрывала 1 радиан и прыгала
        # к вершине. Если c.point(t0/t1) не попадают в вершины — окно берётся из param_of_point.
        if not замкн and hasattr(c, "param_of_point"):
            sc = max(1.0, vs_.length(), ve_.length())
            pa_, pb_ = c.point(t0), c.point(t1)
            # СООТВЕТСТВИЕ, а не «попадание в любую вершину»: прежняя проверка принимала
            # ПЕРЕВЁРНУТОЕ окно (point(t0)=v_end, point(t1)=v_start) за корректное, потому что
            # каждый конец в какую-то вершину да попадал. У тройника один эллипс из семи имел
            # именно перевёрнутое окно — полилиния начиналась в 1.73 от своей вершины, цепь
            # петли рвалась в 3D на 1.60, uv-полигон самопересекался, монотонное разбиение
            # теряло 0.449 площади и давало 8 разрывов меша.
            hit0 = (pa_ - vs_).length() < 1e-6 * sc
            hit1 = (pb_ - ve_).length() < 1e-6 * sc
            # перевёрнутое окно чиним сразу — это дешевле, чем идти в param_of_point
            # ТОЛЬКО для аналитических кривых: у маршированной перестановка t0↔t1 делает окно
            # ПУСТЫМ (её точки нормированы в [0,1] и обрезаются по возрастанию) — замер на
            # патрубке: ядро даёт 64 точки, в полилинию попадало 2, кривая пересечения
            # вырождалась в одну хорду и грань самопересекалась (142 разрыва).
            if not (hit0 and hit1) and type(c).__name__ in ("Circle", "Ellipse", "Line") \
                    and (pa_ - ve_).length() < 1e-6 * sc \
                    and (pb_ - vs_).length() < 1e-6 * sc:
                t0, t1 = t1, t0
                hit0 = hit1 = True
            if not (hit0 and hit1):
                try:
                    ta_ = float(c.param_of_point(vs_)); tb_ = float(c.param_of_point(ve_))
                    period = getattr(c, "period", None)
                    if period is None and type(c).__name__ in ("Circle", "Ellipse"):
                        period = 2.0 * math.pi
                    if period and tb_ <= ta_ + 1e-12:
                        tb_ += period
                    if (c.point(ta_) - vs_).length() < 1e-6 * sc and (c.point(tb_) - ve_).length() < 1e-6 * sc:
                        t0, t1 = ta_, tb_
                except Exception:
                    pass
        # ЗАМКНУТОЕ ребро (обод): окно обязано быть полным периодом — иначе полилиния покрывает
        # кусок окружности и возвращается (дрейф 0 вместо ±2π), полигон грани рвётся (Fable #14:
        # верхний обод конуса потая с t=[0,1] в радианах)
        if замкн and type(c).__name__ in ("Circle", "Ellipse"):
            sc = max(1.0, vs_.length())
            if (c.point(t1) - c.point(t0)).length() > 1e-6 * sc or abs((t1 - t0) - 2.0 * math.pi) > 1e-6:
                t1 = t0 + 2.0 * math.pi
        # какая вершина на t0: по расстоянию до c.point(t0)
        p_t0 = c.point(t0)
        first, last = (vs_, ve_) if (p_t0 - vs_).length() <= (p_t0 - ve_).length() else (ve_, vs_)
        # маршированная кривая: полилиния = САМИ точки маршинга (шаг уже по длине дуги),
        # обрезанные по окну ребра; концы — вершины
        pl = getattr(c, "polyline", None)
        if callable(pl):
            try:
                pl = pl()
            except Exception:
                pl = None
        if pl and type(c).__name__ == "IntersectionCurve":
            n = len(pl)
            inner = []
            closed_c = bool(getattr(c, "_closed", False))
            for i, q in enumerate(pl):
                f = i / float(n - 1) if n > 1 else 0.0
                # ЗАМКНУТАЯ маршированная кривая: окно может переходить через 1.0 (кольцо,
                # разрезанное чужим швом: [0.984, 1.484]) — берём f, f+1, f−1 (S5, Fable);
                # без этого ребро вырождалось в хорду (патрубок: 3 граничных)
                cands = (f, f + 1.0, f - 1.0) if closed_c else (f,)
                for ff in cands:
                    if t0 + 1e-9 < ff < t1 - 1e-9:
                        inner.append((ff, q))
                        break
            # порядок — по параметру (у замкнутой кривой кандидаты f+1 идут после f=1.0 точки
            # i=n−1) и без дублей (замыкающая точка полилинии = первая)
            inner.sort(key=lambda fq: fq[0])
            dedup = []
            for f, q in inner:
                if dedup and abs(f - dedup[-1][0]) < 1e-9:
                    continue
                if f - t0 < 1e-6 or t1 - f < 1e-6:
                    continue                       # почти концы — их дают вершины
                dedup.append((f, q))
            inner = dedup
            pts = [first] + [q for f, q in inner] + [last]
            prm = [t0] + [f for f, q in inner] + [t1]
            if замкн and len(pts) > 1:
                pts[-1] = pts[0]
            return pts, prm
        span = t1 - t0
        if замкн and hasattr(c, "param_of_point"):
            # ЗАМКНУТОЕ: сэмплы идут ОТ ПАРАМЕТРА ВЕРШИНЫ (Fable #14) — вершина обода потая на
            # угле π, а сэмплы шли от t=0 кривой; подстановка вершины первой точкой давала скачок
            try:
                tv = float(c.param_of_point(vs_))
                if (c.point(tv) - vs_).length() < 1e-6 * max(1.0, vs_.length()):
                    t0 = tv; t1 = tv + span
            except Exception:
                pass
        # One chord approximates the cut in two charts. Bound the angular
        # step on the shared curve (a partial circuit contains sin²(t)).
        rate = 2 if isinstance(c,CylinderSection) else 1
        n = max(4, int(math.ceil(rate*abs(span) / max(1e-3, self.ang_step))))
        prm = [t0 + span * i / n for i in range(n + 1)]
        pts = [c.point(t) for t in prm]
        if замкн and len(pts) > 1:
            pts[0] = first; pts[-1] = pts[0]      # замкнутое: начало = вершина, конец = начало ТОЧНО
        else:
            pts[0] = first; pts[-1] = last        # открытое: концы — вершины точно
        return pts, prm

def _edge_uv_chain(pl, surf, per):
    """uv-цепочка ОДНОГО ребра вдоль параметра: базовые сэмплы — проекция + размотка по
    соседу, точки-разрезы — ЛЕРП uv базовых соседей в доле k. Возвращает список uv или None."""
    base_uv = []
    for q in pl.base_points:
        try:
            u, v = surf.project(q)
        except Exception:
            return None
        if per and base_uv:
            while v - base_uv[-1][1] > per * 0.5:
                v -= per
            while base_uv[-1][1] - v > per * 0.5:
                v += per
        base_uv.append((u, v))
    # ОСОБЫЕ ТОЧКИ (полюс/апекс, Fable #14): их v из project бессмысленно (0), а меридиан живёт на
    # своём v — полюс НАСЛЕДУЕТ v соседа, иначе цепочка делает шип к v=0 и полигон рвётся
    if per and len(base_uv) >= 2:
        for i in range(len(base_uv)):
            u, v = base_uv[i]
            if _is_singular_uv(surf, u, v, per):
                j = i - 1 if i > 0 else i + 1
                base_uv[i] = (u, base_uv[j][1])
    out = []
    bi = 0                      # базовые сэмплы идут в merged-списке ПО ПОРЯДКУ — указатель, не
                                # поиск по координате (замыкающая точка обода совпадает с первой в
                                # 3D, но её uv — с размоткой +период; поиск отдавал индекс 0 → дрейф 0)
    for p, r in zip(pl.points, pl.ref):
        if r is None:
            if bi < len(base_uv):
                out.append(base_uv[bi]); bi += 1
            else:
                try:
                    u, v = surf.project(p)
                except Exception:
                    return None
                if per and out:
                    while v - out[-1][1] > per * 0.5: v -= per
                    while out[-1][1] - v > per * 0.5: v += per
                out.append((u, v))
        else:
            i, k = r
            a, b = base_uv[i], base_uv[i + 1]
            out.append((a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k))
    return out


def _is_singular_uv(surf, u, v, per):
    """Особая точка параметризации (апекс конуса, полюс сферы): при том же u все v дают одну
    3D-точку. Проверка через unproject — без знания типа поверхности."""
    try:
        a = surf.unproject(u, v)
        b = surf.unproject(u, v + per * 0.5)
        c = surf.unproject(u, v + per * 0.25)
    except Exception:
        return False
    scale = max(1.0, a.length())
    return (a - b).length() < 1e-9 * scale and (a - c).length() < 1e-9 * scale


def _project_loop(loop, surf, ctx, details=None):
    """ФАЗА 4: uv-полигон петли — ПРОЕКЦИЯ ГОТОВЫХ полилиний рёбер (Fable #12/#13/#14).

    Грань не сэмплирует границу и не добавляет на неё вершин. Точки-разрезы — лерпом (см.
    EdgePolyline). Замкнутые рёбра: направление выбирается по нулевому суммарному дрейфу v.
    ОСОБЫЕ ВЕРШИНЫ (апекс/полюс, Fable #14): стык двух цепочек в особой вершине — не точка, а
    ОТРЕЗОК uv на всю ширину периода (у апекса v не определён); знак ±period входит в тот же
    подбор нулевого дрейфа. Все uv-точки такого отрезка → одна и та же 3D-вершина.
    """
    try:
        per = _surface_v_period(surf)
    except Exception:
        per = None
    chains = []          # [uv_chain, pts3d_chain, closed, pl, forward]
    # Сколько раз каждое ребро входит в ЭТУ петлю: шов плоского кольца (обод→шов→обод→шов)
    # входит ДВАЖДЫ, и по вершинам его коэджи неразличимы.
    сколько_в_петле = {}
    for _ce in loop.coedges:
        if _ce.edge is not None:
            сколько_в_петле[id(_ce.edge)] = сколько_в_петле.get(id(_ce.edge), 0) + 1
    уже_взято = {}
    for ce in loop.coedges:
        e = ce.edge
        if e is None:
            return None
        pl = ctx.get(e)
        if pl is None or len(pl.points) < 2:
            return None
        ch = _edge_uv_chain(pl, surf, per)
        if ch is None:
            return None
        pts = list(pl.points)
        closed = (e.v_start is e.v_end)
        # НАПРАВЛЕНИЕ ЗАМКНУТОГО РЕБРА — ИЗ ТОПОЛОГИИ (`ce.orientation`), а не угадывается.
        # Раньше здесь стояло `True if closed` — информация коэджа ВЫБРАСЫВАЛАСЬ, и обе
        # окружности кольца шли в одну сторону: площадь складывалась (π(4+9)=40.8 вместо
        # π(9−4)=15.7), контур самопересекался, монотонное разбиение теряло площадь.
        # ⚠ НЕНАДЁЖНЫЙ ИСТОЧНИК (CAD-84): `orientation` отражает ПОРЯДОК ОПЕРАТОРОВ при
        # построении, а не геометрию. `make_cylinder_brep` даёт обоим ободам боковины True
        # (что противоречиво), `revolve_360` — True/False (верно). Правильный критерий —
        # инвариант «материал слева»: внешний контур CCW ОТНОСИТЕЛЬНО НОРМАЛИ ГРАНИ, дырки CW;
        # нормаль надёжна (градиент, CAD-36). Ждёт подтверждения Fable, см. отчёт.
        # Пробовал чинить ГЕОМЕТРИЧЕСКИ (перебор направлений по минимуму |площади контура|) —
        # работало, но это НЕ ТОТ УРОВЕНЬ: во-первых, критерий неоднозначен (минимум
        # достигается и на правильном варианте, и на ЗЕРКАЛЬНОМ — |S1−S2| = |−S1+S2|), а
        # во-вторых, направление обхода это свойство ТОПОЛОГИИ, и вычислять его из геометрии
        # значит чинить симптом. Убрано в пользу честного `orientation`.
        forward = (getattr(ce, "orientation", True) if closed
                   else (ce.start_vertex() is e.v_start))
        # ⏸ ПРОБОВАЛ разворачивать ВТОРОЙ проход по ребру, входящему в петлю дважды (шов
        # плоского кольца) — стало ХУЖЕ: граничных 24 → 30, триангуляция 71.2 при полигоне
        # 40.3. Значит направление там уже верное, а самопересечение рождается иначе.
        # См. журнал CAD-81. Счётчики оставлены — они понадобятся правильной версии.
        if not forward:
            ch = list(reversed(ch)); pts = list(reversed(pts))
        chains.append([ch, pts, closed, pl, forward])
    n = len(chains)
    # особые стыки: конец цепочки i == начало цепочки i+1 в особой точке
    sing = [False] * n
    if per:
        for i in range(n):
            ch = chains[i][0]
            u_end = ch[-1][0]
            if _is_singular_uv(surf, u_end, ch[-1][1], per):
                sing[i] = True

    def drift(ch):
        return ch[-1][1] - ch[0][1]

    if per:
        closed_idx = []          # S1: замкнутые НЕ переворачиваются — направление из флага (I9)
        sing_idx = [i for i in range(n) if sing[i]]
        base = sum(drift(c[0]) for c in chains)
        best = None
        nc, ns = len(closed_idx), len(sing_idx)
        for mask in range(1 << (nc + ns)):
            t = base
            for j, i in enumerate(closed_idx):
                if mask >> j & 1:
                    t -= 2.0 * drift(chains[i][0])
            for j, i in enumerate(sing_idx):
                t += (-per) if (mask >> (nc + j)) & 1 else per
            if best is None or abs(t) < abs(best[0]) - 1e-9:
                best = (t, mask)
        mask = best[1] if best is not None else 0
        for j, i in enumerate(closed_idx):
            if mask >> j & 1:
                chains[i][0] = list(reversed(chains[i][0])); chains[i][1] = list(reversed(chains[i][1]))
                chains[i][4] = not chains[i][4]
        sing_sign = {i: ((-per) if (mask >> (nc + j)) & 1 else per) for j, i in enumerate(sing_idx)}
    else:
        sing_sign = {}
    uv, p3 = [], []
    for k, (ch, pts, closed, pl, fwd) in enumerate(chains):
        off = 0.0
        prev_sing = sing[k - 1] if (per and k > 0) else False
        if per and uv:
            if prev_sing:
                # полюсный отрезок: начало этой цепочки = конец предыдущей ± период
                off = (uv[-1][1] + sing_sign[k - 1]) - ch[0][1]
            else:
                d = ch[0][1] - uv[-1][1]
                while d > per * 0.5:
                    off -= per; d -= per
                while d < -per * 0.5:
                    off += per; d += per
        ch_off = [(u, v + off) for (u, v) in ch]
        if details is not None:
            params = list(pl.params) if fwd else list(reversed(pl.params))
            details.append((pl, ch_off, params))
        last = len(ch_off) if (per and sing[k]) else len(ch_off) - 1   # особая вершина: конец цепочки остаётся
        for (u, v), q in zip(ch_off[:last], pts[:last]):
            uv.append((u, v)); p3.append(q)
    # замыкание через особую вершину в конце петли: первый узел уже добавлен, ничего не делаем
    return (uv, p3) if len(uv) >= 3 else None


def _coedge_forward(ce):
    """S1: направление обхода — флаг коэджа (I8: кривая v_start→v_end по росту параметра)."""
    return bool(ce.orientation)

def register_grid_cuts(face, ctx, ang_step):
    """ФАЗА 2 (Fable #13): грань регистрирует на рёбрах ВСЕ точки, где её колонки заливки режут
    граничные хорды. Колонки скана — это v КАЖДОЙ граничной вершины ∪ сетка k·ang_step, поэтому
    линии берутся из обоих множеств; uv — размотанные, в кадре петли, в порядке обхода коэджа
    (включая развороты замкнутых рёбер, сделанные _project_loop). Возвращает число запросов —
    фазы 2–3 гоняются до неподвижной точки."""
    surf = face.surface
    if surf is None:
        return 0
    try:
        per = _surface_v_period(surf)
    except Exception:
        per = None
    if not per:
        return 0
    loops = [lp for lp in face.loops if lp.coedges]
    if not loops:
        return 0
    all_details = []
    vs_all = []
    for lp in loops:
        det = []
        pr = _project_loop(lp, surf, ctx, details=det)
        if pr is None:
            return 0
        all_details.append(det)
        vs_all.extend(q[1] for q in pr[0])
    vs_all = sorted(set(vs_all))
    if not vs_all:
        return 0
    k0 = int(math.floor(vs_all[0] / ang_step)); k1 = int(math.ceil(vs_all[-1] / ang_step))
    if k1 - k0 > 20000:
        return 0
    lines = sorted(set([k * ang_step for k in range(k0, k1 + 1)] + vs_all))
    n_req = 0
    for det in all_details:
        for pl, ch, params in det:
            for i in range(len(ch) - 1):
                v0, v1 = ch[i][1], ch[i + 1][1]
                if abs(v1 - v0) < 1e-15:
                    continue
                lo, hi = (v0, v1) if v0 < v1 else (v1, v0)
                ta, tb = params[i], params[i + 1]
                for g in lines:
                    if g <= lo + 1e-12 or g >= hi - 1e-12:
                        continue
                    k = (g - v0) / (v1 - v0)
                    pl.request(ta + (tb - ta) * k)
                    n_req += 1
    return n_req

def _tess_strips(rings, cols, eps=1e-9):
    """ФАЗА 4 (план Fable #13, п.4): заливка полосами по ФИКСИРОВАННОЙ сетке грани.

    Контракт: дана произвольная граница — залей внутренность, НЕ ДОБАВИВ на неё ни одной
    вершины сверх тех, что рождает сама сетка (а их разрезы лежат на 3D-хордах и потому
    сшиваются с соседом).

    Почему не трапеции по колонкам-вершинам: тогда вершина соседа становится колонкой этой
    грани, режет её хорды, те точки уходят соседу — каскад (замер Fable: 379 → 577175 запросов
    за 4 раунда). Сетка `k·ang_step` от СОСЕДЕЙ НЕ ЗАВИСИТ, поэтому каскада нет по построению.

    Внутри полосы — ear clip: куски маленькие, боковые стороны прямые с двумя вершинами,
    коллинеарных рядов (на которых клиппер спотыкался) не возникает.

    `rings` — [внешний, дырки...] в uv (v — первая координата после свапа вызывающим),
    `cols` — отсортированные границы полос.
    """
    if not rings or not rings[0]:
        return []
    внешний = rings[0]
    дырки = [r for r in rings[1:] if r and len(r) >= 3]
    поли = _tess_merge_holes(внешний, дырки) if дырки else list(внешний)
    if len(поли) < 3:
        return []
    out = []
    for i in range(len(cols) - 1):
        a, b = cols[i], cols[i + 1]
        if b - a <= eps:
            continue
        кусок = _tess_clip_halfplane(поли, a, True)      # v >= a
        if len(кусок) < 3:
            continue
        кусок = _tess_clip_halfplane(кусок, b, False)    # v <= b
        if len(кусок) < 3:
            continue
        кусок = _tess_dedup(кусок)
        if len(кусок) < 3:
            continue
        # ear clip отдаёт ИНДЕКСЫ — разворачиваем в точки (как в плоской ветке _tess_face)
        idx = _tess_ear_clip(кусок)
        if not idx:
            continue
        out.extend((кусок[a], кусок[b], кусок[c]) for (a, b, c) in idx)
    return out
