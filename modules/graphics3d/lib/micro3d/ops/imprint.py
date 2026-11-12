# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ops.imprint — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..brep.align import ensure_edge_sense, ensure_loop_sense, align_edge_curve, brep_align_geometry, brep_normalize
from ..brep.euler import (lkev, brep_split_edge, kemr, lmef, lmekr, lmev)
from ..brep.primitives import (_ce_from)
from ..brep.query import (_cyl_face_contains, _face_normal_at, _find_boundary_edge_containing, _find_face_vertex_near, _fix_outer_loop, _point_in_trimmed_face, _point_in_uv_loop, _point_on_face_boundary)
from ..core.linalg import (Vec3, _vec3c)
from ..geom.curve import (Circle, Ellipse, IntersectionCurve, _curve_sample_points, _curve_winding_on_cylinder, _lift_phase, Line)
from ..geom.surface import (ConeSurface as _ConeS, CylinderSurface)
from .crossings import (_curve_geom_desc, _face_boundary_crossings)
from ..core.errors import GeometryWarning, CoreGapError, Micro3DError


def _closed_polyline(pts, tol=0.2):
    """Замкнута ли полилиния (первая ≈ последняя)."""
    return len(pts) > 3 and (pts[0] - pts[-1]).length() < tol


# --- B-3.2 Фаза 2: IMPRINT (вставка кривой-ребра в грань) ---

def _imprint_ring(face, curve, p_seed):
    """
    Вшить ИЗОЛИРОВАННУЮ замкнутую кривую (окружность/эллипс) в грань как петлю-кольцо + грань-диск
    (B-3.2, по Fable). 3 оператора: мост lmev (от вершины внешней петли к p_seed на кривой) +
    lmef(he,he) (замкнутое ребро-кривая + диск) + kemr (убить мост → кольцо). Результат:
    грань получает петлю-дырку, ребро с 2 coedge (кольцо + диск), тело остаётся ВАЛИДНЫМ солидом.
    p_seed выбирать = точка будущего шва (ловушка №1: вершины обоих тел должны совпасть при sew).
    Возвращает (ring_edge, disc_face).
    """
    outer = face.outer_loop()
    if outer is None or not outer.coedges:
        return None, None
    p_seed = p_seed if isinstance(p_seed, Vec3) else Vec3(*p_seed)
    # ближайшая вершина внешней петли — старт моста
    he_base = min(outer.coedges, key=lambda ce: (ce.start_vertex().point - p_seed).length())
    # 1) мост lmev от вершины внешней петли к p_seed (curve=None, мост живёт 2 такта)
    bridge_e, v_seed = lmev(he_base, he_base, p_seed)
    # 2) lmef(he,he): замкнутое ребро-кривая от v_seed + грань-диск
    he_seed = _ce_from(outer, v_seed)
    # найти coedge, стартующий в v_seed, что «смотрит» на диск (g2 в трассировке Fable)
    he_g2 = None
    for ce in outer.coedges:
        if ce.start_vertex() is v_seed:
            he_g2 = ce; break
    if he_g2 is None:
        return None, None
    disc_face, ring_e = lmef(he_g2, he_g2)
    if disc_face is not None and disc_face.surface is None:
        disc_face.surface = face.surface          # диск копланарен родителю (Fable)
    ring_e.curve = curve
    ring_e.flags.add("intersection")
    ring_e.t0 = 0.0; ring_e.t1 = 2.0 * math.pi
    ring_e.v_start = v_seed; ring_e.v_end = v_seed
    # 3) kemr: убить мост → окружность отцепляется в кольцо грани
    # мост bridge_e имеет 2 coedge в внешней петле; kemr от coedge моста
    bridge_ce = None
    for ce in outer.coedges:
        if ce.edge is bridge_e:
            bridge_ce = ce; break
    if bridge_ce is not None and bridge_ce.mate is not None and bridge_ce.mate.loop is bridge_ce.loop:
        try:
            kemr(bridge_ce)
        except Exception:
            pass
    _fix_outer_loop(face)
    if disc_face is not None:
        _fix_outer_loop(disc_face)
        # РАЗДАЧА ПРЕЖНИХ КОЛЕЦ ПО ВЛОЖЕННОСТИ (Fable #9): кольца, которые host уже имел и
        # которые лежат ВНУТРИ нового диска, принадлежат диску, а не мясу (потай поверх сквозного
        # отверстия: старое кольцо r=0.5 внутри нового r=1). Иначе диск удаляется классификацией,
        # а старое кольцо повисает в мясе одним коэджем (free edge + I6 в validate).
        try:
            surf = face.surface
            disc_outer = disc_face.outer_loop()
            if surf is not None and disc_outer is not None:
                for lp in list(face.loops):
                    if lp.is_outer or any(ce.edge is ring_e for ce in lp.coedges):
                        continue
                    ce0 = lp.coedges[0] if lp.coedges else None
                    if ce0 is None:
                        continue
                    q = ce0.start_vertex().point
                    e0 = ce0.edge
                    if e0 is not None and e0.curve is not None and e0.t0 is not None \
                            and e0.t1 is not None and hasattr(e0.curve, "point"):
                        q = e0.curve.point(0.5 * (e0.t0 + e0.t1))
                    if _point_in_uv_loop(surf.project(q), disc_outer, surf):
                        face.loops.remove(lp)
                        disc_face.loops.append(lp)
                        lp.face = disc_face
                        lp.is_outer = False
        except Exception:
            pass
    # ОРИЕНТАЦИЯ КОЛЬЦА — ПО ОПРЕДЕЛЕНИЮ «МАТЕРИАЛ СЛЕВА» (S1, Fable): смысл замкнутого ребра —
    # свободный выбор; закрепляем локальным тестом коэджа, без uv-репера (старый критерий
    # n_f·(u×v)·s<0 угадывал через репер, у цилиндра он левый → кольцо вшивалось наоборот, и все
    # последующие разрезы наследовали обход против материала).
    try:
        ensure_edge_sense(ring_e)
    except Exception:
        pass
    return ring_e, disc_face


def _arc_z_span(he1, he2):
    """z-размах дуги [he1..he2) обходом next (max z − min z). Для выбора компактной дуги в lmef."""
    ce = he1; zs = []; g = 0
    while ce is not he2 and g < 1000:
        zs.append(ce.start_vertex().point.z)
        ce = ce.next; g += 1
    if not zs:
        return 0.0
    return max(zs) - min(zs)


def _seam_piece_containing(cyl_brep, z, radius, tol=1e-6):
    """Найти кусок шва (seam-ребро), СТРОГО содержащий высоту z (Фикс 2 Fable, роутер)."""
    p = Vec3(radius, 0.0, z)
    for e in cyl_brep.all_edges():
        if "seam" not in e.flags:
            continue
        a = e.v_start.point; b = e.v_end.point
        seg = b - a; L2 = seg.dot(seg)
        if L2 < 1e-18:
            continue
        t = (p - a).dot(seg) / L2
        if tol < t < 1.0 - tol:
            return e
    return None


def _imprint_seam_circles(cyl_brep, side_face, z_values, radius):
    """
    Вшить окружности-сечения в боковину цилиндра (B-3.2, Fable Q1б+Q3). ЧЕРЕДОВАНИЕ: для каждого
    z по очереди — split куска шва, СТРОГО содержащего z (роутер, Фикс 2), затем СРАЗУ lmef.
    Локальность (Fable): после split→lmef следующий split режет в грани, где нужный кусок шва
    один → промахнуться в чужой кусок невозможно. Пара для lmef — 2 coedge в вершине-сечении
    (правило Q2, без z-эвристик). kemr НЕ нужен. Возвращает рёбра-окружности.
    """
    ring_edges = []
    for z in sorted(z_values):
        target = _seam_piece_containing(cyl_brep, z, radius)
        if target is None:
            continue
        w = brep_split_edge(target, (radius, 0.0, z))
        # найти грань-пояс, где 2 coedge стартуют в w
        w_coedges = None
        for f in cyl_brep.faces():
            if f.surface is None or type(f.surface).__name__ != "CylinderSurface":
                continue
            lp = f.outer_loop()
            if lp is None:
                continue
            wc = [ce for ce in lp.coedges if ce.start_vertex() is w]
            if len(wc) >= 2:
                w_coedges = wc; break
        if w_coedges is None:
            continue
        # выбрать порядок (he1,he2): дуга [he1..he2) должна охватывать КОМПАКТНЫЙ пояс (ближе к
        # краю), а не тянуться через всё тело. Критерий: меньший z-размах дуги (Fable Q2 —
        # порядок определяет, что попадёт в новую грань).
        he_a, he_b = w_coedges[0], w_coedges[1]
        span_ab = _arc_z_span(he_a, he_b)
        span_ba = _arc_z_span(he_b, he_a)
        if span_ba < span_ab:
            he_a, he_b = he_b, he_a
        nf, ring_e = lmef(he_a, he_b)
        ring_e.curve = Circle((0, 0, z), radius, Vec3(0, 0, 1), Vec3(1, 0, 0), Vec3(0, 1, 0))
        ring_e.flags.add("intersection")
        ring_e.t0 = 0.0; ring_e.t1 = 2.0 * math.pi
        if nf.surface is None:
            nf.surface = side_face.surface
        ring_edges.append(ring_e)
    brep_normalize(cyl_brep)
    return ring_edges


