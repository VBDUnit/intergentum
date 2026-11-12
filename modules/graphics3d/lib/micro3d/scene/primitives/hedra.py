# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.primitives.hedra — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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

from ...core.errors import (MalformedError)
from ...mesh.builders import (planar_face_uv)
from ...mesh.geometry import (PolyMesh)
from .base import (GeneratedObject)


# ─────────────────────────────────────────────────────────────────────────────
# ПРАВИЛЬНЫЕ МНОГОГРАННИКИ (Этап 6). 3ds Max Hedra.
#
# Грани НЕ хардкодятся таблицами (легко ошибиться и не заметить). Строим их из
# ДВОЙСТВЕННОСТИ: центры граней тела — это вершины двойственного тела.
#   тетраэдр самодвойственен; куб ↔ октаэдр; додекаэдр ↔ икосаэдр.
# Для каждой нормали двойственного собираем вершины с максимальной проекцией — это и
# есть грань, — упорядочиваем по углу вокруг нормали и веером режем на треугольники.
# Проверяется формулой Эйлера (V − E + F = 2) и объёмом.
# ─────────────────────────────────────────────────────────────────────────────

HEDRA_KINDS = ("tetra", "cube", "octa", "dodeca", "icosa")


_PHI = (1.0 + math.sqrt(5.0)) / 2.0


