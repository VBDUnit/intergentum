# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mesh.quadric_tess — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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
from ..core.limits import (_builder_h)
from ..core.linalg import (Vec3)
from ..geom.conic import (_CONIC_CIRCLE, _CONIC_EMPTY, _CONIC_LINE, _CONIC_POINT)
from .geometry import (_polymesh_from_faces_list)
from .triangulate import (_lawson_flip, ear_clip)


def _tessellate_cone_between(cone, s_bot_fn, s_top_fn, chord_tol=0.01,
                             min_segs=8, max_segs=1024, h=None):
    """
    Боковина конуса между нижней s_bot(θ) и верхней s_top(θ) высотами (C-4.B). θ по сагитте
    (по МАКС радиусу — консервативно гладко), θ-обёртка. Если граница достигает вершины (r=0) —
    там точки схлопываются (вершина как полюс). Возвращает PolyMesh боковины.
    """
    hh = _builder_h(h)
    rmax = max(abs(cone.radius1), abs(cone.radius2))
    if rmax < 1e-9:
        rmax = 1.0
    ratio = 1.0 - chord_tol / rmax
    if ratio <= -1.0:
        nseg = min_segs
    else:
        dth = 2.0 * math.acos(max(-1.0, min(1.0, ratio)))
        nseg = int(math.ceil(2.0 * math.pi / dth)) if dth > 1e-9 else max_segs
    nseg = max(min_segs, min(max_segs, nseg))

    positions = _array.array("f")
    for i in range(nseg):
        theta = 2.0 * math.pi * i / nseg
        sb = s_bot_fn(theta) if callable(s_bot_fn) else s_bot_fn
        st = s_top_fn(theta) if callable(s_top_fn) else s_top_fn
        pb = cone.unproject(sb, theta)
        pt = cone.unproject(st, theta)
        positions.extend([pb.x, pb.y, pb.z])
        positions.extend([pt.x, pt.y, pt.z])
    faces = []
    for i in range(nseg):
        j = (i + 1) % nseg
        faces.append([i * 2, j * 2, j * 2 + 1, i * 2 + 1])
    return _polymesh_from_faces_list(positions, faces, hh)


def _tessellate_sphere_cap(sph, u_lat, to_north=True, chord_tol=0.01,
                           min_segs=8, max_segs=1024, lat_segs=None, h=None):
    """
    Тесселяция сферической ШАПОЧКИ от широты u_lat до полюса (C-4.B). to_north=True → до
    северного полюса (u=+π/2), иначе южного. Полюс — ОДНА вершина, веер (обход подводного
    камня: у полюса долгота сингулярна). Долгота по сагитте (гладко), широта lat_segs полос.
    Возвращает PolyMesh шапочки (открыт по нижней границе-широте).
    """
    hh = _builder_h(h)
    r = sph.radius
    ratio = 1.0 - chord_tol / r
    if ratio <= -1.0:
        nseg = min_segs
    else:
        dth = 2.0 * math.acos(max(-1.0, min(1.0, ratio)))
        nseg = int(math.ceil(2.0 * math.pi / dth)) if dth > 1e-9 else max_segs
    nseg = max(min_segs, min(max_segs, nseg))
    u_pole = math.pi / 2 if to_north else -math.pi / 2
    if lat_segs is None:
        lat_segs = max(1, int(math.ceil(abs(u_pole - u_lat) / (2.0 * math.acos(max(-1.0, min(1.0, ratio)))))) if ratio > -1 else 4)

    positions = _array.array("f")
    # полюсная вершина (индекс 0)
    ppole = sph.unproject(u_pole, 0.0)
    positions.extend([ppole.x, ppole.y, ppole.z])
    # кольца широт от u_lat к полюсу (не включая полюс), lat_segs колец
    rings = []
    for k in range(lat_segs):
        # от u_lat (k=0) к почти-полюсу (k=lat_segs-1)
        t = k / lat_segs
        u = u_lat + (u_pole - u_lat) * t
        ring = []
        for i in range(nseg):
            v = 2.0 * math.pi * i / nseg
            p = sph.unproject(u, v)
            idx = len(positions) // 3
            positions.extend([p.x, p.y, p.z])
            ring.append(idx)
        rings.append(ring)
    faces = []
    # полосы между кольцами (квады), с обёрткой долготы
    for k in range(len(rings) - 1):
        r0 = rings[k]; r1 = rings[k + 1]
        for i in range(nseg):
            j = (i + 1) % nseg
            if to_north:
                faces.append([r0[i], r0[j], r1[j], r1[i]])
            else:
                faces.append([r0[i], r1[i], r1[j], r0[j]])
    # веер от последнего кольца к полюсу
    last = rings[-1]
    for i in range(nseg):
        j = (i + 1) % nseg
        if to_north:
            faces.append([last[i], last[j], 0])
        else:
            faces.append([last[j], last[i], 0])
    return _polymesh_from_faces_list(positions, faces, hh)


