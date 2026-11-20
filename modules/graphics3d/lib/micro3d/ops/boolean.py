# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ops.boolean — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.limits import _builder_h
from ..brep.align import brep_normalize, reverse_loop
from ..brep.primitives import (make_cylinder_brep)
from ..brep.query import (_point_on_face_boundary, _point_in_trimmed_face)
from ..brep.topology import (_brep_remove_face, brep_clone, brep_translate)
from ..core.constants import (_PMC_IN, _PMC_ON, _PMC_OUT)
from ..core.linalg import (Vec3, _vec3c)
from ..geom.conic import (_CONIC_EMPTY)
from ..geom.curve import (Circle, Ellipse, IntersectionCurve, Line, _conic_to_curve)
from ..geom.surface import (CylinderSurface, PlaneSurface, ConeSurface as _ConeS)
from .classify import (_check_curve_crosses_rim, _check_degenerate_pairs, _check_seam_conflict, _classify_brep_face, _classify_face_vs_body)
from .imprint import (rotate_seam, rotate_seam, seam_conflicts, _circle_inside_planar_face, _circle_on_barrel_face, _circle_seam_point, _closed_polyline, _collect_open_segments, _curve_crosses_trimmed, _imprint_circles_into_barrel, _imprint_networks, _imprint_ring, _imprint_seam_circles)
from .sew import (_brep_sew_coincident, _brep_sew_edges, _brep_weld_vertices)
from ..core.errors import CoreGapError, GeometryCoreError, MalformedError, UnsupportedError


# ═════════════════════════════════════════════════════════════════════════════

# --- B-3.1 Фаза 1: INTERSECTION (кривые пересечения граней двух тел) ---

def _brep_face_intersections(faces_a, faces_b, *, h=None):
    """
    Найти кривые пересечения граней тела A с гранями тела B (B-3.1). Возвращает список
    (faceA, faceB, curve) где curve — Curve (аналитическая или IntersectionCurve). Только
    трансверсальные пересечения. bbox-фильтр опущен (грани примитивов — немного).
    """
    h = _builder_h(h)
    _fear_boolean(h, faces_a, faces_b)
    h.charge(len(faces_a) * len(faces_b) * 256)
    out = []
    for fa in faces_a:
        for fb in faces_b:
            try:
                conics = fa.surface.intersect(fb.surface, h=h)
            except (UnsupportedError, ArithmeticError, ValueError):
                continue
            for cn in conics:
                if cn.kind == _CONIC_EMPTY:
                    continue
                if cn.lines is not None:
                    # маршевая полилиния → IntersectionCurve (процедурная)
                    h.stress_amount(len(cn.lines) / 16)
                    with h.scope():
                        h.charge(len(cn.lines) * 48)
                        curve = IntersectionCurve(fa.surface, fb.surface, polyline=cn.lines,
                                                  closed=_closed_polyline(cn.lines))
                        rec = curve.recognize()
                    got = rec or curve
                    # ФИЛЬТР ОБЯЗАТЕЛЕН И ЗДЕСЬ. Раньше он стоял только в ветке коник, и
                    # МАРШИРОВАННЫЕ кривые от бесконечных поверхностей проходили насквозь:
                    # у Г-профиля боковые плоскости × конус потая давали гиперболы далеко от
                    # обеих граней (x[21.9,46] z[28,39] при конусе в z[9.8,12]), и топология
                    # ломалась — χ−R становился НЕЧЁТНЫМ (−1), чего у замкнутого тела не бывает.
                    if _curve_touches_faces(got, fa, fb):
                        out.append((fa, fb, got))
                else:
                    c = _conic_to_curve(cn)
                    if c is not None and _curve_touches_faces(c, fa, fb):
                        out.append((fa, fb, c))
    return out




def _brep_classify_and_merge(body_a, body_b, quads_a, quads_b, op="difference"):
    """
    Фазы 3-4 общего булеана (этап 3.5.1): классификация граней обоих тел по PMC относительно
    другого тела + отбор по операции + merge (перенос граней + sew + weld). Тела уже imprinted.
    op: "difference" (A−B), "union" (A∪B), "intersection" (A∩B). Возвращает body_a (результат).
    Таблица отбора (грань тела A относительно B):
      difference: оставить A-грани OUT B; B-грани IN A (с инверсией нормали → стенка).
      union:      оставить A-грани OUT B; B-грани OUT A.
      intersection: оставить A-грани IN B; B-грани IN A.
    """
    # классифицировать и отобрать грани тела A
    keep_a_out = []   # грани A снаружи B
    keep_a_in = []    # грани A внутри B
    for f in list(body_a.faces()):
        if f.surface is None:
            continue
        cls = _classify_brep_face(f, quads_b)
        if cls == _PMC_OUT:
            keep_a_out.append(f)
        elif cls == _PMC_IN:
            keep_a_in.append(f)
    keep_b_out = []
    keep_b_in = []
    for f in list(body_b.faces()):
        if f.surface is None:
            continue
        cls = _classify_brep_face(f, quads_a)
        if cls == _PMC_OUT:
            keep_b_out.append(f)
        elif cls == _PMC_IN:
            keep_b_in.append(f)
    # отбор по операции
    if op == "difference":
        del_a = keep_a_in; keep_b = keep_b_in; del_b = keep_b_out
    elif op == "union":
        del_a = keep_a_in; keep_b = keep_b_out; del_b = keep_b_in
    elif op == "intersection":
        del_a = keep_a_out; keep_b = keep_b_in; del_b = keep_b_out
    else:
        raise GeometryCoreError("op: difference|union|intersection")
    # удалить ненужные грани A
    for f in del_a:
        _brep_remove_face(body_a, f)
    # удалить ненужные грани B
    for f in del_b:
        _brep_remove_face(body_b, f)
    # перенести оставшиеся грани B в тело A
    shell = body_a.solids[0].shells[0]
    for f in list(body_b.faces()):
        if f.surface is not None:
            shell.faces.append(f); f.shell = shell
    # sew: склеить совпадающие свободные рёбра
    _brep_sew_coincident(body_a)
    _brep_weld_vertices(body_a)
    return body_a


