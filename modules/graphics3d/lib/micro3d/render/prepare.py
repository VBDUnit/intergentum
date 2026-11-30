# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.prepare — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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
from ..core.ident import (UniqueNames)
from ..core.linalg import (Vec3, _mat4_mul, normal_matrix as _normal_matrix)
from ..materials.lobes import (EnvTables)
from .assign import (Assigner)
from .cutout import (Cutout, sampling_salt)
from .shading import (bake_lights)
from .parallel import (TileRunner, chunks)
from ..scene.entity import (is_geometry)
from .camera import (camera_matrices, camera_pv, ortho_toward, resolve_camera)
from ..scene.lights import (counts_as_light, default_lights)
from ..scene.context import (CameraContext)
from ..scene.entity import (SceneObject)
from ..scene.package import (RenderCorePackage)


def translate_scene(scene, camera_node=None, want=("triangles", "positions"),
                    aspect=4.0 / 3.0):
    """
    ЕДИНЫЙ транслятор: сцена → кернел-пакет. Все рендереры ходят через него.

      want — что нужно рендереру ("triangles", "edges", "points", "silhouette", ...).
             Транслятор спрашивает это у каждого объекта РАЗОМ (объект внутри
             переиспользует промежуточные данные) и объединяет по сцене.

    Свет: если в сцене нет источников — подкладываются 2 дефолтных (не рендерер,
          а транслятор, чтобы все рендереры получили одинаковый свет).
    Камера: `render.camera.resolve_camera` — указана → она; иначе активная; камер нет — неявная
            3/4 по всей сцене (в сцену не добавляется). Кернелу отдаётся МАТРИЦА, а не объект.
    """
    had_lights = any(counts_as_light(n.payload) for n in scene.lights())   # правило — scene.lights
    pkg = RenderCorePackage()
    with scene._process(log_px=4096) as h:
        return _translate_impl(scene, camera_node, want, aspect, pkg, h, had_lights)


def _translate_impl(scene, camera_node, want, aspect, pkg, h, had_lights=True):

    # ── камера: одно правило всех рендереров (явная → активная → неявная 3/4) ──
    camera_node = resolve_camera(scene, camera_node, aspect)
    view, proj = camera_matrices(camera_node, aspect)
    pkg.camera_matrix = _mat4_mul(proj, view)
    Wc = camera_node.world_matrix()
    cam_pos = Vec3(*Wc.transform_point(0.0, 0.0, 0.0))
    cam_dir = Vec3(*Wc.transform_dir(0.0, 0.0, -1.0)).normalized()
    pkg.camera_context = CameraContext(position=cam_pos, view_proj=pkg.camera_matrix,
                                       view_dir=cam_dir)

    # ── свет: 0 источников В ИСХОДНОЙ сцене → две дефолтные лампы ────────────
    if had_lights:
        for nd in scene.lights():
            lg = nd.payload
            if not lg.enabled:
                continue
            Wl = nd.world_matrix()
            pos = Vec3(*Wl.transform_point(0.0, 0.0, 0.0))
            direction = Vec3(*Wl.transform_dir(0.0, 0.0, -1.0)).normalized()
            pkg.lights.append((lg, pos, direction))
    else:
        for (lg, d) in default_lights(scene.axes):   # дефолтный свет — забота транслятора
            pkg.lights.append((lg, cam_pos, d))

    # ── геометрия: спрашиваем у каждого объекта РАЗОМ всё, что нужно ─────────
    want = tuple(want)
    for nd in scene.iter_nodes():
        obj = nd.payload
        if not isinstance(obj, SceneObject):
            continue
        if getattr(obj, "viewport_only", False):  # камеры/свет/гизмо — не геометрия
            continue
        can = obj.provides()
        ask = [k for k in want if k in can]
        if not ask:
            continue
        h.stress()
        got = obj.provide(ask, pkg.camera_context)   # ОДИН вызов на объект
        for kind, arr in got.items():
            slot = pkg.data.setdefault(kind, [])
            start = len(slot)
            slot.append((nd, arr))
            pkg.node_ranges.append((nd, kind, start, len(slot)))
        if nd.material is not None and nd.material not in pkg.materials:
            pkg.materials.append(nd.material)
    return pkg


# ─────────────────────────────────────────────────────────────────────────────
# ПАКЕТ РЕНДЕРА (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §1 [2], ТЗ Э5): ЕДИНСТВЕННЫЙ для сканлайна и рейкаста.
# ─────────────────────────────────────────────────────────────────────────────

