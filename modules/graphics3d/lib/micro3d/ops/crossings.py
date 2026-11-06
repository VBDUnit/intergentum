# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ops.crossings — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..brep.query import (_edge_geom)
from ..core.linalg import (_vec3c)
from ..geom.curve import (Circle, Ellipse, IntersectionCurve, Line, _circ_phase, _lift_phase)


def _cross_line_line(o1, d1, o2, d2, tol=1e-7):
    """Пересечение 2 прямых в 3D (ближайшие точки, дистанция < tol). → [(t1, t2, point)]."""
    r = o1 - o2
    a = d1.dot(d1); b = d1.dot(d2); c = d2.dot(d2)
    d = d1.dot(r); e = d2.dot(r)
    den = a * c - b * b
    if abs(den) < 1e-14:
        return []                                   # параллельны (коллинеарные наложения — ON-кейс)
    t1 = (b * e - c * d) / den
    t2 = (a * e - b * d) / den
    p1 = o1 + d1 * t1; p2 = o2 + d2 * t2
    if (p1 - p2).length() > tol:
        return []
    return [(t1, t2, (p1 + p2) * 0.5)]


def _cross_line_circle(o, d, circ, tol=1e-7):
    """Пересечение прямой и окружности в 3D. → [(t_line, phase_circle, point)]."""
    n = _vec3c(circ.axis)
    nl = n.length()
    n = n * (1.0 / nl) if nl > 1e-12 else n
    c0 = _vec3c(circ.center)
    denom = d.dot(n)
    out = []
    if abs(denom) > tol:
        t = (c0 - o).dot(n) / denom
        p = o + d * t
        if abs((p - c0).length() - circ.radius) < tol * 10 + 1e-7:
            out.append((t, _circ_phase(circ, p), p))
        return out
    # прямая ∥ плоскости окружности
    if abs((o - c0).dot(n)) > tol * 10 + 1e-7:
        return []
    # в плоскости: |o + t·d − c| = r → квадратное
    oc = o - c0
    a = d.dot(d); b = 2 * oc.dot(d); cc = oc.dot(oc) - circ.radius ** 2
    disc = b * b - 4 * a * cc
    if disc < -1e-12:
        return []
    disc = max(disc, 0.0)
    sq = math.sqrt(disc)
    for t in ((-b - sq) / (2 * a), (-b + sq) / (2 * a)):
        p = o + d * t
        out.append((t, _circ_phase(circ, p), p))
    if len(out) == 2 and abs(out[0][0] - out[1][0]) < 1e-9:
        out = out[:1]                               # касание
    return out


def _cross_circle_circle(c1, c2, tol=1e-7):
    """Пересечение 2 окружностей в 3D (копланарные). → [(phase1, phase2, point)]."""
    n1 = _vec3c(c1.axis); n2 = _vec3c(c2.axis)
    n1 = n1 * (1.0 / n1.length()); n2 = n2 * (1.0 / n2.length())
    if abs(abs(n1.dot(n2)) - 1.0) > 1e-6:
        return []                                   # некопланарные — v2
    if abs((_vec3c(c2.center) - _vec3c(c1.center)).dot(n1)) > tol * 10 + 1e-7:
        return []
    p1 = _vec3c(c1.center); p2 = _vec3c(c2.center)
    dv = p2 - p1
    dd = dv.length()
    r1, r2 = c1.radius, c2.radius
    if dd < 1e-12 or dd > r1 + r2 + tol or dd < abs(r1 - r2) - tol:
        return []
    a = (r1 * r1 - r2 * r2 + dd * dd) / (2 * dd)
    h2 = r1 * r1 - a * a
    h = math.sqrt(max(h2, 0.0))
    ex = dv * (1.0 / dd)
    ey = n1.cross(ex)
    base = p1 + ex * a
    pts = [base + ey * h]
    if h > tol:
        pts.append(base - ey * h)
    return [(_circ_phase(c1, p), _circ_phase(c2, p), p) for p in pts]


