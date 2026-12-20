# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.modifiers — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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
import weakref

from ..cad.sampling import _brep_to_mesh, body_geometry
from ..core.constants import (KIND_BODY, KIND_MESH, KIND_POLY, KIND_SPLINE, Payload, StackItem)
from ..core.errors import (Micro3DError, CODE_CONVERTED_DOWN, CODE_DISABLED, CODE_FEATURE_AFTER_DOWNGRADE, CODE_KIND_MISMATCH, CODE_NOT_IMPLEMENTED, Diag, MalformedError, StackError, StackWarning, UnsupportedError)
from ..core.limits import (Homeostasis, _Block, _builder_h)
from ..core.linalg import (_rotate_about_axis)
from ..mesh.geometry import (Mesh, PolyMesh, auto_smooth, mesh_to_poly)
from ..mesh.shading import shading_key
from ..mesh.polyops import (BevelEdges, select_edges_by_angle)
from .entity import (MeshFacade, SceneObject, _op_replace_payload, is_geometry)
from .primitives.base import (GeneratedObject)


def _payload_kind_of(obj):
    """Kind существующего объекта — для базы стека и для входа."""
    tn = type(obj).__name__
    if tn == "PolyMesh":
        return KIND_POLY
    if tn == "BRep":
        return KIND_BODY
    if tn in ("Spline", "Spline3", "NurbsCurve"):
        return KIND_SPLINE
    return KIND_MESH


def _convert_body_to_poly(payload, h=None):
    return Payload(KIND_POLY, body_geometry(payload.data, h, poly=True))


def _convert_body_to_mesh(payload, h=None):
    return Payload(KIND_MESH, body_geometry(payload.data, h))


def _convert_mesh_to_poly(payload, h=None):
    return Payload(KIND_POLY, mesh_to_poly(_builder_h(h), payload.data))


def _convert_poly_to_mesh(payload, h=None):
    """POLY → MESH: существующий путь."""
    pm = payload.data
    return Payload(KIND_MESH, pm.to_mesh(h) if hasattr(pm, "to_mesh") else pm)


# Таблица конвертеров, зашитая в стек (ТЗ §1.3). Только «вниз»; «вверх» — НИКОГДА
# автоматически (MESH/POLY → BODY только явным ToBody).
CONVERTERS = {
    (KIND_BODY, KIND_MESH): _convert_body_to_mesh,
    (KIND_MESH, KIND_POLY): _convert_mesh_to_poly,
    (KIND_BODY, KIND_POLY): _convert_body_to_poly,
    (KIND_POLY, KIND_MESH): _convert_poly_to_mesh,
}


# Порядок «вниз» — для поиска ближайшего принимаемого типа.
_DOWNCHAIN = (KIND_BODY, KIND_POLY, KIND_MESH)


def _downgrade_path(from_kind, accepts):
    """Цепочка конвертеров от from_kind до ближайшего принимаемого типа (только вниз).
    Возвращает список ключей CONVERTERS либо None, если пути нет."""
    if from_kind not in _DOWNCHAIN:
        return None
    i = _DOWNCHAIN.index(from_kind)
    path = []
    cur = from_kind
    for j in range(i + 1, len(_DOWNCHAIN)):
        nxt = _DOWNCHAIN[j]
        key = (cur, nxt)
        if key not in CONVERTERS:
            return None
        path.append(key)
        cur = nxt
        if cur in accepts:
            return [(from_kind, cur)] if (from_kind, cur) in CONVERTERS else path
    return None


class Modifier:
    """База модификатора. Наследник реализует apply(h, mesh) → Mesh."""
    persist_set = ("enabled",)              # m3d: выключенный модификатор — выключен и после загрузки
    __slots__ = ("enabled", "_rev")
    type_name = "modifier"

    def __init__(self):
        object.__setattr__(self, "enabled", True)
        object.__setattr__(self, "_rev", 0)

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)
        if not name.startswith("_"):
            object.__setattr__(self, "_rev", self._rev + 1)   # кэш стека протух

    def apply(self, h, mesh):
        raise UnsupportedError("%s does not implement apply()" % type(self).__name__,
                               code=CODE_NOT_IMPLEMENTED)

    def __repr__(self):
        return "%s(%s)" % (type(self).__name__, "on" if self.enabled else "OFF")