_NO_CUT = "not computed"     # метка-строка: пакет уходит воркерам, тождество object() не переживёт pickle


class RenderPackage:
    """
    Плоские данные кадра: треугольники в мире (`wp` — 9 float, `wn` — мировые нормали углов,
    9 float), `tri_node`/`tri_local` (узел и номер треугольника в его рендер-меше), `tri_mat`
    (индекс скомпилированного материала; исключённые слоем назначения сюда не попадают),
    `nodes` (рендер-меши узлов — для ключей вершин и граней), `materials` (CompiledMaterial),
    свет, окружение `env` (RGB яркость), программа промахов `miss` (фон-поле и видимое окружение,
    АРХ §22.6; None — промахи несут `clear`), камера. Picklable — уходит воркерам тайлов.
    Для элементов (АРХ §10.4а): `tri_face` — номер грани В ПАКЕТЕ на треугольник
    (`face_base[узел] + локальный номер`), `face_base` — первый номер грани узла, `columns` —
    типы ключей граней и вершин сцены {"face"|"vertex": {ключ: (компоненты, код|None)}},
    `light_names` — уникальные имена источников (ключ `light.<имя>`), `bbox` — габарит мировых
    вершин пакета. Числовые массивы треугольников — плоскости раннера (АРХ §21.4): живут до конца
    рендера. Тени (АРХ_СВЕТ_КАМЕРЫ §3.1): `no_cast`/`no_receive` — номера узлов пакета без
    отбрасывания/приёма тени (None — таких нет).
    """
    __slots__ = ("pv", "cam_pos", "cam_vec", "lights", "light_names", "env", "wp", "wn",
                 "tri_node", "tri_local", "tri_mat", "tri_face", "face_base", "face_counts",
                 "columns", "nodes", "node_names", "materials", "count", "bbox", "miss", "no_cast",
                 "no_receive", "_cut", "_toward", "path", "glass", "_pass_index", "sample_salt", "ao", "color_salts",
                 "envchain", "axes")

    def __init__(self):
        self.miss = None                   # программа промахов кладётся рендером после пакета
        self.envchain = None               # цепочка отражения окружения (ТЗ_ОКРУЖЕНИЕ E3): ставит растр после пакета
        self.axes = None                   # оси сцены (АРХ_ОСИ): небо, лампы по умолчанию, умолчания проекций
        self.path = False                  # интегратор пути (АРХ_РЕНДЕРЕРЫ §2.1): ставит рендерер до `cut`
        self.glass = "presence"            # режим стекла (`render.cutout.GLASS_MODES`) — до `cut`
        self.set_sampling(0)
        self.ao = None                     # лучи элемента ao (`render.trace.AOTest`, АРХ_ПОСТПРОЦЕСС §5)
        self.color_salts = None            # соли палитры узлов пакета (ТЗ_ДИАГНОСТИКА Д4) — `attach_color_salts`
        self._cut = _NO_CUT
        self._toward = _NO_CUT

    @property
    def pass_index(self):
        return self._pass_index

    @pass_index.setter
    def pass_index(self, index):
        self.set_sampling(index)

    def set_sampling(self, pass_index, seed=0):
        """Задать проход и зерно до передачи пакета воркерам тайлов."""
        self._pass_index = pass_index
        self.sample_salt = sampling_salt(pass_index, seed)

    @property
    def toward(self):
        """Направление к камере у ортографии (постоянное, `render.camera.ortho_toward`) или None —
        к камере от точки к `cam_pos` (перспектива, нелинейная). Лениво из `pv`."""
        t = self._toward
        if isinstance(t, str):
            t = self._toward = ortho_toward(self.pv)
        return t

    def to_camera(self, px, py, pz):
        """Единичное направление из точки мира к камере — ОДНО определение на растр (затенение,
        сторона грани, прозрачность)."""
        t = self.toward
        if t is not None:
            return t
        c = self.cam_pos
        dx = c[0] - px; dy = c[1] - py; dz = c[2] - pz
        ln = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
        return (dx / ln, dy / ln, dz / ln)

    @property
    def cut(self):
        """Прозрачность материалов (`render.cutout.Cutout`, АРХ_РЕНДЕРЕРЫ §6.1) — лениво из
        `materials`, O(материалов); None — все фактически непрозрачны (ядра — прежним путём). У
        пакета пути стекло — настоящая граница (лепесток), а не стохастическое существование."""
        c = self._cut
        if isinstance(c, str):
            c = self._cut = Cutout.of(self, self.glass)
        return c