def _seam_edge_containing_point(brep, p, tol=1e-6):
    """Кусок шва (flags 'seam'), СТРОГО содержащий точку p (обобщение _seam_piece_containing
    на произвольную ось: параметр по хорде + проверка попадания на отрезок)."""
    p = _vec3c(p)
    for e in brep.all_edges():
        if "seam" not in e.flags:
            continue
        a = e.v_start.point; b = e.v_end.point
        seg = b - a; L2 = seg.dot(seg)
        if L2 < 1e-18:
            continue
        t = (p - a).dot(seg) / L2
        if tol < t < 1.0 - tol and (a + seg * t - p).length() < 1e-5:
            return e
    return None


def _circle_seam_point(circle, body, only_face=None):
    """
    Точка пересечения шва боковины тела с кривой-сечением — ОБЩИЙ seed для обоих тел
    (ловушка №1 Fable: split-точки на кривой пересечения — общее достояние, решается один раз).
    Планарная коника: шов ∩ ПЛОСКОСТЬ кривой (аналитика). Процедурная (маршированная) квартика
    плоскости не имеет → численно: точка шва, ближайшая к кривой (сэмплы + уточнение),
    принимается, если сближение село в допуск.
    """
    n = _vec3c(circle.axis) if getattr(circle, "axis", None) is not None else None
    if n is not None and getattr(circle, "center", None) is not None:
        рёбра = body.all_edges()
        if only_face is not None:
            # ТОЛЬКО швы ЭТОЙ грани: у тела с несколькими отверстиями швов много (после
            # второго сверла их уже 3), и поиск «по всему телу» подхватывал шов ЧУЖОГО
            # отверстия — отсюда «seed вне кусков шва» на втором потае.
            рёбра = [ce.edge for lp in only_face.loops for ce in lp.coedges
                     if ce.edge is not None]
        for e in рёбра:
            if "seam" not in e.flags:
                continue
            a = e.v_start.point; b = e.v_end.point
            seg = b - a
            denom = seg.dot(n)
            if abs(denom) < 1e-12:
                continue
            t = (_vec3c(circle.center) - a).dot(n) / denom
            if -1e-9 < t < 1.0 + 1e-9:
                return a + seg * t
        return None
    # непланарная кривая: ближайшее сближение шва с кривой
    sf = getattr(circle, "sample_full", None)
    if not callable(sf):
        return None
    pts = [p for p in sf(256) if p is not None]
    if not pts:
        return None
    best = None
    for e in body.all_edges():
        if "seam" not in e.flags:
            continue
        a = e.v_start.point; b = e.v_end.point
        seg = b - a
        L2 = seg.dot(seg)
        if L2 < 1e-30:
            continue
        for p in pts:
            t = (p - a).dot(seg) / L2
            if t < 0.0:
                t = 0.0
            elif t > 1.0:
                t = 1.0
            q = a + seg * t
            d = (q - p).length()
            if best is None or d < best[0]:
                best = (d, q, a, seg, t)
    if best is None:
        return None
    d, q, a, seg, t = best
    # уточнение: проецируем точку шва на кривую и обратно (несколько итераций)
    pom = getattr(circle, "param_of_point", None)
    if callable(pom):
        for _ in range(24):
            tc = pom(q)
            pc = circle.point(tc)
            if pc is None:
                break
            t = (pc - a).dot(seg) / seg.dot(seg)
            t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
            qn = a + seg * t
            if (qn - q).length() < 1e-12:
                q = qn
                break
            q = qn
        pc = circle.point(pom(q))
        d = (pc - q).length() if pc is not None else d
    return q if d < 1e-4 else None


def _axis_arc_span(he1, he2, adir, c0):
    """Размах дуги [he1..he2) ВДОЛЬ ОСИ adir (обобщение _arc_z_span на произвольную ось)."""
    ce = he1; vals = []; g = 0
    while ce is not he2 and g < 10000:
        vals.append((ce.start_vertex().point - c0).dot(adir))
        ce = ce.next; g += 1
    if not vals:
        return 0.0
    return max(vals) - min(vals)


def _ring_split_params(curve):
    """КАНОНИЧЕСКИЕ точки деления замкнутой кривой — одинаковые для ОБОИХ тел (принцип Fable:
    разбиение кривой пересечения — общее достояние). Нельзя делить «по своему шву»: у второго
    тела шов в другом месте, куски рёбер не совпадут и sew их не спарит (замер: шов под 45°
    давал 8 свободных дуг). Привязываемся к САМОЙ кривой: берём её крайние точки по главной оси
    разброса — инвариант геометрии, а не параметризации тела."""
    sf = getattr(curve, "sample_full", None)
    if not callable(sf):
        return (0.0, 0.5)
    pts = [p for p in sf(128) if p is not None]
    if len(pts) < 4:
        return (0.0, 0.5)
    n = len(pts)
    cx = sum(p.x for p in pts) / n
    cy = sum(p.y for p in pts) / n
    cz = sum(p.z for p in pts) / n
    # ось наибольшего разброса
    vx = sum((p.x - cx) ** 2 for p in pts)
    vy = sum((p.y - cy) ** 2 for p in pts)
    vz = sum((p.z - cz) ** 2 for p in pts)
    key = (lambda p: p.x) if vx >= vy and vx >= vz else ((lambda p: p.y) if vy >= vz else (lambda p: p.z))
    imin = min(range(n), key=lambda i: key(pts[i]))
    imax = max(range(n), key=lambda i: key(pts[i]))
    try:
        ta = curve.param_of_point(pts[imin])
        tb = curve.param_of_point(pts[imax])
    except Exception:
        return (0.0, 0.5)
    ta %= 1.0
    tb %= 1.0
    if abs(tb - ta) < 1e-6 or abs(abs(tb - ta) - 1.0) < 1e-6:
        return (0.0, 0.5)
    return (ta, tb)


def _ring_split_from_seam(curve, other_body):
    """ГДЕ резать кривую кольцевым путём, чтобы куски совпали с другим телом.
    На другом теле эта же кривая опоясывает боковину и режется ЕЁ ШВОМ — берём параметр той
    точки. Иначе (жёсткие t=0/0.5) разбиения расходятся и sew не парит дуги: при шве 0° они
    совпадали случайно, при 45° давали 8 свободных рёбер."""
    if other_body is None:
        return None
    try:
        seed = _circle_seam_point(curve, other_body)
    except Exception:
        seed = None
    if seed is None:
        return None
    try:
        ta = curve.param_of_point(seed) % 1.0
    except Exception:
        return None
    return (ta, (ta + 0.5) % 1.0)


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
    nf, arc2 = lmef(he_v1b[0], he_v2[0])
    # ПЕРИОД параметризации: у маршированной кривой t∈[0,1], у коник — 2π. Зашитая 1.0
    # давала окружности arc2.t1 = ta+1.0 вместо ta+2π: грань с двумя дугами переставала
    # триммиться (rep-точка не находилась) при полностью верной топологии.
    _per = 1.0 if isinstance(curve, IntersectionCurve) else 2.0 * math.pi
    _t2 = tb if tb > ta else tb + _per
    arc1.curve = curve; arc1.t0 = ta; arc1.t1 = _t2; arc1.flags.add("intersection")
    arc2.curve = curve; arc2.t0 = _t2; arc2.t1 = ta + _per; arc2.flags.add("intersection")
    if nf.surface is None:
        nf.surface = face.surface
    nf.orientation = face.orientation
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


