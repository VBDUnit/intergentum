# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""brep.query — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.errors import CoreGapError
from ..core.constants import (_PMC_IN, _PMC_ON, _PMC_OUT)
from ..core.linalg import (Vec3, _solve_quadratic, _vec3c)
from ..geom.surface import _surface_residual
from ..geom.curve import (_at_parameter, _curve_enclosure, Line, Circle, Ellipse, CylinderSection, IntersectionCurve, _lift_phase, _surface_v_period)


def _trim_enclosure(face, h, *, frame=None, margin=0., bounded_arcs=False):
    """Bound all trim loops. Caller must justify using this for the face interior."""
    h.stress()
    n = 3 if frame is None else len(frame[1])
    low,high = [math.inf]*n,[-math.inf]*n
    for loop in face.loops:
        h.stress_amount(1+len(loop.coedges)*n/3)
        if not loop.coedges:
            return None
        for coedge in loop.coedges:
            edge = coedge.edge
            if edge is None or edge.v_start is None or edge.v_end is None:
                return None
            a,b = edge.v_start.point,edge.v_end.point
            span = None
            if bounded_arcs and isinstance(edge.curve,(Circle,Ellipse)):
                h.stress_amount(8+n)
                if ((a-b).length()>2*margin and _at_parameter(edge.curve,edge.t0,a,margin)
                        and _at_parameter(edge.curve,edge.t1,b,margin)):
                    span = edge.t0,edge.t1
            if frame is None:
                intervals = _curve_enclosure(edge.curve,a,b,h=h,span=span)
            else:
                intervals = _curve_enclosure(edge.curve,a,b,origin=frame[0],axes=frame[1],h=h,span=span)
            if intervals is None:
                return None
            for i,(lo,hi) in enumerate(intervals):
                low[i] = min(low[i],lo-margin)
                high[i] = max(high[i],hi+margin)
    return (low,high) if all(map(math.isfinite,low+high)) else None


def _loop_area_extent(loop):
    """Оценка «размера» петли (макс. разброс вершин) — для определения внешней петли."""
    pts = [ce.start_vertex().point for ce in loop.coedges]
    if len(pts) < 2:
        # замкнутая кривая — по радиусу
        e = loop.coedges[0].edge
        if e is not None and hasattr(e.curve, "radius"):
            return e.curve.radius
        return 0.0
    cx = sum(p.x for p in pts) / len(pts); cy = sum(p.y for p in pts) / len(pts); cz = sum(p.z for p in pts) / len(pts)
    c = Vec3(cx, cy, cz)
    return max((p - c).length() for p in pts)


def _fix_outer_loop(face):
    """Переназначить is_outer: внешняя петля = наибольшая по размаху (охватывает остальные)."""
    if len(face.loops) < 2:
        if face.loops:
            face.loops[0].is_outer = True
        return
    biggest = max(face.loops, key=_loop_area_extent)
    for lp in face.loops:
        lp.is_outer = (lp is biggest)


# --- B-3.3 Классификация граней (IN/OUT/ON относительно другого тела) ---




# --- B-3.3 Классификация граней (IN/OUT/ON относительно другого тела) ---

def _face_representative_point(face):
    """
    Представительная точка грани ВНУТРИ куска для классификации (B-3.3). Диск (петля = 1
    замкнутая кривая) → центр кривой. Грань с дыркой → точка на «мясе» (сэмплинг луча от угла
    внешней петли к центроиду, первая точка вне всех дырок). Иначе центроид. Проецируется.
    """
    outer = face.outer_loop()
    if outer is None or not outer.coedges:
        return None
    holes = [lp for lp in face.loops if not lp.is_outer]
    # ПОЯСА ТЕЛ ВРАЩЕНИЯ (цилиндр/конус; Fable #9): rep-точка — на СЕРЕДИНЕ ОСЕВОГО РАЗМАХА петли,
    # под углом, отстоящим от швов. Центроид вершин у тонкого пояса (потай, фаска: высота 0.1)
    # уезжал на граничную окружность, а граничная точка при классификации — это ON.
    srf = face.surface
    if type(srf).__name__ in ("CylinderSurface", "ConeSurface") and not holes:
        try:
            ax = _vec3c(srf.axis); ax = ax * (1.0 / ax.length()); o = _vec3c(srf.origin)
            zs = []
            for ce in outer.coedges:
                zs.append((ce.start_vertex().point - o).dot(ax))
                e = ce.edge
                if e is not None and e.curve is not None and e.t0 is not None and e.t1 is not None:
                    for k in (0.25, 0.5, 0.75):
                        try:
                            zs.append((e.curve.point(e.t0 + (e.t1 - e.t0) * k) - o).dot(ax))
                        except Exception:
                            pass
            zlo, zhi = min(zs), max(zs)
            if zhi - zlo > 1e-9:
                zmid = 0.5 * (zlo + zhi)
                e1, e2 = srf.frame()
                if type(srf).__name__ == "CylinderSurface":
                    rmid = float(srf.radius)
                else:
                    h = float(srf.height)
                    rmid = float(srf.radius1) + (float(srf.radius2) - float(srf.radius1)) * (zmid / h if abs(h) > 1e-12 else 0.0)
                if rmid > 1e-9:
                    for deg in (45.0, 135.0, 225.0, 315.0, 10.0, 100.0, 190.0, 280.0):
                        a = math.radians(deg)
                        c = o + ax * zmid + (e1 * math.cos(a) + e2 * math.sin(a)) * rmid
                        if _point_in_trimmed_face(c, face, 1e-7) and \
                                not _point_on_face_boundary(face, c, 1e-3):
                            return c
        except Exception:
            pass
    # диск: внешняя петля — одно замкнутое ребро (окружность/эллипс)
    if len(outer.coedges) == 1 and not holes:
        e = outer.coedges[0].edge
        if e is not None and hasattr(e.curve, "center"):
            return e.curve.center
    opts = [ce.start_vertex().point for ce in outer.coedges]
    # ПРОТОКОЛ: у грани, ограниченной 2 дугами (заплатка внутри кольца квартики), вершин всего 2
    # и их центроид лежит на ХОРДЕ — вне грани. Досэмплируем сами кривые рёбер.
    for ce in outer.coedges:
        e = ce.edge
        if e is None or e.curve is None:
            continue
        t0, t1 = getattr(e, "t0", None), getattr(e, "t1", None)
        if t0 is None or t1 is None:
            continue
        for k in (0.25, 0.5, 0.75):
            try:
                p = e.curve.point(t0 + (t1 - t0) * k)
            except Exception:
                p = None
            if p is not None:
                opts.append(p)
    oc = Vec3(sum(p.x for p in opts) / len(opts),
              sum(p.y for p in opts) / len(opts),
              sum(p.z for p in opts) / len(opts))
    if not holes:
        c = oc
    else:
        # центр дырки
        hpts = []
        for hole in holes:
            for ce in hole.coedges:
                e = ce.edge
                if e is not None and hasattr(e.curve, "center"):
                    hpts.append(e.curve.center)
                else:
                    hpts.append(ce.start_vertex().point)
        hc = Vec3(sum(p.x for p in hpts) / len(hpts),
                  sum(p.y for p in hpts) / len(hpts),
                  sum(p.z for p in hpts) / len(hpts))
        # сэмплировать луч от центра дырки к углу внешней петли, найти точку вне всех дырок
        corner = max(opts, key=lambda p: (p - hc).length())    # дальний угол
        c = None
        for t in (0.5, 0.6, 0.4, 0.7, 0.3, 0.8):
            cand = hc + (corner - hc) * t
            if all(_point_outside_hole(cand, hole) for hole in holes):
                c = cand; break
        if c is None:
            c = (hc + corner) * 0.5
    if face.surface is not None:
        try:
            u, v = face.surface.project(c)
            c = face.surface.unproject(u, v)
        except Exception:
            pass
    # НЕВЫПУКЛЫЕ куски (L-грани после разомкнутого imprint, 3.5.2): центроид может вылететь
    # из куска → классификация врёт. Кандидат ОБЯЗАН проходить trimmed-тест; иначе перебор:
    # средние пар вершин и точки между серединами рёбер и центроидом.
    try:
        if _point_in_trimmed_face(c, face, 1e-7) and \
                not _point_on_face_boundary(face, c, 1e-2):
            return c
    except (ValueError, ArithmeticError):
        return None
    cands = []
    npts = len(opts)
    # 1) сэмплы НА КРИВЫХ рёбер внешней петли со сдвигом внутрь по обеим боковым нормалям:
    #    универсально для длинных дуг (вершины кучкуются, а середина дуги — далеко от них)
    for ce in outer.coedges:
        e = ce.edge
        if e is None:
            continue
        g = _edge_geom(e)
        if g is None:
            continue
        mids = []
        if g[0] == "circle":
            ccur, t0g, t1g = g[1], g[2], g[3]
            for fr in (0.5, 0.25, 0.75):
                tm = t0g + (t1g - t0g) * fr
                mids.append((ccur.point(tm), _vec3c(ccur.axis).cross(
                    ccur.point(tm) - _vec3c(ccur.center))))
        elif g[0] == "ellipse":
            ccur, t0g, t1g = g[1], g[2], g[3]
            for fr in (0.5, 0.25, 0.75):
                tm = t0g + (t1g - t0g) * fr
                mids.append((ccur.point(tm), ccur.tangent(tm)))
        elif g[0] in ("section", "march"):
            ccur, t0g, t1g = g[1], g[2], g[3]
            for fr in (0.5, 0.25, 0.75):
                tm = t0g + (t1g - t0g) * fr
                pm_ = ccur.point(tm)
                tg_ = ccur.tangent(tm)
                if pm_ is not None and tg_ is not None:
                    mids.append((pm_, tg_))
        else:
            o_l, d_l, t0g, t1g = g[1], g[2], g[3], g[4]
            for fr in (0.5, 0.25, 0.75):
                tm = t0g + (t1g - t0g) * fr
                mids.append((o_l + d_l * tm, d_l))
        for (pmid, tang) in mids:
            tl = tang.length()
            if tl < 1e-12:
                continue
            tang = tang * (1.0 / tl)
            try:
                nrm = _face_normal_at(face, pmid)
            except Exception:
                continue
            side = nrm.cross(tang)
            sl = side.length()
            if sl < 1e-12:
                continue
            side = side * (1.0 / sl)
            for eps in (1e-3, 1e-2, 1e-1):
                cands.append(pmid + side * eps)
                cands.append(pmid - side * eps)
    # 2) старые эвристики: средние пар вершин, точки к центроиду
    for i in range(npts):
        for j in range(i + 1, npts):
            cands.append((opts[i] + opts[j]) * 0.5)
    for i in range(npts):
        m_e = (opts[i] + opts[(i + 1) % npts]) * 0.5
        for tfr in (0.25, 0.5, 0.75, 0.1):
            cands.append(m_e + (c - m_e) * tfr)
    projected = []
    for cand in cands:
        q = cand
        if face.surface is not None:
            try:
                u, v = face.surface.project(q)
                q = face.surface.unproject(u, v)
            except Exception:
                pass
        projected.append(q)
    # двухпроходный отбор: сначала кандидаты с ЗАПАСОМ от границы куска (близость к границе
    # куска = близость к чужим поверхностям = почти касательные лучи и ложь классификации),
    # затем фолбэк с минимальным зазором
    for delta in (1e-2, 1e-4):
        for q in projected:
            try:
                if _point_on_face_boundary(face, q, delta):
                    continue                          # слишком близко к границе куска
                if _point_in_trimmed_face(q, face, 1e-7):
                    return q
            except Exception:
                continue
    # ЧЕСТНЫЙ ОТКАЗ: ни один кандидат не прошёл trimmed-тест — лучше None, чем ложный
    # представитель (тихая ложь классификации стоит дороже отказа)
    return None


