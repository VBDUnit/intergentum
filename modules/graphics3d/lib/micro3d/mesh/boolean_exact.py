# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mesh.boolean_exact — точный булеан мешей на плоскостях (P-rep в дробях): дробление кусков,
метка «внутри/снаружи/на грани», выбор по таблице; сварка Т-стыков и слияние копланарных граней."""
import math
from bisect import bisect_left, bisect_right
from operator import itemgetter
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

from ..core.errors import (GeometryCoreError, MalformedError, UnsupportedError)
from ..core.limits import (_builder_h)
from ..core.rational import (_rat_bits, _to_rat)
from .geometry import (PolyMesh)
from .regions import simple_boundary
from .polyops import (_rebuild_poly_compact)


class RPlane:
    """
    Плоскость в ТОЧНЫХ рациональных координатах (P-rep для булеана, CAD_ЭПИК §8).
    Уравнение a*x + b*y + c*z + d = 0, коэффициенты Fraction. Нормаль (a,b,c) НЕ
    нормализуется (важен только ЗНАК, не длина). side(pt) → −1/0/+1 ТОЧНО (знак Fraction),
    без float-дрейфа. Это ядро робастности: касания/копланары решаются точным нулём.
    """
    __slots__ = ("a", "b", "c", "d", "k")

    def __init__(self, a, b, c, d, k=40):
        self.a = _to_rat(a); self.b = _to_rat(b)
        self.c = _to_rat(c); self.d = _to_rat(d)
        self.k = k                                   # норма разрядности места (_norm_bits)

    @classmethod
    def from_points(cls, p0, p1, p2, h=None, k=40):
        """Плоскость через 3 точки. Нормаль = (p1−p0)×(p2−p0) в Fraction (точно, без √:
        нормализация не нужна). d = −n·p0."""
        x0, y0, z0 = _to_rat(p0[0]), _to_rat(p0[1]), _to_rat(p0[2])
        x1, y1, z1 = _to_rat(p1[0]), _to_rat(p1[1]), _to_rat(p1[2])
        x2, y2, z2 = _to_rat(p2[0]), _to_rat(p2[1]), _to_rat(p2[2])
        _rat_bits(h, x0, y0, z0, x1, y1, z1, x2, y2, z2, k=k)
        ux, uy, uz = x1 - x0, y1 - y0, z1 - z0
        vx, vy, vz = x2 - x0, y2 - y0, z2 - z0
        # cross(u, v) — нормаль в Fraction (точно)
        a = uy * vz - uz * vy
        b = uz * vx - ux * vz
        c = ux * vy - uy * vx
        if a == 0 and b == 0 and c == 0:
            raise MalformedError("RPlane.from_points: points are collinear (zero normal)")
        d = -(a * x0 + b * y0 + c * z0)
        return cls(a, b, c, d, k)

    def eval(self, pt, h=None):
        """Значение a*x+b*y+c*z+d в точке (Fraction, точно). Знак = сторона."""
        x, y, z = _to_rat(pt[0]), _to_rat(pt[1]), _to_rat(pt[2])
        if h is not None:
            _rat_bits(h, self.a, self.b, self.c, self.d, x, y, z, k=self.k)
        return self.a * x + self.b * y + self.c * z + self.d

    def side(self, pt, h=None):
        """С какой стороны плоскости точка: −1 (сзади), 0 (на плоскости ТОЧНО), +1 (спереди).
        Точный знак — основа робастности булеана (касания = ровно 0, не «почти»)."""
        val = self.eval(pt, h)
        if val > 0:
            return 1
        if val < 0:
            return -1
        return 0

    def __repr__(self):
        return "RPlane(%s, %s, %s, %s)" % (self.a, self.b, self.c, self.d)

    def edge_intersect(self, p0, p1, s0=None, s1=None, h=None):
        """
        Точка пересечения ребра p0→p1 с плоскостью, если оно её пересекает (знаки концов
        разные). Возвращает точку в ТОЧНЫХ Fraction (линейная интерполяция → рациональна,
        БЕЗ корней) либо None (если ребро не пересекает или лежит в плоскости).
        s0/s1 — заранее вычисленные side (чтобы не пересчитывать). t = e0/(e0−e1) рационален.
        """
        e0 = self.eval(p0, h)
        e1 = self.eval(p1, h)
        # ребро пересекает плоскость строго, только если значения РАЗНОГО знака
        if (e0 > 0 and e1 > 0) or (e0 < 0 and e1 < 0):
            return None                              # целиком с одной стороны
        if e0 == 0 and e1 == 0:
            return None                              # ребро В плоскости (копланарно) — не точка
        if e0 == 0:
            return (_to_rat(p0[0]), _to_rat(p0[1]), _to_rat(p0[2]))   # конец на плоскости
        if e1 == 0:
            return (_to_rat(p1[0]), _to_rat(p1[1]), _to_rat(p1[2]))
        # разные знаки: t = e0 / (e0 − e1) ∈ (0,1), рационально
        t = e0 / (e0 - e1)
        x0, y0, z0 = _to_rat(p0[0]), _to_rat(p0[1]), _to_rat(p0[2])
        x1, y1, z1 = _to_rat(p1[0]), _to_rat(p1[1]), _to_rat(p1[2])
        if h is not None:
            _rat_bits(h, t, x0, y0, z0, x1, y1, z1, k=self.k)
        return (x0 + t * (x1 - x0), y0 + t * (y1 - y0), z0 + t * (z1 - z0))


# Классификация полигона относительно плоскости (для разрезания куска плоскостью, C-1.3).
# Результат side() полигона: все вершины спереди / сзади / копланарно / пересекает.
_POLY_COPLANAR = 0


_POLY_FRONT = 1


_POLY_BACK = 2


_POLY_SPANNING = 3


def _classify_polygon(rplane, verts, h=None):
    """
    Классифицировать полигон (список вершин-троек) относительно плоскости:
    FRONT (весь спереди), BACK (весь сзади), COPLANAR (весь в плоскости), SPANNING
    (пересекает — надо резать). Плюс список side каждой вершины (для split).
    """
    front = back = 0
    sides = []
    for v in verts:
        s = rplane.side(v, h)
        sides.append(s)
        if s > 0:
            front += 1
        elif s < 0:
            back += 1
    if front and back:
        kind = _POLY_SPANNING
    elif front:
        kind = _POLY_FRONT
    elif back:
        kind = _POLY_BACK
    else:
        kind = _POLY_COPLANAR
    return kind, sides


def _split_polygon(rplane, verts, h=None):
    """
    Разрезать полигон (список Fraction-вершин) плоскостью на FRONT- и BACK-части.
    Возвращает (coplanar_front, coplanar_back, front, back) — списки полигонов (каждый —
    список вершин). Классика Thibault-Naylor: идём по рёбрам, вершину кладём в ту сторону,
    где она лежит; на переходе через плоскость вставляем ТОЧКУ ПЕРЕСЕЧЕНИЯ в ОБА списка.
    Точки пересечения точные (Fraction). Копланарный полигон → в coplanar_front/back по
    ориентации нормали.
    """
    kind, sides = _classify_polygon(rplane, verts, h)
    if kind == _POLY_COPLANAR:
        # копланарный: в front или back по совпадению направления нормали (для мержа)
        pn = RPlane.from_points(verts[0], verts[1], verts[2], h, rplane.k) if len(verts) >= 3 else None
        same = pn is not None and (
            rplane.a * pn.a + rplane.b * pn.b + rplane.c * pn.c) > 0
        if same:
            return [list(verts)], [], [], []
        return [], [list(verts)], [], []
    if kind == _POLY_FRONT:
        return [], [], [list(verts)], []
    if kind == _POLY_BACK:
        return [], [], [], [list(verts)]
    # SPANNING: режем
    front = []; back = []
    n = len(verts)
    for i in range(n):
        j = (i + 1) % n
        vi = verts[i]; vj = verts[j]
        si = sides[i]; sj = sides[j]
        if si >= 0:
            front.append(vi)
        if si <= 0:
            back.append(vi)
        # ребро пересекает плоскость (строго разные знаки) → вставить точку в оба
        if (si > 0 and sj < 0) or (si < 0 and sj > 0):
            ip = rplane.edge_intersect(vi, vj, h=h)
            if ip is not None:
                front.append(ip); back.append(ip)
    out_front = [front] if len(front) >= 3 else []
    out_back = [back] if len(back) >= 3 else []
    return [], [], out_front, out_back


# ═══════════════════════════════════════════════════════════════════════════════════════════
# БУЛЕАН КЛАССИФИКАЦИЕЙ КУСКОВ (ТЗ_ЧИСТКА Ч2б #1: своё устройство по принципу Laidlaw, Trumbore,
# Hughes 1986 — «разрезать, пометить, выбрать»). Каждое тело дробится плоскостями граней другого
# (только там, где габариты пересекаются); кусок после дробления целиком внутри, снаружи или на
# поверхности другого тела; его метка — по одной внутренней точке; результат — выбор по таблице.
# Всё в точных дробях: касания и совпадающие грани — точный ноль, не «почти».
# ═══════════════════════════════════════════════════════════════════════════════════════════

#: метки куска относительно другого тела
_OUT, _IN, _ON_SAME, _ON_OPP = "out", "in", "on_same", "on_opp"

#: таблица выбора: операция → (что берём у A, что берём у B; у B «развернуть» для разности)
_KEEP = {
    "union": ((_OUT, _ON_SAME), (_OUT,), False),
    "intersection": ((_IN, _ON_SAME), (_IN,), False),
    "difference": ((_OUT, _ON_OPP), (_IN,), True),
}

#: направления луча чётности: сначала по осям (дроби не растут — знаменатели только от точки и
#: плоскости), при касании ребра или вершины (точный ноль) — следующее, затем «некруглые»
_RAYS = ((_Fraction(1), _Fraction(0), _Fraction(0)), (_Fraction(0), _Fraction(1), _Fraction(0)),
         (_Fraction(0), _Fraction(0), _Fraction(1)), (_Fraction(-1), _Fraction(0), _Fraction(0)),
         (_Fraction(1), _Fraction(3, 7), _Fraction(5, 11)), (_Fraction(2, 13), _Fraction(1), _Fraction(7, 17)),
         (_Fraction(3, 19), _Fraction(11, 23), _Fraction(1)), (_Fraction(-1), _Fraction(5, 29), _Fraction(-2, 31)))


def _bbox(poly):
    xs = [v[0] for v in poly]; ys = [v[1] for v in poly]; zs = [v[2] for v in poly]
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def _bbox_touch(a, b):
    """Габариты пересекаются или касаются (точно)."""
    return not (a[3] < b[0] or b[3] < a[0] or a[4] < b[1] or b[4] < a[1] or a[5] < b[2] or b[5] < a[2])


def _convex_patch(points, h, plane=None):
    """Check all supporting half-planes, including planarity, in the clipper's arithmetic."""
    n = len(points)
    if n <= 3:
        return True
    if plane is None and n > 64:
        return False
    h.stress_amount(n*n/8)
    if plane is None:
        try:
            plane = RPlane.from_points(*points[:3], h, _norm_bits([points], [], h))
        except MalformedError:
            return False
    if len(set(points)) != n or any(plane.eval(v, h) for v in points):
        return False
    normal = (plane.a, plane.b, plane.c)
    axis = max(range(3), key=lambda k: abs(normal[k]))
    x, y = (axis+1)%3, (axis+2)%3
    for i, b in enumerate(points):
        a = points[i-1]
        for c in points:
            cross = (b[x]-a[x])*(c[y]-a[y]) - (c[x]-a[x])*(b[y]-a[y])
            if cross*normal[axis] < 0:
                return False
    return True