def _imprint_circles_into_barrel(body, barrel_face, circles, other_body=None):
    """
    Вшить окружности-сечения в боковину (обобщение _imprint_seam_circles на произвольную ось,
    B-3.5). Чередование split→lmef (локальность Fable), выбор пары по МИНИМАЛЬНОМУ осевому
    размаху дуги. Возвращает рёбра-окружности.
    """
    surf = barrel_face.surface
    adir = _vec3c(surf.axis); c0 = _vec3c(surf.origin)
    rings = []

    def _axial_key(c):
        """Осевая координата кривой: у коники — центр, у процедурной — середина размаха сэмплов."""
        ctr = getattr(c, "center", None)
        if ctr is not None:
            return (_vec3c(ctr) - c0).dot(adir)
        sf = getattr(c, "sample_full", None)
        if callable(sf):
            hs = [(p - c0).dot(adir) for p in sf(16) if p is not None]
            if hs:
                return (min(hs) + max(hs)) / 2.0
        return 0.0

    for circ in sorted(circles, key=_axial_key):
        if isinstance(circ, IntersectionCurve):
            # ТОПОЛОГИЧЕСКИЙ критерий: намотка кривой вокруг оси ЭТОЙ боковины.
            # |намотка|<0.5 → петля стягиваемая (дырка) → кольцевой путь (мост+kemr).
            # иначе → петля ОПОЯСЫВАЕТ боковину → режет её → seam-путь (как планарная коника).
            if abs(_curve_winding_on_cylinder(circ, surf)) < 0.5:
                # грань выбираем ПО ПОЛОЖЕНИЮ кривой: после вшивки предыдущей петли боковина
                # уже разрезана на несколько граней, и barrel_face может быть не той (вторая
                # петля вкладывалась в ЗАПЛАТКУ первой → её кольцо терялось при merge)
                host = barrel_face
                pm = circ.point(0.25)
                if pm is not None:
                    cands = []
                    for f in body.faces():
                        if f.surface is not surf:
                            continue
                        try:
                            if _point_in_trimmed_face(pm, f, 1e-6) or \
                                    _point_on_face_boundary(f, pm, 1e-4):
                                cands.append(f)
                        except Exception:
                            continue
                    if cands:
                        # среди подходящих берём ОСНОВНУЮ боковину, а не заплатку предыдущей
                        # петли: заплатка ограничена только дугами пересечения (2 ребра),
                        # у основной грани в контуре есть шов/торцы
                        def _host_rank(f):
                            nb = sum(1 for lp in f.loops for ce in lp.coedges
                                     if ce.edge is not None
                                     and not isinstance(ce.edge.curve, IntersectionCurve))
                            return (nb, len(f.outer_loop().coedges))
                        cands.sort(key=_host_rank, reverse=True)
                        host = cands[0]
                nf, arcs = _imprint_closed_curve_as_ring(body, host, circ)
                if arcs:
                    rings.extend(arcs)
                    continue
                raise CoreGapError(
                    "brep_boolean: sewing a contractible marched loop failed")
        seed = _circle_seam_point(circ, body, only_face=barrel_face)
        if seed is None:
            # кривая ШВА НЕ КАСАЕТСЯ → вшиваем как ВНУТРЕННЮЮ петлю-кольцо через мост+kemr
            nf, arcs = _imprint_closed_curve_as_ring(body, barrel_face, circ)
            if arcs:
                rings.extend(arcs)
                continue
            raise CoreGapError("brep_boolean: the side seam does not cross the circle plane")
        target = _seam_edge_containing_point(body, seed)
        if target is None:
            raise CoreGapError("brep_boolean: seed outside the seam pieces (edge touch?)")
        w = brep_split_edge(target, seed)
        w_coedges = None
        for f in body.faces():
            if f.surface is None or not isinstance(f.surface, (CylinderSurface, _ConeS)):
                continue
            lp = f.outer_loop()
            if lp is None:
                continue
            wc = [ce for ce in lp.coedges if ce.start_vertex() is w]
            if len(wc) >= 2:
                w_coedges = wc
                break
        if w_coedges is None:
            raise CoreGapError("brep_boolean: coedge pair at the section vertex not found")
        he_a, he_b = w_coedges[0], w_coedges[1]
        if _axis_arc_span(he_b, he_a, adir, c0) < _axis_arc_span(he_a, he_b, adir, c0):
            he_a, he_b = he_b, he_a
        nf, ring_e = lmef(he_a, he_b)
        ring_e.curve = circ
        ring_e.flags.add("intersection")
        # ПРОТОКОЛ: период параметризации — 2π у коник, 1.0 у процедурной (маршированной)
        ring_e.t0 = 0.0
        ring_e.t1 = 1.0 if isinstance(circ, IntersectionCurve) else 2.0 * math.pi
        if nf.surface is None:
            nf.surface = surf
        rings.append(ring_e)
        # смысл замкнутой кривой — по определению I9 (S1): band-путь давал 50/50 (тройник)
        try:
            ensure_edge_sense(ring_e)
        except Exception:
            pass
        # СОГЛАСОВАНИЕ РАЗБИЕНИЙ для КОНИКИ (Fable #9): окружность опоясывает боковины ОБОИХ тел
        # и каждое тело режет её своим швом. Если швы стоят под разными углами (стенка отверстия
        # и конус потая: швы на 0° и 180°), получаются два замкнутых ребра с разными стартами —
        # sew их склеит, но validate даст I6 (скрэмбл), а V вырастет на 1. Поэтому: режем и в
        # точке ЧУЖОГО шва (крест с чужим швом — тоже в ts, красная линия Захода 1).
        # СМЫСЛ ЗАМКНУТОЙ ОКРУЖНОСТИ — ДО разреза чужим швом (S1): дуги наследуют флаги пары,
        # и если пара была «50/50» неверной, обе дуги в обеих гранях идут против материала
        try:
            ensure_edge_sense(ring_e)
        except Exception:
            pass
        if other_body is not None and not isinstance(circ, IntersectionCurve):
            # ВСЕ швы чужого тела, чьё пересечение с плоскостью окружности лежит НА окружности
            # (Fable #11): _circle_seam_point возвращал ПЕРВЫЙ шов, пересекающий плоскость, —
            # у второго отверстия это шов ПЕРВОГО, точка не на окружности, проверка её отбрасывала,
            # и конус потая оставался без разреза: у стенки две дуги, у конуса — целая окружность,
            # sew не парит, validate молчит (ребро с 1 коэджем!), меш не герметичен.
            seeds2 = []
            try:
                n_ax = _vec3c(circ.axis); ctr = _vec3c(circ.center); R_ = float(circ.radius)
                for e_ in other_body.all_edges():
                    if "seam" not in e_.flags or e_.curve is None or not hasattr(e_.curve, "direction"):
                        continue
                    a_ = e_.v_start.point; b_ = e_.v_end.point
                    seg = b_ - a_
                    den = seg.dot(n_ax)
                    if abs(den) < 1e-12:
                        continue
                    t_ = (ctr - a_).dot(n_ax) / den
                    if not (-1e-9 < t_ < 1.0 + 1e-9):
                        continue
                    q_ = a_ + seg * t_
                    if abs((q_ - ctr).length() - R_) < 1e-6 * max(1.0, R_):
                        seeds2.append(q_)
            except Exception:
                seeds2 = []
            for seed2 in seeds2:
                # пропустить точки, совпадающие с уже существующими вершинами на окружности
                dup = False
                for ee in body.all_edges():
                    if ee.curve is circ and ((ee.v_start.point - seed2).length() < 1e-6 or
                                             (ee.v_end.point - seed2).length() < 1e-6):
                        dup = True
                        break
                if dup:
                    continue
                target_e = None
                for ee in body.all_edges():
                    if ee.curve is circ:
                        try:
                            tp = circ.param_of_point(seed2) if hasattr(circ, "param_of_point") else None
                        except Exception:
                            tp = None
                        if ee.v_start is ee.v_end:
                            target_e = ee; break
                        if tp is not None and ee.t0 is not None and ee.t1 is not None:
                            lo, hi = min(ee.t0, ee.t1), max(ee.t0, ee.t1)
                            tpp = tp
                            while tpp < lo - 1e-9: tpp += 2.0 * math.pi
                            while tpp > hi + 1e-9: tpp -= 2.0 * math.pi
                            if lo - 1e-9 <= tpp <= hi + 1e-9:
                                target_e = ee; break
                if target_e is None:
                    target_e = ring_e
                try:
                    v2 = brep_split_edge(target_e, seed2)
                except Exception:
                    v2 = None
                if v2 is not None:
                    for ee in body.all_edges():
                        if ee.curve is circ and ee not in rings:
                            rings.append(ee)
        if isinstance(circ, IntersectionCurve):
            # СОГЛАСОВАНИЕ РАЗБИЕНИЙ (принцип Fable: куски рёбер должны совпасть на ОБОИХ телах,
            # иначе sew не спарит). Кольцевой путь (_imprint_closed_curve_as_ring) режет кривую
            # в t=0 и t=0.5 → здесь замкнутое ребро режем ТАМ ЖЕ.
            p_half = circ.point(0.5)
            if p_half is not None:
                try:
                    vm = brep_split_edge(ring_e, p_half)     # возвращает ВЕРШИНУ
                except Exception:
                    vm = None
                if vm is not None:
                    # второе ребро (от vm) — то, что появилось у вершины и не равно ring_e
                    e2 = None
                    for ce in list(vm.coedges) if hasattr(vm, "coedges") else []:
                        if ce.edge is not None and ce.edge is not ring_e:
                            e2 = ce.edge
                            break
                    if e2 is None:
                        for ee in body.all_edges():
                            if ee is ring_e:
                                continue
                            if ee.v_start is vm or ee.v_end is vm:
                                if isinstance(ee.curve, IntersectionCurve) or ee.curve is circ:
                                    e2 = ee
                                    break
                    ring_e.curve = circ; ring_e.t0 = 0.0; ring_e.t1 = 0.5
                    ring_e.flags.add("intersection")
                    if e2 is not None:
                        e2.curve = circ; e2.t0 = 0.5; e2.t1 = 1.0
                        e2.flags.add("intersection")
                        rings.append(e2)
    return rings