def _point_outside_hole(point, hole):
    """Точка вне дырки (для выбора представительной точки). Дырка-окружность: r > radius."""
    for ce in hole.coedges:
        e = ce.edge
        if e is not None and hasattr(e.curve, "center") and hasattr(e.curve, "radius"):
            d = (point - e.curve.center).length()
            return d > e.curve.radius + 1e-9
    return True


# ═════════════════════════════════════════════════════════════════════════════
# B-3.5 — ОБЩИЙ БУЛЕАН (4 фазы явно: intersect→imprint→classify→merge). РЕСЁРЧ_общий_булеан.md
# Этап 3.5.1: каркас фаз. Классификация пока через квадрики тела (ray casting — этап 3.5.3).
# ═════════════════════════════════════════════════════════════════════════════

# ═════════════════════════════════════════════════════════════════════════════
# B-3.5 — ОБЩИЙ АНАЛИТИЧЕСКИЙ БУЛЕАН (чистая архитектура, РЕСЁРЧ_общий_булеан.md)
# 4 фазы: intersect(SSI) → imprint(замкн/разомкн) → classify(ray casting) → merge(sew+weld).
# НИЧЕГО не захардкожено: ни осей, ни граней, ни квадрик. Всё из геометрии перебором.
# ─────────────────────────────────────────────────────────────────────────────
# ФАЗА 3-ФУНДАМЕНТ: POINT-IN-SOLID через RAY CASTING (Блок 2 ресёрча)
# ═════════════════════════════════════════════════════════════════════════════

def _ray_surface_ts(ro, rd, surf, tol=1e-9):
    """
    Параметры t>0, где луч (ro + t·rd) протыкает АНАЛИТИЧЕСКУЮ поверхность (Блок 2.2 ресёрча).
    Возвращает список t (без проверки trimmed-области — это отдельно). Plane→лин., Cyl/Sph→квадр.,
    Cone→квадр. с отбраковкой зеркальной ветви.
    """
    t = type(surf).__name__
    if t == "PlaneSurface":
        n = surf.normal
        denom = n.dot(rd)
        if abs(denom) < tol:
            return []                              # луч ∥ плоскости (grazing → re-cast снаружи)
        tt = (surf.origin - ro).dot(n) / denom
        return [tt] if tt > tol else []
    if t == "SphereSurface":
        oc = ro - surf.center
        a = rd.dot(rd); b = 2 * oc.dot(rd); c = oc.dot(oc) - surf.radius ** 2
        return _solve_quadratic(a, b, c, tol)
    if t == "CylinderSurface":
        w = surf.axis
        dp = ro - surf.origin
        d_perp = rd - w * rd.dot(w)
        dl_perp = dp - w * dp.dot(w)
        a = d_perp.dot(d_perp)
        b = 2 * d_perp.dot(dl_perp)
        c = dl_perp.dot(dl_perp) - surf.radius ** 2
        if abs(a) < tol:
            return []                              # луч ∥ оси цилиндра
        return _solve_quadratic(a, b, c, tol)
    if t == "ConeSurface":
        return _ray_cone_ts(ro, rd, surf, tol)
    return []


def _ray_cone_ts(ro, rd, surf, tol=1e-9):
    """
    Луч ∩ усечённый конус (radius1→radius2 вдоль оси на высоте height). Через implicit-подстановку:
    радиус на высоте h линейный, поверхность |радиал|² = R(h)². Даёт квадрат по t. Отбраковка:
    точка должна лежать в пределах высоты [0, height] (усечение).
    """
    w = surf.axis; o = surf.origin
    r1 = surf.radius1; r2 = surf.radius2; H = surf.height
    dp = ro - o
    # высота вдоль оси: h(t) = (dp + t·rd)·w ; радиал² = |(dp+t·rd) - w·h|²
    # R(h) = r1 + (r2-r1)·h/H ; уравнение |радиал|² - R(h)² = 0 → квадрат по t
    a_h = rd.dot(w); b_h = dp.dot(w)              # h(t) = a_h·t + b_h
    d_perp = rd - w * a_h
    l_perp = dp - w * b_h
    k = (r2 - r1) / H if abs(H) > tol else 0.0
    # радиал²(t) = |l_perp + t·d_perp|²
    A_rad = d_perp.dot(d_perp); B_rad = 2 * d_perp.dot(l_perp); C_rad = l_perp.dot(l_perp)
    # R(h(t))² = (r1 + k·(a_h·t+b_h))² = (r1+k·b_h + k·a_h·t)²
    p = r1 + k * b_h; q = k * a_h
    # уравнение: A_rad t² + B_rad t + C_rad - (p + q t)² = 0
    a = A_rad - q * q
    b = B_rad - 2 * p * q
    c = C_rad - p * p
    ts = _solve_quadratic(a, b, c, tol)
    # отбраковка по высоте [0,H]
    out = []
    for tt in ts:
        h = a_h * tt + b_h
        if -tol <= h <= H + tol:
            out.append(tt)
    return out