class _Solid:
    """Тело-операнд: полигоны (точные вершины), их плоскости и габариты — считаются один раз."""
    __slots__ = ("polys", "planes", "boxes", "box")

    def __init__(self, polys, h, norm=40):
        h.stress_amount(sum(map(len, polys))/32)
        self.polys = [list(p) for p in polys]
        if any(len(p) < 3 for p in self.polys):
            raise MalformedError("Boolean input has a patch with fewer than three corners")
        self.planes = []
        self.boxes = []
        for p in self.polys:
            h.stress()
            pl = None
            for k in range(1, len(p) - 1):          # первая невырожденная тройка веера
                try:
                    pl = RPlane.from_points(p[0], p[k], p[k + 1], h, norm)
                    break
                except MalformedError:
                    continue
            if pl is None or not _convex_patch(p, h, pl):
                raise MalformedError("Boolean input patch %d is degenerate, nonplanar or nonconvex. "
                                     "Triangulate the source face before clipping." % len(self.planes))
            self.planes.append(pl)
            self.boxes.append(_bbox(p))
        self.box = (min(b[0] for b in self.boxes), min(b[1] for b in self.boxes), min(b[2] for b in self.boxes),
                    max(b[3] for b in self.boxes), max(b[4] for b in self.boxes),
                    max(b[5] for b in self.boxes)) if self.boxes else None


