# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mesh.builders — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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
from ..core.limits import (_builder_h)
from ..core.linalg import (_rotate_about_axis, _unproject)
from .faceid import (ensure_face_ids, salted_face_id)
from .geometry import (Mesh, PolyMesh)
from .table import (PropertyTable, concat_tables)
from .triangulate import (_accum_add, _fit_plane, _project_to_plane, _resolve_normal_mode, _to_mesh_arrays, ear_clip)
from ..scene.spline import (Shape, Spline, _as_contour)


def loft_strip(ring_a, ring_b, closed=True, normal_mode="auto", h=None):
    """
    Протянуть ПОЛОСУ треугольников между двумя контурами равной длины.
    Общий кирпич для extrude (копии контура вдоль вектора) и revolve (копии поворотом).
      closed=True  — контуры замкнуты (кольцо): последняя точка соединяется с первой;
      closed=False — открытая полоса.
      normal_mode  — "A"/"B"/"auto"/"auto_flip" (см. _resolve_normal_mode).
    Возвращает (points, tris): points = ring_a + ring_b (3D-точки), tris — индексы в них.

    Вегетативка: пол-в-единицу + линейка по точкам; кортизол за выход ДО аллокации.
    """
    hh = _builder_h(h)
    hh.stress()
    n = len(ring_a)
    if n != len(ring_b):
        raise MalformedError("loft_strip: contours of different length (%d != %d)" % (n, len(ring_b)))
    if n < 2:
        raise MalformedError("loft_strip: contour has < 2 points")
    hh.bits_cost(n, 30)
    hh.stress()
    hh.stress_amount(n / 8.0)                               # атом (вершина) дёшев
    hh.charge(n * 2 * 48 + n * 6 * 4)                # точки + индексы, ДО аллокации (§16)

    flip = _resolve_normal_mode(ring_a, ring_b, normal_mode, hh)
    pts = list(ring_a) + list(ring_b)
    tris = []
    segs = n if closed else n - 1
    for i in range(segs):
        j = (i + 1) % n
        a0 = i; a1 = j; b0 = n + i; b1 = n + j
        if not flip:
            tris.extend((a0, a1, b1)); tris.extend((a0, b1, b0))
        else:
            tris.extend((a0, b1, a1)); tris.extend((a0, b0, b1))
    return pts, tris


def _cap(contour3d, want_dir, h, holes3d=None):
    """
    Крышка на ПЛОСКОМ контуре, при необходимости С ДЫРКАМИ (буквы «О», «А», «Ы»;
    в CAD — выдавливание профиля с отверстиями). Триангуляция через ear_clip, затем
    разворот намотки так, чтобы нормали смотрели вдоль want_dir.
    НЕплоский контур → честная ошибка (техдолг: «мыльная плёнка», в Максе Cap Holes).
    Возвращает (points3d, tris): points3d — точки ear_clip (с мостиками), уже в 3D.
    """
    hh = _builder_h(h)
    plane = _fit_plane(contour3d, h=hh)
    if plane is None:
        raise UnsupportedError(
            'cannot make a cap: the contour is not planar (tech debt: "soap film")')
    flat = _project_to_plane(contour3d, plane)
    fholes = None
    if holes3d:
        fholes = [_project_to_plane(hl, plane) for hl in holes3d]
    poly2d, tris = ear_clip(flat, fholes, h=hh)
    if len(tris) < 3:
        return [], []
    pts3d = _unproject(poly2d, plane)
    # развернуть намотку, если нормаль первого треугольника против want_dir
    p0 = pts3d[tris[0]]; p1 = pts3d[tris[1]]; p2 = pts3d[tris[2]]
    ux, uy, uz = p1[0]-p0[0], p1[1]-p0[1], p1[2]-p0[2]
    vx, vy, vz = p2[0]-p0[0], p2[1]-p0[1], p2[2]-p0[2]
    nx = uy*vz - uz*vy; ny = uz*vx - ux*vz; nz = ux*vy - uy*vx
    if nx*want_dir[0] + ny*want_dir[1] + nz*want_dir[2] < 0.0:
        tris = [tris[i + j] for i in range(0, len(tris), 3) for j in (0, 2, 1)]
    return pts3d, tris


def _rmf_frames(path, closed, h):
    """
    Система отсчёта вдоль пути: касательная T и пара нормалей (N, B).
    Переносится ПАРАЛЛЕЛЬНО (поворот, переводящий T[i-1] в T[i]) — иначе сечение
    самопроизвольно закручивается там, где путь изгибается.
    У ЗАМКНУТОГО пути рамка не сходится сама с собой (голономия): невязку измеряем
    и равномерно разносим по пути, иначе на шве будет скачок.
    """
    hh = _builder_h(h)
    n = len(path)
    hh.stress()
    hh.stress_amount(n / 32.0)

    def unit(v):
        L = math.sqrt(v[0]*v[0] + v[1]*v[1] + v[2]*v[2])
        if L < 1e-12:
            return None
        return (v[0]/L, v[1]/L, v[2]/L)

    T = []
    for i in range(n):
        if closed:
            a = path[(i - 1) % n]; b = path[(i + 1) % n]
        else:
            a = path[max(i - 1, 0)]; b = path[min(i + 1, n - 1)]
        t = unit((b[0]-a[0], b[1]-a[1], b[2]-a[2]))
        if t is None:
            raise MalformedError("sweep: the path has coincident points")
        T.append(t)

    ref = (0.0, 0.0, 1.0) if abs(T[0][2]) < 0.9 else (1.0, 0.0, 0.0)
    n0 = unit((T[0][1]*ref[2] - T[0][2]*ref[1],
               T[0][2]*ref[0] - T[0][0]*ref[2],
               T[0][0]*ref[1] - T[0][1]*ref[0]))
    N = [n0]
    for i in range(1, n):
        a, b = T[i-1], T[i]
        ax = (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])
        s = math.sqrt(ax[0]**2 + ax[1]**2 + ax[2]**2)
        c = a[0]*b[0] + a[1]*b[1] + a[2]*b[2]
        if s < 1e-12:
            N.append(N[-1])                     # путь прямой — рамка не крутится
        else:
            axis = (ax[0]/s, ax[1]/s, ax[2]/s)
            ang = math.atan2(s, c)
            N.append(_rotate_about_axis(N[-1], (0.0, 0.0, 0.0), axis, ang))

    if closed:
        # невязка: переносим N[n-1] обратно на T[0] и смотрим угол против N[0]
        a, b = T[n-1], T[0]
        ax = (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])
        s = math.sqrt(ax[0]**2 + ax[1]**2 + ax[2]**2)
        c = a[0]*b[0] + a[1]*b[1] + a[2]*b[2]
        back = N[n-1] if s < 1e-12 else _rotate_about_axis(
            N[n-1], (0.0, 0.0, 0.0), (ax[0]/s, ax[1]/s, ax[2]/s), math.atan2(s, c))
        t0 = T[0]
        b0 = (t0[1]*N[0][2] - t0[2]*N[0][1], t0[2]*N[0][0] - t0[0]*N[0][2],
              t0[0]*N[0][1] - t0[1]*N[0][0])
        cc = back[0]*N[0][0] + back[1]*N[0][1] + back[2]*N[0][2]
        ss = back[0]*b0[0] + back[1]*b0[1] + back[2]*b0[2]
        theta = math.atan2(ss, cc)              # накопленный поворот на замыкании
        for i in range(n):
            N[i] = _rotate_about_axis(N[i], (0.0, 0.0, 0.0), T[i], -theta * i / n)

    B = []
    for i in range(n):
        t, nn = T[i], N[i]
        B.append((t[1]*nn[2] - t[2]*nn[1], t[2]*nn[0] - t[0]*nn[2],
                  t[0]*nn[1] - t[1]*nn[0]))
    return T, N, B


