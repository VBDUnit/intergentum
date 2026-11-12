# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.primitives.base — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ...core.errors import (GeometryWarning, MalformedError, UnsupportedError)
from ...core.limits import (Homeostasis, Representation, _builder_h)
from ...geom.surface import (PlaneSurface)
from ...mesh.faceid import (ensure_face_ids)
from ...mesh.geometry import (Mesh, PolyMesh, _poly_to_mesh, compute_normals, mesh_to_poly)
from ..entity import (MeshFacade, SceneObject)


# ─────────────────────────────────────────────────────────────────────────────
# СТАНДАРТНЫЕ ОБЪЕКТЫ (Этап 3): базовый класс генераторов.
#
# Дмитрий: «генерит алгоритмом точки, кеширует» + «не забудь сделать БАЗОВЫЙ класс
# у всех этих генерируемых примитивов чтобы обобщить механизмы кеширования».
#
# Устройство: параметры → ленивый меш-кэш → инвалидация при смене параметра.
# ТОТ ЖЕ паттерн, что у CAD («дерево построения + кеш геометрии»): один паттерн на оба.
#
# Стандартный объект — БРАТ меша, а не наследник (дерево Дмитрия). provide() он
# делегирует своему кэш-мешу; свойства positions/indices/... тоже (чтобы экспортёры,
# читающие меш напрямую, работали с примитивом без правок).
# ─────────────────────────────────────────────────────────────────────────────