def _curve_to_ztheta(cyl, curve3d):
    """
    Спроецировать кривую-шов на цилиндр в p-curve (θ→z, C-4.B). Возвращает dict θ→z для
    выборки. curve3d — 3D-точки (Conic-полилиния или тесселированная коника). Для срезов
    (окружность/эллипс) z — функция θ. θ нормализуется в [0,2π).
    """
    samples = []
    for p in curve3d:
        u, v = cyl.project(p)                          # u=z(высота), v=θ
        theta = v % (2.0 * math.pi)
        samples.append((theta, u))
    samples.sort()
    return samples


def _tessellate_cylinder_between(cyl, z_bot_fn, z_top_fn, chord_tol=0.01,
                                 min_segs=8, max_segs=1024, h=None):
    """
    Боковина цилиндра между нижней z_bot(θ) и верхней z_top(θ) границами (C-4.B). Границы —
    функции θ (константа или интерполяция p-curve среза). θ по сагитте (ГЛАДКОЕ ребро), с
    ОБЁРТКОЙ θ=0≡2π (последний столбец сшит с первым — общие вершины). Возвращает PolyMesh
    боковины (открыт сверху/снизу — там будут крышки/куски граней).
    """
    hh = _builder_h(h)
    r = cyl.radius
    ratio = 1.0 - chord_tol / r
    if ratio <= -1.0:
        nseg = min_segs
    else:
        dth = 2.0 * math.acos(max(-1.0, min(1.0, ratio)))
        nseg = int(math.ceil(2.0 * math.pi / dth)) if dth > 1e-9 else max_segs
    nseg = max(min_segs, min(max_segs, nseg))

    positions = _array.array("f")
    for i in range(nseg):                              # nseg столбцов (θ=0..2π, БЕЗ дубля 2π)
        theta = 2.0 * math.pi * i / nseg
        zb = z_bot_fn(theta) if callable(z_bot_fn) else z_bot_fn
        zt = z_top_fn(theta) if callable(z_top_fn) else z_top_fn
        pb = cyl.unproject(zb, theta)
        pt = cyl.unproject(zt, theta)
        positions.extend([pb.x, pb.y, pb.z])
        positions.extend([pt.x, pt.y, pt.z])
    faces = []
    for i in range(nseg):
        j = (i + 1) % nseg                             # ОБЁРТКА θ: последний → первый
        faces.append([i * 2, j * 2, j * 2 + 1, i * 2 + 1])
    return _polymesh_from_faces_list(positions, faces, hh)


def _project_to_plane2d(pts3d, origin, u_axis, v_axis):
    """3D-точки → 2D в базисе плоскости грани (C-4.B). (u,v)=((p−o)·u_ax, (p−o)·v_ax)."""
    out = []
    for p in pts3d:
        pv = p if isinstance(p, Vec3) else Vec3(*p)
        d = pv - origin
        out.append((d.dot(u_axis), d.dot(v_axis)))
    return out


