# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""geom.ssi — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.linalg import (Vec3)
from .curve import IntersectionCurve
from .conic import (Conic, _CONIC_CIRCLE, _CONIC_ELLIPSE, _CONIC_LINE, _plane_cylinder_conic, _plane_cylinder_sections, _plane_plane_line, _plane_quadric_conic, _plane_sphere_conic, _sphere_sphere_conic)
from .curve import CylinderSection
from ..core.limits import _builder_h
from .march import (_march_newton_correct, _march_tangent)
from .surface import (ConeSurface, CylinderSurface, PlaneSurface, SphereSurface, _surface_center, _surface_extent)
from ..core.errors import CoreGapError


#: Батч маршинга (канон §22): открытая работа, число шагов заранее неизвестно → проверка на
#: границе батча, а не на каждом шаге (шаг — это Ньютон, горячий цикл).
_MARCH_BATCH = 256
_NEWTON_STEPS = 40


def _march_branch(surf_f, surf_g, start, step=0.05, max_pts=100000, box=None, h=None):
    """
    Трассировать ОДНУ ветвь кривой пересечения от start (C-4.A). Предиктор-корректор: шаг вдоль
    касательной, Ньютон обратно на кривую. Замыкание петли (возврат к старту) или выход за box.
    Возвращает список 3D-точек. box=(cx,cy,cz,half) ограничивает область (None=не ограничивать).

    ВЕГЕТАТИВКА (§5 открытая работа — порциями по ходу, §22 батчами, §20 слой вооружён сам):
    каждые `_MARCH_BATCH` шагов — пол + упорство + величина батча, ДО шагов батча.
      калибровка (§10): окружность R=1 при step 0.05 — ~125 точек (типично); крупная кривая
      ~10⁴ (тяжело-честно); ×10 = 10⁵ = `max_pts`. Одна ветвь серотонин почти не трогает —
      зубы в ЧИСЛЕ ветвей (пары граней × ветви): их поток топит упорство, а сами пары
      оплачены страхом на входе булеана.
    `max_pts` — НЕ заслонка безопасности, а геометрическое утверждение «пересечение
    ограниченных тел конечно» (10⁵ шагов по 0.05 = кривая длиной 5000). Его превышение —
    вопрос корректности («кривая не замкнулась»), не бомба; гормоны от него не зависят.
    """
    h = _builder_h(h)
    h.stress()
    start = _march_newton_correct(surf_f, surf_g, start)
    if start is None:
        return []
    t0 = _march_tangent(surf_f, surf_g, start)
    if t0 is None:
        return []
    h.charge(128)
    pts = [start]
    x = start; t_prev = t0
    for _i in range(max_pts):
        if _i % _MARCH_BATCH == 0:
            h.stress()                                 # §1 пол + §2 упорство (номер батча)
            h.stress_amount(_MARCH_BATCH / 64.0)       # §3 величина батча: шаг = Ньютон
            h.charge(min(_MARCH_BATCH, max_pts - _i) * 128)
        t = _march_tangent(surf_f, surf_g, x)
        if t is None:
            break
        if t.dot(t_prev) < 0:
            t = t * -1.0                              # сохраняем направление обхода
        xp = x + t * step                             # предиктор
        xn = _march_newton_correct(surf_f, surf_g, xp)
        if xn is None:
            break
        # замыкание петли: вернулись близко к старту (после нескольких шагов)
        if len(pts) > 3 and (xn - start).length() < step * 0.6 and t.dot(t0) > 0:
            break
        if box is not None:
            cx, cy, cz, half = box
            if (abs(xn.x - cx) > half + 1e-6 or abs(xn.y - cy) > half + 1e-6
                    or abs(xn.z - cz) > half + 1e-6):
                pts.append(xn)
                break                                 # вышли за область
        pts.append(xn)
        t_prev = t; x = xn
    return pts


def _turning_system(surf_f, surf_g, x, d):
    """Система для turning-точки (C-4.A): [f, g, (∇f×∇g)·d]. 3 ур, 3 неизв. НЕ переопределённая
    ∇f×∇g=0! На каждой замкнутой петле есть точка, где касательная ⊥ d (экстремум вдоль d)."""
    f = surf_f.implicit(x); g = surf_g.implicit(x)
    gf = surf_f.gradient(x); gg = surf_g.gradient(x)
    cr = gf.cross(gg)
    return f, g, cr.dot(d)


