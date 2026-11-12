# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mesh.surfaces — поверхности: уровень между полигоном и узлом (АРХ_ДИАГНОСТИКА §2, ТЗ_MVP М3).

Поверхность — связная компонента граней по «мягким» рёбрам. Источник мягкости по приоритету:
  1. грань CAD (у таблицы граней есть колонка `surface` — вид поверхности B-rep) — каждая грань
     сама себе поверхность (цилиндр CAD — уже одна грань);
  2. группы сглаживания: соседние грани с пересекающимися масками — одна поверхность (что гладко
     затеняется, то и одна поверхность);
  3. грани без групп (маска 0) — по углу между нормалями (вкл/выкл и порог — `Scene.surfaces`);
     угол выключен — полигон = поверхность.
Имя поверхности — грань-ОСНОВАТЕЛЬ: наименьший локальный id граней компоненты (детерминированно,
стационарно, пока основатель жив). Смежность — по ПОЗИЦИЯМ концов ребра (вершины расщеплены по
нормалям и швам UV) — одно определение с соседями событий дельты (`scene.names`).
"""
import array as _array
import math

from ..core.errors import MalformedError
from .faceid import face_ids


def face_edges(mesh, h):
    """{ребро (ключи позиций концов): множество строк граней} у треугольного меша с `tri_face`.
    Ключ позиции — квант 1e-7 габарита (детерминированно)."""
    pos = mesh.positions; idx = mesh.indices; tf = mesh.tri_face
    n = mesh.triangle_count
    h.stress()
    h.stress_amount(n / 32.0)
    h.charge(n * 640)                                   # три ребра треугольника в словаре
    lo = [min(pos[i::3]) for i in range(3)] if len(pos) else [0.0, 0.0, 0.0]
    hi = [max(pos[i::3]) for i in range(3)] if len(pos) else [0.0, 0.0, 0.0]
    q = 1e7 / (math.sqrt(sum((hi[i] - lo[i]) ** 2 for i in range(3))) or 1.0)

    def key(v):
        return (int(round(pos[3 * v] * q)), int(round(pos[3 * v + 1] * q)), int(round(pos[3 * v + 2] * q)))
    edge = {}
    for t in range(n):
        f = tf[t] if tf is not None else t
        ka, kb, kc = key(idx[3 * t]), key(idx[3 * t + 1]), key(idx[3 * t + 2])
        for a, b in ((ka, kb), (kb, kc), (kc, ka)):
            if a != b:
                edge.setdefault((a, b) if a < b else (b, a), set()).add(f)
    return edge


def surface_founders(mesh, angle_deg, h):
    """Локальный id грани-основателя поверхности для каждой строки граней треугольного меша
    (`render_mesh`) → array 'q'. `angle_deg` — порог угла для граней без групп (None — угол
    выключен: такая грань — сама себе поверхность)."""
    ids = face_ids(mesh)
    nf = len(ids)
    h.stress()
    h.stress_amount(nf / 64.0)
    out = _array.array("q", ids)
    if nf == 0 or "surface" in mesh.faces:              # CAD: грань B-rep — уже поверхность
        return out
    tf = mesh.tri_face
    sm = mesh.smoothing
    pos = mesh.positions; idx = mesh.indices
    mask = [0] * nf
    nrm = [[0.0, 0.0, 0.0] for _ in range(nf)]
    for t in range(mesh.triangle_count):
        f = tf[t] if tf is not None else t
        if sm is not None and sm[t]:
            mask[f] |= sm[t]
        a, b, c = idx[3 * t] * 3, idx[3 * t + 1] * 3, idx[3 * t + 2] * 3
        ux = pos[b] - pos[a]; uy = pos[b + 1] - pos[a + 1]; uz = pos[b + 2] - pos[a + 2]
        vx = pos[c] - pos[a]; vy = pos[c + 1] - pos[a + 1]; vz = pos[c + 2] - pos[a + 2]
        s = nrm[f]
        s[0] += uy * vz - uz * vy; s[1] += uz * vx - ux * vz; s[2] += ux * vy - uy * vx
    for s in nrm:
        L = math.sqrt(s[0] * s[0] + s[1] * s[1] + s[2] * s[2]) or 1.0
        s[0] /= L; s[1] /= L; s[2] /= L
    cos_t = math.cos(math.radians(angle_deg)) if angle_deg is not None else None
    parent = list(range(nf))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for fs in face_edges(mesh, h).values():
        if len(fs) != 2:
            continue                                     # край или неманифолд — не шов поверхности
        f, g = fs
        if mask[f] or mask[g]:
            soft = bool(mask[f] & mask[g])
        else:
            soft = cos_t is not None and (nrm[f][0] * nrm[g][0] + nrm[f][1] * nrm[g][1] + nrm[f][2] * nrm[g][2]) >= cos_t
        if soft:
            parent[root(f)] = root(g)
    low = {}
    for f in range(nf):
        r = root(f)
        if r not in low or ids[f] < low[r]:
            low[r] = ids[f]
    for f in range(nf):
        out[f] = low[root(f)]
    return out


#: колонки, которые кладёт `ensure_surfaces` в таблицу граней меша рендера
FOUNDER_COLUMN = "surface_founder"
_ANGLE_COLUMN = "surface_angle"


def ensure_surfaces(mesh, angle_deg, h):
    """Положить (или освежить) в таблицу граней меша рендера колонку основателей поверхностей под
    порог `angle_deg` (None — деление по углу выключено). Пересчёт — только при смене порога. → mesh."""
    faces = mesh.faces
    key = -1.0 if angle_deg is None else float(angle_deg)
    if FOUNDER_COLUMN in faces and _ANGLE_COLUMN in faces and len(faces) and faces.value(0, _ANGLE_COLUMN) == key:
        return mesh
    founders = surface_founders(mesh, angle_deg, h)
    for col in (FOUNDER_COLUMN, _ANGLE_COLUMN):
        if col in faces:
            faces.remove(col)
    faces.add(FOUNDER_COLUMN, founders)
    faces.add(_ANGLE_COLUMN, _array.array("f", [key] * len(faces)))
    return mesh


class SurfaceSettings:
    """Настройки поверхностей сцены (`Scene.surfaces`, решения Дмитрия 2026-11-02): деление граней
    БЕЗ групп сглаживания по углу — вкл/выкл (`enabled`) и порог (`angle`, градусы); у узла — своё
    (`set(узел, enabled=, angle=)`, по постоянной соли узла). Группы сглаживания и грани CAD
    действуют всегда. Хранятся в `.m3d`."""

    def __init__(self):
        self.enabled = True
        self.angle = 30.0
        self._per = {}                                   # соль узла → {"enabled": …, "angle": …}

    def __setattr__(self, k, v):
        if k == "angle" and not (isinstance(v, (int, float)) and 0.0 <= v <= 180.0):
            raise MalformedError("surfaces.angle: degrees 0…180")
        object.__setattr__(self, k, float(v) if k == "angle" else (bool(v) if k == "enabled" else v))

    def set(self, node, enabled=None, angle=None):
        """Своё у узла (None — как у сцены)."""
        d = self._per.setdefault(node.color_salt, {})
        if enabled is not None:
            d["enabled"] = bool(enabled)
        if angle is not None:
            if not (isinstance(angle, (int, float)) and 0.0 <= angle <= 180.0):
                raise MalformedError("surfaces.set: angle — degrees 0…180")
            d["angle"] = float(angle)
        return self

    def angle_for(self, node):
        """Порог для узла или None (деление по углу выключено)."""
        d = self._per.get(node.color_salt, {})
        on = d.get("enabled", self.enabled)
        return d.get("angle", self.angle) if on else None

    def as_dict(self):
        return {"enabled": self.enabled, "angle": self.angle,
                "per_node": [[s, d] for s, d in sorted(self._per.items())]}

    def load(self, d):
        if not isinstance(d, dict):
            raise MalformedError("surfaces: an object")
        self.enabled = d.get("enabled", True)
        self.angle = d.get("angle", 30.0)
        self._per = {}
        for s, dd in d.get("per_node") or []:
            if not isinstance(dd, dict):
                raise MalformedError("surfaces: a node setting is an object")
            self._per[int(s)] = {k: (bool(v) if k == "enabled" else float(v)) for k, v in dd.items()
                                 if k in ("enabled", "angle")}
        return self