@armed(size_of=lambda b, *a, **k: sum(len(l.coedges) for f in b.faces() for l in f.loops))
def brep_cut_cylinder_hole(box_brep, axis_z_radius, z_top, z_bot, hole_z_top, hole_z_bot):
    """
    Просверлить сквозное цилиндрическое отверстие в кубе через B-rep булеан (B-3.4, конвейер
    Fable: imprint→classify→remove→sew→weld). Результат — снова B-rep со стенкой = аналитической
    CylinderSurface, режется повторно. Отверстие по оси Z, радиус r, грани куба на hole_z_top/bot.
    Возвращает box_brep (модифицированный). Приёмка: куб4−цил = (10,15,7), genus H=1.
    """
    r = axis_z_radius
    # 1. imprint окружностей в верхнюю/нижнюю грани куба (кольцо + диск)
    for zc in (hole_z_top, hole_z_bot):
        face = None
        for f in box_brep.faces():
            if f.surface is None or type(f.surface).__name__ != "PlaneSurface":
                continue
            n = f.surface.normal
            if abs(abs(n.z) - 1) < 0.1 and abs(f.surface.origin.z - zc) < 1e-6:
                face = f; break
        if face is not None:
            circ = Circle((0, 0, zc), r, Vec3(0, 0, 1), Vec3(1, 0, 0), Vec3(0, 1, 0))
            _imprint_ring(face, circ, (r, 0, zc))
    # 2. построить цилиндр-инструмент, imprint окружностей в его боковину
    cyl = make_cylinder_brep(r, z_top - z_bot)
    brep_translate(cyl, (0, 0, z_bot))
    bok = None
    for f in cyl.faces():
        if type(f.surface).__name__ == "CylinderSurface":
            bok = f; break
    _imprint_seam_circles(cyl, bok, [hole_z_bot, hole_z_top], r)
    # 3. классификация: удалить диски куба (IN цилиндра), оставить средний пояс цилиндра (IN куба)
    cyl_quads = [CylinderSurface((0, 0, 0), (0, 0, 1), r),
                 PlaneSurface((0, 0, z_top), (0, 0, 1)), PlaneSurface((0, 0, z_bot), (0, 0, -1))]
    box_quads = [f.surface for f in box_brep.faces()
                 if f.surface is not None and type(f.surface).__name__ == "PlaneSurface"
                 and len(f.loops) == 1]
    for f in [f for f in box_brep.faces()
              if f.surface and _classify_brep_face(f, cyl_quads) == _PMC_IN]:
        _brep_remove_face(box_brep, f)
    for f in [f for f in cyl.faces()
              if f.surface and _classify_brep_face(f, box_quads) != _PMC_IN]:
        _brep_remove_face(cyl, f)
    # 4. перенести стенку (средний пояс) в куб
    walls = [f for f in cyl.faces() if f.surface]
    shell = box_brep.solids[0].shells[0]
    for w in walls:
        shell.faces.append(w); w.shell = shell
    # 5. sew: склеить совпадающие окружности (край дырки куба + край стенки)
    free = [e for e in box_brep.all_edges() if len(e.coedges) == 1]
    from collections import defaultdict as _dd
    byz = _dd(list)
    for e in free:
        if hasattr(e.curve, "center"):
            byz[round(e.curve.center.z, 4)].append(e)
    for z, edges in byz.items():
        if len(edges) == 2:
            _brep_sew_edges(edges[0], edges[1])
    # 6. слить совпадающие вершины (ловушка №1)
    _brep_weld_vertices(box_brep)
    return box_brep


_TEE_WIP = True   # тройник боковина∩боковина ЗАКРЫТ (нормаль+касательная+шов-вертекс u-lift), CSG 0/0 tee90+tee60


