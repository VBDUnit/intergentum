# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""cad.contours — сборка контуров эскиза (ТЗ v2.1 §3.5).

Что делает:
- цепочки по совпадению концов с `tol_sketch`;
- незамкнутая цепочка → отказ с КООРДИНАТАМИ обоих концов зазора (не «что-то не так»);
- самопересечения и пересечения контуров между собой → отказ с точкой;
- вложенность: внешний контур + дырки внутри него (точка-в-полигоне);
- ориентация нормализуется знаком площади — разворачивает ядро, не пользователь.
"""
import math

from ..core.limits import _builder_h
from ..core.errors import UnsupportedError
from .sketch2d import Seg2, Arc2, Circle2


class Contour:
    """Замкнутая цепочка сущностей эскиза.

    `entities` — в порядке обхода; `reversed_flags[i]` — идти ли i-ю сущность задом наперёд.
    `holes` — вложенные контуры (заполняется при сборке дерева).
    """

    __slots__ = ("entities", "reversed_flags", "holes", "is_hole")

    def __init__(self, entities, reversed_flags, is_hole=False):
        self.entities = list(entities)
        self.reversed_flags = list(reversed_flags)
        self.holes = []
        self.is_hole = is_hole

    def points(self, per_arc=24):
        """Полилиния обхода (для площади, точки-в-полигоне и пересечений)."""
        pts = []
        for e, rev in zip(self.entities, self.reversed_flags):
            n = 1 if isinstance(e, Seg2) else per_arc
            for i in range(n):
                t = i / float(n)
                pts.append(e.point(1.0 - t if rev else t))
        return pts

    def area(self):
        """Знаковая площадь: >0 — обход против часовой."""
        p = self.points()
        s = 0.0
        for i in range(len(p)):
            x1, y1 = p[i]
            x2, y2 = p[(i + 1) % len(p)]
            s += x1 * y2 - x2 * y1
        return s / 2.0

    def reverse(self):
        self.entities.reverse()
        self.reversed_flags = [not r for r in reversed(self.reversed_flags)]

    def contains_point(self, pt, per_arc=24):
        """Точка внутри контура (чётно-нечётный тест луча)."""
        p = self.points(per_arc)
        x, y = pt
        inside = False
        n = len(p)
        for i in range(n):
            x1, y1 = p[i]
            x2, y2 = p[(i + 1) % n]
            if (y1 > y) != (y2 > y):
                xx = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
                if xx > x:
                    inside = not inside
        return inside

    def is_closed_circle(self):
        return len(self.entities) == 1 and isinstance(self.entities[0], Circle2)

    def __repr__(self):
        return "Contour(%d entities, area=%.4g, holes=%d)" % (
            len(self.entities), self.area(), len(self.holes))


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


#: дуга режется на столько сегментов для проверки самопересечений (`_segments_of`)
_ARC_SEGS = 24


def _fear_contours(h, ents):
    """Испугаться сборки контуров ДО работы (канон §5).

    ОПАСНОСТЬ — число сегментов эскиза n: сборка ~n, проверка самопересечений ВСЕХ ПАР ~n²
    (`_check_self_intersections`), и нижележащая нормализация граней с большой петлёй.
    КАЛИБРОВКА (§10, после вынесения центроида I9 из цикла, CAD-вегетативка):
      типично          4..50 сегментов
      тяжело-честно    логотип / сложный профиль ~5000   — замер 39 с, проходит
      ×10 = точка      ~50 000 — при ~n² около часа работы
    Стоимость реально ~n², поэтому и страх n²; делитель 100 — честный логотип стоит ~0.5 %
    запаса, точка ~50 % (кусает), 10⁵ сегментов — смерть. Прямая = 1 сегмент, дуга = 24:
    умножать всё на 24 значило бы завысить n² в 576 раз и задушить честное (Случай C).
    """
    h.stress()                                         # §1 пол + §2 упорство
    n = 0
    for e in ents:
        n += _ARC_SEGS if type(e).__name__ in ("Arc2", "Circle2") else 1
    h.stress_amount(n)                                 # §3 сборка и сшивка — линейно
    h.stress_amount(n * n / 100.0)                     # §3 все пары самопересечений — n²
    h.charge(n * 512)                                  # §16 структуры контуров, вверх


def build_contours(sketch, h=None):
    """Эскиз → список ВНЕШНИХ контуров (у каждого заполнены `holes`).

    Кэшируется в самом эскизе: пересборка при каждом apply не нужна. `h` — существо процесса.
    """
    h = _builder_h(h)
    if sketch._contours is not None:
        h.stress()                                     # §1: даже попадание в кеш — запрос
        return sketch._contours
    tol = sketch.tol_sketch
    ents = sketch.real_entities()
    _fear_contours(h, ents)                            # §5: ДО сборки
    if not ents:
        raise UnsupportedError(
            'sketch "%s" is empty: no entity outside construction' % sketch.name,
            code="CONTOURS_EMPTY",
            hint="add Seg2/Arc2/Circle2 or clear the construction flag")

    contours = []
    used = [False] * len(ents)

    # полные окружности — сразу самостоятельные замкнутые контуры
    for i, e in enumerate(ents):
        if isinstance(e, Circle2):
            contours.append(Contour([e], [False]))
            used[i] = True

    # остальное — цепочки по совпадению концов
    for i, e in enumerate(ents):
        if used[i]:
            continue
        chain = [e]
        flags = [False]
        used[i] = True
        start = e.ends()[0]
        cur = e.ends()[1]
        while _dist(cur, start) > tol:
            nxt = None
            for j, c in enumerate(ents):
                if used[j]:
                    continue
                a, b = c.ends()
                if _dist(cur, a) <= tol:
                    nxt = (j, c, False, b)
                    break
                if _dist(cur, b) <= tol:
                    nxt = (j, c, True, a)
                    break
            if nxt is None:
                raise UnsupportedError(
                    'sketch "%s": the contour is not closed — gap between (%.6g, %.6g) and (%.6g, %.6g)'
                    % (sketch.name, cur[0], cur[1], start[0], start[1]),
                    code="SKETCH_OPEN",
                    hint="join the ends or increase tol_sketch (now %g)" % tol)
            j, c, rev, newend = nxt
            used[j] = True
            chain.append(c)
            flags.append(rev)
            cur = newend
        contours.append(Contour(chain, flags))

    _check_self_intersections(contours, sketch)
    return _build_tree(contours, sketch)


def _segments_of(contour, per_arc=24):
    p = contour.points(per_arc)
    return [(p[i], p[(i + 1) % len(p)]) for i in range(len(p))]


def _seg_cross(s1, s2):
    """Точка пересечения двух отрезков (строго внутри обоих) либо None."""
    (x1, y1), (x2, y2) = s1
    (x3, y3), (x4, y4) = s2
    d = (x2 - x1) * (y4 - y3) - (y2 - y1) * (x4 - x3)
    if abs(d) < 1e-15:
        return None
    t = ((x3 - x1) * (y4 - y3) - (y3 - y1) * (x4 - x3)) / d
    u = ((x3 - x1) * (y2 - y1) - (y3 - y1) * (x2 - x1)) / d
    eps = 1e-9
    if eps < t < 1 - eps and eps < u < 1 - eps:
        return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))
    return None


def _check_self_intersections(contours, sketch):
    """Самопересечения контура и пересечения контуров между собой → отказ с точкой."""
    for ci, c in enumerate(contours):
        segs = _segments_of(c)
        n = len(segs)
        for i in range(n):
            for j in range(i + 2, n):
                if i == 0 and j == n - 1:
                    continue                    # соседи по кольцу
                p = _seg_cross(segs[i], segs[j])
                if p is not None:
                    raise UnsupportedError(
                        'sketch "%s": the contour crosses itself at (%.6g, %.6g)'
                        % (sketch.name, p[0], p[1]),
                        code="SKETCH_SELF_INTERSECT",
                        hint="separate the entities; a self-intersecting profile cannot be extruded")
        for cj in range(ci + 1, len(contours)):
            other = _segments_of(contours[cj])
            for s1 in segs:
                for s2 in other:
                    p = _seg_cross(s1, s2)
                    if p is not None:
                        raise UnsupportedError(
                            'sketch "%s": contours intersect at (%.6g, %.6g)'
                            % (sketch.name, p[0], p[1]),
                            code="SKETCH_SELF_INTERSECT",
                            hint="contours must be either nested or separate")


def _build_tree(contours, sketch):
    """Вложенность + нормализация ориентации: внешний CCW, дырки CW (§3.5)."""
    # глубина вложенности каждого контура
    depth = []
    for i, c in enumerate(contours):
        pt = c.points()[0]
        d = 0
        for j, o in enumerate(contours):
            if i != j and o.contains_point(pt):
                d += 1
        depth.append(d)

    outers = []
    for i, c in enumerate(contours):
        if depth[i] % 2 == 0:
            c.is_hole = False
            if c.area() < 0:
                c.reverse()                     # внешний — против часовой
            outers.append((i, c))
        else:
            c.is_hole = True
            if c.area() > 0:
                c.reverse()                     # дырка — по часовой

    # привязать дырки к ближайшему объемлющему внешнему контуру
    for i, c in enumerate(contours):
        if not c.is_hole:
            continue
        pt = c.points()[0]
        host = None
        host_area = None
        for j, o in outers:
            if o.contains_point(pt):
                a = abs(o.area())
                if host_area is None or a < host_area:
                    host, host_area = o, a
        if host is not None:
            host.holes.append(c)

    result = [c for _, c in outers]
    sketch._contours = result
    return result