def attach_color_salts(pkg, scene):
    """Соли палитры узлов пакета (`Node.color_salt`, ТЗ_ДИАГНОСТИКА Д4) — в главном, у вызова сборки
    пакета (вне охраняемого места `package`): тот же обход и отбор узлов, что у сборки; совпадение
    сверяется по числу узлов. O(узлов сцены) — обход оплачивает `iter_nodes`."""
    salts = tuple(nd.color_salt for nd in scene.iter_nodes() if is_geometry(nd.payload))
    if len(salts) != len(pkg.node_names):
        raise MalformedError("render package: scene nodes diverged from the package (%d ≠ %d)" % (len(salts), len(pkg.node_names)))
    pkg.color_salts = salts
    return pkg


def _note_columns(acc, table):
    """Типы ключей таблицы в общий словарь пакета: (компоненты, код array | None — не число).
    Разные типы одного ключа у разных узлов → None (в буфер не кладётся)."""
    for key in table.keys():
        comp, data = table.column(key)
        tc = data.typecode if hasattr(data, "typecode") else None
        t = (comp, tc)
        old = acc.get(key)
        if old is None:
            acc[key] = t
        elif old != t:
            acc[key] = (comp, None)


# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: package {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `package`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept package --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
class _PackJob:
    """Задание фазы П1 (АРХ §21.4 п.3): по узлу — массивы рендер-меша, мировая матрица и матрица
    нормалей, номера материалов треугольников, первый номер грани. Picklable (массивы — в арену)."""
    __slots__ = ("src",)

    def tile_cost(self, item):
        return (item[2] - item[1]) / 128.0 + 4.0       # §22: перенос в мир — батчем


def _pack_range(job, out, phase, item, h):
    """Фаза П1, элемент (узел, t0, t1, позиция вывода): треугольники узла [t0, t1), не исключённые
    слоем назначения, → мировые вершины и нормали углов, `tri_*` — прямо в плоскости пакета.
    Отчёт — габарит мировых вершин диапазона."""
    ni, t0, t1, o = item
    pos, idx, nrm, W, N, tm, tf, fb0 = job.src[ni]
    wp = out.planes["wp"]; wn = out.planes["wn"]
    tri_node = out.planes["tri_node"]; tri_local = out.planes["tri_local"]
    tri_mat = out.planes["tri_mat"]; tri_face = out.planes["tri_face"]
    h.stress()
    h.stress_amount((t1 - t0) / 128.0)
    inf = float("inf")
    x0 = y0 = z0 = inf; x1 = y1 = z1 = -inf
    for t in range(t0, t1):
        mt = tm[t]
        if mt < 0:
            continue
        b = 3 * t
        w = 9 * o
        for k in range(3):
            v = idx[b + k] * 3
            x = pos[v]; y = pos[v + 1]; z = pos[v + 2]
            X = W[0] * x + W[1] * y + W[2] * z + W[3]
            Y = W[4] * x + W[5] * y + W[6] * z + W[7]
            Z = W[8] * x + W[9] * y + W[10] * z + W[11]
            wp[w] = X; wp[w + 1] = Y; wp[w + 2] = Z
            if X < x0: x0 = X
            if X > x1: x1 = X
            if Y < y0: y0 = Y
            if Y > y1: y1 = Y
            if Z < z0: z0 = Z
            if Z > z1: z1 = Z
            nx = nrm[v]; ny = nrm[v + 1]; nz = nrm[v + 2]
            wn[w] = N[0] * nx + N[1] * ny + N[2] * nz
            wn[w + 1] = N[3] * nx + N[4] * ny + N[5] * nz
            wn[w + 2] = N[6] * nx + N[7] * ny + N[8] * nz
            w += 3
        tri_node[o] = ni; tri_local[o] = t; tri_mat[o] = mt
        tri_face[o] = fb0 + (tf[t] if tf is not None else t)
        o += 1
    return (x0, y0, z0, x1, y1, z1)


def union_boxes(boxes):
    """Объединение габаритов (x0, y0, z0, x1, y1, z1); пустой список — пустой габарит (inf, −inf)."""
    inf = float("inf")
    b = [inf, inf, inf, -inf, -inf, -inf]
    for bb in boxes:
        for k in range(3):
            if bb[k] < b[k]:
                b[k] = bb[k]
            if bb[k + 3] > b[k + 3]:
                b[k + 3] = bb[k + 3]
    return tuple(b)


