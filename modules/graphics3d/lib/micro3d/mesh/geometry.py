# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mesh.geometry — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ..core.errors import (MalformedError, UnsupportedError)
from ..core.ident import (stable_id)
from .faceid import (BORN_FROM, _split_lineage, ensure_face_ids, face_ids)
from .geometry_persist import (_MeshPersist, _PolyPersist)
from ..core.limits import (Homeostasis, _builder_h)
from ..core.linalg import (Vec3)
from .table import (PropertyTable)
from .triangulate import (_triangulate_face_indices)
from ..scene.context import (_need_camera)
from ..scene.entity import (GEOMETRY_KINDS, SceneObject, _CHANNEL_TO_KIND, _KIND_TO_CHANNEL)



#: каналы вершин, которые устаревают при сдвиге вершин (`with_positions`): производные формы
#: (письмо канона К8 — касательные тоже, не только нормали)
_STALE_ON_MOVE = frozenset(("normal", "tangent"))

class _KernelGeometry(SceneObject):
    """База kernel-примитивов. Хранит позиции (array 'f', 3 на вершину) и
    словарь каналов name -> (components, array). Буферы выделены под существом.

    Это ГЕОМЕТРИЧЕСКИЙ ОБЪЕКТ в терминах объектной модели (TD-4): умеет отдавать
    свои данные через provide(). Подклассы (Mesh/LineSet/PointSet) расширяют набор.
    """
    __slots__ = ("positions", "vertex_count", "channels")
    type_name = "geometry"

    def __init__(self, positions, vertex_count, channels=None):
        self.positions = positions
        self.vertex_count = vertex_count
        self.channels = channels if channels is not None else {}

    def on_added(self, scene, node):
        """Сырая геометрия с гранями в сцене: идентичность граней — номерами (АРХ §23.2)."""
        if "triangles" in self.provides():
            ensure_face_ids(self)

    # ——— единый интерфейс объектной модели ———————————————————————————————————
    def provides(self):
        kinds = {"positions"}
        for name in self.channels:
            k = _CHANNEL_TO_KIND.get(name)
            if k is not None:
                kinds.add(k)
        return frozenset(kinds)

    def provide(self, what, context=None):
        """Отдать РОВНО запрошенное. Неизвестное/неподдерживаемое → UnsupportedError."""
        out = {}
        avail = self.provides()
        for kind in what:
            if kind not in GEOMETRY_KINDS:
                raise MalformedError("unknown data kind: %r" % (kind,))
            if kind not in avail:
                raise UnsupportedError(
                    "%s does not provide %r (available: %s)"
                    % (self.type_name, kind, sorted(avail)))
            if kind == "positions":
                out["positions"] = self.positions
            else:
                out[kind] = self.channels[_KIND_TO_CHANNEL[kind]][1]
        return out

    def channel(self, name):
        c = self.channels.get(name)
        return c[1] if c is not None else None

    def _kernel_buffers(self):
        """
        Сырые array-буферы этой геометрии (для учёта памяти: релиз при смерти).
        Полиморфный: каждый тип знает СВОИ буферы (Mesh→indices, PolyMesh→half-edge,
        LineSet→segments) — внешний учёт НЕ перечисляет поля типов через isinstance.
        Базовый набор: позиции + каналы вершин. Наследники добавляют топологию.
        """
        yield self.positions
        for (_comp, arr) in self.channels.values():
            yield arr

    def with_positions(self, new_positions, h=None):
        """
        Вернуть КОПИЮ этой геометрии с новыми позициями, СОХРАНИВ тип и топологию.
        Для деформаторов (Bend/Twist/Taper): топология не меняется, двигаются только
        координаты → poly→poly, mesh→mesh. Нормали и касательные устаревают — производные кэши сбросить.
        Mesh — частный случай Poly (грани треугольны), поэтому интерфейс ЕДИНЫЙ, а
        реализация у каждого наследника своя. Длина new_positions = 3·vertex_count.
        """
        raise UnsupportedError("%s does not implement with_positions()" % type(self).__name__)

    def bounds_local(self, h):
        """AABB в локальных координатах. Скан позиций под серотонином (батч)."""
        p = self.positions
        n = self.vertex_count
        if n == 0:
            return None
        h.stress()
        h.stress_amount(n / 1024.0)
        minx = miny = minz = float("inf")
        maxx = maxy = maxz = float("-inf")
        i = 0
        end = 3 * n
        while i < end:
            x = p[i]; y = p[i + 1]; z = p[i + 2]
            if x < minx: minx = x
            if x > maxx: maxx = x
            if y < miny: miny = y
            if y > maxy: maxy = y
            if z < minz: minz = z
            if z > maxz: maxz = z
            i += 3
        return (minx, miny, minz, maxx, maxy, maxz)


