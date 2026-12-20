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
from .messages import Wording
from .names import body_ref, frame_names
from .proximity import _dot, _sub, band_width, box_gap, candidates, distance, inside, pair_value, relate, scene_size, within_distance, world_parts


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
    """Находка — ДАННЫЕ: код правила, участники (ссылки на тела — `names.body_ref`), число (смысл — у
    правила), поля для текста (`params`: числа и ссылки), важность (`warning` — предупреждение, `info` —
    строка отчёта), точка (мировая или None), `unit` — метров в единице сцены. Текст — только конвертер
    (`messages.Wording.finding`, таблица по коду); `str(finding)` — им же."""
    __slots__ = ("code", "nodes", "ids", "value", "params", "point", "severity", "unit")

    def __init__(self, code, nodes, value, params=None, severity="warning", point=None, unit=1.0):
        self.code = code
        self.ids = ()
        self.nodes = tuple(nodes)
        self.value = value
        self.params = dict(params or {})
        self.severity = severity
        self.point = point
        self.unit = unit

    @property
    def names(self):
        """Имена участников (в кадре)."""
        return tuple(r.get("node") for r in self.nodes)

    def __str__(self):
        return Wording().finding(self)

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
            raise MalformedError("rule %s: no setting %r (there are: enabled, %s)" % (self.code, k, ", ".join(self._params)))
        if k != "enabled" and not (isinstance(v, (int, float)) and math.isfinite(v) and v >= 0):
            raise MalformedError("rule %s: %s — a non-negative finite number" % (self.code, k))
        if k == "enabled":
            v = bool(v)
        elif isinstance(self._params[k], int) and not isinstance(self._params[k], bool):
            if v != int(v):                            # счётная настройка (max_bodies) — целое
                raise MalformedError("rule %s: %s — an integer" % (self.code, k))
            v = int(v)
        else:
            v = float(v)
        object.__setattr__(self, k, v)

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
        for code, cls in CHECK_RULES.items():
            self._rules[code].enabled = cls.ENABLED
        self._ignored = set()                  # (соль узла, код) — соль постоянна и в .m3d

    def rule(self, code):
        r = self._rules.get(code)
        if r is None:
            raise MalformedError("check: no rule %r (there are: %s)" % (code, ", ".join(sorted(self._rules))))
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

    def omissions(self):
        if not self.enabled:
            return ["scene checks disabled"]
        out = [code for code, cls in CHECK_RULES.items() if cls.ENABLED and not self.rule(code).enabled]
        if self._ignored:
            out.append("%d exclusions (%s)" % (len(self._ignored), ", ".join(sorted({k for _, k in self._ignored}))))
        return out

    def as_dict(self):
        """Для `.m3d`."""
        return {"enabled": self.enabled, "on_render": self.on_render, "tol_rel": self.tol_rel,
                "rules": {c: r.as_dict() for c, r in sorted(self._rules.items())},
                "ignored": sorted([s, c] for s, c in self._ignored)}

    def load(self, d):
        """Из `.m3d` (неизвестное правило/настройка — отказ правилом)."""
        if not isinstance(d, dict):
            raise MalformedError("check: settings — an object")
        self.enabled = bool(d.get("enabled", True))
        self.on_render = bool(d.get("on_render", True))
        self.tol_rel = float(d.get("tol_rel", 1e-3))
        for code, rd in (d.get("rules") or {}).items():
            r = self.rule(code)
            for k, v in rd.items():
                setattr(r, k, v)
        self._ignored = {(int(s), str(c)) for s, c in (d.get("ignored") or [])}
        return self


# ——— правила ———————————————————————————————————————————————————————————————————————————