def _circle_inside_planar_face(circ, face, samples=24, tol=1e-7):
    """Окружность ЦЕЛИКОМ внутри trimmed-грани (не касается границ) → допустим ring-imprint.
    Иначе — разомкнутый случай (3.5.2)."""
    for i in range(samples):
        t = 2.0 * math.pi * (i + 0.31) / samples
        if not _point_in_trimmed_face(circ.point(t), face, tol):
            return False
    return True


def _circle_on_barrel_face(circ, face):
    """Замкнутая кривая-сечение лежит на КУСКЕ боковины (осевая координата строго внутри осевого
    диапазона грани). Отсекает фантомные пересечения с бесконечным продолжением поверхности.
    ПРОТОКОЛ: у коники берётся центр, у процедурной (маршированной) — осевой диапазон сэмплов
    (у квартики «центра» нет, но её точки обязаны лежать в осевом окне грани)."""
    surf = face.surface
    adir = _vec3c(surf.axis); c0 = _vec3c(surf.origin)
    lp = face.outer_loop()
    if lp is None or not lp.coedges:
        return False
    hs = [(ce.start_vertex().point - c0).dot(adir) for ce in lp.coedges]
    eps = 1e-7
    lo, hi = min(hs) + eps, max(hs) - eps
    center = getattr(circ, "center", None)
    if center is not None:
        h = (_vec3c(center) - c0).dot(adir)
        return lo < h < hi
    sf = getattr(circ, "sample_full", None)
    if not callable(sf):
        return False
    pts = [p for p in sf(24) if p is not None]
    if not pts:
        return False
    chs = [(p - c0).dot(adir) for p in pts]
    # кривая целиком в осевом окне грани (иначе это фантом/выход за торец)
    return lo < min(chs) and max(chs) < hi


def _curve_crosses_trimmed(curve, fa, fb, tol=1e-4):
    """Кривая пересечения поверхностей реально задевает ОБЕ trimmed-грани?"""
    for p in _curve_sample_points(curve, fa, fb):
        if _point_in_trimmed_face(p, fa, tol) and _point_in_trimmed_face(p, fb, tol):
            return True
    return False


def _steinmetz_saddles(sA, sB):
    """2 точки пересечения эллипсов Штейнмеца (равные цилиндры, пересекающиеся оси) = линия
    пересечения биссектрисных плоскостей `P + t·(w1×w2)` ∩ цилиндр A. P — точка пересечения
    осей. Возвращает [S1, S2] или [] (скрещённые/касание/нет 2 корней)."""
    w1 = _vec3c(sA.axis); w2 = _vec3c(sB.axis); r = sA.radius
    o1 = _vec3c(sA.origin); o2 = _vec3c(sB.origin)
    cross = w1.cross(w2); cl = cross.length()
    if cl < 1e-9:
        return []
    dP = o2 - o1
    if abs(dP.dot(cross)) > 1e-7 * max(1.0, dP.length()):
        return []                                     # оси скрещены — не тройник
    s = (dP.cross(w2)).dot(cross) / cross.dot(cross)
    P = o1 + w1 * s                                   # точка пересечения осей
    cdir = cross * (1.0 / cl)
    dP0 = P - o1
    b0 = dP0 - w1 * dP0.dot(w1)                        # радиальная часть P от оси A
    b1 = cdir - w1 * cdir.dot(w1)                      # радиальная часть направления
    A2 = b1.dot(b1); B2 = 2.0 * b0.dot(b1); C2 = b0.dot(b0) - r * r
    if A2 < 1e-15:
        return []
    disc = B2 * B2 - 4.0 * A2 * C2
    if disc < 1e-15:
        return []
    sd = math.sqrt(disc)
    return [P + cdir * ((-B2 + sd) / (2.0 * A2)), P + cdir * ((-B2 - sd) / (2.0 * A2))]


def _imprint_boundary_vertex(face, p, tol=1e-6):
    """Вершина на границе грани в точке p: существующая или через split ребра границы.
    Scale-aware фолбэк (Fable §5г): у шва после сплитов конец дуги отстоит на ~хорд-толеранс,
    абсолютный 1e-6 мигает → если строгий поиск пуст, пробуем более мягкий порог, прежде чем
    честно отказать."""
    v = _find_face_vertex_near(face, p, tol)
    if v is not None:
        return v
    e = _find_boundary_edge_containing(face, p, tol)
    if e is None:
        for _t in (1e-5, 1e-4, 1e-3):          # scale-aware эскалация порога
            v = _find_face_vertex_near(face, p, _t)
            if v is not None:
                return v
            e = _find_boundary_edge_containing(face, p, _t)
            if e is not None:
                break
    if e is None:
        raise CoreGapError(
            "imprint 3.5.2: entry/exit point (%.4g,%.4g,%.4g) is not on the face boundary" %
            (p.x, p.y, p.z))
    return brep_split_edge(e, p)


def _face_coedge_at(face, vertex):
    for lp in face.loops:
        for ce in lp.coedges:
            if ce.start_vertex() is vertex:
                return ce
    return None


_IMPRINT_SIDE_CHECK = False


