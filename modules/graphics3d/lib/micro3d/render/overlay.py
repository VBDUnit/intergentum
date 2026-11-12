# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.overlay — генераторы оверлеев (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §12).

Генератор порождает геометрию разметки В МИРЕ — точки и отрезки — из сцены: вершины, нормали,
рёбра, пользовательские линии и облака. Рендерер про генераторы не знает. Рисуют их общие примитивы
растра (`render/raster.py`) с тестом по глубине — В СЭМПЛАХ ТАЙЛА, до сведения (АРХ §10.4а, §21):
параллельно, со сглаживанием тем же аккумулятором, с тестом по глубине каждого сэмпла.

Путь данных: `emit` (главный, сцена) → `prepare_overlays` (проекция в пространство сэмплов,
сдвиг к камере, раскладка по тайлам — один раз на рендер; массивы → общая память) →
`draw_overlays` (в тайле, в порядке эмиссии — порядок на пиксель тот же, что у прохода по кадру).
"""
import array as _array
import math

from ..core.errors import MalformedError, AbstractMethodError
from ..core.linalg import Vec3, normal_matrix
from ..mesh.sets import PointSet
from ..materials.material import DEFAULT_MATERIAL
from .raster import (_bias_cam_params, _bias_params, _bias_point, _collect_line_segments,
                                   _dda_line, _project_world, _splat_point,
                                   _stroke_segment, _wu_line)
from .post import VisibleComposite
from .camera import (camera_pv, ortho_toward)
from .parallel import TileRunner, chunks
from .binning import BinJob, bin_tiles
from ..scene.entity import is_geometry


# ─────────────────────────────────────────────────────────────────────────────
# ПРИМИТИВЫ
# ─────────────────────────────────────────────────────────────────────────────

class Primitives:
    """Мировые примитивы генератора: точки (x, y, z, r, g, b, a) и отрезки
    (ax, ay, az, bx, by, bz, r0, g0, b0, r1, g1, b1, a) — плоскими массивами. `seg_mask` — None
    или флаг на слот отрезка (0 — слот пуст): генератор, считающий фазами раннера, пишет отрезок
    в свой слот без сжатия массива в главном (АРХ §21.4)."""
    __slots__ = ("points", "segments", "seg_mask")
    PT = 7
    SEG = 13

    def __init__(self):
        self.points = _array.array("d")
        self.segments = _array.array("d")
        self.seg_mask = None

    @property
    def point_count(self):
        return len(self.points) // self.PT

    @property
    def segment_count(self):
        """Число отрезков (непустых слотов)."""
        n = len(self.segments) // self.SEG
        return n if self.seg_mask is None else sum(self.seg_mask)

    def add_point(self, p, rgba):
        self.points.extend(p); self.points.extend(rgba)

    def add_segment(self, a, b, c0, c1, alpha):
        self.segments.extend(a); self.segments.extend(b)
        self.segments.extend(c0); self.segments.extend(c1); self.segments.append(alpha)

    def segment(self, i):
        b = i * self.SEG
        s = self.segments
        return (s[b], s[b + 1], s[b + 2]), (s[b + 3], s[b + 4], s[b + 5])


class OverlayStyle:
    """Как рисовать примитивы генератора: тест по глубине, сдвиг к камере (пиксели), способ
    линий ('adaptive'|'wu'|'dda'), толщина линий — В ПИКСЕЛЯХ (в сэмплах — ×s), размер точки —
    в клетках сетки рисования (сэмплах),
    порог «много отрезков → dda» у adaptive, цель — буфер кадра (`color` или слой)."""
    __slots__ = ("z_test", "bias_px", "line_mode", "width", "point_size", "wu_threshold", "target")

    def __init__(self, z_test=True, bias_px=0.0, line_mode="adaptive", width=1.0, point_size=1,
                 wu_threshold=100000, target="color"):
        if line_mode not in ("adaptive", "wu", "dda"):
            raise MalformedError("line_mode: adaptive|wu|dda")
        self.z_test = bool(z_test); self.bias_px = float(bias_px); self.line_mode = line_mode
        self.width = float(width); self.point_size = int(point_size)
        self.wu_threshold = int(wu_threshold); self.target = target


# ─────────────────────────────────────────────────────────────────────────────
# БАЗОВЫЙ КЛАСС
# ─────────────────────────────────────────────────────────────────────────────

class OverlayGenerator:
    """Генератор оверлея (АРХ §12.1): `emit(сцена, камера, h, раннер) → Primitives` в мире +
    `style`. Раннер рендера — для тяжёлой эмиссии фазами пула (АРХ §21.4; пример — `Edges`);
    лёгкая эмиссия его не трогает. Слои и постпроцессоры, которые ему нужны (`layers`, `post`),
    конвейер добавляет сам."""

    def __init__(self, style=None):
        self.style = style if style is not None else OverlayStyle()

    def emit(self, scene, camera_node, h, runner=None):
        raise AbstractMethodError()

    def layers(self):
        """Имена слоёв-буферов (RGBA, display), в которые генератор рисует вместо `color`."""
        t = self.style.target
        return () if t == "color" else (t,)

    def post(self):
        """Постпроцессоры, которые сводят его слой в кадр."""
        return ()

    def __repr__(self):
        return type(self).__name__


def _geometry_nodes(scene):
    return [nd for nd in scene.iter_nodes() if is_geometry(nd.payload)]


def _world(Wm, x, y, z):
    return (Wm[0] * x + Wm[1] * y + Wm[2] * z + Wm[3],
            Wm[4] * x + Wm[5] * y + Wm[6] * z + Wm[7],
            Wm[8] * x + Wm[9] * y + Wm[10] * z + Wm[11])


def _normal_dir(N, x, y, z):
    nx = N[0] * x + N[1] * y + N[2] * z
    ny = N[3] * x + N[4] * y + N[5] * z
    nz = N[6] * x + N[7] * y + N[8] * z
    L = math.sqrt(nx * nx + ny * ny + nz * nz)
    return (nx / L, ny / L, nz / L) if L > 0.0 else (0.0, 0.0, 0.0)


def _diag(ws):
    """Диагональ габарита набора мировых точек."""
    if not ws:
        return 0.0
    lo = [min(p[k] for p in ws) for k in range(3)]
    hi = [max(p[k] for p in ws) for k in range(3)]
    return math.sqrt(sum((hi[k] - lo[k]) ** 2 for k in range(3)))


def _rgb(c):
    return tuple(float(x) for x in tuple(c)[:3])


# ─────────────────────────────────────────────────────────────────────────────
# ВСТРОЕННЫЕ
# ─────────────────────────────────────────────────────────────────────────────

class UserPoints(OverlayGenerator):
    """Облака точек сцены (PointSet): цвет — канал `color` или материал узла."""

    def __init__(self, point_size=1, **style):
        OverlayGenerator.__init__(self, OverlayStyle(point_size=point_size, **style))

    def emit(self, scene, camera_node, h, runner=None):
        out = Primitives()
        for node in scene.iter_nodes():
            geom = node.payload
            if not isinstance(geom, PointSet):
                continue
            Wm = node.world_matrix().m
            pos = geom.positions; vc = geom.vertex_count
            color = geom.channel("color")
            br, bg, bb, ba = (node.material or DEFAULT_MATERIAL).resolve()["base_color"]
            h.stress()
            h.stress_amount(vc / 256.0)
            for v in range(vc):
                b = v * 3
                w = _world(Wm, pos[b], pos[b + 1], pos[b + 2])
                c = (color[b], color[b + 1], color[b + 2]) if color is not None else (br, bg, bb)
                out.add_point(w, c + (ba,))
        return out


class UserLines(OverlayGenerator):
    """Линейные объекты сцены (LineSet и всё, что отдаёт рёбра без треугольников)."""

    def __init__(self, line_mode="adaptive", width=1.0, z_test=True, wu_threshold=100000, **style):
        OverlayGenerator.__init__(self, OverlayStyle(z_test=z_test, line_mode=line_mode, width=width,
                                                     wu_threshold=wu_threshold, **style))

    def emit(self, scene, camera_node, h, runner=None):
        return _segments(_collect_line_segments(scene, h))


class Edges(OverlayGenerator):
    """Рёбра мешей: all / hard / silhouette / feature (АРХ §12.2; прежний `edges=`). `vis_filter`
    — рисовать в слой без теста глубины и оставлять только пиксели у разрыва глубины (видимые
    силуэты) постпроцессором `VisibleComposite`."""

    def __init__(self, mode="all", color=(0.0, 0.0, 0.0), width=1.0, z_test=True, bias_px=0.75,
                 hard_angle=30.0, line_mode="adaptive", wu_threshold=100000, vis_filter=False,
                 depth_rel=0.02):
        if mode not in ("all", "hard", "silhouette", "feature"):
            raise MalformedError("edges: all|hard|silhouette|feature (or None)")
        target = "overlay.edges" if vis_filter else "color"
        OverlayGenerator.__init__(self, OverlayStyle(z_test=z_test and not vis_filter, bias_px=bias_px,
                                                     line_mode=line_mode, width=width,
                                                     wu_threshold=wu_threshold, target=target))
        self.mode = mode; self.color = _rgb(color); self.hard_angle = hard_angle
        self.vis_filter = vis_filter; self.depth_rel = depth_rel

    def emit(self, scene, camera_node, h, runner=None):
        cam = camera_node.world_matrix().transform_point(0.0, 0.0, 0.0)
        # силуэт ортографии — по оси камеры, не от её позиции (АРХ_РЕНДЕРЕРЫ §5.2, Р2.1)
        return mesh_edges(scene, h, self.color, mode=self.mode, hard_angle_deg=self.hard_angle,
                          cam_pos=Vec3(*cam), runner=runner, toward=ortho_toward(camera_pv(camera_node, 1.0)))

    def post(self):
        if not self.vis_filter:
            return ()
        return (VisibleComposite(self.style.target, "color", depth_rel=self.depth_rel),)


class Wire(Edges):
    """Все рёбра треугольников (каркас)."""

    def __init__(self, color=(0.0, 0.0, 0.0), width=1.0, z_test=True, **kw):
        Edges.__init__(self, "all", color=color, width=width, z_test=z_test, **kw)


class VertexPoints(OverlayGenerator):
    """Точки в вершинах рендер-мешей; цвет — постоянный или из ключа вершин (`key`)."""

    def __init__(self, size=2, color=(1.0, 1.0, 0.0), key=None, **style):
        OverlayGenerator.__init__(self, OverlayStyle(point_size=size, **style))
        self.color = _rgb(color); self.key = key

    def emit(self, scene, camera_node, h, runner=None):
        out = Primitives()
        for node in _geometry_nodes(scene):
            rm = node.payload.render_mesh(h)
            Wm = node.world_matrix().m
            pos = rm.positions; vc = rm.vertex_count
            col = rm.channel(self.key) if self.key is not None else None
            h.stress()
            h.stress_amount(vc / 256.0)
            for v in range(vc):
                b = v * 3
                c = (col[b], col[b + 1], col[b + 2]) if col is not None else self.color
                out.add_point(_world(Wm, pos[b], pos[b + 1], pos[b + 2]), tuple(c) + (1.0,))
        return out


class VertexNormals(OverlayGenerator):
    """Отрезки нормалей из вершин; длина — доля диагонали габарита узла в мире."""

    def __init__(self, length=0.05, color=(0.2, 0.4, 1.0), z_test=True, width=1.0, **style):
        OverlayGenerator.__init__(self, OverlayStyle(z_test=z_test, width=width, **style))
        self.length = float(length); self.color = _rgb(color)

    def emit(self, scene, camera_node, h, runner=None):
        out = Primitives()
        for node in _geometry_nodes(scene):
            rm = node.payload.render_mesh(h)
            Wm = node.world_matrix().m
            N = normal_matrix(Wm)
            pos = rm.positions; nrm = rm.channel("normal"); vc = rm.vertex_count
            h.stress()
            h.stress_amount(vc / 128.0)
            ws = [_world(Wm, pos[3 * v], pos[3 * v + 1], pos[3 * v + 2]) for v in range(vc)]
            L = self.length * _diag(ws)
            for v in range(vc):
                b = v * 3
                d = _normal_dir(N, nrm[b], nrm[b + 1], nrm[b + 2])
                p = ws[v]
                out.add_segment(p, (p[0] + d[0] * L, p[1] + d[1] * L, p[2] + d[2] * L),
                                self.color, self.color, 1.0)
        return out


class FaceNormals(OverlayGenerator):
    """Отрезки нормалей граней из их центров (грань — по `tri_face`: многоугольная грань — одна
    нормаль, центр и нормаль взвешены площадями её треугольников)."""

    def __init__(self, length=0.05, color=(1.0, 0.4, 0.2), z_test=True, width=1.0, **style):
        OverlayGenerator.__init__(self, OverlayStyle(z_test=z_test, width=width, **style))
        self.length = float(length); self.color = _rgb(color)

    def emit(self, scene, camera_node, h, runner=None):
        out = Primitives()
        for node in _geometry_nodes(scene):
            rm = node.payload.render_mesh(h)
            Wm = node.world_matrix().m
            pos = rm.positions; idx = rm.indices; tc = rm.triangle_count
            tf = rm.tri_face
            h.stress()
            h.stress_amount(tc / 128.0)
            ws = [_world(Wm, pos[3 * v], pos[3 * v + 1], pos[3 * v + 2]) for v in range(rm.vertex_count)]
            L = self.length * _diag(ws)
            acc = {}
            for t in range(tc):
                a = ws[idx[3 * t]]; b = ws[idx[3 * t + 1]]; c = ws[idx[3 * t + 2]]
                ux = b[0] - a[0]; uy = b[1] - a[1]; uz = b[2] - a[2]
                vx = c[0] - a[0]; vy = c[1] - a[1]; vz = c[2] - a[2]
                n = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)   # 2·площадь·нормаль
                ar = math.sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2])
                f = tf[t] if tf is not None else t
                s = acc.setdefault(f, [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
                for k in range(3):
                    s[k] += n[k]
                    s[3 + k] += ar * (a[k] + b[k] + c[k]) / 3.0
                s[6] += ar
            for f in sorted(acc):
                s = acc[f]
                nl = math.sqrt(s[0] * s[0] + s[1] * s[1] + s[2] * s[2])
                if nl == 0.0 or s[6] == 0.0:
                    continue
                p = (s[3] / s[6], s[4] / s[6], s[5] / s[6])
                d = (s[0] / nl, s[1] / nl, s[2] / nl)
                out.add_segment(p, (p[0] + d[0] * L, p[1] + d[1] * L, p[2] + d[2] * L),
                                self.color, self.color, 1.0)
        return out


# ── рёбра мешей: таблица рёбер меша (раз на меш) + две фазы раннера на кадр (АРХ §12, §21.4) ──

# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: overlay-edges {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `overlay-edges`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept overlay-edges --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
class _EdgeTriJob:
    """Задание фазы рёбер Р1: по узлу — позиции, индексы, мировая матрица, первый глобальный номер
    треугольника. Элемент — (узел, t0, t1)."""
    __slots__ = ("src",)

    def tile_cost(self, item):
        return (item[2] - item[1]) / 128.0 + 4.0


def _edge_tris(job, out, phase, item, h):
    """Р1: мировая единичная нормаль и центр треугольника (6 чисел); вырожденный — нулевая
    нормаль и флаг `tdeg`."""
    ni, t0, t1 = item
    pos, idx, W, base = job.src[ni][:4]
    tn = out.planes["tn"]; tdeg = out.planes["tdeg"]
    h.stress()
    h.stress_amount((t1 - t0) / 128.0)
    for t in range(t0, t1):
        b = 3 * t
        w = []
        for v in (idx[b], idx[b + 1], idx[b + 2]):
            x = pos[3 * v]; y = pos[3 * v + 1]; z = pos[3 * v + 2]
            w.append((W[0] * x + W[1] * y + W[2] * z + W[3],
                      W[4] * x + W[5] * y + W[6] * z + W[7],
                      W[8] * x + W[9] * y + W[10] * z + W[11]))
        w0, w1, w2 = w
        ux = w1[0]-w0[0]; uy = w1[1]-w0[1]; uz = w1[2]-w0[2]
        vx = w2[0]-w0[0]; vy = w2[1]-w0[1]; vz = w2[2]-w0[2]
        nx = uy*vz - uz*vy; ny = uz*vx - ux*vz; nz = ux*vy - uy*vx
        nl = math.sqrt(nx*nx + ny*ny + nz*nz)
        g = base + t
        if nl < 1e-12:
            tdeg[g] = 1                          # вырожденный треугольник
            continue
        tn[6 * g:6 * g + 6] = _array.array("d", (nx/nl, ny/nl, nz/nl,
                                                 (w0[0]+w1[0]+w2[0])/3.0, (w0[1]+w1[1]+w2[1])/3.0,
                                                 (w0[2]+w1[2]+w2[2])/3.0))


class _EdgeKeepJob:
    """Задание фазы рёбер Р2: таблицы рёбер узлов (`Mesh.edge_table`), нормали треугольников Р1
    (по ссылке), правило отбора. Элемент — (узел, e0, e1)."""
    __slots__ = ("src", "tn", "tdeg", "mode", "cos_thr", "cam", "front", "color", "toward")

    def tile_cost(self, item):
        return (item[2] - item[1]) / 128.0 + 4.0


def _edge_keep(job, out, phase, item, h):
    """Р2: решить по ребру (граница / складка / силуэт / все) и записать мировой отрезок в слот
    ребра (13 чисел, как `Primitives`) + флаг маски."""
    ni, e0, e1 = item
    pos, idx, W, tbase, ev, eoff, etri, ebase = job.src[ni]
    tn = job.tn; tdeg = job.tdeg
    seg = out.planes["segments"]; keep_f = out.planes["seg_mask"]
    mode = job.mode; cos_thr = job.cos_thr; front = job.front
    want_crease = mode in ("hard", "feature")
    want_sil = mode in ("silhouette", "feature")
    cam = job.cam
    tw = job.toward                    # ортография: постоянное направление к камере (АРХ_РЕНДЕРЕРЫ §5.2)
    have_cam = cam is not None or tw is not None
    if cam is not None:
        cpx, cpy, cpz = cam
    er, eg, eb = job.color
    h.stress()
    h.stress_amount((e1 - e0) / 128.0)
    for e in range(e0, e1):
        if mode != "all":
            faces = []
            for j in range(eoff[e], eoff[e + 1]):
                g = tbase + etri[j]
                if not tdeg[g]:
                    faces.append(g)
            keep = False
            if len(faces) <= 1:
                keep = True                  # boundary / открытое ребро — всегда
            else:
                f0 = 6 * faces[0]; f1 = 6 * faces[1]
                if want_crease:
                    d = tn[f0]*tn[f1] + tn[f0+1]*tn[f1+1] + tn[f0+2]*tn[f1+2]
                    if d > 1.0: d = 1.0
                    elif d < -1.0: d = -1.0
                    if d < cos_thr:          # двугранный угол > порога
                        keep = True
                if not keep and want_sil and have_cam:
                    if tw is not None:
                        s0 = tn[f0]*tw[0] + tn[f0+1]*tw[1] + tn[f0+2]*tw[2]
                        s1 = tn[f1]*tw[0] + tn[f1+1]*tw[1] + tn[f1+2]*tw[2]
                    else:
                        s0 = (tn[f0]*(cpx-tn[f0+3]) + tn[f0+1]*(cpy-tn[f0+4])
                              + tn[f0+2]*(cpz-tn[f0+5]))
                        s1 = (tn[f1]*(cpx-tn[f1+3]) + tn[f1+1]*(cpy-tn[f1+4])
                              + tn[f1+2]*(cpz-tn[f1+5]))
                    if s0 * s1 < 0.0:        # грани по разные стороны от взгляда
                        keep = True
            if not keep:
                continue
            if front and have_cam and faces:
                # backface-cull (object-space hidden-line, ВЫПУКЛЫЕ тела): ребро видимо, только
                # если ≥1 смежная грань повёрнута К КАМЕРЕ
                vis = False
                for g in faces:
                    f = 6 * g
                    if tw is not None:
                        side = tn[f]*tw[0] + tn[f+1]*tw[1] + tn[f+2]*tw[2]
                    else:
                        side = tn[f]*(cpx-tn[f+3]) + tn[f+1]*(cpy-tn[f+4]) + tn[f+2]*(cpz-tn[f+5])
                    if side > 0.0:
                        vis = True
                        break
                if not vis:
                    continue
        a = ev[2 * e]; c = ev[2 * e + 1]
        k = 13 * (ebase + e)
        out_v = []
        for v in (a, c):
            x = pos[3 * v]; y = pos[3 * v + 1]; z = pos[3 * v + 2]
            out_v.extend((W[0]*x + W[1]*y + W[2]*z + W[3], W[4]*x + W[5]*y + W[6]*z + W[7],
                          W[8]*x + W[9]*y + W[10]*z + W[11]))
        seg[k:k + 13] = _array.array("d", out_v + [er, eg, eb, er, eg, eb, 1.0])
        keep_f[ebase + e] = 1


def mesh_edges(scene, h, edge_color=(0.0, 0.0, 0.0), mode="all", hard_angle_deg=30.0,
               cam_pos=None, front_facing_only=False, runner=None, toward=None):
    """
    `toward` — постоянное направление к камере у ортографии (`render.camera.ortho_toward`): тогда
    силуэт и отсечение изнанки — по нему, а не от `cam_pos` (АРХ_РЕНДЕРЕРЫ §5.2).
    ИСТОЧНИК отрезков из РЁБЕР рендер-мешей (§10¾, §10¾-bis; АРХ §12, §21.4) → `Primitives`
    с маской `seg_mask` (отрезок ребра e — в слоте e, оставленные — флаг 1; порядок — порядок
    рёбер). Рёбра сварены по ПОЗИЦИИ (`Mesh.edge_table`, строится раз на меш).

    mode — какие рёбра оставлять (object-space feature-набор):
      "all"        — ВСЕ рёбра (wireframe с диагоналями триангуляции);
      "hard"       — crease ∪ boundary (складки по двугранному углу + открытые края);
      "silhouette" — silhouette ∪ boundary (контур относительно камеры + края);
      "feature"    — crease ∪ silhouette ∪ boundary (полный CAD-набор).
    Компоненты:
      • boundary  — ребро с ≤1 невырожденным смежным треугольником (всегда);
      • crease    — двугранный угол между первыми двумя смежными гранями > hard_angle_deg;
      • silhouette— грани по РАЗНЫЕ стороны от взгляда: dot(n1,cam−c1)·dot(n2,cam−c2) < 0.
    Нормали граней — МИРОВЫЕ: годятся и для угла, и для силуэта (нужна мировая камера cam_pos).
    Работа на кадр — фазы раннера Р1 (нормали треугольников) и Р2 (решение по ребру).
    """
    runner = runner or TileRunner(1)
    cam = None if cam_pos is None else (cam_pos.x, cam_pos.y, cam_pos.z)
    src = []
    titems = []; eitems = []
    nt = 0; ne = 0
    for ni, node in enumerate(nd for nd in scene.iter_nodes() if is_geometry(nd.payload)):
        rm = node.payload.render_mesh(h)
        ev, eoff, etri = rm.edge_table(h)
        E = len(eoff) - 1
        tc = rm.triangle_count
        src.append((rm.positions, rm.indices, tuple(node.world_matrix().m), nt, ev, eoff, etri, ne))
        titems.extend((ni, a, b) for a, b in chunks(tc))
        eitems.extend((ni, a, b) for a, b in chunks(E))
        nt += tc; ne += E
    h.bits_cost(ne, 30)
    keep_job = _EdgeKeepJob()
    keep_job.src = src; keep_job.mode = mode; keep_job.front = bool(front_facing_only)
    keep_job.cos_thr = math.cos(math.radians(hard_angle_deg)); keep_job.cam = cam
    keep_job.toward = tuple(toward) if toward is not None else None
    keep_job.color = tuple(edge_color)
    if mode != "all":
        tp = runner.planes(h, [("tn", "d", 6 * nt, (0.0,)), ("tdeg", "B", nt, (0,))])
        tj = _EdgeTriJob()
        tj.src = src
        if titems:
            runner.run(h, _edge_tris, tj, titems, tp)
        keep_job.tn = tp["tn"]; keep_job.tdeg = tp["tdeg"]
    else:
        tp = None
        keep_job.tn = keep_job.tdeg = None
    sp = runner.planes(h, [("segments", "d", 13 * ne, (0.0,)), ("seg_mask", "B", ne, (0,))])
    if eitems:
        runner.run(h, _edge_keep, keep_job, eitems, sp)
    if tp is not None:
        tp.release()
    out = Primitives()
    sp.bind(out, ("segments", "seg_mask"))
    return out
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: overlay-edges }


def _collect_mesh_edges(scene, h, edge_color=(0.0, 0.0, 0.0), mode="all",
                        hard_angle_deg=30.0, cam_pos=None, front_facing_only=False, toward=None):
    """Рёбра мешей кортежами (ax, ay, az, bx, by, bz, r0, g0, b0, r1, g1, b1, a) — для SVG;
    источник один — `mesh_edges` (`toward` — ортография, см. там)."""
    prim = mesh_edges(scene, h, edge_color, mode, hard_angle_deg, cam_pos, front_facing_only, toward=toward)
    sg = prim.segments; mask = prim.seg_mask
    return [tuple(sg[13 * e:13 * e + 13]) for e in range(len(mask)) if mask[e]]


def _segments(tuples):
    """Кортежи прежних источников отрезков → Primitives."""
    out = Primitives()
    for s in tuples:
        out.add_segment(s[0:3], s[3:6], s[6:9], s[9:12], s[12])
    return out


def legacy_overlays(point_size=1, line_mode="adaptive", line_width=1.0, line_z_test=True,
                    wu_threshold=100000, edges=None, edge_color=(0.0, 0.0, 0.0), edge_width=1.0,
                    edge_z_test=True, edge_bias_px=0.75, edge_hard_angle=30.0,
                    edge_vis_filter=False, image_depth_rel=0.02):
    """Прежние параметры рендеров (точки, линии, `edges=`) — сахар над генераторами (АРХ §19).
    Порядок прежний: точки, линии, рёбра."""
    gens = [UserPoints(point_size=point_size),
            UserLines(line_mode=line_mode, width=line_width, z_test=line_z_test,
                      wu_threshold=wu_threshold)]
    if edges is not None:
        gens.append(Edges(edges, color=edge_color, width=edge_width, z_test=edge_z_test,
                          bias_px=edge_bias_px, hard_angle=edge_hard_angle, line_mode=line_mode,
                          wu_threshold=wu_threshold, vis_filter=edge_vis_filter,
                          depth_rel=image_depth_rel))
    return gens


# ─────────────────────────────────────────────────────────────────────────────
# ПОДГОТОВКА (главный, раз на рендер) И РИСОВАНИЕ (тайл)
# ─────────────────────────────────────────────────────────────────────────────

# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: overlay-prep {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `overlay-prep`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept overlay-prep --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
class OverlayPlan:
    """Спроецированные примитивы всех генераторов в пространстве СЭМПЛОВ и раскладка по тайлам
    (АРХ §12, §21.4). `prim` — по 15 чисел на примитив в порядке эмиссии (генератор за
    генератором: его точки, затем отрезки): [вид (0 — точка, 1 — отрезок, −1 — нет: за камерой
    или пустой слот), x0, y0, z0, x1, y1, z1, r0, g0, b0, r1, g1, b1, a, генератор] (у точки
    x1..z1 и r1..b1 — нули). `bins` — `TileBins` с ценами тайлов. `styles` — (z_test, aa,
    линии_wu, толщина в сэмплах, размер точки в сэмплах, цель) на генератор."""
    __slots__ = ("prim", "bins", "tile", "styles", "targets")

    def empty(self):
        return not len(self.bins.bins)

    def tile_cost(self, rect):
        """Честная цена оверлеев тайла: пол и длина каждого примитива корзины (по экранной
        длине/площади, считается фазой раскладки)."""
        return self.bins.cost(self.bins.tile_index(rect[0], rect[1], self.tile))


_PR = 15


class _OvProjJob:
    """Задание проекции примитивов: по генератору — массивы примитивов (точки, отрезки, маска)
    и сдвиг к камере. Элемент — (генератор, вид 0|1, i0, i1, слот0)."""
    __slots__ = ("src", "pv", "width", "height", "cam", "vd")

    def tile_cost(self, item):
        return (item[3] - item[2]) / 64.0 + 4.0


def _ov_project(job, out, phase, item, h):
    """Проекция диапазона точек или отрезков генератора в слоты `prim` (в сэмплах)."""
    gi, kind, i0, i1, o = item
    pts, sg, mask, persp_f, ortho_d = job.src[gi]
    pv = job.pv; Ws = job.width; Hs = job.height; cam = job.cam; vd = job.vd
    prim = out.planes["prim"]
    do_bias = persp_f is not None or ortho_d is not None
    h.stress()
    h.stress_amount((i1 - i0) / 64.0)
    PT = Primitives.PT; SEG = Primitives.SEG
    for i in range(i0, i1):
        k = _PR * o
        o += 1
        if kind == 0:
            b = i * PT
            sp = _project_world(pv, pts[b], pts[b + 1], pts[b + 2], Ws, Hs)
            if sp is None:
                prim[k] = -1.0
                continue
            prim[k:k + _PR] = _array.array("d", (0.0, sp[0], sp[1], sp[2], 0.0, 0.0, 0.0,
                                                 pts[b + 3], pts[b + 4], pts[b + 5], 0.0, 0.0, 0.0,
                                                 pts[b + 6], gi))
            continue
        if mask is not None and not mask[i]:
            prim[k] = -1.0
            continue
        b = i * SEG
        a = (sg[b], sg[b + 1], sg[b + 2]); c = (sg[b + 3], sg[b + 4], sg[b + 5])
        if do_bias:
            a = _bias_point(a[0], a[1], a[2], persp_f, ortho_d, cam, vd)
            c = _bias_point(c[0], c[1], c[2], persp_f, ortho_d, cam, vd)
        pa = _project_world(pv, a[0], a[1], a[2], Ws, Hs)
        pb = _project_world(pv, c[0], c[1], c[2], Ws, Hs)
        if pa is None or pb is None:
            prim[k] = -1.0
            continue
        prim[k:k + _PR] = _array.array("d", (1.0,) + pa + pb + tuple(sg[b + 6:b + 13]) + (gi,))


class _OvBins(BinJob):
    """Раскладка примитивов оверлеев: прямоугольник тайлов — габарит с полем толщины/размера;
    вес — цена рисования (пол + шаги тонкой линии или клетки габарита толстой)."""
    __slots__ = ("prim", "styles")
    WEIGHTED = True

    def _box(self, i):
        p = self.prim
        k = _PR * i
        kind = p[k]
        if kind < 0.0:
            return None
        st = self.styles[int(p[k + 14])]
        if kind > 0.0:
            pad = st[3] * 0.5 + 2.0
            x0 = min(p[k + 1], p[k + 4]) - pad; x1 = max(p[k + 1], p[k + 4]) + pad
            y0 = min(p[k + 2], p[k + 5]) - pad; y1 = max(p[k + 2], p[k + 5]) + pad
            # вес — на КАЖДЫЙ покрытый тайл: рисование в тайле обрезано его окном (`_stroke_segment` списывает
            # габарит ∩ окно), поэтому доля примитива — не больше одного тайла сэмплов (длинная толстая линия через
            # весь кадр иначе брала всю площадь габарита в каждом тайле — квадратичный аванс, отчёт 11.11)
            ts = self.ts
            cost = 4.0 + (min((x1 - x0) * (y1 - y0), ts * ts) if st[2] else min((x1 - x0) + (y1 - y0), 2.0 * ts)) \
                / 128.0
        else:
            pad = st[4] + 1.0
            x0 = p[k + 1] - pad; x1 = p[k + 1] + pad; y0 = p[k + 2] - pad; y1 = p[k + 2] + pad
            cost = 2.0
        return x0, y0, x1, y1, cost

    def cover(self, i):
        b = self._box(i)
        if b is None:
            return None
        ts = self.ts
        bx0 = max(0, int(math.floor(b[0])) // ts); bx1 = min(self.tx - 1, int(math.floor(b[2])) // ts)
        by0 = max(0, int(math.floor(b[1])) // ts); by1 = min(self.ty - 1, int(math.floor(b[3])) // ts)
        if bx0 > bx1 or by0 > by1:
            return None
        return (bx0, bx1, by0, by1)

    def weight(self, i):
        return self._box(i)[4]


def prepare_overlays(gens, scene, camera_node, pv, width, height, samples, tile, h, runner=None):
    """Эмиссия всех генераторов и подготовка к рисованию в сэмплах тайлов (АРХ §12, §21.4):
    эмиссия — генератором (тяжёлая — фазами раннера), проекция и раскладка — фазами раннера."""
    runner = runner or TileRunner(1)
    S = samples
    Ws = width * S; Hs = height * S
    styles = []
    cam = camera_node.world_matrix().transform_point(0.0, 0.0, 0.0)
    thf, oh, vd = _bias_cam_params(camera_node)
    job = _OvProjJob()
    job.pv = pv; job.width = Ws; job.height = Hs; job.cam = cam; job.vd = vd
    job.src = []
    items = []
    total = 0
    for gi, g in enumerate(gens):
        st = g.style
        prim = g.emit(scene, camera_node, h, runner)
        n_seg = prim.segment_count
        if st.line_mode == "adaptive":
            wu = n_seg <= st.wu_threshold
        else:
            wu = st.line_mode == "wu"
        width_s = st.width * S
        # размер точки — в клетках сетки, по которой рисуется кадр (как прежде у супербуфера SSAA)
        styles.append((st.z_test, wu, width_s > 1.0, width_s, st.point_size, st.target))
        persp_f, ortho_d = _bias_params(st.bias_px, Hs, thf, oh, vd)
        job.src.append((prim.points, prim.segments, prim.seg_mask, persp_f, ortho_d))
        for kind, count in ((0, len(prim.points) // Primitives.PT),
                            (1, len(prim.segments) // Primitives.SEG)):
            for a, b in chunks(count):
                items.append((gi, kind, a, b, total + a))
            total += count
    h.bits_cost(total, 30)
    pp = runner.planes(h, [("prim", "d", _PR * total, (0.0,))])
    plan = OverlayPlan()
    pp.bind(plan, ("prim",))
    if items:
        runner.run(h, _ov_project, job, items, pp)
    bj = _OvBins()
    bj.grid(Ws, Hs, tile * S)
    bj.prim = plan.prim; bj.styles = styles
    plan.bins = bin_tiles(runner, h, bj, total)
    plan.tile = tile; plan.styles = styles
    plan.targets = sorted({s[5] for s in styles})
    return plan
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: overlay-prep }


def draw_overlays(plan, ts, stores, depth, h):
    """Нарисовать примитивы тайла в хранилища сэмплов (`stores` — {цель: RGBA-хранилище},
    `depth` — хранилище глубины) в порядке эмиссии. Окно — сэмплы тайла."""
    tb = plan.bins
    spans = tb.spans(tb.tile_index(ts.x0, ts.y0, plan.tile))
    if not spans:
        return
    S = ts.s
    win = (ts.x0 * S, ts.y0 * S, ts.x0 * S + ts.TW, ts.y0 * S + ts.th * S, ts.TW)
    p = plan.prim; styles = plan.styles; bins = tb.bins
    h.stress()
    h.stress_amount(sum(hi - lo for lo, hi in spans) / 64.0)
    for j in (j for lo, hi in spans for j in range(lo, hi)):
        b = _PR * bins[j]
        if p[b] > 0.0:                                  # отрезок
            z_test, wu, thick, width_s, _ps, target = styles[int(p[b + 14])]
            col = stores[target]
            ca = (p[b + 7], p[b + 8], p[b + 9]); cb = (p[b + 10], p[b + 11], p[b + 12])
            if thick:
                _stroke_segment(col, depth, win, p[b + 1], p[b + 2], p[b + 3], p[b + 4],
                                p[b + 5], p[b + 6], ca, cb, p[b + 13], width_s, wu, h, z_test)
            else:
                draw = _wu_line if wu else _dda_line
                draw(col, depth, win, p[b + 1], p[b + 2], p[b + 3], p[b + 4], p[b + 5],
                     p[b + 6], ca, cb, p[b + 13], h, z_test)
        else:                                           # точка
            _z, _wu, _t, _w, size, target = styles[int(p[b + 14])]
            _splat_point(stores[target], depth, win, p[b + 1], p[b + 2], p[b + 3],
                         p[b + 7], p[b + 8], p[b + 9], p[b + 13], size)