def _point_in_brep_solid(point, brep, tol=1e-6, _depth=0):
    """
    Точка внутри произвольного B-rep тела (Блок 2 ресёрча): ray casting, parity по знаку нормали.
    Возвращает _PMC_IN / _PMC_OUT / _PMC_ON. Вырожденности (луч в ребро/вершину/касание) → RE-CAST
    (перекат луча). ON проверяется ПЕРВЫМ. Тело считается герметичным (после sew).
    """
    p = point if isinstance(point, Vec3) else Vec3(*point)
    # A model-space error envelope, including roundoff of world coordinates.
    tol = max(tol, 16 * max(math.ulp(x) for x in (p.x, p.y, p.z)))
    if not all(map(math.isfinite, (p.x,p.y,p.z,tol))):
        raise CoreGapError("classification: non-finite query point or tolerance")
    # ON: точка на какой-либо грани (в пределах tol) внутри её trimmed-области
    for f in brep.faces():
        if f.surface is None:
            continue
        residual = _surface_residual(f.surface, p)
        if not math.isfinite(residual):
            raise CoreGapError("classification: non-finite surface residual")
        if residual <= tol and _point_in_trimmed_face(p, f, tol):
            return _PMC_ON
    # RE-CAST directions: несоизмеримые, БЕЗ повторов при переборе (кольцо dirs[depth%N] при
    # depth==N зацикливалось на dirs[0] с тем же дегенератом → тихий мусорный счёт)
    dirs = [Vec3(0.5773, 0.5774, 0.5775), Vec3(0.0137, 0.9998, 0.0079),
            Vec3(0.7071, 0.0031, 0.7072), Vec3(0.2673, 0.5345, 0.8018),
            Vec3(0.9112, 0.3041, 0.2781), Vec3(-0.4241, 0.6521, 0.6284),
            Vec3(0.1531, -0.8642, 0.4793), Vec3(-0.7913, -0.2087, 0.5747),
            Vec3(0.3371, 0.4181, -0.8434)]

    def _cast(rd):
        # один луч → (count, clean); clean=False при любом дегенерате
        count = 0
        clean = True
        for f in brep.faces():
            if f.surface is None:
                continue
            if type(f.surface).__name__ not in ("PlaneSurface","CylinderSurface","ConeSurface","SphereSurface"):
                raise CoreGapError("classification: no ray test for " + type(f.surface).__name__)
            for tt in _ray_surface_ts(p, rd, f.surface, tol):
                if not math.isfinite(tt):
                    raise CoreGapError("classification: non-finite ray intersection")
                if tt <= tol:
                    continue
                X = p + rd * tt
                if not _point_in_trimmed_face(X, f, tol):
                    if _point_on_face_boundary(f, X, tol):
                        clean = False        # впритык к границе — возможен недосчёт
                    continue
                if _point_on_face_boundary(f, X, tol):
                    clean = False            # сквозь ребро/вершину — двойной счёт
                    continue
                n = _face_normal_at(f, X)
                if abs(n.dot(rd)) < 1e-7:
                    clean = False            # grazing
                    continue
                count += 1
        return count, clean

    for rd in dirs:
        count, clean = _cast(rd)
        if clean:
            return _PMC_IN if (count % 2 == 1) else _PMC_OUT
    raise CoreGapError("classification: no reliable ray from (%.9g, %.9g, %.9g)" % (p.x, p.y, p.z),
                       hint="check boundary contacts, scale and thin features")


def _face_normal_at(face, X):
    """Нормаль грани в X (наружу тела) — ЧЕРЕЗ ГРАДИЕНТ неявной функции поверхности.

    ОДНА формула для плоскости, цилиндра, конуса и сферы (Fable #15). Раньше здесь были
    частные аналитические ветки для цилиндра и плоскости, а сфера и конус падали в
    `s.project(X) → s.normal_at(u, v)` — те самые рассинхронизированные конвенции, о которых
    предупреждал прежний docstring. Из-за этого у сферы 16 нормалей из 120 смотрели ВНУТРЬ,
    804 из 5120 треугольников выворачивались, объём выходил 10.3 вместо 14.1. Конус шёл тем же
    путём и давал верный результат, но это было ВЕЗЕНИЕ — класс закрывается целиком, а не по
    одному телу.

    Градиент нужен маршингу и есть у всех наших квадрик, поэтому источник истины один.
    """
    s = face.surface
    n = None
    g = getattr(s, "gradient", None)
    if callable(g):
        try:
            v = g(X)
            v = v if hasattr(v, "x") else Vec3(*v)
            L = v.length()
            if L > 1e-12:
                n = v * (1.0 / L)
        except Exception:
            n = None
    if n is None:                                  # поверхность без градиента — прежний путь
        try:
            u, vv = s.project(X)
            n = s.normal_at(u, vv)
        except Exception:
            n = _vec3c(s.normal) if hasattr(s, "normal") else Vec3(0, 0, 1)
    if not getattr(face, "orientation", True):
        n = n * -1.0
    return n


def _point_in_trimmed_face(X, face, tol=1e-6):
    """Точка X (лежащая на поверхности грани) внутри trimmed-области: внутри внешней петли И
    снаружи всех дырок. Работа в UV поверхности (Блок 2.3)."""
    s = face.surface
    if type(s).__name__ == "CylinderSurface":
        # цилиндр: аналитический меридианный тест (3.5.2) — надёжен на лентах/коридорах,
        # где even-odd в развёртке ломается
        try:
            return _cyl_face_contains(face, X, tol)
        except Exception:
            pass
    try:
        up = s.project(X)
    except Exception:
        return False
    outer = face.outer_loop()
    if outer is None:
        return False
    if not _point_in_uv_loop(up, outer, s, tol):
        return False
    for lp in face.loops:
        if lp.is_outer:
            continue
        if _point_in_uv_loop(up, lp, s, tol):     # внутри дырки → снаружи грани
            return False
    return True


def _axis_of(surf):
    """Ось вращения квадрики (для поиска сингулярных вершин). Плоскость — None."""
    t = type(surf).__name__
    if t in ("CylinderSurface", "ConeSurface"):
        return _vec3c(surf.origin), _vec3c(surf.axis)
    if t == "SphereSurface":
        # у сферы сингулярны ПОЛЮСА — точки на оси параметризации (не центр!):
        # расстояние до центра там равно радиусу, а до оси — нулю
        ax = getattr(surf, "axis", None)
        return _vec3c(surf.center), (_vec3c(ax) if ax is not None else Vec3(0, 0, 1))
    return None, None


def _unfold_singular_vertices(pts, loop, surf, tol=1e-7):
    """Развернуть СИНГУЛЯРНЫЕ вершины петли (апекс конуса, полюс сферы) на весь период v.

    В такой вершине v не определён: `project` возвращает произвольный угол, и UV-полигон
    вырождается — у конуса с вершиной он становится ТРЕУГОЛЬНИКОМ вместо прямоугольника,
    и половина настоящей поверхности оказывается «снаружи» грани. Именно из-за этого
    `make_cone_brep(2,3)` давал CSG 167/2500 при полностью верной топологии (нашёл Fable #6).

    Лечение: точку апекса заменяем ПАРОЙ (u, v_min) и (u, v_max) — то есть апекс занимает
    весь диапазон v, как полюс сферы.
    """
    if not pts or len(pts) < 3:
        return pts
    o, ax = _axis_of(surf)
    if o is None:
        return pts
    us_sing = []
    for ce in loop.coedges:
        for v in (ce.edge.v_start, ce.edge.v_end) if ce.edge is not None else ():
            pv = v.point
            if ax is not None:
                d = pv - o
                r = (d - ax * d.dot(ax)).length()
            else:
                r = 0.0
            if r < tol:
                try:
                    us_sing.append(surf.project(pv)[0])
                except Exception:
                    pass
    if not us_sing:
        return pts
    vs = [q[1] for q in pts]
    vmin, vmax = min(vs), max(vs)
    if vmax - vmin < 1e-12:
        return pts
    # ПОРЯДОК ПАРЫ — ПО СОСЕДЯМ В ПОЛИГОНЕ (S2, Fable): апекс занимает v от v_prev (конец
    # предыдущей цепочки) до v_next (начало следующей). Прежнее vmin→vmax независимо от обхода
    # давало «бабочку» у конуса с апексом СВЕРХУ (дуга и апекс шли в одну сторону по v):
    # тримм признавал только узкий сектор около середины дуги.
    n = len(pts)
    out = []
    for i, (u, v) in enumerate(pts):
        if any(abs(u - us) < 1e-6 for us in us_sing):
            if out and abs(out[-1][0] - u) < 1e-9:
                continue
            j = i - 1
            while j >= 0 and any(abs(pts[j][0] - us) < 1e-6 for us in us_sing):
                j -= 1
            k = (i + 1) % n
            while k != i and any(abs(pts[k][0] - us) < 1e-6 for us in us_sing):
                k = (k + 1) % n
            v_prev = pts[j][1] if j >= 0 else pts[-1][1]
            v_next = pts[k][1]
            if abs(v_prev - v_next) < 1e-12:
                v_prev, v_next = vmin, vmax
            out.append((u, v_prev))
            out.append((u, v_next))
        else:
            out.append((u, v))
    return out if len(out) >= 3 else pts