def _imprint_path_into_face(face, pts, segs, tol=1e-6):
    """
    Вшить путь pts=[p0..pk] в грань (p0, pk — на границе; промежуточные — внутри). segs[i] =
    (curve, ta, tb) сегмента p_i→p_{i+1}. Spur-цепь lmev (слит) + финальный lmef. E+k, V+(k−1),
    F+1. Коэджи ищутся заново по вершинам после каждого оператора (грабля указателей).
    """
    v0 = _imprint_boundary_vertex(face, pts[0], tol)
    tip = v0
    spur_edges = []
    for i in range(1, len(pts) - 1):
        if tip is v0:
            he = _face_coedge_at_geo(face, tip, _path_dir_at(pts, segs, True))
        else:
            he = _face_coedge_at(face, tip)
        if he is None:
            raise CoreGapError("imprint 3.5.2: spur chain coedge not found")
        e, v = lmev(he, he, pts[i])
        cu, ta, tb = segs[i - 1]
        e.curve = cu; e.t0 = ta; e.t1 = tb
        e.flags.add("intersection")
        spur_edges.append(e)
        tip = v
    vk = _imprint_boundary_vertex(face, pts[-1], tol)
    if tip is v0:
        he_a = _face_coedge_at_geo(face, tip, _path_dir_at(pts, segs, True))
    else:
        he_a = _face_coedge_at(face, tip)
    he_b = _face_coedge_at_geo(face, vk, _path_dir_at(pts, segs, False))
    if he_a is None or he_b is None:
        raise CoreGapError("imprint 3.5.2: coedge for the final lmef not found")
    if he_a.loop is not he_b.loop:
        # путь соединяет РАЗНЫЕ петли грани (внешнюю с дыркой): это МОСТ — MEKR, грань не делится.
        # Порядок: (кольцевой, внешний) — иначе влитая дырка получает зеркальную сцепку бортов
        ne = lmekr(he_b, he_a)
        cu, ta, tb = segs[-1]
        ne.curve = cu; ne.t0 = ta; ne.t1 = tb
        ne.flags.add("intersection")
        _fix_outer_loop(face)
        return None, ne
    nf, ne = lmef(he_a, he_b)
    cu, ta, tb = segs[-1]
    ne.curve = cu; ne.t0 = ta; ne.t1 = tb
    ne.flags.add("intersection")
    if _IMPRINT_SIDE_CHECK:
        _check_imprint_sides(face, nf, pts, segs)
    if nf.surface is None:
        nf.surface = face.surface
    nf.orientation = face.orientation      # разрез грани НЕ меняет сторону материала
    split_loops = set()
    for _f in (face, nf):
        for _lp in _f.loops:
            for _ce in _lp.coedges:
                if _ce.edge is ne:
                    split_loops.add(_lp)
    _redistribute_holes(face, nf, split_loops)
    _fix_outer_loop(face)
    _fix_outer_loop(nf)
    return nf, ne


def _locate_face_for_path(body, surface, mid, pa, pb, tol=1e-6):
    """Грань для ОТКРЫТОГО пути (Fable-критерий тройника): среди граней той же поверхности —
    та, где midpoint строго ВНУТРИ И ОБА конца on_boundary (scale-aware). После сплитов боковина
    даёт несколько граней, и midpoint-only выбирает не ту (конец пути на чужой границе). Ноль
    подходящих → запас на midpoint-only (совместимость), затем None (честный отказ выше)."""
    btol = max(tol, 1e-4)
    cands = [f for f in body.faces() if f.surface is surface]
    for f in cands:
        if (_point_in_trimmed_face(mid, f, tol)
                and _point_on_face_boundary(f, pa, btol)
                and _point_on_face_boundary(f, pb, btol)):
            return f
    # midpoint-IN нечёток на стыке граней (дуга идёт вдоль общего ребра) → если РОВНО ОДНА грань
    # имеет ОБА конца на границе, путь терминирует именно в ней (Fable: оба конца — главный критерий)
    bothends = [f for f in cands
                if _point_on_face_boundary(f, pa, btol) and _point_on_face_boundary(f, pb, btol)]
    if len(bothends) == 1:
        return bothends[0]
    if len(bothends) > 1:
        for f in bothends:                       # среди нескольких — по midpoint
            if _point_in_trimmed_face(mid, f, tol):
                return f
        return bothends[0]
    for f in cands:
        if _point_in_trimmed_face(mid, f, tol):
            return f
    for f in cands:
        if _point_on_face_boundary(f, mid, tol):
            return f
    return None


def _locate_face_for_point(body, surface, p, tol=1e-6):
    """Грань тела с данной поверхностью, в чью trimmed-область попадает p (пере-локализация
    после сплитов). Граничные точки допускаются (сначала строгий тест, потом граница)."""
    cands = [f for f in body.faces() if f.surface is surface]
    for f in cands:
        if _point_in_trimmed_face(p, f, tol):
            return f
    for f in cands:
        if _point_on_face_boundary(f, p, tol):
            return f
    return None


def _segments_to_paths(segments, faces_of_body, body, tol=1e-5):
    """
    Сеть сегментов [(surface, pmid, pa, pb, curve, ta, tb)] грани → пути. Узлы снап tol.
    Возвращает список путей: (surface, [pts], [seg_meta]). Узел на границе грани = конец пути.
    """
    # группировка по поверхности
    from collections import defaultdict
    by_surf = defaultdict(list)
    for s in segments:
        by_surf[id(s[0])].append(s)
    paths = []
    for _, segs in by_surf.items():
        surface = segs[0][0]
        # узлы
        def key(p):
            return (round(p.x, 5), round(p.y, 5), round(p.z, 5))
        adj = defaultdict(list)
        for si, s in enumerate(segs):
            adj[key(s[2])].append((si, True))
            adj[key(s[3])].append((si, False))
        # граничность узла: лежит ли на границе КАКОЙ-ЛИБО грани тела с этой поверхностью
        def boundary_node(p):
            for f in body.faces():
                if f.surface is surface and _point_on_face_boundary(f, p, tol):
                    return True
            return False
        deg = {k: len(v) for k, v in adj.items()}
        for k, dg in deg.items():
            if dg > 2:
                raise CoreGapError("imprint 3.5.2: network node of degree %d (branching) — v2" % dg)
        used = set()
        # старт с граничных узлов степени 1
        node_pt = {}
        for si, s in enumerate(segs):
            node_pt[key(s[2])] = s[2]; node_pt[key(s[3])] = s[3]
        for k, dg in list(deg.items()):
            if dg != 1:
                continue
            (si, fwd) = adj[k][0]
            if si in used:
                continue
            if not boundary_node(node_pt[k]):
                raise CoreGapError("imprint 3.5.2: dangling segment inside the face — v2")
            pts = [node_pt[k]]
            metas = []
            cur = (si, fwd)
            while True:
                si, fwd = cur
                used.add(si)
                s = segs[si]
                nxt_p = s[3] if fwd else s[2]
                pts.append(nxt_p)
                metas.append((s[4], s[5], s[6]))
                nk = key(nxt_p)
                cont = [x for x in adj[nk] if x[0] not in used]
                if not cont:
                    break
                cur = cont[0]
            paths.append((surface, pts, metas))
        # непокрытые сегменты (циклы без границы)
        leftover = [si for si in range(len(segs)) if si not in used]
        if leftover:
            raise CoreGapError("imprint 3.5.2: closed loop of segments that never reaches the boundary — v2")
    return paths