def _norm_bits(a_polys, b_polys, h):
    """Норма разрядности точной арифметики булеана, ВЫВЕДЕННАЯ из входа (канон §10, §14: норма —
    под место). Вход шириной b бит (числитель/знаменатель координат). Всё, что считает булеан, —
    сокращённые дроби (`Fraction`), то есть КАНОНИЧЕСКИЕ значения ограниченной алгебраической
    степени: плоскость — 2b (нормаль) и 3b (сдвиг), вершина куска — пересечение трёх плоскостей
    (Крамер, ≤ ~7b), внутренняя точка куска — центр трёх вершин (≤ 21b + 2), значение плоскости в
    ней — ≤ 25b. Норма 25b + 16 — честная верхняя оценка: честный ход живёт даром при ЛЮБОЙ позе
    и форме операндов (повёрнутый куб; куб − сфера, ~53 бита входа), а разрастание сверх
    алгебраической оценки (ошибка устройства, дроби без сокращения) по-прежнему гасит гейт
    экспонентой."""
    b = 1
    for polys in (a_polys, b_polys):
        h.stress_amount(len(polys) / 256.0)
        for p in polys:
            for v in p:
                for c in v:
                    c = _to_rat(c)
                    w = max(c.numerator.bit_length(), c.denominator.bit_length())
                    if w > b:
                        b = w
    return 25 * b + 16


def _fragments(src, cutter, h):
    """Раздробить полигоны `src` плоскостями граней `cutter` там, где габариты касаются.
    → [(кусок, номер исходного полигона src)]. Куски выпуклых входов выпуклы."""
    out = []
    for k, poly in enumerate(src.polys):
        pieces = [poly]
        bx = src.boxes[k]
        if cutter.box is None or not _bbox_touch(bx, cutter.box):
            out.extend((p, k) for p in pieces)
            continue
        seen = set()
        for j, pl in enumerate(cutter.planes):
            if pl is None or not _bbox_touch(bx, cutter.boxes[j]):
                continue
            key = _plane_key(cutter.polys[j])
            if key in seen:
                continue
            seen.add(key)
            nxt = []
            for pc in pieces:
                h.stress()
                cf, cb, f, b = _split_polygon(pl, pc, h)
                nxt.extend(cf); nxt.extend(cb); nxt.extend(f); nxt.extend(b)
            pieces = nxt
        out.extend((p, k) for p in pieces)
    return out


