# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.projection — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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
from ..core.limits import (Homeostasis)
from ..core.linalg import (Vec3, _mat4_mul, _transform4)
from .background import (MissProgram, clear_of, reflection_chain, resolve as _resolve_env_bg)
from .camera import (ScreenFrame, resolve_camera)
from .framebuffer import (Framebuffer)
from .parallel import (TileRunner, _tiles, chunks)
from .display import (apply_display_transform, check_tonemap, resolve_exposure)
from .prepare import (attach_color_salts, build_render_package)
from .binning import (BinJob, bin_tiles)
from .raycast import (_bvh_build, _bvh_from_package)
from .emissive import (attach_emission_lights)
from .trace import (ShadowTest)
from .cutout import (ALWAYS, NEVER, glass_mode, sample_seed)
from ..scene.lights import (hash32)
from .shading import (RenderJob, _check_pass, _mesh_pass, _post_pass, _vis_buffers, attach_ao,
                                    apply_lighting, apply_shadow_mode, charge_light_samples,
                                    check_lighting, check_shadows)
from .post import (legacy_chain)
from .overlay import (legacy_overlays)
from ..scene.entity import (is_geometry)


# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: scan-prep {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `scan-prep`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept scan-prep --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
class _ProjMapJob:
    """Задание фазы П3а: мировые треугольники пакета (`wp`, по ссылке) и матрица камеры → `scr`."""
    __slots__ = ("wp", "pv", "width", "height")

    def tile_cost(self, item):
        return (item[1] - item[0]) / 64.0 + 4.0


def _proj_range(job, out, phase, item, h):
    """Фаза П3а, диапазон (t0, t1): экранные координаты в пространстве сэмплов — x, y, z, 1/w на
    вершину. Треугольник целиком за камерой или вырожденный остаётся нулями (1/w = 0 — «нет»).
    Треугольник ЧЕРЕЗ плоскость камеры (часть вершин за ней) — в однородных координатах экрана
    (x·w, y·w, z, w на вершину) с отметкой `scrk` = 1: его растеризует однородный путь ядра
    (АРХ_СВЕТ_КАМЕРЫ §4.1, уточнение С7), прежние треугольники — прежней арифметикой."""
    t0, t1 = item
    pv = job.pv; wp = job.wp
    width = job.width; height = job.height
    scr = out.planes["scr"]; scrk = out.planes["scrk"]
    h.stress()
    h.stress_amount((t1 - t0) / 64.0)
    for t in range(t0, t1):
        w = t * 9
        c0 = _transform4(pv, wp[w], wp[w + 1], wp[w + 2], 1.0)
        c1 = _transform4(pv, wp[w + 3], wp[w + 4], wp[w + 5], 1.0)
        c2 = _transform4(pv, wp[w + 6], wp[w + 7], wp[w + 8], 1.0)
        if c0[3] <= 1e-6 or c1[3] <= 1e-6 or c2[3] <= 1e-6:
            if c0[3] <= 1e-6 and c1[3] <= 1e-6 and c2[3] <= 1e-6:
                continue                               # целиком за камерой
            hv = [((c[0] * 0.5 + 0.5 * c[3]) * width, (0.5 * c[3] - c[1] * 0.5) * height, c[2], c[3])
                  for c in (c0, c1, c2)]
            if _hdet(hv) == 0.0:
                continue
            b = t * 12
            scr[b:b + 12] = _array.array("d", [v for q in hv for v in q])
            scrk[t] = 1
            continue
        iw0 = 1.0 / c0[3]; iw1 = 1.0 / c1[3]; iw2 = 1.0 / c2[3]
        x0 = (c0[0] * iw0 * 0.5 + 0.5) * width; y0 = (1.0 - (c0[1] * iw0 * 0.5 + 0.5)) * height
        x1 = (c1[0] * iw1 * 0.5 + 0.5) * width; y1 = (1.0 - (c1[1] * iw1 * 0.5 + 0.5)) * height
        x2 = (c2[0] * iw2 * 0.5 + 0.5) * width; y2 = (1.0 - (c2[1] * iw2 * 0.5 + 0.5)) * height
        if (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0) == 0.0:
            continue
        b = t * 12
        scr[b:b + 12] = _array.array("d", (x0, y0, c0[2] * iw0, iw0, x1, y1, c1[2] * iw1, iw1,
                                           x2, y2, c2[2] * iw2, iw2))