def _imprint_closed_path_into_face(face, pts, segs, tol=1e-6):
    """
    Вшить ЗАМКНУТЫЙ цикл сегментов (кольцо-остров) в грань: мост lmev от внешней петли к p0 +
    spur-цепь по узлам + lmef замыкает кольцо + kemr убивает мост (мультисегментное обобщение
    _imprint_ring). pts=[p0..pk-1] (без дубля замыкания), segs[i] = (curve,ta,tb) сегмента
    p_i→p_{i+1 mod k}. Возвращает (new_face, edges).
    """
    outer = face.outer_loop()
    if outer is None or not outer.coedges:
        raise CoreGapError("imprint 3.5.2: closed loop into a face without an outer loop")
    p0 = pts[0]
    # опорная вершина моста: ближайшая к p0; КОЭДЖ при ней — УГЛОВЫМ выбором по направлению
    # моста (у шовных вершин несколько инцидентов — рулетка _face_coedge_at давала кривые арки)
    vb = min((ce.start_vertex() for ce in outer.coedges),
             key=lambda v: (v.point - p0).length())
    _bd = p0 - vb.point
    _bl = _bd.length()
    _bd = _bd * (1.0 / _bl) if _bl > 1e-12 else None
    he_base = _face_coedge_at_geo(face, vb, _bd)
    bridge_e, v0 = lmev(he_base, he_base, p0)
    tip = v0
    ring_edges = []
    for i in range(1, len(pts)):
        if tip is v0:
            he = _face_coedge_at_geo(face, tip, _path_dir_at([p0, pts[1]], [segs[0]], True))
        else:
            he = _face_coedge_at(face, tip)
        e, v = lmev(he, he, pts[i])
        cu, ta, tb = segs[i - 1]
        e.curve = cu; e.t0 = ta; e.t1 = tb
        e.flags.add("intersection")
        ring_edges.append(e)
        tip = v
    he_a = _face_coedge_at_geo(face, tip,
                               _path_dir_at([pts[-1], p0], [segs[-1]], True))
    he_b = _face_coedge_at_geo(face, v0,
                               _path_dir_at([p0, pts[-1]], [segs[-1]], True))
    nf, ne = lmef(he_a, he_b)
    cu, ta, tb = segs[-1]
    ne.curve = cu; ne.t0 = ta; ne.t1 = tb
    ne.flags.add("intersection")
    ring_edges.append(ne)
    if nf.surface is None:
        nf.surface = face.surface
    nf.orientation = face.orientation      # разрез грани НЕ меняет сторону материала
    # kemr: убить мост → кольцо отцепляется во внутреннюю петлю. Мост мог уехать
    # с аркой lmef в НОВУЮ грань — искать в ОБЕИХ
    bridge_ce = None
    for _bf in (face, nf):
        for lp in _bf.loops:
            for ce in lp.coedges:
                if ce.edge is bridge_e:
                    bridge_ce = ce
                    break
            if bridge_ce:
                break
        if bridge_ce:
            break
    if bridge_ce is not None and bridge_ce.mate is not None and \
            bridge_ce.mate.loop is bridge_ce.loop:
        kemr(bridge_ce)
    split_loops = set()
    for _f in (face, nf):
        for _lp in _f.loops:
            for _ce in _lp.coedges:
                if _ce.edge is ne:
                    split_loops.add(_lp)
    _redistribute_holes(face, nf, split_loops)
    _fix_outer_loop(face)
    _fix_outer_loop(nf)
    return nf, ring_edges


def _collect_open_segments(curve, fa, fb, tol=1e-6):
    """
    Сегментация кривой пересечения границами ОБЕИХ trimmed-граней (ловушка №1: общие точки).
    → список (pa, pb, pmid, ta, tb) принятых сегментов (midpoint внутри обеих граней) и флаг
    closed_loop (кривая-окружность без кроссингов, целиком внутри обеих — кандидат в fast path).
    """
    kind, geo = _curve_geom_desc(curve)
    if kind is None:
        return None, False
    ts = sorted(set(_face_boundary_crossings(curve, fa, tol) +
                    _face_boundary_crossings(curve, fb, tol)))
    segs = []
    if curve.is_closed():                       # ПРОТОКОЛ: замкнутая кривая (коника/маршированная)
        if not ts:
            return [], True
        # период параметризации: коники — 2π, маршированная кривая — t∈[0,1]
        two_pi = 1.0 if kind == "march" else 2.0 * math.pi
        rejected = 0
        for i in range(len(ts)):
            ta = ts[i]
            tb = ts[(i + 1) % len(ts)]
            if i + 1 == len(ts):
                tb += two_pi
            if tb - ta < 1e-7:
                continue
            tm = (ta + tb) / 2
            pm = curve.point(tm)
            if _point_in_trimmed_face(pm, fa, tol) and _point_in_trimmed_face(pm, fb, tol):
                segs.append((curve.point(ta), curve.point(tb), pm, ta, tb))
            else:
                rejected += 1
        if rejected == 0 and segs:
            # ни один интервал не отвергнут → окружность ЦЕЛИКОМ внутри обеих граней
            # (кроссинги были лишь со швом/внутренними рёбрами) → это кольцо, fast path
            return [], True
    else:
        if len(ts) < 2:
            return [], False
        for i in range(len(ts) - 1):
            ta, tb = ts[i], ts[i + 1]
            if tb - ta < 1e-7:
                continue
            tm = (ta + tb) / 2
            pm = curve.point(tm)
            if _point_in_trimmed_face(pm, fa, tol) and _point_in_trimmed_face(pm, fb, tol):
                segs.append((curve.point(ta), curve.point(tb), pm, ta, tb))
    return segs, False


def _imprint_networks(body, segments, tol=1e-6):
    """
    Вшить сеть сегментов в тело: пути (граница→граница) и замкнутые циклы. Пере-локализация
    грани для каждого пути/цикла по midpoint (после каждого imprint грани дробятся).
    segments: [(surface, pmid, pa, pb, curve, ta, tb)].
    """
    if not segments:
        return
    paths, cycles = _split_paths_cycles(segments, body, tol=1e-5)
    for (surface, pts, metas) in paths:
        mid = None
        for i in range(len(pts) - 1):
            mid = (pts[i] + pts[i + 1]) * 0.5
            cu, ta, tb = metas[i]
            if isinstance(cu, (Circle, Ellipse)):
                mid = cu.point((ta + tb) / 2)      # ТОЧКА НА КРИВОЙ (не хорда) → верная грань
            break
        f = _locate_face_for_path(body, surface, mid, pts[0], pts[-1], tol)
        if f is None:
            raise CoreGapError("imprint 3.5.2: face for the path not found (localization)")
        _imprint_path_into_face(f, pts, metas, tol)
    for (surface, pts, metas) in cycles:
        cu, ta, tb = metas[0]
        mid = cu.point((ta + tb) / 2) if isinstance(cu, (Circle, Ellipse)) else (pts[0] + pts[1]) * 0.5
        f = _locate_face_for_point(body, surface, mid, tol)
        if f is None:
            raise CoreGapError("imprint 3.5.2: face for the loop not found (localization)")
        _imprint_closed_path_into_face(f, pts, metas, tol)


def _split_paths_cycles(segments, body, tol=1e-5):
    """
    Разделить сеть на открытые пути и замкнутые циклы (для _imprint_networks). КЛЮЧЕВОЕ ПРАВИЛО
    (3.5.2): узел, лежащий НА ГРАНИЦЕ грани (в т.ч. на шве!), ТЕРМИНИРУЕТ путь, даже при степени
    2 — иначе путь «проходит сквозь» граничное ребро без его расщепления, и разрез даёт
    коридорные грани с фазово-разорванными регионами. Циклы — только из узлов вне границ.
    """
    from collections import defaultdict
    by_surf = defaultdict(list)
    for s in segments:
        by_surf[id(s[0])].append(s)
    paths = []
    cycles = []
    for _, segs in by_surf.items():
        surface = segs[0][0]

        def key(p):
            return (round(p.x, 5), round(p.y, 5), round(p.z, 5))
        adj = defaultdict(list)
        node_pt = {}
        for si, s in enumerate(segs):
            adj[key(s[2])].append((si, True))
            adj[key(s[3])].append((si, False))
            node_pt[key(s[2])] = s[2]; node_pt[key(s[3])] = s[3]
        for k, lst in adj.items():
            if len(lst) > 2:
                raise CoreGapError("imprint 3.5.2: network node of degree %d — v2" % len(lst))
        bnd = {}
        for k, p in node_pt.items():
            onb = False
            for f in body.faces():
                if f.surface is surface and _point_on_face_boundary(f, p, tol):
                    onb = True
                    break
            bnd[k] = onb
        used = set()
        # пути: старт с узлов степени 1 И с граничных узлов; терминация на граничном узле
        starts = [k for k, lst in adj.items() if len(lst) == 1 or bnd[k]]
        for k in starts:
            for cur0 in adj[k]:
                if cur0[0] in used:
                    continue
                pts = [node_pt[k]]; metas = []
                cur = cur0
                while True:
                    si, fwd = cur
                    used.add(si)
                    s = segs[si]
                    nxt = s[3] if fwd else s[2]
                    pts.append(nxt)
                    metas.append((s[4], s[5], s[6]))
                    nk = key(nxt)
                    if bnd.get(nk, False):
                        break                        # граничный узел терминирует путь
                    cont = [x for x in adj[nk] if x[0] not in used]
                    if not cont:
                        break
                    cur = cont[0]
                paths.append((surface, pts, metas))
        # циклы из остатка (все узлы внутренние)
        for si0 in range(len(segs)):
            if si0 in used:
                continue
            s0 = segs[si0]
            pts = [s0[2]]; metas = []
            cur = (si0, True)
            while True:
                si, fwd = cur
                used.add(si)
                s = segs[si]
                nxt = s[3] if fwd else s[2]
                metas.append((s[4], s[5], s[6]))
                nk = key(nxt)
                if nk == key(pts[0]):
                    break
                pts.append(nxt)
                cont = [x for x in adj[nk] if x[0] not in used]
                if not cont:
                    raise CoreGapError("imprint 3.5.2: unclosed remainder of the network")
                cur = cont[0]
            cycles.append((surface, pts, metas))
    return paths, cycles