class AutoSmooth(Modifier):
    """Автосглаживание (кнопка Auto Smooth). НАЗНАЧАЕТ группы по двугранному углу."""
    persist = ("angle",)  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("angle",)
    type_name = "auto_smooth"

    def __init__(self, angle=45.0):
        super().__init__()
        self.angle = float(angle)

    def apply(self, h, mesh):
        return auto_smooth(h, mesh, self.angle)


class BevelModifier(Modifier):
    """
    Снять фаску со всех рёбер острее порога — БЕЗ ручного выделения (как Bevel-модификатор
    Blender). Авто-выделяет рёбра по двугранному углу (select_edges_by_angle) и беветит
    (BevelEdges). Недеструктивно: живёт в стеке, amount/angle крутятся.

    Требует PolyMesh (bevel работает на half-edge). Если в стеке пришёл Mesh (редко —
    обычно база poly) — конвертируется в poly через mesh_to_poly (эвристика граней).
    """
    persist = ("amount", "angle")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("amount", "angle")
    type_name = "bevel"

    def __init__(self, amount=0.1, angle=30.0):
        super().__init__()
        self.amount = float(amount)
        self.angle = float(angle)

    def apply(self, h, mesh):
        pm = mesh if isinstance(mesh, PolyMesh) else mesh_to_poly(h, mesh)
        sel = select_edges_by_angle(pm, self.angle, h)
        if len(sel) == 0:
            return pm                              # нет острых рёбер — нечего беветить
        new_pm, _new_sel = BevelEdges(self.amount).apply(h, pm, sel)
        return new_pm


class _Deformer(Modifier):
    """
    База деформаторов: ось (гизмо) + перпендикулярное направление.
    Точка раскладывается на (a вдоль оси, d вдоль направления, w — третья).
    Наследник реализует `_map(a, d, w, lo, hi)` → новая тройка.
    """
    __slots__ = ("axis", "direction")

    def __init__(self, axis=None, direction=0.0):
        super().__init__()
        self.axis = axis
        self.direction = float(direction)

    def _frame(self, axes=None):
        """(ось, направление, третья). `axis=None` (умолчание) — вертикаль сцены (АРХ_ОСИ §3): канонический
        базис оси «y», повёрнутый осями сцены; явная ось — буквально."""
        if self.axis is None:
            A, D, W = _Deformer._basis(self, "y")
            if axes is not None and not axes.identity:
                A, D, W = axes.vector(A), axes.vector(D), axes.vector(W)
            return A, D, W
        return _Deformer._basis(self, self.axis)

    def _basis(self, axis):
        A = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}.get(axis)
        if A is None:
            raise MalformedError("axis ∈ ('x','y','z') or None (scene vertical)")
        ref = (0.0, 0.0, 1.0) if abs(A[2]) < 0.9 else (1.0, 0.0, 0.0)
        d0 = (A[1]*ref[2] - A[2]*ref[1], A[2]*ref[0] - A[0]*ref[2], A[0]*ref[1] - A[1]*ref[0])
        L = math.sqrt(sum(c*c for c in d0)) or 1.0
        d0 = (d0[0]/L, d0[1]/L, d0[2]/L)
        D = _rotate_about_axis(d0, (0.0, 0.0, 0.0), A, math.radians(self.direction))
        W = (A[1]*D[2] - A[2]*D[1], A[2]*D[0] - A[0]*D[2], A[0]*D[1] - A[1]*D[0])
        return A, D, W

    def _map(self, a, d, w, lo, hi):
        raise UnsupportedError("the deformer does not implement _map()")

    def apply(self, h, geom, axes=None):
        """Деформатор двигает ВЕРШИНЫ, топология цела → работает на ЛЮБОЙ геометрии
        (poly или mesh, Mesh — частный случай Poly). Считает новые позиции по _map,
        возвращает geom.with_positions(...) — ТОТ ЖЕ тип сохраняется, нормали сбросятся. `axes` — оси сцены
        стека (умолчание оси — вертикаль)."""
        A, D, W = self._frame(axes)
        vc = geom.vertex_count; pos = geom.positions
        h.stress()
        h.stress_amount(vc / 128.0)
        h.bits_cost(vc, 30); h.charge(vc * 3 * 4)
        aa = [pos[i*3]*A[0] + pos[i*3+1]*A[1] + pos[i*3+2]*A[2] for i in range(vc)]
        lo = min(aa) if aa else 0.0
        hi = max(aa) if aa else 0.0
        out = h.alloc_array("f", vc * 3)
        for i in range(vc):
            x, y, z = pos[i*3], pos[i*3+1], pos[i*3+2]
            a = aa[i]
            d = x*D[0] + y*D[1] + z*D[2]
            w = x*W[0] + y*W[1] + z*W[2]
            a2, d2, w2 = self._map(a, d, w, lo, hi)
            out[i*3]   = a2*A[0] + d2*D[0] + w2*W[0]
            out[i*3+1] = a2*A[1] + d2*D[1] + w2*W[1]
            out[i*3+2] = a2*A[2] + d2*D[2] + w2*W[2]
        return geom.with_positions(out, h)


