# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""cad.sketch2d — 2D-сущности эскиза и хелперы (ТЗ v2.1 §3.4).

Сущности живут в координатах плоскости эскиза (u, v). Эллипсов и сплайнов НЕТ: выдавленный
эллипс — эллиптический цилиндр, которого нет в ядре и который не режется булеаном.
Ограничений, снаппинга, trim/extend — никогда.
"""
import math

from ..core.limits import _builder_h
from ..core.errors import MalformedError, UnsupportedError

TOL_SKETCH = 1e-4          # допуск склейки концов; параметр эскиза, НЕ kernel tol


class Seg2:
    """Отрезок. `construction=True` — вспомогательная линия: в контуры не входит,
    может служить осью вращения для Revolve."""
    persist = ("a", "b", "construction")  # m3d: аргументы конструктора (АРХ_IO §2)

    __slots__ = ("a", "b", "construction")

    def __init__(self, a, b, construction=False):
        self.a = (float(a[0]), float(a[1]))
        self.b = (float(b[0]), float(b[1]))
        self.construction = bool(construction)

    def ends(self):
        return self.a, self.b

    def point(self, t):
        return (self.a[0] + (self.b[0] - self.a[0]) * t,
                self.a[1] + (self.b[1] - self.a[1]) * t)

    def length(self):
        return math.hypot(self.b[0] - self.a[0], self.b[1] - self.a[1])

    def __repr__(self):
        return "Seg2((%.4g,%.4g)->(%.4g,%.4g)%s)" % (
            self.a[0], self.a[1], self.b[0], self.b[1],
            ", constr" if self.construction else "")


class Arc2:
    """Дуга окружности: центр, радиус, начальный/конечный угол (радианы, против часовой).
    Конструкторы: `from_center` и `three_points`."""
    persist = ("c", "r", "a0", "a1", "construction")  # m3d: аргументы конструктора (АРХ_IO §2)

    __slots__ = ("c", "r", "a0", "a1", "construction")

    def __init__(self, c, r, a0, a1, construction=False):
        self.c = (float(c[0]), float(c[1]))
        self.r = float(r)
        if self.r <= 0:
            raise UnsupportedError("arc: the radius must be positive",
                                   code="SKETCH_BAD_ENTITY", hint="r > 0")
        self.a0 = float(a0)
        self.a1 = float(a1)
        self.construction = bool(construction)

    def point(self, t):
        a = self.a1 if t == 1 else self.a0 + (self.a1 - self.a0) * t
        # A specified quarter turn is exact in the sketch convention.
        # Never round a neighbouring angle to the same endpoint.
        if t in (0, 1) and math.isfinite(a) and not math.remainder(a, math.pi/2):
            k = int(round(math.remainder(a, math.tau)/(math.pi/2)))
            x, y = ((1,0), (0,1), (-1,0), (0,-1))[k % 4]
        else:
            x, y = math.cos(a), math.sin(a)
        return self.c[0] + self.r*x, self.c[1] + self.r*y

    def ends(self):
        return self.point(0.0), self.point(1.0)

    def sweep(self):
        return self.a1 - self.a0

    def __repr__(self):
        return "Arc2(c=(%.4g,%.4g), r=%.4g, %.1f°→%.1f°)" % (
            self.c[0], self.c[1], self.r, math.degrees(self.a0), math.degrees(self.a1))

    @staticmethod
    def from_center(c, r, a0_deg, a1_deg, construction=False):
        return Arc2(c, r, math.radians(a0_deg), math.radians(a1_deg), construction)

    @staticmethod
    def three_points(p1, p2, p3, construction=False):
        """Дуга через три точки: p1 — начало, p2 — промежуточная, p3 — конец."""
        (x1, y1), (x2, y2), (x3, y3) = p1, p2, p3
        d = 2.0 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
        if abs(d) < 1e-12:
            raise UnsupportedError("three arc points are collinear",
                                   code="SKETCH_BAD_ENTITY",
                                   hint="use Seg2 for a line")
        ux = ((x1 * x1 + y1 * y1) * (y2 - y3) + (x2 * x2 + y2 * y2) * (y3 - y1)
              + (x3 * x3 + y3 * y3) * (y1 - y2)) / d
        uy = ((x1 * x1 + y1 * y1) * (x3 - x2) + (x2 * x2 + y2 * y2) * (x1 - x3)
              + (x3 * x3 + y3 * y3) * (x2 - x1)) / d
        r = math.hypot(x1 - ux, y1 - uy)
        a1 = math.atan2(y1 - uy, x1 - ux)
        a2 = math.atan2(y2 - uy, x2 - ux)
        a3 = math.atan2(y3 - uy, x3 - ux)
        # направление обхода — по тому, лежит ли средняя точка на дуге a1→a3
        def _norm2pi(a):
            while a < 0:
                a += 2 * math.pi
            while a >= 2 * math.pi:
                a -= 2 * math.pi
            return a
        d13 = _norm2pi(a3 - a1)
        d12 = _norm2pi(a2 - a1)
        if d12 <= d13:
            return Arc2((ux, uy), r, a1, a1 + d13, construction)
        return Arc2((ux, uy), r, a1, a1 - _norm2pi(a1 - a3), construction)


class Circle2:
    """Полная окружность. При построении грани даёт ОДНО ЗАМКНУТОЕ ребро
    (`v_start is v_end`), а не «дугу 360°» — §3.5."""
    persist = ("c", "r", "construction")  # m3d: аргументы конструктора (АРХ_IO §2)

    __slots__ = ("c", "r", "construction")

    def __init__(self, c, r, construction=False):
        self.c = (float(c[0]), float(c[1]))
        self.r = float(r)
        if self.r <= 0:
            raise UnsupportedError("circle: the radius must be positive",
                                   code="SKETCH_BAD_ENTITY", hint="r > 0")
        self.construction = bool(construction)

    def point(self, t):
        a = 2.0 * math.pi * t
        return (self.c[0] + self.r * math.cos(a), self.c[1] + self.r * math.sin(a))

    def ends(self):
        p = self.point(0.0)
        return p, p

    def is_closed(self):
        return True

    def __repr__(self):
        return "Circle2(c=(%.4g,%.4g), r=%.4g)" % (self.c[0], self.c[1], self.r)


_ALLOWED = (Seg2, Arc2, Circle2)


class Sketch:
    """Эскиз: плоскость + список 2D-сущностей (§3.4).

    Контуры строятся из текущих сущностей при каждом применении построения.
    """

    __slots__ = ("name", "plane", "entities", "tol_sketch")

    def __init__(self, name, plane, entities=None, tol_sketch=TOL_SKETCH):
        self.name = name
        self.plane = plane
        self.entities = []
        self.tol_sketch = float(tol_sketch)
        for e in (entities or ()):
            self.add(e)

    def add(self, e):
        if not isinstance(e, _ALLOWED):
            raise UnsupportedError(
                "sketch: entity %s is not supported" % type(e).__name__,
                code="SKETCH_UNSUPPORTED_ENTITY",
                hint="allowed: Seg2, Arc2, Circle2; there are no ellipses or splines — use slot() for slots, the Poly "
                     "floor for ellipses/splines")
        self.entities.append(e)
        return self

    def extend(self, items):
        for e in items:
            self.add(e)
        return self

    def real_entities(self):
        """Сущности, участвующие в контурах (без construction)."""
        return [e for e in self.entities if not getattr(e, "construction", False)]

    def construction_lines(self):
        return [e for e in self.entities if getattr(e, "construction", False)]

    def __repr__(self):
        return "Sketch(%s, %d entities on %s)" % (
            self.name, len(self.entities), getattr(self.plane, "name", "?"))


# ── хелперы v1: генерируют те же Seg2/Arc2/Circle2 (§3.4) ────────────────────

def rect(cx, cy, w, h):
    """Прямоугольник по центру и габаритам."""
    x0, x1 = cx - w / 2.0, cx + w / 2.0
    y0, y1 = cy - h / 2.0, cy + h / 2.0
    return [Seg2((x0, y0), (x1, y0)), Seg2((x1, y0), (x1, y1)),
            Seg2((x1, y1), (x0, y1)), Seg2((x0, y1), (x0, y0))]


def rect_corners(p0, p1):
    """Прямоугольник по двум противоположным углам."""
    (x0, y0), (x1, y1) = p0, p1
    return rect((x0 + x1) / 2.0, (y0 + y1) / 2.0, abs(x1 - x0), abs(y1 - y0))


def _fear_count(h, n, per_item=1, what="entities"):
    """Испугаться генератора ДО материализации (канон §5, §7 — страх уже при подготовке).

    `n` — число от ВЫЗЫВАЮЩЕГО: одно число разворачивается в n (или n × len(entities)) объектов.
    Прежде `int(n)` сразу шёл в `range()`: гигантский int — без гейта по битам (§14), список —
    без кортизола. Правильный гормон — КОРТИЗОЛ: материализация дёшева по работе, но огромна
    по памяти; квадратичная работа над контуром оплачивается ниже, в `build_contours`.
    КАЛИБРОВКА (§10): многоугольник типично 3..64, тяжело-честно ~5000 (тонкая аппроксимация
    окружности), точка ~5·10⁴ = ~13 МБ — проходит; 10⁸ = ~25 ГБ — гаснет ДО построения.
    Возвращает n как int.
    """
    h.stress()                                         # §1 пол + §2 упорство
    if isinstance(n, bool):
        raise MalformedError("number %s — an integer, not bool" % what)
    if isinstance(n, int):
        h.bits_cost(n, 30)                             # §14 общий гейт ядра (экспонента) — ДО арифметики
    else:
        try:
            fn = float(n)
        except (TypeError, ValueError):
            raise MalformedError("number %s is not a number: %r" % (what, type(n).__name__))
        if fn != fn or fn in (float("inf"), float("-inf")):
            raise MalformedError("number %s must be finite" % what)
        h.stress_amount(abs(fn) / 8.0)                 # абсурдный float выгорит тут, до int()
        n = int(fn)
    total = n * max(1, per_item)
    h.stress_amount(total / 8.0)                       # §3 величина: создание объектов
    h.charge(total * 256)                              # §16 Seg2/Arc2 ~256 байт, вверх
    return n


def polygon(cx, cy, n, r, start_deg=0.0, h=None):
    """Правильный n-угольник, вписанный в окружность радиуса r."""
    n = _fear_count(_builder_h(h), n, 1, "polygon sides")
    if n < 3:
        raise UnsupportedError("polygon: needs ≥3 sides",
                               code="SKETCH_BAD_ENTITY", hint="n >= 3")
    a0 = math.radians(start_deg)
    pts = [(cx + r * math.cos(a0 + 2 * math.pi * i / n),
            cy + r * math.sin(a0 + 2 * math.pi * i / n)) for i in range(n)]
    return [Seg2(pts[i], pts[(i + 1) % n]) for i in range(n)]


def slot(x1, y1, x2, y2, w):
    """Паз-«стадион»: два отрезка + два полукруга. Ширина w — полный поперечник."""
    r = w / 2.0
    dx, dy = x2 - x1, y2 - y1
    L = math.hypot(dx, dy)
    if L < 1e-12:
        return [Circle2((x1, y1), r)]
    ux, uy = dx / L, dy / L
    nx, ny = -uy, ux                      # нормаль слева
    a = math.atan2(uy, ux)
    p1l = (x1 + nx * r, y1 + ny * r)
    p2l = (x2 + nx * r, y2 + ny * r)
    p1r = (x1 - nx * r, y1 - ny * r)
    p2r = (x2 - nx * r, y2 - ny * r)
    return [Seg2(p1l, p2l),
            Arc2((x2, y2), r, a + math.pi / 2, a - math.pi / 2),
            Seg2(p2r, p1r),
            Arc2((x1, y1), r, a - math.pi / 2, a - 3 * math.pi / 2)]


def linear_array(entities, dx, dy, n, h=None):
    """Линейный массив сущностей."""
    n = _fear_count(_builder_h(h), n, len(entities), "linear pattern copies")
    out = []
    for i in range(n):
        out.extend(translate(entities, dx * i, dy * i))
    return out


def polar_array(entities, cx, cy, n, angle_deg=360.0, h=None):
    """Круговой массив: n копий, распределённых по углу."""
    n = _fear_count(_builder_h(h), n, len(entities), "circular pattern copies")
    out = []
    full = abs(angle_deg - 360.0) < 1e-9
    step = math.radians(angle_deg) / (n if full else max(n - 1, 1))
    for i in range(n):
        out.extend(rotate(entities, cx, cy, math.degrees(step * i)))
    return out


def translate(entities, dx, dy):
    out = []
    for e in entities:
        if isinstance(e, Seg2):
            out.append(Seg2((e.a[0] + dx, e.a[1] + dy), (e.b[0] + dx, e.b[1] + dy),
                            e.construction))
        elif isinstance(e, Arc2):
            out.append(Arc2((e.c[0] + dx, e.c[1] + dy), e.r, e.a0, e.a1, e.construction))
        elif isinstance(e, Circle2):
            out.append(Circle2((e.c[0] + dx, e.c[1] + dy), e.r, e.construction))
    return out


def rotate(entities, cx, cy, deg):
    a = math.radians(deg)
    ca, sa = math.cos(a), math.sin(a)

    def rp(p):
        x, y = p[0] - cx, p[1] - cy
        return (cx + x * ca - y * sa, cy + x * sa + y * ca)

    out = []
    for e in entities:
        if isinstance(e, Seg2):
            out.append(Seg2(rp(e.a), rp(e.b), e.construction))
        elif isinstance(e, Arc2):
            out.append(Arc2(rp(e.c), e.r, e.a0 + a, e.a1 + a, e.construction))
        elif isinstance(e, Circle2):
            out.append(Circle2(rp(e.c), e.r, e.construction))
    return out


def mirror(entities, axis="x", at=0.0):
    """Зеркало относительно оси 'x' (y=at) или 'y' (x=at). Обход дуг разворачивается."""
    out = []
    for e in entities:
        if axis == "x":
            mp = lambda p: (p[0], 2 * at - p[1])
        elif axis == "y":
            mp = lambda p: (2 * at - p[0], p[1])
        else:
            raise UnsupportedError('mirror: the axis must be "x" or "y"',
                                   code="SKETCH_BAD_ENTITY", hint="axis=\"x\" | \"y\"")
        if isinstance(e, Seg2):
            out.append(Seg2(mp(e.a), mp(e.b), e.construction))
        elif isinstance(e, Arc2):
            # отражение меняет знак углов относительно оси и разворачивает обход
            if axis == "x":
                a0, a1 = -e.a1, -e.a0
            else:
                a0, a1 = math.pi - e.a1, math.pi - e.a0
            out.append(Arc2(mp(e.c), e.r, a0, a1, e.construction))
        elif isinstance(e, Circle2):
            out.append(Circle2(mp(e.c), e.r, e.construction))
    return out