def _imprint_tee_jobs(body_a, body_b, tee_jobs, ids_a, tol):
    """Тройник (боковина+боковина) по СХЕМЕ FABLE (3 фазы, сходимость структурная):
    Ф1 — закрытые коники (эллипс-1) closed-imprint на ОБЕ боковины → граница.
    Ф2 — каждую оставшуюся конику сегментировать ОДИН раз против ОБНОВЛЁННЫХ граней с
         (fa,fb)-семантикой: кресты с эллипсом-1 = честные кривая×граница (солвер разведён),
         кресты с ЧУЖИМ швом — тоже в ts (корм для sew: даёт идентичные куски рёбер на A и B).
    Ф3 — вшить ВСЕ пути батчем: staleness НЕТ по построению (пути не пересекаются в интерьере,
         все взаимные точки — узлы), перелокализация per-путь уже в _imprint_networks. |путей|
         фиксировано → каждый вшивается ровно раз. Плюс фильтр идемпотентности (midpoint на
         границе → уже вшито, отбросить).
    СТАТУС: Ф1 чист; Ф2/Ф3 — сегментация даёт НЕЧЁТНОЕ число крестов границы A у шва (3 пути
    треугольником меж 2 сёдел+шов, path седло→седло падает на локализации). Ревью Fable (машинерия
    _split_paths_cycles/спуры чужого шва). Гейт до фикса."""
    if not _TEE_WIP:
        raise CoreGapError(
            "brep_boolean: tee side∩side — F2 segmentation (odd crossings at the seam) is under Fable's review; "
            "geometry/ellipse-1/solvers/sew are ready (see PLAN journal)")
    from collections import defaultdict
    groups = defaultdict(list)
    for (fa, fb, curve) in tee_jobs:
        groups[frozenset((id(fa), id(fb)))].append((fa, fb, curve))
    for _, jobs in groups.items():
        fa0, fb0, _c = jobs[0]
        barA_body = body_a if id(fa0) in ids_a else body_b
        barB_body = body_b if barA_body is body_a else body_a
        barA_face = fa0 if id(fa0) in ids_a else fb0
        barB_face = fb0 if barA_face is fa0 else fa0
        conics = [j[2] for j in jobs]
        # Ф1
        _imprint_circles_into_barrel(barA_body, barA_face, [conics[0]], other_body=barB_body)
        _imprint_circles_into_barrel(barB_body, barB_face, [conics[0]], other_body=barA_body)
        # Ф2 + Ф3
        for c in conics[1:]:
            # (Fable #4) Петля, НЕ пересекающая обновлённую границу ни на одном теле, — это
            # ВТОРАЯ ЗАМКНУТАЯ петля (вход/выход патрубка у неравных труб), а не остаток
            # эллипса: ей нечего сегментировать — вшиваем закрытой, как conics[0]. Раньше
            # пустой seg_net означал «выбросить» → терялось кольцо/поясок на обоих телах.
            crosses = False
            for bd, other in ((barA_body, barB_body), (barB_body, barA_body)):
                for f in (x for x in bd.faces() if isinstance(x.surface, CylinderSurface)):
                    for of in (x for x in other.faces() if isinstance(x.surface, CylinderSurface)):
                        segs, _cl = _collect_open_segments(c, f, of, tol)
                        if segs:
                            crosses = True
                            break
                    if crosses:
                        break
                if crosses:
                    break
            if not crosses and c.is_closed():
                _imprint_circles_into_barrel(barA_body, barA_face, [c], other_body=barB_body)
                _imprint_circles_into_barrel(barB_body, barB_face, [c], other_body=barA_body)
                continue
            for bd, other in ((barA_body, barB_body), (barB_body, barA_body)):
                seg_net = []
                seen = set()
                bfaces = [f for f in bd.faces() if isinstance(f.surface, CylinderSurface)]
                ofaces = [f for f in other.faces() if isinstance(f.surface, CylinderSurface)]
                for f in bfaces:
                    for of in ofaces:
                        segs, _cl = _collect_open_segments(c, f, of, tol)
                        if not segs:
                            continue
                        for (pa, pb, pm, ta, tb) in segs:
                            k = (round(ta, 6), round(tb, 6))
                            if k in seen:
                                continue
                            # идемпотентность (Fable): midpoint НА границе целевой грани → уже
                            # вшито → отбросить (гасит повторный детект наглухо, scale-aware порог)
                            if _point_on_face_boundary(f, pm, max(tol, 1e-4)):
                                continue
                            seen.add(k)
                            seg_net.append((f.surface, pm, pa, pb, c, ta, tb))
                if seg_net:
                    _imprint_networks(bd, seg_net, tol)



def _angle_around(face, p):
    """Угол точки вокруг оси боковины, от репера по вершине шва (0 = шов)."""
    s = face.surface
    o = _vec3c(s.origin); ax = _vec3c(s.axis); ax = ax * (1.0 / ax.length())
    return o, ax


def _seam_of_face(face):
    for lp in face.loops:
        for ce in lp.coedges:
            e = ce.edge
            if e is not None and "seam" in getattr(e, "flags", ()):
                return e
    return None