def _find_turning_points(surf_f, surf_g, box, grid=6, dirs=None, *, h=None):
    """
    Найти turning-точки (сиды всех ветвей, C-4.A). Мультистарт-Ньютон 3×3 по сетке в box,
    несколько направлений d (чтобы не потерять петлю ⊥ d). Якобиан численный (центр. разности).
    Возвращает список дедуплицированных 3D-точек на кривой пересечения.
    """
    h = _builder_h(h)
    h.stress()
    h.bits_cost(grid, 8)
    cx, cy, cz, half = box
    if dirs is None:
        dirs = [Vec3(0, 0, 1), Vec3(0, 1, 0), Vec3(1, 0, 0)]
    found = []
    eps = 1e-6

    def newton(x0, d):
        x = x0
        for _ in range(_NEWTON_STEPS):
            f0, g0, h0 = _turning_system(surf_f, surf_g, x, d)
            if abs(f0) < 1e-9 and abs(g0) < 1e-9 and abs(h0) < 1e-7:
                return x
            # численный якобиан 3×3
            cols = []
            for ax in (Vec3(eps, 0, 0), Vec3(0, eps, 0), Vec3(0, 0, eps)):
                fp = _turning_system(surf_f, surf_g, x + ax, d)
                fm = _turning_system(surf_f, surf_g, x - ax, d)
                cols.append(((fp[0]-fm[0])/(2*eps), (fp[1]-fm[1])/(2*eps), (fp[2]-fm[2])/(2*eps)))
            # решить J·Δ = −F (Крамер 3×3)
            J = [[cols[0][0], cols[1][0], cols[2][0]],
                 [cols[0][1], cols[1][1], cols[2][1]],
                 [cols[0][2], cols[1][2], cols[2][2]]]
            det = (J[0][0]*(J[1][1]*J[2][2]-J[1][2]*J[2][1])
                   - J[0][1]*(J[1][0]*J[2][2]-J[1][2]*J[2][0])
                   + J[0][2]*(J[1][0]*J[2][1]-J[1][1]*J[2][0]))
            if abs(det) < 1e-16:
                return None
            b = (-f0, -g0, -h0)
            dx = (b[0]*(J[1][1]*J[2][2]-J[1][2]*J[2][1]) - J[0][1]*(b[1]*J[2][2]-J[1][2]*b[2]) + J[0][2]*(b[1]*J[2][1]-J[1][1]*b[2])) / det
            dy = (J[0][0]*(b[1]*J[2][2]-J[1][2]*b[2]) - b[0]*(J[1][0]*J[2][2]-J[1][2]*J[2][0]) + J[0][2]*(J[1][0]*b[2]-b[1]*J[2][0])) / det
            dz = (J[0][0]*(J[1][1]*b[2]-b[1]*J[2][1]) - J[0][1]*(J[1][0]*b[2]-b[1]*J[2][0]) + b[0]*(J[1][0]*J[2][1]-J[1][1]*J[2][0])) / det
            x = x + Vec3(dx, dy, dz)
            if x.length() > 1e6:
                return None
        return None

    for d in dirs:
        for i in range(grid):
            # One grid slice, with up to 40 Newton iterations per starting point.
            h.stress()
            h.stress_amount(grid * grid * _NEWTON_STEPS)
            for j in range(grid):
                for k in range(grid):
                    sx = cx - half + 2*half*(i+0.5)/grid
                    sy = cy - half + 2*half*(j+0.5)/grid
                    sz = cz - half + 2*half*(k+0.5)/grid
                    r = newton(Vec3(sx, sy, sz), d)
                    if r is None:
                        continue
                    if abs(r.x-cx) > half+1e-3 or abs(r.y-cy) > half+1e-3 or abs(r.z-cz) > half+1e-3:
                        continue
                    # дедупликация
                    h.stress_amount(len(found) / 16)
                    if not any((r - q).length() < 1e-4 for q in found):
                        h.charge(128)
                        found.append(r)
    return found


def _trace_all_branches(surf_f, surf_g, box, step=0.05, h=None):
    """
    Трассировать ВСЕ ветви кривой пересечения (C-4.A). Сиды = turning-точки; от каждого
    непокрытого сида — маршинг ветви. Возвращает список ветвей (каждая — список 3D-точек).
    """
    h = _builder_h(h)
    h.stress()
    seeds = _find_turning_points(surf_f, surf_g, box, h=h)
    branches = []
    covered_points = 0

    for s in seeds:
        h.stress()
        h.stress_amount(covered_points / 16)
        if any((s - c).length() < step * 1.5 for branch in branches for c in branch):
            continue
        br = _march_branch(surf_f, surf_g, s, step=step, box=box, h=h)
        if len(br) >= 3:
            branches.append(br)
            covered_points += len(br)
    return branches