def _split_plane_face_by_loop(plane, outer3d, loop3d, chord_tol=0.01, h=None):
    """
    Разрезать ПЛОСКУЮ грань замкнутой кривой-швом на куски (C-4.B). outer3d — внешний контур
    грани (3D CCW), loop3d — замкнутая кривая внутри (3D, тесселированная). Возвращает
    (outer_piece, inner_piece), каждый = (positions_flat, triangles) в 3D:
      outer_piece — грань С ДЫРКОЙ (для difference: остаётся снаружи кривой);
      inner_piece — внутренний диск (для intersection: внутри кривой).
    Триангуляция ear_clip с дыркой + Lawson-флипы (шов constrained). Швовые вершины ОБЩИЕ.
    """
    hh = _builder_h(h)
    o = plane.origin; ua = plane.u_axis; va = plane.v_axis
    outer2d = _project_to_plane2d(outer3d, o, ua, va)
    loop2d = _project_to_plane2d(loop3d, o, ua, va)

    # ── внешний кусок: контур с дыркой ──
    pts2d, tris_flat = ear_clip(outer2d, [loop2d], hh)
    tris = [(tris_flat[i], tris_flat[i+1], tris_flat[i+2]) for i in range(0, len(tris_flat), 3)]
    # constrained: рёбра дырки (шов) — не флипать. Индексы дырки в pts2d идут после outer.
    n_out = len(outer2d)
    n_loop = len(loop2d)
    constrained = set()
    for i in range(n_loop):
        a = n_out + i; b = n_out + (i + 1) % n_loop
        constrained.add(frozenset((a, b)))
    tris = _lawson_flip(pts2d, tris, constrained)
    # 2D → 3D через unproject плоскости
    outer_pos = _array.array("f")
    for (u, v) in pts2d:
        p = o + ua * u + va * v
        outer_pos.extend([p.x, p.y, p.z])
    outer_piece = (outer_pos, [i for t in tris for i in t])

    # ── внутренний диск: ear_clip самой кривой ──
    dpts, dtris = ear_clip(loop2d, None, hh)
    dtris_t = [(dtris[i], dtris[i+1], dtris[i+2]) for i in range(0, len(dtris), 3)]
    dtris_t = _lawson_flip(dpts, dtris_t)
    inner_pos = _array.array("f")
    for (u, v) in dpts:
        p = o + ua * u + va * v
        inner_pos.extend([p.x, p.y, p.z])
    inner_piece = (inner_pos, [i for t in dtris_t for i in t])

    return outer_piece, inner_piece


def _tessellate_conic(conic, chord_tol=0.01, min_segs=8, max_segs=4096):
    """
    Тесселировать конику в полилинию 3D-точек с контролем ХОРДЫ (сагитта, C-4.2). Окружность:
    Δθ=2·arccos(1−ε/R) — гуще при большем R. Эллипс: по большей полуоси. Замкнутые
    (окружность/эллипс) → список без повтора последней точки (кольцо). Прямая/точка → концевые.
    Гладкость круглого ребра управляется chord_tol (макс. отклонение хорды от дуги).
    """
    if conic.kind == _CONIC_EMPTY:
        return []
    if conic.kind == _CONIC_POINT:
        return [conic.point]
    if conic.kind == _CONIC_LINE:
        return [conic.point - conic.direction * 1e3, conic.point + conic.direction * 1e3]
    # окружность/эллипс: число сегментов по сагитте
    if conic.kind == _CONIC_CIRCLE:
        R = conic.radius
    else:
        R = max(conic.semi_u, conic.semi_v)           # эллипс: по большей полуоси (консервативно)
    if R <= 1e-12:
        return [conic.center]
    ratio = 1.0 - chord_tol / R
    if ratio <= -1.0:
        n = min_segs
    else:
        dtheta = 2.0 * math.acos(max(-1.0, min(1.0, ratio)))
        n = int(math.ceil(2.0 * math.pi / dtheta)) if dtheta > 1e-9 else max_segs
    n = max(min_segs, min(max_segs, n))
    return [conic.parametrize(2.0 * math.pi * i / n) for i in range(n)]


def _tessellate_trimmed_cylinder(cyl, z_bot, cut_plane, chord_tol=0.01,
                                 min_segs=8, max_segs=1024, h=None):
    """
    Тесселировать боковую поверхность цилиндра, ОБРЕЗАННУЮ секущей плоскостью сверху (C-4.3).
    Параметризация (θ,z): θ вокруг оси (n сегментов по сагитте — ГЛАДКОЕ круглое ребро),
    z от z_bot (вдоль оси от origin) до z_seam(θ) — где луч цилиндра пересекает плоскость.
    Верхние вершины лежат ТОЧНО на шве (watertight — общие с гранью-крышкой).
    Возвращает PolyMesh (боковая поверхность, квады).
    Требует: плоскость пересекает цилиндр наклонно/⟂ (не ∥ оси).
    """
    hh = _builder_h(h)
    u, v = cyl.frame()
    w = cyl.axis; r = cyl.radius; O = cyl.origin
    n_pl = cut_plane.normal; O_pl = cut_plane.origin
    denom = w.dot(n_pl)
    if abs(denom) < 1e-9:
        raise MalformedError("plane ∥ cylinder axis — trimming the side is impossible (C-4.3)")
    # число сегментов по θ (сагитта окружности радиуса r)
    ratio = 1.0 - chord_tol / r
    if ratio <= -1.0:
        nseg = min_segs
    else:
        dth = 2.0 * math.acos(max(-1.0, min(1.0, ratio)))
        nseg = int(math.ceil(2.0 * math.pi / dth)) if dth > 1e-9 else max_segs
    nseg = max(min_segs, min(max_segs, nseg))

    def base(theta):
        return O + u * (r * math.cos(theta)) + v * (r * math.sin(theta))

    def z_seam(theta):
        # p(θ,z)=base(θ)+z·w на плоскости: (base+z·w−O_pl)·n_pl=0 → z=((O_pl−base)·n_pl)/(w·n_pl)
        return (O_pl - base(theta)).dot(n_pl) / denom

    # сетка вершин: nseg столбцов × 2 ряда (низ z_bot, верх z_seam(θ))
    positions = _array.array("f")
    for i in range(nseg):
        theta = 2.0 * math.pi * i / nseg
        b = base(theta)
        pbot = b + w * z_bot
        ptop = b + w * z_seam(theta)                  # на шве
        positions.extend([pbot.x, pbot.y, pbot.z])
        positions.extend([ptop.x, ptop.y, ptop.z])
    # квады боковой: (bot_i, bot_{i+1}, top_{i+1}, top_i)
    faces = []
    for i in range(nseg):
        j = (i + 1) % nseg
        bi = i * 2; ti = i * 2 + 1
        bj = j * 2; tj = j * 2 + 1
        faces.append([bi, bj, tj, ti])
    return _polymesh_from_faces_list(positions, faces, hh)