def _inner_point(poly):
    """Внутренняя точка выпуклого куска — центр треугольника веера (v0, vi, vi+1) с ненулевой
    площадью: строго внутри куска, и сумма ТРЁХ дробей, а не n (среднее всех вершин растило
    разрядность ~n·7b — куб − сфера выгорал на любой позе; норма `_norm_bits` считает эту точку)."""
    v0 = poly[0]
    for i in range(1, len(poly) - 1):
        a, b = poly[i], poly[i + 1]
        ux, uy, uz = a[0] - v0[0], a[1] - v0[1], a[2] - v0[2]
        wx, wy, wz = b[0] - v0[0], b[1] - v0[1], b[2] - v0[2]
        if uy * wz - uz * wy or uz * wx - ux * wz or ux * wy - uy * wx:
            return ((v0[0] + a[0] + b[0]) / 3, (v0[1] + a[1] + b[1]) / 3, (v0[2] + a[2] + b[2]) / 3)
    raise GeometryCoreError("boolean: a piece without area (all vertices on one line)")


def _drop_axis(pl):
    """Ось, вдоль которой плоскость проецируется без вырождения (наибольшая компонента нормали)."""
    a, b, c = abs(pl.a), abs(pl.b), abs(pl.c)
    return 0 if a >= b and a >= c else (1 if b >= c else 2)


def _in_polygon(pt, poly, pl):
    """Точка (в плоскости полигона) относительно полигона: 1 — внутри, 0 — на границе, −1 — снаружи.
    Проекция на две оси, подсчёт пересечений луча вдоль первой оси; всё точно."""
    ax = _drop_axis(pl)
    u, v = [(1, 2), (0, 2), (0, 1)][ax]
    px, py = pt[u], pt[v]
    n = len(poly)
    inside = False
    for i in range(n):
        x0, y0 = poly[i][u], poly[i][v]
        x1, y1 = poly[(i + 1) % n][u], poly[(i + 1) % n][v]
        cr = (x1 - x0) * (py - y0) - (y1 - y0) * (px - x0)       # на ребре — точный ноль
        if cr == 0 and min(x0, x1) <= px <= max(x0, x1) and min(y0, y1) <= py <= max(y0, y1):
            return 0
        if (y0 > py) != (y1 > py):
            xc = x0 + (py - y0) * (x1 - x0) / (y1 - y0)
            if xc > px:
                inside = not inside
    return 1 if inside else -1


def _classify(piece, src_plane, other, h):
    """Метка куска относительно тела `other`: на его поверхности (в ту же/обратную сторону) или
    внутри/снаружи — чётностью луча из внутренней точки (касание ребра/вершины — другой луч)."""
    p = _inner_point(piece)
    for j, pl in enumerate(other.planes):
        if pl is None or pl.side(p, h) != 0:
            continue
        if _in_polygon(p, other.polys[j], pl) >= 0:
            same = src_plane is not None and (pl.a * src_plane.a + pl.b * src_plane.b + pl.c * src_plane.c) > 0
            return _ON_SAME if same else _ON_OPP
    for d in _RAYS:
        crossings = 0
        clean = True
        for j, pl in enumerate(other.planes):
            if pl is None:
                continue
            h.stress()
            den = pl.a * d[0] + pl.b * d[1] + pl.c * d[2]
            if den == 0:
                continue                                         # луч параллелен плоскости
            t = -pl.eval(p, h) / den
            if t <= 0:
                continue
            q = (p[0] + t * d[0], p[1] + t * d[1], p[2] + t * d[2])
            w = _in_polygon(q, other.polys[j], pl)
            if w == 0:
                clean = False                                    # луч задел ребро/вершину
                break
            if w > 0:
                crossings += 1
        if clean:
            return _IN if crossings % 2 else _OUT
    raise UnsupportedError("mesh boolean: a point of a piece could not be classified (every ray hit an edge)",
                           code="BOOLEAN_CLASSIFY")


def _poly_boolean(op, a_polys, b_polys, h=None, origins=None):
    """Булеан двух замкнутых тел-полигонов (точные вершины) → полигоны результата.
    `origins` (список) — дополняется (тело 0|1, номер исходного полигона) на каждый полигон
    результата: родословная граней для отчёта операции (ТЗ_MVP М4)."""
    hh = _builder_h(h)
    hh.stress()
    keep_a, keep_b, flip_b = _KEEP[op]
    norm = _norm_bits(a_polys, b_polys, hh)
    A = _Solid(a_polys, hh, norm)
    B = _Solid(b_polys, hh, norm)
    hh.bits_cost(len(A.polys) * max(1, len(B.polys)), 24)    # пары граней — вегетативный гейт работы
    out = []
    for body, (src, oth, keep, flip) in enumerate(((A, B, keep_a, False), (B, A, keep_b, flip_b))):
        for piece, k in _fragments(src, oth, hh):
            if oth.box is None or not _bbox_touch(_bbox(piece), oth.box):
                lab = _OUT
            else:
                lab = _classify(piece, src.planes[k], oth, hh)
            if lab in keep:
                out.append(list(reversed(piece)) if flip else piece)
                if origins is not None:
                    origins.append((body, k))
    return out