def _cylinder_cylinder_intersect(c1, c2, box=None, *, h=None):
    """
    Intersect the two radial intervals along the common perpendicular.
    Parallel axes and the two crossing ellipses have simpler conic carriers.
    """
    h = _builder_h(h)
    h.stress()
    w1 = c1.axis; w2 = c2.axis; r1 = c1.radius; r2 = c2.radius
    cross = w1.cross(w2)
    if 64*math.ulp(1.) < cross.length() < 1e-9:
        raise CoreGapError("nearly parallel cylinder axes require a better conditioned frame")
    if cross.length() < 1e-9:
        # ПАРАЛЛЕЛЬНЫЕ оси → пересечение = прямые (образующие) или совпадение/пусто
        # расстояние между осями
        dv = c2.origin - c1.origin
        along = w1 * dv.dot(w1)
        perp = dv - along
        D = perp.length()
        if D < 1e-9:                                  # соосные
            return [Conic.empty()]                    # равные→совпадение (спец), разные→пусто
        if D > r1 + r2 + 1e-9 or D < abs(r1 - r2) - 1e-9:
            return [Conic.empty()]                    # не пересекаются / один внутри
        # 2 прямые пересечения (или 1 при касании). Направление = ось.
        # точки прямых: в плоскости ⟂ оси, окружности радиусов r1,r2 с центрами разнесёнными на D
        u = perp * (1.0 / D)                          # направление между центрами (в ⟂-плоскости)
        v = w1.cross(u)                               # второе ⟂ направление
        # x вдоль u от центра c1: x = (D²+r1²−r2²)/(2D), y=±√(r1²−x²)
        xproj = (D * D + r1 * r1 - r2 * r2) / (2.0 * D)
        yy = r1 * r1 - xproj * xproj
        base = c1.origin + u * xproj
        if yy <= 1e-12:
            return [Conic.line(base, w1)]             # касание — 1 прямая
        yv = math.sqrt(yy)
        return [Conic.line(base + v * yv, w1), Conic.line(base - v * yv, w1)]
    # The common perpendicular bounds the distance between all axis points.
    if abs((c2.origin-c1.origin).dot(cross)) > (r1+r2)*cross.length():
        return [Conic.empty()]
    # РАВНЫЕ РАДИУСЫ + ПЕРЕСЕКАЮЩИЕСЯ ОСИ → ДВА ЭЛЛИПСА в биссектрисных плоскостях
    # Пересечение двух равных цилиндров с
    # пересекающимися осями симметрично относительно обеих биссектрис (нормали w1±w2 через
    # точку пересечения осей P); каждая биссектрисная плоскость режет ОБА цилиндра в одном
    # эллипсе. Тройник труб равного диаметра — самый частый реальный кейс.
    if abs(r1-r2) <= 64*math.ulp(max(r1,r2)):
        dP = c2.origin - c1.origin
        if abs(dP.dot(cross)) <= 64*math.ulp(max(r1,r2))*cross.length():   # оси КОМПЛАНАРНЫ → пересекаются
            cl2 = cross.dot(cross)
            s = (dP.cross(w2)).dot(cross) / cl2                  # P = c1.origin + s·w1
            P = c1.origin + w1 * s
            out = []
            for nrm in (w1 + w2, w1 - w2):
                if nrm.length() < 1e-9:
                    continue
                con = _plane_cylinder_conic(PlaneSurface(P, nrm), c1)
                if con is not None and con.kind in (_CONIC_CIRCLE, _CONIC_ELLIPSE):
                    out.append(con)
            if len(out) == 2:
                return out
    h.stress_amount(8)
    h.charge(2048)
    a, b = (c1,c2) if r1 <= r2 else (c2,c1)
    n = a.axis.cross(b.axis)
    sine = n.length()
    n = n*(1./sine)
    delta = a.origin-b.origin
    offset = delta.dot(n)
    if offset < 0:
        n, sine, offset = n*(-1.), -sine, -offset
    r, outer = a.radius, b.radius
    eps = 64*math.ulp(max(r,outer,offset))
    if min(abs(offset-(outer-r)), abs(offset-(outer+r))) <= eps:
        raise CoreGapError("cylinder contact at an endpoint of the radial intervals")
    # Origin at the foot on the smaller axis. The other foot is origin - n*d.
    origin = a.origin - a.axis*(delta.dot(b.axis.cross(n))/sine)
    u, v = b.axis*(-1./sine), a.axis*(1./sine)
    sides = (-1,1) if offset < outer-r else (0,)
    return [CylinderSection(origin,n,u,v,r,outer,offset,k) for k in sides]