def sweep(path, section, path_closed=False, section_smooth=None, path_smooth=None,
               twist_deg=0.0, scale=1.0, cap=True, normal_mode="outward", mapping=True, h=None):
    """
    Протяжка сечения вдоль пути → PolyMesh (half-edge, КВАДЫ). Poly-версия sweep: чистая
    топология с рёбрами. Сечение (2D замкнутое) едет вдоль 3D-пути на RMF-фреймах.
    Кольца × сечение → полосы квадов. Замкнутый путь (TorusKnot) → шов без скачка, крышек
    нет. Незамкнутый + cap → n-gon крышки сечения на концах. Возвращает PolyMesh.
    mapping — развёртка `uv` ключом углов (АРХ §22.7а): u — длина дуги сечения, v — длина
    дуги пути; крышки — плоская проекция сечения.
    """
    _POLY_NORMAL_MODES = ("winding", "reverse", "outward", "inward")
    if normal_mode not in _POLY_NORMAL_MODES:
        raise MalformedError("sweep: normal_mode ∈ %s" % (list(_POLY_NORMAL_MODES),))
    hh = _builder_h(h)
    hh.stress()
    if isinstance(path, Spline):
        pp, pflags = path.flatten(hh)
        if path_smooth is None:
            path_smooth = pflags
        path_closed = path.closed
        path = pp
    npath = len(path); nsec = len(section)
    if npath < 2:
        raise MalformedError("sweep: path has < 2 points")
    if nsec < 3:
        raise MalformedError("sweep: section has < 3 points")
    if isinstance(scale, (int, float)):
        scales = [float(scale)] * npath
    else:
        scales = [float(s) for s in scale]
        if len(scales) != npath:
            raise MalformedError("sweep: %d scales but %d path points"
                                 % (len(scales), npath))
    hh.bits_cost(npath, 30); hh.bits_cost(nsec, 30)
    hh.stress_amount((npath * nsec) / 64.0)
    T, N, B = _rmf_frames(path, path_closed, hh)
    runs_s, nruns_s = _profile_runs(nsec, True, section_smooth)
    if path_smooth is None:
        path_smooth = [True] * npath
    runs_p, nruns_p = _profile_runs(npath, path_closed, path_smooth)
    tw = math.radians(float(twist_deg))
    hh.bits_cost(npath * nsec, 30)
    hh.charge(npath * nsec * 64)

    positions = _array.array("f")
    for i in range(npath):
        u = i / float(npath if path_closed else max(npath - 1, 1))
        a = tw * u
        ca, sa = math.cos(a), math.sin(a)
        p = path[i]; nn = N[i]; bb = B[i]; s = scales[i]
        for (sx, sy) in section:
            rx = sx * ca - sy * sa
            ry = sx * sa + sy * ca
            positions.append(float(p[0] + (rx*nn[0] + ry*bb[0]) * s))
            positions.append(float(p[1] + (rx*nn[1] + ry*bb[1]) * s))
            positions.append(float(p[2] + (rx*nn[2] + ry*bb[2]) * s))
    total_v = len(positions) // 3

    fl = _Faces()
    if mapping:
        cs = _arclen([tuple(q) for q in section], True); ps = _arclen([tuple(q) for q in path], path_closed)
        su = [c / (cs[-1] or 1.0) for c in cs]; pv = [c / (ps[-1] or 1.0) for c in ps]
        sec_uv = _planar_uv([tuple(q) for q in section])
    last = npath if path_closed else npath - 1
    for i in range(last):
        j = (i + 1) % npath
        pr = runs_p[i] if nruns_p else 0
        for k in range(nsec):
            k2 = (k + 1) % nsec
            a = i*nsec + k;  b = i*nsec + k2
            c = j*nsec + k2; d = j*nsec + k
            sr = runs_s[k] if nruns_s else 0
            bit = _bit(pr * max(nruns_s, 1) + sr) if (nruns_s or nruns_p) else 0
            uv = None
            if mapping:                                # k+1, i+1 без переноса: швы
                uv = [(su[k], pv[i]), (su[k + 1], pv[i]), (su[k + 1], pv[i + 1]), (su[k], pv[i + 1])]
            fl.add([a, b, c, d], bit, uv, ("side", i, k))

    # крышки сечения на концах (незамкнутый путь): сечение как n-gon грань.
    if cap and not path_closed:
        cap_bit = _bit(max(nruns_s, 1) * max(nruns_p, 1))
        first_ring = [i for i in range(nsec)]                 # первое кольцо
        last_ring = [(npath-1)*nsec + i for i in range(nsec)] # последнее кольцо
        fl.add(list(reversed(first_ring)), cap_bit,           # старт: нормаль наружу (-T)
               list(reversed(sec_uv)) if mapping else None, ("start",))
        fl.add(last_ring, cap_bit, sec_uv if mapping else None, ("end",))   # конец: наружу (+T)

    pm = fl.build(hh, positions, total_v)
    return _apply_normal_mode_poly(pm, normal_mode, hh)