def _poly_union(a_polys, b_polys, h=None):
    """Объединение A ∪ B: снаружи друг друга + общие грани в одну сторону (один раз)."""
    return _poly_boolean("union", a_polys, b_polys, h)


def _poly_intersection(a_polys, b_polys, h=None):
    """Пересечение A ∩ B: внутри друг друга + общие грани в одну сторону (один раз)."""
    return _poly_boolean("intersection", a_polys, b_polys, h)


def _poly_difference(a_polys, b_polys, h=None):
    """Разность A − B: A снаружи B + куски B внутри A развёрнутые + грани A, к которым B
    прижат с обратной стороны."""
    return _poly_boolean("difference", a_polys, b_polys, h)


def _point_on_segment(v, a, b):
    """Лежит ли точка v ТОЧНО на отрезке a→b (Fraction), СТРОГО между концами (не в них)?
    Возвращает параметр t∈(0,1) если да, иначе None. Всё точно: коллинеарность cross==0,
    проекция строго внутри. Эпсилон НЕ нужен (Fraction)."""
    ax, ay, az = a; bx, by, bz = b; vx, vy, vz = v
    abx, aby, abz = bx - ax, by - ay, bz - az
    avx, avy, avz = vx - ax, vy - ay, vz - az
    # коллинеарность: cross(ab, av) == 0
    cx = aby * avz - abz * avy
    cy = abz * avx - abx * avz
    cz = abx * avy - aby * avx
    if cx != 0 or cy != 0 or cz != 0:
        return None
    # проекция строго внутри: 0 < av·ab < ab·ab
    dot = avx * abx + avy * aby + avz * abz
    ab2 = abx * abx + aby * aby + abz * abz
    if ab2 == 0:
        return None
    if dot <= 0 or dot >= ab2:
        return None
    return dot / ab2


def _weld_tjunctions(polys, h=None):
    """
    Сшить T-junctions (C-2.1): вершина, лежащая ПОСЕРЕДИНЕ ребра другой грани, вставляется
    в это ребро (A→B становится A→V→B). Устраняет открытые рёбра на вогнутых результатах
    булеана (каналы/вырезы/карманы), где дробление разрезало соседние грани по-разному.

    Точно (Fraction): «вершина на ребре» = коллинеарность + проекция строго внутри, эпсилон
    не нужен. Возвращает новый список полигонов с вставленными точками.
    """
    hh = _builder_h(h)
    hh.stress()
    corners = sum(map(len, polys))
    hh.stress_amount(corners / 32.0)
    with hh.scope():
        hh.charge(corners * 96)
        vertices = {v for poly in polys for v in poly}
        hh.bits_cost(len(vertices) * len(polys), 24)
        hh.stress_amount(len(vertices) * max(1, len(vertices).bit_length()) / 16.0)
        axes = [(itemgetter(i), sorted(vertices, key=itemgetter(i))) for i in range(3)]
        out = []
        for poly in polys:
            n = len(poly)
            newpoly = []
            for i in range(n):
                a = poly[i]
                b = poly[(i + 1) % n]
                newpoly.append(a)
                # найти вершины, лежащие строго на ребре a→b, вставить по возрастанию t
                on_edge = []
                bounds = [sorted((a[k], b[k])) for k in range(3)]
                # Choose the narrowest projected interval by vertex count. All
                # comparisons stay in the same exact coordinates as the weld.
                ranges = []
                hh.stress()
                hh.stress_amount(6 * len(vertices).bit_length() / 64.0)
                for axis, (key, ordered) in enumerate(axes):
                    lo, hi = bounds[axis]
                    first = bisect_left(ordered, lo, key=key)
                    last = bisect_right(ordered, hi, key=key)
                    ranges.append((last - first, axis, first))
                count, axis, first = min(ranges)
                ordered = axes[axis][1]
                hh.stress_amount(count / 64.0)
                for index in range(first, first + count):
                    v = ordered[index]
                    if v == a or v == b or any(x < lo or x > hi for x, (lo, hi) in zip(v, bounds)):
                        continue
                    t = _point_on_segment(v, a, b)
                    if t is not None:
                        on_edge.append((t, v))
                on_edge.sort(key=lambda p: p[0])
                for _t, v in on_edge:
                    newpoly.append(v)
            out.append(newpoly)
        return out