def _adaptive_samples(loop, surf, base=32, cap=256):
    """Сколько точек на ребро при дискретизации UV-полигона.

    Фиксированные 32 точки — это шаг ≈11° по углу: на цилиндре R=60 хорда между сэмплами
    отстоит от истинной окружности на ~0.3, и точки ГЛУБОКО внутри тела попадали «наружу»
    полигона (замер: R=1 → 0 промахов, R=20 → 5, R=60 → 5 на 2000 точек; при samples=128
    промахи исчезают). Поэтому шаг берём по ДЛИНЕ ХОРДЫ: чем больше радиус, тем больше точек.
    """
    r = 0.0
    for a in ("radius", "radius1", "radius2"):
        v = getattr(surf, a, None)
        if v:
            r = max(r, abs(float(v)))
    if r <= 0.0:
        return base
    # целимся в отклонение хорды ≈ 0.01 единицы: n ≈ π / sqrt(2·sag/r)
    sag = 0.01
    n = int(math.pi / math.sqrt(max(2.0 * sag / r, 1e-9))) + 1
    return max(base, min(cap, n))


def _cross_ellipse_horizontal(c, e, surf, u0, v0, crossings=None):
    """Пересечения горизонтали v=v0 с ЭЛЛИПС-ребром правее u0 (для точного point-in-loop).

    Эллипс в плоскости грани параметризован эксцентрической аномалией. Кривая режется на
    v-монотонные куски по экстремумам v (там dv/dt = 0), внутри каждого — бинарный поиск по
    параметру: он даёт ТОЧНУЮ точку на кривой, без хорд, поэтому мёртвой полосы не возникает.
    Возвращает число пересечений либо None (не смогли — падаем в полигон-fallback).
    """
    t0, t1 = (0.0, 2.0 * math.pi) if e.t0 is None or e.t1 is None else (float(e.t0), float(e.t1))
    if t1 < t0:
        t0, t1 = t1, t0
    if t1 - t0 < 1e-12:
        return 0

    def vt(t):
        return surf.project(c.point(t))[1]

    def ut(t):
        return surf.project(c.point(t))[0]

    # v(t) = constant + a*cos(t) + b*sin(t). No sampled-extremum
    # search: a short interval can contain a turning point near an end.
    peak = math.atan2(c.semi_v*c.v_dir.dot(surf.v_axis),
                      c.semi_u*c.u_dir.dot(surf.v_axis))
    turn = peak+math.pi*math.ceil((t0-peak)/math.pi)
    cuts = [t0]
    for v in (turn,turn+math.pi,turn+math.tau):
        if t0<v<t1:
            cuts.append(v)
    cuts.append(t1)
    cnt = 0
    for i in range(len(cuts) - 1):
        ta, tb = cuts[i], cuts[i + 1]
        va = vt(ta) if ta!=t0 else surf.project(e.v_start.point)[1]
        vb = vt(tb) if tb!=t1 else surf.project(e.v_end.point)[1]
        if (va > v0) == (vb > v0):                    # half-open: кусок не пересекает уровень
            continue
        lo, hi = ta, tb
        for _ in range(60):                           # бинарный поиск точки v(t) = v0
            mid = 0.5 * (lo + hi)
            if (vt(mid) > v0) == (va > v0):
                lo = mid
            else:
                hi = mid
        hit = ut(0.5 * (lo + hi))
        if crossings is not None:
            crossings.append(hit)
        if hit > u0:
            cnt += 1
    return cnt