def _cross_conic_conic(c1, c2, tol=1e-7):
    """Кресты двух ПЛАНАРНЫХ коник (окружность/эллипс) в РАЗНЫХ плоскостях. ОБЩИЙ метод (не
    Штейнмец-формула): кресты лежат на линии пересечения плоскостей коник L = P1∩P2; L∩c1
    (≤2 точки в плоскости c1) → фильтр «точка на c2». → [(t1, t2, p)] (параметры на c1, c2).
    Subsumes сёдла Штейнмеца (для равных цилиндров L = линия биссектрис)."""
    n1 = _vec3c(c1.axis); n2 = _vec3c(c2.axis)
    o1 = _vec3c(c1.center); o2 = _vec3c(c2.center)
    ldir = n1.cross(n2); ll = ldir.length()
    if ll < 1e-12:
        return []                                   # плоскости ∥/совпадают — вне общего случая
    ldir = ldir * (1.0 / ll)
    det = n1.dot(n2.cross(ldir))                     # точка на L = пересечение 3 плоскостей
    if abs(det) < 1e-12:
        return []
    p0 = (n2.cross(ldir) * n1.dot(o1) + ldir.cross(n1) * n2.dot(o2)) * (1.0 / det)
    # L: p0 + s·ldir. Подстановка в конику c1 (локаль u,v; окружность = эллипс с su=sv=r)
    u1 = _vec3c(c1.u_dir); v1 = _vec3c(c1.v_dir)
    su1 = getattr(c1, "semi_u", None) or c1.radius
    sv1 = getattr(c1, "semi_v", None) or c1.radius
    dp = p0 - o1
    ua = dp.dot(u1); ub = ldir.dot(u1)               # u(s) = ua + s·ub
    va = dp.dot(v1); vb = ldir.dot(v1)               # v(s) = va + s·vb
    # (ua+s·ub)²/su² + (va+s·vb)²/sv² = 1 → квадрат по s
    A2 = (ub * ub) / (su1 * su1) + (vb * vb) / (sv1 * sv1)
    B2 = 2.0 * (ua * ub / (su1 * su1) + va * vb / (sv1 * sv1))
    C2 = (ua * ua) / (su1 * su1) + (va * va) / (sv1 * sv1) - 1.0
    if abs(A2) < 1e-15:
        return []
    disc = B2 * B2 - 4.0 * A2 * C2
    if disc < 0:
        return []
    sd = math.sqrt(max(0.0, disc))
    out = []
    for s in ((-B2 + sd) / (2.0 * A2), (-B2 - sd) / (2.0 * A2)):
        p = p0 + ldir * s
        # фильтр: точка реально на c2 (в его плоскости и на кривой)
        t2 = c2.param_of_point(p)
        if (c2.point(t2) - p).length() > tol * 50:
            continue
        t1 = c1.param_of_point(p)
        out.append((t1, t2, p))
    return out


def _cross_line_conic(o, d, conic, tol=1e-7):
    """Крест 3D-линии (o+t·d) с ПЛАНАРНОЙ коникой: линия ∩ плоскость коники = точка → фильтр
    «на конике». → [(t_line, t_conic, p)]."""
    n = _vec3c(conic.axis); cen = _vec3c(conic.center)
    nl = n.length()
    n = n * (1.0 / nl) if nl > 1e-15 else n
    dn = d.dot(n)
    dl = d.length()
    if abs(dn) < 1e-9 * max(1.0, dl):
        # ЛИНИЯ В ПЛОСКОСТИ КОНИКИ (S6, Fable): рёбра плоской грани лежат в плоскости её же
        # эллипса (косой вырез цилиндром через наклонную стенку) — до ДВУХ точек. В кадре коники
        # x = ((p−cen)·u)/su, y = ((p−cen)·v)/sv, x²+y² = 1 → квадратное уравнение по t.
        if abs((o - cen).dot(n)) > tol * 100 * max(1.0, cen.length()):
            return []                               # параллельна, но не в плоскости
        u = _vec3c(conic.u_dir); v = _vec3c(conic.v_dir)
        su = float(getattr(conic, "semi_u", getattr(conic, "radius", 1.0)))
        sv = float(getattr(conic, "semi_v", getattr(conic, "radius", 1.0)))
        ox = (o - cen).dot(u) / su; oy = (o - cen).dot(v) / sv
        dx = d.dot(u) / su;         dy = d.dot(v) / sv
        A = dx * dx + dy * dy; B = 2.0 * (ox * dx + oy * dy); C = ox * ox + oy * oy - 1.0
        if A < 1e-30:
            return []
        disc = B * B - 4.0 * A * C
        if disc < -1e-12:
            return []
        disc = max(0.0, disc)
        out = []
        for sgn in ((-1.0, 1.0) if disc > 1e-14 else (0.0,)):
            t = (-B + sgn * math.sqrt(disc)) / (2.0 * A)
            p = o + d * t
            tc = conic.param_of_point(p)
            if (conic.point(tc) - p).length() <= tol * 50 * max(1.0, su):
                out.append((t, tc, p))
        return out
    t = (cen - o).dot(n) / dn
    p = o + d * t
    tc = conic.param_of_point(p)
    if (conic.point(tc) - p).length() > tol * 50:
        return []
    return [(t, tc, p)]