def _auto_rotate_seams(body_a, body_b, pairs, tol=1e-6, *, h=None):
    """СДВИГ ШВА ПЕРЕД IMPRINT (S5, Fable; план Захода 3 п.1): если замкнутая кривая
    пересечения на боковине пересекает её шов ТРАНСВЕРСАЛЬНО (шов лежит строго внутри углового
    размаха кривой, а кривая не обматывает ось), ring-путь вшил бы её как кольцо, сквозь которое
    проходит ребро внешней петли — I7, «кольцо на шве» (патрубок: 174 разрыва). Топологически
    класс не обрабатываем — поворачиваем шов на угол, свободный от всех кривых этой грани, с
    запасом. Если свободного угла нет — честный отказ."""
    h = _builder_h(h)
    h.stress()
    rotated = False
    spans = {}                      # id(face) → (face, brep, [(lo, hi)...] в углах от шва)
    for fa, fb, curve in pairs:
        for f, brep in ((fa, body_a), (fb, body_b)):
            if type(f.surface).__name__ not in ("CylinderSurface", "ConeSurface"):
                continue
            seam = _seam_of_face(f)
            if seam is None:
                continue
            sf = getattr(curve, "sample_full", None)
            if not callable(sf):
                continue
            h.stress_amount(96)
            try:
                pts = [q for q in sf(96) if q is not None]
            except (UnsupportedError, ArithmeticError, ValueError):
                continue
            if len(pts) < 8:
                continue
            o, ax = _angle_around(f, None)
            rs = seam.v_start.point - o; rs = rs - ax * rs.dot(ax)
            if rs.length() < 1e-12:
                continue
            u = rs * (1.0 / rs.length()); v = ax.cross(u)
            angs = []
            for q in pts:
                d = q - o; d = d - ax * d.dot(ax)
                if d.length() < 1e-12:
                    continue
                angs.append(math.atan2(d.dot(v), d.dot(u)))
            if not angs:
                continue
            # размотка вдоль кривой; обмотка оси (дрейф ≈ 2π) — не кольцо, band-путь, шов не мешает
            unw = [angs[0]]
            for a in angs[1:]:
                while a - unw[-1] > math.pi: a -= 2 * math.pi
                while unw[-1] - a > math.pi: a += 2 * math.pi
                unw.append(a)
            if abs(unw[-1] - unw[0]) > math.pi:
                continue
            lo, hi = min(unw), max(unw)
            if hi - lo >= 2 * math.pi - 1e-6:
                continue
            spans.setdefault(id(f), (f, brep, []))[2].append((lo, hi))
    for _fid, (f, brep, sp) in spans.items():
        # шов — угол 0 (mod 2π); конфликт, если 0 лежит строго внутри какого-то интервала
        def inside0(lo, hi):
            for k in (-1, 0, 1):
                if lo + 1e-9 < 2 * math.pi * k < hi - 1e-9:
                    return True
            return False
        if not any(inside0(lo, hi) for lo, hi in sp):
            continue
        # свободный угол: середина самого большого зазора между интервалами (mod 2π)
        ivs = sorted(((lo % (2 * math.pi)), (lo % (2 * math.pi)) + (hi - lo)) for lo, hi in sp)
        # объединить перекрытия на окружности (развернём в [0, 4π))
        merged = []
        for lo, hi in ivs + [(lo + 2 * math.pi, hi + 2 * math.pi) for lo, hi in ivs]:
            if merged and lo <= merged[-1][1] + 1e-9:
                merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
            else:
                merged.append((lo, hi))
        best = None
        for i in range(len(merged) - 1):
            gap = merged[i + 1][0] - merged[i][1]
            if best is None or gap > best[0]:
                best = (gap, 0.5 * (merged[i][1] + merged[i + 1][0]))
        if best is None or best[0] < 0.05:
            raise UnsupportedError(
                "brep_boolean: a closed curve crosses the side seam and there is no free angle to move the seam", code="SEAM_CONFLICT",
                hint="rotate one of the bodies about the side axis or make the tool smaller")
        angle = best[1] % (2 * math.pi)
        # вершины шва должны быть свободны: только шов + ободы
        seam = _seam_of_face(f)
        ok_ = True
        for vv in (seam.v_start, seam.v_end):
            for e in brep.all_edges():
                if (e.v_start is vv or e.v_end is vv) and e is not seam and e.v_start is not e.v_end:
                    ok_ = False
        if not ok_:
            raise UnsupportedError(
                "brep_boolean: the curve crosses the side seam, and the seam already carries other edges — it cannot "
                "be moved", code="SEAM_CONFLICT",
                hint="build the hole/boss before other operations on this side")
        rotate_seam(brep, f, angle)
        brep_normalize(brep, h=h)
        rotated = True
    return rotated

def _fear_boolean(h, faces_a, faces_b):
    """Испугаться булеана ДО первой мутации (канон §5).

    Булеан МУТИРУЕТ body_a на месте: паника посреди imprint оставила бы тело изрезанным
    наполовину. Поэтому крупная прикидка оплачивается здесь, в фазе intersect, пока ничего не
    тронуто (у Fable все вычисления тоже до мутаций — страх встаёт туда же).

    ОПАСНОСТЬ — перебор пар граней F_A×F_B: в каждой паре пересечение поверхностей, возможно с
    маршингом. Квадратично по граням.
    КАЛИБРОВКА (§10):
      типично          F_A 6..100 × F_B 3..20        — десятки–тысячи пар
      тяжело-честно    деталь ~2000 × инструмент ~500 — ~10⁶ пар
      ×10 = точка      ~10⁷ пар — кусает ~половину запаса
    Цена пары ~2.5: тяжело-честное ≈ 5 % запаса (почти даром), точка ≈ 50 % (кусает),
    10⁹ пар — насмерть ДО того, как тело тронуто.
    """
    h.stress()                                         # §1 пол + §2 упорство
    fa = len(faces_a)
    fb = len(faces_b)
    h.stress_amount(fa * fb * 2.5)                     # §3 величина: пары граней