class _Rule:
    code = ""
    warning = CheckWarning
    DEFAULTS = {}
    #: правило включено по умолчанию (решение Дмитрия 2026-11-02: всё вкл; `TOUCHING` — по настройке, 11.11)
    ENABLED = True
    #: "scene" — проверка состояния всей сцены (`SceneCheck`); "change" — находка действия (сверка реестра,
    #: `scene.sense`): у правила здесь только выключатель и пороги
    scope = "scene"
    #: правило вида (зависит от камеры, не от геометрии): при смене одной камеры перед кадром
    #: перепроверяются только такие — по габаритам узлов `ctx.view_boxes`, без мировых треугольников
    view = False

    def run(self, ctx):
        raise MalformedError("rule without run")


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
            h = ctx.h
            h.charge(384 * n)
            comp = list(range(n))
            weights = [1] * n

            def root(i):
                while comp[i] != i:
                    comp[i] = comp[comp[i]]
                    i = comp[i]
                return i

            for i, j in candidates(members, ctx.tol, h):
                x, y = root(i), root(j)
                if x == y:
                    continue
                A, B = members[i], members[j]
                if pair_value(A, B, h, ("within", ctx.tol), lambda: within_distance(A, B, ctx.tol, h)):
                    if weights[x] < weights[y]:
                        x, y = y, x
                    comp[y] = x
                    weights[x] += weights[y]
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
                    h.stress_amount(1 + len(main) * len(main).bit_length() / 16)
                    order = sorted((box_gap(p.box, members[j].box), j) for j in main)
                    best = None
                    for lower, j in order:
                        if best is not None and lower > best[0]:
                            break
                        A, B = (p, members[j]) if i < j else (members[j], p)
                        near = pair_value(A, B, h, "distance", lambda: distance(A, B, h, representative=False))
                        candidate = (near.distance, j)
                        if best is None or candidate < best:
                            best = candidate
                    g, k = best
                    yield ctx.finding(self.code, (p.node,), g, gap=g, group=p.node.parent.name,
                                      other=ctx.ref(members[k].node))


class InterpenetrationRule(_Rule):
    """Детали вросли: доля объёма меньшей внутри большей (сэмплы); выше порога — предупреждение."""
    code = "INTERPENETRATION"
    warning = InterpenetrationWarning
    DEFAULTS = {"ratio": 0.25}
    N = 6                                              # сэмплов по оси габарита меньшей детали

    def run(self, ctx):
        ps = ctx.parts
        for i, j in candidates(ps, 0.0, ctx.h):
            A, B = ps[i], ps[j]
            if not (A.closed_ok and B.closed_ok) or ctx.skip(A, self.code) or ctx.skip(B, self.code):
                continue
            small, big = (A, B) if A.diag <= B.diag else (B, A)
            frac = pair_value(small, big, ctx.h, ("share", self.N), lambda: self.share(small, big, ctx))
            if frac:
                sev = "warning" if frac > ctx.settings.rule(self.code).ratio else "info"
                yield ctx.finding(self.code, (small.node, big.node), frac, severity=sev, small=ctx.ref(small.node),
                                  big=ctx.ref(big.node), share="%.0f" % (frac * 100),
                                  threshold="%.0f" % (ctx.settings.rule(self.code).ratio * 100))
    def share(self, small, big, ctx):
        inside_small = both = 0
        bx = small.box
        for a in range(self.N):
            for b in range(self.N):
                for c in range(self.N):
                    ctx.h.stress()
                    p = (bx[0] + (a + 0.5) * (bx[3] - bx[0]) / self.N,
                         bx[1] + (b + 0.5) * (bx[4] - bx[1]) / self.N,
                         bx[2] + (c + 0.5) * (bx[5] - bx[2]) / self.N)
                    if inside(p, small):
                        inside_small += 1
                        if inside(p, big):
                            both += 1
        return both / float(inside_small or 1)


class InsideOutRule(_Rule):
    """Замкнутый меш с отрицательным объёмом (нормали внутрь)."""
    code = "INSIDE_OUT"
    warning = InsideOutWarning

    def run(self, ctx):
        for p in ctx.parts:
            if p.boundary == 0 and p.volume < 0 and not ctx.skip(p, self.code):
                yield ctx.finding(self.code, (p.node,), p.volume, volume=p.volume)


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
                yield ctx.finding(self.code, (p.node,), p.boundary, open=p.boundary, edges=p.edges)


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
                yield ctx.finding(self.code, (nd,), None, camera=cam.name)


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
                yield ctx.finding(self.code, (p.node,), p.diag, size=p.diag, ratio=r, scene=ctx.size)


class TouchingRule(_Rule):
    """Касание пар тел (к сведению; по умолчанию ВЫКЛ — решение Дмитрия 11.11). Настройки правила — и полоса
    касания для всех потребителей (`Scene.gap`, `contacts`, отношения): `rel` — доля размера сцены,
    `min_abs` / `max_abs` — пределы в метрах (через `Scene.unit`), АРХ_МЕРЫ_И_СМЫСЛ §4а."""
    code = "TOUCHING"
    DEFAULTS = {"rel": 1e-3, "min_abs": 1e-6, "max_abs": 1e-3}
    ENABLED = False

    def run(self, ctx):
        band = band_width(ctx.size, ctx.unit, ctx.settings.rule(self.code))
        ps = ctx.parts
        for i, j in candidates(ps, band, ctx.h, errors=True):
            A, B = ps[i], ps[j]
            if ctx.skip(A, self.code) or ctx.skip(B, self.code):
                continue
            r = relate(A, B, band, ctx.h, volume=None, sites=False)
            if r.kind == "touching":
                yield ctx.finding(self.code, (A.node, B.node), r.near.distance, severity="info",
                                  other=ctx.ref(B.node), touch=r.touch)