def _cross_march_edge(curve, eg, tol=1e-7):
    """ОБЩИЙ численный кроссинг: маршированная кривая × опорная кривая ребра (line/circle/
    ellipse). Аналитики нет по построению → сканируем параметр кривой, ищем локальные минимумы
    расстояния до опорной кривой ребра и уточняем золотым сечением; принимаем, если расстояние
    село в tol И точка попала в параметрическое окно ребра. → [(t_curve, point)]."""
    def _dist_to_edge(p):
        """Расстояние от точки до опорной кривой ребра + её параметр (в окне или нет)."""
        if eg[0] == "line":
            o, d = eg[1], eg[2]
            dl2 = d.dot(d)
            if dl2 < 1e-30:
                return (p - o).length(), None
            t = (p - o).dot(d) / dl2
            return (o + d * t - p).length(), t
        c = eg[1]
        try:
            ph = c.param_of_point(p)
        except Exception:
            return None, None
        return (c.point(ph) - p).length(), ph

    def _in_window(par):
        if par is None:
            return False
        if eg[0] == "line":
            return eg[3] - 1e-7 <= par <= eg[4] + 1e-7
        return bool(eg[4]) or _lift_phase(par, eg[2], eg[3]) is not None

    pl = curve.polyline()
    if not pl:
        return []
    n = len(pl)
    closed = curve.is_closed()
    nsamp = max(4 * n, 64)
    period = 1.0
    ts = [period * i / nsamp for i in range(nsamp + (0 if closed else 1))]
    ds = []
    for t in ts:
        p = curve.point(t)
        d, _par = _dist_to_edge(p) if p is not None else (None, None)
        ds.append(d if d is not None else float("inf"))
    out = []
    m = len(ts)
    for i in range(m):
        i_prev = (i - 1) % m if closed else max(i - 1, 0)
        i_next = (i + 1) % m if closed else min(i + 1, m - 1)
        if i_prev == i or i_next == i:
            continue
        # локальный минимум расстояния
        if not (ds[i] <= ds[i_prev] and ds[i] <= ds[i_next]):
            continue
        if ds[i] > 0.25:                     # заведомо далеко — не кандидат
            continue
        # уточнение тернарным поиском в окне [t_prev, t_next]
        ta = ts[i_prev] if not closed or i_prev < i else ts[i] - period / nsamp
        tb = ts[i_next] if not closed or i_next > i else ts[i] + period / nsamp
        for _ in range(60):
            if tb - ta < 1e-12:
                break
            m1 = ta + (tb - ta) / 3.0
            m2 = tb - (tb - ta) / 3.0
            p1 = curve.point(m1 % period if closed else max(0.0, min(1.0, m1)))
            p2 = curve.point(m2 % period if closed else max(0.0, min(1.0, m2)))
            d1 = _dist_to_edge(p1)[0] if p1 is not None else float("inf")
            d2 = _dist_to_edge(p2)[0] if p2 is not None else float("inf")
            if d1 is None or d2 is None:
                break
            if d1 < d2:
                tb = m2
            else:
                ta = m1
        tstar = (ta + tb) / 2.0
        tstar = tstar % period if closed else max(0.0, min(1.0, tstar))
        p = curve.point(tstar)
        if p is None:
            continue
        dstar, par = _dist_to_edge(p)
        if dstar is None or dstar > max(tol, 1e-6) * 100:
            continue
        if not _in_window(par):
            continue
        # дедупликация по параметру кривой
        if any(abs(tstar - t0) < 1e-6 or abs(abs(tstar - t0) - period) < 1e-6
               for (t0, _p0) in out):
            continue
        out.append((tstar, p))
    return out