def _profile_runs(n, closed, smooth_flags):
    """
    Разбить сегменты контура на ГЛАДКИЕ ПРОБЕГИ между изломами (SMOOTHING_micro3d.md §3).
    Каждый пробег → своя группа сглаживания. Никаких эвристик по углу: информация приходит
    из типов вершин (в будущем — из сплайна; пока булев флаг «гладко/излом»).
      smooth_flags[i] = True  — вершина i гладкая (пробег продолжается);
                        False — излом (пробег рвётся).
      None → все изломы (гранёно), согласуется с «нет групп = гранёно».
    Возвращает (run_of_seg, nruns): номер пробега для каждого сегмента контура.
    """
    segs = n if closed else n - 1
    if segs <= 0:
        return [], 0
    flags = smooth_flags if smooth_flags is not None else [False] * n
    if len(flags) != n:
        raise MalformedError("%d smoothness flags but %d points" % (len(flags), n))
    run = [0] * segs
    cur = 0
    for k in range(1, segs):
        if not flags[k]:                    # вершина k — стык сегментов k-1 и k
            cur += 1
        run[k] = cur
    nruns = cur + 1
    if closed and nruns > 1 and flags[0]:
        # замыкающая вершина 0 гладкая → последний пробег сливается с первым
        last = run[segs - 1]
        if last != 0:
            for k in range(segs):
                if run[k] == last:
                    run[k] = 0
            uniq = sorted(set(run))
            remap = {v: i for i, v in enumerate(uniq)}
            run = [remap[v] for v in run]
            nruns = len(uniq)
    return run, nruns


def _bit(run_index):
    """Номер пробега → бит группы сглаживания. 32 бита (как в Максе), дальше циклим."""
    return 1 << (run_index % 32)


class _Faces:
    """Грани строителя вместе с группами, развёрткой их углов (АРХ §22.7а) и СТРУКТУРНЫМ КЛЮЧОМ
    (АРХ §23.2: кольцо и сегмент, сторона и клетка, …): списки идут параллельно, разворот грани
    разворачивает и её углы — рассинхрон невозможен по устройству. `uv=None` у грани — строитель
    без развёртки (тогда её нет ни у одной грани). Ключ → `debug_id` = `stable_id(repr(ключ))`:
    перестроение с другими параметрами сохраняет id граней с тем же ключом."""
    __slots__ = ("faces", "smoothing", "uv", "keys")

    def __init__(self):
        self.faces = []; self.smoothing = []; self.uv = []; self.keys = []

    def add(self, face, bit, uv=None, key=None):
        if uv is not None and len(uv) != len(face):
            raise MalformedError("face unwrap: one value per corner")
        self.faces.append(list(face)); self.smoothing.append(bit); self.uv.append(uv)
        self.keys.append(key)

    def reverse_all(self):
        self.faces = [list(reversed(f)) for f in self.faces]
        self.uv = [list(reversed(u)) if u is not None else None for u in self.uv]

    def corners(self):
        """Колонки углов для `PolyMesh.from_faces` (None — развёртки нет)."""
        if not self.uv or any(u is None for u in self.uv):
            return None
        return {"uv": (2, _array.array("f", [c for u in self.uv for q in u for c in q]))}

    def table(self):
        """Таблица граней: `debug_id` из структурных ключей (грань без ключа — по номеру)."""
        return face_key_table(self.keys)

    def build(self, h, positions, vertex_count):
        return PolyMesh.from_faces(h, positions, vertex_count, self.faces,
                                   smoothing=self.smoothing, corners=self.corners(),
                                   face_table=self.table())


def face_key_table(keys):
    """Структурные ключи граней строителя → таблица с колонкой `debug_id` (АРХ §23.2)."""
    t = PropertyTable(len(keys))
    t.add("debug_id", _array.array("q", (stable_id(repr(k) if k is not None else "#%d" % i)
                                         for i, k in enumerate(keys))))
    return t


def _arclen(points, closed):
    """Накопленная длина ломаной по вершинам: [0, l1, l1+l2, …] (у замкнутой — с замыкающим
    отрезком: длина n + 1, последний — полный периметр, шов развёртки)."""
    cum = [0.0]
    n = len(points)
    for i in range(n if closed else n - 1):
        a = points[i]; b = points[(i + 1) % n]
        cum.append(cum[-1] + math.sqrt(sum((b[k] - a[k]) ** 2 for k in range(len(a)))))
    return cum


def _planar_uv(pts2d, span=None, origin=None):
    """Плоская развёртка точек 2D: сдвиг к минимуму, ОДИН масштаб на обе оси (без искажения
    пропорций) — наибольшая сторона габарита → 1."""
    if origin is None:
        origin = (min(p[0] for p in pts2d), min(p[1] for p in pts2d))
    if span is None:
        span = max(max(p[0] for p in pts2d) - origin[0], max(p[1] for p in pts2d) - origin[1]) or 1.0
    return [((p[0] - origin[0]) / span, (p[1] - origin[1]) / span) for p in pts2d]


def planar_face_uv(points3d):
    """Развёртка плоской грани в [0,1]² (АРХ §22.7а): базис грани — первое ребро и нормаль
    Ньюэлла (снаружи не зеркалит), масштаб — наибольшая сторона габарита грани."""
    n = len(points3d)
    nx = ny = nz = 0.0
    for i in range(n):
        a = points3d[i]; b = points3d[(i + 1) % n]
        nx += (a[1] - b[1]) * (a[2] + b[2]); ny += (a[2] - b[2]) * (a[0] + b[0])
        nz += (a[0] - b[0]) * (a[1] + b[1])
    L = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
    nrm = (nx / L, ny / L, nz / L)
    e1 = [points3d[1][k] - points3d[0][k] for k in range(3)]
    l1 = math.sqrt(sum(c * c for c in e1)) or 1.0
    e1 = [c / l1 for c in e1]
    e2 = (nrm[1] * e1[2] - nrm[2] * e1[1], nrm[2] * e1[0] - nrm[0] * e1[2],
          nrm[0] * e1[1] - nrm[1] * e1[0])
    p0 = points3d[0]
    flat = [(sum((p[k] - p0[k]) * e1[k] for k in range(3)), sum((p[k] - p0[k]) * e2[k] for k in range(3)))
            for p in points3d]
    return _planar_uv(flat)