def _tessellate_capped_cylinder(cyl, z_bot, z_top, chord_tol=0.01,
                                min_segs=8, max_segs=1024, h=None):
    """
    WATERTIGHT конечный цилиндр через квадрики (C-4.3): боковина (гладкая, θ по сагитте) +
    2 крышки (n-угольники ⟂ оси). Крышки берут ТЕ ЖЕ вершины контура, что боковина → шов
    watertight по построению. z_bot/z_top — высоты вдоль оси от origin. Демонстрирует «не Max»:
    боковина адаптивно гладкая, объём → πr²h. Возвращает замкнутый PolyMesh.
    """
    hh = _builder_h(h)
    u, v = cyl.frame()
    w = cyl.axis; r = cyl.radius; O = cyl.origin
    ratio = 1.0 - chord_tol / r
    if ratio <= -1.0:
        nseg = min_segs
    else:
        dth = 2.0 * math.acos(max(-1.0, min(1.0, ratio)))
        nseg = int(math.ceil(2.0 * math.pi / dth)) if dth > 1e-9 else max_segs
    nseg = max(min_segs, min(max_segs, nseg))

    positions = _array.array("f")
    for i in range(nseg):
        theta = 2.0 * math.pi * i / nseg
        base = O + u * (r * math.cos(theta)) + v * (r * math.sin(theta))
        pbot = base + w * z_bot
        ptop = base + w * z_top
        positions.extend([pbot.x, pbot.y, pbot.z])
        positions.extend([ptop.x, ptop.y, ptop.z])
    faces = []
    # боковина: квады (bot_i, bot_j, top_j, top_i) — нормаль наружу
    for i in range(nseg):
        j = (i + 1) % nseg
        faces.append([i * 2, j * 2, j * 2 + 1, i * 2 + 1])
    # нижняя крышка: n-угольник по контуру низа, нормаль −w (наружу вниз) → индексы по часовой
    bottom = [i * 2 for i in range(nseg)]
    faces.append(list(reversed(bottom)))
    # верхняя крышка: контур верха, нормаль +w
    top = [i * 2 + 1 for i in range(nseg)]
    faces.append(top)
    return _polymesh_from_faces_list(positions, faces, hh)


# ─────────────────────────────────────────────────────────────────────────────
# C-4.E — ГРАНИ ТЕЛА (QFace) для булеана. Грань = аналитическая поверхность + граница.
# Резать надо АНАЛИТИЧЕСКИЕ грани (гладко), тесселировать ПОСЛЕ обрезки → «не Max».
# ─────────────────────────────────────────────────────────────────────────────

def _circle_segs(radius, chord_tol, min_segs=8, max_segs=1024):
    """Число сегментов окружности по сагитте (C-4): Δθ=2·arccos(1−ε/R). Гуще при большем R."""
    if radius <= 1e-12:
        return min_segs
    ratio = 1.0 - chord_tol / radius
    if ratio <= -1.0:
        return min_segs
    dth = 2.0 * math.acos(max(-1.0, min(1.0, ratio)))
    n = int(math.ceil(2.0 * math.pi / dth)) if dth > 1e-9 else max_segs
    return max(min_segs, min(max_segs, n))


def _polymesh_to_piece(pm):
    """PolyMesh → (positions_flat, triangles_flat) кусок (C-4.E)."""
    g = pm.provide(["triangles", "positions"])
    return (_array.array("f", g["positions"]), list(g["triangles"]))