def brep_boolean(body_a, body_b, op="difference", tol=1e-6, h=None):
    """Булеан B-rep (`_brep_boolean_core`) ТРАНЗАКЦИЕЙ: ядро режет оба тела на месте, а часть отказов
    (`CoreGapError` вшивки и классификации) случается уже после мутации — снимки тел до работы
    (`brep_clone`), при любом исключении содержимое обоих тел возвращается из снимков (письмо канона
    К4). Успех — как прежде: результат — `body_a`, `body_b` разобран."""
    h = _builder_h(h)
    with h.scope():
        snap_a = brep_clone(body_a, h)
        snap_b = brep_clone(body_b, h)
        try:
            result = _brep_boolean_core(body_a, body_b, op, tol, h)
            # I0: a closed shell requires two coedges per edge, including seams.
            for face in result.faces():
                h.stress()
                for loop in face.loops:
                    h.stress_amount(len(loop.coedges) / 16)
                    if any(ce.edge is None or len(ce.edge.coedges) != 2 for ce in loop.coedges):
                        raise CoreGapError("Boolean result has open or non-manifold edges")
            return result
        except BaseException:
            for body, snap in ((body_a, snap_a), (body_b, snap_b)):
                body.solids = snap.solids
                body._next_id = snap._next_id
            raise


def _brep_boolean_core(body_a, body_b, op="difference", tol=1e-6, h=None):
    """
    ОБЩИЙ B-rep булеан (B-3.5, v0): 4 фазы intersect→imprint→classify→merge, БЕЗ хардкода осей,
    граней и квадрик — всё выводится из геометрии перебором пар граней.
    op: "difference" (A−B) | "union" | "intersection". Мутирует body_a (=результат) и body_b
    (разбирается на грани). Результат — валидный B-rep, режется повторно (brep_boolean же).

    v0-скоуп: кривые пересечения — трансверсальные ЗАМКНУТЫЕ окружности (plane ⊥ cylinder),
    целиком внутри планарной грани. Разомкнутые кривые (диаметр > толщины) → 3.5.2; эллипсы
    (наклонная плоскость) и квартики (cyl∩cyl) → 3.5.4; совпадающие/касательные грани (ON) →
    v2. Все эти случаи детектятся и дают ЧЕСТНЫЙ NotImplementedError, а не мусор.
    """
    h = _builder_h(h)                                  # §8/§20: процесс или свой
    faces_a = [f for f in body_a.faces() if f.surface is not None]
    faces_b = [f for f in body_b.faces() if f.surface is not None]
    _fear_boolean(h, faces_a, faces_b)                 # §5: ДО первой мутации body_a
    ids_a = set(id(f) for f in faces_a)
    # ЗАХОД 3: вырождения детектируются ДО того, как ядро полезло резать — иначе оно молча
    # выдаёт мусорное тело (замер: касание давало «тело χ−R=2», соосные — «χ−R=4»).
    _check_degenerate_pairs(faces_a, faces_b, tol, h=h)
    _check_seam_conflict(body_a, body_b, tol, h=h)
    _check_curve_crosses_rim(body_a, body_b, tol, h=h)
    pairs = _pairs_for_boolean(faces_a, faces_b, h=h)
    if _auto_rotate_seams(body_a, body_b, pairs, tol, h=h):
        # шов повёрнут → границы граней изменились → кривые и их обрезка ПЕРЕСЧИТЫВАЮТСЯ
        _fear_boolean(h, faces_a, faces_b)             # повторный перебор пар — снова страх
        pairs = _pairs_for_boolean(faces_a, faces_b, h=h)
    ring_jobs, band_jobs, seg_net_a, seg_net_b, tee_jobs = _crossing_jobs(
        body_a, body_b, pairs, ids_a, tol, h=h)
    if not ring_jobs and not band_jobs and not seg_net_a and not tee_jobs:
        # границы не пересекаются: разнесены ИЛИ вложены — решает вложенность оболочек
        return _no_crossing_result(body_a, body_b, op, tol, h)
    # ФАЗА 2 — IMPRINT (после неё КАЖДОЕ тело — по-прежнему валидный замкнутый солид)
    # ⏸ СДВИГ ШВА в булеане пока НЕ включён: механика работает (детектор находит конфликт,
    # поворот его снимает — проверено отдельно), но встройка в фазу 2 уронила 12 проверок
    # регресса (селекторы, перестроение стека, вырождения, косой SSI). Причина: поворот шва
    # меняет ПАРАМЕТРИЗАЦИЮ грани, а её уже держат построенные ранее ссылки и seed'ы.
    # Нужна точка ДО того, как что-либо посчитано от этой грани. См. журнал CAD-50.
    for pf, circ, seed in ring_jobs:
        _imprint_ring(pf, circ, seed)
    for _, (bd, bf, circles) in band_jobs.items():
        _imprint_circles_into_barrel(bd, bf, circles, other_body=(body_b if bd is body_a else body_a))
    # ФАЗА 2т — ТРОЙНИК: инкрементальная вшивка боковина+боковина (замкнутые-первыми, ревью Fable #1)
    if tee_jobs:
        _imprint_tee_jobs(body_a, body_b, tee_jobs, ids_a, tol)
    # ФАЗА 2б — imprint сетей ОТКРЫТЫХ сегментов (3.5.2): пути и замкнутые циклы
    _imprint_networks(body_a, seg_net_a, tol)
    _imprint_networks(body_b, seg_net_b, tol)
    # ФАЗА 3 — CLASSIFY (обе стороны, ДО удаления чего-либо; ray casting по другому телу)
    cls_a = [(f, _classify_face_vs_body(f, body_b, tol, h=h)) for f in body_a.faces()
             if f.surface is not None]
    cls_b = [(f, _classify_face_vs_body(f, body_a, tol, h=h)) for f in body_b.faces()
             if f.surface is not None]
    for f, c in cls_a + cls_b:
        if c == _PMC_ON:
            raise CoreGapError(
                "brep_boolean v0: coincident/tangent faces (ON) are out of scope")
    # ФАЗА 4 — SELECT + MERGE (таблица отбора Fable)
    if op == "difference":
        del_a = [f for f, c in cls_a if c == _PMC_IN]
        del_b = [f for f, c in cls_b if c == _PMC_OUT]
        flip_b = True
    elif op == "union":
        del_a = [f for f, c in cls_a if c == _PMC_IN]
        del_b = [f for f, c in cls_b if c == _PMC_IN]
        flip_b = False
    elif op == "intersection":
        del_a = [f for f, c in cls_a if c == _PMC_OUT]
        del_b = [f for f, c in cls_b if c == _PMC_OUT]
        flip_b = False
    else:
        raise GeometryCoreError("brep_boolean: op must be difference|union|intersection")
    for f in del_a:
        _brep_remove_face(body_a, f)
    for f in del_b:
        _brep_remove_face(body_b, f)
    shell = body_a.solids[0].shells[0]
    for f in list(body_b.faces()):
        if f.surface is None:
            continue
        if flip_b:
            # ПЕРЕВОРОТ ГРАНИ = переворот нормали И ОБХОДА ЕЁ ПЕТЕЛЬ (I9, по определению): иначе
            # петли инструмента обходят материал справа, и это чинил только репар (REPAIR_COUNT)
            f.orientation = not f.orientation
            for lp in f.loops:
                reverse_loop(lp)
        shell.faces.append(f)
        f.shell = shell
    _brep_sew_coincident(body_a)
    _brep_weld_vertices(body_a)
    # S1 (Fable): геометрия рёбер под I8 на выходе операции — направление обхода читается из данных
    try:
        brep_normalize(body_a, h=h)
    except ValueError as ex:
        raise MalformedError("brep_boolean: %s" % ex) from ex
    return body_a