def extrude(contour, height=1.0, segments=1, direction=(0.0, 0.0, 0.0),
                 top_scale=1.0, cap_bottom=True, cap_top=True, holes=None,
                 contour_smooth=None, holes_smooth=None, normal_mode="outward", mapping=True,
                 h=None):
    """
    Выдавить контур В 3D-ПРОСТРАНСТВЕ → PolyMesh (half-edge). Основной extrude: строит
    ЧИСТУЮ poly-топологию с РЁБРАМИ (для bevel), в отличие от треугольного Mesh.

    ИНВАРИАНТЕН к ориентации: контур — 3D-точки (x,y,z), лежат ГДЕ УГОДНО (любая плоскость,
    хоть наклонная). Тянутся КАК ЕСТЬ вдоль direction. Ничего не «кладётся в XY».

    contour   — 3D-точки внешнего контура [(x,y,z), ...];
    height    — длина выдавливания вдоль direction;
    segments  — число слоёв квадов по высоте (>=1). Рёбра КАЖДОГО слоя выделяемы;
    direction — вектор выдавливания. (0,0,0) → АВТО: перпендикуляр к средней плоскости
                контура (нормаль Ньюэлла). Иначе — явный вектор (произвольный → скос);
    top_scale — масштаб верхнего слоя к ЦЕНТРУ контура (3D). Промежуточные интерполируются;
    cap_bottom/cap_top — крышки (False → открытая труба, легально незамкнута);
    holes     — 3D-контуры дыр (буквы O/A/B/D). Крышка триангулируется ear_clip'ом через
                проекцию на плоскость контура;
    normal_mode — ориентация нормалей ("outward" по умолч):
                "winding" — по намотке контура (как задан);
                "reverse" — против намотки (инверсия winding);
                "outward" — авто: нормали всегда НАРУЖУ тела;
                "inward"  — авто: нормали всегда ВНУТРЬ.
    mapping   — развёртка `uv` ключом углов (АРХ §22.7а): стенки — u по длине дуги кольца,
                v по слоям; крышки — плоская проекция контура (масштаб — габарит контура).

    Боковые стенки — КВАДЫ (ребро контура × слой). Возвращает PolyMesh.
    """
    _POLY_NORMAL_MODES = ("winding", "reverse", "outward", "inward")
    if normal_mode not in _POLY_NORMAL_MODES:
        raise MalformedError("extrude: normal_mode ∈ %s" % (list(_POLY_NORMAL_MODES),))
    hh = _builder_h(h)
    hh.stress()
    # СПЛАЙН / ФИГУРА вместо голых точек: контур, флаги гладкости и дыры приезжают из них
    # (TD-4). Явно заданные аргументы имеют приоритет над данными сплайна.
    if isinstance(contour, (Spline, Shape)):
        contour, sflags, sholes, shflags = _as_contour(contour, hh)
        if contour_smooth is None:
            contour_smooth = sflags
        if sholes and not holes:
            holes = sholes
            if holes_smooth is None:
                holes_smooth = shflags
    n = len(contour)
    if n < 3:
        raise MalformedError("extrude: contour has < 3 points")
    if height <= 1e-9:
        raise MalformedError("extrude: height > 0")
    if not isinstance(segments, int) or segments < 1:
        raise MalformedError("extrude: segments >= 1 (integer)")
    holes = list(holes) if holes else []

    # кольца: внешний контур + дыры. nring — вершин в ОДНОМ слое.
    rings = [[tuple(p) for p in contour]] + [[tuple(p) for p in hl] for hl in holes]
    ring_sizes = [len(r) for r in rings]
    nring = sum(ring_sizes)
    nlayers = segments + 1
    total_v = nring * nlayers
    hh.bits_cost(nring, 20); hh.bits_cost(segments, 16)
    hh.stress_amount(total_v / 8.0)
    hh.charge(total_v * 48)

    # плоскость контура (для АВТО-direction и проекции крышек). Ньюэлл — устойчив к
    # невыпуклым и любой ориентации.
    plane = _fit_plane(list(contour), h=hh)
    if plane is None:
        # контур неплоский или вырожден — авто-direction невозможен; требуем явный.
        auto_ok = False
        cnormal = None
    else:
        auto_ok = True
        cnormal = plane[3]                            # нормаль Ньюэлла

    # НОРМАЛИЗАЦИЯ ОРИЕНТАЦИИ ДЫР: дыра должна быть намотана ПРОТИВОПОЛОЖНО внешнему
    # контуру (в проекции на плоскость). Источники (Shape/сплайны) могут дать дыру в ту же
    # сторону — тогда стенки/крышки не сойдутся. Разворачиваем по знаку signed area.
    if holes and plane is not None:
        def _signed_area_2d(ring3d):
            pr = _project_to_plane(list(ring3d), plane)
            A = 0.0
            for i in range(len(pr)):
                x0, y0 = pr[i]; x1, y1 = pr[(i + 1) % len(pr)]
                A += x0 * y1 - x1 * y0
            return A
        outer_sign = _signed_area_2d(rings[0])
        for ri in range(1, len(rings)):
            if _signed_area_2d(rings[ri]) * outer_sign > 0:   # та же сторона → развернуть
                rings[ri] = rings[ri][::-1]
        # holes тоже развернуть синхронно (используются в ear_clip крышки)
        holes = [list(rings[ri]) for ri in range(1, len(rings))]

    # направление выдавливания (единичное)
    dl = math.sqrt(direction[0]**2 + direction[1]**2 + direction[2]**2)
    if dl < 1e-12:
        # АВТО: перпендикуляр к плоскости контура
        if not auto_ok:
            raise MalformedError("extrude: direction=(0,0,0) needs a PLANAR contour (the normal is undefined) — set direction "
                                 "explicitly")
        dx, dy, dz = cnormal[0], cnormal[1], cnormal[2]
    else:
        dx, dy, dz = direction[0]/dl, direction[1]/dl, direction[2]/dl

    # центр контура в 3D (для top_scale)
    cxx = sum(p[0] for p in contour) / n
    cyy = sum(p[1] for p in contour) / n
    czz = sum(p[2] for p in contour) / n

    ring_base = []
    acc = 0
    for sz in ring_sizes:
        ring_base.append(acc); acc += sz

    def layer_base(k):
        return k * nring

    # ── вершины: nlayers слоёв. Слой k: t=k/segments. scale=lerp(1,top_scale,t).
    # точка = center + (p - center)*scale  (масштаб в 3D к центру контура), + t*height*dir.
    positions = _array.array("f")
    for k in range(nlayers):
        t = k / float(segments)
        scale = 1.0 + (top_scale - 1.0) * t
        offx = dx * height * t; offy = dy * height * t; offz = dz * height * t
        for r in rings:
            for (x, y, z) in r:
                sx = cxx + (x - cxx) * scale
                sy = cyy + (y - cyy) * scale
                sz = czz + (z - czz) * scale
                positions.append(float(sx + offx))
                positions.append(float(sy + offy))
                positions.append(float(sz + offz))

    fl = _Faces()
    # развёртка (§22.7а): длина дуги каждого кольца; крышки — проекция на плоскость контура
    ring_u = [_arclen(r, True) for r in rings] if mapping else None
    cap_uv = None
    if mapping and plane is not None:
        flat = [_project_to_plane(list(r), plane) for r in rings]
        org = (min(p[0] for p in flat[0]), min(p[1] for p in flat[0]))
        spn = max(max(p[0] for p in flat[0]) - org[0], max(p[1] for p in flat[0]) - org[1]) or 1.0
        cap_uv = [q for fr in flat for q in _planar_uv(fr, spn, org)]     # по индексу в слое

    # ── группы сглаживания стенок из флагов гладкости (SMOOTHING §3, как старый extrude).
    # Каждое кольцо разбивается на ПРОБЕГИ по своим флагам; сегмент i получает бит своего
    # пробега. Биты колец НЕ пересекаются (сдвиг bit_offset). None → всё гранёно.
    ring_flags = [contour_smooth] + list(holes_smooth) if holes_smooth else \
                 [contour_smooth] + [None] * len(holes)
    if holes_smooth is not None and len(holes_smooth) != len(holes):
        raise MalformedError("extrude: %d hole flags but %d holes"
                             % (len(holes_smooth), len(holes)))
    ring_run = []                                # (run_of_seg, bit_offset) на кольцо
    bit_off = 0
    for ri in range(len(rings)):
        flags = ring_flags[ri] if ri < len(ring_flags) else None
        runs, nruns = _profile_runs(ring_sizes[ri], True, flags)
        ring_run.append((runs, bit_off))
        bit_off += max(nruns, 1)
    cap_group = _bit(bit_off)                    # крышки — своя группа выше всех пробегов

    # ── боковые стенки: квад [bi,bj,tj,ti], группа = бит пробега сегмента (одна вдоль высоты).
    for k in range(segments):
        lb = layer_base(k); lt = layer_base(k + 1)
        for ri in range(len(rings)):
            base = ring_base[ri]; sz = ring_sizes[ri]
            runs, boff = ring_run[ri]
            for i in range(sz):
                j = (i + 1) % sz
                bi = lb + base + i; bj = lb + base + j
                ti = lt + base + i; tj = lt + base + j
                uv = None
                if mapping:
                    cu = ring_u[ri]; per = cu[-1] or 1.0
                    u0 = cu[i] / per; u1 = cu[i + 1] / per         # i+1 без переноса: шов
                    v0 = k / float(segments); v1 = (k + 1) / float(segments)
                    uv = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
                fl.add([bi, bj, tj, ti], _bit(boff + runs[i]), uv, ("side", ri, i, k))

    # ── крышки на крайних слоях (0 и segments) — своя группа cap_group.
    # Намотка согласована со стенками (проверено замкнутостью). Стенка мотается [bi,bj,tj,ti]:
    # на нижнем ребре обход bi→bj, на верхнем tj→ti. Крышка НИЗА должна иметь bj→bi
    # (встречно) → контур в обратном порядке; крышка ВЕРХА ti→tj → контур в прямом.
    bot0 = layer_base(0)
    topL = layer_base(segments)
    def cap_face_uv(face, layer):
        if not mapping:
            return None
        if cap_uv is not None:
            return [cap_uv[v - layer] for v in face]
        return planar_face_uv([tuple(positions[3 * v:3 * v + 3]) for v in face])

    if not holes:
        if cap_bottom:
            f = [bot0 + i for i in range(n - 1, -1, -1)]             # встречно низу стенок
            fl.add(f, cap_group, cap_face_uv(f, bot0), ("bottom",))
        if cap_top:
            f = [topL + i for i in range(n)]                         # встречно верху стенок
            fl.add(f, cap_group, cap_face_uv(f, topL), ("top",))
    else:
        # крышка с дырами: проецируем 3D-контур и дыры на плоскость контура → ear_clip в 2D
        # → отображаем обратно на индексы вершин слоя по 3D-ПОЗИЦИИ.
        if plane is None:
            raise MalformedError("extrude: holes need a planar contour (cap projection)")
        def pos_key3(x, y, z):
            return (round(float(x), 6), round(float(y), 6), round(float(z), 6))
        base_map = {}
        for ri in range(len(rings)):
            base = ring_base[ri]
            for i, (x, y, z) in enumerate(rings[ri]):
                base_map.setdefault(pos_key3(x, y, z), base + i)
        # 2D-проекции контура и дыр (для ear_clip). Сохраняем соответствие 2D→3D-индекс.
        contour2d = _project_to_plane(list(contour), plane)
        holes2d = [_project_to_plane(list(hl), plane) for hl in holes]
        # карта 2D-точки (округл.) → 3D-индекс (проекция инъективна для плоского контура)
        map2d = {}
        for ri in range(len(rings)):
            base = ring_base[ri]
            proj = contour2d if ri == 0 else holes2d[ri - 1]
            for i, (u, v) in enumerate(proj):
                map2d.setdefault((round(u, 6), round(v, 6)), base + i)
        hh.stress()
        ec_pts, ec_tris = ear_clip(contour2d, holes2d, h=hh)
        for tt in range(len(ec_tris) // 3):
            a = ec_pts[ec_tris[tt*3]]; b = ec_pts[ec_tris[tt*3+1]]; c = ec_pts[ec_tris[tt*3+2]]
            ia = map2d[(round(a[0], 6), round(a[1], 6))]
            ib = map2d[(round(b[0], 6), round(b[1], 6))]
            ic = map2d[(round(c[0], 6), round(c[1], 6))]
            # ec_tris CCW в плоскости (u,v). Верх по direction, низ — развёрнут.
            if cap_bottom:
                f = [bot0 + ia, bot0 + ic, bot0 + ib]
                fl.add(f, cap_group, cap_face_uv(f, bot0), ("bottom", tt))
            if cap_top:
                f = [topL + ia, topL + ib, topL + ic]
                fl.add(f, cap_group, cap_face_uv(f, topL), ("top", tt))

    # ── ориентация нормалей (normal_mode). До этой точки faces намотаны по winding
    # (порядок контура). reverse/outward/inward разворачивают КАЖДУЮ грань при нужде.
    if normal_mode == "winding":
        flip = False
    elif normal_mode == "reverse":
        flip = True
    else:
        # outward/inward: знаковый объём через веер faces (тетраэдры от начала координат).
        sv = 0.0
        for f in fl.faces:
            for tj in range(1, len(f) - 1):
                p0 = f[0]; p1 = f[tj]; p2 = f[tj + 1]
                ax = positions[p0*3]; ay = positions[p0*3+1]; az = positions[p0*3+2]
                bx = positions[p1*3]; by = positions[p1*3+1]; bz = positions[p1*3+2]
                cx = positions[p2*3]; cy = positions[p2*3+1]; cz = positions[p2*3+2]
                sv += (ax*(by*cz - bz*cy) - ay*(bx*cz - bz*cx) + az*(bx*cy - by*cx))
        outward_now = sv > 0
        if abs(sv) < 1e-9:
            # вырожденный объём (открытая труба, симметрия) — по нормали контура vs dir
            outward_now = (cnormal is not None and
                           (cnormal[0]*dx + cnormal[1]*dy + cnormal[2]*dz) > 0)
        flip = (not outward_now) if normal_mode == "outward" else outward_now

    if flip:
        fl.reverse_all()

    return fl.build(hh, positions, total_v)


def _merge_polymeshes(h, pms):
    """
    Объединить несколько PolyMesh в ОДИН (буквы текста, независимые компоненты — НЕ
    сшиваются, просто конкатенация вершин/граней со сдвигом индексов). Сохраняет
    группы сглаживания и материалы граней. Возвращает PolyMesh.
    """
    hh = _builder_h(h)
    hh.stress()
    positions = _array.array("f")
    faces = []
    smoothing = []
    materials = []
    ctabs = []                                         # углы частей в порядке их граней (§22.7а)
    ftabs = []                                         # грани частей: id частей с номера 1 солятся
    voff = 0
    for part, pm in enumerate(pms):
        p = pm.positions
        nv = pm.vertex_count
        for i in range(nv * 3):
            positions.append(p[i])
        rows = []
        for f in range(pm.face_count):
            hs = pm.face_halfedges(f)
            faces.append([voff + pm.he_vertex[e] for e in hs])
            rows.extend(hs)
            smoothing.append(pm.f_smoothing[f])
            materials.append(pm.f_material[f])
        ctabs.append(pm.corners.subset(rows))
        ft = ensure_face_ids(pm).faces.copy()
        if part:
            ids = ft.column("debug_id")[1]
            ft.add("debug_id", _array.array("q", (salted_face_id(part, v) for v in ids)))
        ftabs.append(ft)
        voff += nv
    if not faces:
        raise MalformedError("_merge_polymeshes: no faces")
    hh.stress_amount(len(faces) / 16.0)
    corners = concat_tables(ctabs)
    return PolyMesh.from_faces(hh, positions, voff, faces,
                               smoothing=smoothing, material_id=materials,
                               corners=corners if corners.keys() else None,
                               face_table=concat_tables(ftabs))


def _apply_normal_mode_poly(pm, normal_mode, h):
    """
    Привести ориентацию нормалей готового PolyMesh к normal_mode (winding/reverse/outward/
    inward). winding — как есть; reverse — развернуть все грани; outward/inward — по знаку
    объёма (замкнутый) развернуть при нужде. Общий для extrude/revolve.
    """
    if normal_mode == "winding":
        return pm
    if normal_mode == "reverse":
        flip = True
    else:
        g = pm.provide(["triangles", "positions"])
        p = g["positions"]; ix = g["triangles"]
        sv = 0.0
        for t in range(len(ix) // 3):
            i0 = ix[t*3]; i1 = ix[t*3+1]; i2 = ix[t*3+2]
            ax = p[i0*3]; ay = p[i0*3+1]; az = p[i0*3+2]
            bx = p[i1*3]; by = p[i1*3+1]; bz = p[i1*3+2]
            cx = p[i2*3]; cy = p[i2*3+1]; cz = p[i2*3+2]
            sv += (ax*(by*cz - bz*cy) - ay*(bx*cz - bz*cx) + az*(bx*cy - by*cx))
        outward_now = sv > 0
        flip = (not outward_now) if normal_mode == "outward" else outward_now
    if not flip:
        return pm
    # развернуть все грани: пересобрать from_faces с реверсом (углы — тем же реверсом, §22.7а)
    rev = [list(reversed(pm.face_halfedges(f))) for f in range(pm.face_count)]
    faces = [[pm.he_vertex[e] for e in hs] for hs in rev]
    sm = list(pm.f_smoothing)
    mat = list(pm.f_material)
    corners = pm.corners.subset(e for hs in rev for e in hs) if pm.corners.keys() else None
    return PolyMesh.from_faces(h, _array.array("f", pm.positions), pm.vertex_count,
                               faces, smoothing=sm, material_id=mat, corners=corners,
                               face_table=pm.faces)


def revolve(profile, axis_point=(0.0, 0.0, 0.0), axis_dir=(0.0, 1.0, 0.0),
                 segments=16, sector_deg=360.0, profile_closed=False, profile_smooth=None,
                 cap=True, normal_mode="outward", mapping=True, h=None):
    """
    Фигура вращения → PolyMesh (half-edge, КВАДЫ). Poly-версия revolve: строит чистую
    топологию с рёбрами (для bevel/деформаторов), а не треугольный Mesh.

    Профиль (2D/3D-точки) вращается вокруг оси. Кольца профиля × сегменты вращения →
    полосы КВАДОВ. Точка профиля НА ОСИ схлопывается в ОДНУ вершину (полюс) — там квад
    вырождается в ТРЕУГОЛЬНИК-грань. Полный оборот (360°) замыкается без шва.
    profile_smooth — гладко/излом по вершинам профиля → группы сглаживания.
    normal_mode — как в extrude ("outward" по умолч): winding/reverse/outward/inward.
    Секторные крышки (sector<360) — PF-6.6 (пока полный оборот).
    mapping — развёртка `uv` ключом углов (АРХ §22.7а, «Generate Mapping Coords»): u — угол /
    сектор, v — длина дуги профиля вдоль оси «вверх»; плоские пробеги профиля, перпендикулярные
    оси (крышки), — плоская проекция в круг [0,1]²; крышки сектора — плоская проекция среза.
    Возвращает PolyMesh.
    """
    _POLY_NORMAL_MODES = ("winding", "reverse", "outward", "inward")
    if normal_mode not in _POLY_NORMAL_MODES:
        raise MalformedError("revolve: normal_mode ∈ %s" % (list(_POLY_NORMAL_MODES),))
    hh = _builder_h(h)
    hh.stress()
    if isinstance(profile, Spline):
        pts, sflags = profile.flatten(hh)
        if profile_smooth is None:
            profile_smooth = sflags
        profile_closed = profile.closed
        profile = pts
    n = len(profile)
    if n < 2:
        raise MalformedError("revolve: profile has < 2 points")
    if not isinstance(segments, int) or segments < 3:
        raise MalformedError("revolve: segments >= 3 (integer)")
    hh.bits_cost(n, 30); hh.bits_cost(segments, 30)
    hh.stress_amount((n * segments) / 64.0)

    ax, ay, az = axis_dir
    L = math.sqrt(ax*ax + ay*ay + az*az)
    if L < 1e-12:
        raise MalformedError("revolve: zero axis")
    ad = (ax/L, ay/L, az/L)
    sector_deg = float(sector_deg)
    full = abs(sector_deg - 360.0) < 1e-9
    total = math.radians(sector_deg)
    step = total / segments
    rings = segments if full else segments + 1         # сектор: кольца НЕ замыкаются

    def on_axis(p):
        dxp = p[0]-axis_point[0]; dyp = p[1]-axis_point[1]; dzp = p[2]-axis_point[2]
        t = dxp*ad[0] + dyp*ad[1] + dzp*ad[2]
        ex = dxp - ad[0]*t; ey = dyp - ad[1]*t; ez = dzp - ad[2]*t
        return (ex*ex + ey*ey + ez*ez) < 1e-18

    axis_pt = [on_axis(p) for p in profile]
    runs, nruns = _profile_runs(n, profile_closed, profile_smooth)
    hh.bits_cost(n * rings, 30)
    hh.charge(n * rings * 64)
    cap_bit = _bit(nruns) if nruns else 0              # крышки среза — своя группа

    # ── ЕДИНАЯ СЕТКА вершин: полюсные точки профиля → ОДНА вершина на все кольца ──
    positions = _array.array("f")
    vidx = [[0] * n for _ in range(rings)]
    for r in range(rings):
        rot = profile if r == 0 else [_rotate_about_axis(p, axis_point, ad, step * r)
                                      for p in profile]
        for i in range(n):
            if axis_pt[i] and r > 0 and full:
                vidx[r][i] = vidx[0][i]               # полюс: общая вершина (только full)
            elif axis_pt[i] and r > 0 and not full:
                # сектор: полюс всё равно общая вершина ВДОЛЬ оси (точки на оси совпадают
                # при любом угле поворота — ось неподвижна)
                vidx[r][i] = vidx[0][i]
            else:
                vidx[r][i] = len(positions) // 3
                positions.append(float(rot[i][0])); positions.append(float(rot[i][1]))
                positions.append(float(rot[i][2]))
    total_v = len(positions) // 3

    segs = n if profile_closed else n - 1
    uvm = _RevolveUV(profile, profile_closed, axis_pt, runs, axis_point, ad, segments,
                     total) if mapping else None
    fl = _Faces()
    ring_pairs = segments                              # число полос квадов
    for r in range(ring_pairs):
        r2 = (r + 1) % rings if full else (r + 1)
        for seg in range(segs):
            i = seg; j = (seg + 1) % n
            a = vidx[r][i]; b = vidx[r][j]; c = vidx[r2][j]; d = vidx[r2][i]
            bit = _bit(runs[seg]) if nruns else 0
            quad = [a, b, c, d]
            quv = uvm.quad(seg, r, positions, quad) if uvm else [None] * 4
            uniq = []; uuv = []
            for v, q in zip(quad, quv):
                if not uniq or uniq[-1] != v:
                    uniq.append(v); uuv.append(q)
                elif q is not None:                    # полюс: угол — середина клина
                    uuv[-1] = ((uuv[-1][0] + q[0]) * 0.5, (uuv[-1][1] + q[1]) * 0.5)
            if len(uniq) >= 2 and uniq[0] == uniq[-1]:
                uniq.pop()
                q = uuv.pop()
                if q is not None:
                    uuv[0] = ((uuv[0][0] + q[0]) * 0.5, (uuv[0][1] + q[1]) * 0.5)
            if len(uniq) < 3:
                continue
            fl.add(uniq, bit, uuv if uvm else None, ("band", r, seg))

    # ── крышки СРЕЗА (сектор < 360): профиль как n-gon грань в начале и конце сектора.
    # Незамкнутый профиль → грань = сам контур профиля (он ограничивает срез вместе с осью).
    if not full and cap:
        # первое кольцо (r=0) и последнее (r=rings-1) — грани профиля.
        first_ring = [vidx[0][i] for i in range(n)]
        last_ring = [vidx[rings-1][i] for i in range(n)]
        # дедуп полюсных совпадений в кольце
        def dedup_ring(rg):
            out = []
            for v in rg:
                if not out or out[-1] != v:
                    out.append(v)
            if len(out) >= 2 and out[0] == out[-1]:
                out.pop()
            return out
        fr = dedup_ring(first_ring)
        lr = dedup_ring(last_ring)
        if len(fr) >= 3:
            f0 = list(reversed(fr))                    # начало сектора: нормаль наружу
            fl.add(f0, cap_bit, uvm.slice_cap(positions, f0) if uvm else None, ("slice_start",))
        if len(lr) >= 3:
            fl.add(lr, cap_bit, uvm.slice_cap(positions, lr) if uvm else None,
                   ("slice_end",))                     # конец сектора

    pm = fl.build(hh, positions, total_v)
    return _apply_normal_mode_poly(pm, normal_mode, hh)


class _RevolveUV:
    """Развёртка тела вращения (АРХ §22.7а): u = кольцо / сегменты (шов — начало сектора), v —
    длина дуги профиля по непланарным пробегам, нормированная, «вверх» вдоль оси; пробег профиля,
    целиком перпендикулярный оси (крышка), — плоская проекция в круг [0,1]² радиусом профиля."""

    def __init__(self, profile, closed, axis_pt, runs, axis_point, ad, segments, total):
        self.o = axis_point; self.ad = ad; self.segments = segments
        n = len(profile)
        segs = n if closed else n - 1
        self.prof = [tuple(float(c) for c in p) for p in profile]
        # плоские пробеги: все сегменты пробега ⟂ оси
        perp = []
        for seg in range(segs):
            a = self.prof[seg]; b = self.prof[(seg + 1) % n]
            d = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
            L = math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2])
            perp.append(L > 0.0 and abs(d[0] * ad[0] + d[1] * ad[1] + d[2] * ad[2]) <= 1e-9 * L)
        flat_run = {}
        for seg in range(segs):
            flat_run[runs[seg]] = flat_run.get(runs[seg], True) and perp[seg]
        self.flat = [flat_run[runs[seg]] for seg in range(segs)]
        # длина дуги по непланарным сегментам (сегмент целиком на оси — без граней, не в счёт)
        cum = [0.0]
        for seg in range(segs):
            a = self.prof[seg]; b = self.prof[(seg + 1) % n]
            on = axis_pt[seg] and axis_pt[(seg + 1) % n]
            L = 0.0 if (self.flat[seg] or on) else math.dist(a, b)
            cum.append(cum[-1] + L)
        tot = cum[-1] or 1.0
        rise = sum((self.prof[-1][k] - self.prof[0][k]) * ad[k] for k in range(3))
        self.v = [(1.0 - c / tot) if rise < 0.0 else c / tot for c in cum]
        # плоская проекция: базис ⟂ оси от первой точки профиля вне оси; масштаб — радиус профиля
        self.rmax = max(self._radial(p)[1] for p in self.prof) or 1.0
        e1 = None
        for p in self.prof:
            w, r = self._radial(p)
            if r > 0.0:
                e1 = (w[0] / r, w[1] / r, w[2] / r)
                break
        if e1 is None:
            e1 = (1.0, 0.0, 0.0)
        self.e1 = e1
        self.e2 = (ad[1] * e1[2] - ad[2] * e1[1], ad[2] * e1[0] - ad[0] * e1[2],
                   ad[0] * e1[1] - ad[1] * e1[0])
        ts = [sum((p[k] - axis_point[k]) * ad[k] for k in range(3)) for p in self.prof]
        self.tmin = min(ts); self.tspan = (max(ts) - self.tmin) or 1.0

    def _radial(self, p):
        w = [p[k] - self.o[k] for k in range(3)]
        t = sum(w[k] * self.ad[k] for k in range(3))
        w = (w[0] - self.ad[0] * t, w[1] - self.ad[1] * t, w[2] - self.ad[2] * t)
        return w, math.sqrt(w[0] * w[0] + w[1] * w[1] + w[2] * w[2])

    def _planar(self, positions, v):
        p = (positions[3 * v], positions[3 * v + 1], positions[3 * v + 2])
        w, _r = self._radial(p)
        k = 0.5 / self.rmax
        return (0.5 + (w[0] * self.e1[0] + w[1] * self.e1[1] + w[2] * self.e1[2]) * k,
                0.5 + (w[0] * self.e2[0] + w[1] * self.e2[1] + w[2] * self.e2[2]) * k)

    def quad(self, seg, r, positions, quad):
        """uv углов квада [a(r,i), b(r,j), c(r+1,j), d(r+1,i)] пробега seg."""
        if self.flat[seg]:
            return [self._planar(positions, v) for v in quad]
        u0 = r / float(self.segments); u1 = (r + 1) / float(self.segments)
        v0 = self.v[seg]; v1 = self.v[seg + 1]
        return [(u0, v0), (u0, v1), (u1, v1), (u1, v0)]

    def slice_cap(self, positions, face):
        """Крышка сектора: плоская проекция среза — (радиус / радиус профиля, высота по оси)."""
        out = []
        for v in face:
            p = (positions[3 * v], positions[3 * v + 1], positions[3 * v + 2])
            _w, r = self._radial(p)
            t = sum((p[k] - self.o[k]) * self.ad[k] for k in range(3))
            out.append((r / self.rmax, (t - self.tmin) / self.tspan))
        return out


