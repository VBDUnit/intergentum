# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""materials.graph — узлы графа материала, уровни зависимости, компиляция (АРХ §6).

Узел — функция от именованных входов. Виды:
  поле (точка → значение): `Const`, `Attr` (ключ вершины/грани/объекта по имени, с умолчанием),
    `Tex` (текстура; входы — узел проекции и параметры-узлы, АРХ §22.4), `Component`, `Lerp`, `Mul`, `Add`;
  замыкание (точка → лепестки): `DiffuseNode`, `GGXNode`, `MixNode`, `LayerNode`, `StandardStackNode`.
Граница «материал / текстура / процедура» — по типу выхода, не по классу.

**Уровень зависимости** узла: CONST < OBJECT < FACE < POINT — максимум собственного и входов. Значение
кешируется на своём уровне (константа — раз на компиляцию, грань — раз на грань, точка — без кеша).
Путь вычисления ОДИН: «константа» — свойство кеша, не отдельная ветка.

Обход графа идёт под экспонентой глубины вегетативки (`h.descend()`, канон §15): кольцо узлов или
бездонная вложенность гаснет сама, без отдельной проверки на цикл.
"""
import math

from ..core.errors import MalformedError, AbstractMethodError
from ..core.limits import _builder_h
from . import lobes as _lobes

CONST, OBJECT, FACE, POINT = 0, 1, 2, 3
_TABLE_LEVEL = {"vertex": POINT, "face": FACE, "object": OBJECT}


class Node:
    """База узла. Наследник задаёт `own_level`, `inputs` (имя → узел) и `compute(ctx, inputs)`.
    `transmits` — узел может дать лепесток с ПРОПУСКАНИЕМ (АРХ_РЕНДЕРЕРЫ §5.1: растр решает
    существование фрагмента стекла только у таких материалов)."""
    own_level = CONST
    transmits = False

    def __init__(self):
        self.inputs = {}

    def compute(self, ctx, inputs):
        raise AbstractMethodError()

    def own_reads(self):
        return ()

    @property
    def level(self):
        return node_level(self)

    def __repr__(self):
        return "%s(%s)" % (type(self).__name__, ", ".join(sorted(self.inputs)))


def as_node(x):
    """Значение входа → узел: узел как есть; объект, умеющий стать узлом (`as_node()` — текстура,
    АРХ §22.4), — его узел; прочее → Const."""
    if isinstance(x, Node):
        return x
    to_node = getattr(x, "as_node", None)
    if to_node is not None:
        return to_node()
    return Const(x)


def node_level(node, h=None, _memo=None):
    """Уровень узла (максимум по входам) — обход под экспонентой глубины."""
    h = _builder_h(h)
    memo = _memo if _memo is not None else {}
    got = memo.get(id(node))
    if got is not None:
        return got
    with h.descend():
        lvl = node.own_level
        for c in node.inputs.values():
            cl = node_level(c, h, memo)
            if cl > lvl:
                lvl = cl
    memo[id(node)] = lvl
    return lvl


# ─────────────────────────────────────────────────────────────────────────────
# ПОЛЯ
# ─────────────────────────────────────────────────────────────────────────────

class Const(Node):
    persist = ("value",)  # m3d: аргументы конструктора (АРХ_IO §2)
    own_level = CONST

    def __init__(self, value):
        super().__init__()
        self.value = tuple(value) if isinstance(value, list) else value

    def compute(self, ctx, inputs):
        return self.value

    def __repr__(self):
        return "Const(%r)" % (self.value,)


class Attr(Node):
    """Ключ вершины (`vertex`, интерполированный), грани (`face`) или объекта (`object`) по имени.
    Нет ключа у геометрии — умолчание и запись в диагностику контекста (не ошибка рендера)."""
    persist = ("key", "table", "default")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, key, table="vertex", default=None):
        super().__init__()
        if table not in _TABLE_LEVEL:
            raise MalformedError("Attr: table vertex|face|object")
        if not isinstance(key, str) or not key:
            raise MalformedError("Attr: the key is a non-empty string")
        self.key = key
        self.table = table
        self.default = default
        self.own_level = _TABLE_LEVEL[table]

    def own_reads(self):
        return ((self.table, self.key),)

    def compute(self, ctx, inputs):
        v, found = ctx.attr(self.table, self.key)
        if found:
            return v
        note = getattr(ctx, "note_missing", None)
        if note is not None:
            note(self.table, self.key)
        return self.default

    def __repr__(self):
        return "Attr(%r, %s)" % (self.key, self.table)


class Tex(Node):
    """
    Выборка текстуры (АРХ §22.4): входы — координаты (узел проекции; по умолчанию — проекция самой
    текстуры, у 2D — `UVMap("uv")`) и параметры текстуры (`texture.inputs()`: константы или узлы —
    «под-карты» вычисляются тем же графом). `uv` — прежний вход «узел с координатами»
    (`FieldMap`). Граф не знает типов текстур: только протокол `inputs/coords_node/evaluate`.
    """
    persist = ("texture", "mapping", "uv")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, texture, mapping=None, uv=None):
        super().__init__()
        if not all(hasattr(texture, a) for a in ("inputs", "coords_node", "evaluate")):
            raise MalformedError("Tex: expected a Texture")
        self.texture = texture
        self.mapping = mapping
        self.uv = uv
        self.inputs["coords"] = texture.coords_node(mapping, uv)
        for name, v in texture.inputs().items():
            self.inputs["p:" + name] = as_node(v)

    def compute(self, ctx, inputs):
        params = {k[2:]: v for k, v in inputs.items() if k[:2] == "p:"}
        return self.texture.evaluate(inputs["coords"], params)

    def __repr__(self):
        return "Tex(%r)" % (self.texture,)


class NormalMap(Node):
    """
    Карта нормалей (АРХ §22.7) → выход материала `normal`: значение текстуры (ЛИНЕЙНОЕ, [0,1] →
    [−1,1]) в касательном базисе точки → возмущённая затеняющая нормаль в мире:
    n = норм(s·x·T + s·y·B + z·N), s — сила. Касательные — ключ вершин `tangent` рендер-меша
    (строится по развёртке `uv`); нет их — нормаль точки как есть и запись в диагностику.
    Карта нормалей — ДАННЫЕ: у растра обязателен `colorspace="linear"` (догадок нет, §22.9 п.5).
    """
    def persist_args(self):
        """m3d: карта — узлом (`Tex` уже несёт проекцию), сила — входом."""
        return {"texture": self.inputs["value"], "strength": self.inputs["strength"]}
    own_level = POINT

    def __init__(self, texture, strength=1.0, mapping=None):
        super().__init__()
        if isinstance(texture, Node):
            self.inputs["value"] = texture
        else:
            if getattr(texture, "colorspace", "linear") != "linear":
                raise MalformedError("NormalMap: a normal map is data: colorspace='linear'")
            self.inputs["value"] = Tex(texture, mapping)
        self.inputs["strength"] = as_node(strength)

    def own_reads(self):
        return (("vertex", "tangent"), ("vertex", "normal"))

    def compute(self, ctx, inputs):
        point = ctx.inner
        frame = getattr(point, "tangent_frame", None)
        frame = frame() if frame is not None else None
        if frame is None:
            ctx.note_missing("vertex", "tangent")
            return None
        T, B, N = frame
        v = inputs["value"]
        s = float(_scalar(inputs["strength"]))
        x = (2.0 * v[0] - 1.0) * s; y = (2.0 * v[1] - 1.0) * s; z = 2.0 * v[2] - 1.0
        nx = x * T[0] + y * B[0] + z * N[0]
        ny = x * T[1] + y * B[1] + z * N[1]
        nz = x * T[2] + y * B[2] + z * N[2]
        ln = math.sqrt(nx * nx + ny * ny + nz * nz)
        if ln == 0.0:
            return N
        return (nx / ln, ny / ln, nz / ln)


class Component(Node):
    """Компонента вектора по номеру; нет такой — умолчание (альфа у RGB-цвета)."""
    persist = ("value", "index", "default")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, value, index, default=0.0):
        super().__init__()
        self.inputs["value"] = as_node(value)
        self.index = int(index)
        self.default = default

    def compute(self, ctx, inputs):
        v = inputs["value"]
        if isinstance(v, (tuple, list)):
            return v[self.index] if self.index < len(v) else self.default
        return v if self.index == 0 else self.default


def _bin(a, b, op):
    if isinstance(a, (tuple, list)) or isinstance(b, (tuple, list)):
        n = max(len(a) if isinstance(a, (tuple, list)) else 1, len(b) if isinstance(b, (tuple, list)) else 1)
        aa = a if isinstance(a, (tuple, list)) else (a,) * n
        bb = b if isinstance(b, (tuple, list)) else (b,) * n
        return tuple(op(x, y) for x, y in zip(aa, bb))
    return op(a, b)


class Lerp(Node):
    """a + (b − a)·t, покомпонентно."""
    persist = ("a", "b", "t")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, a, b, t):
        super().__init__()
        self.inputs.update(a=as_node(a), b=as_node(b), t=as_node(t))

    def compute(self, ctx, inputs):
        t = inputs["t"]
        return _bin(inputs["a"], inputs["b"], lambda x, y: x + (y - x) * t)


class Mul(Node):
    persist = ("a", "b")  # m3d: аргументы конструктора (АРХ_IO §2)
    def __init__(self, a, b):
        super().__init__()
        self.inputs.update(a=as_node(a), b=as_node(b))

    def compute(self, ctx, inputs):
        return _bin(inputs["a"], inputs["b"], lambda x, y: x * y)


class Add(Node):
    persist = ("a", "b")  # m3d: аргументы конструктора (АРХ_IO §2)
    def __init__(self, a, b):
        super().__init__()
        self.inputs.update(a=as_node(a), b=as_node(b))

    def compute(self, ctx, inputs):
        return _bin(inputs["a"], inputs["b"], lambda x, y: x + y)


# ─────────────────────────────────────────────────────────────────────────────
# ЗАМЫКАНИЯ (лепестки). Строятся с существом и таблицами процесса из контекста.
# ─────────────────────────────────────────────────────────────────────────────

def _scalar(v):
    """Скалярный вход замыкания (шероховатость, металличность, вес): вектор (текстура RGB) →
    первая компонента — так же, как прежний `resolve` брал первый канал текстуры."""
    if isinstance(v, (tuple, list)):
        return v[0] if v else 0.0
    return v


def _rgb(v):
    if isinstance(v, (tuple, list)):
        return tuple(v[:3]) if len(v) >= 3 else (v[0],) * 3
    return (v, v, v)


class DiffuseNode(Node):
    persist = ("color",)  # m3d: аргументы конструктора (АРХ_IO §2)
    def __init__(self, color):
        super().__init__()
        self.inputs["color"] = as_node(color)

    def compute(self, ctx, inputs):
        return _lobes.Diffuse(_rgb(inputs["color"]))


class GGXNode(Node):
    persist = ("f0", "roughness")  # m3d: аргументы конструктора (АРХ_IO §2)
    def __init__(self, f0, roughness):
        super().__init__()
        self.inputs.update(f0=as_node(f0), roughness=as_node(roughness))

    def compute(self, ctx, inputs):
        return _lobes.GGXReflect(_rgb(inputs["f0"]), _scalar(inputs["roughness"]), h=ctx.h,
                                 tables=ctx.tables)


class MixNode(Node):
    persist = ("a", "b", "w")  # m3d: аргументы конструктора (АРХ_IO §2)
    def __init__(self, a, b, w):
        super().__init__()
        self.inputs.update(a=as_node(a), b=as_node(b), w=as_node(w))

    def compute(self, ctx, inputs):
        return _lobes.Mix(inputs["a"], inputs["b"], _scalar(inputs["w"]))


class LayerNode(Node):
    persist = ("top", "bottom")  # m3d: аргументы конструктора (АРХ_IO §2)
    def __init__(self, top, bottom):
        super().__init__()
        self.inputs.update(top=as_node(top), bottom=as_node(bottom))

    def compute(self, ctx, inputs):
        return _lobes.Layer(inputs["top"], inputs["bottom"], h=ctx.h, tables=ctx.tables)


class StandardStackNode(Node):
    """Стопка StandardMaterial (АРХ §7.3) из base_color, metallic, roughness; пропускание
    (`transmission`, `ior` — АРХ_РЕНДЕРЕРЫ §5) — входы, если заданы."""
    def persist_args(self):
        """m3d: входы стопки (пропускание и ior — если заданы)."""
        return {k: self.inputs[k] for k in ("base_color", "metallic", "roughness", "transmission", "ior")
                if k in self.inputs}

    def __init__(self, base_color, metallic, roughness, transmission=None, ior=None):
        super().__init__()
        self.inputs.update(base_color=as_node(base_color), metallic=as_node(metallic),
                           roughness=as_node(roughness))
        if transmission is not None:
            self.inputs.update(transmission=as_node(transmission),
                               ior=as_node(1.5 if ior is None else ior))
            self.transmits = True

    def compute(self, ctx, inputs):
        if "transmission" in inputs:
            return _lobes.standard_stack(_rgb(inputs["base_color"]), _scalar(inputs["metallic"]),
                                         _scalar(inputs["roughness"]), h=ctx.h, tables=ctx.tables,
                                         transmission=_scalar(inputs["transmission"]),
                                         ior=_scalar(inputs["ior"]))
        return _lobes.standard_stack(_rgb(inputs["base_color"]), _scalar(inputs["metallic"]),
                                     _scalar(inputs["roughness"]), h=ctx.h, tables=ctx.tables)


class DielectricNode(Node):
    """Граница диэлектрика (стекло, вода — АРХ_РЕНДЕРЕРЫ §5): ior, roughness, цвет пропускания."""
    persist = ("ior", "roughness", "tint")  # m3d: аргументы конструктора (АРХ_IO §2)
    transmits = True

    def __init__(self, ior=1.5, roughness=0.0, tint=(1.0, 1.0, 1.0)):
        super().__init__()
        self.inputs.update(ior=as_node(ior), roughness=as_node(roughness), tint=as_node(tint))

    def compute(self, ctx, inputs):
        return _lobes.Dielectric(_scalar(inputs["ior"]), _scalar(inputs["roughness"]), _rgb(inputs["tint"]),
                                 h=ctx.h, tables=ctx.tables)


class MediumNode(Node):
    """Среда внутри замкнутого тела (АРХ_РЕНДЕРЕРЫ §5): показатель и поглощение σa (1/единица сцены)."""
    persist = ("ior", "absorption")  # m3d: аргументы конструктора (АРХ_IO §2)

    def __init__(self, ior=1.5, absorption=(0.0, 0.0, 0.0)):
        super().__init__()
        self.inputs.update(ior=as_node(ior), absorption=as_node(absorption))

    def compute(self, ctx, inputs):
        return _lobes.Medium(_scalar(inputs["ior"]), _rgb(inputs["absorption"]))


# ─────────────────────────────────────────────────────────────────────────────
# КОМПИЛЯЦИЯ
# ─────────────────────────────────────────────────────────────────────────────

def _any_transmits(node, seen):
    """Есть ли в поддереве узел с пропусканием (обход по тождеству, без повторов)."""
    if node in seen:
        return False
    seen.add(node)
    if node.transmits:
        return True
    return any(_any_transmits(c, seen) for c in node.inputs.values())


class MaterialResult:
    """Выходы материала в точке (АРХ §6.1). `cut` — прозрачность материала исполняется
    существованием фрагмента (MASK/BLEND, АРХ_РЕНДЕРЕРЫ §6.1): выживший фрагмент непрозрачен."""
    __slots__ = ("surface", "emission", "opacity", "normal", "medium", "thin_walled", "priority", "cut",
                 "matte", "matte_shadows", "matte_reflect", "matte_opaque_alpha", "matte_shadow_color",
                 "matte_shadow_alpha")

    def __repr__(self):
        return "MaterialResult(%r)" % (self.surface,)


class _Ctx:
    """Контекст вычисления: точка (объект, грань, ключи) — от вызывающего; существо и таблицы —
    процесса компиляции. Один объект на материал, переиспользуется (без аллокации на точку)."""
    __slots__ = ("inner", "h", "tables", "object", "face")

    def __init__(self, h, tables):
        self.inner = None
        self.h = h
        self.tables = tables
        self.object = None
        self.face = None

    def attr(self, table, key):
        if self.inner is None:
            raise MalformedError("material: key %r at the constant level — the graph is marked up wrongly" % key)
        return self.inner.attr(table, key)

    def note_missing(self, table, key):
        note = getattr(self.inner, "note_missing", None)
        if note is not None:
            note(table, key)


class CompiledGraph:
    """
    Общее ядро скомпилированного графа одного процесса (материал, поле фона/окружения): узлы и их
    уровни (обход под экспонентой глубины), читаемые ключи, кеш значений по уровню (константа —
    раз на процесс, объект/грань — раз на объект/грань, точка — без кеша). Одно вычисление на все
    виды графов (DRY), различаются только корни и сборка результата.
    """
    __slots__ = ("levels", "reads", "_cache", "_ctx", "nodes", "_level")

    def __init__(self, roots, h, tables):
        self._ctx = _Ctx(h, tables)
        memo = {}
        nodes = {}
        h.stress()
        for r in roots:
            self._walk(r, h, memo, nodes)
        h.stress_amount(len(nodes))
        self.nodes = nodes
        self.levels = memo
        reads = set()
        for nd in nodes:
            reads.update(nd.own_reads())
        self.reads = reads
        self._cache = {}
        self._level = max(memo[nd] for nd in roots)
        # константные корни — один раз, сразу (битый вход падает при компиляции, не в пикселе)
        for nd in roots:
            if memo[nd] == CONST:
                self._value(nd)

    def _walk(self, node, h, memo, nodes):
        # ключи — САМИ узлы (тождество объекта), не id(): скомпилированный граф уходит в
        # процессы-воркеры, и словари по id() там указывали бы на чужие объекты
        if node in nodes:
            return memo[node]
        with h.descend():
            lvl = node.own_level
            for c in node.inputs.values():
                cl = self._walk(c, h, memo, nodes)
                if cl > lvl:
                    lvl = cl
        memo[node] = lvl
        nodes[node] = True
        return lvl

    def _value(self, node):
        lvl = self.levels[node]
        ctx = self._ctx
        if lvl == CONST:
            key = (node,)
        elif lvl == OBJECT:
            key = (node, ctx.object)
        elif lvl == FACE:
            key = (node, ctx.object, ctx.face)
        else:
            key = None
        if key is not None:
            got = self._cache.get(key, _MISS)
            if got is not _MISS:
                return got
        vals = {n: self._value(c) for n, c in node.inputs.items()}
        v = node.compute(ctx, vals)
        if key is not None:
            if lvl != CONST and ctx.h is not None:
                ctx.h.charge(_CACHE_ENTRY_BYTES)       # кеш растёт с числом объектов/граней (письмо канона К11)
            self._cache[key] = v
        return v

    def bind(self, h):
        """Существо ПРОЦЕССА, который вычисляет граф (воркер тайла рендера — свой субзверь)."""
        self._ctx.h = h

    def _enter(self, point):
        ctx = self._ctx
        ctx.inner = point
        ctx.object = getattr(point, "object", None)
        ctx.face = getattr(point, "face", None)
        lvl = self._level
        if lvl == CONST:
            return ("result",)
        if lvl == OBJECT:
            return ("result", ctx.object)
        if lvl == FACE:
            return ("result", ctx.object, ctx.face)
        return None


class CompiledMaterial(CompiledGraph):
    """
    Скомпилированный материал одного процесса рендера. `evaluate(ctx)` → MaterialResult;
    `reads` — ключи, которые читает граф (дозаполнитель записи заполнит только их, АРХ §4).
    `alpha_mode`/`alpha_cutoff` — режим прозрачности материала (исполняет `render/cutout.py`).
    """
    __slots__ = ("name", "outputs", "alpha_mode", "alpha_cutoff", "may_transmit", "may_matte")

    def __init__(self, name, outputs, h, tables, alpha_mode="OPAQUE", alpha_cutoff=0.5):
        self.name = name
        self.outputs = outputs
        self.alpha_mode = alpha_mode
        self.alpha_cutoff = alpha_cutoff
        CompiledGraph.__init__(self, list(outputs.values()), h, tables)
        # может ли поверхность пропускать (узел с пропусканием в поддереве `surface`)
        self.may_transmit = _any_transmits(outputs["surface"], set())
        # может ли материал быть Matte/Shadow (выход `matte` — не константа «нет»)
        mn = outputs["matte"]
        self.may_matte = not (isinstance(mn, Const) and not mn.value)

    @property
    def surface_const(self):
        """Лепесток-константа поверхности (уровень CONST) или None — поле."""
        node = self.outputs["surface"]
        if self.levels[node] != CONST:
            return None
        return self._value(node)

    def surface_at(self, point):
        """Только выход `surface` в точке (существование фрагмента стекла, АРХ_РЕНДЕРЕРЫ §5.1)."""
        self._enter(point)
        v = self._value(self.outputs["surface"])
        self._ctx.inner = None
        return v

    @property
    def emission_const(self):
        """Излучение-константа материала (уровень CONST, RGB) или None — поле."""
        node = self.outputs["emission"]
        if self.levels[node] != CONST:
            return None
        v = self._value(node)
        return tuple(float(c) for c in v) if isinstance(v, (tuple, list)) else (float(v),) * 3

    @property
    def opacity_const(self):
        """Непрозрачность-константа материала (уровень CONST) или None — поле."""
        node = self.outputs["opacity"]
        if self.levels[node] != CONST:
            return None
        return float(_scalar(self._value(node)))

    def opacity_at(self, point):
        """Только выход `opacity` в точке (существование фрагмента, АРХ_РЕНДЕРЕРЫ §6.1) — тот же
        кеш по уровням, без остальных выходов."""
        self._enter(point)
        v = self._value(self.outputs["opacity"])
        self._ctx.inner = None
        return float(_scalar(v))

    def evaluate(self, point):
        """Выходы материала в точке. `point` — протокол: object, face, attr(), note_missing().
        Весь результат кешируется на уровне самого «точечного» выхода — тот же кеш по уровню,
        что у узлов (константный материал — один объект результата на процесс)."""
        rkey = self._enter(point)
        ctx = self._ctx
        if rkey is not None:
            got = self._cache.get(rkey)
            if got is not None:
                ctx.inner = None
                return got
        res = MaterialResult()
        out = self.outputs
        res.surface = self._value(out["surface"])
        res.emission = self._value(out["emission"])
        res.opacity = self._value(out["opacity"])
        res.normal = self._value(out["normal"])
        res.medium = self._value(out["medium"])
        res.thin_walled = self._value(out["thin_walled"])
        res.priority = self._value(out["priority"])
        res.cut = self.alpha_mode != "OPAQUE"
        # Matte/Shadow (АРХ_РЕНДЕРЕРЫ §6а): выходы — как любые, флаги — bool, доля бликов — число
        res.matte = bool(self._value(out["matte"]))
        res.matte_shadows = bool(self._value(out["matte_shadows"]))
        res.matte_reflect = float(_scalar(self._value(out["matte_reflect"])))
        res.matte_opaque_alpha = bool(self._value(out["matte_opaque_alpha"]))
        res.matte_shadow_color = _rgb(self._value(out["matte_shadow_color"]))
        res.matte_shadow_alpha = bool(self._value(out["matte_shadow_alpha"]))
        ctx.inner = None
        if rkey is not None:
            if len(rkey) > 1 and ctx.h is not None:
                ctx.h.charge(_CACHE_ENTRY_BYTES)
            self._cache[rkey] = res
        return res


class CompiledField(CompiledGraph):
    """Скомпилированное ПОЛЕ (фон, окружение — АРХ §22.6): значение одного узла в точке (попадание
    или промах) тем же вычислением по уровням, что у материала; константное поле — одно значение
    на процесс."""
    __slots__ = ("node",)

    def __init__(self, node, h, tables=None):
        self.node = node
        CompiledGraph.__init__(self, [node], h, tables)

    @property
    def is_const(self):
        return self._level == CONST

    def evaluate(self, point):
        self._enter(point)
        v = self._value(self.node)
        self._ctx.inner = None
        return v


_MISS = object()
#: оценка байт одной записи кеша значений (ключ-кортеж, значение, слот словаря) — кортизол
_CACHE_ENTRY_BYTES = 160

#: выходы корня материала и их умолчания (АРХ §6.1)
OUTPUTS = ("surface", "emission", "opacity", "normal", "medium", "thin_walled", "priority",
           "matte", "matte_shadows", "matte_reflect", "matte_opaque_alpha", "matte_shadow_color",
           "matte_shadow_alpha")

#: выходы видимости Matte/Shadow (АРХ_РЕНДЕРЕРЫ §6а.1) — их сохраняет подмена `KEEP_VISIBILITY`
MATTE_OUTPUTS = OUTPUTS[7:]


def default_outputs():
    return {
        "surface": DiffuseNode(Const((0.8, 0.8, 0.8))),
        "emission": Const((0.0, 0.0, 0.0)),
        "opacity": Const(1.0),
        "normal": Const(None),
        "medium": Const(None),
        "thin_walled": Const(True),
        "priority": Const(0),
        "matte": Const(False),
        "matte_shadows": Const(True),
        "matte_reflect": Const(0.0),
        "matte_opaque_alpha": Const(False),
        "matte_shadow_color": Const((0.0, 0.0, 0.0)),
        "matte_shadow_alpha": Const(True),
    }


class _PointUV:
    """Точка для прежнего `resolve(u, v)`: только ключ `uv`."""
    __slots__ = ("uv", "object", "face")

    def __init__(self, u, v):
        self.uv = (u, v)
        self.object = None
        self.face = None

    def attr(self, table, key):
        if table == "vertex" and key == "uv":
            return self.uv, True
        return None, False


def evaluate_field(node, point, h=None):
    """Вычислить ПОЛЕ (не замыкание) в точке без компиляции — для прежнего API `resolve`."""
    h = _builder_h(h)
    ctx = _Ctx(h, None)
    ctx.inner = point
    ctx.object = getattr(point, "object", None)
    ctx.face = getattr(point, "face", None)

    memo = {}

    def ev(nd):
        h.stress()
        if nd in memo:
            return memo[nd]
        h.charge(256 + 64 * len(nd.inputs))
        with h.descend():
            for method in getattr(nd, "point_inputs", ()):
                if not callable(getattr(point, method, None)):
                    raise MalformedError("%s requires %s from a surface or camera sample; UV alone is insufficient"
                                         % (type(nd).__name__, method))
            for table, key in nd.own_reads():
                if isinstance(point, _PointUV) and (table, key) != ("vertex", "uv"):
                    raise MalformedError("UV sample lacks %s.%s" % (table, key))
            value = nd.compute(ctx, {n: ev(c) for n, c in nd.inputs.items()})
        memo[nd] = value
        return value

    return ev(node)