class _TriBins(BinJob):
    """Раскладка треугольников сканлайна по тайлам: прямоугольник тайлов — по габариту `scr`."""
    __slots__ = ("scr", "scrk")

    def cover(self, t):
        scr = self.scr
        b = t * 12
        W = self.width; H = self.height; ts = self.ts
        if self.scrk[t]:                              # через плоскость камеры — габарит отсечённого
            box = _clip_box(scr, b, W, H)
            if box is None:
                return None
            minx, maxx, miny, maxy = box
            return (minx // ts, maxx // ts, miny // ts, maxy // ts)
        if scr[b + 3] == 0.0:                         # отсечён проекцией
            return None
        x0 = scr[b]; y0 = scr[b + 1]; x1 = scr[b + 4]; y1 = scr[b + 5]; x2 = scr[b + 8]; y2 = scr[b + 9]
        minx = max(0, math.floor(min(x0, x1, x2))); maxx = min(W - 1, math.ceil(max(x0, x1, x2)))
        miny = max(0, math.floor(min(y0, y1, y2))); maxy = min(H - 1, math.ceil(max(y0, y1, y2)))
        if minx > maxx or miny > maxy:
            return None
        return (int(minx) // ts, int(maxx) // ts, int(miny) // ts, int(maxy) // ts)


class _ProjJob(RenderJob):
    """Задание сканлайна: общий `RenderJob` (пакет единый с рейкастом, АРХ §1), ядро —
    растеризация. Picklable — уходит воркерам.

    `prepare` — проекция и раскладка по тайлам один раз на рендер, фазами раннера (АРХ §21.4 п.5):
    `scr` — экранные координаты в пространстве сэмплов (x, y, z, 1/w на вершину; 1/w = 0 —
    треугольник за камерой или вырожденный), `bins` (`TileBins`) — номера треугольников каждого
    тайла в порядке пакета (порядок z-теста). Тайл растеризует только свои."""
    __slots__ = ("scr", "scrk", "bins")

    def prepare(self, h, tile, runner=None):
        RenderJob.prepare(self, h, tile, runner)
        runner = runner or TileRunner(1)
        pkg = self.pkg
        S = self.samples
        n = pkg.count
        mj = _ProjMapJob()
        mj.wp = pkg.wp; mj.pv = pkg.pv; mj.width = self.width * S; mj.height = self.height * S
        sp = runner.planes(h, [("scr", "d", 12 * n, (0.0,)), ("scrk", "B", n, (0,))])
        sp.bind(self, ("scr", "scrk"))
        if n:
            runner.run(h, _proj_range, mj, chunks(n), sp)
        bj = _TriBins()
        bj.grid(self.width * S, self.height * S, tile * S)
        bj.scr = self.scr; bj.scrk = self.scrk
        self.bins = bin_tiles(runner, h, bj, n)

    def hit_cost(self, rect):
        return 4.0 + self.bins.count(self.bins.tile_index(rect[0], rect[1], self.tile)) / 32.0
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: scan-prep }


def _hdet(hv):
    """Определитель матрицы однородных вершин (столбцы (X, Y, W)): 0 — вырожденный треугольник."""
    (a0, a1, _za, a3), (b0, b1, _zb, b3), (c0, c1, _zc, c3) = hv
    return a0 * (b1 * c3 - b3 * c1) - b0 * (a1 * c3 - a3 * c1) + c0 * (a1 * b3 - a3 * b1)


#: плоскость отсечения габарита: w ≥ _W_EPS (дальше — только экран, точнее не нужно)
_W_EPS = 1e-6


def _clip_box(scr, b, width, height):
    """Габарит треугольника через плоскость камеры (однородная запись `scr[b:b+12]`): многоугольник,
    отсечённый плоскостью w = ε (Сазерленд — Ходжман), → экран → (minx, maxx, miny, maxy),
    зажатый в кадр; None — вне кадра."""
    pts = [(scr[b + 4 * i], scr[b + 4 * i + 1], scr[b + 4 * i + 3]) for i in range(3)]
    poly = []
    for i in range(3):
        p = pts[i]; q = pts[(i + 1) % 3]
        pin = p[2] >= _W_EPS; qin = q[2] >= _W_EPS
        if pin:
            poly.append(p)
        if pin != qin:
            t = (_W_EPS - p[2]) / (q[2] - p[2])
            poly.append((p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t, _W_EPS))
    if not poly:
        return None
    xs = [X / w for X, _Y, w in poly]; ys = [Y / w for _X, Y, w in poly]
    minx = max(0, math.floor(min(xs))); maxx = min(width - 1, math.ceil(max(xs)))
    miny = max(0, math.floor(min(ys))); maxy = min(height - 1, math.ceil(max(ys)))
    if minx > maxx or miny > maxy:
        return None
    return int(minx), int(maxx), int(miny), int(maxy)


def _raster_homogeneous(scr, t, sx0, sy0, sx1, sy1, TW, vis_tri, vis_b1, vis_b2, dep, cut=None):
    """Растеризация треугольника ЧЕРЕЗ плоскость камеры в однородных координатах экрана
    (Олано — Грир): веса пикселя a = M⁻¹·(x, y, 1), M — столбцы (X, Y, W) вершин; пиксель — на
    треугольнике и перед камерой ⇔ все a ≥ 0; перспективно-корректные барицентрики — a / Σa, глубина
    ndc — Σ a·z (Σ a·w = 1). Без деления треугольника и без новых записей пакета."""
    b = t * 12
    X0, Y0, Z0, W0 = scr[b], scr[b + 1], scr[b + 2], scr[b + 3]
    X1, Y1, Z1, W1 = scr[b + 4], scr[b + 5], scr[b + 6], scr[b + 7]
    X2, Y2, Z2, W2 = scr[b + 8], scr[b + 9], scr[b + 10], scr[b + 11]
    # строки M⁻¹·det — векторные произведения столбцов (v1×v2, v2×v0, v0×v1)
    e0 = (Y1 * W2 - W1 * Y2, W1 * X2 - X1 * W2, X1 * Y2 - Y1 * X2)
    e1 = (Y2 * W0 - W2 * Y0, W2 * X0 - X2 * W0, X2 * Y0 - Y2 * X0)
    e2 = (Y0 * W1 - W0 * Y1, W0 * X1 - X0 * W1, X0 * Y1 - Y0 * X1)
    det = X0 * e0[0] + Y0 * e0[1] + W0 * e0[2]
    if det == 0.0:
        return
    inv = 1.0 / det
    box = _clip_box(scr, b, sx1, sy1)
    if box is None:
        return
    minx, maxx, miny, maxy = box
    minx = max(minx, sx0); miny = max(miny, sy0)
    for py in range(miny, maxy + 1):
        pyc = py + 0.5
        lrow = (py - sy0) * TW - sx0
        for px in range(minx, maxx + 1):
            pxc = px + 0.5
            a0 = (e0[0] * pxc + e0[1] * pyc + e0[2]) * inv
            a1 = (e1[0] * pxc + e1[1] * pyc + e1[2]) * inv
            a2 = (e2[0] * pxc + e2[1] * pyc + e2[2]) * inv
            if a0 < 0.0 or a1 < 0.0 or a2 < 0.0:
                continue
            sa = a0 + a1 + a2
            if sa <= 0.0:
                continue
            z = a0 * Z0 + a1 * Z1 + a2 * Z2
            k = lrow + px
            if z >= dep[k] or z < -1.0:                # ближе ближней плоскости — не видно (≡ рейкаст)
                continue
            b1 = a1 / sa; b2 = a2 / sa
            if cut is not None and not cut.exists(t, b1, b2, sample_seed(cut.pkg, px, py)):
                continue                               # прозрачность материала (АРХ_РЕНДЕРЕРЫ §6.1)
            dep[k] = z
            vis_tri[k] = t
            vis_b1[k] = b1
            vis_b2[k] = b2


def _bake_projection(scene, camera_node, width, height, aspect, ambient, overrides=None,
                     samples=1, runner=None, pass_index=0, glass="presence"):
    """bake: сцена → пакет рендера (`render/prepare.build_render_package`) + параметры кадра.
    Запрос элементов кладёт вызывающий (`_mesh_pass`)."""
    if aspect is None:
        aspect = width / float(height)
    job = _ProjJob()
    job.pkg = build_render_package(scene, camera_node, aspect, ambient, overrides, scene.h, runner)
    attach_color_salts(job.pkg, scene)           # палитра разметки солится узлом (ТЗ_ДИАГНОСТИКА Д4)
    job.pkg.pass_index = pass_index              # прогрессивный режим (АРХ_РЕНДЕРЕРЫ §4.1)
    job.pkg.glass = glass                        # режим стекла — до первого `pkg.cut`
    if job.pkg.pv is None:
        raise UnsupportedError("scanline: a non-linear camera has no matrix — the frame is assembled from a cube (Renderer.render)")
    job.view = ScreenFrame(job.pkg.pv, width * samples, height * samples)
    job.width = width; job.height = height; job.samples = samples
    job.kernel = _raster_visibility
    job.request = None
    job.overlay = None
    job.shadow = None
    return job


def _raster_visibility(job, ts, h):
    """
    ЯДРО ПОПАДАНИЯ сканлайна (АРХ §4, §10.4а): растеризовать треугольники пакета в сэмплы тайла
    (сетка s×s в пикселе) с z-тестом по глубине сэмплов тайла и записать буфер видимости —
    треугольник, ПЕРСПЕКТИВНО-КОРРЕКТНЫЕ барицентрики (b1, b2), глубину. Ничего не затеняет.
    bbox треугольника зажат ТАЙЛОМ (tile-reject, §11.4).
    """
    S = ts.s
    sx0 = ts.x0 * S; sy0 = ts.y0 * S
    TW = ts.TW
    sx1 = sx0 + TW; sy1 = sy0 + ts.th * S
    vis_tri, vis_b1, vis_b2, dep = _vis_buffers(h, ts)
    scr = job.scr; tb = job.bins
    spans = tb.spans(tb.tile_index(ts.x0, ts.y0, job.tile))
    bins = tb.bins
    if spans:
        h.stress()
        h.stress_amount(sum(hi - lo for lo, hi in spans) / 256.0)
    scrk = job.scrk
    # прозрачность (АРХ_РЕНДЕРЕРЫ §6.1): проверка — только у треугольников MASK/BLEND, после z-теста
    cut = job.pkg.cut
    if cut is not None:
        cut.bind(h, job.view)
    tcut = None
    for j in (j for lo, hi in spans for j in range(lo, hi)):
        t = bins[j]
        if cut is not None:
            kd = cut.kind(t)
            if kd == NEVER:
                continue
            tcut = None if kd == ALWAYS else cut
        if scrk[t]:                                    # через плоскость камеры — однородный путь
            _raster_homogeneous(scr, t, sx0, sy0, sx1, sy1, TW, vis_tri, vis_b1, vis_b2, dep, tcut)
            continue
        b = t * 12
        x0 = scr[b]; y0 = scr[b + 1]; z0 = scr[b + 2]; iw0 = scr[b + 3]
        x1 = scr[b + 4]; y1 = scr[b + 5]; z1 = scr[b + 6]; iw1 = scr[b + 7]
        x2 = scr[b + 8]; y2 = scr[b + 9]; z2 = scr[b + 10]; iw2 = scr[b + 11]
        area = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
        inv_area = 1.0 / area
        minx = int(max(sx0, math.floor(min(x0, x1, x2))))
        maxx = int(min(sx1 - 1, math.ceil(max(x0, x1, x2))))
        miny = int(max(sy0, math.floor(min(y0, y1, y2))))
        maxy = int(min(sy1 - 1, math.ceil(max(y0, y1, y2))))
        if minx > maxx or miny > maxy:
            continue
        for py in range(miny, maxy + 1):
            pyc = py + 0.5
            lrow = (py - sy0) * TW - sx0
            for px in range(minx, maxx + 1):
                pxc = px + 0.5
                w0 = ((x2 - x1) * (pyc - y1) - (y2 - y1) * (pxc - x1)) * inv_area
                w1 = ((x0 - x2) * (pyc - y2) - (y0 - y2) * (pxc - x2)) * inv_area
                w2 = 1.0 - w0 - w1
                if w0 < 0.0 or w1 < 0.0 or w2 < 0.0:
                    continue
                z = w0 * z0 + w1 * z1 + w2 * z2
                k = lrow + px
                if z >= dep[k] or z < -1.0:            # ближе ближней плоскости — не видно (≡ рейкаст)
                    continue
                den = w0 * iw0 + w1 * iw1 + w2 * iw2
                if den == 0.0:
                    continue
                b1 = w1 * iw1 / den; b2 = w2 * iw2 / den
                if tcut is not None and not tcut.exists(t, b1, b2, sample_seed(tcut.pkg, px, py)):
                    continue
                dep[k] = z
                vis_tri[k] = t
                vis_b1[k] = b1
                vis_b2[k] = b2
    return vis_tri, vis_b1, vis_b2, dep


def _render_projection_impl(scene, camera_node=None, width=400, height=300,
                      background=None, ambient=None, aspect=None,
                      shading="phong", luma=False, point_size=1,
                      line_mode="adaptive", wu_threshold=100000, aa=None,
                      workers=1, tile=64, line_width=1.0, line_z_test=True,
                      edges=None, edge_color=(0.0, 0.0, 0.0), edge_width=1.0,
                      edge_z_test=True, edge_bias_px=0.75, edge_hard_angle=30.0,
                      mesh_pass="shaded", want_normal=False,
                      image_edges=None, image_edge_color=(0.0, 0.0, 0.0),
                      image_depth_rel=0.02, image_normal_cos=0.6, edge_vis_filter=False,
                      exposure=None, ev100=None, tonemap="neutral", overrides=None, pool=None,
                      elements=(), samples=1, post=(), overlays=(), shadows=None, emission_lights=True,
                      pass_index=0, ao_radius=None, ao_samples=16, glass=None, lighting=None, progress=None,
                      reflect_environment=True):
    """
    scene → Framebuffer (линейный fp32 RGBA + depth). PLAN §10 / §10⅗.
    overrides — правила слоя назначения (подмена материала / исключение), сцена не меняется.
    Затенение физическое (ШАГ1_ФИЗИКА_МАТЕРИАЛА.md): ambient — яркость равномерного окружения;
    exposure/ev100 и tonemap — преобразование отображения поверхностей (фон и разметка — нет).
    shading: "flat" (грань, гранёно/дёшево) | "gouraud" (вершины, гладко/дёшево) |
             "phong" (per-pixel, точно/дорого). Ручка качества (§4.0), не безопасность.
    luma: grayscale-выход (для ASCII/ч/б; экономия небольшая — рычаг это shading).
    workers>1: тайловый параллельный рендер мешей (АРХ §21: кадр — арена общей памяти, задание —
    раз на воркер, тайлы — динамически); pool=RenderPool — переиспользуемые процессы.
    Точки, линии, рёбра — генераторы оверлеев (`overlays=`), рисуются в сэмплах тайлов;
    aa=, image_edges= — сахар над цепочкой постпроцессоров (`post=`).
    """
    _check_pass(shading, mesh_pass, edges, image_edges)
    check_shadows(shadows)                              # тени: параметр — до работы (АРХ_СВЕТ_КАМЕРЫ §3.1)
    lighting = check_lighting(lighting)                # свет прохода — до работы
    glass = glass_mode(glass, "presence")              # режим стекла пакета — до работы (cutout)
    chain = legacy_chain(image_edges, image_edge_color, image_depth_rel, image_normal_cos, aa)
    chain.extend(post)
    h = scene.h
    gens = legacy_overlays(point_size=point_size, line_mode=line_mode, line_width=line_width,
                           line_z_test=line_z_test, wu_threshold=wu_threshold, edges=edges, edge_color=edge_color,
                           edge_width=edge_width, edge_z_test=edge_z_test, edge_bias_px=edge_bias_px,
                           edge_hard_angle=edge_hard_angle, edge_vis_filter=edge_vis_filter,
                           image_depth_rel=image_depth_rel) + list(overlays)
    env, bg = _resolve_env_bg(scene, ambient, background)      # окружение и фон (АРХ §22.6)
    # камера — одно правило (явная → активная → неявная 3/4); физическая экспозиция камеры —
    # если вызов не задал ни exposure, ни ev100 (аргументы перекрывают: АРХ_СВЕТ_КАМЕРЫ §4)
    cam_node = resolve_camera(scene, camera_node, aspect if aspect is not None else width / float(height))
    if exposure is None and ev100 is None:
        ev100 = cam_node.payload.ev100()
    with TileRunner(workers, pool) as runner:     # раннер — до пакета: подготовка тоже фазами
        job = _bake_projection(scene, cam_node, width, height, aspect, env, overrides,
                               samples, runner, pass_index, glass)
        job.pkg.miss = MissProgram.of(env, bg, h)
        attach_emission_lights(job.pkg, h, _bvh_build, runner,
                               apply_lighting(job.pkg, lighting, env, h) and emission_lights)   # светящиеся меши — лампой (АРХ_РЕНДЕРЕРЫ §7.1)
        job.pkg.envchain = reflection_chain(env, job.pkg, reflect_environment, lighting, h)   # отражение окружения (E3)
        if apply_shadow_mode(job.pkg, shadows, h):    # тени: BVH пакета — фазами пула, только по нужде
            pkg = job.pkg
            job.shadow = ShadowTest(_bvh_from_package(pkg, h, runner=runner), pkg.bbox, pkg.no_cast,
                                    pkg.no_receive, pkg.cut)
        # элемент ao (АРХ_ПОСТПРОЦЕСС §5): BVH теней, если он есть, иначе — по нужде
        attach_ao(job.pkg, h, lambda: job.shadow.bvh if job.shadow is not None else
                  _bvh_from_package(job.pkg, h, runner=runner), elements, chain, ao_radius, ao_samples,
                  width * height * samples * samples)
        charge_light_samples(h, job.pkg, width * height * samples * samples)
        fb, plan = _mesh_pass(h, job, runner, mesh_pass, width, height, clear_of(bg), tile,
                              want_normal, elements, exposure, ev100, tonemap, luma, shading, chain,
                              gens, scene, cam_node, progress)
        # ── цепочка постпроцессоров (АРХ §11): image_edges=, aa= — её сахар ──
        return _post_pass(h, runner, fb, plan, width, height, tile)