def to_apex(contour, apex=(0.0, 1.0, 0.0), cap=True, contour_smooth=None,
            normal_mode="auto", mapping=False, h=None):
    """(Спецификация Дмитрия: «запирамидить» контур в точку.)"""
    """
    «ЗАПИРАМИДИТЬ» (идея Дмитрия): натянуть треугольники между КОНТУРОМ и ТОЧКОЙ.
    Контур не обязан быть плоским (треугольники к точке валидны всегда), точка — где угодно.
    cap — закрыть основание (требует ПЛОСКОГО контура).

    Даёт: пирамида (запирамидить прямоугольник). Сектор ей не нужен: у прямоугольника нет
    «угла развёртки». Конус делается вращением (получает сектор бесплатно).
    Возвращает (positions array 'f', indices array 'I', маски сглаживания) — или, при
    mapping=True, `Mesh` с развёрткой `uv` ключом углов (АРХ §22.7а): бока — u по длине дуги
    контура, v от контура (0) к вершине (1), у вершины — середина клина; основание — плоская
    проекция контура.
    """
    hh = _builder_h(h)
    hh.stress()
    n = len(contour)
    if n < 3:
        raise MalformedError("to_apex: contour has < 3 points")
    hh.bits_cost(n, 30)
    hh.stress()
    hh.stress_amount(n / 8.0)   # треугольник на сегмент — дёшево

    pts = list(contour) + [tuple(apex)]
    ai = n
    flip = _resolve_normal_mode(contour, [apex] * n, normal_mode, hh)
    runs, nruns = _profile_runs(n, True, contour_smooth)
    tris = []; sm = []
    cuv = []                                           # uv углов треугольников (mapping)
    cu = _arclen([tuple(q) for q in contour], True) if mapping else None
    for i in range(n):
        j = (i + 1) % n
        bit = _bit(runs[i]) if nruns else 0
        if mapping:
            u0 = cu[i] / (cu[-1] or 1.0); u1 = cu[i + 1] / (cu[-1] or 1.0)
            qi, qj, qa = (u0, 0.0), (u1, 0.0), ((u0 + u1) * 0.5, 1.0)
        if flip:
            tris.extend((i, ai, j))
            if mapping:
                cuv.extend((qi, qa, qj))
        else:
            tris.extend((i, j, ai))
            if mapping:
                cuv.extend((qi, qj, qa))
        sm.append(bit)
    if cap:
        # основание смотрит ПРОЧЬ от вершины
        cxx = sum(p[0] for p in contour)/n; cyy = sum(p[1] for p in contour)/n
        czz = sum(p[2] for p in contour)/n
        want = (cxx - apex[0], cyy - apex[1], czz - apex[2])
        cp, ct = _cap(contour, want, hh)
        _accum_add(pts, tris, cp, ct)
        sm.extend([_bit(nruns) if nruns else 0] * (len(ct) // 3))
        if mapping:
            plane = _fit_plane(list(contour), h=hh)
            fuv = _planar_uv(_project_to_plane(list(cp), plane))
            cuv.extend(fuv[v] for v in ct)
    pos, idx = _to_mesh_arrays(pts, tris, hh)
    if not mapping:
        return pos, idx, _array.array("I", sm)
    return Mesh(pos, len(pos) // 3, idx, len(idx) // 3, smoothing=_array.array("I", sm),
                corners={"uv": (2, _array.array("f", [c for q in cuv for c in q]))})