class GeneratedObject(MeshFacade, SceneObject):
    """
    База стандартных объектов: сфера, цилиндр, конус, тор, чайник, текст…
    Наследник объявляет свои ПАРАМЕТРЫ в __slots__ и реализует `_build(h)`,
    возвращающий (positions, indices). Всё остальное — здесь.

    Смена любого публичного параметра (имя без «_») автоматически помечает кэш
    протухшим (`_geom_dirty`), и следующий запрос геометрии пересчитает меш.
    """
    persist_set = ("representation",)       # m3d: лицо генератора (POLY/MESH)
    dimensions = ()                         # размеры-длины наследника (АРХ_СЦЕНА_API §4)
    __slots__ = ("_mesh", "_geom_dirty", "_rev", "representation", "_axes", "_users")
    type_name = "generated"
    #: считать нормали сразу при построении (в Максе примитив всегда с нормалями;
    #: группы уже расставлены, поэтому VNormal даст гладкое там, где гладко)
    auto_normals = True
    #: «стоит» ли генератор (АРХ_ОСИ §4.1): True — строит в канонической рамке («Y вверх») и поворачивается осями
    #: сцены; False — строит из координат пользователя, без поворота. Каждый лист объявляет СВОЁ (гейт test_axes_gen).
    upright = True

    def __init__(self):
        object.__setattr__(self, "_mesh", None)
        object.__setattr__(self, "_geom_dirty", True)
        object.__setattr__(self, "_rev", 0)
        object.__setattr__(self, "representation", Representation.POLY)   # дефолт POLY
        object.__setattr__(self, "_axes", None)          # оси сцены (АРХ_ОСИ §4.1): None — вне сцены, канон
        object.__setattr__(self, "_users", 0)            # сколько узлов держат объект (общий на две рамки — отказ)

    # ——— параметры: смена → кэш протух ————————————————————————————————————————
    def __setattr__(self, name, value):
        if name in type(self).dimensions and isinstance(value, (int, float)) and not isinstance(value, bool) \
                and value < 0:
            _warnings.warn(GeometryWarning(
                "%s.%s = %r: negative size — the geometry is mirrored, generators orient faces differently (check "
                "the normals)" % (type(self).__name__, name, value)), stacklevel=3)
        object.__setattr__(self, name, value)
        if not name.startswith("_"):
            object.__setattr__(self, "_mesh", None)
            object.__setattr__(self, "_geom_dirty", True)
            object.__setattr__(self, "_rev", getattr(self, "_rev", 0) + 1)  # стабильный сигнал

    def invalidate(self):
        """Явно пометить кэш протухшим (для CAD-подобных наследников)."""
        object.__setattr__(self, "_mesh", None)
        object.__setattr__(self, "_geom_dirty", True)
        object.__setattr__(self, "_rev", getattr(self, "_rev", 0) + 1)

    def _build(self, h):
        """Наследник обязан построить (positions, indices) или (positions, indices,
        smoothing) из своих параметров."""
        raise UnsupportedError("%s does not implement _build()" % type(self).__name__)

    @property
    def mesh(self):
        """Кэш-меш. Пересчитывается лениво, если параметры менялись. Вне процесса — своё существо
        построения (§8); изнутри процесса — `_mesh_in(h)`."""
        return self._mesh_in(None)

    def _mesh_in(self, h):
        """Кэш-меш, построенный существом вызывающего процесса `h` (запас сцены — `Scene(limits=…)`;
        письмо канона К10); None — своё существо построения."""
        if self._geom_dirty or self._mesh is None:
            if h is None:
                h = Homeostasis()                      # существо процесса построения
            built = self._build(h)
            if isinstance(built, PolyMesh):
                mesh = built                           # poly сам считает нормали по запросу
            elif isinstance(built, Mesh):
                mesh = built
                if self.auto_normals and mesh.channel("normal") is None:
                    mesh = compute_normals(h, mesh)    # по группам: гладко/гранёно
            else:                                      # сырьё (to_apex/Teapot): (pos, idx[, sm])
                if len(built) == 3:
                    pos, idx, sm = built
                else:
                    pos, idx = built; sm = None
                mesh = Mesh(pos, len(pos) // 3, idx, len(idx) // 3, smoothing=sm)
                if self.auto_normals and mesh.channel("normal") is None:
                    mesh = compute_normals(h, mesh)
            # представление (§11): MESH → треугольный Mesh, POLY/CAD → PolyMesh.
            # Централизовано здесь — примитивы строят своё родное, база приводит к repr.
            if self.representation == Representation.MESH and isinstance(mesh, PolyMesh):
                mesh = _poly_to_mesh(mesh, h)          # Mesh = частный случай Poly
            ax = self._axes
            if ax is not None and not ax.identity and self.upright:
                mesh = _oriented(mesh, ax, h)          # канон → оси сцены (АРХ_ОСИ §4.1), точно
            ensure_face_ids(mesh)                      # точка рождения идентичности (АРХ §23.2)
            object.__setattr__(self, "_mesh", mesh)
            object.__setattr__(self, "_geom_dirty", False)
        return self._mesh

    # ——— оси сцены (АРХ_ОСИ §4.1) ————————————————————————————————————————————
    def on_added(self, scene, node):
        super().on_added(scene, node)
        self.on_axes(scene.axes)
        object.__setattr__(self, "_users", self._users + 1)

    def on_removed(self, scene, node):
        super().on_removed(scene, node)
        object.__setattr__(self, "_users", max(0, self._users - 1))

    def on_axes(self, axes, owner=False):
        """Оси сцены сменились (добавление в сцену, замена начинки узла, `Scene.set_up` — `owner=True`): кэш протух,
        если поворот другой. Объект уже стоит в сцене с другими осями и это не смена осей самой сценой — отказ
        (общий объект на две рамки)."""
        cur = self._axes if self._axes is not None else axes.Y
        if self._users > 0 and cur != axes and not owner:
            raise UnsupportedError("%s already stands in a scene with axes %s — it cannot be added to a scene with axes %s (a shared "
                                   "object on two frames): remove it from the first one or take a copy" % (type(self).__name__, cur.name,
                                                                                            axes.name))
        if axes.identity and self._axes is None:
            return                                     # режим Y: ничего не трогаем (бит-в-бит прежний)
        if axes != self._axes:
            object.__setattr__(self, "_axes", axes)
            self.invalidate()

    # ——— объектная модель: делегируем кэш-мешу ————————————————————————————————
    def provides(self):
        return self.mesh.provides()

    def provide(self, what, context=None):
        return self._mesh_in(context if isinstance(context, Homeostasis) else None).provide(what, context)

    def describe(self):
        return "%s tris=%d verts=%d" % (self.type_name, self.triangle_count, self.vertex_count)

    def is_quadric_body(self):
        """Умеет ли тело отдать ТОЧНЫЕ квадрики (CAD_ЭПИК §11). База: нет (тесселируется).
        Квадрик-примитивы (Box/Cylinder/Sphere/Cone) переопределяют → True."""
        return False

    def _canon_quadrics(self, h=None):
        """Точные поверхности тела в КАНОНИЧЕСКОЙ рамке («Y вверх») или None (точных нет). Квадрик-примитивы
        переопределяют; поворот осями сцены — в `to_quadrics` (одно место)."""
        return None

    def to_quadrics(self, h=None):
        """
        Отдать поверхности тела для точного булеана (CAD_ЭПИК §11, capability). НЕ режим
        хранения — способ ОТДАТЬ точные поверхности. Квадрик-примитивы дают точные (`_canon_quadrics`,
        повёрнутые осями сцены); иначе ЧЕСТНАЯ ДЕГРАДАЦИЯ (C-3.4) — тесселяция в PlaneSurface по граням
        poly (не-квадрика: чайник/текст/TorusKnot; меш уже в осях сцены). Всегда работает.
        """
        q = self._canon_quadrics(h)
        if q is not None:
            ax = self._axes if self.upright else None
            return [s.axes_rotated(ax) for s in q]
        hh = _builder_h(h)
        pm = self.mesh
        if isinstance(pm, Mesh):
            pm = mesh_to_poly(hh, pm)
        out = []
        pos = pm.positions
        for f in range(pm.face_count):
            vs = pm.face_vertices(f)
            if len(vs) < 3:
                continue
            a = (pos[vs[0]*3], pos[vs[0]*3+1], pos[vs[0]*3+2])
            b = (pos[vs[1]*3], pos[vs[1]*3+1], pos[vs[1]*3+2])
            c = (pos[vs[2]*3], pos[vs[2]*3+1], pos[vs[2]*3+2])
            try:
                out.append(PlaneSurface.from_points(a, b, c))
            except MalformedError:
                continue                                # вырожденная грань — пропуск
        return out

    # ——— делегирование «кишок» меша (экспортёры PLY/OBJ читают их напрямую) ———

    def __repr__(self):
        return "%s(%s)" % (type(self).__name__,
                           "cache ready" if not self._geom_dirty else "cache stale")


def _oriented(mesh, ax, h):
    """Копия меша, повёрнутая осями сцены (АРХ_ОСИ §4.1): позиции и направленные каналы (`normal` — 3,
    `tangent` — xyz из 4, знак w — тот же). Знаковая перестановка — точно; топология, грани, углы, uv — те же."""
    pos = _array.array(mesh.positions.typecode, mesh.positions)
    ax.apply_flat(pos)
    out = mesh.with_positions(pos, h)
    for name in ("normal", "tangent"):
        c = mesh.channels.get(name)
        if c is None:
            continue
        comp, arr = c
        a = _array.array(arr.typecode, arr)
        ax.apply_flat(a, comp)
        out.channels[name] = (comp, a)
    return out