def _point_in_planar_loop_exact(uv, loop, surf, crossings=None):
    """Точка-в-петле на ПЛОСКОСТИ с ТОЧНЫМ учётом дуг окружностей (Fable, письмо #7).
    Луч из точки в +u; для отрезков — стандартный half-open crossing по концам; для дуг —
    аналитическое пересечение горизонтали v=v0 с окружностью, дуга разрезана на v-монотонные
    куски в экстремумах (углы ±π/2), у каждого куска ≤1 пересечение и та же half-open логика.
    Никакой дискретизации → никакой сагитты → нет мёртвой полосы вокруг круглых кромок.

    РОБАСТНОСТЬ (важно): half-open правило работает только если ОБЩИЕ концы соседних кусков
    имеют ОДНИ И ТЕ ЖЕ координаты. Поэтому (1) концы дуг берутся из спроецированных вершин —
    тех же, что у соседних отрезков, а не из vc + R·sin; (2) полная окружность режется ТОЛЬКО в
    экстремумах (sin(±π/2) = ±1 точно), а не в 0/2π, где две копии одной точки различаются
    округлением и луч проходит «между» ними (так терялось пересечение у отверстия на оси y=0).
    Возвращает None, если в петле есть кривая без точной ветки (fallback на полигон)."""
    u0, v0 = uv[0], uv[1]
    cross = 0
    two_pi = 2.0 * math.pi
    for ce in loop.coedges:
        e = ce.edge
        c = e.curve if e is not None else None
        tname = type(c).__name__ if c is not None else "None"
        if c is None or tname == "Line":
            a = surf.project(e.v_start.point); b = surf.project(e.v_end.point)
            if (a[1] > v0) != (b[1] > v0):
                ux = a[0] + (v0 - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
                if crossings is not None:
                    crossings.append(ux)
                if ux > u0:
                    cross += 1
            continue
        if tname == "Ellipse":
            # ТОЧНАЯ ветка для эллипса (косой срез цилиндра). Та же схема, что у окружности:
            # горизонталь v=v0 пересекает эллипс аналитически, кривая режется на v-монотонные
            # куски в экстремумах по v. Без неё эллипс шёл полигоном и давал ту же мёртвую
            # полосу: замер на R=60 — при k=0.999 промахивалось 64 из 72 точек у кромки.
            res = _cross_ellipse_horizontal(c, e, surf, u0, v0, crossings)
            if res is None:
                return None
            cross += res
            continue
        if tname != "Circle":
            return None
        cuv = surf.project(_vec3c(c.center)); uc, vc = cuv[0], cuv[1]
        R = float(c.radius)
        dv = v0 - vc
        if abs(dv) > R:
            continue                                   # горизонталь не задевает окружность
        root = math.sqrt(max(0.0, R * R - dv * dv))
        full = (e.v_start is e.v_end) or e.t0 is None or e.t1 is None
        if full:
            # два куска: правый (−π/2..π/2) и левый (π/2..3π/2); концы — экстремумы, приватные
            pieces = [((uc, vc - R), (uc, vc + R), +1.0), ((uc, vc + R), (uc, vc - R), -1.0)]
        else:
            pa = surf.project(e.v_start.point); pb = surf.project(e.v_end.point)   # ОБЩИЕ вершины
            t0, t1 = float(e.t0), float(e.t1)
            if t1 < t0:
                t0, t1 = t1, t0
            def _ang(t):
                q = surf.project(c.point(t)); return math.atan2(q[1] - vc, q[0] - uc)
            a0 = _ang(t0); am = _ang(0.5 * (t0 + t1))
            d = am - a0
            while d > math.pi: d -= two_pi
            while d < -math.pi: d += two_pi
            span = t1 - t0
            a_lo, a_hi = (a0, a0 + span) if d >= 0 else (a0 - span, a0)
            # какая из спроецированных вершин соответствует a_lo (по расстоянию до точки на угле)
            plo = (uc + R * math.cos(a_lo), vc + R * math.sin(a_lo))
            if (plo[0] - pa[0]) ** 2 + (plo[1] - pa[1]) ** 2 <= (plo[0] - pb[0]) ** 2 + (plo[1] - pb[1]) ** 2:
                A, B = pa, pb
            else:
                A, B = pb, pa
            # разрезы в экстремумах (углы π/2 + kπ) строго внутри (a_lo, a_hi)
            cuts = []
            k = math.ceil((a_lo - math.pi / 2) / math.pi)
            while True:
                ac = math.pi / 2 + k * math.pi
                if ac >= a_hi - 1e-12:
                    break
                if ac > a_lo + 1e-12:
                    cuts.append(ac)
                k += 1
            pts = [A] + [(uc, vc + R * (1.0 if math.sin(ac) > 0 else -1.0)) for ac in cuts] + [B]
            angs = [a_lo] + cuts + [a_hi]
            pieces = []
            for i in range(len(pts) - 1):
                side = 1.0 if math.cos(0.5 * (angs[i] + angs[i + 1])) >= 0 else -1.0
                pieces.append((pts[i], pts[i + 1], side))
        for (Apt, Bpt, side) in pieces:
            if (Apt[1] > v0) != (Bpt[1] > v0):
                if crossings is not None:
                    crossings.append(uc + side * root)
                if uc + side * root > u0:
                    cross += 1
    return (cross % 2) == 1


def _point_in_uv_loop(uv, loop, surf, tol=1e-6):
    """Point-in-polygon в UV: петля дискретизируется в UV-полигон, ray-crossing (Dan Sunday).
    Периодические поверхности (шов, грабля из эпика): полигон РАЗМОТАН непрерывно по v
    (_loop_uv_polygon), точка тестируется во всех фазовых сдвигах v+k·период."""
    per = _surface_v_period(surf)
    if per == 0.0:
        # ПЛОСКОСТЬ: ТОЧНЫЙ тест с аналитическими дугами (Fable #7). Дискретизация окружности
        # 32-угольником давала мёртвую полосу шириной R·(1−cos(π/32)) = 0.47% R вокруг каждой
        # круглой кромки: пересечение луча с крышкой терялось, чётность переворачивалась
        # (цилиндр R=60 → CSG 5/2000, R=1 → 0, потому что полоса там 5 микрон).
        # Допуском такое не накрыть — это ошибка АППРОКСИМАЦИИ, а не точности.
        r = _point_in_planar_loop_exact(uv, loop, surf)
        if r is not None:
            return r
    poly = _loop_uv_polygon(loop, surf, _adaptive_samples(loop, surf))
    poly = _unfold_singular_vertices(poly, loop, surf)
    if len(poly) < 3:
        return False
    if per <= 0.0:
        return _point_in_polygon_2d(uv, poly)
    vmin = min(q[1] for q in poly); vmax = max(q[1] for q in poly)
    u0, v0 = uv[0], uv[1]
    # фазовые сдвиги, попадающие в окно размотанного полигона (с запасом в период)
    k_lo = int(math.floor((vmin - v0) / per)) - 1
    k_hi = int(math.ceil((vmax - v0) / per)) + 1
    for k in range(k_lo, k_hi + 1):
        if _point_in_polygon_2d((u0, v0 + k * per), poly):
            return True
    return False


def _loop_uv_polygon_spanfix(loop, surf, samples=32):
    """Обёртка над разверткой петли: если span развёртки по v ПРЕВЫШАЕТ ПЕРИОД поверхности
    (спираль — эвристика знаков полных кругов дала промежуточный выход за период), перебрать
    все знаковые комбинации полных кругов (их ≤ 2^k, k мал) и взять вариант с валидным
    замыканием и МИНИМАЛЬНЫМ span. Развёртка грани на цилиндре обязана умещаться в период."""
    pts = _loop_uv_polygon(loop, surf, samples)
    try:
        per = _surface_v_period(surf)
    except Exception:
        per = None
    if not per or not pts:
        return pts
    pts = _unfold_singular_vertices(pts, loop, surf)      # апекс/полюс → отрезок по v (S2)
    vs = [q[1] for q in pts]
    if max(vs) - min(vs) <= per + 1e-6:
        return pts
    full_n = 0
    for ce in loop.coedges:
        e = ce.edge
        c = e.curve if e is not None else None
        if c is not None and type(c).__name__ == "Circle" and \
                e.v_start is e.v_end:
            full_n += 1
    if full_n == 0 or full_n > 6:
        return pts
    best = None
    for mask in range(1 << full_n):
        signs = [1.0 if (mask >> i) & 1 else -1.0 for i in range(full_n)]
        cand = _loop_uv_polygon(loop, surf, samples, _force_signs=signs)
        if not cand:
            continue
        cvs = [q[1] for q in cand]
        span = max(cvs) - min(cvs)
        # замыкание: последняя точка должна возвращаться к первой (по v, с точностью < π)
        clo = abs(cvs[-1] - cvs[0])
        clo = min(clo, abs(clo - per))
        if clo > math.pi:
            continue
        if best is None or span < best[0]:
            best = (span, cand)
    return best[1] if best is not None else pts


def _loop_uv_polygon(loop, surf, samples=32, _force_signs=None):
    """Дискретизировать петлю в UV-полигон (рёбра-кривые → точки в UV поверхности).
    Для периодических поверхностей координата v РАЗМАТЫВАЕТСЯ непрерывно вдоль петли
    (каждая следующая точка сдвигается на k·период к предыдущей): скачок угла +π→−π больше
    не прошивает полигон насквозь (фикс граблей «Периодич. UV → point-in-face ненадёжен»)."""
    pts = []
    # РАННИЙ ПУТЬ (протокол §2 письма Fable): НЕпериодическая поверхность (плоскость) + петля
    # из единственной ЗАМКНУТОЙ коники (окружность/эллипс — грань-диск/грань-срез). Периодическая
    # машинерия (размотка v, знаки полных кругов) не нужна; сэмплим конику по параметру и проецируем.
    # Чинит и тесселяцию (0 треуг. на эллипс-грани), и point-in-face. Круговые диски идут тем же
    # путём (sample_full круга = прежний полигон); ветки ниже — для периодических/составных петель.
    if _surface_v_period(surf) == 0.0 and len(loop.coedges) == 1:
        ce0 = loop.coedges[0]
        e0 = ce0.edge
        c0 = e0.curve if e0 is not None else None
        if c0 is not None and hasattr(c0, "sample_full") and e0.v_start is e0.v_end:
            out = []
            if type(c0).__name__ == "Circle":
                # СОГЛАСОВАННОСТЬ С СОСЕДНЕЙ ГРАНЬЮ (Fable #10): замкнутая окружность обода у
                # крышки и у боковины — ОДНО ребро, и точки должны совпасть. Смешанная ветка ниже
                # сэмплит полный круг `samples` точками ОТ ФАЗЫ ВЕРШИНЫ; sample_full(32) давал другое
                # число точек и другую фазу → 128 граничных рёбер у голого цилиндра.
                n = samples
                d0 = e0.v_start.point - _vec3c(c0.center)
                ph0 = math.atan2(d0.dot(_vec3c(c0.v_dir)), d0.dot(_vec3c(c0.u_dir)))
                for i in range(n):
                    try:
                        out.append(surf.project(c0.point(ph0 + 2.0 * math.pi * i / n)))
                    except Exception:
                        pass
            else:
                for p3 in c0.sample_full(max(samples, 32)):
                    try:
                        out.append(surf.project(p3))
                    except Exception:
                        pass
            if len(out) >= 3:
                return out
    # Полные круги (замкнутые рёбра): их направление обхода НЕ определяется флагом orientation
    # (обе вершины совпадают, флаг топологически свободен). На периодической поверхности цепь
    # размотки замыкается только если полные круги петли идут ПОПЕРЕМЕННО (+2π, −2π, ...):
    # назначаем знаки чередованием в порядке следования. Частичные дуги однозначны по вершинам.
    full_sign = {}
    full_ces = []
    dv_rest = 0.0
    for ce in loop.coedges:
        e = ce.edge
        c = e.curve
        if c is not None and type(c).__name__ == "Circle" and e.v_start is e.v_end:
            full_ces.append(ce)
            continue
        # v-набег НЕ-полного сегмента (по вершинам): дуги — точной фазовой разницей в окне
        # [t0..t1]; линии/хорды — surface-v короткой дорогой (<π)
        sv0 = ce.start_vertex()
        ev0 = None
        if e is not None and sv0 is not None:
            ev0 = e.v_end if sv0 is e.v_start else e.v_start
        if sv0 is None or ev0 is None:
            continue
        if c is not None and type(c).__name__ == "Circle":
            ta0 = e.t0; tb0 = e.t1
            if ta0 is None or tb0 is None:
                d0 = e.v_start.point - _vec3c(c.center)
                d1 = e.v_end.point - _vec3c(c.center)
                ta0 = math.atan2(d0.dot(_vec3c(c.v_dir)), d0.dot(_vec3c(c.u_dir)))
                tb0 = math.atan2(d1.dot(_vec3c(c.v_dir)), d1.dot(_vec3c(c.u_dir)))
                while tb0 <= ta0 + 1e-12:
                    tb0 += 2 * math.pi
            ds0 = sv0.point - _vec3c(c.center)
            de0 = ev0.point - _vec3c(c.center)
            ps0 = _lift_phase(math.atan2(ds0.dot(_vec3c(c.v_dir)), ds0.dot(_vec3c(c.u_dir))),
                              ta0 - 1e-6, tb0 + 1e-6)
            pe0 = _lift_phase(math.atan2(de0.dot(_vec3c(c.v_dir)), de0.dot(_vec3c(c.u_dir))),
                              ta0 - 1e-6, tb0 + 1e-6)
            if ps0 is not None and pe0 is not None:
                dphi = pe0 - ps0
                # знак фазы кривой → знак surface-v через хиральность репера
                sax0 = getattr(surf, "axis", None)
                if sax0 is not None:
                    if _vec3c(c.u_dir).cross(_vec3c(c.v_dir)).dot(_vec3c(sax0)) < 0:
                        dphi = -dphi
                dv_rest += dphi
        else:
            try:
                v0s = surf.project(sv0.point)[1]
                v0e = surf.project(ev0.point)[1]
                d = v0e - v0s
                while d > math.pi:
                    d -= 2 * math.pi
                while d < -math.pi:
                    d += 2 * math.pi
                dv_rest += d
            except Exception:
                pass
    if full_ces and _force_signs is not None:
        for ii, ce in enumerate(full_ces):
            full_sign[id(ce)] = _force_signs[ii]
    elif full_ces:
        # знаки полных кругов из БАЛАНСА: Σ s_i·2π + Δv_прочих = 0 (замыкание размотки).
        # Слепое чередование ломается на смешанных петлях (круг + дуги + шовный коридор).
        k = len(full_ces)
        two_pi = 2.0 * math.pi
        mth = -dv_rest / two_pi
        mi = int(round(mth))
        if (k - mi) % 2 != 0:
            mi += 1 if mth > mi else -1
        if mi > k:
            mi = k if (k - k) % 2 == 0 else k - 1
        if mi < -k:
            mi = -k
        n_plus = (k + mi) // 2
        n_minus = k - n_plus
        p_left, m_left = n_plus, n_minus
        want = 1.0 if n_plus >= n_minus else -1.0
        for ce in full_ces:
            if want > 0 and p_left > 0:
                full_sign[id(ce)] = 1.0; p_left -= 1
            elif want < 0 and m_left > 0:
                full_sign[id(ce)] = -1.0; m_left -= 1
            elif p_left > 0:
                full_sign[id(ce)] = 1.0; p_left -= 1
            else:
                full_sign[id(ce)] = -1.0; m_left -= 1
            want = -want
    for ce in loop.coedges:
        e = ce.edge
        c = e.curve
        if c is not None and type(c).__name__ == "Circle":
            n = samples
            if e.v_start is not None and e.v_start is not e.v_end:
                # ЧАСТИЧНАЯ ДУГА (B-3.5.2): направление обхода задают ВЕРШИНЫ КОЭДЖА, НЕ флаг
                # orientation (после гео-sew и флипа через атрибут флаг не обязан соответствовать
                # параметризации кривой). Сэмпл: от фазы стартовой вершины к фазе конечной,
                # обе подняты в окно дуги [t0..t1].
                ta = e.t0; tb = e.t1
                if ta is None or tb is None:
                    d0 = e.v_start.point - _vec3c(c.center)
                    d1 = e.v_end.point - _vec3c(c.center)
                    ta = math.atan2(d0.dot(_vec3c(c.v_dir)), d0.dot(_vec3c(c.u_dir)))
                    tb = math.atan2(d1.dot(_vec3c(c.v_dir)), d1.dot(_vec3c(c.u_dir)))
                    while tb <= ta + 1e-12:
                        tb += 2 * math.pi
                sv2 = ce.start_vertex()
                ev2 = e.v_end if sv2 is e.v_start else e.v_start
                ds = sv2.point - _vec3c(c.center)
                de = ev2.point - _vec3c(c.center)
                ph_s = math.atan2(ds.dot(_vec3c(c.v_dir)), ds.dot(_vec3c(c.u_dir)))
                ph_e = math.atan2(de.dot(_vec3c(c.v_dir)), de.dot(_vec3c(c.u_dir)))
                ph_s2 = _lift_phase(ph_s, ta - 1e-6, tb + 1e-6)
                ph_e2 = _lift_phase(ph_e, ta - 1e-6, tb + 1e-6)
                if ph_s2 is None or ph_e2 is None:
                    ph_s2 = ta if ph_s2 is None else ph_s2
                    ph_e2 = tb if ph_e2 is None else ph_e2
                for i in range(n + 1):
                    frac = i / n
                    t = ph_s2 + (ph_e2 - ph_s2) * frac
                    try:
                        pts.append(surf.project(c.point(t)))
                    except Exception:
                        pass
                continue
            # фаза старта = параметр СТАРТОВОЙ ВЕРШИНЫ coedge на кривой (не фаза u_dir!):
            # иначе при окружностях с разными u_dir (SSI vs конструктор) ломаная получает
            # «возвраты» на стыках рёбер и even-odd парность рушится (2-й слой UV-грабли).
            t0 = 0.0
            sv = ce.start_vertex()
            if sv is not None:
                d = sv.point - _vec3c(c.center)
                t0 = math.atan2(d.dot(_vec3c(c.v_dir)), d.dot(_vec3c(c.u_dir)))
            sgn = full_sign.get(id(ce), 1.0 if ce.orientation else -1.0)
            # знак чередования задан в УГЛОВОМ пространстве ПОВЕРХНОСТИ; переводим в шаг по
            # параметру t кривой через хиральность репера кривой относительно оси поверхности
            # (реперы SSI-окружностей с противоположных граней имеют разную хиральность!)
            sax = getattr(surf, "axis", None)
            if sax is not None and id(ce) in full_sign:
                hh = _vec3c(c.u_dir).cross(_vec3c(c.v_dir)).dot(_vec3c(sax))
                if hh < 0:
                    sgn = -sgn
            step = (2 * math.pi / n) * sgn
            for i in range(n):
                p3 = c.point(t0 + step * i)
                try:
                    pts.append(surf.project(p3))
                except Exception:
                    pass
        else:
            v = ce.start_vertex()
            if v is not None:
                try:
                    pts.append(surf.project(v.point))
                except Exception:
                    pass
            # НЕ-КРУГОВЫЕ КРИВЫЕ (эллипс, маршированная) — сэмпл по параметру ребра (Fable #10).
            # Раньше — только стартовая вершина: эллипс тройника заменялся ХОРДОЙ, линзы
            # искажались, а соседние грани (с другими вершинами) не сшивались (456 граничных рёбер).
            # Число и положение точек зависят только от РЕБРА → обе грани получают одни точки.
            if c is not None and hasattr(c, "point") and not hasattr(c, "direction") and \
                    e.t0 is not None and e.t1 is not None and e.v_start is not e.v_end:
                try:
                    ta, tb = float(e.t0), float(e.t1)
                    if tb < ta:
                        ta, tb = tb, ta
                    pa = c.point(ta)
                    sv = ce.start_vertex()
                    fwd = (pa - sv.point).length() <= (c.point(tb) - sv.point).length()
                    span = tb - ta
                    if type(c).__name__ == "IntersectionCurve":
                        n = max(8, int(math.ceil(64.0 * span)))
                    else:
                        n = max(3, int(math.ceil(samples * span / (2.0 * math.pi))))
                    for i in range(1, n):
                        t = (ta + span * i / n) if fwd else (tb - span * i / n)
                        p3 = c.point(t)
                        if p3 is not None:
                            pts.append(surf.project(p3))
                except Exception:
                    pass
    per = _surface_v_period(surf)
    if per > 0.0 and len(pts) > 1:
        half = per * 0.5
        out = [pts[0]]
        prev_v = pts[0][1]
        for (u, v) in pts[1:]:
            dv = v - prev_v
            k = math.floor((dv + half) / per)
            v_adj = v - k * per
            out.append((u, v_adj))
            prev_v = v_adj
        pts = out
    return pts


def _point_in_polygon_2d(pt, poly):
    """Ray-crossing point-in-polygon (нечёт=внутри). pt, poly[i] — (u,v)."""
    x, y = pt[0], pt[1]
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]; xj, yj = poly[j]
        if ((yi > y) != (yj > y)):
            xint = xi + (y - yi) / (yj - yi) * (xj - xi)
            if x < xint:
                inside = not inside
        j = i
    return inside


