# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.check — механическая проверка сцены без агента (АРХ_ДИАГНОСТИКА §11.3, ТЗ_MVP М2).

Библиотека сама находит общие дефекты модели и сообщает предупреждением (а агент видит все
предупреждения — АРХ_СЦЕНА_API §4): деталь группы висит в воздухе, детали вросли друг в друга,
меш вывернут, в меше дыры, узел вне кадра, узел подозрительно мелок. Замысел агента («ручка
касается стенки») — не здесь: это намерения (§5, после релиза).

Вход — «вид мира»: мировые треугольники каждого узла с геометрией из ТЕХ ЖЕ источников, что у
пакета рендера (`render_mesh` начинки после стека — модификаторы, CAD, MultiObject — и мировая
матрица узла). Один код правил и после действия (`Scene.track`), и перед кадром
(`Renderer.render`, раз на ревизию сцены). Правила — классы в реестре `CHECK_RULES`; настройки —
`Scene.check` (`CheckSettings`: вкл/выкл всего, на рендере, у правила, пороги, исключённые узлы),
хранятся в `.m3d`. Находка — ДАННЫЕ (`Finding`) + предупреждение-наследник `CheckWarning`.
"""
import math
import types as _types
import warnings as _warnings

from ..core.errors import MalformedError, Micro3DWarning
from .entity import is_geometry


class CheckWarning(Micro3DWarning):
    """Находка механической проверки сцены (база)."""


class FloatingPartWarning(CheckWarning):
    """Деталь группы не касается ни одной соседней детали."""


class InterpenetrationWarning(CheckWarning):
    """Детали вросли друг в друга глубже порога."""


class InsideOutWarning(CheckWarning):
    """Замкнутый меш вывернут (отрицательный объём)."""


class OpenMeshWarning(CheckWarning):
    """В меше, который должен быть замкнут, — дыры."""


class OffFrameWarning(CheckWarning):
    """Узел целиком вне кадра камеры."""


class TinyNodeWarning(CheckWarning):
    """Узел мельче порога доли сцены (похоже на опечатку масштаба)."""


class Finding:
    """Находка: код правила, узлы (имена), число (смысл — у правила), точка (мировая или None),
    важность (`warning` — предупреждение, `info` — строка отчёта), текст."""
    __slots__ = ("code", "nodes", "value", "point", "severity", "message")

    def __init__(self, code, nodes, value, message, severity="warning", point=None):
        self.code = code
        self.nodes = tuple(nodes)
        self.value = value
        self.message = message
        self.severity = severity
        self.point = point

    def __str__(self):
        mark = "" if self.severity == "warning" else " (к сведению)"
        return "%s%s %s: %s" % (self.code, mark, ", ".join("«%s»" % n for n in self.nodes), self.message)

    __repr__ = __str__


# ——— настройки ————————————————————————————————————————————————————————————————————

class RuleSettings:
    """Настройки правила: `enabled` и пороги правила (имена — у правила, чужое имя — отказ)."""

    def __init__(self, code, **params):
        object.__setattr__(self, "code", code)
        object.__setattr__(self, "enabled", True)
        object.__setattr__(self, "_params", dict(params))
        for k, v in params.items():
            object.__setattr__(self, k, v)

    def __setattr__(self, k, v):
        if k != "enabled" and k not in self._params:
            raise MalformedError("правило %s: нет настройки %r (есть: enabled, %s)" % (self.code, k, ", ".join(self._params)))
        if k != "enabled" and not (isinstance(v, (int, float)) and math.isfinite(v) and v >= 0):
            raise MalformedError("правило %s: %s — неотрицательное конечное число" % (self.code, k))
        object.__setattr__(self, k, bool(v) if k == "enabled" else float(v))

    def as_dict(self):
        d = {"enabled": self.enabled}
        d.update({k: getattr(self, k) for k in self._params})
        return d


class CheckSettings:
    """Настройки проверки сцены (`Scene.check`). По умолчанию ВСЁ ВКЛ (решение Дмитрия 2026-11-02)."""

    def __init__(self):
        self.enabled = True
        self.on_render = True
        self.tol_rel = 1e-3                    # касание: зазор ≤ tol_rel · габарит сцены
        self._rules = {code: RuleSettings(code, **cls.DEFAULTS) for code, cls in CHECK_RULES.items()}
        self._ignored = set()                  # (соль узла, код) — соль постоянна и в .m3d

    def rule(self, code):
        r = self._rules.get(code)
        if r is None:
            raise MalformedError("проверка: нет правила %r (есть: %s)" % (code, ", ".join(sorted(self._rules))))
        return r

    def ignore(self, node, code):
        """Не проверять узел этим правилом (напр. комната, намеренно вывернутая внутрь). FLOATING у
        ГРУППЫ — не проверять её детали друг относительно друга (так помечает свои группы импорт)."""
        self.rule(code)
        self._ignored.add((node.color_salt, code))

    def unignore(self, node, code):
        self._ignored.discard((node.color_salt, code))

    def ignored(self, node, code):
        return (node.color_salt, code) in self._ignored

    def as_dict(self):
        """Для `.m3d`."""
        return {"enabled": self.enabled, "on_render": self.on_render, "tol_rel": self.tol_rel,
                "rules": {c: r.as_dict() for c, r in sorted(self._rules.items())},
                "ignored": sorted([s, c] for s, c in self._ignored)}

    def load(self, d):
        """Из `.m3d` (неизвестное правило/настройка — отказ правилом)."""
        if not isinstance(d, dict):
            raise MalformedError("проверка: настройки — объект")
        self.enabled = bool(d.get("enabled", True))
        self.on_render = bool(d.get("on_render", True))
        self.tol_rel = float(d.get("tol_rel", 1e-3))
        for code, rd in (d.get("rules") or {}).items():
            r = self.rule(code)
            for k, v in rd.items():
                setattr(r, k, v)
        self._ignored = {(int(s), str(c)) for s, c in (d.get("ignored") or [])}
        return self


# ——— вид мира ——————————————————————————————————————————————————————————————————————

def _expected_closed(payload):
    """Ждём ли замкнутую поверхность: генератор объявил `closed`; CAD-тело — да; стек — по базе;
    сырой меш — неизвестно (None: «почти замкнут» решает правило)."""
    if hasattr(payload, "stack") and hasattr(payload, "base"):
        if type(payload).__name__ == "CADBody":
            return True
        return _expected_closed(payload.base)
    return getattr(type(payload), "closed", None)


class _Part:
    """Узел в мире: треугольники (тройки точек), габарит, рёбра по позициям."""
    __slots__ = ("node", "name", "tris", "box", "diag", "closed", "boundary", "edges", "volume", "_grid", "closed_ok")

    def __init__(self, node, tris, closed):
        self.node = node
        self.name = node.name
        self.tris = tris
        xs = [p[0] for t in tris for p in t]; ys = [p[1] for t in tris for p in t]; zs = [p[2] for t in tris for p in t]
        self.box = (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))
        self.diag = math.sqrt(sum((self.box[i + 3] - self.box[i]) ** 2 for i in range(3)))
        self.closed = closed
        q = 1e7 / (self.diag or 1.0)
        cnt = {}
        vol = 0.0
        for a, b, c in tris:
            ka = (round(a[0] * q), round(a[1] * q), round(a[2] * q))
            kb = (round(b[0] * q), round(b[1] * q), round(b[2] * q))
            kc = (round(c[0] * q), round(c[1] * q), round(c[2] * q))
            for u, v in ((ka, kb), (kb, kc), (kc, ka)):
                if u != v:
                    k = (u, v) if u < v else (v, u)
                    cnt[k] = cnt.get(k, 0) + 1
            vol += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
                    + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
        self.edges = len(cnt)
        self.boundary = sum(1 for n in cnt.values() if n == 1)
        self.volume = vol
        self._grid = None

    def grid(self):
        if self._grid is None:
            self._grid = _Grid(self.tris, self.box)
        return self._grid


def _world_parts(scene, h):
    """Мировые треугольники узлов с геометрией (те же источники, что у пакета рендера)."""
    parts = []
    for nd in scene.iter_nodes():
        pl = nd.payload
        if pl is None or not is_geometry(pl):
            continue
        rm = pl.render_mesh(h)
        W = nd.world_matrix()
        P = rm.positions; I = rm.indices
        n = rm.triangle_count
        h.stress()
        h.stress_amount(n / 32.0)
        h.charge(n * 400)
        wp = [W.transform_point(P[3 * i], P[3 * i + 1], P[3 * i + 2]) for i in range(len(P) // 3)]
        tris = [(wp[I[3 * t]], wp[I[3 * t + 1]], wp[I[3 * t + 2]]) for t in range(n)]
        if tris:
            parts.append(_Part(nd, tris, _expected_closed(pl)))
    return parts


# ——— геометрия ———————————————————————————————————————————————————————————————————————

def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _closest_on_tri(p, a, b, c):
    """Ближайшая к p точка треугольника (области Вороного вершин, рёбер, грани)."""
    ab = _sub(b, a); ac = _sub(c, a); ap = _sub(p, a)
    d1 = _dot(ab, ap); d2 = _dot(ac, ap)
    if d1 <= 0 and d2 <= 0:
        return a
    bp = _sub(p, b); d3 = _dot(ab, bp); d4 = _dot(ac, bp)
    if d3 >= 0 and d4 <= d3:
        return b
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        v = d1 / (d1 - d3)
        return (a[0] + v * ab[0], a[1] + v * ab[1], a[2] + v * ab[2])
    cp = _sub(p, c); d5 = _dot(ab, cp); d6 = _dot(ac, cp)
    if d6 >= 0 and d5 <= d6:
        return c
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        w = d2 / (d2 - d6)
        return (a[0] + w * ac[0], a[1] + w * ac[1], a[2] + w * ac[2])
    va = d3 * d6 - d5 * d4
    if va <= 0 and (d4 - d3) >= 0 and (d5 - d6) >= 0:
        bc = _sub(c, b)
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        return (b[0] + w * bc[0], b[1] + w * bc[1], b[2] + w * bc[2])
    den = 1.0 / (va + vb + vc)
    v = vb * den; w = vc * den
    return (a[0] + ab[0] * v + ac[0] * w, a[1] + ab[1] * v + ac[1] * w, a[2] + ab[2] * v + ac[2] * w)


def _seg_tri(p, q, a, b, c):
    """Пересекает ли отрезок p→q треугольник (Möller–Trumbore для отрезка)."""
    d = _sub(q, p)
    e1 = _sub(b, a); e2 = _sub(c, a)
    s = _cross(d, e2)
    det = _dot(e1, s)
    if abs(det) < 1e-18:
        return False
    inv = 1.0 / det
    t0 = _sub(p, a)
    u = _dot(t0, s) * inv
    if u < 0.0 or u > 1.0:
        return False
    qv = _cross(t0, e1)
    v = _dot(d, qv) * inv
    if v < 0.0 or u + v > 1.0:
        return False
    t = _dot(e2, qv) * inv
    return 0.0 <= t <= 1.0


def _box_gap(a, b):
    dx = max(0.0, max(a[0], b[0]) - min(a[3], b[3]))
    dy = max(0.0, max(a[1], b[1]) - min(a[4], b[4]))
    dz = max(0.0, max(a[2], b[2]) - min(a[5], b[5]))
    return math.sqrt(dx * dx + dy * dy + dz * dz)


class _Grid:
    """Равномерная сетка треугольников части: запрос по габариту → номера кандидатов."""
    __slots__ = ("lo", "cell", "cells")

    def __init__(self, tris, box):
        n = max(1, len(tris))
        ext = max(box[3] - box[0], box[4] - box[1], box[5] - box[2]) or 1.0
        self.lo = box[:3]
        self.cell = ext / max(1, int(round(n ** (1.0 / 3.0))))
        self.cells = {}
        for i, (a, b, c) in enumerate(tris):
            for key in self._keys((min(a[0], b[0], c[0]), min(a[1], b[1], c[1]), min(a[2], b[2], c[2]),
                                   max(a[0], b[0], c[0]), max(a[1], b[1], c[1]), max(a[2], b[2], c[2]))):
                self.cells.setdefault(key, []).append(i)

    def _keys(self, bx):
        lo = self.lo; cs = self.cell
        i0 = [int(math.floor((bx[k] - lo[k]) / cs)) for k in range(3)]
        i1 = [int(math.floor((bx[k + 3] - lo[k]) / cs)) for k in range(3)]
        for x in range(i0[0], i1[0] + 1):
            for y in range(i0[1], i1[1] + 1):
                for z in range(i0[2], i1[2] + 1):
                    yield (x, y, z)

    def query(self, bx):
        out = set()
        for key in self._keys(bx):
            out.update(self.cells.get(key, ()))
        return out


def _tri_box(t, pad=0.0):
    a, b, c = t
    return (min(a[0], b[0], c[0]) - pad, min(a[1], b[1], c[1]) - pad, min(a[2], b[2], c[2]) - pad,
            max(a[0], b[0], c[0]) + pad, max(a[1], b[1], c[1]) + pad, max(a[2], b[2], c[2]) + pad)


def _intersects(A, B, h):
    """Пересекаются ли поверхности частей (рёбра одной пронзают треугольники другой)."""
    for X, Y in ((A, B), (B, A)):
        g = Y.grid()
        for t in X.tris:
            h.stress()
            cand = g.query(_tri_box(t))
            if not cand:
                continue
            for (p, q) in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                for j in cand:
                    a, b, c = Y.tris[j]
                    if _seg_tri(p, q, a, b, c):
                        return True
    return False


def _gap(A, B, tol, h):
    """Зазор между поверхностями частей: 0 — пересекаются; иначе наименьшее расстояние вершина →
    треугольник в обе стороны (сеткой в пределах `tol`, иначе — оценка снизу по габаритам)."""
    g0 = _box_gap(A.box, B.box)
    if g0 > tol:
        return g0
    if _intersects(A, B, h):
        return 0.0
    best = float("inf")
    for X, Y in ((A, B), (B, A)):
        g = Y.grid()
        seen = set()
        for t in X.tris:
            for p in t:
                if p in seen:
                    continue
                seen.add(p)
                h.stress()
                r = tol if best == float("inf") else min(tol, best)
                for j in g.query((p[0] - r, p[1] - r, p[2] - r, p[0] + r, p[1] + r, p[2] + r)):
                    a, b, c = Y.tris[j]
                    q = _closest_on_tri(p, a, b, c)
                    d = math.sqrt(_dot(_sub(p, q), _sub(p, q)))
                    if d < best:
                        best = d
                        if best <= tol:
                            return best
    return best if best != float("inf") else max(g0, tol * 1.0000001)


_RAY = (1.0, 0.0003127, 0.0007219)                     # «некруглое» направление луча чётности


def _inside(p, part):
    """Точка В ВЕЩЕСТВЕ замкнутой части: чётность пересечений луча (грубо отобранные треугольники),
    обращённая у вывернутой (объём < 0): вещество — по ориентации, у интерьера оно снаружи (S3).
    Сама вывернутость — своя находка INSIDE_OUT."""
    far = (p[0] + _RAY[0] * (part.diag * 4 + abs(part.box[3] - p[0]) + 1.0), p[1] + _RAY[1], p[2] + _RAY[2])
    bx = (min(p[0], far[0]), min(p[1], far[1]), min(p[2], far[2]), max(p[0], far[0]), max(p[1], far[1]), max(p[2], far[2]))
    n = 0
    for j in part.grid().query(bx):
        a, b, c = part.tris[j]
        if _seg_tri(p, far, a, b, c):
            n += 1
    return (n % 2 == 1) != (part.volume < 0)


# ——— правила ———————————————————————————————————————————————————————————————————————————

class _Rule:
    code = ""
    warning = CheckWarning
    DEFAULTS = {}
    #: правило вида (зависит от камеры, не от геометрии): при смене одной камеры перед кадром
    #: перепроверяются только такие — по габаритам узлов `ctx.view_boxes`, без мировых треугольников
    view = False

    def run(self, ctx):
        raise MalformedError("правило без run")


class FloatingRule(_Rule):
    """Деталь группы (братья с геометрией под общим родителем — не корнем) не касается ни одного брата.
    Исключение FLOATING у РОДИТЕЛЯ — группа не проверяется (группы импорта чужих форматов:
    `io.common.unchecked_groups`; деталь, перенесённая в другую группу, проверяется там)."""
    code = "FLOATING"
    warning = FloatingPartWarning

    def run(self, ctx):
        groups = {}
        for p in ctx.parts:
            par = p.node.parent
            if par is not None and par is not ctx.scene.root and not ctx.settings.ignored(par, self.code):
                groups.setdefault(par.id, []).append(p)
        for members in groups.values():
            if len(members) < 2:
                continue
            # связность «касается» внутри группы; висят все компоненты, кроме главной (больше всех
            # деталей, при равенстве — с наибольшим габаритом): у пары врозь висит меньшая, не обе
            n = len(members)
            gap = {}
            for i in range(n):
                for j in range(i + 1, n):
                    gap[(i, j)] = gap[(j, i)] = _gap(members[i], members[j], ctx.tol, ctx.h)
            comp = list(range(n))

            def root(i):
                while comp[i] != i:
                    i = comp[i]
                return i
            for (i, j), g in gap.items():
                if i < j and g <= ctx.tol:
                    comp[root(i)] = root(j)
            groups_of = {}
            for i in range(n):
                groups_of.setdefault(root(i), []).append(i)
            if len(groups_of) < 2:
                continue
            main = max(groups_of.values(), key=lambda c: (len(c), max(members[i].diag for i in c)))
            for c in groups_of.values():
                if c is main:
                    continue
                for i in c:
                    p = members[i]
                    if ctx.skip(p, self.code):
                        continue
                    g, k = min((gap[(i, j)], j) for j in main)
                    yield Finding(self.code, (p.name,), g,
                                  "не касается остальной группы «%s»: зазор %.4g до «%s»"
                                  % (p.node.parent.name, g, members[k].name))


class InterpenetrationRule(_Rule):
    """Детали вросли: доля объёма меньшей внутри большей (сэмплы); выше порога — предупреждение."""
    code = "INTERPENETRATION"
    warning = InterpenetrationWarning
    DEFAULTS = {"ratio": 0.25}
    N = 6                                              # сэмплов по оси габарита меньшей детали

    def run(self, ctx):
        ps = ctx.parts
        for i in range(len(ps)):
            for j in range(i + 1, len(ps)):
                A, B = ps[i], ps[j]
                if _box_gap(A.box, B.box) > 0.0 or not (A.closed_ok and B.closed_ok):
                    continue
                if ctx.skip(A, self.code) or ctx.skip(B, self.code):
                    continue
                small, big = (A, B) if A.diag <= B.diag else (B, A)
                inside_small = both = 0
                bx = small.box
                for a in range(self.N):
                    for b in range(self.N):
                        for c in range(self.N):
                            ctx.h.stress()
                            p = (bx[0] + (a + 0.5) * (bx[3] - bx[0]) / self.N,
                                 bx[1] + (b + 0.5) * (bx[4] - bx[1]) / self.N,
                                 bx[2] + (c + 0.5) * (bx[5] - bx[2]) / self.N)
                            if _inside(p, small):
                                inside_small += 1
                                if _inside(p, big):
                                    both += 1
                if not both:
                    continue
                frac = both / float(inside_small or 1)
                sev = "warning" if frac > ctx.settings.rule(self.code).ratio else "info"
                yield Finding(self.code, (small.name, big.name), frac,
                              "«%s» внутри «%s» на %.0f %% объёма (порог %.0f %%)"
                              % (small.name, big.name, frac * 100, ctx.settings.rule(self.code).ratio * 100),
                              severity=sev)


class InsideOutRule(_Rule):
    """Замкнутый меш с отрицательным объёмом (нормали внутрь)."""
    code = "INSIDE_OUT"
    warning = InsideOutWarning

    def run(self, ctx):
        for p in ctx.parts:
            if p.boundary == 0 and p.volume < 0 and not ctx.skip(p, self.code):
                yield Finding(self.code, (p.name,), p.volume,
                              "замкнутый меш вывернут (объём %.4g < 0): нормали смотрят внутрь" % p.volume)


class OpenRule(_Rule):
    """Дыры: у ожидаемо замкнутого (генератор `closed`, CAD) или «почти замкнутого» сырого меша."""
    code = "OPEN"
    warning = OpenMeshWarning
    DEFAULTS = {"ratio": 0.05}

    def run(self, ctx):
        for p in ctx.parts:
            if p.boundary == 0 or ctx.skip(p, self.code):
                continue
            share = p.boundary / float(p.edges or 1)
            if p.closed is True or (p.closed is None and share < ctx.settings.rule(self.code).ratio):
                yield Finding(self.code, (p.name,), p.boundary,
                              "в меше дыры: %d открытых рёбер из %d" % (p.boundary, p.edges))


class OffFrameRule(_Rule):
    """Узел целиком вне кадра камеры (кадра рендера или активной). Габарит — мировой AABB узла
    (`Scene.world_aabb` — по углам локального, с запасом: «целиком вне» — без ложных тревог)."""
    code = "OFF_FRAME"
    warning = OffFrameWarning
    view = True

    def run(self, ctx):
        cam = ctx.camera
        if cam is None or not getattr(cam.payload, "linear", True):
            return
        try:
            P = cam.payload.projection_matrix(ctx.aspect)
        except Exception:                                # noqa: BLE001 — камера без матрицы — правило молчит
            return
        W = cam.world_matrix()
        o = W.transform_point(0.0, 0.0, 0.0)
        ax = []
        for d in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)):
            v = W.transform_dir(*d)
            n = math.sqrt(_dot(v, v)) or 1.0
            ax.append((v[0] / n, v[1] / n, v[2] / n))
        for nd, bb in ctx.view_boxes:
            if ctx.settings.ignored(nd, self.code):
                continue
            b = (bb[0][0], bb[0][1], bb[0][2], bb[1][0], bb[1][1], bb[1][2])
            outs = [0] * 5
            for cx in (b[0], b[3]):
                for cy in (b[1], b[4]):
                    for cz in (b[2], b[5]):
                        r = _sub((cx, cy, cz), o)
                        x, y, z = _dot(r, ax[0]), _dot(r, ax[1]), _dot(r, ax[2])
                        X = P[0] * x + P[1] * y + P[2] * z + P[3]
                        Y = P[4] * x + P[5] * y + P[6] * z + P[7]
                        Wc = P[12] * x + P[13] * y + P[14] * z + P[15]
                        flags = (Wc <= 0.0, X < -Wc, X > Wc, Y < -Wc, Y > Wc)
                        for k in range(5):
                            outs[k] += flags[k]
            if any(c == 8 for c in outs):
                yield Finding(self.code, (nd.name,), None, "узел целиком вне кадра камеры «%s»" % cam.name)


class TinyRule(_Rule):
    """Узел мельче доли габарита сцены (опечатка масштаба)."""
    code = "TINY"
    warning = TinyNodeWarning
    DEFAULTS = {"ratio": 1e-4}

    def run(self, ctx):
        if len(ctx.parts) < 2:
            return
        r = ctx.settings.rule(self.code).ratio
        for p in ctx.parts:
            if p.diag < r * ctx.size and not ctx.skip(p, self.code):
                yield Finding(self.code, (p.name,), p.diag,
                              "габарит %.3g — меньше %.3g доли сцены (%.4g)" % (p.diag, r, ctx.size))


#: реестр правил (наблюдатель — `tests/test_scene_check.py`)
CHECK_RULES = _types.MappingProxyType({c.code: c for c in (FloatingRule, InterpenetrationRule, InsideOutRule,
                                                         OpenRule, OffFrameRule, TinyRule)})


class _Ctx:
    __slots__ = ("scene", "parts", "settings", "tol", "size", "h", "camera", "aspect", "view_boxes")

    def skip(self, part, code):
        return self.settings.ignored(part.node, code)


class SceneCheck:
    """Прогон проверки: `SceneCheck(scene, camera=None, aspect=4/3).run(h)` → [Finding]."""

    def __init__(self, scene, camera=None, aspect=None):
        self.scene = scene
        self.camera = camera
        self.aspect = float(aspect) if aspect else 4.0 / 3.0

    def run(self, h, scope="all"):
        """`scope`: "all" — все правила; "scene" — правила геометрии; "view" — только правила вида
        (`_Rule.view`: камера сменилась, геометрия нет — без мировых треугольников)."""
        if scope not in ("all", "scene", "view"):
            raise MalformedError("SceneCheck.run: scope — all|scene|view")
        st = self.scene.check
        if not st.enabled:
            return []
        h.stress()
        ctx = _Ctx()
        ctx.scene = self.scene
        ctx.settings = st
        ctx.h = h
        ctx.camera = self.camera if self.camera is not None else self.scene.active_camera()
        ctx.aspect = self.aspect
        ctx.view_boxes = [(nd, bb) for nd in self.scene.iter_nodes()
                          if nd.payload is not None and is_geometry(nd.payload)
                          for bb in (self.scene.world_aabb(nd, include_children=False),) if bb is not None]
        ctx.parts = _world_parts(self.scene, h) if scope != "view" else []
        for p in ctx.parts:
            p.closed_ok = p.boundary == 0
        if not ctx.view_boxes:
            return []
        if ctx.parts:
            lo = [min(p.box[i] for p in ctx.parts) for i in range(3)]
            hi = [max(p.box[i + 3] for p in ctx.parts) for i in range(3)]
            ctx.size = math.sqrt(sum((hi[i] - lo[i]) ** 2 for i in range(3))) or 1.0
        else:
            ctx.size = 1.0
        ctx.tol = st.tol_rel * ctx.size
        h.bits_cost(len(ctx.parts) * len(ctx.parts), 20)     # пары узлов — вегетативный гейт работы
        out = []
        for code, cls in CHECK_RULES.items():
            if st.rule(code).enabled and (scope == "all" or (scope == "view") == cls.view):
                out.extend(cls().run(ctx))
        return out


def emit(findings):
    """Выпустить находки-предупреждения (важность `warning`) — агент видит их как все предупреждения."""
    for f in findings:
        if f.severity == "warning":
            cat = CHECK_RULES[f.code].warning                     # наследник CheckWarning у каждого правила
            _warnings.warn(str(f), cat if issubclass(cat, CheckWarning) else CheckWarning, stacklevel=3)
    return findings