class Mesh(_MeshPersist, _KernelGeometry):
    """
    Треугольный меш (индексированный). indices — array 'I', 3 на треугольник.

    smoothing — ГРУППЫ СГЛАЖИВАНИЯ (SMOOTHING_micro3d.md): array 'I', ОДНА 32-битная
    МАСКА НА ТРЕУГОЛЬНИК (не номер!). Две грани, делящие ребро и имеющие общий бит,
    рендерятся гладко; нет общего бита — ребро остаётся углом. Маска, а не номер,
    потому что грань может сглаживаться с соседом A по биту 1 и с B по биту 2, при
    том что A и B между собой остры.
    Маска 0 не пересекается НИ С ЧЕМ (даже с другим нулём) → грань гранёная. Отсюда
    «нет групп = гранёно» выпадает эмерджентно, без спецкейса (как в 3ds Max).
    None — масок нет вовсе, трактуется как все нули (гранёно).

    material_id — НОМЕР под-материала НА ТРЕУГОЛЬНИК (array 'I', как smoothing по
    форме, но это НОМЕР, не маска — у треугольника ровно один материал). Индексирует
    под-материалы MultiMaterial (P0). None — один материал на весь объект (текущее
    поведение, ничего не ломается).

    ГРАНИ (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §3): `faces` — таблица свойств граней (словарь на грань,
    хранение колонками: `debug_id`, `debug_color`, `material_id`, `name`, `surface`, …);
    `tri_face` — номер грани на треугольник (array 'I') или None: тогда грань = треугольник.
    Многоугольная грань PolyMesh и обрезанная CAD-грань доезжают сюда как набор треугольников
    с ОДНИМ номером грани. `material_id` — вид колонки граней на треугольник (прежний API).
    `vertices` — таблица свойств вершин поверх ТОГО ЖЕ словаря `channels`.

    УГЛЫ (АРХ §22.7а): `corners` — таблица ключей на угол треугольника (3 строки на треугольник, в
    порядке `indices`): значения со швами (UV-развёртка) без разрезания вершин. Рендер-меш строится
    расщеплением вершин (`compute_normals`), углы становятся ключами его вершин.
    """
    __slots__ = ("indices", "triangle_count", "smoothing", "_faces", "tri_face", "_corners",
                 "_mid_cache", "_adj_cache", "_edge_cache", "_render_cache")
    type_name = "mesh"

    def describe(self):
        return "mesh tris=%d verts=%d" % (self.triangle_count, self.vertex_count)

    def to_mesh(self, h=None):
        return self                        # уже треугольный Mesh

    def render_mesh(self, h=None):
        """Геометрия для рендера (`_render_ready`): сам меш, если он уже готов (нормали есть,
        углов нет, касательные есть или развёртки нет); иначе — производный меш. Считается один
        раз и переиспользуется — как у PolyMesh: рендер-меш и его производные таблицы, например
        рёбра `edge_table`, живут между рендерами."""
        if _render_ready_already(self):
            return self
        if self._render_cache is None:
            self._render_cache = _render_ready(h if h is not None else Homeostasis(), self)
        return self._render_cache

    def _kernel_buffers(self):
        yield self.positions
        yield self.indices
        for (_comp, arr) in self.channels.values():
            yield arr

    def __init__(self, positions, vertex_count, indices, triangle_count, channels=None,
                 smoothing=None, material_id=None, faces=None, tri_face=None, corners=None):
        super().__init__(positions, vertex_count, channels)
        self._corners = _corner_table(3 * triangle_count, corners, self.channels)
        self.indices = indices
        self.triangle_count = triangle_count
        self.smoothing = smoothing      # array 'I' длиной triangle_count, либо None
        self._adj_cache = None          # таблица смежности рёбер (лениво, переиспользуется)
        self._edge_cache = None         # рёбра, сваренные по позиции (лениво, переиспользуется)
        self._render_cache = None       # рендер-меш с нормалями (если своих нормалей нет)
        self._mid_cache = None
        if tri_face is not None:
            if faces is None:
                raise MalformedError("Mesh: tri_face without a face table")
            if material_id is not None:
                raise MalformedError("Mesh: per-triangle material_id is incompatible with tri_face — the material number goes into the "
                                     "face table")
        elif faces is None:
            faces = PropertyTable(triangle_count)
        self._faces = faces
        self.tri_face = tri_face
        if material_id is not None:
            self.material_id = material_id

    # ——— грани и вершины (АРХ §3) ——————————————————————————————————————————
    @property
    def faces(self):
        """Таблица свойств граней (строка = грань; без tri_face грань = треугольник)."""
        return self._faces

    @property
    def vertices(self):
        """Таблица свойств вершин — поверх ТОГО ЖЕ словаря `channels` (не копия)."""
        return PropertyTable.wrap(self.vertex_count, self.channels)

    @property
    def corners(self):
        """Таблица ключей углов (строка = угол треугольника: 3t, 3t+1, 3t+2), АРХ §22.7а."""
        return self._corners

    @property
    def tri_corners(self):
        """Углы в порядке углов треугольников — у Mesh это сама таблица углов (у PolyMesh —
        отображение триангуляции на полурёбра)."""
        return self._corners

    @property
    def material_id(self):
        """Номер под-материала на ТРЕУГОЛЬНИК (прежний API) — вид колонки `material_id` граней."""
        col = self._faces.column("material_id")
        if col is None:
            return None
        if self.tri_face is None:
            return col[1]
        if self._mid_cache is None or self._mid_cache[0] is not col[1]:
            data = col[1]
            tf = self.tri_face
            self._mid_cache = (data, _array.array("I", (data[tf[t]] for t in range(len(tf)))))
        return self._mid_cache[1]

    @material_id.setter
    def material_id(self, value):
        if self.tri_face is not None:
            raise MalformedError("material_id is set per FACE: faces.add('material_id', …)")
        if value is None:
            self._faces.remove("material_id")
        else:
            self._faces.add("material_id", value)
        self._mid_cache = None

    def with_positions(self, new_positions, h=None):
        """Копия Mesh с новыми позициями. Индексы/группы/материалы те же (топология не
        менялась). Канал normal ОТБРАСЫВАЕТСЯ (устарел после деформации) — пересчитается
        по запросу; tangent — тоже. Прочие каналы (uv/color) переносятся как есть (к вершинам привязаны)."""
        if len(new_positions) != self.vertex_count * 3:
            raise MalformedError("with_positions: length %d ≠ 3·vertex_count %d"
                                 % (len(new_positions), self.vertex_count * 3))
        ch = {k: v for k, v in self.channels.items() if k not in _STALE_ON_MOVE}
        return Mesh(new_positions, self.vertex_count, self.indices, self.triangle_count,
                    channels=ch, smoothing=self.smoothing, **_carry_tris(self))

    # ——— объектная модель: что умеет отдавать ————————————————————————————————
    def provides(self):
        return frozenset(super().provides() | {"triangles", "edges", "silhouette"})

    def _adjacency(self):
        """Таблица ребро → смежные треугольники. Строится ОДИН раз, переиспользуется
        для edges и silhouette (ради этого объект и видит весь запрос сразу)."""
        if self._adj_cache is not None:
            return self._adj_cache
        idx = self.indices
        adj = {}
        for t in range(self.triangle_count):
            b = t * 3
            a0, a1, a2 = idx[b], idx[b + 1], idx[b + 2]
            for (u, v) in ((a0, a1), (a1, a2), (a2, a0)):
                key = (u, v) if u < v else (v, u)
                adj.setdefault(key, []).append(t)
        self._adj_cache = adj
        return adj

    # ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    # ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: pickle-mesh {
    # ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
    # ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `pickle-mesh`.
    # ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
    # ⛔ --accept pickle-mesh --why "почему параллель цела".
    # ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    #: производные кэши процесса: в задание воркеру не едут (воркер пересчитает, если ему нужно)
    _CACHES = ("_adj_cache", "_edge_cache", "_render_cache", "_mid_cache")

    def __getstate__(self):
        st = {}
        for cls in type(self).__mro__:
            for k in getattr(cls, "__slots__", ()):
                if k not in st and k not in Mesh._CACHES and hasattr(self, k):
                    st[k] = getattr(self, k)
        return st

    def __setstate__(self, st):
        for k in Mesh._CACHES:
            setattr(self, k, None)
        for k, v in st.items():
            setattr(self, k, v)
    # ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: pickle-mesh }

    def edge_table(self, h=None):
        """
        Рёбра, СВАРЕННЫЕ ПО ПОЗИЦИИ (вершины-дубликаты на швах нормалей и UV — одно ребро; ключ —
        позиция, округлённая до 1e-5), в порядке первого появления при обходе треугольников:
        `ev[2e], ev[2e+1]` — вершины ребра e в первом появлении; смежные треугольники ребра —
        `etri[eoff[e]:eoff[e+1]]` в порядке обхода. → (ev, eoff, etri), массивы 'I'.
        Не зависит от камеры и мировой матрицы → строится ОДИН раз на меш и переиспользуется
        рендерами (оверлей рёбер, АРХ §12, §21.4): каждый кадр платит только классификацию.
        """
        if self._edge_cache is not None:
            return self._edge_cache
        if h is not None:
            h.stress()
            h.stress_amount((self.vertex_count + 3 * self.triangle_count) / 128.0)
        pos = self.positions; idx = self.indices
        canon = {}
        vid = _array.array("I", bytes(4 * self.vertex_count))
        for v in range(self.vertex_count):
            b = 3 * v
            vid[v] = canon.setdefault((round(pos[b] * 1e5), round(pos[b + 1] * 1e5),
                                       round(pos[b + 2] * 1e5)), len(canon))
        emap = {}
        ev = _array.array("I")
        lists = []
        for t in range(self.triangle_count):
            b = 3 * t
            i0 = idx[b]; i1 = idx[b + 1]; i2 = idx[b + 2]
            for a, c in ((i0, i1), (i1, i2), (i2, i0)):
                ka = vid[a]; kc = vid[c]
                key = (ka, kc) if ka <= kc else (kc, ka)
                e = emap.get(key)
                if e is None:
                    e = len(lists)
                    emap[key] = e
                    ev.append(a); ev.append(c)
                    lists.append([])
                lists[e].append(t)
        eoff = _array.array("I", bytes(4 * (len(lists) + 1)))
        etri = _array.array("I")
        for e, l in enumerate(lists):
            eoff[e] = len(etri)
            etri.extend(l)
        eoff[len(lists)] = len(etri)
        self._edge_cache = (ev, eoff, etri)
        return self._edge_cache

    def _face_normal(self, t):
        p = self.positions; idx = self.indices; b = t * 3
        i0, i1, i2 = idx[b] * 3, idx[b + 1] * 3, idx[b + 2] * 3
        ux = p[i1] - p[i0]; uy = p[i1+1] - p[i0+1]; uz = p[i1+2] - p[i0+2]
        vx = p[i2] - p[i0]; vy = p[i2+1] - p[i0+1]; vz = p[i2+2] - p[i0+2]
        return (uy*vz - uz*vy, uz*vx - ux*vz, ux*vy - uy*vx)

    def _face_center(self, t):
        p = self.positions; idx = self.indices; b = t * 3
        i0, i1, i2 = idx[b] * 3, idx[b + 1] * 3, idx[b + 2] * 3
        return ((p[i0] + p[i1] + p[i2]) / 3.0,
                (p[i0+1] + p[i1+1] + p[i2+1]) / 3.0,
                (p[i0+2] + p[i1+2] + p[i2+2]) / 3.0)

    def provide(self, what, context=None):
        want = set(what)
        for kind in want:
            if kind not in GEOMETRY_KINDS:
                raise MalformedError("unknown data kind: %r" % (kind,))
            if kind not in self.provides():
                raise UnsupportedError("mesh does not provide %r" % (kind,))
        out = {}
        # базовые каналы через родителя
        base = want & (super().provides())
        if base:
            out.update(super().provide(base, context))
        if "triangles" in want:
            out["triangles"] = self.indices
        # смежность строится один раз на оба вида (edges + silhouette)
        if "edges" in want or "silhouette" in want:
            adj = self._adjacency()
            if "edges" in want:
                e = _array.array("I")
                for (u, v) in adj:
                    e.append(u); e.append(v)
                out["edges"] = e
            if "silhouette" in want:
                ctx = _need_camera(context, "silhouette")
                cp = ctx.position
                sil = _array.array("I")
                for (u, v), faces in adj.items():
                    if len(faces) == 1:
                        sil.append(u); sil.append(v)      # граничное ребро — всегда силуэт
                        continue
                    if len(faces) != 2:
                        continue
                    n0 = self._face_normal(faces[0]); c0 = self._face_center(faces[0])
                    n1 = self._face_normal(faces[1]); c1 = self._face_center(faces[1])
                    s0 = n0[0]*(cp.x-c0[0]) + n0[1]*(cp.y-c0[1]) + n0[2]*(cp.z-c0[2])
                    s1 = n1[0]*(cp.x-c1[0]) + n1[1]*(cp.y-c1[1]) + n1[2]*(cp.z-c1[2])
                    if s0 * s1 < 0.0:                     # грани по разные стороны от взгляда
                        sil.append(u); sil.append(v)
                out["silhouette"] = sil
        return out

    def validate(self, h):
        """Все индексы в диапазоне, длины каналов согласованы. Под серотонином."""
        vc = self.vertex_count
        if len(self.positions) != 3 * vc:
            raise MalformedError("positions: length is not a multiple of 3*vertex_count")
        # каналы согласованы по числу вершин
        for name, (comp, arr) in self.channels.items():
            if len(arr) != comp * vc:
                raise MalformedError("channel %r: length does not match vertex_count" % name)
        # индексы в диапазоне — батчем, с полом стоимости
        idx = self.indices
        if len(idx) != 3 * self.triangle_count:
            raise MalformedError("indices: length is not a multiple of 3*triangle_count")
        h.stress()
        h.stress_amount(len(idx)   / 1024.0)
        for v in idx:
            if v >= vc:
                raise MalformedError("vertex index out of range")
        # грани: без tri_face строк столько же, сколько треугольников; иначе — номера в диапазоне
        if self.tri_face is None:
            if len(self._faces) != self.triangle_count:
                raise MalformedError("faces: %d rows ≠ triangle_count %d"
                                     % (len(self._faces), self.triangle_count))
        else:
            if len(self.tri_face) != self.triangle_count:
                raise MalformedError("tri_face: length is not triangle_count")
            nfc = len(self._faces)
            for f in self.tri_face:
                if f >= nfc:
                    raise MalformedError("tri_face: face number outside the face table")
        if self.smoothing is not None and len(self.smoothing) != self.triangle_count:
            raise MalformedError("smoothing: length is not triangle_count")
        if len(self._corners) != 3 * self.triangle_count:
            raise MalformedError("corners: %d rows ≠ 3 × triangle_count" % len(self._corners))
        return self

    def __repr__(self):
        return "Mesh(v=%d, t=%d, channels=%s)" % (
            self.vertex_count, self.triangle_count, sorted(self.channels))


def _corner_table(count, corners, channels):
    """Таблица углов из аргумента конструктора: None → пустая; словарь колонок или таблица —
    проверка длины и конфликта имён с ключами вершин (одно имя — один вид ключа, АРХ §22.7а)."""
    if corners is None:
        return PropertyTable(count)
    cols = corners.columns() if isinstance(corners, PropertyTable) else corners
    clash = set(cols) & set(channels or ())
    if clash:
        raise MalformedError("key %s is both a vertex key and a corner key (one name — one kind)"
                             % sorted(clash))
    return PropertyTable(count, cols)


def _render_ready_already(mesh):
    """Готов ли меш к рендеру как есть: нормали есть, углов нет, у развёртки `uv` есть касательные."""
    return (mesh.channel("normal") is not None and not mesh.tri_corners.keys()
            and (mesh.channel("uv") is None or mesh.channel("tangent") is not None))


def _render_ready(h, mesh):
    """ОДНО правило рендер-меша (АРХ §22.7, §22.7а): расщепление вершин (нормали по группам, если
    своих нет; углы → ключи вершин), затем касательные к развёртке `uv` (если её нет — без них).
    Всё — раз на меш, вне кадра (§22.8)."""
    has_n = mesh.channel("normal") is not None
    if not has_n or mesh.tri_corners.keys():
        mesh = _split_vertices(h, mesh, recompute_normals=not has_n)
    if mesh.channel("uv") is not None and mesh.channel("tangent") is None:
        mesh = compute_tangents(h, mesh)
    return mesh


def corner_column(mesh, key, h=None):
    """Ключ как колонка углов (в порядке углов треугольников) → (компоненты, данные) или None.
    Ключ ВЕРШИН выражается углами без потерь (значение вершины в каждом её углу) — так слияние
    и перенос не различают «шов есть» и «шва нет» (АРХ §22.7а). Новая колонка — под существом."""
    col = mesh.tri_corners.column(key)
    if col is not None:
        return col
    ch = mesh.channels.get(key)
    if ch is None:
        return None
    h = _builder_h(h)
    comp, data = ch
    idx = mesh.indices
    h.stress()
    h.stress_amount(len(idx) * comp / 256.0)
    out = h.alloc_array(data.typecode if isinstance(data, _array.array) else "d", len(idx) * comp, 0)
    o = 0
    for v in idx:
        out[o:o + comp] = data[v * comp:(v + 1) * comp]
        o += comp
    return comp, out


def _carry_tris(src, kept=None):
    """
    ЕДИНЫЙ перенос того, что привязано к треугольникам, в меш-результат операции (АРХ §3.2,
    §22.7а): грани (`faces`, `tri_face`) и углы (`corners`). Операции, сохраняющие треугольники
    в том же порядке и с тем же порядком углов, зовут без `kept`; отбирающие — со списком
    выживших номеров треугольников. → kwargs конструктора Mesh (копии — у результата свои).
    Без tri_face грань = треугольник → отбираются строки таблицы. Источник — Mesh или PolyMesh
    (его грани и углы — в порядке триангуляции).
    """
    out = {}
    tc = getattr(src, "tri_corners", None)
    if tc is not None and tc.keys():
        out["corners"] = tc.copy() if kept is None else tc.subset(
            r for t in kept for r in (3 * t, 3 * t + 1, 3 * t + 2))
    faces = getattr(src, "faces", None)
    tf = getattr(src, "tri_face", None)
    if faces is None:
        return out
    if "debug_id" not in faces:                        # точка рождения колонки (АРХ §23.2)
        faces = faces.copy().add("debug_id", face_ids(src))
    if tf is None:
        out["faces"] = faces.copy() if kept is None else faces.subset(kept)
    elif kept is None:
        out.update(faces=faces.copy(), tri_face=_array.array("I", tf))
    else:
        out.update(faces=faces.copy(), tri_face=_array.array("I", (tf[t] for t in kept)))
    return out