def _crossing_jobs(body_a, body_b, pairs, ids_a, tol, *, h=None):
    """ФАЗА 1 — работы вшивки по кривым пересечения пар граней (кольца, пояса, сети открытых
    сегментов, тройники). Все пусто — границы тел не пересекаются (ветка `_no_crossing_result`)."""
    h = _builder_h(h)
    h.stress()
    ring_jobs = []                  # (planar_face, circle, seed)
    band_jobs = {}                  # id(barrel_face) → [body, barrel_face, [circles]]
    seg_net_a = []                  # сеть открытых сегментов тела A: (surface,pm,pa,pb,curve,ta,tb)
    seg_net_b = []
    tee_jobs = []                   # боковина+боковина: (fa, fb, curve) для инкрементальной вшивки
    for fa, fb, curve in pairs:
        h.stress()
        for f in (fa, fb):
            h.stress_amount(sum(len(loop.coedges) for loop in f.loops))
        if isinstance(curve, IntersectionCurve):
            h.stress_amount(len(curve.polyline()) / 16)
        if not isinstance(curve, (Line, Circle, Ellipse, IntersectionCurve)):
            if _curve_crosses_trimmed(curve, fa, fb):
                raise CoreGapError(
                    "brep_boolean: intersection curve of type %s (pair %s∩%s) is not supported yet (stage 3.5.4)" % (type(curve).__name__,
                                      type(fa.surface).__name__, type(fb.surface).__name__))
            continue
        segs, closed_whole = _collect_open_segments(curve, fa, fb, tol)
        if closed_whole and curve.is_closed():
            # замкнутая коника (окружность/эллипс) БЕЗ кроссингов: целиком внутри обеих граней
            # (кольцо/сплит боковины) или целиком мимо. ПРОТОКОЛ is_closed вместо isinstance.
            pf = bf = None
            if isinstance(fa.surface, PlaneSurface) and isinstance(fb.surface, (CylinderSurface, _ConeS)):
                pf, bf = fa, fb
            elif isinstance(fb.surface, PlaneSurface) and isinstance(fa.surface, (CylinderSurface, _ConeS)):
                pf, bf = fb, fa
            elif isinstance(fa.surface, (CylinderSurface, _ConeS)) and isinstance(fb.surface, (CylinderSurface, _ConeS)):
                # БОКОВИНА+БОКОВИНА (тройник): ИНКРЕМЕНТАЛЬНАЯ вшивка (ревью Fable #1) — собрать
                # эллипсы пары, потом (после band-фазы) вшить ПЕРВЫЙ закрытым, остальные —
                # открытыми путями против уже-вшитой границы. НЕ network с deg-4 сёдлами.
                if not (_circle_on_barrel_face(curve, fa) and _circle_on_barrel_face(curve, fb)):
                    continue
                tee_jobs.append((fa, fb, curve))
                continue
            if pf is None:
                continue
            if not _circle_on_barrel_face(curve, bf):
                continue                              # фантом бесконечной поверхности
            if not _circle_inside_planar_face(curve, pf):
                continue                              # целиком снаружи грани
            barrel_body = body_a if id(bf) in ids_a else body_b
            seed = _circle_seam_point(curve, barrel_body)
            if seed is None:
                raise CoreGapError("brep_boolean: side without a seam — nothing to match the vertices against")
            ring_jobs.append((pf, curve, seed))
            bj = band_jobs.setdefault(id(bf), [barrel_body, bf, []])
            bj[2].append(curve)
        elif segs:
            for (pa, pb, pm, ta, tb) in segs:
                seg_net_a.append((fa.surface, pm, pa, pb, curve, ta, tb))
                seg_net_b.append((fb.surface, pm, pa, pb, curve, ta, tb))
    return ring_jobs, band_jobs, seg_net_a, seg_net_b, tee_jobs