def _change_rule(code_, doc, defaults=None):
    """Правило находки ДЕЙСТВИЯ (АРХ_МЕРЫ_И_СМЫСЛ §6): считает сверка реестра или `scene.sense`; здесь —
    выключатель и пороги в той же `scene.check`."""
    return type(code_.title().replace("_", "") + "Rule", (_Rule,), {
        "code": code_, "scope": "change", "DEFAULTS": dict(defaults or {}), "__doc__": doc,
        "run": lambda self, ctx: iter(())})


_CHANGE_RULES = (
    _change_rule("NO_EFFECT", "an operation that must change the geometry changed no face"),
    _change_rule("EMPTY_RESULT", "after the operation the body has no geometry left"),
    _change_rule("DEGENERATE", "the geometry broke: zero-area faces, new open or non-manifold edges, turned inside out, zero volume"),
    _change_rule("NOT_TOUCHING", "the boolean operands did not meet: the gap and the nearest places"),
    _change_rule("TOUCH_ONLY", "difference or intersection where the bodies only touch"),
    _change_rule("SELF_INTERSECT", "the surface intersects itself after a polygon edit"),
    _change_rule("INTERSECTS", "an added or moved body intersects another one: depth, volume"),
    _change_rule("INSIDE_ANOTHER", "the body is entirely inside another one (or the other is inside it)"),
    _change_rule("NEAREST", "the body touches nothing: distance to the nearest; max_bodies — how many changed bodies to list one "
                            "per line (more — a single line)", {"max_bodies": 32}),
)


#: реестр правил (наблюдатель — `tests/test_scene_check.py`)
CHECK_RULES = _types.MappingProxyType({c.code: c for c in (FloatingRule, InterpenetrationRule, InsideOutRule,
                                                         OpenRule, OffFrameRule, TinyRule, TouchingRule) + _CHANGE_RULES})


class _Ctx:
    __slots__ = ("scene", "parts", "settings", "tol", "size", "h", "camera", "aspect", "view_boxes", "frames",
                 "closed", "unit")

    def skip(self, part, code):
        return self.settings.ignored(part.node, code)

    def ref(self, node):
        """Ссылка на тело узла (`names.body_ref`: имя в кадре, цвет детали, существительное)."""
        return body_ref(node, self.frames.get(node.id, node.name), self.closed.get(node.id, False))

    def finding(self, code, nodes, value, severity="warning", point=None, **params):
        f = Finding(code, [self.ref(n) for n in nodes], value, params, severity=severity,
                    point=point, unit=self.unit)
        f.ids = tuple(n.id for n in nodes)
        return f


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
        h.stress()
        st = self.scene.check
        if not st.enabled:
            return []
        h.charge(320 * self.scene.node_count)
        ctx = _Ctx()
        ctx.scene = self.scene
        ctx.settings = st
        ctx.h = h
        ctx.camera = self.camera if self.camera is not None else self.scene.active_camera()
        ctx.aspect = self.aspect
        ctx.view_boxes = [(nd, bb) for nd in self.scene.iter_nodes()
                          if nd.payload is not None and is_geometry(nd.payload)
                          for bb in (self.scene.world_aabb(nd, include_children=False),) if bb is not None]
        ctx.parts = world_parts(self.scene, h) if scope != "view" else []
        if not ctx.view_boxes:
            return []
        ctx.frames = frame_names(self.scene)
        ctx.closed = {p.node.id: p.dg.closed for p in ctx.parts}
        ctx.unit = getattr(self.scene, "unit", 1.0) or 1.0
        ctx.size = scene_size(ctx.parts) or 1.0
        ctx.tol = st.tol_rel * ctx.size
        out = []
        for code, cls in CHECK_RULES.items():
            if cls.scope == "scene" and st.rule(code).enabled and (scope == "all" or (scope == "view") == cls.view):
                for finding in cls().run(ctx):
                    h.charge(1536)
                    out.append(finding)
        return out


def emit(findings):
    """Выпустить находки-предупреждения (важность `warning`) — агент видит их как все предупреждения."""
    for f in findings:
        if f.severity == "warning":
            cat = CHECK_RULES[f.code].warning                     # наследник CheckWarning у каждого правила
            _warnings.warn(str(f), cat if issubclass(cat, CheckWarning) else CheckWarning, stacklevel=3)
    return findings