class Bend(_Deformer):
    """
    Изгиб (3ds Max Bend): ось объекта загибается в дугу. Длина по оси СОХРАНЯЕТСЯ
    (точка на расстоянии a от центра ложится на дугу той же длины).
    """
    persist = ("angle", "axis", "direction")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("angle",)
    type_name = "bend"

    def __init__(self, angle=0.0, axis=None, direction=0.0):
        super().__init__(axis, direction)
        self.angle = float(angle)

    def _map(self, a, d, w, lo, hi):
        th = math.radians(self.angle)
        if abs(th) < 1e-12 or hi - lo < 1e-12:
            return a, d, w                       # без изгиба — тождество
        L = hi - lo
        k = th / L                               # кривизна
        R = 1.0 / k
        ac = 0.5 * (lo + hi)
        t = (a - ac) * k                         # угол дуги
        r = R - d
        return r * math.sin(t), R - r * math.cos(t), w


class Twist(_Deformer):
    """Закрутка (3ds Max Twist): поворот вокруг оси, растущий вдоль неё."""
    persist = ("angle", "axis", "direction")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("angle",)
    type_name = "twist"

    def __init__(self, angle=0.0, axis=None, direction=0.0):
        super().__init__(axis, direction)
        self.angle = float(angle)

    def _map(self, a, d, w, lo, hi):
        if hi - lo < 1e-12:
            return a, d, w
        t = (a - lo) / (hi - lo)
        th = math.radians(self.angle) * t
        c, s = math.cos(th), math.sin(th)
        return a, d*c - w*s, d*s + w*c


class Taper(_Deformer):
    """Сужение (3ds Max Taper): поперечный масштаб растёт линейно вдоль оси."""
    persist = ("amount", "axis", "direction")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("amount",)
    type_name = "taper"

    def __init__(self, amount=0.0, axis=None, direction=0.0):
        super().__init__(axis, direction)
        self.amount = float(amount)

    def _map(self, a, d, w, lo, hi):
        if hi - lo < 1e-12:
            return a, d, w
        t = (a - lo) / (hi - lo)
        s = 1.0 + self.amount * t
        return a, d * s, w * s


def _dependency_key(root, h, dependencies=None):
    """Snapshot the declared construction inputs, including nested scene stacks.

    A callback or unversioned external body can change between two reads.
    In that case the result must be recomputed. Never compare live containers
    retained by reference with their current (already mutated) contents.
    """
    active = set()
    cacheable = True

    def field(value, name):
        # A feature may certify an immutable constructor argument by a
        # lifetime token. Mutable fields always get a structural snapshot.
        frozen = getattr(type(value), "_frozen_dependency", None)
        if frozen is not None and isinstance(value, StackItem):
            token = frozen(value, name, h)
            if token is not None:
                return token
        return snapshot(getattr(value, name))

    def snapshot(value):
        nonlocal cacheable
        if value is None or type(value) in (str, int, float, bool, bytes):
            return value
        key = id(value)
        if key in active:
            raise UnsupportedError("cyclic construction dependency", code="STACK_CYCLE",
                                   hint="use an independent source body for the operation")
        with h.descend():
            h.charge(192)
            active.add(key)
            try:
                if dependencies is not None and value is not root and hasattr(value, "_residency"):
                    dependencies[value._residency] = None
                if isinstance(value, ModifiedObject):
                    return (id(value.base), snapshot(value.base), snapshot(value.stack),
                            value.strict, value.auto_normals, value._axes)
                if isinstance(value, (tuple, list, dict)):
                    h.stress_amount(len(value) / 32)
                    h.charge(len(value) * (96 if isinstance(value, dict) else 16))
                    if isinstance(value, dict):
                        return tuple((snapshot(k), snapshot(v)) for k, v in value.items())
                    return tuple(snapshot(item) for item in value)
                if getattr(value, "type_name", None) == "multi" and hasattr(value, "bodies"):
                    return key, snapshot(value.bodies)
                if isinstance(value, GeneratedObject):
                    return key, value._rev, value._axes
                if isinstance(value, (Mesh, PolyMesh)):
                    # Kernel geometry uses replacement for edits (with_positions etc.).
                    return key, shading_key(h, value)
                if isinstance(value, (Modifier, StackItem)) and not value.enabled:
                    return key, False
                fields = getattr(value, "persist", None)
                if isinstance(fields, tuple):
                    h.charge(len(fields) * 16)
                    return (type(value), key if isinstance(value, StackItem) else None,
                            getattr(value, "_rev", None),
                            tuple(field(value, name) for name in fields))
                if isinstance(value, Modifier):
                    return key, value._rev
                # Selectors persist a dictionary and a chain of other selectors.
                if hasattr(value, "crit") and hasattr(value, "_ops"):
                    return type(value), snapshot(value.crit), snapshot(value._ops)
                cacheable = False
                return None
            finally:
                active.remove(key)

    with h.scope():
        h.stress()
        start = h.live_bytes
        state = snapshot(root)
        size = h.live_bytes - start
    return (state if cacheable else None), size