def _shell_inside(shell, other, tol, h):
    """Оболочка внутри другого тела? Границы не пересекаются — решает одна грань; грань «на» (касание
    без пересечения) — следующая; все «на» — честный отказ (касание вне v0)."""
    for f in shell.faces:
        if f.surface is None:
            continue
        c = _classify_face_vs_body(f, other, tol, h=h)
        if c == _PMC_IN:
            return True
        if c == _PMC_OUT:
            return False
    raise CoreGapError("brep_boolean v0: the bodies touch without crossing (all faces ON) — out of scope")


def _shells(body):
    return [sh for sol in body.solids for sh in sol.shells]


def _relation_of(body_a, body_b, tol, h):
    sa = [(sh, _shell_inside(sh, body_b, tol, h)) for sh in _shells(body_a)]
    sb = [(sh, _shell_inside(sh, body_a, tol, h)) for sh in _shells(body_b)]
    return sa, sb


def _no_crossing_result(body_a, body_b, op, tol, h):
    """Булеан тел, чьи границы не пересекаются (ТЗ_ВЫДАВЛИВАНИЕ_НА_ТЕЛЕ В1). Раньше ветка считала тела
    разнесёнными: union дописывал первую оболочку B, difference возвращал A, intersection — «пусто»;
    у вложенных тел это молчаливый мусор. Теперь — по вложенности каждой оболочки:
    union — оболочки A не внутри B + оболочки B не внутри A; difference — оболочки A не внутри B,
    оболочка B внутри A — полость (ядро полостей не строит: честный отказ); intersection — вложенные."""
    sa, sb = _relation_of(body_a, body_b, tol, h)
    if op == "union":
        keep = [sh for sh, ins in sa if not ins] + [sh for sh, ins in sb if not ins]
    elif op == "difference":
        if any(ins for _, ins in sb):
            raise CoreGapError("brep_boolean v0: the tool lies inside the body — the result is a cavity, "
                               "cavities are out of scope")
        keep = [sh for sh, ins in sa if not ins]
    elif op == "intersection":
        keep = [sh for sh, ins in sa if ins] + [sh for sh, ins in sb if ins]
    else:
        raise GeometryCoreError("brep_boolean: op must be difference|union|intersection")
    if not keep:
        raise GeometryCoreError("brep_boolean: %s is empty (the bodies do not intersect)" % op
                                if op == "intersection" else
                                "brep_boolean: %s is empty (the body lies inside the other)" % op)
    sol = body_a.solids[0]
    for sh in keep:
        sh.solid = sol
    sol.shells = keep
    body_a.solids = [sol]
    return body_a