class PolyMesh(_PolyPersist, _KernelGeometry):
    """
    Полигональный меш с N-УГОЛЬНЫМИ гранями (аналог 3ds Max Editable Poly).
    Топология — half-edge (полурёбра), фундамент под операции (bevel/inset/...).

    Структура (§3 POLY_PLAN), хранится параллельными массивами (picklable, быстро):
      вершины:  v_half[v]      — одно исходящее полуребро вершины
      грани:    f_half[f]      — любое полуребро грани (вход обхода периметра)
                f_smoothing[f] — маска группы сглаживания грани (раздаётся треуг.)
                f_material[f]  — номер под-материала грани (P0-совместимо)
      полурёбра (he): he_vertex[e] — вершина, ИЗ которой выходит
                      he_face[e]   — грань слева
                      he_next[e]   — следующее по кругу грани (CCW)
                      he_twin[e]   — парное соседней грани; -1 = открытый край (законно)

    ИНВАРИАНТ «ребро ≤ 2 граней»: non-manifold рёбра (3+ граней) РАСЩЕПЛЯЮТСЯ при
    сборке (как делает 3ds Max — проверено опытом probe1b). Открытый край (twin=-1)
    законен (Plane — одна грань без низа).

    positions/channels — от _KernelGeometry (вершины разделяемые: куб = 8, не 24).

    УГЛЫ (АРХ §22.7а): `corners` — ключи на полуребро (полуребро = угол грани в вершине, из
    которой выходит; строки в порядке полурёбер) — развёртка со швами при общих вершинах.
    """
    __slots__ = ("v_half", "f_half", "f_smoothing", "f_material",
                 "he_vertex", "he_face", "he_next", "he_twin",
                 "face_count", "_tri_cache", "_norm_cache", "_tri_face", "_face_cols",
                 "_render_cache", "_corners", "_tri_he")
    type_name = "poly"

    def describe(self):
        return "poly faces=%d verts=%d" % (self.face_count, self.vertex_count)

    def to_mesh(self, h=None):
        return _poly_to_mesh(self, h if h is not None else Homeostasis())

    def render_mesh(self, h=None):
        """Геометрия для рендера (кеш): триангуляция + нормали по группам сглаживания + колонки
        вершин + грани. Сбрасывается вместе с прежним кешем нормалей при правке топологии/позиций."""
        if self._render_cache is None:
            hh = h if h is not None else Homeostasis()
            self._render_cache = _render_ready(hh, _poly_to_mesh(self, hh))
        return self._render_cache

    def _kernel_buffers(self):
        yield self.positions
        yield self.he_vertex; yield self.he_face
        yield self.he_next; yield self.he_twin
        yield self.v_half; yield self.f_half
        yield self.f_smoothing; yield self.f_material
        for (_comp, arr) in self.channels.values():
            yield arr

    def __init__(self, positions, vertex_count, v_half, f_half, f_smoothing, f_material,
                 he_vertex, he_face, he_next, he_twin, channels=None, corners=None):
        super().__init__(positions, vertex_count, channels)
        self._corners = _corner_table(len(he_vertex), corners, self.channels)
        self._tri_he = None
        self.v_half = v_half
        self.f_half = f_half
        self.f_smoothing = f_smoothing
        self.f_material = f_material
        self.he_vertex = he_vertex
        self.he_face = he_face
        self.he_next = he_next
        self.he_twin = he_twin
        self.face_count = len(f_half)
        self._tri_cache = None; self._norm_cache = None; self._tri_face = None
        self._render_cache = None
        self._face_cols = {"material_id": (1, f_material)}   # таблица граней (АРХ §3.1)

    # ——— СБОРКА из явных N-угольных граней ————————————————————————————————————
    @classmethod
    def empty(cls):
        """Пустой PolyMesh (ни граней, ни вершин) — законный результат («A − A»); одно место для
        булеана и чтения `.m3d` (письмо канона К9). `from_faces` пустоту отвергает — это вход."""
        e = _array.array("i")
        return cls(_array.array("f"), 0, _array.array("i"), _array.array("i"), _array.array("I"),
                   _array.array("I"), e, _array.array("i"), _array.array("i"), _array.array("i"))

    @staticmethod
    def from_faces(h, positions, vertex_count, faces,
                   smoothing=None, material_id=None, channels=None, corners=None, face_table=None):
        """
        Собрать half-edge из списка граней (каждая — список индексов вершин, CCW).
        smoothing/material_id — по одному значению на грань (None → 0).
        corners — ключи углов {имя: (компоненты, данные)}: строки подряд по граням, внутри грани —
        в порядке её вершин (= порядок полурёбер результата).
        face_table — прочие колонки граней (`debug_id`, `name`, …; PropertyTable по строке на
        грань); `material_id` в ней игнорируется — он из `material_id=`.
        Расщепляет non-manifold рёбра: если направленное ребро (a→b) встречается у
        двух граней в ОДНОМ направлении (что означало бы 3-ю грань на ребре или
        обратную ориентацию), twin не ставится — ребро остаётся граничным (как Макс).
        """
        h.stress()
        nf = len(faces)
        if nf == 0:
            raise MalformedError("PolyMesh: no faces")
        h.bits_cost(nf, 16)                      # число граней: норма единицы-тысячи
        h.bits_cost(vertex_count, 30)            # число вершин
        h.stress_amount(nf)

        # 1) полурёбра: по одному на (грань, ребро периметра)
        he_vertex = _array.array("i")
        he_face = _array.array("i")
        he_next = _array.array("i")
        he_twin = _array.array("i")
        f_half = _array.array("i")
        f_smoothing = _array.array("I", bytes(4 * nf))
        f_material = _array.array("I", bytes(4 * nf))
        v_half = _array.array("i", [-1]) * vertex_count

        # карта направленного ребра (a,b) → индекс полуребра (для поиска близнеца b,a)
        edge_map = {}
        for fi, face in enumerate(faces):
            k = len(face)
            if k < 3:
                raise MalformedError("PolyMesh: face with <3 vertices")
            h.stress()
            if k > 64:                       # крупная грань: оплатить её РАЗМЕР (§7/§22)
                h.bits_cost(k, 30)
                h.stress_amount(k / 256.0)
            base = len(he_vertex)
            for j in range(k):
                a = face[j]
                if a < 0 or a >= vertex_count:
                    raise MalformedError("PolyMesh: vertex index out of range")
                e = base + j
                he_vertex.append(a)
                he_face.append(fi)
                he_next.append(base + (j + 1) % k)   # следующее по кругу грани
                he_twin.append(-1)
                if v_half[a] == -1:
                    v_half[a] = e
            f_half.append(base)
            if smoothing is not None:
                f_smoothing[fi] = smoothing[fi]
            if material_id is not None:
                f_material[fi] = material_id[fi]
            # регистрируем направленные рёбра для поиска близнецов
            for j in range(k):
                a = face[j]; b = face[(j + 1) % k]
                e = base + j
                key = (a, b)
                # если такое НАПРАВЛЕННОЕ ребро уже было — это non-manifold/дубль,
                # оставляем без twin (расщепление, как Макс)
                if key not in edge_map:
                    edge_map[key] = e

        # 2) сшиваем близнецов: ребро (a,b) грани ↔ ребро (b,a) соседней
        for (a, b), e in edge_map.items():
            if he_twin[e] != -1:
                continue
            opp = edge_map.get((b, a))
            if opp is not None and he_twin[opp] == -1:
                he_twin[e] = opp
                he_twin[opp] = e
            # opp нет → открытый край (twin=-1, законно)

        # positions/каналы КОПИРУЕМ в собственные массивы: PolyMesh владеет ими, и
        # мутирующие атомы (split_edge и пр.) дорастят их, не портя чужой/разделяемый
        # исходный массив. Копия — честная разовая стоимость создания.
        own_pos = _array.array("f", positions)
        own_channels = None
        if channels:
            for name, (comp, arr) in channels.items():
                if len(arr) != comp * vertex_count:
                    raise MalformedError("PolyMesh: channel %r — length %d ≠ %d × %d vertices"
                                         % (name, len(arr), comp, vertex_count))
            own_channels = {name: (comp, _array.array(arr.typecode, arr))
                            for name, (comp, arr) in channels.items()}
        own_corners = None
        if corners:
            cols = corners.columns() if isinstance(corners, PropertyTable) else corners
            own_corners = {name: (comp, _array.array(arr.typecode, arr) if isinstance(arr, _array.array)
                                  else _array.array("f", arr))
                           for name, (comp, arr) in cols.items()}
        pm = PolyMesh(own_pos, vertex_count, v_half, f_half, f_smoothing,
                      f_material, he_vertex, he_face, he_next, he_twin, own_channels,
                      corners=own_corners)
        if face_table is not None:
            if len(face_table) != nf:
                raise MalformedError("PolyMesh: %d face table rows ≠ %d faces" % (len(face_table), nf))
            pm._adopt_face_cols(face_table.copy().columns())
        return pm

    def _adopt_face_cols(self, cols):
        """Принять колонки граней (кроме material_id — он в f_material). Колонки — свои копии."""
        fc = {"material_id": (1, self.f_material)}
        for k, v in cols.items():
            if k != "material_id":
                fc[k] = v
        self._face_cols = fc

    # ——— углы (АРХ §22.7а) ——————————————————————————————————————————————————————
    @property
    def corners(self):
        """Таблица ключей углов (строка = полуребро)."""
        return self._corners

    @property
    def tri_corners(self):
        """Углы в порядке углов треугольников триангуляции (копия строк полурёбер)."""
        self._triangulate(Homeostasis())
        return self._corners.subset(self._tri_he)

    def face_halfedges(self, f):
        """Полурёбра грани f по кругу (угол k грани — полуребро k)."""
        start = self.f_half[f]
        out = []
        e = start
        while True:
            out.append(e)
            e = self.he_next[e]
            if e == start:
                break
        return out

    # ——— обход топологии ——————————————————————————————————————————————————————
    def face_vertices(self, f):
        """Вершины грани f по кругу (CCW), через he_next."""
        start = self.f_half[f]
        out = []
        e = start
        while True:
            out.append(self.he_vertex[e])
            e = self.he_next[e]
            if e == start:
                break
        return out

    def face_degree(self, f):
        """Число сторон грани f."""
        start = self.f_half[f]
        n = 0
        e = start
        while True:
            n += 1
            e = self.he_next[e]
            if e == start:
                break
        return n

    # ——— объектная модель ————————————————————————————————————————————————————
    def provides(self):
        return frozenset(super().provides() | {"triangles", "edges", "normals", "silhouette"})

    def _triangulate(self, h):
        """
        Триангуляция всех граней. Выпуклые плоские n-угольники → ВЕЕР (быстро, корректно);
        НЕВЫПУКЛЫЕ → ear_clip через проекцию на плоскость (нормаль Ньюэлла, §3.1) — нужно
        для текстовых глифов и сложных poly-граней. Неплоские → веер (fallback).
        Возвращает (indices, tri_smoothing, tri_material): группа и материал грани
        раздаются её дочерним треугольникам (как в Максе).
        Диагонали триангуляции — НЕ рёбра (provide("edges") их не отдаёт).
        """
        if self._tri_cache is not None:
            return self._tri_cache
        h.stress()
        nf = self.face_count
        h.bits_cost(nf, 16)
        # §7/§20: платим за РАЗМЕР работы (сумма степеней граней), не только за их число.
        # Гигантский n-gon (грань в миллионы вершин) обязан жечь серотонин, не проходить
        # даром. Оплата батчем наперёд (§22): всего полурёбер = сумма периметров.
        total_he = len(self.he_vertex)
        h.bits_cost(total_he, 30)
        h.stress_amount(total_he / 256.0)
        idx = _array.array("I")
        tsm = _array.array("I")
        tmat = _array.array("I")
        tface = _array.array("I")            # грань-источник каждого треугольника (АРХ §3.2)
        the = _array.array("I")              # полуребро каждого угла треугольника (АРХ §22.7а)
        for f in range(nf):
            hs = self.face_halfedges(f)
            vs = [self.he_vertex[e] for e in hs]
            k = len(vs)
            sm = self.f_smoothing[f]
            mt = self.f_material[f]
            if k > 64:                       # крупная грань — свой удар пульса (§22 батч)
                h.stress()
                h.stress_amount(k / 256.0)
            if k <= 3:
                # треугольник (или вырожденная) — как есть
                for j in range(1, k - 1):
                    idx.append(vs[0]); idx.append(vs[j]); idx.append(vs[j + 1])
                    the.append(hs[0]); the.append(hs[j]); the.append(hs[j + 1])
                    tsm.append(sm); tmat.append(mt); tface.append(f)
            else:
                # n-угольник: выпуклый плоский → веер; невыпуклый → ear_clip (§3.1).
                # _triangulate_face_indices возвращает ЛОКАЛЬНЫЕ индексы (0..k-1).
                pts3d = [(self.positions[v*3], self.positions[v*3+1], self.positions[v*3+2])
                         for v in vs]
                loc = _triangulate_face_indices(pts3d, h=h)
                for t in range(len(loc) // 3):
                    idx.append(vs[loc[t*3]]); idx.append(vs[loc[t*3+1]]); idx.append(vs[loc[t*3+2]])
                    the.append(hs[loc[t*3]]); the.append(hs[loc[t*3+1]]); the.append(hs[loc[t*3+2]])
                    tsm.append(sm); tmat.append(mt); tface.append(f)
        self._tri_cache = (idx, tsm, tmat)
        self._tri_face = tface
        self._tri_he = the
        return self._tri_cache

    def _triangulate_normals(self, h):
        """
        Нормали вершин по группам сглаживания (VNormal, как compute_normals для Mesh), на
        ТРИАНГУЛИРОВАННОЙ геометрии. Вершины РАСЩЕПЛЯЮТСЯ по несовпадающим группам (обод
        цилиндра: одна вершина → нормаль вбок и вверх). Кэшируется.
        Возвращает (positions, triangles, normals) — СОГЛАСОВАННЫЙ расщеплённый набор.
        Группа грани раздаётся её дочерним треугольникам; маска 0 → гранёно (см. алгоритм).
        """
        if getattr(self, "_norm_cache", None) is not None:
            return self._norm_cache
        idx, tsm, _tmat = self._triangulate(h)
        pos = self.positions
        vc = self.vertex_count
        tc = len(idx) // 3
        h.stress()
        h.stress_amount((vc + tc) / 256.0)
        # проход 1: накопление нормалей вершин с расщеплением по маскам (VNormal SDK Max)
        vlists = [[] for _ in range(vc)]           # вершина → [[nx,ny,nz,mask], ...]
        corner = _array.array("I", [0]) * (tc * 3)
        for t in range(tc):
            a = idx[t*3]; b = idx[t*3+1]; c = idx[t*3+2]
            ax, ay, az = pos[a*3], pos[a*3+1], pos[a*3+2]
            bx, by, bz = pos[b*3], pos[b*3+1], pos[b*3+2]
            cx, cy, cz = pos[c*3], pos[c*3+1], pos[c*3+2]
            ux, uy, uz = bx-ax, by-ay, bz-az
            vx, vy, vz = cx-ax, cy-ay, cz-az
            nx = uy*vz - uz*vy; ny = uz*vx - ux*vz; nz = ux*vy - uy*vx   # 2·площадь взвеш.
            msk = tsm[t] if tsm is not None else 0
            for k, vi in enumerate((a, b, c)):
                lst = vlists[vi]; slot = -1
                if msk:
                    for j, e in enumerate(lst):
                        if e[3] & msk:
                            slot = j; break
                if slot < 0:
                    lst.append([nx, ny, nz, msk]); slot = len(lst) - 1
                else:
                    e = lst[slot]; e[0]+=nx; e[1]+=ny; e[2]+=nz; e[3] |= msk
                corner[t*3 + k] = slot
        # проход 2: расщеплённые вершины → новые массивы
        vbase = _array.array("I", [0]) * (vc + 1)
        total = 0
        for vi in range(vc):
            vbase[vi] = total; total += max(1, len(vlists[vi]))
        vbase[vc] = total
        new_pos = _array.array("f", [0.0]) * (total * 3)
        new_nrm = _array.array("f", [0.0]) * (total * 3)
        for vi in range(vc):
            bx, by, bz = pos[vi*3], pos[vi*3+1], pos[vi*3+2]
            lst = vlists[vi]
            if not lst:
                o = vbase[vi]
                new_pos[o*3]=bx; new_pos[o*3+1]=by; new_pos[o*3+2]=bz
                new_nrm[o*3]=0.0; new_nrm[o*3+1]=0.0; new_nrm[o*3+2]=1.0
                continue
            for j, e in enumerate(lst):
                o = vbase[vi] + j
                new_pos[o*3]=bx; new_pos[o*3+1]=by; new_pos[o*3+2]=bz
                L = math.sqrt(e[0]*e[0]+e[1]*e[1]+e[2]*e[2]) or 1.0
                new_nrm[o*3]=e[0]/L; new_nrm[o*3+1]=e[1]/L; new_nrm[o*3+2]=e[2]/L
        new_idx = _array.array("I", [0]) * (tc * 3)
        for t in range(tc):
            for k, vi in enumerate((idx[t*3], idx[t*3+1], idx[t*3+2])):
                new_idx[t*3 + k] = vbase[vi] + corner[t*3 + k]
        self._norm_cache = (new_pos, new_idx, new_nrm)
        return self._norm_cache

    def provide(self, what, context=None):
        want = set(what)
        avail = self.provides()
        for kind in want:
            if kind not in GEOMETRY_KINDS:
                raise MalformedError("unknown data kind: %r" % (kind,))
            if kind not in avail:
                raise UnsupportedError("poly does not provide %r" % (kind,))
        out = {}
        # Если запрошены НОРМАЛИ — отдаём СОГЛАСОВАННЫЙ расщеплённый набор (positions/
        # triangles/normals вместе): вершины расщеплены по группам сглаживания (VNormal).
        # Это единственный способ дать корректные per-vertex нормали с изломами.
        if "normals" in want:
            hh = context.h if (context is not None and hasattr(context, "h")) else Homeostasis()
            npos, nidx, nnrm = self._triangulate_normals(hh)
            if "normals" in want:
                out["normals"] = nnrm
            if "positions" in want:
                out["positions"] = npos
            if "triangles" in want:
                out["triangles"] = nidx
            # оставшиеся виды (edges) — обычным путём
            rest = want - {"normals", "positions", "triangles"}
            if rest:
                out.update(self._provide_basic(rest, context))
            return out
        return self._provide_basic(want, context)

    def _provide_basic(self, want, context=None):
        out = {}
        base = want & super().provides()
        if base:
            out.update(super().provide(base, context))
        if "triangles" in want:
            h = context.h if (context is not None and hasattr(context, "h")) else Homeostasis()
            idx, _tsm, _tmat = self._triangulate(h)
            out["triangles"] = idx
        if "edges" in want:
            e = _array.array("I")
            seen = set()
            hv = self.he_vertex; hn = self.he_next; ht = self.he_twin
            ne = len(hv)
            for he in range(ne):
                a = hv[he]; b = hv[hn[he]]
                key = (a, b) if a < b else (b, a)
                if key in seen:
                    continue
                seen.add(key)
                e.append(a); e.append(b)
            out["edges"] = e
        if "silhouette" in want:
            # силуэтные рёбра относительно камеры: граничное ребро (twin=-1) → всегда силуэт;
            # внутреннее → силуэт, если смежные грани по РАЗНЫЕ стороны от взгляда (знак
            # n·(cam-center) различается). half-edge даёт грани ребра напрямую (he_face+twin).
            ctx = _need_camera(context, "silhouette")
            cp = ctx.position
            hv = self.he_vertex; hn = self.he_next; ht = self.he_twin; hf = self.he_face
            ne = len(hv)
            # центр и нормаль грани (кэш)
            fcache = {}
            def fnc(f):
                r = fcache.get(f)
                if r is None:
                    nrm = _poly_face_normal(self, f)
                    vs = self.face_vertices(f)
                    cx = sum(self.positions[v*3] for v in vs) / len(vs)
                    cy = sum(self.positions[v*3+1] for v in vs) / len(vs)
                    cz = sum(self.positions[v*3+2] for v in vs) / len(vs)
                    r = (nrm, (cx, cy, cz)); fcache[f] = r
                return r
            sil = _array.array("I")
            seen_s = set()
            for he in range(ne):
                a = hv[he]; b = hv[hn[he]]
                key = (a, b) if a < b else (b, a)
                if key in seen_s:
                    continue
                seen_s.add(key)
                tw = ht[he]
                if tw == -1:
                    sil.append(a); sil.append(b)          # граничное — всегда силуэт
                    continue
                n0, c0 = fnc(hf[he]); n1, c1 = fnc(hf[tw])
                s0 = n0.x*(cp.x-c0[0]) + n0.y*(cp.y-c0[1]) + n0.z*(cp.z-c0[2])
                s1 = n1.x*(cp.x-c1[0]) + n1.y*(cp.y-c1[1]) + n1.z*(cp.z-c1[2])
                if s0 * s1 < 0.0:
                    sil.append(a); sil.append(b)
            out["silhouette"] = sil
        return out

    @property
    def triangle_smoothing(self):
        """Маски сглаживания дочерних треугольников (после триангуляции)."""
        _idx, tsm, _tmat = self._triangulate(Homeostasis())
        return tsm

    @property
    def smoothing(self):
        """Группы сглаживания per-TRIANGLE (Mesh-совместимость: рендер/экспорт читают
        smoothing на треугольник; у Poly раздаётся гранью дочерним при триангуляции)."""
        _idx, tsm, _tmat = self._triangulate(Homeostasis())
        return tsm

    @property
    def indices(self):
        """Индексы дочерних ТРЕУГОЛЬНИКОВ (Mesh-совместимость: код, читающий mesh.indices —
        деформаторы, экспортёры — работает с poly через триангуляцию)."""
        idx, _tsm, _tmat = self._triangulate(Homeostasis())
        return idx

    @property
    def triangle_count(self):
        """Число дочерних треугольников после триангуляции (для совместимости с Mesh)."""
        idx, _tsm, _tmat = self._triangulate(Homeostasis())
        return len(idx) // 3

    @property
    def material_id(self):
        """Номера материалов дочерних ТРЕУГОЛЬНИКОВ (P0-совместимость: рендер читает
        material_id на треугольник; у Poly он раздан гранью дочерним при триангуляции).
        Если материал НЕ задан (все грани 0) → None, как у Mesh (экспортёр не пишет usemtl)."""
        if all(x == 0 for x in self.f_material):
            return None
        _idx, _tsm, tmat = self._triangulate(Homeostasis())
        return tmat

    @property
    def tri_face(self):
        """Грань-источник каждого треугольника триангуляции (АРХ §3.2)."""
        self._triangulate(Homeostasis())
        return self._tri_face

    @property
    def faces(self):
        """Таблица свойств граней (`material_id` — тот же массив, что f_material)."""
        cols = self._face_cols
        cols["material_id"] = (1, self.f_material)   # операции могут заменить сам массив
        return PropertyTable.wrap(self.face_count, cols)

    @property
    def triangle_material_id(self):
        """Номера материалов дочерних треугольников (после триангуляции)."""
        _idx, _tsm, tmat = self._triangulate(Homeostasis())
        return tmat

    # ——— проверка инвариантов (§3 POLY_PLAN) ——————————————————————————————————
    def validate(self, h):
        h.stress()
        vc = self.vertex_count
        if len(self.positions) != 3 * vc:
            raise MalformedError("PolyMesh: positions is not a multiple of 3*vertex_count")
        for name, (comp, arr) in self.channels.items():
            if len(arr) != comp * vc:
                raise MalformedError("PolyMesh: channel %r — length does not match vertex_count" % name)
        hv = self.he_vertex; hf = self.he_face; hn = self.he_next; ht = self.he_twin
        ne = len(hv)
        if not (len(hf) == len(hn) == len(ht) == ne):
            raise MalformedError("PolyMesh: half-edge arrays are inconsistent")
        h.stress_amount(ne / 256.0)
        for e in range(ne):
            # инвариант: twin взаимен (§3.2)
            t = ht[e]
            if t != -1:
                if t < 0 or t >= ne:
                    raise MalformedError("PolyMesh: twin out of range")
                if ht[t] != e:
                    raise MalformedError("PolyMesh: twin is not mutual (§3.2)")
            # инвариант: next в диапазоне
            if hn[e] < 0 or hn[e] >= ne:
                raise MalformedError("PolyMesh: next out of range")
            if hv[e] < 0 or hv[e] >= vc:
                raise MalformedError("PolyMesh: half-edge vertex out of range")
        if len(self._corners) != ne:
            raise MalformedError("PolyMesh: %d corner rows ≠ %d half-edges" % (len(self._corners), ne))
        # инвариант: периметр каждой грани замкнут (§3.3)
        for f in range(self.face_count):
            start = self.f_half[f]
            e = start; steps = 0
            while True:
                if hf[e] != f:
                    raise MalformedError("PolyMesh: a face's half-edge points to another face")
                e = hn[e]; steps += 1
                if e == start:
                    break
                if steps > ne:
                    raise MalformedError("PolyMesh: the face perimeter does not close (§3.3)")
        return self

    def __repr__(self):
        return "PolyMesh(v=%d, f=%d)" % (self.vertex_count, self.face_count)

    def copy(self, h):
        """
        Глубокая копия (все массивы независимы) — под существом (§8: копирование это
        ПРОЦЕСС, платит за размер). Операции моделинга копируют исходный PolyMesh ОДИН
        раз в начале и мутируют копию атомами, чтобы исходный не пострадал.
        """
        h.stress()
        ne = len(self.he_vertex)
        h.bits_cost(ne, 30); h.bits_cost(self.vertex_count, 30)
        h.stress_amount(ne / 256.0)
        ch = {}
        for name, (comp, arr) in self.channels.items():
            ch[name] = (comp, _array.array(arr.typecode, arr))
        cp = PolyMesh(_array.array(self.positions.typecode, self.positions),
                      self.vertex_count,
                      _array.array(self.v_half.typecode, self.v_half),
                      _array.array(self.f_half.typecode, self.f_half),
                      _array.array(self.f_smoothing.typecode, self.f_smoothing),
                      _array.array(self.f_material.typecode, self.f_material),
                      _array.array(self.he_vertex.typecode, self.he_vertex),
                      _array.array(self.he_face.typecode, self.he_face),
                      _array.array(self.he_next.typecode, self.he_next),
                      _array.array(self.he_twin.typecode, self.he_twin),
                      ch, corners=self._corners.copy())
        cp._adopt_face_cols(self.faces.copy().columns())   # все колонки граней (АРХ §23.2)
        return cp

    def with_positions(self, new_positions, h=None):
        """Копия PolyMesh с новыми позициями, ТА ЖЕ half-edge топология (деформатор двигает
        вершины, не меняя грани/рёбра). Кэши триангуляции/нормалей НЕ переносятся (устарели
        после сдвига). Каналы кроме normal и tangent переносятся. Длина = 3·vertex_count."""
        if len(new_positions) != self.vertex_count * 3:
            raise MalformedError("with_positions: length %d ≠ 3·vertex_count %d"
                                 % (len(new_positions), self.vertex_count * 3))
        ch = {}
        for name, (comp, arr) in self.channels.items():
            if name in _STALE_ON_MOVE:
                continue
            ch[name] = (comp, _array.array(arr.typecode, arr))
        cp = PolyMesh(_array.array(new_positions.typecode, new_positions)
                      if hasattr(new_positions, "typecode")
                      else _array.array("f", new_positions),
                      self.vertex_count,
                      _array.array(self.v_half.typecode, self.v_half),
                      _array.array(self.f_half.typecode, self.f_half),
                      _array.array(self.f_smoothing.typecode, self.f_smoothing),
                      _array.array(self.f_material.typecode, self.f_material),
                      _array.array(self.he_vertex.typecode, self.he_vertex),
                      _array.array(self.he_face.typecode, self.he_face),
                      _array.array(self.he_next.typecode, self.he_next),
                      _array.array(self.he_twin.typecode, self.he_twin),
                      ch, corners=self._corners.copy())
        cp._adopt_face_cols(self.faces.copy().columns())   # грани те же — их колонки тоже
        return cp


def _polymesh_from_faces_list(positions, faces, h=None):
    """Собрать PolyMesh из позиций (array f) и списка граней (списки индексов CCW). Хелпер C-4.3."""
    hh = _builder_h(h)
    return PolyMesh.from_faces(hh, positions, len(positions) // 3, faces)


# ─────────────────────────────────────────────────────────────────────────────
# MultiObject (TD-4.4): объект-контейнер с несколькими ТЕЛАМИ (элементами),
# как Editable Poly / несколько элементов в 3ds Max.
#
# Каждое тело — самостоятельный SceneObject (меш, генератор, стек, другой контейнер).
# provide() объединяет геометрию всех тел: позиции конкатенируются, индексы КАЖДОГО
# тела сдвигаются на число уже добавленных вершин, группы сглаживания склеиваются
# как есть. Тела НЕ делят вершин (у каждого свой диапазон) — поэтому сглаживание
# между телами физически невозможно (нет общего ребра), и биты групп можно
# переисполь­зовать без коллизий: пересечение масок сработало бы только на ОБЩЕЙ
# вершине, а её между телами нет.
# ─────────────────────────────────────────────────────────────────────────────

def _poly_to_mesh(pm, h):
    """
    Триангулировать PolyMesh в Mesh (позиции те же, грани → треугольники веером,
    группа и material грани раздаются дочерним). Используется там, где нужен именно
    треугольный Mesh (MultiObject, convert_to_mesh). PolyMesh→Mesh тривиально.
    """
    g = pm.provide(["triangles", "positions"])
    idx = g["triangles"]
    tsm = pm.triangle_smoothing
    faces = pm.faces.copy()
    # прежняя договорённость PolyMesh: «все грани материала 0» = материала не задано (None)
    if all(x == 0 for x in pm.f_material):
        faces.remove("material_id")
    mesh = Mesh(pm.positions, pm.vertex_count, idx, len(idx) // 3,
                dict(pm.channels),
                smoothing=_array.array("I", tsm) if tsm is not None else None,
                faces=faces, tri_face=_array.array("I", pm.tri_face),
                corners=pm.tri_corners if pm.corners.keys() else None)   # углы: веер → полурёбра
    return mesh


# ─────────────────────────────────────────────────────────────────────────────
# 14. ОБРАБОТКА МЕША (PLAN §6½.1): сварка вершин, чистка, пересчёт нормалей.
#     Операции kernel → kernel, под серотонином/кортизолом. Нужны STL-супу
#     (несвязанные вершины) и как фундамент упрощения/hidden-line.
# ─────────────────────────────────────────────────────────────────────────────

def weld_vertices(h, mesh, tolerance=1e-6):
    """
    Слить совпадающие (в пределах tolerance) вершины → общие. Каналы усредняются
    по слитым (нормаль — перенормируется). v1: сварка по позиции. Возвращает Mesh.
    """
    vc = mesh.vertex_count
    if vc == 0:
        return mesh
    h.bits_cost(vc, 30)
    h.stress()
    h.stress_amount(vc / 256.0)
    pos = mesh.positions
    inv = (1.0 / tolerance) if tolerance > 0 else 1e12
    keymap = {}
    remap = h.alloc_array("I", vc, 0)
    new_vc = 0
    for i in range(vc):
        b = i * 3
        key = (int(round(pos[b] * inv)),
               int(round(pos[b + 1] * inv)),
               int(round(pos[b + 2] * inv)))
        nv = keymap.get(key)
        if nv is None:
            nv = new_vc; keymap[key] = nv; new_vc += 1
        remap[i] = nv
        if (i & 0x3fff) == 0:
            h.stress()
            h.stress_amount(15)
    new_pos = h.alloc_array("f", 3 * new_vc, 0.0)
    counts = h.alloc_array("I", new_vc, 0)
    acc = {}
    for name, (comp, arr) in mesh.channels.items():
        acc[name] = (comp, h.alloc_array("f", comp * new_vc, 0.0))
    for i in range(vc):
        nv = remap[i]; b = i * 3; nb = nv * 3
        new_pos[nb] += pos[b]; new_pos[nb + 1] += pos[b + 1]; new_pos[nb + 2] += pos[b + 2]
        counts[nv] += 1
        for name, (comp, arr) in mesh.channels.items():
            dst = acc[name][1]; sb = i * comp; db = nv * comp
            for c in range(comp):
                dst[db + c] += arr[sb + c]
    for nv in range(new_vc):
        cnt = counts[nv] or 1
        nb = nv * 3
        new_pos[nb] /= cnt; new_pos[nb + 1] /= cnt; new_pos[nb + 2] /= cnt
    new_channels = {}
    for name, (comp, a) in acc.items():
        if name == "normal":
            for nv in range(new_vc):
                db = nv * 3
                nx, ny, nz = a[db], a[db + 1], a[db + 2]
                L = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
                a[db] = nx / L; a[db + 1] = ny / L; a[db + 2] = nz / L
        else:
            for nv in range(new_vc):
                cnt = counts[nv] or 1
                db = nv * comp
                for c in range(comp):
                    a[db + c] /= cnt
        new_channels[name] = (comp, a)
    idx = mesh.indices
    ic = len(idx)
    h.bits_cost(ic, 30); h.charge(ic * 4)
    new_idx = _array.array("I", (remap[idx[k]] for k in range(ic)))
    # маски граней ОБЯЗАНЫ пережить сварку: иначе она навсегда скруглит острое ребро
    # (компенсируется тем, что compute_normals расщепит вершины обратно по маскам).
    sm = _array.array("I", mesh.smoothing) if mesh.smoothing is not None else None
    return Mesh(new_pos, new_vc, new_idx, mesh.triangle_count, new_channels, smoothing=sm,
                **_carry_tris(mesh))


def clean_mesh(h, mesh, area_eps=1e-12):
    """Выкинуть вырожденные (нулевая площадь / повторный индекс) треугольники."""
    idx = mesh.indices; pos = mesh.positions
    tc = mesh.triangle_count
    h.stress()
    h.stress_amount(tc / 256.0)
    keep = []
    keep_t = []
    ii = 0
    for t in range(tc):
        a = idx[ii]; b = idx[ii + 1]; c = idx[ii + 2]; ii += 3
        if a == b or b == c or a == c:
            continue
        ax, ay, az = pos[a * 3], pos[a * 3 + 1], pos[a * 3 + 2]
        bx, by, bz = pos[b * 3], pos[b * 3 + 1], pos[b * 3 + 2]
        cx, cy, cz = pos[c * 3], pos[c * 3 + 1], pos[c * 3 + 2]
        ux, uy, uz = bx - ax, by - ay, bz - az
        vx, vy, vz = cx - ax, cy - ay, cz - az
        nx = uy * vz - uz * vy; ny = uz * vx - ux * vz; nz = ux * vy - uy * vx
        if (nx * nx + ny * ny + nz * nz) < area_eps:
            continue
        keep.extend((a, b, c))
        keep_t.append(t)
    new_tc = len(keep) // 3
    h.bits_cost(len(keep), 30); h.charge(len(keep) * 4)
    new_idx = _array.array("I", keep)
    sm = (_array.array("I", (mesh.smoothing[t] for t in keep_t))
          if mesh.smoothing is not None else None)      # маски выживших граней
    return Mesh(mesh.positions, mesh.vertex_count, new_idx, new_tc,
                dict(mesh.channels), smoothing=sm, **_carry_tris(mesh, keep_t))


def mesh_to_poly(h, mesh, coplanar_angle_deg=1.0, weld_tol=1e-6):
    """
    Mesh → PolyMesh (P3): собрать N-угольные грани из треугольного супа. ЭВРИСТИКА
    (не идеал — Макс хранит грани явно, probe3; из треугольников их приходится
    УГАДЫВАТЬ). Критерий склейки (Дмитрий): соседние треугольники — одна грань, если
    (1) КОПЛАНАРНЫ (угол нормалей < coplanar_angle_deg) И (2) в ОДНОЙ группе сглаживания.

    Шаги: weld вершин → наращивание регионов по критерию → периметр региона в цикл →
    from_faces (там же расщепление non-manifold, как Макс). Открытые края переживают.
    (3) Ключи углов (АРХ §22.7а) по общему ребру совпадают: шов развёртки — граница грани;
    углы многоугольника — из углов его треугольников.
    (4) Грани-источники (`tri_face`) — тоже граница: многоугольник не сливает две грани и несёт
    строку своей (АРХ §23.2); у треугольного супа слитая грань берёт строку первого треугольника.
    """
    h.stress()
    welded = weld_vertices(h, mesh, tolerance=weld_tol)
    idx = welded.indices
    tc = welded.triangle_count
    pos = welded.positions
    sm = welded.smoothing
    mid = welded.material_id
    wtf = welded.tri_face
    ccols = [(n, comp, data) for n, (comp, data) in sorted(welded.corners.columns().items())]
    h.bits_cost(tc, 30)
    h.stress_amount(tc / 128.0)

    cos_thr = math.cos(math.radians(coplanar_angle_deg))

    # нормаль каждого треугольника (единичная)
    def tri_normal(t):
        b = t * 3
        a0, a1, a2 = idx[b], idx[b + 1], idx[b + 2]
        ax, ay, az = pos[a0*3], pos[a0*3+1], pos[a0*3+2]
        bx, by, bz = pos[a1*3], pos[a1*3+1], pos[a1*3+2]
        cx, cy, cz = pos[a2*3], pos[a2*3+1], pos[a2*3+2]
        ux, uy, uz = bx-ax, by-ay, bz-az
        vx, vy, vz = cx-ax, cy-ay, cz-az
        nx = uy*vz - uz*vy; ny = uz*vx - ux*vz; nz = ux*vy - uy*vx
        L = math.sqrt(nx*nx + ny*ny + nz*nz) or 1.0
        return (nx/L, ny/L, nz/L)

    normals = [tri_normal(t) for t in range(tc)]

    # смежность НАПРАВЛЕННОГО ребра → треугольник (для склейки соседей по общему ребру)
    edge_tri = {}
    for t in range(tc):
        b = t * 3
        a0, a1, a2 = idx[b], idx[b+1], idx[b+2]
        for (u, v) in ((a0, a1), (a1, a2), (a2, a0)):
            edge_tri[(u, v)] = t

    def corner_at(t, vtx):
        """Значения всех ключей углов треугольника t в его вершине vtx."""
        b = t * 3
        r = b if idx[b] == vtx else (b + 1 if idx[b + 1] == vtx else b + 2)
        return tuple(v for _n, comp, data in ccols for v in data[r * comp:(r + 1) * comp])

    def same_face(t1, t2, u, v):
        # шов углов по общему ребру (u, v) — граница грани
        if ccols and (corner_at(t1, u) != corner_at(t2, u) or corner_at(t1, v) != corner_at(t2, v)):
            return False
        # грани-источники — граница (АРХ §23.2)
        if wtf is not None and wtf[t1] != wtf[t2]:
            return False
        # копланарность
        n1 = normals[t1]; n2 = normals[t2]
        if n1[0]*n2[0] + n1[1]*n2[1] + n1[2]*n2[2] < cos_thr:
            return False
        # одна группа сглаживания (если группы заданы; иначе только копланарность)
        if sm is not None and sm[t1] != sm[t2]:
            return False
        return True

    # наращивание регионов: BFS по общим рёбрам с критерием same_face
    region = _array.array("i", [-1]) * tc
    regions = []                                   # список списков треугольников
    for seed in range(tc):
        if region[seed] != -1:
            continue
        rid = len(regions)
        stack = [seed]; region[seed] = rid; members = [seed]
        while stack:
            t = stack.pop()
            b = t * 3
            a0, a1, a2 = idx[b], idx[b+1], idx[b+2]
            for (u, v) in ((a0, a1), (a1, a2), (a2, a0)):
                nb = edge_tri.get((v, u))          # сосед по этому ребру (обратное напр.)
                if nb is not None and region[nb] == -1 and same_face(t, nb, u, v):
                    region[nb] = rid; stack.append(nb); members.append(nb)
        regions.append(members)
        h.stress()

    # периметр каждого региона: граничные рёбра (нет соседа В ТОМ ЖЕ регионе) → цикл
    faces = []
    face_sm = []
    face_mid = []
    face_rows = []                                 # на грань: строка таблицы граней-источников
    face_corners = []                              # на грань: значения углов по её вершинам
    for rid, members in enumerate(regions):
        # собрать НАПРАВЛЕННЫЕ граничные рёбра региона
        boundary = {}                              # u -> v (следующая вершина по контуру)
        mset = set(members)
        for t in members:
            b = t * 3
            a0, a1, a2 = idx[b], idx[b+1], idx[b+2]
            for (u, v) in ((a0, a1), (a1, a2), (a2, a0)):
                nb = edge_tri.get((v, u))
                if nb is None or nb not in mset:   # ребро на границе региона
                    boundary[u] = v
        if not boundary:
            continue
        # сшить рёбра в цикл (u->v->...) — грань как последовательность вершин
        start = next(iter(boundary))
        loop = [start]
        cur = boundary[start]
        guard = 0
        ok = True
        while cur != start:
            loop.append(cur)
            nxt = boundary.get(cur)
            if nxt is None:                        # разрыв контура (сложная топология)
                ok = False; break
            cur = nxt
            guard += 1
            if guard > len(boundary) + 1:
                ok = False; break
        if not ok or len(loop) < 3:
            # эвристика не сложила контур → отдаём треугольники региона как есть
            for t in members:
                b = t * 3
                faces.append([idx[b], idx[b+1], idx[b+2]])
                face_sm.append(sm[t] if sm is not None else 0)
                face_mid.append(mid[t] if mid is not None else 0)
                face_rows.append(wtf[t] if wtf is not None else t)
                if ccols:
                    face_corners.append([corner_at(t, idx[b + j]) for j in range(3)])
            continue
        faces.append(loop)
        if ccols:
            at = {}
            for t in members:
                for j in range(3):
                    at.setdefault(idx[t * 3 + j], corner_at(t, idx[t * 3 + j]))
            face_corners.append([at[v] for v in loop])
        face_sm.append(sm[members[0]] if sm is not None else 0)
        face_mid.append(mid[members[0]] if mid is not None else 0)
        face_rows.append(wtf[members[0]] if wtf is not None else members[0])
        h.stress()

    ftab = welded.faces.subset(face_rows)
    ftab.remove("material_id")
    _split_lineage(ftab, face_rows)
    face_sm_arr = _array.array("I", face_sm)
    face_mid_arr = _array.array("I", face_mid)
    corners = None
    if ccols:
        corners = {}
        off = 0
        for n, comp, data in ccols:
            col = _array.array(data.typecode)
            for fc in face_corners:
                for vals in fc:
                    col.extend(vals[off:off + comp])
            corners[n] = (comp, col)
            off += comp
    return PolyMesh.from_faces(h, welded.positions, welded.vertex_count, faces,
                               smoothing=face_sm_arr, material_id=face_mid_arr,
                               channels=dict(welded.channels), corners=corners, face_table=ftab)


# ─────────────────────────────────────────────────────────────────────────────
# МУТИРУЮЩИЕ АТОМЫ half-edge (P4.2): низкоуровневые операции, изменяющие топологию
# PolyMesh НА МЕСТЕ. На них строятся операции моделинга (bevel и пр., P5+).
#
# Каждый атом — ПРОЦЕСС (§8): списывает серотонин за работу, оставляет инварианты
# целыми (проверяемо через validate). Атом мутирует переданный PolyMesh; безопасность
# «оригинал цел при сбое» — забота ОПЕРАЦИИ (она копирует до мутации, P4.3), не атома.
#
# positions/каналы вершины: массивы дорастают (append). Вершины разделяемые.
# ─────────────────────────────────────────────────────────────────────────────

def _pm_add_vertex(h, pm, x, y, z):
    """Добавить вершину в PolyMesh (позиция + слот v_half). Возвращает её индекс.
    Каналы (нормали/uv) новой вершины — нули (операция уточнит при необходимости)."""
    h.stress()
    vi = pm.vertex_count
    pm.positions.append(x); pm.positions.append(y); pm.positions.append(z)
    pm.v_half.append(-1)
    # каналы: дорастить нулями, чтобы длины остались согласованными
    for name, (comp, arr) in pm.channels.items():
        for _c in range(comp):
            arr.append(0.0)
    pm.vertex_count = vi + 1
    return vi


def split_edge(h, pm, he, t=0.5):
    """
    Вставить вершину в ребро, представленное полуребром `he`, в точке t∈(0,1) вдоль
    него (0.5 = середина). Ребро (пара близнецов) распадается на два звена; топология
    обеих смежных граней растёт на одно полуребро. Возвращает индекс новой вершины.

    Механика half-edge. Было в грани A:  a --[he]--> b, next(he) дальше.
    Станет:  a --[he]--> w --[he2]--> b.  Симметрично в грани B через twin.
    Инварианты (§3.2/§3.3) сохраняются; validate после — зелёный.
    """
    h.stress()
    hv = pm.he_vertex; hf = pm.he_face; hn = pm.he_next; ht = pm.he_twin
    ne = len(hv)
    if he < 0 or he >= ne:
        raise MalformedError("split_edge: half-edge out of range")
    a = hv[he]
    b = hv[hn[he]]                          # вершина, в которую входит he
    # позиция новой вершины — линейная интерполяция вдоль ребра
    p = pm.positions
    ax, ay, az = p[a*3], p[a*3+1], p[a*3+2]
    bx, by, bz = p[b*3], p[b*3+1], p[b*3+2]
    wx = ax + (bx - ax) * t
    wy = ay + (by - ay) * t
    wz = az + (bz - az) * t
    w = _pm_add_vertex(h, pm, wx, wy, wz)

    tw = ht[he]                             # близнец (грань B) или -1
    # углы (АРХ §22.7а): новый угол в каждой грани — интерполяция углов концов ребра В ЭТОЙ грани
    _corner_lerp(pm.corners, he, hn[he], t)   # грань A: a(he) → b(next he), w на доле t

    # новое полуребро he2 в грани A: w -> b, наследует next и грань he
    he2 = ne
    hv.append(w); hf.append(hf[he]); hn.append(hn[he]); ht.append(-1)
    hn[he] = he2                            # a-[he]->w-[he2]->b
    # he теперь идёт a->w (вершина начала не меняется), he2 идёт w->b

    if tw != -1:
        # грань B: было b -[tw]-> a; станет b -[tw]-> w -[tw2]-> a
        tw2 = len(hv)
        _corner_lerp(pm.corners, tw, hn[tw], 1.0 - t)   # грань B: b(tw) → a(next tw), w на доле 1 − t
        hv.append(w); hf.append(hf[tw]); hn.append(hn[tw]); ht.append(-1)
        hn[tw] = tw2
        # tw идёт b->w, tw2 идёт w->a
        # перецепка близнецов: he(a->w) ↔ tw2(w->a); he2(w->b) ↔ tw(b->w)
        ht[he] = tw2; ht[tw2] = he
        ht[he2] = tw; ht[tw] = he2
    # если tw == -1 (открытый край): he и he2 остаются граничными (twin=-1)

    # v_half новой вершины — любое исходящее (he2 выходит из w)
    pm.v_half[w] = he2
    pm._tri_cache = None; pm._norm_cache = None; pm._render_cache = None                    # топология изменилась → кэш триангуляции сброшен
    return w


def _corner_lerp(table, e0, e1, t):
    """Дописать в таблицу углов строку: значение углов e0 → e1 на доле t (АРХ §22.7а)."""
    row = {}
    for name, (comp, data) in table.columns().items():
        a = data[e0 * comp:(e0 + 1) * comp]; b = data[e1 * comp:(e1 + 1) * comp]
        row[name] = [x + (y - x) * t for x, y in zip(a, b)]
    table.append_row(row)


def add_face(h, pm, vertex_loop, smoothing=0, material_id=0, corners=None, face=None):
    """
    Добавить НОВУЮ грань по контуру вершин (список индексов, CCW) к живому PolyMesh.
    `corners` — значения ключей углов новой грани {имя: [значение на вершину контура]}; у меша с
    ключами углов обязательны (тихих нулей нет, АРХ §22.7а).
    `face` — значения колонок граней новой грани {ключ: значение}; не данные `debug_id` и
    `born_from` выдаются сами (новый id, без родителя), прочие колонки меша — обязательны.
    Полурёбра грани сшиваются с уже существующими ОТКРЫТЫМИ рёбрами-близнецами
    (где противоположное направление b→a есть и свободно) — так грань «прирастает» к
    сетке. Возвращает индекс новой грани.

    Атом для операций (bevel заполняет промежутки скосов новыми гранями). Non-manifold
    не создаётся: если противоположное ребро уже занято близнецом, новое остаётся
    граничным (twin=-1), как при сборке.
    """
    h.stress()
    k = len(vertex_loop)
    if k < 3:
        raise MalformedError("add_face: face with <3 vertices")
    if k > 64:                              # крупная грань — оплатить размер (§7/§22)
        h.bits_cost(k, 30)
        h.stress_amount(k / 256.0)
    hv = pm.he_vertex; hf = pm.he_face; hn = pm.he_next; ht = pm.he_twin
    vc = pm.vertex_count
    for a in vertex_loop:
        if a < 0 or a >= vc:
            raise MalformedError("add_face: vertex index out of range")
    given = corners or {}
    if any(len(list(v)) != k for v in given.values()):
        raise MalformedError("add_face: corners — one value per contour vertex")
    rows = [{name: list(vals)[j] for name, vals in given.items()} for j in range(k)]
    if set(given) != pm.corners.keys():               # проверка ДО мутации топологии
        raise MalformedError("add_face: corners of the new face — exactly the mesh corner keys %s, given %s"
                             % (sorted(pm.corners.keys()), sorted(given)))
    fi = pm.face_count
    frow = dict(face or {})
    cols = pm.faces.columns()
    if "debug_id" in cols:
        frow.setdefault("debug_id", stable_id("+%d" % fi))
    if BORN_FROM in cols:
        frow.setdefault(BORN_FROM, 0)
    extra = set(cols) - {"material_id"}
    if set(frow) != extra:
        raise MalformedError("add_face: face values — exactly the mesh columns %s, given %s"
                             % (sorted(extra), sorted(frow)))
    for r in rows:
        pm.corners.append_row(r)
    for k in extra:
        comp, data = cols[k]
        v = frow[k]
        if isinstance(data, list):
            data.append(v)
        else:
            data.extend(tuple(v) if isinstance(v, (tuple, list)) else (v,))
    base = len(hv)
    # построить карту существующих направленных рёбер → полуребро (для поиска близнецов)
    # (строим по факту: ищем открытое противоположное ребро среди уже имеющихся)
    dir_map = {}
    for e in range(base):
        dir_map[(hv[e], hv[hn[e]])] = e
    for j in range(k):
        a = vertex_loop[j]
        e = base + j
        hv.append(a); hf.append(fi); hn.append(base + (j + 1) % k); ht.append(-1)
        if pm.v_half[a] == -1:
            pm.v_half[a] = e
    # сшить близнецов: ребро (a,b) новой грани ↔ открытое (b,a) существующее
    for j in range(k):
        a = vertex_loop[j]; b = vertex_loop[(j + 1) % k]
        e = base + j
        opp = dir_map.get((b, a))
        if opp is not None and ht[opp] == -1:
            ht[e] = opp; ht[opp] = e
    pm.f_half.append(base)
    pm.f_smoothing.append(smoothing)
    pm.f_material.append(material_id)
    pm.face_count = fi + 1
    pm._tri_cache = None; pm._norm_cache = None; pm._render_cache = None
    return fi


def _newell_normal(pts):
    """
    Нормаль многоугольника методом Ньюэлла (Graphics Gems III) — устойчива к
    неплоским и коллинеарным вершинам. pts — список Vec3 (вершины грани по кругу).
    Возвращает ЕДИНИЧНУЮ нормаль (Vec3). Компоненты ∝ площадям проекций на yz/zx/xy.
    """
    nx = ny = nz = 0.0
    k = len(pts)
    for i in range(k):
        a = pts[i]; b = pts[(i + 1) % k]
        nx += (a.y - b.y) * (a.z + b.z)
        ny += (a.z - b.z) * (a.x + b.x)
        nz += (a.x - b.x) * (a.y + b.y)
    n = Vec3(nx, ny, nz)
    L = n.length()
    if L < 1e-15:
        return Vec3(0.0, 0.0, 1.0)              # вырожденная грань — условная нормаль
    return n * (1.0 / L)


def _poly_face_normal(pm, f):
    """Нормаль грани f меша pm методом Ньюэлла (собирает вершины грани по кругу)."""
    vs = pm.face_vertices(f)
    pts = [Vec3(pm.positions[v*3], pm.positions[v*3+1], pm.positions[v*3+2]) for v in vs]
    return _newell_normal(pts)


def compute_normals(h, mesh):
    """
    Нормали вершин по алгоритму `VNormal` из SDK 3ds Max (SMOOTHING_micro3d.md §2).

    У вершины может быть НЕСКОЛЬКО нормалей — по одной на каждую несовпадающую группу
    сглаживания, сошедшуюся в ней. Механика: у вершины список (нормаль, маска). Грань с
    маской m ищет в списке нормаль, чья маска ПЕРЕСЕКАЕТСЯ с m: нашлась — нормаль грани
    прибавляется, биты объединяются по ИЛИ; не нашлась — заводится НОВАЯ нормаль вершины.

    Маска 0 не пересекается ни с чем (0 & 0 == 0) → каждая такая грань получает свою
    нормаль → поверхность ГРАНЁНАЯ. «Нет групп = гранёно» — следствие алгоритма, а не
    отдельное правило. mesh.smoothing = None трактуется как все нули.

    Вершины при этом РАСЩЕПЛЯЮТСЯ: на выходе их может быть больше, чем на входе
    (обод цилиндра: одна вершина → две, нормаль вбок и нормаль вверх). Так же делает Max.
    Тем же расщеплением углы (АРХ §22.7а) становятся ключами вершин: шов UV — разные вершины.
    """
    return _split_vertices(h, mesh, recompute_normals=True)


def _split_vertices(h, mesh, recompute_normals=True):
    """
    ОДНА функция расщепления вершин рендер-меша (АРХ §22.7а). Запись вершины результата =
    (вершина, слот нормали, значения ВСЕХ ключей углов). Слот нормали — по маскам групп (VNormal,
    см. `compute_normals`) и от углов НЕ зависит: шов развёртки режет вершину, но не сглаживание
    (нормаль записи — нормаль её слота, как у Макса: каналы развёртки независимы от нормалей).
    `recompute_normals=False` — нормаль вершины своя (ключ `normal` переносится как прочие), слот
    один на вершину. Ключи углов → ключи вершин результата с теми же именами; у результата углов
    нет. Без углов и с `recompute_normals=True` — прежний `compute_normals` бит-в-бит.
    """
    vc = mesh.vertex_count; pos = mesh.positions; idx = mesh.indices
    tc = mesh.triangle_count
    sg = mesh.smoothing
    h.stress()
    h.stress_amount((vc + tc)   / 256.0)
    ccols = [(name, comp, data) for name, (comp, data) in
             sorted(getattr(mesh, "tri_corners", PropertyTable(0)).columns().items())]
    if ccols:
        h.stress_amount(3 * tc * len(ccols) / 256.0)

    # ── проход 1: накопление нормалей с расщеплением по маскам; внутри слота — по углам ──
    vlists = [[] for _ in range(vc)]      # вершина → [[nx,ny,nz,mask,{углы: подзапись}], ...]
    corner = h.alloc_array("I", tc * 3, 0)   # (треугольник,угол) → номер слота нормали
    csub = h.alloc_array("I", tc * 3, 0) if ccols else None   # → подзапись слота по углам
    ii = 0
    for t in range(tc):
        a = idx[ii]; b = idx[ii + 1]; c = idx[ii + 2]
        if recompute_normals:
            ax, ay, az = pos[a * 3], pos[a * 3 + 1], pos[a * 3 + 2]
            bx, by, bz = pos[b * 3], pos[b * 3 + 1], pos[b * 3 + 2]
            cx, cy, cz = pos[c * 3], pos[c * 3 + 1], pos[c * 3 + 2]
            ux, uy, uz = bx - ax, by - ay, bz - az
            vx, vy, vz = cx - ax, cy - ay, cz - az
            # нормаль грани НЕ нормируем: длина = 2·площадь → площадное взвешивание
            nx = uy * vz - uz * vy; ny = uz * vx - ux * vz; nz = ux * vy - uy * vx
            m = sg[t] if sg is not None else 0
        else:
            nx = ny = nz = 0.0; m = -1                # слот — только по углам
        for k, vi in enumerate((a, b, c)):
            ck = ()
            if ccols:
                r = ii + k
                ck = tuple(v for _n, comp, data in ccols for v in data[r * comp:(r + 1) * comp])
            lst = vlists[vi]
            slot = -1
            if m:                                   # маска 0 не сливается ни с чем
                for j, e in enumerate(lst):
                    if e[3] & m:
                        slot = j; break
            if slot < 0:
                lst.append([nx, ny, nz, m, {ck: 0}])
                slot = len(lst) - 1
                e = lst[slot]
            else:
                e = lst[slot]
                e[0] += nx; e[1] += ny; e[2] += nz
                e[3] |= m                           # биты объединяются по ИЛИ
            corner[ii + k] = slot
            if ccols:
                subs = e[4]
                sub = subs.get(ck)
                if sub is None:
                    sub = subs[ck] = len(subs)
                csub[ii + k] = sub
        ii += 3

    # ── проход 2: расщеплённые вершины → новые массивы ──────────────────────────
    # запись = (слот нормали, подзапись по углам); без углов у слота одна подзапись
    base = h.alloc_array("I", vc + 1, 0)
    slot_off = [None] * vc if ccols else None
    total = 0
    for v in range(vc):
        base[v] = total
        lst = vlists[v]
        if ccols and lst:
            offs = []
            n = 0
            for e in lst:
                offs.append(n)
                n += len(e[4])
            slot_off[v] = offs
        else:
            n = len(lst)
        total += n if n else 1                      # изолированная вершина остаётся
    base[vc] = total
    h.bits_cost(total, 30)
    h.charge(total * 3 * 4 * 2)                     # позиции + нормали, ДО аллокации
    new_pos = h.alloc_array("f", total * 3)
    nrm = h.alloc_array("f", total * 3, 0.0) if recompute_normals else None
    new_channels = {}
    for name, (comp, arr) in mesh.channels.items():
        if name == "normal" and recompute_normals:
            continue                                # перезапишем
        new_channels[name] = (comp, h.alloc_array(arr.typecode, total * comp, 0))
    for name, comp, data in ccols:
        new_channels[name] = (comp, h.alloc_array(data.typecode, total * comp, 0))
    for v in range(vc):
        lst = vlists[v] or [[0.0, 0.0, 1.0, 0, {(): 0}]]
        o = base[v]
        for e in lst:
            if recompute_normals:
                L = math.sqrt(e[0]*e[0] + e[1]*e[1] + e[2]*e[2])
            for ck in (e[4] if ccols else ((),)):    # подзаписи слота — в порядке появления
                new_pos[o * 3] = pos[v * 3]
                new_pos[o * 3 + 1] = pos[v * 3 + 1]
                new_pos[o * 3 + 2] = pos[v * 3 + 2]
                if recompute_normals and L > 0.0:   # нормаль слота — всем его подзаписям
                    nrm[o * 3] = e[0] / L; nrm[o * 3 + 1] = e[1] / L; nrm[o * 3 + 2] = e[2] / L
                for name, (comp, arr) in mesh.channels.items():
                    if name == "normal" and recompute_normals:
                        continue
                    dst = new_channels[name][1]
                    for cc in range(comp):
                        dst[o * comp + cc] = arr[v * comp + cc]
                if ck:                              # углы этой записи → ключи вершины
                    q = 0
                    for name, comp, _d in ccols:
                        dst = new_channels[name][1]
                        for cc in range(comp):
                            dst[o * comp + cc] = ck[q]; q += 1
                o += 1
    new_idx = h.alloc_array("I", tc * 3, 0)
    if ccols:
        for k in range(tc * 3):
            v = idx[k]
            new_idx[k] = base[v] + slot_off[v][corner[k]] + csub[k]
    else:
        for k in range(tc * 3):
            new_idx[k] = base[idx[k]] + corner[k]
    if recompute_normals:
        new_channels["normal"] = (3, nrm)
    sm = _array.array("I", sg) if sg is not None else None
    carried = _carry_tris(mesh)
    carried.pop("corners", None)                    # углы стали ключами вершин
    return Mesh(new_pos, total, new_idx, tc, new_channels, smoothing=sm, **carried)


def compute_tangents(h, mesh, key="uv"):
    """КАСАТЕЛЬНЫЙ БАЗИС (АРХ §22.7). Mesh с нормалями и ключом вершин `key` → тот же меш (общие
    массивы) + ключ `tangent`: 4 числа — единичный T ⟂ N (рост u) и знак w битангента
    (B = w·(N × T) — рост v). Строится по рендер-мешу (после расщепления по углам §22.7а: шов
    развёртки — разные вершины, касательные через шов не смешиваются), раз на меш (кэш рендер-меша,
    как `edge_table`), не во время кадра (§22.8). Математика открытая: для треугольника с рёбрами
    e1, e2 и приращениями (du1, dv1), (du2, dv2) — T ∝ (e1·dv2 − e2·dv1)/r, B ∝ (e2·du1 − e1·du2)/r,
    r = du1·dv2 − du2·dv1; накопление в вершинах, Грам — Шмидт к нормали, знак — по B. Вырожденная
    развёртка — любой вектор ⟂ N (детерминированно), знак +1. Нет нормалей или развёртки → меш
    как есть."""
    nrm = mesh.channel("normal")
    uvc = mesh.channels.get(key)
    if nrm is None or uvc is None or uvc[0] < 2:
        return mesh
    comp, uv = uvc
    vc = mesh.vertex_count; tc = mesh.triangle_count
    pos = mesh.positions; idx = mesh.indices
    h.stress()
    h.stress_amount((vc + tc) / 256.0)
    h.bits_cost(vc, 30)
    tan = [0.0] * (3 * vc)
    bit = [0.0] * (3 * vc)
    for t in range(tc):
        a = idx[3 * t]; b = idx[3 * t + 1]; c = idx[3 * t + 2]
        e1 = (pos[3 * b] - pos[3 * a], pos[3 * b + 1] - pos[3 * a + 1], pos[3 * b + 2] - pos[3 * a + 2])
        e2 = (pos[3 * c] - pos[3 * a], pos[3 * c + 1] - pos[3 * a + 1], pos[3 * c + 2] - pos[3 * a + 2])
        du1 = uv[comp * b] - uv[comp * a]; dv1 = uv[comp * b + 1] - uv[comp * a + 1]
        du2 = uv[comp * c] - uv[comp * a]; dv2 = uv[comp * c + 1] - uv[comp * a + 1]
        r = du1 * dv2 - du2 * dv1
        if r == 0.0:
            continue
        ir = 1.0 / r
        sx = (e1[0] * dv2 - e2[0] * dv1) * ir; sy = (e1[1] * dv2 - e2[1] * dv1) * ir
        sz = (e1[2] * dv2 - e2[2] * dv1) * ir
        qx = (e2[0] * du1 - e1[0] * du2) * ir; qy = (e2[1] * du1 - e1[1] * du2) * ir
        qz = (e2[2] * du1 - e1[2] * du2) * ir
        for v in (a, b, c):
            o = 3 * v
            tan[o] += sx; tan[o + 1] += sy; tan[o + 2] += sz
            bit[o] += qx; bit[o + 1] += qy; bit[o + 2] += qz
    out = h.alloc_array("f", 4 * vc, 0.0)
    for v in range(vc):
        o = 3 * v
        nx, ny, nz = nrm[o], nrm[o + 1], nrm[o + 2]
        tx, ty, tz = tan[o], tan[o + 1], tan[o + 2]
        d = tx * nx + ty * ny + tz * nz
        tx -= nx * d; ty -= ny * d; tz -= nz * d
        ln = math.sqrt(tx * tx + ty * ty + tz * tz)
        if ln <= 1e-20:                            # развёртка вырождена — любой ⟂ N
            ax = (1.0, 0.0, 0.0) if abs(nx) < 0.9 else (0.0, 1.0, 0.0)
            d = ax[0] * nx + ax[1] * ny + ax[2] * nz
            tx = ax[0] - nx * d; ty = ax[1] - ny * d; tz = ax[2] - nz * d
            ln = math.sqrt(tx * tx + ty * ty + tz * tz) or 1.0
        tx /= ln; ty /= ln; tz /= ln
        # знак: B (из развёртки) по ту же сторону, что N × T, — правая тройка
        cx = ny * tz - nz * ty; cy = nz * tx - nx * tz; cz = nx * ty - ny * tx
        w = -1.0 if cx * bit[o] + cy * bit[o + 1] + cz * bit[o + 2] < 0.0 else 1.0
        q = 4 * v
        out[q] = tx; out[q + 1] = ty; out[q + 2] = tz; out[q + 3] = w
    ch = dict(mesh.channels)
    ch["tangent"] = (4, out)
    return Mesh(mesh.positions, vc, idx, tc, ch, smoothing=mesh.smoothing, **_carry_tris(mesh))


def auto_smooth(h, mesh, angle_deg=45.0):
    """
    АВТОСГЛАЖИВАНИЕ (как кнопка Auto Smooth в 3ds Max). НЕ считает нормали — он
    НАЗНАЧАЕТ ГРУППЫ: соседние грани с двугранным углом меньше порога попадают в одну
    группу, иначе разъезжаются. Позже обернётся модификатором (ветка TD-4).

    Раскраска: сначала связные области «гладкой смежности», потом жадная раскраска
    графа соседства областей — соприкасающиеся области обязаны получить РАЗНЫЕ биты,
    несоприкасающиеся могут переиспользовать один (поэтому в Максе обе крышки — группа 5).
    32 бита, как в Максе; если не хватило — циклим (Max ведёт себя так же).
    Возвращает Mesh с проставленным smoothing.
    """
    tc = mesh.triangle_count; idx = mesh.indices; pos = mesh.positions
    h.stress()
    h.stress_amount(tc / 128.0)
    h.bits_cost(tc, 30)
    cos_thr = math.cos(math.radians(float(angle_deg)))

    def fnorm(t):
        """Нормаль грани; None для ВЫРОЖДЕННОЙ (нулевая площадь). Вырожденные грани
        (полюсные «призраки» сеточных сфер) обязаны НЕ создавать ложных острых рёбер."""
        a = idx[t*3]; b = idx[t*3+1]; c = idx[t*3+2]
        if a == b or b == c or a == c:
            return None
        ax, ay, az = pos[a*3], pos[a*3+1], pos[a*3+2]
        ux = pos[b*3]-ax; uy = pos[b*3+1]-ay; uz = pos[b*3+2]-az
        vx = pos[c*3]-ax; vy = pos[c*3+1]-ay; vz = pos[c*3+2]-az
        nx = uy*vz-uz*vy; ny = uz*vx-ux*vz; nz = ux*vy-uy*vx
        L2 = nx*nx+ny*ny+nz*nz
        if L2 < 1e-24:
            return None
        L = math.sqrt(L2)
        return (nx/L, ny/L, nz/L)

    fn = [fnorm(t) for t in range(tc)]
    edge = {}
    for t in range(tc):
        for k in range(3):
            u = idx[t*3+k]; v = idx[t*3+(k+1) % 3]
            key = (u, v) if u < v else (v, u)
            edge.setdefault(key, []).append(t)
    smooth_adj = [[] for _ in range(tc)]     # гладкая смежность
    hard_adj = [[] for _ in range(tc)]       # острая смежность
    for faces in edge.values():
        if len(faces) != 2:
            continue
        t0, t1 = faces
        if fn[t0] is None or fn[t1] is None:
            smooth_adj[t0].append(t1); smooth_adj[t1].append(t0)   # вырожденная не рвёт
            continue
        d = fn[t0][0]*fn[t1][0] + fn[t0][1]*fn[t1][1] + fn[t0][2]*fn[t1][2]
        if d >= cos_thr:
            smooth_adj[t0].append(t1); smooth_adj[t1].append(t0)
        else:
            hard_adj[t0].append(t1); hard_adj[t1].append(t0)

    comp = [-1] * tc                          # связные области гладкой смежности
    ncomp = 0
    for t in range(tc):
        if comp[t] >= 0:
            continue
        stack = [t]; comp[t] = ncomp
        while stack:
            x = stack.pop()
            for y in smooth_adj[x]:
                if comp[y] < 0:
                    comp[y] = ncomp; stack.append(y)
        ncomp += 1
    h.stress()
    h.stress_amount(ncomp / 32.0)
    # соседство областей через ОСТРЫЕ рёбра → разные биты
    cadj = [set() for _ in range(ncomp)]
    for t in range(tc):
        for y in hard_adj[t]:
            if comp[t] != comp[y]:
                cadj[comp[t]].add(comp[y]); cadj[comp[y]].add(comp[t])
    color = [0] * ncomp
    for ci in range(ncomp):
        used = 0
        for nb in cadj[ci]:
            if nb < ci:
                used |= color[nb]
        bit = 1
        for _ in range(32):
            if not (used & bit):
                break
            bit <<= 1
        if bit > (1 << 31):
            bit = 1                            # 32 бит не хватило — циклим (как Max)
        color[ci] = bit
    sm = h.alloc_array("I", tc, 0)
    for t in range(tc):
        sm[t] = color[comp[t]]
    return Mesh(mesh.positions, mesh.vertex_count, mesh.indices, tc,
                dict(mesh.channels), smoothing=sm, **_carry_tris(mesh))