def _platonic_verts(kind):
    """Вершины правильного многогранника (ненормированные)."""
    if kind == "tetra":
        return [(1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1)]
    if kind == "cube":
        return [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    if kind == "octa":
        return [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
    if kind == "icosa":
        p = _PHI
        v = []
        for s1 in (-1, 1):
            for s2 in (-1, 1):
                v.append((0.0, s1 * 1.0, s2 * p))
                v.append((s1 * 1.0, s2 * p, 0.0))
                v.append((s2 * p, 0.0, s1 * 1.0))
        return v
    if kind == "dodeca":
        p = _PHI; q = 1.0 / _PHI
        v = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
        for s1 in (-1, 1):
            for s2 in (-1, 1):
                v.append((0.0, s1 * q, s2 * p))
                v.append((s1 * q, s2 * p, 0.0))
                v.append((s2 * p, 0.0, s1 * q))
        return v
    raise MalformedError("Hedra: kind ∈ %s" % (list(HEDRA_KINDS),))


def _hedra_faces(verts, eps=1e-9):
    """
    Грани выпуклого тела через ОПОРНЫЕ ПЛОСКОСТИ (перебор троек вершин).
    Плоскость опорная, если все вершины лежат по одну сторону от неё. Никаких таблиц
    граней и никаких соглашений о двойственности — только геометрия, поэтому ошибиться
    негде. Тел маленькие (≤ 20 вершин): 20³ троек — копейки.
    Намотка выходит НАРУЖУ сама (берём плоскости с положительным сдвигом от центра).
    Возвращает список граней — списки индексов, упорядоченных против часовой.
    """
    n = len(verts)
    seen = {}
    for i in range(n):
        for j in range(i + 1, n):
            for k in range(j + 1, n):
                a, b, c = verts[i], verts[j], verts[k]
                ux, uy, uz = b[0]-a[0], b[1]-a[1], b[2]-a[2]
                vx, vy, vz = c[0]-a[0], c[1]-a[1], c[2]-a[2]
                nx = uy*vz - uz*vy; ny = uz*vx - ux*vz; nz = ux*vy - uy*vx
                L = math.sqrt(nx*nx + ny*ny + nz*nz)
                if L < eps:
                    continue                        # вырожденная тройка
                nx /= L; ny /= L; nz /= L
                d = nx*a[0] + ny*a[1] + nz*a[2]
                if d <= eps:                        # плоскость сквозь центр или изнанка
                    nx, ny, nz, d = -nx, -ny, -nz, -d
                    if d <= eps:
                        continue
                ok = True
                for p in verts:                     # опорная? все по одну сторону
                    if nx*p[0] + ny*p[1] + nz*p[2] > d + 1e-7:
                        ok = False; break
                if not ok:
                    continue
                key = (round(nx, 6), round(ny, 6), round(nz, 6))
                seen[key] = d
    faces = []
    for (nx, ny, nz), d in seen.items():
        on = [i for i, p in enumerate(verts)
              if abs(nx*p[0] + ny*p[1] + nz*p[2] - d) < 1e-6]
        if len(on) < 3:
            continue
        ax = (1.0, 0.0, 0.0) if abs(nx) < 0.9 else (0.0, 1.0, 0.0)
        ux = ax[1]*nz - ax[2]*ny; uy = ax[2]*nx - ax[0]*nz; uz = ax[0]*ny - ax[1]*nx
        UL = math.sqrt(ux*ux + uy*uy + uz*uz) or 1.0
        ux /= UL; uy /= UL; uz /= UL
        vx = ny*uz - nz*uy; vy = nz*ux - nx*uz; vz = nx*uy - ny*ux
        def ang(i, _u=(ux, uy, uz), _v=(vx, vy, vz)):
            p = verts[i]
            return math.atan2(p[0]*_v[0] + p[1]*_v[1] + p[2]*_v[2],
                              p[0]*_u[0] + p[1]*_u[1] + p[2]*_u[2])
        on.sort(key=ang)
        faces.append(on)
    return faces


class Hedra(GeneratedObject):
    """
    Правильный многогранник (3ds Max Hedra): tetra / cube / octa / dodeca / icosa.
    Вершины лежат на сфере радиуса `radius`. Тело ГРАНЁНОЕ: маски = 0, что по алгоритму
    VNormal означает «не сглаживаюсь ни с кем» — ровно то, что нужно многограннику.
    """
    dimensions = ("radius",)  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = True  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2)
    persist = ("kind", "radius")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("kind", "radius")
    type_name = "hedra"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)

    def __init__(self, kind="icosa", radius=1.0):
        super().__init__()
        self.kind = kind; self.radius = float(radius)

    def _build(self, h):
        if self.kind not in HEDRA_KINDS:
            raise MalformedError("Hedra: kind ∈ %s" % (list(HEDRA_KINDS),))
        h.stress()
        raw = _platonic_verts(self.kind)
        R = self.radius
        verts = []
        for v in raw:
            L = math.sqrt(v[0]**2 + v[1]**2 + v[2]**2) or 1.0
            verts.append((v[0]/L*R, v[1]/L*R, v[2]/L*R))
        h.stress()
        h.stress_amount(len(verts)   ** 3 / 512.0)   # перебор троек: O(V³)
        faces = _hedra_faces(verts)
        # namotka наружу: нормаль грани должна смотреть ОТ центра (начала координат).
        # _hedra_faces сортирует по углу, но знак обхода может быть внутрь — правим целиком.
        fixed_faces = []
        for f in faces:
            pa, pb, pc = verts[f[0]], verts[f[1]], verts[f[2]]
            ux, uy, uz = pb[0]-pa[0], pb[1]-pa[1], pb[2]-pa[2]
            vx, vy, vz = pc[0]-pa[0], pc[1]-pa[1], pc[2]-pa[2]
            nx = uy*vz - uz*vy; ny = uz*vx - ux*vz; nz = ux*vy - uy*vx
            cx = sum(verts[i][0] for i in f) / len(f)
            cy = sum(verts[i][1] for i in f) / len(f)
            cz = sum(verts[i][2] for i in f) / len(f)
            if nx*cx + ny*cy + nz*cz < 0.0:           # нормаль внутрь → развернуть грань
                fixed_faces.append(list(reversed(f)))
            else:
                fixed_faces.append(list(f))
        positions = _array.array("f")
        for v in verts:
            positions.append(float(v[0])); positions.append(float(v[1])); positions.append(float(v[2]))
        # гранёное тело: все маски 0 (не сглаживается ни с кем, §2 VNormal)
        # развёртка (АРХ §22.7а): каждая грань — своя плоская [0,1]²
        uvs = _array.array("f", [c for f in fixed_faces for q in planar_face_uv([verts[i] for i in f])
                                 for c in q])
        return PolyMesh.from_faces(h, positions, len(verts), fixed_faces,
                                   smoothing=[0] * len(fixed_faces), corners={"uv": (2, uvs)})