def _redistribute_holes(face, nf, split_loops):
    """
    После lmef-разреза грани (3.5.2): дырочные петли исходной грани не знают о разрезе и могли
    остаться не на той стороне. Для каждой петли вне split_loops: тест точки петли в UV против
    внешних петель обеих граней → перевесить куда попала. Без этого _fix_outer_loop может
    объявить дырку внешней петлёй (площадь больше куска) — грань-нонсенс.
    """
    surf = face.surface
    if surf is None:
        return
    cand_loops = [lp for lp in list(face.loops) if lp not in split_loops]
    if not cand_loops:
        return
    nf_outer = None
    for lp in nf.loops:
        if lp in split_loops:
            nf_outer = lp
            break
    if nf_outer is None:
        nf_outer = nf.loops[0] if nf.loops else None
    old_outer = None
    for lp in face.loops:
        if lp in split_loops:
            old_outer = lp
            break
    if nf_outer is None or old_outer is None:
        return
    # ДВУСТОРОННЕЕ перевешивание (3.5.2): kemr после closed-imprint кладёт дыру в грань
    # МОСТА, которая может быть любой из двух — тестируем петли ОБЕИХ граней
    cand_new = [lp for lp in list(nf.loops) if lp not in split_loops]
    for lp, src_f, dst_f, dst_outer in \
            [(lp, face, nf, nf_outer) for lp in cand_loops] + \
            [(lp, nf, face, old_outer) for lp in cand_new]:
        if not lp.coedges:
            continue
        v = lp.coedges[0].start_vertex()
        if v is None:
            continue
        try:
            if type(surf).__name__ == "CylinderSurface":
                # цилиндр: меридианный однопетлевой тест (even-odd в развёртке врёт на лентах)
                in_dst = _cyl_face_contains(dst_f, v.point, only_loops=[dst_outer])
            else:
                uv = surf.project(v.point)
                in_dst = _point_in_uv_loop(uv, dst_outer, surf)
        except Exception:
            in_dst = False
        if in_dst:
            src_f.loops.remove(lp)
            dst_f.loops.append(lp)
            lp.face = dst_f


def _coedge_dir_at(ce, vertex, outgoing=True):
    """Касательное направление коэджа в вершине: outgoing=True — от vertex вдоль коэджа
    (vertex = старт), False — от vertex назад против коэджа (vertex = конец). Дуги — точный
    фазовый сдвиг, линии/хорды — по вершинам."""
    e = ce.edge
    if e is None:
        return None
    c = e.curve
    sv = ce.start_vertex()
    other = e.v_end if sv is e.v_start else e.v_start
    a, bpt = (vertex.point, other.point) if outgoing else (vertex.point, sv.point)
    if c is not None and type(c).__name__ in ("Circle", "Ellipse"):
        # ТОЧНАЯ фазовая касательная (не хорда!): фаза через param_of_point (круг: atan2;
        # эллипс: эксцентр. аномалия). Эллипс раньше падал в else→ХОРДУ → сектор GWB в седле
        # решался по хордам → straddle. Знак шага — через ЛИФТ обеих фаз в окно дуги [t0..t1].
        ph0 = c.param_of_point(a)
        ph1 = c.param_of_point(bpt)
        t0e, t1e = e.t0, e.t1
        dd = None
        if t0e is not None and t1e is not None and t1e - t0e > 1e-9:
            l0 = _lift_phase(ph0, t0e - 1e-6, t1e + 1e-6)
            l1 = _lift_phase(ph1, t0e - 1e-6, t1e + 1e-6)
            if l0 is not None and l1 is not None:
                dd = l1 - l0
        if dd is None:
            dd = ph1 - ph0
            while dd > math.pi:
                dd -= 2 * math.pi
            while dd < -math.pi:
                dd += 2 * math.pi
        if abs(dd) < 1e-12:
            dd = 1e-3
        p2 = c.point(ph0 + math.copysign(1e-4, dd))
        v = p2 - a
    else:
        v = bpt - a
    L = v.length()
    return v * (1.0 / L) if L > 1e-15 else None


def _path_dir_at(pts, metas, at_start):
    """Направление пути из его конечной вершины внутрь пути (at_start: из pts[0] к pts[1];
    иначе из pts[-1] к pts[-2])."""
    if at_start:
        a, bpt = pts[0], pts[1]
        cu, ta, tb = metas[0]
    else:
        a, bpt = pts[-1], pts[-2]
        cu, ta, tb = metas[-1]
    if isinstance(cu, (Circle, Ellipse)):
        ph0 = cu.param_of_point(a)
        ph1 = cu.param_of_point(bpt)
        l0 = _lift_phase(ph0, ta - 1e-6, tb + 1e-6)
        l1 = _lift_phase(ph1, ta - 1e-6, tb + 1e-6)
        if l0 is not None and l1 is not None:
            dd = l1 - l0
        else:
            dd = ph1 - ph0
            while dd > math.pi:
                dd -= 2 * math.pi
            while dd < -math.pi:
                dd += 2 * math.pi
        p2 = cu.point(ph0 + math.copysign(1e-4, dd if abs(dd) > 1e-12 else 1.0))
        v = p2 - a
    else:
        v = bpt - a
    L = v.length()
    return v * (1.0 / L) if L > 1e-15 else None


def _seam_uside_of_chain(ce, surf, u_seam, tol=1e-3):
    """Сторона щели шва (знак δu от u_seam), которой принадлежит слот коэджа ce на
    периодической грани. Идём по кольцу вперёд от ce (и назад от ce.prev при неудаче),
    берём первый ОТКРЫТЫЙ не-осевой коэдж и его ближайший к вершине сэмпл вне шва.
    Замкнутые рёбра (v_start is v_end) пропускаем: направление их обхода в данных
    не определено (флаг orientation не согласован с кольцом), а для стороны щели
    они и не нужны — с обеих сторон от шва найдётся открытая дуга."""
    def _u_of(p):
        e1f, e2f = surf.frame()
        d = p - surf.origin
        return math.atan2(d.dot(e2f), d.dot(e1f))

    def _samples(he, from_start):
        e = he.edge
        if e is None or e.v_start is e.v_end:
            return None                     # dangling или замкнутое — пропустить
        c = e.curve
        sv = he.start_vertex().point
        if c is not None and e.t0 is not None and e.t1 is not None and \
                type(c).__name__ in ("Circle", "Ellipse"):
            pa, pb = c.point(e.t0), c.point(e.t1)
            ta, tb = (e.t0, e.t1) if (pa - sv).length() <= (pb - sv).length() \
                else (e.t1, e.t0)
            if not from_start:
                ta, tb = tb, ta
            return [c.point(ta + (tb - ta) * k / 8.0) for k in range(1, 9)]
        a = sv
        b = e.v_end.point if he.start_vertex() is e.v_start else e.v_start.point
        if not from_start:
            a, b = b, a
        return [a + (b - a) * (k / 8.0) for k in range(1, 9)]

    for forward in (True, False):
        he = ce if forward else ce.prev
        for _ in range(64):
            if he is None:
                break
            e = he.edge
            if e is None or e.v_start is e.v_end:
                break                       # замкнутое/dangling: сторона щели через него
                                            # НЕ переносится — обрываем это направление
            ss = _samples(he, from_start=forward)
            if ss is not None:
                found = None
                for q in ss:
                    du = _u_of(q) - u_seam
                    while du > math.pi:
                        du -= 2.0 * math.pi
                    while du < -math.pi:
                        du += 2.0 * math.pi
                    if abs(du) > tol:
                        found = 1.0 if du > 0 else -1.0
                        break
                if found is not None:
                    return found
            he = he.next if forward else he.prev
    return None