def _plane_key(poly):
    """
    Канонический ключ ОПОРНОЙ ПЛОСКОСТИ полигона (C-2.2.0). Копланарные одинаково-
    направленные грани → ОДИНАКОВЫЙ ключ (для группировки в co-planar merge). Точно на
    Fraction: нормаль (cross рёбер) → к целым (×НОК знаменателей) → /gcd → знак сохранён
    (направление нормали важно: грани с противоположной нормалью НЕ сливаются).
    Возвращает кортеж целых (a,b,c,d) или None (вырожденный полигон).
    """
    # нормаль через первое невырожденное ребро-веер (Fraction, точно)
    n = len(poly)
    if n < 3:
        return None
    x0, y0, z0 = poly[0]
    a = b = c = None
    for i in range(1, n - 1):
        x1, y1, z1 = poly[i]
        x2, y2, z2 = poly[i + 1]
        ux, uy, uz = x1 - x0, y1 - y0, z1 - z0
        vx, vy, vz = x2 - x0, y2 - y0, z2 - z0
        na = uy * vz - uz * vy
        nb = uz * vx - ux * vz
        nc = ux * vy - uy * vx
        if na != 0 or nb != 0 or nc != 0:
            a, b, c = na, nb, nc
            break
    if a is None:
        return None                                  # полностью вырожденный
    d = -(a * x0 + b * y0 + c * z0)
    # к целым: умножить на НОК знаменателей
    L = 1
    for fr in (a, b, c, d):
        L = L * fr.denominator // math.gcd(L, fr.denominator)
    ia = int(a * L); ib = int(b * L); ic = int(c * L); idd = int(d * L)
    g = math.gcd(math.gcd(math.gcd(abs(ia), abs(ib)), abs(ic)), abs(idd))
    if g == 0:
        g = 1
    return (ia // g, ib // g, ic // g, idd // g)      # знак сохранён (направление нормали)


def _cluster_coplanar(polys, h=None):
    """
    Сгруппировать полигоны по опорной плоскости (C-2.2.0). Возвращает dict:
    plane_key → список индексов полигонов в этой плоскости (одинаково направленных).
    Вырожденные (без плоскости) — под ключом None, чистятся отдельно.
    """
    hh = _builder_h(h)
    hh.stress()
    groups = {}
    for i, poly in enumerate(polys):
        key = _plane_key(poly)
        groups.setdefault(key, []).append(i)
    return groups


def _boundary_edges(polys, indices):
    """
    Граничные рёбра кластера копланарных полигонов (C-2.2.1). Направленное ребро (u→v)
    граничное, если обратное (v→u) НЕ встречается в кластере (внутренние рёбра между двумя
    гранями кластера взаимно-обратны и отбрасываются). Возвращает список рёбер (u,v) —
    вершины как Fraction-тройки.
    """
    directed = set()
    for i in indices:
        poly = polys[i]
        n = len(poly)
        for k in range(n):
            a = poly[k]; b = poly[(k + 1) % n]
            directed.add((a, b))
    boundary = []
    for (a, b) in directed:
        if (b, a) not in directed:
            boundary.append((a, b))
    return boundary


def _trace_loops(boundary):
    """
    Протрассировать граничные рёбра в замкнутые циклы (C-2.2.1). Строит карту исходящих
    рёбер по вершине, идёт по циклам. В вершинах с НЕСКОЛЬКИМИ исходящими — SelectEdge
    (максимальный поворот CCW, для non-manifold касаний дырки и контура). Возвращает список
    циклов (каждый — список вершин-Fraction).
    """
    if not boundary:
        return []
    # карта: вершина → список конечных вершин исходящих граничных рёбер
    out = {}
    for (a, b) in boundary:
        out.setdefault(a, []).append(b)
    loops = []
    used = set()                                     # использованные направленные рёбра
    for (sa, sb) in boundary:
        if (sa, sb) in used:
            continue
        loop = [sa]
        cur_from = sa; cur_to = sb
        guard = 0
        limit = len(boundary) + 5
        while True:
            guard += 1
            if guard > limit:
                break                                # защита от зацикливания (аномалия)
            used.add((cur_from, cur_to))
            loop.append(cur_to)
            if cur_to == sa:
                loop.pop()                           # цикл замкнулся (последняя = старт)
                break
            nxts = [w for w in out.get(cur_to, []) if (cur_to, w) not in used]
            if not nxts:
                break                                # оборванный путь (не должно на валидном)
            if len(nxts) == 1:
                nxt = nxts[0]
            else:
                nxt = _select_edge(cur_from, cur_to, nxts)
            cur_from, cur_to = cur_to, nxt
        if len(loop) >= 3:
            loops.append(loop)
    return loops


def _select_edge(prev, cur, candidates):
    """
    Из вершины cur (пришли из prev) выбрать следующее ребро с МАКСИМАЛЬНЫМ поворотом CCW
    (Polylidar SelectEdge — для вершин, где сходятся несколько граничных рёбер). Работает
    в 3D-проекции: берём угол в плоскости через знак/величину cross и dot. Приближённо
    (float-угол достаточно — это тай-брейк порядка обхода, не геометрия результата).
    """
    import math as _m
    ix = float(cur[0] - prev[0]); iy = float(cur[1] - prev[1]); iz = float(cur[2] - prev[2])
    best = None; best_ang = None
    for w in candidates:
        ox = float(w[0] - cur[0]); oy = float(w[1] - cur[1]); oz = float(w[2] - cur[2])
        # угол поворота между входящим и исходящим (atan2 по величине cross и dot)
        cx = iy * oz - iz * oy; cy = iz * ox - ix * oz; cz = ix * oy - iy * ox
        cross_mag = _m.sqrt(cx * cx + cy * cy + cz * cz)
        dot = ix * ox + iy * oy + iz * oz
        ang = _m.atan2(cross_mag, dot)
        if best_ang is None or ang > best_ang:
            best_ang = ang; best = w
    return best


def _project_2d(loop, plane_key):
    """
    Спроецировать 3D-цикл в 2D, отбросив ДОМИНАНТНУЮ ось нормали (наибольшая по модулю
    компонента) — точная проекция без вырождения (C-2.2.2). Возвращает список (u,v) Fraction.
    """
    a, b, c, _d = plane_key
    aa, ab, ac = abs(a), abs(b), abs(c)
    if aa >= ab and aa >= ac:
        drop = 0                                     # X доминирует → (y,z)
    elif ab >= ac:
        drop = 1                                     # Y → (x,z)
    else:
        drop = 2                                     # Z → (x,y)
    out = []
    for (x, y, z) in loop:
        if drop == 0:
            out.append((y, z))
        elif drop == 1:
            out.append((x, z))
        else:
            out.append((x, y))
    return out


def _signed_area2(loop2d):
    """Удвоенная знаковая площадь (шнурок, Fraction, точно). Знак = ориентация:
    >0 CCW, <0 CW. Множитель ½ опущен (важен знак и относит. величина)."""
    s = _Fraction(0)
    n = len(loop2d)
    for i in range(n):
        x0, y0 = loop2d[i]
        x1, y1 = loop2d[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return s


def _point_in_poly2d(pt, loop2d):
    """Точка строго внутри простого 2D-полигона (ray-cast, Fraction, точно). Точка на границе
    считается снаружи (для вложенности циклов, которые не пересекаются)."""
    px, py = pt
    inside = False
    n = len(loop2d)
    for i in range(n):
        x0, y0 = loop2d[i]
        x1, y1 = loop2d[(i + 1) % n]
        # ребро пересекает горизонтальный луч вправо от pt?
        if (y0 > py) != (y1 > py):
            # x-координата пересечения на высоте py: x0 + (py−y0)/(y1−y0)·(x1−x0)
            xint = x0 + (py - y0) * (x1 - x0) / (y1 - y0)
            if xint > px:
                inside = not inside
    return inside


def _classify_loops(loops, plane_key):
    """
    Классифицировать циклы кластера на внешние контуры и дырки по ВЛОЖЕННОСТИ (C-2.2.2).
    Проекция в 2D, глубина вложенности через point-in-polygon: чётная → внешний контур,
    нечётная → дырка. Каждая дырка → к НЕПОСРЕДСТВЕННО охватывающему (наименьшему по площади)
    контуру. Возвращает список (outer_loop3d, [hole_loop3d, ...]).
    """
    if not loops:
        return []
    proj = [_project_2d(lp, plane_key) for lp in loops]
    areas = [abs(_signed_area2(p)) for p in proj]
    n = len(loops)
    # глубина вложенности: сколько ДРУГИХ циклов содержат данный (по представителю-вершине)
    depth = [0] * n
    container = [-1] * n          # индекс непосредственного контейнера (наименьшего охватывающего)
    for i in range(n):
        rep = proj[i][0]          # представитель цикла i
        best_area = None
        for j in range(n):
            if i == j:
                continue
            if _point_in_poly2d(rep, proj[j]):
                depth[i] += 1
                if best_area is None or areas[j] < best_area:
                    best_area = areas[j]; container[i] = j
    # чётная глубина → внешний контур, нечётная → дырка (принадлежит container)
    outers = {}                   # индекс внешнего → список индексов дырок
    for i in range(n):
        if depth[i] % 2 == 0:
            outers.setdefault(i, [])
    for i in range(n):
        if depth[i] % 2 == 1:
            c = container[i]
            if c in outers:
                outers[c].append(i)
            else:
                outers.setdefault(c, []).append(i)
    result = []
    for oi, holes in outers.items():
        result.append((loops[oi], [loops[hi] for hi in holes]))
    return result


def _remove_collinear(loop, keep=None):
    """
    Убрать коллинеарные вершины контура (C-2.2.3): вершина V удаляется, если предыдущая, V,
    следующая ТОЧНО коллинеарны (cross==0, Fraction). keep — множество вершин, которые НЕЛЬЗЯ
    удалять (T-junction: вершина нужна соседней грани — иначе щель, условие Bruno Lévy).
    Возвращает почищенный контур.
    """
    if keep is None:
        keep = set()
    n = len(loop)
    if n <= 3:
        return list(loop)
    # повторяем проходы, пока есть что удалять (удаление может открыть новые коллинеарности)
    cur = list(loop)
    changed = True
    while changed and len(cur) > 3:
        changed = False
        out = []
        m = len(cur)
        for i in range(m):
            p = cur[(i - 1) % m]; v = cur[i]; w = cur[(i + 1) % m]
            if v in keep:
                out.append(v); continue
            # коллинеарность p—v—w: cross(v−p, w−p) == 0
            ax, ay, az = v[0] - p[0], v[1] - p[1], v[2] - p[2]
            bx, by, bz = w[0] - p[0], w[1] - p[1], w[2] - p[2]
            cx = ay * bz - az * by; cy = az * bx - ax * bz; cz = ax * by - ay * bx
            if cx == 0 and cy == 0 and cz == 0:
                changed = True                       # V лишняя — пропускаем
            else:
                out.append(v)
        cur = out
    return cur


def _merge_cluster_faces(polys, h=None, origins=None, protected=()):
    """Cancel paired halfedges within one source patch, retaining every inner cycle.

    A pair of patches is replaced only if its remaining boundary is one simple loop.
    In particular the last two patches surrounding an opening cannot become one.
    """
    h = _builder_h(h)
    h.stress()
    n = sum(map(len, polys))
    h.charge(n*432)
    h.stress_amount(n/8)
    labels = origins if origins is not None else [_plane_key(p) for p in polys]
    if len(labels) != len(polys):
        raise MalformedError("Boolean: fragment count changed before patch assembly")
    # Use small integer ids for boundary operations on exact vertices.
    points = {}
    def index(point):
        return points.setdefault(point, len(points))
    loops = [[index(p) for p in poly] for poly in polys]
    vertices = list(points)
    adjacent = {}
    pairs = []
    for i, loop in enumerate(loops):
        for j, v in enumerate(loop):
            u = loop[j-1]
            twin = adjacent.get((v, u))
            if twin is not None and labels[i] == labels[twin]:
                pairs.append((twin, i))
            adjacent[u, v] = i
    roots = list(range(len(loops)))

    def find(i):
        while roots[i] != i:
            roots[i] = roots[roots[i]]
            i = roots[i]
        return i

    for a, b in pairs:
        i, j = find(a), find(b)
        if i == j:
            continue
        h.stress()
        size = len(loops[i]) + len(loops[j])
        h.stress_amount(size/16)
        with h.scope():
            h.charge(size*384)
            edges = {}
            for loop in (loops[i], loops[j]):
                for k, v in enumerate(loop):
                    u = loop[k-1]
                    if (v,u) in edges:
                        del edges[v,u]
                    elif (u,v) in edges:
                        raise UnsupportedError("Boolean: overlapping fragments on source %s" % (labels[i],))
                    else:
                        edges[u,v] = True
            path = simple_boundary(edges)
        if path:
            loops[i] = path
            loops[j] = []
            roots[j] = i
    # Remove subdivision points only when *every* incident patch agrees.
    compact, kept, parents = [], set(protected), []
    for i, loop in enumerate(loops):
        if loop:
            poly = [vertices[v] for v in loop]
            compact.append(poly)
            kept.update(_remove_collinear(poly))
            parents.append(labels[i])
    if origins is not None:
        origins[:] = parents
    return [[v for v in poly if v in kept] for poly in compact]


def _require_links(h, polys):
    """Check each oriented segment while intersections still have rational coordinates."""
    n = sum(map(len, polys))
    h.stress()
    h.stress_amount(n/4)
    with h.scope():
        h.charge(n*200)
        edges = {}
        for face, loop in enumerate(polys):
            for i, b in enumerate(loop):
                a = loop[i-1]
                if a == b or (a,b) in edges:
                    raise UnsupportedError("Boolean exact assembly: repeated edge on patch %d" % face,
                                           code="INVALID_SOLID")
                edges[a,b] = face
        for (a,b),face in edges.items():
            if (b,a) not in edges:
                raise UnsupportedError("Boolean exact assembly: unpaired edge on patch %d" % face,
                                       code="INVALID_SOLID")


def _rpolys_to_polymesh(polys, h=None, weld=True, *, origins=None, protected=()):
    """Keep the exact decomposition. No bridges between independent boundary cycles."""
    hh = _builder_h(h)
    hh.stress()
    if weld:
        polys = _weld_tjunctions(polys, hh)
        polys = _merge_cluster_faces(polys, hh, origins, protected)
    if origins is not None:
        _require_links(hh, polys)
    count = sum(map(len, polys))
    hh.charge(count*408)
    hh.stress_amount(count/8)
    stored = {}
    vidx = {}                       # Fraction-ключ (x,y,z) → индекс вершины
    positions = _array.array("f")
    faces = []
    for poly in polys:
        idxs = []
        for (x, y, z) in poly:
            key = (x, y, z)
            vi = vidx.get(key)
            if vi is None:
                vi = len(positions) // 3
                vidx[key] = vi
                point = _array.array("f", key)
                if stored.setdefault(tuple(point), vi) != vi:
                    raise UnsupportedError("Boolean float32 conversion: distinct intersections coincide at "
                                           "%s on fragment %d" % (tuple(point), len(faces)),
                                           code="BOOLEAN_PRECISION",
                                           hint="use local coordinates nearer the origin or increase feature separation")
                positions.extend(point)
            idxs.append(vi)
        if len(idxs) < 3 or len(set(idxs)) != len(idxs):
            raise UnsupportedError("Boolean fragment %d has a repeated vertex or a collapsed boundary" % len(faces))
        faces.append(idxs)
    hh.bits_cost(len(faces), 20)
    if not faces:
        # пустой результат булеана (например A − A = пусто) — ВАЛИДЕН, не ошибка.
        # Пустой PolyMesh (нет граней/вершин), а не MalformedError.
        return PolyMesh.empty()
    sm = [0] * len(faces)           # булеан-грани гранёные (острые рёбра)
    mt = [0] * len(faces)
    return _rebuild_poly_compact(hh, positions, faces, sm, mt)