def _curve_edge_crossings(kind, geo, e, tol=1e-7):
    """Кроссинги кривой (kind,geo из _curve_geom_desc) с ребром e. → [(t_curve, point)]."""
    eg = _edge_geom(e)
    if eg is None:
        return []
    out = []
    if kind == "line" and eg[0] == "line":
        for (t1, t2, p) in _cross_line_line(geo[0], geo[1], eg[1], eg[2], tol):
            if eg[3] - 1e-7 <= t2 <= eg[4] + 1e-7:
                out.append((t1, p))
    elif kind == "line" and eg[0] == "circle":
        for (t, ph, p) in _cross_line_circle(geo[0], geo[1], eg[1], tol):
            if eg[4] or _lift_phase(ph, eg[2], eg[3]) is not None:
                out.append((t, p))
    elif kind == "circle" and eg[0] == "line":
        for (t, ph, p) in _cross_line_circle(eg[1], eg[2], geo[0], tol):
            if eg[3] - 1e-7 <= t <= eg[4] + 1e-7:
                out.append((ph, p))
    elif kind == "circle" and eg[0] == "circle":
        for (ph1, ph2, p) in _cross_circle_circle(geo[0], eg[1], tol):
            if eg[4] or _lift_phase(ph2, eg[2], eg[3]) is not None:
                out.append((ph1, p))
    elif (kind in ("circle", "ellipse") and eg[0] in ("circle", "ellipse")
          and (kind == "ellipse" or eg[0] == "ellipse")):
        # хотя бы одна коника — ЭЛЛИПС → общий conic×conic (circle×circle остался выше)
        for (t1, t2, p) in _cross_conic_conic(geo[0], eg[1], tol):
            if eg[4] or _lift_phase(t2, eg[2], eg[3]) is not None:
                out.append((t1, p))
    elif kind == "line" and eg[0] == "ellipse":
        for (t, tc, p) in _cross_line_conic(geo[0], geo[1], eg[1], tol):
            if eg[4] or _lift_phase(tc, eg[2], eg[3]) is not None:
                out.append((t, p))
    elif kind == "ellipse" and eg[0] == "line":
        for (t_line, t_conic, p) in _cross_line_conic(eg[1], eg[2], geo[0], tol):
            if eg[3] - 1e-7 <= t_line <= eg[4] + 1e-7:
                out.append((t_conic, p))
    elif kind == "march":
        # маршированная кривая × опорное ребро → ОБЩИЙ численный солвер (аналитики нет)
        out.extend(_cross_march_edge(geo[0], eg, tol))
    return out


def _curve_geom_desc(curve):
    """(kind, geo) для кроссингов: Line → ("line",(o,d)); Circle → ("circle",(curve,));
    Ellipse → ("ellipse",(curve,)) — замкнутая периодическая коника (кроссинг-солверов пока
    нет, но сегментация замкнутой кривой без кроссингов работает через is_closed)."""
    if isinstance(curve, Line):
        return ("line", (_vec3c(curve.origin), _vec3c(curve.direction)))
    if isinstance(curve, Circle):
        return ("circle", (curve,))
    if isinstance(curve, Ellipse):
        return ("ellipse", (curve,))
    if isinstance(curve, IntersectionCurve):
        # маршированная кривая (квартика cyl∩cyl и пр.): параметр t∈[0,1] вдоль полилинии,
        # point/tangent релаксируются Ньютоном на ОБЕ поверхности
        return ("march", (curve,))
    return (None, None)


def _face_boundary_crossings(curve, face, tol=1e-7):
    """Все кроссинги кривой с рёбрами петель грани. → отсортированный список t на кривой."""
    kind, geo = _curve_geom_desc(curve)
    if kind is None:
        return []
    ts = []
    for lp in face.loops:
        for ce in lp.coedges:
            if ce.edge is None:
                continue
            for (t, p) in _curve_edge_crossings(kind, geo, ce.edge, tol):
                ts.append(t)
    if kind == "circle":
        ts = sorted(set(round(t, 9) for t in ts))
    else:
        ts = sorted(set(round(t, 9) for t in ts))
    return ts