def brep_relation(body_a, body_b, tol=1e-6, h=None):
    """Отношение двух тел без булеана (на копиях — тела не меняются): `crossing` — границы
    пересекаются; иначе `b_in_a` / `a_in_b` — все оболочки одного внутри другого,
    `shells_b_in_a` / `shells_a_in_b` — сколько оболочек вложено. Вырождения (совпадающие грани) —
    те же честные отказы, что у булеана. Одна функция для булеана и для проверки простора
    Extrude (ТЗ_ВЫДАВЛИВАНИЕ_НА_ТЕЛЕ)."""
    h = _builder_h(h)
    with h.scope():
        a = brep_clone(body_a, h)
        b = brep_clone(body_b, h)
        faces_a = [f for f in a.faces() if f.surface is not None]
        faces_b = [f for f in b.faces() if f.surface is not None]
        _fear_boolean(h, faces_a, faces_b)
        _check_degenerate_pairs(faces_a, faces_b, tol, h=h)
        # швы и ободы — забота вшивки (фаза 2), не вопроса «пересекаются ли границы»: их проверки здесь не
        # нужны (поворот шва отказывал бы от фантомных окружностей бесконечной боковины)
        pairs = _pairs_for_boolean(faces_a, faces_b, h=h)
        jobs = _crossing_jobs(a, b, pairs, set(id(f) for f in faces_a), tol, h=h)
        if any(jobs[k] for k in (0, 1, 2, 4)):
            return {"crossing": True, "a_in_b": False, "b_in_a": False, "shells_a_in_b": 0, "shells_b_in_a": 0}
        sa, sb = _relation_of(a, b, tol, h)
        na = sum(1 for _, ins in sa if ins)
        nb = sum(1 for _, ins in sb if ins)
        return {"crossing": False, "a_in_b": bool(sa) and na == len(sa), "b_in_a": bool(sb) and nb == len(sb),
                "shells_a_in_b": na, "shells_b_in_a": nb}

def _pairs_for_boolean(faces_a, faces_b, tol=1e-9, *, h=None):
    """
    Кривые пересечения пар граней для булеана. Обёртка над _brep_face_intersections с
    корректировкой: плоскость ∥ оси цилиндра → ДВЕ ОБРАЗУЮЩИЕ (аналитически; родной SSI этот
    случай не покрывает). Касание (|d−r|≈0) → пропуск здесь, ON-кейсы ловятся классификацией.
    """
    h = _builder_h(h)
    _fear_boolean(h, faces_a, faces_b)
    # The returned face pairs and their curves live until imprinting is complete.
    h.charge(len(faces_a) * len(faces_b) * 256)
    out = []
    for fa in faces_a:
        for fb in faces_b:
            sa, sb = fa.surface, fb.surface
            pl = cy = None
            if isinstance(sa, PlaneSurface) and isinstance(sb, CylinderSurface):
                pl, cy = sa, sb
            elif isinstance(sb, PlaneSurface) and isinstance(sa, CylinderSurface):
                pl, cy = sb, sa
            if pl is not None and abs(_vec3c(pl.normal).dot(_vec3c(cy.axis))) < 1e-9:
                n = _vec3c(pl.normal); n = n * (1.0 / n.length())
                w = _vec3c(cy.axis)
                oc = _vec3c(cy.origin)
                d_signed = (oc - _vec3c(pl.origin)).dot(n)
                d = abs(d_signed)
                r = cy.radius
                if d >= r - 1e-9:
                    continue                          # мимо или касание (ON — не наш кейс)
                s = math.sqrt(max(r * r - d * d, 0.0))
                foot = oc - n * d_signed
                bdir = w.cross(n); bdir = bdir * (1.0 / bdir.length())
                for sgn in (1.0, -1.0):
                    out.append((fa, fb, Line(foot + bdir * (s * sgn), w)))
                continue
            # родной SSI
            try:
                conics = sa.intersect(sb, h=h)
            except (UnsupportedError, ArithmeticError, ValueError):
                continue
            for cn in conics:
                if cn.kind == _CONIC_EMPTY:
                    continue
                if cn.lines is not None:
                    h.stress_amount(len(cn.lines) / 16)
                    with h.scope():
                        h.charge(len(cn.lines) * 48)
                        curve = IntersectionCurve(sa, sb, polyline=cn.lines,
                                                  closed=(_closed_polyline(cn.lines)))
                        rec = curve.recognize()
                    out.append((fa, fb, rec or curve))
                else:
                    c = _conic_to_curve(cn)
                    if c is not None and _curve_touches_faces(c, fa, fb):
                        out.append((fa, fb, c))
    return out


def _curve_touches_faces(curve, fa, fb, tol=1e-4):
    """Лежит ли кривая ХОТЬ ЧАСТЬЮ на ОБЕИХ гранях (а не только на их бесконечных
    поверхностях).

    Пары строятся по `surface.intersect`, то есть по БЕСКОНЕЧНЫМ поверхностям. Для сверла
    Ø40 в диске Ø120 это давало окружности r=60 на плоскостях его торцов — кривая на
    боковине диска, но далеко за пределами торца сверла (r=20). Такая кривая уходила в
    imprint и валила его («точка входа/выхода не на границе грани»). На плоскогранных телах
    дефект не проявлялся, поэтому и не всплывал раньше.
    """
    sf = getattr(curve, "sample_full", None)
    if not callable(sf):
        return True                     # не умеем сэмплировать — пропускаем как раньше
    try:
        pts = [p for p in sf(24) if p is not None]
    except (UnsupportedError, ArithmeticError, ValueError):
        return True
    if not pts:
        return True
    for f in (fa, fb):
        hit = False
        for p in pts:
            try:
                if _point_in_trimmed_face(p, f, tol) or _point_on_face_boundary(f, p, tol):
                    hit = True
                    break
            except (UnsupportedError, ArithmeticError, ValueError):
                return True
        if not hit:
            return False
    return True
