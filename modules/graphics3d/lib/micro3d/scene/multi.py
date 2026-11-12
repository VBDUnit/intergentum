# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.multi — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.errors import (MalformedError)
from ..core.limits import (Homeostasis)
from ..materials.material import (DEFAULT_MATERIAL)
from ..mesh.table import (PropertyTable, concat_tables)
from ..mesh.faceid import (face_ids, salted_face_id)
from ..mesh.geometry import (Mesh, corner_column)
from .entity import (MeshFacade, SceneObject, _op_replace_payload, _node_kw, is_geometry)


class MultiObject(MeshFacade, SceneObject):
    """
    Контейнер нескольких тел (элементов). Сам — SceneObject: стоит в узле, имеет
    трансформ, отдаёт объединённую геометрию. Тела живут внутри и остаются живыми
    (у генератора-тела параметры можно менять — контейнер пересоберётся).

    Операции (как в Максе): add_body / remove_body — добавить/убрать элемент;
    attach — влить в контейнер ещё одно тело; explode — вернуть список тел обратно.
    """
    persist = ("bodies",)  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("bodies", "_mesh", "_key")
    type_name = "multi"
    auto_normals = False   # тела уже несут свои нормали/группы; не пересчитываем поверх

    def on_added(self, scene, node):
        """Тела контейнера вычисляются при входе в сцену (запасом сцены)."""
        self.on_axes(scene.axes)
        self._mesh_in(scene._active_h)

    def on_axes(self, axes, owner=False):
        """Оси сцены (АРХ_ОСИ) — телам контейнера (генератор «стоит» по вертикали, стек — умолчания)."""
        for b in self.bodies:
            hook = getattr(b, "on_axes", None)
            if hook is not None:
                hook(axes, owner)

    def __init__(self, bodies=None):
        super().__init__()
        bs = list(bodies) if bodies else []
        for b in bs:
            if not is_geometry(b):
                raise MalformedError("MultiObject: a body does not provide triangles")
        object.__setattr__(self, "bodies", bs)
        object.__setattr__(self, "_mesh", None)
        object.__setattr__(self, "_key", None)

    # ——— операции над элементами ————————————————————————————————————————————
    def add_body(self, body):
        """Добавить тело (элемент) в контейнер."""
        if not is_geometry(body):
            raise MalformedError("MultiObject: a body does not provide triangles")
        self.bodies.append(body)
        object.__setattr__(self, "_key", None)
        return self

    def remove_body(self, index):
        """Убрать тело по индексу; возвращает убранное тело (оно остаётся живым)."""
        b = self.bodies.pop(index)
        object.__setattr__(self, "_key", None)
        return b

    def attach(self, other):
        """
        Влить `other` в контейнер (3ds Max Attach). Если other — тоже MultiObject,
        вливаются все его тела (сплющивание); иначе other становится одним телом.
        """
        if isinstance(other, MultiObject):
            for b in other.bodies:
                self.add_body(b)
        else:
            self.add_body(other)
        return self

    def explode(self):
        """Вернуть список тел (3ds Max Detach всех элементов). Контейнер не меняется."""
        return list(self.bodies)

    def invalidate(self):
        object.__setattr__(self, "_key", None)

    # ——— сборка объединённого меша ————————————————————————————————————————————
    def _body_mesh(self, body, h):
        """Меш одного тела для объединения. Тело само знает, как схлопнуться в Mesh
        (полиморфный to_mesh) — MultiObject не разбирает типы."""
        return body.to_mesh(h)

    @property
    def mesh(self):
        """Объединённый меш тел (кэш по исходным телам). Вне процесса — своё существо (§8)."""
        return self._mesh_in(None)

    def _mesh_in(self, h):
        """Меш существом вызывающего процесса `h` (запас сцены; письмо канона К10)."""
        if h is None:
            h = Homeostasis()                          # сборка — ПРОЦЕСС (§8)
        # ключ кэша — по ИСХОДНЫМ телам (id + ревизия генератора), а не по производным
        # мешам: poly-тела конвертируются в новый Mesh каждый вызов, их id нестабилен.
        def body_key(b):
            rev = getattr(b, "_rev", None)
            gen = getattr(b, "_geom_dirty", None)
            return (id(b), rev, gen, getattr(b, "_axes", None))
        key = tuple(body_key(b) for b in self.bodies)
        if self._key == key and self._mesh is not None:
            return self._mesh
        parts = [self._body_mesh(b, h) for b in self.bodies]
        if not parts:
            raise MalformedError("MultiObject: no bodies")

        h.stress()                                     # §1 пол + §2 упорство
        h.bits_cost(len(parts), 16)                    # число тел: норма единицы-сотни
        h.stress_amount(len(parts))                    # каждое тело — своя просьба

        total_v = sum(p.vertex_count for p in parts)
        total_t = sum(p.triangle_count for p in parts)
        h.bits_cost(total_v, 30); h.bits_cost(total_t, 30)   # §14 ДО аллокаций
        pos = h.alloc_array("f", total_v * 3)
        idx = h.alloc_array("I", total_t * 3)
        sm = h.alloc_array("I", total_t)
        # объединяем каналы, только если ВСЕ тела их несут (иначе канал неполон)
        common = None
        for p in parts:
            names = set(p.channels.keys())
            common = names if common is None else (common & names)
        common = common or set()
        # ключи углов (АРХ §22.7а): углы хотя бы у одного тела и (углы или вершины) у всех —
        # ключ вершин тела выражается углами без потерь; такой ключ в результате — углы
        ckeys = set()
        for p in parts:
            ckeys |= p.tri_corners.keys()
        ckeys = {k for k in ckeys if all(k in p.tri_corners.keys() or k in p.channels for p in parts)}
        common -= ckeys

        chan_arrays = {}
        for name in common:
            comp = parts[0].channels[name][0]
            chan_arrays[name] = (comp, h.alloc_array("f", total_v * comp))

        voff = 0; toff = 0
        for p in parts:
            h.stress()                                 # тело — операция (§20 самовооружённость)
            pv = p.vertex_count; pt = p.triangle_count
            pp = p.positions
            for i in range(pv * 3):
                pos[voff * 3 + i] = pp[i]
            pidx = p.indices
            for i in range(pt * 3):
                idx[toff * 3 + i] = pidx[i] + voff     # СДВИГ индексов на уже добавленные
            psm = p.smoothing
            if psm is not None:
                for t in range(pt):
                    sm[toff + t] = psm[t]
            # каналы (только общие для всех тел)
            for name, (comp, arr) in chan_arrays.items():
                src = p.channels[name][1]
                for i in range(pv * comp):
                    arr[voff * comp + i] = src[i]
            voff += pv; toff += pt

        channels = {name: (comp, arr) for name, (comp, arr) in chan_arrays.items()}
        # грани тел (АРХ §3.2): таблицы подряд, номера граней со сдвигом на грани предыдущих тел
        # идентичность (АРХ §23.2): тела с номера 1 солятся — два одинаковых тела не дают
        # одинаковых id; тело 0 — как есть (добавление тела не меняет id прежних)
        ftabs = []
        for k, p in enumerate(parts):
            ft = p.faces.copy()
            ids = face_ids(p)
            ft.add("debug_id", _array.array("q", ids if k == 0 else (salted_face_id(k, v) for v in ids)))
            ftabs.append(ft)
        tri_face = h.alloc_array("I", total_t, 0)
        foff = 0; toff = 0
        for p, ft in zip(parts, ftabs):
            ptf = p.tri_face
            for t in range(p.triangle_count):
                tri_face[toff + t] = foff + (ptf[t] if ptf is not None else t)
            foff += len(ft); toff += p.triangle_count
        corners = None
        if ckeys:
            corners = concat_tables([PropertyTable(3 * p.triangle_count,
                                                   {k: corner_column(p, k, h) for k in ckeys})
                                     for p in parts])
        msh = Mesh(pos, total_v, idx, total_t, channels, smoothing=sm,
                   faces=concat_tables(ftabs), tri_face=tri_face, corners=corners)
        object.__setattr__(self, "_mesh", msh)
        object.__setattr__(self, "_key", key)
        return msh

    # ——— делегирование объектной модели ——————————————————————————————————————
    def provides(self):
        return self.mesh.provides()

    def provide(self, what, context=None):
        return self._mesh_in(context if isinstance(context, Homeostasis) else None).provide(what, context)

    def describe(self):
        return "multi[%d] tris=%d verts=%d" % (
            len(self.bodies), self.triangle_count, self.vertex_count)

    def __repr__(self):
        return "MultiObject(%d bodies)" % len(self.bodies)


def _scene_add_multi(self, bodies, parent=None, name="multi", material=None, **trs):
    """
    Создать в сцене узел с контейнером тел (3ds Max: объект из нескольких элементов).
    bodies — список объектов-геометрий (мешей/генераторов). Тела остаются живыми.
    """
    mo = MultiObject(bodies)
    return self.add(mo, parent, name, material if material is not None else DEFAULT_MATERIAL, **_node_kw(trs))


def _scene_attach_to_multi(self, node, body):
    """
    Влить тело в узел (3ds Max Attach). Если в узле уже контейнер — добавляем элемент;
    иначе оборачиваем текущую начинку и новое тело в новый контейнер из двух тел.
    """
    # ПРОЦЕСС СЦЕНЫ (канон §8, §1) — та же дыра, что у add_modifier: ни процесса, ни пола, а
    # `_op_replace_payload` сам существо не берёт. Флуд attach в цикле не стоил ничего.
    with self._process():
        self.h.stress()                                # §1 пол + §2 упорство
        p = node.payload
        if isinstance(p, MultiObject):
            p.add_body(body)
            return node
        if not is_geometry(p):
            raise MalformedError("attach: the node holds no geometry")
        return _op_replace_payload(self, node, MultiObject([p, body]))