# ═════════════════════════════════════════════════════════════════════════════
# B-3.5.2 — IMPRINT РАЗОМКНУТЫХ КРИВЫХ (Fable, заход №3). Линии и дуги, планарные грани и
# боковины. Схема: кроссинги кривой с границами ОБЕИХ trimmed-граней (аналитика) → глобальная
# сегментация (ловушка №1: точки-сиды общие) → сеть сегментов на грани → пути (граница→граница
# через внутренние узлы) → imprint пути: spur-цепь lmev (слит Мянтюли) + финальный lmef.
# Грабля эпика «указатели протухают после lmef» закрыта пере-поиском коэджей по вершинам.
# ═════════════════════════════════════════════════════════════════════════════


def _edge_geom(e):
    """Геометрия ребра для кроссингов: ("line", o, d, t0, t1) | ("circle", curve, t0, t1, closed).
    None-кривая → хорда как линия с t в [0, длина]."""
    c = e.curve
    if c is not None and type(c).__name__ == "Circle":
        closed = e.v_start is e.v_end
        t0, t1 = e.t0, e.t1
        if t0 is None or t1 is None or (not closed and abs((t1 or 0) - (t0 or 0)) < 1e-12):
            if closed:
                t0, t1 = 0.0, 2.0 * math.pi
            else:
                d0 = e.v_start.point - _vec3c(c.center)
                d1 = e.v_end.point - _vec3c(c.center)
                t0 = math.atan2(d0.dot(_vec3c(c.v_dir)), d0.dot(_vec3c(c.u_dir)))
                t1 = math.atan2(d1.dot(_vec3c(c.v_dir)), d1.dot(_vec3c(c.u_dir)))
                while t1 <= t0 + 1e-12:
                    t1 += 2.0 * math.pi
        return ("circle", c, t0, t1, closed)
    if isinstance(c,CylinderSection):
        return ("section",c,e.t0,e.t1,e.v_start is e.v_end)
    if c is not None and isinstance(c, IntersectionCurve):
        # маршированная кривая: параметр t∈[0,1], период 1.0 (не 2π)
        closed = e.v_start is e.v_end
        t0, t1 = e.t0, e.t1
        if t0 is None or t1 is None or (not closed and abs((t1 or 0) - (t0 or 0)) < 1e-12):
            if closed:
                t0, t1 = 0.0, 1.0
            else:
                t0 = c.param_of_point(e.v_start.point)
                t1 = c.param_of_point(e.v_end.point)
                while t1 <= t0 + 1e-12:
                    t1 += 1.0
        return ("march", c, t0, t1, closed)
    if c is not None and type(c).__name__ == "Ellipse":
        closed = e.v_start is e.v_end
        t0, t1 = e.t0, e.t1
        if t0 is None or t1 is None or (not closed and abs((t1 or 0) - (t0 or 0)) < 1e-12):
            if closed:
                t0, t1 = 0.0, 2.0 * math.pi
            else:
                t0 = c.param_of_point(e.v_start.point)
                t1 = c.param_of_point(e.v_end.point)
                while t1 <= t0 + 1e-12:
                    t1 += 2.0 * math.pi
        return ("ellipse", c, t0, t1, closed)
    if c is not None and hasattr(c, "direction"):
        o = _vec3c(c.origin); d = _vec3c(c.direction)
        t0 = (e.v_start.point - o).dot(d)
        t1 = (e.v_end.point - o).dot(d)
        if t1 < t0:
            t0, t1 = t1, t0
        return ("line", o, d, t0, t1)
    a = e.v_start.point; b = e.v_end.point
    d = b - a
    L = d.length()
    if L < 1e-15:
        return None
    return ("line", a, d * (1.0 / L), 0.0, L)


