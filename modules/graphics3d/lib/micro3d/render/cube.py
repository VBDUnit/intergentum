# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.cube — кадр из нескольких линейных проходов: нелинейная камера кубом и глубина резкости
сканлайна накоплением (АРХ_СВЕТ_КАМЕРЫ §4, §4.1; решение Дмитрия: «кубом из 6 проходов, с
предупреждением»).

Оба пути — одна машина: N обычных рендеров тем же рендерером (без цепочки постпроцессоров) на
ОДНОМ пуле → итоговый кадр собирается фазой пула по тайлам: пиксель берёт значения из пикселей
проходов методом фильтра своего элемента (`Filter.gather`: MEAN — взвешенно, MIN — минимум,
NEAREST — источник наибольшего веса, TOP — слияние гистограмм) → цепочка постпроцессоров —
на итоговом кадре, как у любого рендера.

  куб  — 6 граней-перспектив 90° (квадрат `face_side`), пиксель → направление камеры → грань и
         билинейные 4 пикселя; глубина итога — РАССТОЯНИЕ (элемент `distance` граней)
  DOF  — `samples²` проходов по одному сэмплу: камера смещена по линзе, сдвиг объектива держит
         плоскость фокуса; веса 1/n
"""
import math
import warnings as _warnings

from ..core.errors import Micro3DWarning
from ..core.linalg import Quat, Vec3
from ..mesh.sets import LineSet, PointSet
from .background import clear_of, resolve as _resolve_env_bg
from .camera import lens_of
from .parallel import TileRunner, _tiles
from .post import chain_inputs, legacy_chain, plan_chain
from .shading import _post_pass
from ..scene.cameras import PerspectiveCamera
from ..scene.entity import Node
from ..scene.lights import R2_A1, R2_A2, concentric_disk


class CubeFallbackWarning(Micro3DWarning):
    """Нелинейная камера собрана кубом из 6 линейных проходов (дорого и с пересэмплированием)."""


class DofAccumulationWarning(Micro3DWarning):
    """Глубина резкости сканлайна — накоплением проходов со смещением камеры по линзе (дорого)."""


#: грани куба в осях камеры: (имя, взгляд, верх) — правый вектор грани = взгляд × верх
FACES = (("+X", (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)), ("-X", (-1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
         ("+Y", (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)), ("-Y", (0.0, -1.0, 0.0), (0.0, 0.0, -1.0)),
         ("+Z", (0.0, 0.0, 1.0), (0.0, 1.0, 0.0)), ("-Z", (0.0, 0.0, -1.0), (0.0, 1.0, 0.0)))

#: аргументы рендера, которые относятся к цепочке постпроцессоров (её исполняет итоговый кадр)
_CHAIN_KW = ("post", "image_edges", "image_edge_color", "image_depth_rel", "image_normal_cos", "aa")


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


#: (взгляд, верх, право) граней — для пересборки
_FACE_AXES = tuple((f, u, _cross(f, u)) for _n, f, u in FACES)


def needs_overlays(scene, kw):
    """Есть ли что рисовать оверлеями: явные генераторы/рёбра или линии и точки в сцене. Проекция
    оверлеев — матрицей, поэтому нелинейная камера с ними идёт кубом (АРХ §4.1)."""
    if kw.get("overlays") or kw.get("edges") is not None:
        return True
    return any(isinstance(n.payload, (LineSet, PointSet)) for n in scene.iter_nodes())


def face_side(cam, width, height):
    """Сторона грани куба: угловой размер пикселя грани в центре (2/S рад) ≈ наименьшему угловому
    размеру пикселя кадра в его центре."""
    aspect = width / float(height)
    c = cam.local_dir(0.0, 0.0, aspect)
    ang = math.pi
    for du, dv in ((2.0 / width, 0.0), (0.0, 2.0 / height)):
        d = cam.local_dir(du, dv, aspect)
        if c is not None and d is not None:
            dot = max(-1.0, min(1.0, c[0] * d[0] + c[1] * d[1] + c[2] * d[2]))
            ang = min(ang, math.acos(dot) or ang)
    return max(4, int(math.ceil(2.0 / ang)))


def _world_pose(node):
    """Позиция и оси (X, Y, −Z взгляда) узла камеры в мире, нормированные."""
    W = node.world_matrix()
    o = W.transform_point(0.0, 0.0, 0.0)
    ax = []
    for d in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)):
        x, y, z = W.transform_dir(*d)
        n = math.sqrt(x * x + y * y + z * z) or 1.0
        ax.append((x / n, y / n, z / n))
    return o, ax


def _to_world(ax, v):
    X, Y, Z = ax
    return Vec3(v[0] * X[0] + v[1] * Y[0] + v[2] * Z[0], v[0] * X[1] + v[1] * Y[1] + v[2] * Z[1],
                v[0] * X[2] + v[1] * Y[2] + v[2] * Z[2])


def _split_progress(kw):
    """Наблюдатель хода (ТЗ_ПРОГРЕСС) — у сборки: единица — ракурс/проход линзы, кадра нет;
    проходы граней идут без него. → (наблюдатель или None, аргументы без него)."""
    if "progress" not in kw:
        return None, kw
    kw = dict(kw)
    return kw.pop("progress"), kw


def _final_chain(kw):
    chain = legacy_chain(kw.get("image_edges"), kw.get("image_edge_color", (0.0, 0.0, 0.0)),
                         kw.get("image_depth_rel", 0.02), kw.get("image_normal_cos", 0.6),
                         kw.get("aa"))
    chain.extend(kw.get("post") or ())
    return chain


def _pass_kw(kw, h, extra_elements=()):
    """Аргументы одного прохода: без цепочки постпроцессоров (она — на итоговом кадре)."""
    out = {k: v for k, v in kw.items() if k not in _CHAIN_KW and k != "aspect"}
    els = tuple(out.pop("elements", ()) or ())
    out["elements"] = tuple(dict.fromkeys((*els, *extra_elements, *chain_inputs(_final_chain(kw), h=h))))
    return out


class _GatherJob:
    """Задание сборки: плоскости проходов (массивы — пул кладёт их в арену один раз), карта
    «пиксель → источники» (`kind`: "cube" | "stack") и элементы с именами плоскостей-источников."""
    __slots__ = ("kind", "srcs", "specs", "cam", "width", "height", "aspect", "side")

    def tile_cost(self, rect):
        n = (rect[2] - rect[0]) * (rect[3] - rect[1])
        k = 4 if self.kind == "cube" else len(self.srcs)
        return n * (1.0 + k * len(self.specs) / 16.0) + 16.0


def _gather_tile(job, fb, phase, rect, h):
    """Функция тайла сборки (одна для пула и одного процесса): пиксель → источники → `gather`."""
    x0, y0, x1, y1 = rect
    W = job.width; planes = fb.planes; specs = job.specs; srcs = job.srcs
    k = 4 if job.kind == "cube" else len(srcs)
    for y in range(y0, y1):
        h.stress()
        h.stress_amount((x1 - x0) * (1.0 + k * len(specs) / 16.0) / 64.0)    # батч строки (§22)
        for x in range(x0, x1):
            i = y * W + x
            if job.kind == "stack":
                lst = [(pl, i, w) for pl, w in srcs]
            else:
                lst = _cube_sources(job, x, y)
                if lst is None:
                    continue                           # вне кадра камеры — `clear`
            for el, src in specs:
                el.filter.gather(el, lst, planes, i, src)


def _cube_sources(job, x, y):
    d = job.cam.local_dir(2.0 * (x + 0.5) / job.width - 1.0, 1.0 - 2.0 * (y + 0.5) / job.height, job.aspect)
    if d is None:
        return None
    ax = abs(d[0]); ay = abs(d[1]); az = abs(d[2])
    if ax >= ay and ax >= az:
        f = 0 if d[0] > 0.0 else 1
    elif ay >= az:
        f = 2 if d[1] > 0.0 else 3
    else:
        f = 4 if d[2] > 0.0 else 5
    fw, up, rt = _FACE_AXES[f]
    z = d[0] * fw[0] + d[1] * fw[1] + d[2] * fw[2]
    xc = (d[0] * rt[0] + d[1] * rt[1] + d[2] * rt[2]) / z
    yc = (d[0] * up[0] + d[1] * up[1] + d[2] * up[2]) / z
    S = job.side
    fx = (xc + 1.0) * 0.5 * S - 0.5
    fy = (1.0 - yc) * 0.5 * S - 0.5
    ix = int(math.floor(fx)); iy = int(math.floor(fy))
    tx = fx - ix; ty = fy - iy
    pl = job.srcs[f]
    out = []
    for jx, jy, w in ((ix, iy, (1.0 - tx) * (1.0 - ty)), (ix + 1, iy, tx * (1.0 - ty)),
                      (ix, iy + 1, (1.0 - tx) * ty), (ix + 1, iy + 1, tx * ty)):
        if w > 0.0:
            jx = 0 if jx < 0 else (S - 1 if jx >= S else jx)
            jy = 0 if jy < 0 else (S - 1 if jy >= S else jy)
            out.append((pl, jy * S + jx, w))
    return out


def _assemble(scene, passes, kind, width, height, kw, cam=None, side=0, depth_from=None):
    """Итоговый кадр из проходов: плоскости элементов → сборка фазой пула → цепочка постпроцессоров."""
    h = scene.h
    first = passes[0]
    els = dict(first.elements)
    chain = _final_chain(kw)
    n = width * height
    plan = plan_chain(chain, els, n, h=h)
    specs = [sp for el in els.values() for sp in el.filter.planes(el, n)] + list(plan.planes)
    job = _GatherJob()
    job.kind = kind
    job.specs = [(el, depth_from if (name == "depth" and depth_from) else None) for name, el in els.items()]
    # плоскости проходов — только нужные сборке (pack_job кладёт массивы в арену пула один раз)
    need = {pn for el in els.values() for pn, _tc, _c, _f in el.filter.planes(el, 1)}
    if depth_from:
        need.add(depth_from)
    planes = [{nm: arr for nm, arr in fb.planes.items() if nm in need} for fb in passes]
    job.srcs = planes if kind == "cube" else [(p, 1.0 / len(planes)) for p in planes]
    job.cam = cam
    job.width = width; job.height = height; job.aspect = width / float(height); job.side = side
    _env, bg = _resolve_env_bg(scene, kw.get("ambient"), kw.get("background"))
    tile = kw.get("tile", 64)
    with TileRunner(kw.get("workers", 1), kw.get("pool")) as runner:
        fb = runner.frame(h, width, height, clear_of(bg), specs)
        fb.elements = els
        fb.context = first.context
        try:
            fb, _ = runner.run(h, _gather_tile, job, list(_tiles(width, height, tile)), fb)
        except BaseException:
            fb.close_shm()
            raise
        return _post_pass(h, runner, fb, plan, width, height, tile)


def shared_pool(kw):
    """Один пул на все проходы и сборку (старт пула — один раз): переданный или свой."""
    if kw.get("pool") is None and kw.get("workers", 1) > 1:
        from .pool import RenderPool               # процессы — внешняя среда, лениво (ТЗ_ЛИНТЕР п.4)
        return RenderPool(kw["workers"])
    return None


def render_cube(impl, scene, cam_node, width, height, want_normal, kw):
    """Нелинейная камера кубом (АРХ_СВЕТ_КАМЕРЫ §4.1): `impl` — проход рендерера, `kw` — его
    аргументы. → итоговый кадр (с цепочкой постпроцессоров), предупреждение `CubeFallbackWarning`."""
    with scene._process(log_px=width * height):          # процесс рендера (реентерабельно)
        return _render_cube(impl, scene, cam_node, width, height, want_normal, kw)


def _render_cube(impl, scene, cam_node, width, height, want_normal, kw):
    """Нелинейная камера кубом: 6 граней-перспектив 90° тем же рендерером, сборка, цепочка."""
    cam = cam_node.payload
    S = face_side(cam, width, height)
    _warnings.warn(CubeFallbackWarning(
        "%s: the frame is assembled from a cube — 6 passes of %d×%d (%d px vs %d×%d = %d) and resampling"
        % (type(cam).__name__, S, S, 6 * S * S, width, height, width * height)), stacklevel=4)
    h = scene.h
    h.stress()
    h.stress_amount(6.0 * S * S / 1024.0)             # заряд за все проходы — до первого (§8)
    prog, kw = _split_progress(kw)
    own = shared_pool(kw)
    kw = dict(kw, pool=own) if own is not None else kw
    try:
        o, ax = _world_pose(cam_node)
        fkw = _pass_kw(kw, h, ("distance",))
        passes = []
        for name, f, u in FACES:
            fcam = PerspectiveCamera(fov_y=math.pi / 2.0, near=cam.near, far=cam.far, iso=cam.iso,
                                     shutter=cam.shutter, f_number=cam.f_number)
            node = Node(scene, -1, "<cube %s>" % name, fcam, Vec3(*o),
                        Quat.look_rotation(_to_world(ax, f), _to_world(ax, u)))
            passes.append(impl(scene, node, S, S, want_normal=want_normal, **fkw))
            if prog is not None:
                prog.step(len(passes), len(FACES) + 1, "views")
        fb = _assemble(scene, passes, "cube", width, height, kw, cam=cam, side=S, depth_from="distance")
        if prog is not None:
            prog.step(len(FACES) + 1, len(FACES) + 1, "views")
        return fb
    finally:
        if own is not None:
            own.close()


def render_dof_stack(impl, scene, cam_node, width, height, want_normal, kw):
    """Глубина резкости накоплением проходов по линзе (рендерер без нативной линзы, §4.1). →
    итоговый кадр, предупреждение `DofAccumulationWarning`."""
    with scene._process(log_px=width * height):          # процесс рендера (реентерабельно)
        return _render_dof_stack(impl, scene, cam_node, width, height, want_normal, kw)


def _render_dof_stack(impl, scene, cam_node, width, height, want_normal, kw):
    """Глубина резкости сканлайна: `samples²` проходов по сэмплу, камера — точка линзы, сдвиг
    объектива держит плоскость фокуса (Δshift = −смещение / (2·F·tan)); сборка с весами 1/n."""
    cam = cam_node.payload
    lens = lens_of(scene, cam_node)
    ns = kw.get("samples", 1)
    n = ns * ns
    _warnings.warn(DofAccumulationWarning(
        "depth of field by accumulation (render without a lens in the frame) — %d passes of %d×%d" % (n, width, height)),
        stacklevel=4)
    h = scene.h
    h.stress()
    h.bits_cost(n, 16)
    h.stress_amount(n * width * height / 1024.0)      # заряд за все проходы — до первого (§8)
    prog, kw = _split_progress(kw)
    own = shared_pool(kw)
    kw = dict(kw, pool=own) if own is not None else kw
    try:
        o, ax = _world_pose(cam_node)
        X, Y, Z = ax
        aspect = kw.get("aspect") or width / float(height)
        ty = math.tan(cam.fov_y * 0.5)
        pkw = _pass_kw(kw, h)
        pkw["samples"] = 1
        passes = []
        for i in range(n):
            s, q = concentric_disk((0.5 + i * R2_A1) % 1.0, (0.5 + i * R2_A2) % 1.0)
            s *= lens.radius; q *= lens.radius
            pc = PerspectiveCamera(fov_y=cam.fov_y, sensor_mm=cam.sensor_mm,
                                   shift_x=cam.shift_x - s / (2.0 * lens.focus * ty * aspect),
                                   shift_y=cam.shift_y - q / (2.0 * lens.focus * ty),
                                   near=cam.near, far=cam.far, iso=cam.iso, shutter=cam.shutter,
                                   f_number=cam.f_number)
            pos = Vec3(o[0] + s * X[0] + q * Y[0], o[1] + s * X[1] + q * Y[1], o[2] + s * X[2] + q * Y[2])
            node = Node(scene, -1, "<lens %d>" % i, pc, pos,
                        Quat.look_rotation(Vec3(-Z[0], -Z[1], -Z[2]), Vec3(*Y)))
            if kw.get("aspect"):
                pkw["aspect"] = kw["aspect"]
            passes.append(impl(scene, node, width, height, want_normal=want_normal, **pkw))
            if prog is not None:
                prog.step(len(passes), n + 1, "views")
        fb = _assemble(scene, passes, "stack", width, height, kw)
        if prog is not None:
            prog.step(n + 1, n + 1, "views")
        return fb
    finally:
        if own is not None:
            own.close()