def _surface_intersect(a, b, *, h=None):
    """
    Подбирает вычислитель по паре поверхностей. Результат см. в Surface.intersect.
    Симметричные пары используют общий вычислитель, но порядок и параметризация
    полученных ветвей могут зависеть от порядка операндов.
    """
    h = _builder_h(h)
    h.stress()
    ta = type(a).__name__; tb = type(b).__name__
    # нормализуем: плоскость первым, если есть
    if isinstance(b, PlaneSurface) and not isinstance(a, PlaneSurface):
        a, b = b, a
        ta, tb = tb, ta
    if isinstance(a, PlaneSurface):
        if isinstance(b, SphereSurface):
            return [_plane_sphere_conic(a, b)]
        if isinstance(b, CylinderSurface):
            return _plane_cylinder_sections(a,b)
        if isinstance(b, PlaneSurface):
            return _plane_plane_line(a, b)
        if isinstance(b, ConeSurface):
            conic = _plane_quadric_conic(a, b)
            if conic is not None:
                return [conic]                        # эллипс/окружность (замкнутая коника)
            return _march_quadric_pair(a, b, h=h)     # парабола/гипербола → маршинг
    # сфера∩сфера = окружность
    if isinstance(a, SphereSurface) and isinstance(b, SphereSurface):
        return [_sphere_sphere_conic(a, b)]
    # Цилиндры дают прямые, эллипсы или аналитические пространственные ветви.
    if isinstance(a, CylinderSurface) and isinstance(b, CylinderSurface):
        return _cylinder_cylinder_intersect(a, b, h=h)
    # КОАКСИАЛЬНЫЕ цилиндр/конус → окружность АНАЛИТИЧЕСКИ (до маршинга): это путь фаски
    # и потая, где инструмент всегда соосен кромке
    _co = _coaxial_pair_circles(a, b)
    if _co is not None:
        return _co
    cylinder,sphere = (a,b) if isinstance(a,CylinderSurface) else (b,a)
    if isinstance(cylinder,CylinderSurface) and isinstance(sphere,SphereSurface):
        d = cylinder._radial(sphere.center).length()
        if abs(d-cylinder.radius) > sphere.radius:
            return [Conic.empty()]
    # ЛЮБАЯ другая пара квадрик (сфера∩цилиндр, конус∩*, ...) → маршинг всех ветвей
    if a.is_quadric() and b.is_quadric():
        return _march_quadric_pair(a, b, h=h)
    raise CoreGapError(
        "intersection %s ∩ %s — not quadrics" % (ta, tb))


def _as_v(p):
    return p if isinstance(p, Vec3) else Vec3(*p)