class _Residency:
    """One evaluated stack, possibly shared by nodes and Boolean histories.

    Scene membership is independent of the lifetime of a particular process.
    A scene counts a cache once, including when a removed tool is still a
    dependency. Only size identities and weak links survive the process.
    """
    __slots__ = ("scenes", "blocks", "dependencies")

    def __init__(self):
        self.scenes = weakref.WeakKeyDictionary()
        self.blocks = ()
        self.dependencies = ()

    @property
    def size(self):
        return sum(b.size for blocks in self.blocks for b in blocks)

    def _paid(self, h):
        # The process inherited these bytes from its scene at entry.
        for blocks in self.blocks:
            h._retain(blocks, prepaid=sum(b.size for b in blocks), cache=True)

    def link(self, scene, h, step):
        old = self.scenes.get(scene, 0)
        new = old + step
        assert new >= 0
        delta = (bool(new) - bool(old)) * self.size

        def assign(n, change):
            if n:
                self.scenes[scene] = n
            else:
                self.scenes.pop(scene, None)
            scene._live_bytes += change

        if old == 0:
            for blocks in self.blocks:
                h._retain(blocks, cache=True)
        elif new == 0:
            self._paid(h)
            for blocks in self.blocks:
                h._retain((), blocks, cache=True)
        h._on_rollback(lambda: assign(old, -delta))
        assign(new, delta)
        if bool(old) != bool(new):
            for dependency in self.dependencies:
                dependency.link(scene, h, step)

    def rebuild(self, h, owner, root, evaluate, fields):
        dependencies = {}
        key, size = _dependency_key(root, h, dependencies)
        if key is not None and owner._key == key and owner._mesh is not None:
            return owner._mesh
        previous = tuple(getattr(owner, name) for name in fields)

        def restore():
            for field, value in zip(fields, previous):
                object.__setattr__(owner, field, value)

        with h.transaction():
            h._on_rollback(restore)
            with h._evaluation():
                mesh = evaluate(h, key, size)
                body = getattr(owner, "_cad_body", None)
                brep = body.brep if body is not None else None
                if brep is not None and not brep._storage:
                    brep._storage = brep._boundary_storage()
                buffers = sum(len(a) * a.itemsize for a in mesh._kernel_buffers())
                cache = _Block(buffers + (size if key is not None else 0) +
                               512 + 256 * len(getattr(owner, "_diags", ())))
            self.replace(h, cache, brep, dependencies)
            return mesh

    def replace(self, h, cache, brep, dependencies):
        old, before = self.blocks, self.dependencies
        current = ((cache,),) + ((brep._storage,) if brep is not None else ())
        deps = tuple(dependencies)
        scenes = tuple(self.scenes)
        if any(s._active_h is h for s in scenes):
            self._paid(h)
        for blocks in current:
            h._retain(blocks, cache=True)
        for blocks in old:
            h._retain((), blocks, cache=True)
        for scene in scenes:
            previous = set(before)
            for d in deps:
                if d not in previous:
                    d.link(scene, h, 1)
            for d in before:
                if d not in dependencies:
                    d.link(scene, h, -1)
        change = sum(b.size for group in current for b in group) - self.size

        def assign(blocks, links, delta):
            self.blocks, self.dependencies = blocks, links
            for scene in scenes:
                scene._live_bytes += delta

        h._on_rollback(lambda: assign(old, before, -change))
        assign(current, deps, change)