def _find_face_vertex_near(face, p, tol=1e-6):
    for lp in face.loops:
        for ce in lp.coedges:
            v = ce.start_vertex()
            if v is not None and (v.point - p).length() < tol:
                return v
    return None


def _find_boundary_edge_containing(face, p, tol=1e-6, *, margin=10.):
    """Ребро петель грани, СТРОГО содержащее точку p (по геометрии ребра)."""
    return _containing_edge(face.loops, p, tol, margin)


def _on_loop_boundary(loop, p, tol):
    """Inclusive trim membership. The chord of a curved edge is not its boundary."""
    for ce in loop.coedges:
        v = ce.start_vertex()
        if v is not None and (v.point - p).length() <= tol:
            return True
    return _containing_edge((loop,), p, tol, 1., inclusive=True) is not None


def _containing_edge(loops, p, tol, margin, *, inclusive=False):
    inset = 0. if inclusive else tol
    for lp in loops:
        for ce in lp.coedges:
            e = ce.edge
            if e is None:
                continue
            eg = _edge_geom(e)
            if eg is None:
                continue
            if eg[0] == "line":
                o, d, t0, t1 = eg[1], eg[2], eg[3], eg[4]
                t = (p - o).dot(d)
                if t0 + inset < t < t1 - inset and (o + d * t - p).length() < tol * margin:
                    return e
            elif eg[0] == "section":
                c,t0,t1 = eg[1:4]
                try:
                    t = _lift_phase(c.param_of_point(p),t0,t1)
                except (ArithmeticError,ValueError):
                    continue
                if t is not None and (c.point(t)-p).length()<=tol:
                    return e
            elif eg[0] == "march":
                # непланарная маршированная кривая: центра/оси нет → дистанция напрямую через
                # протокол (param_of_point → point), с проверкой попадания в окно дуги
                c, t0, t1, closed = eg[1], eg[2], eg[3], eg[4]
                try:
                    tp = c.param_of_point(p)
                except Exception:
                    continue
                q = c.point(tp)
                if q is None or (q - p).length() > tol * margin:
                    continue
                if closed:
                    return e
                lo, hi = (t0, t1) if t0 <= t1 else (t1, t0)
                tpn = tp
                while tpn < lo - 1e-12:
                    tpn += 1.0
                while tpn > hi + 1e-12:
                    tpn -= 1.0
                if lo + inset < tpn < hi - inset:
                    return e
            else:
                c, t0, t1, closed = eg[1], eg[2], eg[3], eg[4]
                # честная дистанция точка-КРИВАЯ: √(осевое² + в-плоскости²)
                # (|‖p−c‖−r| — это дистанция до СФЕРЫ: точка над плоскостью дуги ложно
                # «на границе»). Круг: в-плоскости = |r_in − r|. Эллипс: дистанция в
                # плоскости до кривой через param_of_point (radius нет — §6б письма Fable).
                _dp = p - _vec3c(c.center)
                _cax = _vec3c(c.axis) if getattr(c, "axis", None) is not None \
                    else _vec3c(c.u_dir).cross(_vec3c(c.v_dir))
                _cal = _cax.length()
                if _cal < 1e-12:
                    continue
                _cax = _cax * (1.0 / _cal)
                _h = _dp.dot(_cax)
                if hasattr(c, "radius"):
                    _rin = (_dp - _cax * _h).length()
                    _din = _rin - c.radius
                else:
                    p_in = p - _cax * _h
                    q = c.point(c.param_of_point(p_in))
                    _din = (p_in - q).length()
                if (_h * _h + _din * _din) > (tol * margin) ** 2:
                    continue
                ph = c.param_of_point(p)
                if closed:
                    return e
                if _lift_phase(ph, t0 + inset, t1 - inset) is not None:
                    return e
    return None


def _point_on_face_boundary(face, p, tol=1e-6, *, margin=10.):
    return (_find_face_vertex_near(face, p, tol) is not None or
            _find_boundary_edge_containing(face, p, tol, margin=margin) is not None)


def _wall_turn(frame, curve, forward, delta, closed):
    """Directed change of angle of a bounded arc on a cylindrical chart.

    Spatial sections are cut at their angular turning points. Projected
    conics may cover the long arc or an entire period, including the seam.
    """
    if isinstance(curve, Line):
        return 0.
    delta = math.remainder(delta, math.tau)
    if isinstance(curve, (Circle, Ellipse)):
        positive = (frame.axis.dot(curve.u_dir.cross(curve.v_dir)) > 0) == forward
        if closed:
            return math.tau if positive else -math.tau
        return delta % math.tau if positive else -((-delta) % math.tau)
    if not isinstance(curve, CylinderSection):
        raise CoreGapError("unsupported cylindrical trim")
    return delta


def _in_angular_window(start, end, angle):
    """Half-open counterclockwise interval between distinct endpoints."""
    # Section sweeps may use any lift of the query meridian.
    angle = math.remainder(angle, math.tau)
    # atan2 can use either sign of pi at a shared meridian.
    if start == math.pi:
        start = -math.pi
    if end == math.pi:
        end = -math.pi
    if angle == math.pi:
        angle = -math.pi
    if start < end:
        return start <= angle < end
    return angle >= start or angle < end