def _coaxial_pair_circles(a, b, tol=1e-9):
    """КОАКСИАЛЬНЫЕ квадрики пересекаются по ОКРУЖНОСТЯМ — аналитически (Fable #8).

    Инструмент фаски всегда соосен своей кромке (конус на кромке отверстия соосен цилиндру
    отверстия; конус на наружной кромке диска — боковине). Маршинг такую пару проходит, но
    даёт полилинию, а вырожденная квартика ещё и выглядит для детектора как касание. Точный
    путь: приравниваем радиусы вдоль общей оси и получаем окружность.

    Возвращает список Conic-окружностей либо None, если пара не коаксиальна.
    """
    ta, tb = type(a).__name__, type(b).__name__
    # ТОЛЬКО цилиндр×конус: это путь фаски и потая. Пару конус×конус не трогаем — там
    # маршинг даёт ветви, на которые опирается регресс квадрик (144 проверки), и подменять
    # их окружностью без нужды не стоит.
    if {ta, tb} != {"CylinderSurface", "ConeSurface"}:
        return None
    ax_a = _as_v(a.axis); ax_b = _as_v(b.axis)
    la, lb = ax_a.length(), ax_b.length()
    if la < 1e-12 or lb < 1e-12:
        return None
    ax_a = ax_a * (1.0 / la); ax_b = ax_b * (1.0 / lb)
    if abs(abs(ax_a.dot(ax_b)) - 1.0) > 1e-7:
        return None                                   # оси не параллельны
    o_a = _as_v(a.origin); o_b = _as_v(b.origin)
    d = o_b - o_a
    if (d - ax_a * d.dot(ax_a)).length() > max(tol, 1e-7) * 100:
        return None                                   # оси параллельны, но НЕ совпадают

    def radius_at(surf, ax, o, t):
        """Радиус поверхности на расстоянии t вдоль оси от общей опорной точки o_a."""
        if type(surf).__name__ == "CylinderSurface":
            return surf.radius, 0.0                   # (радиус, наклон)
        h = float(surf.height)
        if abs(h) < 1e-12:
            return None, None
        base = (_as_v(surf.origin) - o_a).dot(ax_a)
        k = (surf.radius2 - surf.radius1) / h
        # наклон задан вдоль СОБСТВЕННОЙ оси конуса; вдоль опорной ax_a он меняет знак, если
        # оси антипараллельны (Fable #9: стенка отверстия смотрит вниз, конус потая — вверх;
        # без этого t уезжал, r ≤ 0 → Conic.empty() → пара молча выбрасывалась)
        sgn = 1.0 if _as_v(surf.axis).dot(ax_a) > 0 else -1.0
        k *= sgn
        return surf.radius1 + k * (t - base), k

    # r_a(t) = r_b(t) → линейное уравнение по t
    ra0, ka = radius_at(a, ax_a, o_a, 0.0)
    rb0, kb = radius_at(b, ax_a, o_a, 0.0)
    if ra0 is None or rb0 is None:
        return None
    dk = ka - kb
    out = []
    if abs(dk) < 1e-12:
        if abs(ra0 - rb0) > max(tol, 1e-9):
            return [Conic.empty()]                    # параллельные образующие, не пересекаются
        return None                                   # совпадающие поверхности — не наш случай
    t = (rb0 - ra0) / dk
    r = ra0 + ka * t
    if r <= 1e-12:
        return [Conic.empty()]
    c = o_a + ax_a * t
    u_dir = Vec3(1, 0, 0) if abs(ax_a.x) < 0.9 else Vec3(0, 1, 0)
    u_dir = u_dir - ax_a * u_dir.dot(ax_a)
    u_dir = u_dir * (1.0 / u_dir.length())
    v_dir = ax_a.cross(u_dir)
    cv = Conic(_CONIC_CIRCLE)
    cv.center = c
    cv.radius = r
    cv.axis = ax_a
    cv.u_dir = u_dir
    cv.v_dir = v_dir
    out.append(cv)
    return out


def _march_quadric_pair(a, b, box=None, *, h=None):
    """Маршинг всех ветвей пересечения двух квадрик → список Conic-обёрток полилиний (C-4.A).
    Универсальный путь для пар без замкнутой формулы (сфера∩цилиндр, конус∩*, парабола/гипербола)."""
    h = _builder_h(h)
    h.stress()
    if box is None:
        c = _surface_center(a) + _surface_center(b)
        c = c * 0.5
        half = _surface_extent(a) + _surface_extent(b) + 2.0
        box = (c.x, c.y, c.z, half)
    branches = _trace_all_branches(a, b, box=box, step=0.05, h=h)
    out = []
    for br in branches:
        # ПРОЦЕДУРНАЯ кривая, а не `Conic(_CONIC_LINE)` с пустыми point/direction: тот костыль
        # уже чинился для цилиндр∩цилиндр (Заход 2), здесь он оставался для остальных пар
        # квадрик и делал булеан с конусом молчаливым no-op — `_conic_to_curve` падал на
        # `Line(None, None)`, пара граней выбрасывалась, difference возвращал тело как есть.
        closed = False
        if len(br) > 2:
            gap = (br[0] - br[-1]).length()
            step_len = (br[1] - br[0]).length()
            closed = gap < max(2.5 * step_len, 1e-6)
        # ФИЛЬТР НЕВЯЗКИ: маршинг может вернуть мусорную ветвь для поверхностей, которые на
        # самом деле НЕ пересекаются (соосные цилиндры разного радиуса и т.п.). Раньше это
        # маскировалось тем, что обёртка Conic(_CONIC_LINE) всё равно падала и пара молча
        # выбрасывалась; после перехода на IntersectionCurve мусор пошёл дальше и валил
        # imprint («точка входа/выхода не на границе грани»). Точки настоящей кривой обязаны
        # лежать на ОБЕИХ поверхностях.
        bad = False
        h.stress()
        for index in range(0, len(br), max(1, len(br) // 8)):
            q = br[index]
            try:
                if max(abs(a.implicit(q)), abs(b.implicit(q))) > 1e-4:
                    bad = True
                    break
            except (ArithmeticError, ValueError):
                bad = True
                break
        if bad:
            raise CoreGapError("quadric intersection: an unreliable branch cannot be discarded")
        cv = IntersectionCurve(a, b, polyline=br, closed=closed)
        cv.lines = br                       # обратная совместимость (старый код читает .lines)
        out.append(cv)
    if not out:
        raise CoreGapError("quadric search found no branch and could not prove separation")
    return out