class ModifiedObject(MeshFacade, SceneObject):
    """
    Объект со СТЕКОМ модификаторов (3ds Max Modifier Stack).
    Внизу — базовый объект (генератор или меш), у него живы параметры.
    Модификаторы применяются снизу вверх; нормали считаются В КОНЦЕ, по группам.
    Кэш протухает, если сменился меш базы или параметр любого модификатора.
    """
    persist = ("base", "stack")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("base", "stack", "_mesh", "_key", "_diags", "strict", "_cad_body", "_axes", "_evaluating")
    type_name = "modified"
    auto_normals = True

    def __init__(self, base, stack=None):
        super().__init__()
        if not is_geometry(base):
            raise MalformedError("ModifiedObject: the base does not provide triangles")
        object.__setattr__(self, "base", base)
        object.__setattr__(self, "stack", list(stack) if stack else [])
        object.__setattr__(self, "_evaluating", False)
        object.__setattr__(self, "_mesh", None)
        object.__setattr__(self, "_key", None)
        object.__setattr__(self, "_diags", [])
        object.__setattr__(self, "strict", False)
        object.__setattr__(self, "_cad_body", None)
        object.__setattr__(self, "_axes", None)          # оси сцены (АРХ_ОСИ): база и умолчания деформаторов

    def on_added(self, scene, node):
        """Стек вычисляется при входе в сцену (запасом сцены): его ошибки — здесь, а не в рендере."""
        self.on_axes(scene.axes)
        self._mesh_in(scene._active_h)

    def on_axes(self, axes, owner=False):
        """Оси сцены (АРХ_ОСИ): базе (генератор «стоит» по вертикали) и умолчаниям деформаторов."""
        hook = getattr(self.base, "on_axes", None)
        if hook is not None:
            hook(axes, owner)
        if axes.identity and self._axes is None:
            return
        if axes != self._axes:
            object.__setattr__(self, "_axes", axes)
            object.__setattr__(self, "_key", None)

    def stack_report(self, *, h=None):
        """Отчёт последнего вычисления стека (ТЗ §1.4): список Diag.
        Правило нуля молчания: элемент, не сделавший то, что просили, обязан оставить запись."""
        self._mesh_in(h)
        return list(self._diags)

    def body(self, *, h=None):
        """CAD body produced by this stack, or None if the output is a mesh."""
        return self._body_in(h)

    def _body_in(self, h):
        self._mesh_in(h)
        return self._cad_body

    def add(self, mod):
        """Положить элемент НАВЕРХ стека (как в Максе). Принимает и Modifier (меш-домен),
        и StackItem (типизированный контракт §1.2 — CAD-фичи и универсальные операции)."""
        if not isinstance(mod, (Modifier, StackItem)):
            raise MalformedError("a stack takes a Modifier or a StackItem")
        self.stack.append(mod)
        object.__setattr__(self, "_key", None)
        return self

    def invalidate(self):
        object.__setattr__(self, "_key", None)

    def _base_geometry(self, h):
        """Базовая геометрия — В СВОЁМ типе (poly или mesh). Деформаторы сохранят тип.

        База, умеющая отдать готовый `Payload` (CAD-тело), возвращает его как есть — так
        `CADBody` встраивается в существующий цикл стека без второго класса (Fable #8)."""
        b = self.base
        if hasattr(b, "payload"):
            return b.payload(h)
        if isinstance(b, (Mesh, PolyMesh)):
            return b
        if isinstance(b, (GeneratedObject, ModifiedObject)):
            return b._mesh_in(h)                       # у GeneratedObject это poly ИЛИ mesh
        # прочая геометрия без родного меша → через триангуляцию (Mesh как частный случай)
        g = b.provide(["triangles", "positions"], h)
        return Mesh(g["positions"], len(g["positions"]) // 3,
                    g["triangles"], len(g["triangles"]) // 3)

    @property
    def mesh(self):
        """Меш стека (кэш по состоянию базы и элементов). Вне процесса — своё существо (§8)."""
        return self._mesh_in(None)

    def _check_output(self, body, mesh, diags, h):
        """Return the candidate or a diagnostic preview for an incomplete history."""
        return mesh

    def _mesh_in(self, h):
        """Меш стека существом вызывающего процесса `h` (запас сцены; письмо канона К10)."""
        h = _builder_h(h)
        if self._evaluating:
            raise UnsupportedError("recursive stack evaluation", code="STACK_CYCLE",
                                   hint="check the source of the computed operand")
        key, size = _dependency_key(self, h)
        return self._mesh_for_key(h, key, size)

    def _mesh_for_key(self, h, key, size):
        if key is not None and self._key == key and self._mesh is not None:
            return self._mesh
        if key is not None:
            h.charge(size)
        with h.descend():
            object.__setattr__(self, "_evaluating", True)
            try:
                return self._evaluate(h, key)
            finally:
                object.__setattr__(self, "_evaluating", False)

    def _evaluate(self, h, key):
        bm = self._base_geometry(h)
        payload = bm if isinstance(bm, Payload) else Payload(_payload_kind_of(bm), bm)
        diags = []
        downgraded = False
        seen_warn = set()

        def _warn(item, code, message, hint):
            k = (id(item), code)
            if k in seen_warn:
                return
            seen_warn.add(k)
            _warnings.warn(str(Diag(item, "skipped", code, message, hint)),   # имя фичи и код (ТЗ_MVP М0)
                          StackWarning, stacklevel=2)

        for mod in self.stack:
            if not mod.enabled:
                diags.append(Diag(mod, "disabled", CODE_DISABLED, "the item is disabled"))
                continue
            accepts = getattr(mod, "accepts", None)
            if accepts is None:                      # старый модификатор без объявления
                accepts = frozenset((KIND_POLY, KIND_MESH))
            is_feature = KIND_BODY in accepts and KIND_MESH not in accepts
            if payload.kind not in accepts:
                if downgraded and is_feature:
                    msg = "%s: the body was downgraded to %s lower in the stack, the CAD operation does not apply" % (
                        type(mod).__name__, payload.kind)
                    hint = "move the Feature BELOW the conversion or remove the downgrading modifier"
                    diags.append(Diag(mod, "skipped", CODE_FEATURE_AFTER_DOWNGRADE, msg, hint))
                    _warn(mod, CODE_FEATURE_AFTER_DOWNGRADE, msg, hint)
                    if getattr(self, "strict", False):
                        raise StackError(msg, code=CODE_FEATURE_AFTER_DOWNGRADE, hint=hint)
                    continue
                path = _downgrade_path(payload.kind, accepts)
                if path is None:
                    msg = "%s: input is %s, accepts %s" % (
                        type(mod).__name__, payload.kind, "|".join(sorted(accepts)))
                    hint = ('there is no "up" converter; convert the input explicitly (ToBody/ToPoly) or reorder the item')
                    diags.append(Diag(mod, "skipped", CODE_KIND_MISMATCH, msg, hint))
                    _warn(mod, CODE_KIND_MISMATCH, msg, hint)
                    if getattr(self, "strict", False):
                        raise StackError(msg, code=CODE_KIND_MISMATCH, hint=hint)
                    continue
                src = payload.kind
                for conversion in path:
                    payload = CONVERTERS[conversion](payload, h)
                downgraded = True
                msg = "%s: input converted %s→%s" % (type(mod).__name__, src, payload.kind)
                hint = ("down-conversion is irreversible: CAD operations higher in the stack will be skipped; use ToPoly to "
                        "be explicit")
                diags.append(Diag(mod, "converted", CODE_CONVERTED_DOWN, msg, hint))
                _warn(mod, CODE_CONVERTED_DOWN, msg, hint)
            try:
                conv = getattr(mod, "converts_to", None)
                if conv is not None and (payload.kind, conv) in CONVERTERS:
                    # явное понижение (ToPoly) — ТЕМ ЖЕ конвертером, что автоконвертер: идентичность
                    # граней B-rep (имена из тегов) переходит в меш (закон когерентности, ТЗ_ДИАГНОСТИКА Д3)
                    source_kind = payload.kind
                    payload = CONVERTERS[(source_kind, conv)](payload, h)
                    downgraded = downgraded or source_kind == KIND_BODY
                elif hasattr(mod, "accepts"):
                    payload = mod.apply(h, payload)   # новый контракт: Payload → Payload
                else:
                    # АДАПТЕР: старая сигнатура apply(h, mesh) → Mesh. Тела существующих
                    # модификаторов не трогаются — распаковываем и запаковываем здесь.
                    out = mod.apply(h, payload.data, self._axes) if isinstance(mod, _Deformer) \
                        else mod.apply(h, payload.data)
                    payload = Payload(_payload_kind_of(out), out)
            except UnsupportedError as e:             # честный отказ ядра (ТЗ §1.4)
                if getattr(e, "code", None) == CODE_NOT_IMPLEMENTED:
                    raise                              # недоделанный класс — баг, не отказ
                msg = str(e) or "%s: the operation is not supported" % type(mod).__name__
                code = getattr(e, "code", None) or "UNSUPPORTED_GEOMETRY"
                hint = getattr(e, "hint", None)
                diags.append(Diag(mod, "skipped", code, msg, hint))
                _warn(mod, code, msg, hint)
                if getattr(self, "strict", False):
                    raise StackError(msg, code=code, hint=hint)
                continue
            except (Micro3DError, *h.interruption_errors):
                raise                                  # исключение либы — уже честное, наружу как есть
            except Exception as e:                     # noqa: BLE001 — граница стека (ТЗ_MVP М0)
                # непредвиденное внутри элемента — ошибка программы: не прячем, но наружу — только
                # исключение либы, с исходным типом и текстом (и причиной в __cause__)
                msg = "%s: internal error %s: %s" % (str(Diag(mod, "failed")), type(e).__name__, e)
                diags.append(Diag(mod, "failed", "INTERNAL", msg))
                object.__setattr__(self, "_diags", diags)
                raise StackError(msg, code="INTERNAL",
                                 hint="a library error, not an input error: report the text") from e
            diags.append(payload.notice or Diag(mod, "ok"))
            payload.notice = None
        msh = payload.data
        if payload.kind == KIND_BODY:                 # наружу стек отдаёт геометрию
            if hasattr(msh, "face_identities"):        # тело CAD: имена граней из тегов
                msh = _brep_to_mesh(msh.brep, h=h, identities=msh.face_identities())
            else:
                msh = _brep_to_mesh(msh.brep if hasattr(msh, "brep") else msh, h=h)
            msh = self._check_output(payload.data, msh, diags, h)
        object.__setattr__(self, "_diags", diags)
        object.__setattr__(self, "_cad_body", payload.data if payload.kind == KIND_BODY else None)
        object.__setattr__(self, "_mesh", msh)
        object.__setattr__(self, "_key", key)
        return msh

    # ——— делегирование, как у GeneratedObject ————————————————————————————
    def provides(self):
        return self.mesh.provides()

    def provide(self, kinds, h=None):
        return self._mesh_in(h if isinstance(h, Homeostasis) else None).provide(kinds, h)

    def describe(self):
        mods = "+".join(mm.type_name for mm in self.stack if mm.enabled)
        kind = "%s+%s" % (self.base.type_name, mods) if mods else self.base.type_name
        return "%s tris=%d verts=%d" % (kind, self.triangle_count, self.vertex_count)

    def __repr__(self):
        return "ModifiedObject(%r, [%s])" % (
            self.base, ", ".join(repr(m) for m in self.stack))


def _scene_add_modifier(self, node, mod):
    """
    Накинуть модификатор на узел (как перетащить его в стек в Максе).
    Если узел ещё не со стеком — оборачиваем его начинку в ModifiedObject.
    Базовый объект остаётся живым: его параметры можно менять и дальше.
    """
    # ПРОЦЕСС СЦЕНЫ (канон §8, §1): прежде при уже существующем стеке шло `p.add(mod)` мимо
    # всякого существа — флуд модификаторов на узел в цикле не стоил ничего (наблюдатель из
    # источника: «Scene.add_modifier — прошло БЕСПЛАТНО»). Вычисление стека платит отдельно, при
    # его вычислении; здесь — плата за сам запрос.
    with self._process():
        self.h.stress()                                # §1 пол + §2 упорство
        p = node.payload
        if isinstance(p, ModifiedObject):
            p.add(mod)
            return node
        mo = ModifiedObject(p, [mod])
        return _op_replace_payload(self, node, mo)