def build_render_package(scene, camera_node, aspect, ambient, overrides, h, runner=None, *, default_lighting=True):
    """Сцена → пакет рендера. Слой назначения, компиляция материалов, перенос в мир.
    Главный: по узлам — рендер-меш, номера материалов, смещения (O(узлов)); перенос в мир — фаза П1
    раннера (АРХ §21.4 п.3), плоскости пакета — раннера (в параллели — в общей памяти).
    Без раннера — один процесс тем же кодом, массивы остаются у пакета."""
    camera_node = resolve_camera(scene, camera_node, aspect)   # умолчания неявны, сцену не пачкаем
    pkg = RenderPackage()
    pkg.axes = scene.axes                           # оси сцены (АРХ_ОСИ): данные — 6 чисел, уходят воркерам
    pkg.pv = camera_pv(camera_node, aspect)         # None — нелинейная камера (АРХ_СВЕТ_КАМЕРЫ §4.1)
    cx, cy, cz = camera_node.world_matrix().transform_point(0.0, 0.0, 0.0)
    pkg.cam_pos = (cx, cy, cz)
    pkg.cam_vec = Vec3(cx, cy, cz)
    assigner = Assigner(overrides, h)
    tables = EnvTables()
    face_base = []
    face_counts = []
    node_names = []
    geo_nodes = []                                  # узлы геометрии по номерам пакета (связи света)
    unames = UniqueNames()
    next_face = 0
    columns = {"face": {}, "vertex": {}}
    nodes = []
    job = _PackJob()
    job.src = []
    items = []
    total = 0
    for node in scene.iter_nodes():
        obj = node.payload
        if not is_geometry(obj):
            continue
        rm = obj.render_mesh(h)
        tc = rm.triangle_count
        tm = assigner.node_triangles(node, rm, tc)
        h.stress()
        h.bits_cost(tc, 30)
        ni = len(nodes)
        nodes.append(rm)
        tf = rm.tri_face
        fb0 = next_face
        face_base.append(fb0)
        nfc = len(rm.faces) if tf is not None else tc        # без tri_face грань = треугольник
        face_counts.append(nfc)
        next_face += nfc
        node_names.append(unames.take(getattr(node, "name", None) or "node")[0])
        geo_nodes.append(node)
        _note_columns(columns["face"], rm.faces)
        _note_columns(columns["vertex"], rm.vertices)
        W = node.world_matrix().m
        job.src.append((rm.positions, rm.indices, rm.channel("normal"), tuple(W),
                        tuple(_normal_matrix(W)), tm, tf, fb0))
        for t0, t1 in chunks(tc):
            items.append((ni, t0, t1, total))
            total += (t1 - t0) - tm[t0:t1].count(-1)   # исключённые слоем назначения — не в пакет
    h.bits_cost(total, 30)
    specs = [("wp", "f", 9 * total, (0.0,)), ("wn", "f", 9 * total, (0.0,)),
             ("tri_node", "I", total, (0,)), ("tri_local", "I", total, (0,)),
             ("tri_mat", "I", total, (0,)), ("tri_face", "I", total, (0,))]
    # с раннером рендера — его плоскости (живут до конца рендера); без — свой раннер, который никто
    # не закрывает: массивы остаются у пакета
    runner = runner or TileRunner(1)
    geo = runner.planes(h, specs)
    geo.bind(pkg)
    _fb, boxes = runner.run(h, _pack_range, job, items, geo) if items else (geo, [])
    pkg.bbox = union_boxes(boxes)
    pkg.face_base = face_base; pkg.columns = columns
    pkg.face_counts = face_counts; pkg.node_names = node_names
    pkg.nodes = nodes
    pkg.count = total
    # свет — после обхода: номера узлов пакета уже известны (связи include/exclude, АРХ_СВЕТ_КАМЕРЫ
    # §2.1); средняя неявного неба — RGB (АРХ §22.6), ноль при явном SkyLight
    pkg.lights, pkg.light_names, pkg.env = bake_lights(scene, geo_nodes, ambient, h, default_lighting=default_lighting)
    # флаги теней узлов — номерами пакета (АРХ_СВЕТ_КАМЕРЫ §3.1)
    pkg.no_cast = frozenset(i for i, nd in enumerate(geo_nodes) if not nd.cast_shadows) or None
    pkg.no_receive = frozenset(i for i, nd in enumerate(geo_nodes) if not nd.receive_shadows) or None
    pkg.materials = [mt.compile(h, tables) for mt in assigner.materials]
    return pkg
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: package }