def _rim_contains_angle(edge, surface, angle):
    """Half-open projected window on a circular carrier.

    Use the actual common vertices. At a shared endpoint the ray counts
    one crossing for consecutive arcs and zero or two for a turning point.
    Endpoints may straddle the branch cut of atan2.
    """
    if edge.v_start is edge.v_end:
        return True
    start = surface.project(edge.v_start.point)[1]
    end = surface.project(edge.v_end.point)[1]
    turn = _wall_turn(surface, edge.curve, True, end-start, False)
    if not turn:
        raise CoreGapError("indistinguishable angular trim endpoints")
    if turn < 0:
        start, end = end, start
    return _in_angular_window(start, end, angle)


def _section_height(edge, surface, angle):
    """Meridian crossing of a monotone quarter (or a subarc).

    Half open angular windows use the actual shared vertices. The common
    perpendicular is radial on both surfaces, so its coordinate is known
    without a height search. Select the quadrant of this particular window.
    """
    v0 = surface.project(edge.v_start.point)[1]
    v1 = surface.project(edge.v_end.point)[1]
    width = math.remainder(v1-v0,math.tau)
    if width < 0:
        v0, v1 = v1, v0
    if not width or not _in_angular_window(v0, v1, angle):
        return None
    return _branch_height(edge,surface,angle)


def _branch_height(edge, surface, angle):
    """Height on a known monotone branch. The caller owns endpoint inclusion."""
    c = edge.curve
    x = (surface.unproject(0.,angle)-c.origin).dot(c.axis)
    mid = (edge.t0+edge.t1)*.5
    if c.branch:
        t = math.copysign(math.acos(max(-1.,min(1.,x/c.r))), math.sin(mid))
    else:
        f = max(0.,min(1.,(x+c.r)/(c.R+c.r-c.d)))
        t = math.atan2(math.copysign(math.sqrt(f),math.sin(mid)),
                       math.copysign(math.sqrt(1.-f),math.cos(mid)))
    return (c.point(t)-surface.origin).dot(surface.axis)


def _cyl_face_contains(face, X, tol=1e-6, only_loops=None):
    """Parity above the query along a generator of a cylindrical face.

    Analytic rims use half-open angular windows. Do not move the ray near
    an axial edge: even a small angular displacement can change the cell.
    Only a legacy marched trace can request a displaced sampling line.
    """
    surf = face.surface
    ax = _vec3c(surf.axis)
    axl = ax.length()
    if axl < 1e-12:
        return False
    ax = ax * (1.0 / axl)
    o = _vec3c(surf.origin)
    u_X = (X - o).dot(ax)
    rad = X - o - ax * u_X
    rl = rad.length()
    if rl < 1e-12:
        return False
    # точка ОБЯЗАНА лежать на самой поверхности грани: иначе (напр. точка на боковине другого
    # тела) меридианный счёт даёт ложное «внутри» и точка учитывается дважды
    _R = getattr(surf, "radius", None)
    if _R is not None and abs(rl - _R) > max(tol * 100, 1e-4):
        return False
    e1, e2 = surf.frame()
    v_X = math.atan2(rad.dot(_vec3c(e2)), rad.dot(_vec3c(e1)))
    two_pi = 2.0 * math.pi

    def wrap(a):
        while a > math.pi:
            a -= two_pi
        while a < -math.pi:
            a += two_pi
        return a

    for dv in (0.0, 3.7e-4, -7.1e-4, 1.3e-3, -2.9e-3):
        vv = v_X + dv
        Pdir1 = _vec3c(e1) * math.cos(vv) + _vec3c(e2) * math.sin(vv)
        cnt = 0
        degenerate = False
        for lp in (only_loops if only_loops is not None else face.loops):
            for ce in lp.coedges:
                e = ce.edge
                if e is None:
                    continue
                g = _edge_geom(e)
                if g is None:
                    continue
                if g[0] in ("circle", "ellipse"):
                    if not _rim_contains_angle(e, surf, vv):
                        continue
                    c = g[1]
                    if g[0] == "circle":
                        height = (_vec3c(c.center)-o).dot(ax)
                    else:
                        # The generator meets the plane of the ellipse once.
                        n = _vec3c(c.u_dir).cross(_vec3c(c.v_dir))
                        rate = ax.dot(n)
                        if abs(rate) < 1e-12:
                            raise CoreGapError("ellipse plane parallel to a generator")
                        height = (_vec3c(c.center)-o-Pdir1*surf.radius).dot(n)/rate
                    if abs(height-u_X) <= tol:
                        return True
                    cnt += height > u_X
                elif g[0] == "section":
                    height = _section_height(e,surf,vv)
                    if height is not None and height>u_X:
                        cnt += 1
                elif g[0] == "march":
                    # маршированная (непланарная) дуга: аналитики нет → скан по параметру,
                    # ищем смену знака разности фаз (пересечение меридиана vv) и считаем
                    # только пересечения ВЫШЕ точки (u > u_X), как и планарные ветки
                    c, t0g, t1g, closedg = g[1], g[2], g[3], g[4]
                    nsc = 192
                    prev_dv = None
                    prev_u = None
                    for i in range(nsc + 1):
                        tt = t0g + (t1g - t0g) * (float(i) / nsc)
                        P = c.point(tt % 1.0 if closedg else tt)
                        if P is None:
                            prev_dv = None
                            continue
                        u_p = (P - o).dot(ax)
                        rp = P - o - ax * u_p
                        if rp.length() < 1e-12:
                            prev_dv = None
                            continue
                        v_p = math.atan2(rp.dot(_vec3c(e2)), rp.dot(_vec3c(e1)))
                        dvp = wrap(v_p - vv)
                        if prev_dv is not None and abs(dvp) < math.pi / 2 and abs(prev_dv) < math.pi / 2:
                            if (prev_dv <= 0.0 < dvp) or (dvp <= 0.0 < prev_dv):
                                # линейная интерполяция высоты в точке пересечения
                                w = abs(prev_dv) / max(abs(prev_dv) + abs(dvp), 1e-30)
                                u_cross = prev_u + (u_p - prev_u) * w
                                if abs(u_cross - u_X) < tol * 10:
                                    degenerate = True
                                    break
                                if u_cross > u_X:
                                    cnt += 1
                        prev_dv = dvp
                        prev_u = u_p
                    if degenerate:
                        break
                else:
                    # ОБЩЕЕ РЕБРО НА ЦИЛИНДРЕ (эллипс среза, хорда, маршированная) — S6, Fable:
                    # численно считаем пересечения меридиана v=vv с полилинией ребра в (u,v):
                    # прежде такие рёбра молча пропускались (фаска у скруглённого угла: CSG 13/300)
                    c_e = getattr(e, "curve", None)
                    if c_e is not None and e.t0 is not None and e.t1 is not None and \
                            type(c_e).__name__ not in ("Line", "Circle"):
                        try:
                            npts = 48
                            uv_pts = []
                            for k in range(npts + 1):
                                tt = float(e.t0) + (float(e.t1) - float(e.t0)) * k / npts
                                q = c_e.point(tt)
                                rq = q - o - ax * (q - o).dot(ax)
                                if rq.length() < 1e-12:
                                    continue
                                uv_pts.append(((q - o).dot(ax), math.atan2(rq.dot(_vec3c(e2)), rq.dot(_vec3c(e1)))))
                            for k in range(len(uv_pts) - 1):
                                (ua, va), (ub, vb) = uv_pts[k], uv_pts[k + 1]
                                da, db = wrap(va - vv), wrap(vb - vv)
                                if abs(db - da) > math.pi:
                                    continue                        # переход через период — не крест
                                if (da < 0) != (db < 0) and abs(db - da) > 1e-15:
                                    tcr = -da / (db - da)
                                    u_cr = ua + (ub - ua) * tcr
                                    if u_cr <= u_X + tol:
                                        cnt += 1
                        except Exception:
                            pass
                        continue
                    # An axial edge has zero width analytically. Its endpoints
                    # can have distinct projected angles from rounding. Close
                    # that half-open interval for rays below both endpoints:
                    # otherwise one of the adjacent rims can be counted alone.
                    if "seam" not in e.flags:
                        a, b = e.v_start.point, e.v_end.point
                        lo, hi = sorted(((a-o).dot(ax), (b-o).dot(ax)))
                        if lo-tol <= u_X <= hi+tol:
                            if (surf._radial(a)-rad).length() <= tol:
                                return True
                        elif u_X < lo:
                            va, vb = surf.project(a)[1], surf.project(b)[1]
                            width = math.remainder(vb-va, math.tau)
                            if width < 0:
                                va, vb = vb, va
                            if width and _in_angular_window(va, vb, vv):
                                cnt += 1
            if degenerate:
                break
        if not degenerate:
            return (cnt % 2) == 1
    return (cnt % 2) == 1
