# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.raycast — модуль пакета micro3d (см. ARCHITECTURE.md)."""
import math
import bisect as _bisect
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

from ..core.constants import LITTLE_ENDIAN
from ..core.errors import (MalformedError, UnsupportedError)
from ..core.limits import (Homeostasis)
from ..core.linalg import (Vec3, _mat4_inverse, _mat4_mul, _transform4)
from .background import (MissProgram, clear_of, reflection_chain, resolve as _resolve_env_bg)
from .camera import (NonlinearFrame, ScreenFrame, lens_of, resolve_camera)
from .framebuffer import (Framebuffer)
from .parallel import (TileRunner, _tiles, chunks)
from .display import (apply_display_transform, check_tonemap, resolve_exposure)
from .prepare import (attach_color_salts, build_render_package)
from .emissive import (attach_emission_lights)
from .trace import (ShadowTest, _raycast_bvh)
from ..scene.lights import (hash32, r2_shift)
from .cutout import (glass_mode, sample_seed)
from .shading import (RenderJob, _check_pass, _mesh_pass, _post_pass, _vis_buffers, attach_ao,
                                    apply_lighting, apply_shadow_mode, charge_light_samples,
                                    check_lighting, check_shadows)
from .post import (legacy_chain)
from .overlay import (legacy_overlays)
from ..scene.entity import (_proc_fn, is_geometry)


# ─────────────────────────────────────────────────────────────────────────────
# 15. BVH + РЕЙКАСТЕР (PLAN §10, §10½.3): второй рендерер + публичный пикинг.
#     BVH медианным сплитом (SAH-бины — позже). Möller-Trumbore (PD). Всё под
#     серотонином/кортизолом: сбор — заряд по треугольникам + кортизол на буферы,
#     сборка — заряд по узлам, рендер — батч по строкам (§22).
# ─────────────────────────────────────────────────────────────────────────────

class Hit:
    """Попадание луча `raycast`: расстояние `t`, точка `point`, нормаль `normal`, узел `node`."""
    __slots__ = ("t", "point", "normal", "node")

    def __init__(self, t, point, normal, node):
        self.t = t; self.point = point; self.normal = normal; self.node = node

    def __repr__(self):
        return "Hit(t=%.4g, node=%r)" % (self.t, self.node.name if self.node else None)


# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: bvh {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `bvh`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept bvh --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
class BVH:
    """Ускоряющая структура над мировыми треугольниками сцены (build_bvh — пикинг; рендер строит
    свою по пакету, АРХ §21.4 п.4)."""
    __slots__ = ("tv", "tri_node", "tri_local", "node_list", "perm", "nbox", "nlink",
                 "tri_count", "_tuples")

    def __init__(self, tv, tri_node, node_list, perm, nbox, nlink, tri_count, tri_local=None):
        self.tv = tv                                   # 9 float на треугольник (мир): v0 v1 v2
        self.tri_node = tri_node                       # индекс в node_list на треугольник
        self.tri_local = tri_local                     # локальный индекс треуг. в его узле (P0)
        self.node_list = node_list
        self.perm = perm                               # перестановка треугольников (листья)
        # узлы иерархии — ПЛОСКИЕ массивы (АРХ §21: уходят в общую память, а не в заголовок):
        # nbox[6i..6i+5] — min/max xyz; nlink[4i..4i+3] — left, right, start, count (лист: left=-1)
        self.nbox = nbox
        self.nlink = nlink
        self._tuples = None
        self.tri_count = tri_count

    def node_tuples(self):
        """Узлы как кортежи (minx..maxz, left, right, start, count) — ПРОИЗВОДНОЕ представление
        процесса для горячего цикла обхода (распаковка кортежа в ~1.5 раза быстрее десяти чтений
        массива). Строится за O(узлов) один раз в процессе; при передаче воркеру не сериализуется
        (уходят плоские массивы через общую память, АРХ §21)."""
        t = self._tuples
        if t is None:
            nb = self.nbox; nl = self.nlink
            t = [(nb[6 * i], nb[6 * i + 1], nb[6 * i + 2], nb[6 * i + 3], nb[6 * i + 4], nb[6 * i + 5],
                  nl[4 * i], nl[4 * i + 1], nl[4 * i + 2], nl[4 * i + 3])
                 for i in range(len(nl) // 4)]
            self._tuples = t
        return t

    def __getstate__(self):
        return {k: getattr(self, k) for k in self.__slots__ if k != "_tuples"}

    def __setstate__(self, state):
        for k, v in state.items():
            setattr(self, k, v)
        self._tuples = None


@_proc_fn
def build_bvh(scene, node=None, leaf_size=4, exclude=None):
    """Собрать BVH по мировым треугольникам поддерева. Под серотонином/кортизолом.
    `exclude(узел, локальный_номер)` → True — треугольник в BVH не попадает (исключён слоем
    назначения: луч его не видит, а не упирается в невидимое)."""
    h = scene.h
    # объектная модель (TD-4): любой объект, умеющий отдать треугольники
    meshes = [nd for nd in scene.iter_nodes(node)
              if is_geometry(nd.payload)]
    geom_cache = {}                     # узел → отданные данные (один provide на узел)
    total = 0
    dropped = 0
    for nd in meshes:
        g = nd.payload.provide(["triangles", "positions"])
        geom_cache[id(nd)] = g
        tcn = len(g["triangles"]) // 3
        if exclude is not None:
            h.stress()
            h.stress_amount(tcn / 256.0)
            k = sum(1 for t in range(tcn) if exclude(nd, t))
            dropped += k
            tcn -= k
        total += tcn
    if total == 0 and dropped == 0:
        raise MalformedError("BVH: the scene has no triangles")
    h.bits_cost(total, 30)
    h.stress()
    h.stress_amount(total / 128.0)
    # мировые вершины треугольников (9 float) + ссылка на узел — раскладка пакета рендера
    tv = h.alloc_array("f", 9 * total, 0.0)
    tri_node = h.alloc_array("I", total, 0)
    tri_local = h.alloc_array("I", total, 0)          # P0: локальный индекс треуг. в узле
    inf = float("inf")
    box = [inf, inf, inf, -inf, -inf, -inf]
    ti = 0
    for ni, nd in enumerate(meshes):
        Wm = nd.world_matrix().m
        g = geom_cache[id(nd)]
        pos = g["positions"]; idx = g["triangles"]
        tc = len(idx) // 3
        h.stress()
        h.stress_amount(tc / 256.0)
        ii = 0
        for _t in range(tc):
            vs = (idx[ii], idx[ii + 1], idx[ii + 2]); ii += 3
            if exclude is not None and exclude(nd, _t):
                continue
            k = ti * 9
            for v in vs:
                x = pos[v * 3]; y = pos[v * 3 + 1]; z = pos[v * 3 + 2]
                X = Wm[0]*x + Wm[1]*y + Wm[2]*z + Wm[3]
                Y = Wm[4]*x + Wm[5]*y + Wm[6]*z + Wm[7]
                Z = Wm[8]*x + Wm[9]*y + Wm[10]*z + Wm[11]
                tv[k] = X; tv[k + 1] = Y; tv[k + 2] = Z
                k += 3
                for c, val in ((0, X), (1, Y), (2, Z)):
                    if val < box[c]: box[c] = val
                    if val > box[c + 3]: box[c + 3] = val
            tri_node[ti] = ni
            tri_local[ti] = _t                        # P0: локальный индекс в узле
            ti += 1
    return _bvh_build(h, tv, tri_node, tri_local, meshes, total, tuple(box), leaf_size)


# ── построение BVH (АРХ §21.4 п.4): ключи Мортона → верх по битам → поддеревья медианой ──

#: поддерево верха — не больше max(_CUT_MIN, ⌈n/_CUT_PARTS⌉) треугольников (свойство данных, §21.4 п.7)
_CUT_MIN = 64
_CUT_PARTS = 64


def _spread10(v):
    """10 бит → через два нуля (для чередования битов кода Мортона)."""
    v = (v | (v << 16)) & 0x030000FF
    v = (v | (v << 8)) & 0x0300F00F
    v = (v | (v << 4)) & 0x030C30C3
    return (v | (v << 2)) & 0x09249249


class _BvhKeysJob:
    """Задание П2а: вершины треугольников (`tv`, шаг 9) и габарит сцены. Элемент — (t0, t1)."""
    __slots__ = ("tv", "box")

    def tile_cost(self, item):
        return (item[1] - item[0]) / 128.0 + 4.0


class _BvhTreeJob:
    """Задание П2б: вершины, центроиды (плоскости П2а — по ссылке), размер листа. Элемент —
    поддерево (lo, hi, первый узел)."""
    __slots__ = ("tv", "cx", "cy", "cz", "leaf")

    def tile_cost(self, item):
        m = item[1] - item[0]
        return m * (1.0 + math.log2(m + 1)) / 64.0 + 4.0      # уровни раздела × проход + сортировки


def _bvh_keys(job, out, phase, item, h):
    """Фаза П2а, диапазон треугольников: центроиды и ключ (код Мортона центроида в габарите) << 32
    | номер."""
    t0, t1 = item
    tv = job.tv
    cx = out.planes["cx"]; cy = out.planes["cy"]; cz = out.planes["cz"]; key = out.planes["key"]
    x0, y0, z0, x1, y1, z1 = job.box
    sx = 1023.999 / (x1 - x0) if x1 > x0 else 0.0
    sy = 1023.999 / (y1 - y0) if y1 > y0 else 0.0
    sz = 1023.999 / (z1 - z0) if z1 > z0 else 0.0
    h.stress()
    h.stress_amount((t1 - t0) / 128.0)
    for t in range(t0, t1):
        w = t * 9
        a = (tv[w] + tv[w + 3] + tv[w + 6]) / 3.0
        b = (tv[w + 1] + tv[w + 4] + tv[w + 7]) / 3.0
        c = (tv[w + 2] + tv[w + 5] + tv[w + 8]) / 3.0
        cx[t] = a; cy[t] = b; cz[t] = c
        qx = min(1023, max(0, int((a - x0) * sx)))
        qy = min(1023, max(0, int((b - y0) * sy)))
        qz = min(1023, max(0, int((c - z0) * sz)))
        key[t] = ((_spread10(qx) << 2 | _spread10(qy) << 1 | _spread10(qz)) << 32) | t


def _subtree_nodes(m, leaf, memo):
    """Число узлов поддерева медианного раздела над m треугольниками (детерминировано размером)."""
    if m <= leaf:
        return 1
    r = memo.get(m)
    if r is None:
        r = 1 + _subtree_nodes(m // 2, leaf, memo) + _subtree_nodes(m - m // 2, leaf, memo)
        memo[m] = r
    return r


def _bvh_subtree(job, out, phase, item, h):
    """Фаза П2б, поддерево (lo, hi, первый узел): медианный раздел по длинной оси центроидов на
    своём отрезке перестановки; узлы — в прямом порядке с первого; габариты — снизу вверх.
    Отчёт — (первый узел, габарит корня)."""
    lo, hi, first = item
    tv = job.tv; leaf = job.leaf
    cxa = job.cx; cya = job.cy; cza = job.cz
    perm = out.planes["perm"]; nbox = out.planes["nbox"]; nlink = out.planes["nlink"]
    inf = float("inf")

    def build(start, end, ni):
        h.stress()
        h.stress_amount((end - start) / 256.0)          # заряд по диапазону (батч)
        count = end - start
        if count <= leaf:
            minx = miny = minz = inf; maxx = maxy = maxz = -inf
            for i in range(start, end):
                k = perm[i] * 9
                for X, Y, Z in ((tv[k], tv[k + 1], tv[k + 2]), (tv[k + 3], tv[k + 4], tv[k + 5]),
                                (tv[k + 6], tv[k + 7], tv[k + 8])):
                    if X < minx: minx = X
                    if X > maxx: maxx = X
                    if Y < miny: miny = Y
                    if Y > maxy: maxy = Y
                    if Z < minz: minz = Z
                    if Z > maxz: maxz = Z
            bb = (minx, miny, minz, maxx, maxy, maxz)
            nbox[6 * ni:6 * ni + 6] = _array.array("f", bb)
            nlink[4 * ni:4 * ni + 4] = _array.array("i", (-1, -1, start, count))
            return bb, ni + 1
        # самая длинная ось центроидного разброса
        cminx = cminy = cminz = inf; cmaxx = cmaxy = cmaxz = -inf
        for i in range(start, end):
            t = perm[i]
            a = cxa[t]; b = cya[t]; c = cza[t]
            if a < cminx: cminx = a
            if a > cmaxx: cmaxx = a
            if b < cminy: cminy = b
            if b > cmaxy: cmaxy = b
            if c < cminz: cminz = c
            if c > cmaxz: cmaxz = c
        ex = cmaxx - cminx; ey = cmaxy - cminy; ez = cmaxz - cminz
        carr = cxa if (ex >= ey and ex >= ez) else (cya if ey >= ez else cza)
        perm[start:end] = _array.array("I", sorted(perm[start:end], key=carr.__getitem__))
        mid = (start + end) // 2
        lb, nxt = build(start, mid, ni + 1)
        right = nxt
        rb, nxt = build(mid, end, nxt)
        bb = (min(lb[0], rb[0]), min(lb[1], rb[1]), min(lb[2], rb[2]),
              max(lb[3], rb[3]), max(lb[4], rb[4]), max(lb[5], rb[5]))
        nbox[6 * ni:6 * ni + 6] = _array.array("f", bb)
        nlink[4 * ni:4 * ni + 4] = _array.array("i", (ni + 1, right, 0, 0))
        return bb, nxt

    bb, _end = build(lo, hi, first)
    return (first, bb)


def _bvh_top(keys, lo, hi, cut):
    """Верх дерева: раздел отсортированного отрезка ключей по старшему различающемуся биту кода
    Мортона (бинарный поиск) → вложенные кортежи ("node", левый, правый) | ("sub", lo, hi)."""
    if hi - lo <= cut:
        return ("sub", lo, hi)
    a = keys[lo] >> 32; c = keys[hi - 1] >> 32
    if a == c:                                         # коды совпали — раздел медианой внутри
        return ("sub", lo, hi)
    b = (a ^ c).bit_length() - 1
    mid = _bisect.bisect_left(keys, ((c >> b) << b) << 32, lo, hi)
    return ("node", _bvh_top(keys, lo, mid, cut), _bvh_top(keys, mid, hi, cut))


def _bvh_build(h, tv, tri_node, tri_local, node_list, n, box, leaf_size=4, runner=None):
    """BVH над треугольниками `tv` (шаг 9; у рендера — плоскость пакета, без копии). Фазы раннера
    П2а/П2б (АРХ §21.4 п.4); разбиение не зависит от числа воркеров → одно дерево при любом
    `workers`. Без раннера — один процесс тем же кодом."""
    runner = runner or TileRunner(1)      # без раннера рендера — свой (плоскости остаются у BVH)
    h.bits_cost(n, 30)
    if n == 0:                                         # пустая сцена — один пустой лист
        inf = float("inf")
        tree = runner.planes(h, [("perm", "I", 0, (0,)), ("nbox", "f", 6, (0.0,)), ("nlink", "i", 4, (0,))])
        tree["nbox"][:] = _array.array("f", (inf, inf, inf, -inf, -inf, -inf))
        tree["nlink"][:] = _array.array("i", (-1, -1, 0, 0))
        bvh = BVH(tv, tri_node, node_list, None, None, None, 0, tri_local=tri_local)
        tree.bind(bvh, ("perm", "nbox", "nlink"))
        return bvh
    kjob = _BvhKeysJob()
    kjob.tv = tv; kjob.box = box
    keys = runner.planes(h, [("key", "Q", n, (0,)), ("cx", "f", n, (0.0,)), ("cy", "f", n, (0.0,)),
                   ("cz", "f", n, (0.0,))])
    runner.run(h, _bvh_keys, kjob, chunks(n), keys)
    # главный: сортировка ключей (C), верх дерева — бинарными поисками, смещения поддеревьев
    h.stress()
    h.stress_amount(n * math.log2(n + 1) / 4096.0)
    order = sorted(keys["key"])
    low = memoryview(_array.array("Q", order)).cast("B").cast("I")
    perm_init = _array.array("I", low[0::2] if LITTLE_ENDIAN else low[1::2])
    del low
    top = _bvh_top(order, 0, n, max(_CUT_MIN, -(-n // _CUT_PARTS)))
    del order
    memo = {}
    tops = []                                          # узлы верха в прямом порядке
    subs = []                                          # (lo, hi) поддеревьев в порядке обхода

    def count_top(t):
        if t[0] == "sub":
            subs.append((t[1], t[2]))
            return
        tops.append(t)
        count_top(t[1]); count_top(t[2])
    count_top(top)
    first = len(tops)
    items = []
    for lo, hi in subs:
        items.append((lo, hi, first))
        first += _subtree_nodes(hi - lo, leaf_size, memo)
    tree = runner.planes(h, [("perm", "I", n, (0,)), ("nbox", "f", 6 * first, (0.0,)),
                   ("nlink", "i", 4 * first, (0,))])
    tree["perm"][:] = perm_init
    del perm_init
    tjob = _BvhTreeJob()
    tjob.tv = tv; tjob.leaf = leaf_size
    tjob.cx = keys["cx"]; tjob.cy = keys["cy"]; tjob.cz = keys["cz"]
    _t, reps = runner.run(h, _bvh_subtree, tjob, items, tree)
    del tjob
    keys.release()                                     # ключи и центроиды больше не нужны
    roots = dict(reps)                                 # первый узел поддерева → габарит корня
    nbox = tree["nbox"]; nlink = tree["nlink"]
    index = {id(t): i for i, t in enumerate(tops)}
    sub_first = {lohi: it[2] for lohi, it in zip(subs, items)}

    def place(t):
        """Узел верха → (индекс узла, габарит); габарит — объединение детей."""
        if t[0] == "sub":
            f = sub_first[(t[1], t[2])]
            return f, roots[f]
        ni = index[id(t)]
        li, lb = place(t[1]); ri, rb = place(t[2])
        bb = (min(lb[0], rb[0]), min(lb[1], rb[1]), min(lb[2], rb[2]),
              max(lb[3], rb[3]), max(lb[4], rb[4]), max(lb[5], rb[5]))
        nbox[6 * ni:6 * ni + 6] = _array.array("f", bb)
        nlink[4 * ni:4 * ni + 4] = _array.array("i", (li, ri, 0, 0))
        return ni, bb
    place(top)
    bvh = BVH(tv, tri_node, node_list, None, None, None, n, tri_local=tri_local)
    tree.bind(bvh, ("perm", "nbox", "nlink"))
    return bvh


def _bvh_from_package(pkg, h, leaf_size=4, runner=None):
    """BVH над треугольниками пакета рендера: номер треугольника BVH = номер в пакете; вершины —
    плоскость пакета `wp` (без копии)."""
    return _bvh_build(h, pkg.wp, pkg.tri_node, pkg.tri_local, None, pkg.count, pkg.bbox,
                      leaf_size, runner)
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: bvh }


def raycast(bvh, ray, tmax=1e30):
    """Публичный пикинг: луч → Hit или None. Нормаль грани в мире."""
    o = ray.origin; d = ray.dir
    r = _raycast_bvh(bvh, o.x, o.y, o.z, d.x, d.y, d.z, tmax)
    if r is None:
        return None
    t, tri = r[0], r[1]
    k = tri*9; tv = bvh.tv
    ax, ay, az = tv[k], tv[k+1], tv[k+2]
    ux = tv[k+3]-ax; uy = tv[k+4]-ay; uz = tv[k+5]-az
    vx = tv[k+6]-ax; vy = tv[k+7]-ay; vz = tv[k+8]-az
    nx = uy*vz-uz*vy; ny = uz*vx-ux*vz; nz = ux*vy-uy*vx
    L = math.sqrt(nx*nx+ny*ny+nz*nz) or 1.0
    px = o.x + d.x*t; py = o.y + d.y*t; pz = o.z + d.z*t
    return Hit(t, (px, py, pz), (nx/L, ny/L, nz/L), bvh.node_list[bvh.tri_node[tri]])


class _RaycastJob(RenderJob):
    """Задание рейкаста: общий `RenderJob` (пакет единый со сканлайном) + BVH над пакетом (лучи —
    из матрицы пакета через `ScreenFrame`). Picklable — уходит воркерам (массивы BVH — в общую
    память, АРХ §21)."""
    __slots__ = ("bvh",)


def _bake_raycast(scene, camera_node, width, height, bvh, background, ambient, overrides=None,
                  samples=1, runner=None, job_cls=None, path=False, glass="presence"):
    """bake: пакет рендера + BVH над его треугольниками (исключённые слоем назначения в пакет,
    а значит и в BVH, не попадают). Готовый BVH допустим, только если он про тот же набор.
    Запрос элементов кладёт вызывающий (`_mesh_pass`)."""
    h = scene.h
    aspect = width / float(height)
    pkg = build_render_package(scene, camera_node, aspect, ambient, overrides, h, runner)
    attach_color_salts(pkg, scene)               # палитра разметки солится узлом (ТЗ_ДИАГНОСТИКА Д4)
    pkg.path = path                    # интегратор пути — до первого `pkg.cut` (АРХ_РЕНДЕРЕРЫ §2.1)
    pkg.glass = glass                  # режим стекла пакета (АРХ_РЕНДЕРЕРЫ §2.2)
    if bvh is None:
        bvh = _bvh_from_package(pkg, h, runner=runner)
    elif bvh.tri_count != pkg.count:
        raise UnsupportedError("the given BVH is not for this set of triangles (%d ≠ %d): pass bvh=None — the render will build it "
                               "from the package" % (bvh.tri_count, pkg.count))
    job = (job_cls or _RaycastJob)()       # задание паттрейса — наследник (АРХ_РЕНДЕРЕРЫ §2.1)
    job.pkg = pkg
    job.bvh = bvh
    # кадр камеры в СЭМПЛАХ: линейная — по матрице пакета (+ тонкая линза DOF), нелинейная — её
    # проекция (АРХ_СВЕТ_КАМЕРЫ §4.1)
    if pkg.pv is not None:
        job.view = ScreenFrame(pkg.pv, width * samples, height * samples, lens_of(scene, camera_node))
    else:
        job.view = NonlinearFrame(camera_node, width * samples, height * samples)
    job.width = width; job.height = height; job.samples = samples
    job.kernel = _ray_visibility
    job.request = None
    job.overlay = None
    job.shadow = None
    return job


#: измерения джиттера сэмпла в его ячейке (прогрессивный режим, АРХ_РЕНДЕРЕРЫ §4.1)
_JIT_X = 0x1B873593
_JIT_Y = 0x4CF5AD43
_INV32 = 1.0 / 4294967296.0


def _ray_visibility(job, ts, h):
    """ЯДРО ПОПАДАНИЯ рейкаста (АРХ §4, §10.4а): первичный луч на сэмпл (сетка s×s в пикселе) →
    буфер видимости сэмплов тайла (треугольник пакета, барицентрики, глубина — истинный ndc z
    точки, согласован со сканлайном)."""
    S = ts.s
    pv = job.pkg.pv; bvh = job.bvh
    vis_tri, vis_b1, vis_b2, dep = _vis_buffers(h, ts)
    if bvh.tri_count == 0:
        return vis_tri, vis_b1, vis_b2, dep
    # луч сэмпла — ОДНО определение на либу (кадр камеры задания: ScreenFrame.ray — от ближней
    # плоскости к дальней, для перспективы и ортографии; NonlinearFrame.ray — из позиции камеры,
    # None вне кадра); у линзы DOF — точка линзы на сэмпл от хеша ГЛОБАЛЬНОГО сэмпла (не тайла)
    frame = job.view
    lens = frame.lens
    pkg = job.pkg
    jit = pkg.sample_salt is not None                    # зерно или прогрессивный проход — джиттер сэмпла
    cut = job.pkg.cut                                    # прозрачность (АРХ_РЕНДЕРЕРЫ §6.1)
    if cut is not None:
        cut.bind(h, frame)
    sx0 = ts.x0 * S; sy0 = ts.y0 * S
    TW = ts.TW
    for py in range(sy0, sy0 + ts.th * S):
        h.stress()
        h.stress_amount(TW / 256.0)   # батч по строке сэмплов тайла (§22)
        lrow = (py - sy0) * TW - sx0
        for px in range(sx0, sx0 + TW):
            ss = sample_seed(pkg, px, py)
            if jit:                                      # выбор точки внутри ячейки (АРХ_РЕНДЕРЕРЫ §4.1)
                ray = frame.ray(px + hash32(ss, _JIT_X) * _INV32, py + hash32(ss, _JIT_Y) * _INV32)
            else:
                ray = frame.ray(px + 0.5, py + 0.5)
            if ray is None:
                continue                                 # вне кадра нелинейной камеры
            ox, oy, oz, dx, dy, dz = ray
            dl = math.sqrt(dx*dx + dy*dy + dz*dz) or 1.0
            dx /= dl; dy /= dl; dz /= dl
            if lens is not None:
                u1, u2 = r2_shift(ss, 0)
                ox, oy, oz, dx, dy, dz = lens.ray(ox, oy, oz, dx, dy, dz, u1, u2)
            r = (_raycast_bvh(bvh, ox, oy, oz, dx, dy, dz, 1e30) if cut is None else
                 _raycast_bvh(bvh, ox, oy, oz, dx, dy, dz, 1e30, cut, ss))
            if r is None:
                continue
            t, tri, u, v = r
            k = lrow + px
            if pv is None:
                dep[k] = t                               # нелинейная камера: глубина — расстояние
            else:
                hx = ox + dx*t; hy = oy + dy*t; hz = oz + dz*t
                cw = pv[12]*hx + pv[13]*hy + pv[14]*hz + pv[15]
                dep[k] = (pv[8]*hx + pv[9]*hy + pv[10]*hz + pv[11]) / cw if cw != 0.0 else t
            vis_tri[k] = tri; vis_b1[k] = u; vis_b2[k] = v
    return vis_tri, vis_b1, vis_b2, dep


def _render_raycast_impl(scene, camera_node=None, width=400, height=300, bvh=None,
                   background=None, ambient=None, tile=64, workers=1,
                   line_mode="adaptive", line_width=1.0, line_z_test=True,
                   edges=None, edge_color=(0.0, 0.0, 0.0), edge_width=1.0,
                   edge_z_test=True, edge_bias_px=0.75, edge_hard_angle=30.0,
                   mesh_pass="shaded", want_normal=False,
                   image_edges=None, image_edge_color=(0.0, 0.0, 0.0),
                   image_depth_rel=0.02, image_normal_cos=0.6, edge_vis_filter=False,
                   exposure=None, ev100=None, tonemap="neutral", overrides=None,
                   shading="phong", luma=False, pool=None, elements=(), samples=1, post=(), overlays=(), shadows=None, emission_lights=True,
                   pass_index=0, ao_radius=None, ao_samples=16, glass=None, lighting=None, progress=None,
                      reflect_environment=True):
    """
    Рендер первичными лучами через BVH. overrides — правила слоя назначения (подмена/исключение).
    Затенение — то же физическое определение, что у сканлайна
    (ШАГ1_ФИЗИКА_МАТЕРИАЛА.md): ambient — яркость окружения; exposure/ev100, tonemap — отображение. Плоские нормали граней. Тайлы (§11.1).
    workers=1 — инлайн (ноль накладных). workers>1 или pool=RenderPool — параллельно по тайлам
    (АРХ §21): аванс-заряд ДО раздачи, кадр и массивы сцены — в общей памяти, задание — раз на
    воркер, субзвери в воркерах.
    Линии (LineSet) рисуются overlay поверх готового кадра (§10¾), Z-тест против depth.
    mesh_pass: 'shaded' | 'depth' (hidden-line, только z) | 'off' (wireframe, без мешей).
    """
    _check_pass(shading, mesh_pass, edges, image_edges)
    check_shadows(shadows)                              # тени: параметр — до работы (АРХ_СВЕТ_КАМЕРЫ §3.1)
    lighting = check_lighting(lighting)                # свет прохода — до работы
    glass = glass_mode(glass, "presence")              # режим стекла пакета — до работы (cutout)
    chain = legacy_chain(image_edges, image_edge_color, image_depth_rel, image_normal_cos)
    chain.extend(post)
    h = scene.h
    gens = legacy_overlays(line_mode=line_mode, line_width=line_width,
                           line_z_test=line_z_test, edges=edges, edge_color=edge_color,
                           edge_width=edge_width, edge_z_test=edge_z_test, edge_bias_px=edge_bias_px,
                           edge_hard_angle=edge_hard_angle, edge_vis_filter=edge_vis_filter,
                           image_depth_rel=image_depth_rel) + list(overlays)
    env, bg = _resolve_env_bg(scene, ambient, background)      # окружение и фон (АРХ §22.6)
    # камера — одно правило (явная → активная → неявная 3/4); физическая экспозиция камеры —
    # если вызов не задал ни exposure, ни ev100 (аргументы перекрывают: АРХ_СВЕТ_КАМЕРЫ §4)
    cam_node = resolve_camera(scene, camera_node, width / float(height))
    if not cam_node.payload.linear:
        gens = []           # оверлеи проецируются матрицей: нелинейная с ними идёт кубом (Renderer)
    if exposure is None and ev100 is None:
        ev100 = cam_node.payload.ev100()
    with TileRunner(workers, pool) as runner:     # раннер — до пакета: подготовка тоже фазами
        job = _bake_raycast(scene, cam_node, width, height, bvh, clear_of(bg), env, overrides,
                            samples, runner, glass=glass)
        job.pkg.miss = MissProgram.of(env, bg, h)
        job.pkg.pass_index = pass_index               # прогрессивный режим (АРХ_РЕНДЕРЕРЫ §4.1)
        attach_emission_lights(job.pkg, h, _bvh_build, runner,
                               apply_lighting(job.pkg, lighting, env, h) and emission_lights)   # светящиеся меши — лампой (АРХ_РЕНДЕРЕРЫ §7.1)
        job.pkg.envchain = reflection_chain(env, job.pkg, reflect_environment, lighting, h)   # отражение окружения (E3)
        if apply_shadow_mode(job.pkg, shadows, h):    # тени — тем же BVH, что первичные лучи
            pkg = job.pkg
            job.shadow = ShadowTest(job.bvh, pkg.bbox, pkg.no_cast, pkg.no_receive, pkg.cut)
        attach_ao(job.pkg, h, lambda: job.bvh, elements, chain, ao_radius, ao_samples,
                  width * height * samples * samples)          # элемент ao (АРХ_ПОСТПРОЦЕСС §5)
        charge_light_samples(h, job.pkg, width * height * samples * samples)
        result, plan = _mesh_pass(h, job, runner, mesh_pass, width, height, clear_of(bg), tile,
                              want_normal, elements, exposure, ev100, tonemap, luma, shading, chain,
                              gens, scene, cam_node, progress)
        # ── цепочка постпроцессоров (АРХ §11): image_edges=, aa= — её сахар ──
        return _post_pass(h, runner, result, plan, width, height, tile)