def _face_coedge_at_geo(face, vertex, dir_path):
    """
    Коэдж петель грани, стартующий в vertex, в чей УГЛОВОЙ СЕКТОР (между направлением prev
    из вершины и направлением самого коэджа) попадает dir_path (GWB-каноника выбора полуребра).
    Критично для вершин с несколькими инцидентами одной петли (шовные вершины!).
    """
    cands = []
    for lp in face.loops:
        for ce in lp.coedges:
            if ce.start_vertex() is vertex:
                cands.append(ce)
    if not cands:
        return None
    if len(cands) == 1 or dir_path is None:
        return cands[0]
    # ── ШОВ-ВЕРТЕКС (все кандидаты — осевые куски шва): угловой сектор ВЫРОЖДЕН.
    # У обоих слотов пары (a, b) — одни и те же два антипараллельных направления вдоль
    # шва; локальные углы принципиально не знают, какой цепочке щели принадлежит какая
    # сторона (это глобальный, а не локальный факт). Дискриминатор — u-lift: путь
    # притыкается к цепочке СВОЕЙ стороны шва (знак δu пути от шва == знак δu цепочки).
    surf = face.surface
    if isinstance(surf, CylinderSurface):
        ax = surf.axis

        def _axial_line(ce):
            e = ce.edge
            c = e.curve if e is not None else None
            if c is None or not hasattr(c, "direction"):
                return False
            d = _vec3c(c.direction)
            L = d.length()
            if L < 1e-12:
                return False
            return abs(abs((d * (1.0 / L)).dot(ax)) - 1.0) < 1e-9

        if all(_axial_line(ce) for ce in cands):
            e1f, e2f = surf.frame()
            dvtx = vertex.point - surf.origin
            u_seam = math.atan2(dvtx.dot(e2f), dvtx.dot(e1f))
            rad = surf._radial(vertex.point)
            rl = rad.length()
            if rl > 1e-12:
                t_u = ax.cross(rad * (1.0 / rl))       # направление +u в вершине
                sp = t_u.dot(_vec3c(dir_path))
                if abs(sp) > 1e-9:
                    want = 1.0 if sp > 0 else -1.0
                    for ce in cands:
                        s = _seam_uside_of_chain(ce, surf, u_seam)
                        if s is not None and s == want:
                            return ce
            # сторону определить не удалось — падаем в общий сектор ниже
    # нормаль ГРАНИ в вершине — С УЧЁТОМ face.orientation (флипнутые грани иначе дают
    # зеркальный сектор и выбор не того борта у шовных вершин!)
    try:
        n = _face_normal_at(face, vertex.point)
    except Exception:
        n = getattr(face.surface, "normal", None)
        if n is None:
            return cands[0]
    n = _vec3c(n)
    nl = n.length()
    if nl < 1e-12:
        return cands[0]
    n = n * (1.0 / nl)

    def flat(x):
        y = x - n * n.dot(x)
        L = y.length()
        return y * (1.0 / L) if L > 1e-12 else None

    best = None
    for ce in cands:
        a = _coedge_dir_at(ce, vertex, outgoing=True)
        prv = ce.prev
        b = _coedge_dir_at(prv, vertex, outgoing=False) if prv is not None else None
        a = flat(a) if a is not None else None
        b = flat(b) if b is not None else None
        d = flat(dir_path)
        if a is None or b is None or d is None:
            continue

        def ang(x):
            # угол от b к x вокруг n, в (0, 2π]
            s = n.dot(b.cross(x))
            cc = b.dot(x)
            t = math.atan2(s, cc)
            if t <= 1e-12:
                t += 2 * math.pi
            return t
        aa = ang(a)
        ad = ang(d)
        # материал внутреннего угла (CCW-обход петли вокруг n) = сектор ОТ a ДО b против
        # часовой ⇒ d в секторе ⇔ ang(d) > ang(a). (Проверено на эталонном CCW-квадрате:
        # вершина (0,0), prev из (0,1), ce к (1,0), материал — первый квадрант.)
        if ad > aa + 1e-12:
            return ce
        if best is None or aa - ad < best[0]:
            best = (aa - ad, ce)
    return best[1] if best is not None else cands[0]


def _check_imprint_sides(face, nf, pts, segs):
    """ОТЛАДОЧНЫЙ инвариант B-3.5.2: после lmef-разреза точки по обе стороны середины пути
    обязаны лежать в РАЗНЫХ гранях (face vs nf). Нарушение = разрез утащил чужую арку."""
    try:
        k = len(segs) // 2
        cu, ta, tb = segs[k]
        tm = (ta + tb) / 2.0
        pm = cu.point(tm) if cu is not None else (pts[k] + pts[k + 1]) * 0.5
        if isinstance(cu, Circle):
            d = pm - _vec3c(cu.center)
            ph = math.atan2(d.dot(_vec3c(cu.v_dir)), d.dot(_vec3c(cu.u_dir)))
            tang = _vec3c(cu.axis).cross(d)
        else:
            tang = _vec3c(cu.direction) if cu is not None else (pts[k + 1] - pts[k])
        tl = tang.length()
        if tl < 1e-12:
            return
        tang = tang * (1.0 / tl)
        n = _face_normal_at(face, pm)
        side = n.cross(tang)
        sl = side.length()
        if sl < 1e-12:
            return
        side = side * (1.0 / sl)
        for eps in (1e-3, 3e-3):
            pp = pm + side * eps
            pm2 = pm - side * eps
            # спроецировать на поверхность (для цилиндра сдвиг уводит с поверхности)
            surf = face.surface
            if type(surf).__name__ == "CylinderSurface":
                for q in ("pp", "pm2"):
                    v = pp if q == "pp" else pm2
                    o = _vec3c(surf.origin); ax = _vec3c(surf.axis)
                    axl = ax.length(); ax = ax * (1.0 / axl)
                    h = (v - o).dot(ax)
                    r = v - o - ax * h
                    rl = r.length()
                    if rl > 1e-12:
                        v2 = o + ax * h + r * (surf.radius / rl)
                        if q == "pp":
                            pp = v2
                        else:
                            pm2 = v2
            a1 = _point_in_trimmed_face(pp, face)
            a2 = _point_in_trimmed_face(pp, nf)
            b1 = _point_in_trimmed_face(pm2, face)
            b2 = _point_in_trimmed_face(pm2, nf)
            if (a1 or a2) and (b1 or b2):
                ok = (a1 != a2) and (b1 != b2) and (a1 != b1)
                if not ok:
                    _warnings.warn(GeometryWarning(
                        "cut side check: pm=(%.3f,%.3f,%.3f) p+: face=%s nf=%s | p-: face=%s nf=%s | surf=%s"
                        % (pm.x, pm.y, pm.z, a1, a2, b1, b2, type(face.surface).__name__)), stacklevel=2)
                return
    except Micro3DError as ex:                      # отладочная проверка (флаг выкл): отказ — предупреждением
        _warnings.warn(GeometryWarning("cut side check failed: %s" % ex), stacklevel=2)


def _seam_angle_of(edge, surf):
    """Угловое положение шва на цилиндре/конусе (в параметре v поверхности)."""
    try:
        return surf.project(edge.v_start.point)[1]
    except Exception:
        return None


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


def seam_conflicts(face, curves, tol=1e-6):
    """Пересекает ли хоть одна замкнутая кривая шов этой грани (трансверсально)?

    Расширение детектора Захода 3: тот проверял кривую ВДОЛЬ шва, а этот случай — ЧЕРЕЗ него.
    """
    s = face.surface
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
    A = шов.v_start.point
    B = шов.v_end.point
    d = B - A
    L2 = d.dot(d)
    if L2 < 1e-24:
        return False
    for c in curves or ():
        sf = getattr(c, "sample_full", None)
        pts = []
        if callable(sf):
            try:
                pts = [p for p in sf(64) if p is not None]
            except Exception:
                pts = []
        if not pts:
            continue
        for p in pts:
            t = max(0.0, min(1.0, (p - A).dot(d) / L2))
            if (p - (A + d * t)).length() < tol:
                return True
    return False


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
