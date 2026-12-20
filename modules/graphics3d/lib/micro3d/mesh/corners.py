# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""mesh.corners — перенос ключей углов по геометрии (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §22.7а).

Операции, ПЕРЕСОБИРАЮЩИЕ грани (скос, вставка, выдавливание, мост, булеан по полигонам), не
переносят углы своим кодом: зовут `transfer_corners(h, источники, результат)`.

Ключ углов грани источника — линейное поле на ней (по треугольникам её триангуляции). Для каждой
грани результата грань-источник — ближайшая к её центру среди граней источника с неотрицательным
скалярным произведением нормалей (ровня — первая по порядку источников и граней); значение угла —
поле источника в проекции угла на плоскость ближайшего к углу треугольника этой грани (барицентрика;
вне треугольника — линейное продолжение). Угол, совпавший по позиции бит-в-бит с вершиной
источника в этой грани, берёт её значение как есть — нетронутые грани переносятся бит-в-бит.
Ключа нет у источника, от которого родилась грань, — нули (как у Макса: объект без развёртки,
присоединённый к развёрнутому, получает нулевые координаты).

Ближайший треугольник ищется по равномерной сетке габаритов (не все пары).

Тот же поиск даёт РОДОСЛОВНУЮ граней (`transfer_faces`, АРХ §23.2/§23.4, ТЗ_ТЕКСТ_И_ИМЕНА И2):
грань-источник результата — ближайшая; совпавшая с ним бит-в-бит грань наследует id; у
источника несколько потомков — бо́льший по площади наследует, прочие — новые id с `born_from`.
"""
import array as _array
import math

from ..core.errors import MalformedError
from ..core.linalg import Vec3
from ..core.limits import _builder_h
from .faceid import (BORN_FROM, child_face_id, face_ids, salted_face_id)
from .geometry import (PolyMesh, _newell_normal, corner_column)


# ─────────────────────────────────────────────────────────────────────────────
# геометрия треугольника
# ─────────────────────────────────────────────────────────────────────────────

def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _closest_dist2(p, a, b, c):
    """Квадрат расстояния от точки до треугольника (ближайшая точка по областям Вороного)."""
    ab = _sub(b, a); ac = _sub(c, a); ap = _sub(p, a)
    d1 = _dot(ab, ap); d2 = _dot(ac, ap)
    if d1 <= 0.0 and d2 <= 0.0:
        q = a
    else:
        bp = _sub(p, b)
        d3 = _dot(ab, bp); d4 = _dot(ac, bp)
        if d3 >= 0.0 and d4 <= d3:
            q = b
        else:
            vc = d1 * d4 - d3 * d2
            if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
                v = d1 / (d1 - d3)
                q = (a[0] + ab[0] * v, a[1] + ab[1] * v, a[2] + ab[2] * v)
            else:
                cp = _sub(p, c)
                d5 = _dot(ab, cp); d6 = _dot(ac, cp)
                if d6 >= 0.0 and d5 <= d6:
                    q = c
                else:
                    vb = d5 * d2 - d1 * d6
                    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
                        w = d2 / (d2 - d6)
                        q = (a[0] + ac[0] * w, a[1] + ac[1] * w, a[2] + ac[2] * w)
                    else:
                        va = d3 * d6 - d5 * d4
                        if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
                            w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
                            q = (b[0] + (c[0] - b[0]) * w, b[1] + (c[1] - b[1]) * w,
                                 b[2] + (c[2] - b[2]) * w)
                        else:
                            den = 1.0 / (va + vb + vc) if (va + vb + vc) else 0.0
                            v = vb * den; w = vc * den
                            q = (a[0] + ab[0] * v + ac[0] * w, a[1] + ab[1] * v + ac[1] * w,
                                 a[2] + ab[2] * v + ac[2] * w)
    d = _sub(p, q)
    return _dot(d, d)


def _bary(p, a, b, c):
    """Барицентрика проекции p на плоскость треугольника (без зажима: вне — продолжение)."""
    v0 = _sub(b, a); v1 = _sub(c, a); v2 = _sub(p, a)
    d00 = _dot(v0, v0); d01 = _dot(v0, v1); d11 = _dot(v1, v1)
    d20 = _dot(v2, v0); d21 = _dot(v2, v1)
    den = d00 * d11 - d01 * d01
    if den == 0.0:                                 # вырожденный — значение первого угла
        return 1.0, 0.0, 0.0
    v = (d11 * d20 - d01 * d21) / den
    w = (d00 * d21 - d01 * d20) / den
    return 1.0 - v - w, v, w


# ─────────────────────────────────────────────────────────────────────────────
# источник: треугольники с углами, грани, сетка
# ─────────────────────────────────────────────────────────────────────────────

class _Source:
    """Треугольники всех источников: вершины, значения углов по ключам, грань, нормаль грани."""

    def __init__(self, h, sources, keys, indexed=False):
        self.face_base = []
        self.tri_base = []
        self.tris = []            # (a, b, c, грань)
        self.vals = []            # [на треугольник: {ключ: (vа, vb, vc)}]
        self.face_n = []          # нормаль грани (сумма площадных нормалей её треугольников)
        self.face_tris = []       # грань → номера её треугольников
        self.face_src = []        # грань → (номер источника, грань в нём)
        for si, src in enumerate(sources):
            pos = src.positions
            idx = src.indices
            tc = len(idx) // 3
            h.stress()
            h.stress_amount(tc / 64.0)
            tf = src.tri_face
            fbase = len(self.face_n)
            self.face_base.append(fbase)
            self.tri_base.append(len(self.tris))
            h.charge(tc*(800+sum(160+96*c for c,_ in keys.values())))
            nf = (max(tf) + 1 if len(tf) else 0) if tf is not None else tc
            for lf in range(nf):
                self.face_n.append([0.0, 0.0, 0.0])
                self.face_tris.append([])
                self.face_src.append((si, lf))
            cols = {}
            for k, (comp, _tc) in keys.items():
                col = corner_column(src, k, h)     # ключ вершин — выражается углами без потерь
                if col is not None and col[0] != comp:
                    raise MalformedError("corner key %r: sources have different component counts" % k)
                cols[k] = col[1] if col is not None else None   # нет у источника — нули
            for t in range(tc):
                ia, ib, ic = idx[3 * t], idx[3 * t + 1], idx[3 * t + 2]
                a = (pos[3 * ia], pos[3 * ia + 1], pos[3 * ia + 2])
                b = (pos[3 * ib], pos[3 * ib + 1], pos[3 * ib + 2])
                c = (pos[3 * ic], pos[3 * ic + 1], pos[3 * ic + 2])
                f = fbase + (tf[t] if tf is not None else t)
                n = _cross(_sub(b, a), _sub(c, a))
                fn = self.face_n[f]
                fn[0] += n[0]; fn[1] += n[1]; fn[2] += n[2]
                self.face_tris[f].append(len(self.tris))
                self.tris.append((a, b, c, f))
                row = {}
                for k, (comp, _tc) in keys.items():
                    d = cols[k]
                    if d is None:
                        z = (0.0,) * comp
                        row[k] = (z, z, z)
                    else:
                        row[k] = tuple(tuple(d[(3 * t + j) * comp:(3 * t + j + 1) * comp]) for j in range(3))
                self.vals.append(row)
        if not indexed:
            self._grid(h)

    def _grid(self, h):
        n = len(self.tris)
        if n == 0:
            raise MalformedError("transfer_corners: the sources have no triangles")
        lo = [math.inf] * 3; hi = [-math.inf] * 3
        for a, b, c, _f in self.tris:
            for p in (a, b, c):
                for i in range(3):
                    if p[i] < lo[i]: lo[i] = p[i]
                    if p[i] > hi[i]: hi[i] = p[i]
        ext = max(hi[i] - lo[i] for i in range(3)) or 1.0
        self.cell = ext / max(1, int(round(n ** (1.0 / 3.0))))
        self.tol = ext * 1e-9                      # «равное расстояние» — в масштабе модели
        self.lo = lo
        self.cells = {}
        h.stress_amount(n / 64.0)
        for ti, (a, b, c, _f) in enumerate(self.tris):
            ka = self._key(a); kb = self._key(b); kc = self._key(c)
            r0 = [min(ka[i], kb[i], kc[i]) for i in range(3)]
            r1 = [max(ka[i], kb[i], kc[i]) for i in range(3)]
            span = (r1[0] - r0[0] + 1) * (r1[1] - r0[1] + 1) * (r1[2] - r0[2] + 1)
            h.stress_amount(span / 256.0)          # большой треугольник — честная цена клеток
            for x in range(r0[0], r1[0] + 1):
                for y in range(r0[1], r1[1] + 1):
                    for z in range(r0[2], r1[2] + 1):
                        self.cells.setdefault((x, y, z), []).append(ti)
        self.kmin = [min(k[i] for k in self.cells) for i in range(3)]
        self.kmax = [max(k[i] for k in self.cells) for i in range(3)]

    def _key(self, p):
        return tuple(int(math.floor((p[i] - self.lo[i]) / self.cell)) for i in range(3))

    def nearest_face(self, p, n):
        """Грань с треугольником, ближайшим к p; равные по расстоянию (в пределах допуска) — с
        плоскостью, ближе всего к параллельной n (|cos| больше: знак не важен — булеан
        разворачивает грани вычитаемого), затем меньший номер треугольника. Поиск кольцами
        клеток до гарантии (кольцо r дальше лучшего с допуском)."""
        k0 = self._key(p)
        nn = math.sqrt(_dot(n, n)) or 1.0
        cands = []                                 # (расстояние, треугольник)
        seen = set()
        r = 0
        rmax = max(max(abs(k0[i] - self.kmin[i]), abs(k0[i] - self.kmax[i])) for i in range(3))
        dmin = math.inf
        while r <= rmax:
            for x in range(k0[0] - r, k0[0] + r + 1):
                for y in range(k0[1] - r, k0[1] + r + 1):
                    for z in range(k0[2] - r, k0[2] + r + 1):
                        if max(abs(x - k0[0]), abs(y - k0[1]), abs(z - k0[2])) != r:
                            continue
                        for ti in self.cells.get((x, y, z), ()):
                            if ti in seen:
                                continue
                            seen.add(ti)
                            a, b, c, _f = self.tris[ti]
                            d = math.sqrt(_closest_dist2(p, a, b, c))
                            cands.append((d, ti))
                            if d < dmin:
                                dmin = d
            if dmin + self.tol <= r * self.cell:
                break
            r += 1
        best = None
        for d, ti in cands:
            if d > dmin + self.tol:
                continue
            fn = self.face_n[self.tris[ti][3]]
            cos = abs(_dot(fn, n)) / ((math.sqrt(_dot(fn, fn)) or 1.0) * nn)
            key = (-round(cos, 9), ti)
            if best is None or key < best:
                best = key
        return self.tris[best[1]][3]

    def face_points(self, f):
        """Множество вершин грани f (позиции) — для проверки «совпала бит-в-бит»."""
        out = set()
        for ti in self.face_tris[f]:
            a, b, c, _f = self.tris[ti]
            out.add(a); out.add(b); out.add(c)
        return out

    def edge_flag(self, f, a, b, triangle):
        """A discrete crease belongs to an edge, never to the interior of a patch."""
        candidates = self.face_tris[f] if triangle is None else (triangle,)
        for ti in candidates:
            pts = self.tris[ti]
            for j, value in enumerate(self.vals[ti]["sharp_edge"]):
                if not value[0]:
                    continue
                start, end = pts[j], pts[(j+1)%3]
                if _on_segment(a,start,end) and _on_segment(b,start,end):
                    return value
        return (0,)

    def value(self, f, p, key, triangle=None):
        """Значение ключа поля грани f в точке p (АРХ §22.7а)."""
        tris = self.face_tris[f] if triangle is None else [triangle]
        for ti in tris:                            # совпадение с вершиной грани — значение как есть
            a, b, c, _f = self.tris[ti]
            for j, q in enumerate((a, b, c)):
                if q == p:
                    return self.vals[ti][key][j]
        best = None
        for ti in tris:
            a, b, c, _f = self.tris[ti]
            d = _closest_dist2(p, a, b, c)
            if best is None or d < best[0]:
                best = (d, ti)
        a, b, c, _f = self.tris[best[1]]
        wa, wb, wc = _bary(p, a, b, c)
        va, vb, vc = self.vals[best[1]][key]
        return tuple(x * wa + y * wb + z * wc for x, y, z in zip(va, vb, vc))


def _on_segment(point, start, end):
    direction = _sub(end,start)
    axis = max(range(3),key=lambda j: abs(direction[j]))
    if direction[axis] == 0:
        return False
    t = (point[axis]-start[axis])/direction[axis]
    if not 0 <= t <= 1:
        return False
    # Each clipped endpoint has passed through one float32 rounding.
    delta = abs(point[axis]/direction[axis])*2**-23
    return all(abs(point[j]-start[j]-t*direction[j]) <=
               abs(direction[j])*delta + abs(point[j])*2**-23 for j in range(3))


def _merge_column(keys, key, width, code):
    """Choose one lossless storage type for all source columns of a property."""
    other_width, other = keys.setdefault(key,(width,code))
    if width != other_width:
        raise MalformedError("attribute %r: sources have different component counts" % key)
    if other == code:
        return
    if "list" in (other,code) or (other in "fd") != (code in "fd"):
        raise MalformedError("attribute %r: incompatible types %s and %s" % (key,other,code))
    if code in "fd":
        common = "d"
    else:
        common = "Q" if other.isupper() and code.isupper() else "q"
    keys[key] = (width,common)


def _corner_keys(sources, include_vertices=False):
    """Collect all fields, preserving the wider storage across source meshes."""
    keys = {}
    for src in sources:
        cols = dict(src.channels) if include_vertices else {}
        cols.update(src.corners.columns())
        for k, (comp, d) in cols.items():
            if include_vertices and k == "tangent":
                continue
            code = d.typecode if isinstance(d, _array.array) else "d"
            _merge_column(keys,k,comp,code)
    return keys


def transfer_corners(h, sources, dst, *, parents=None, reverse=False):
    """Перенести ключи углов источников (Mesh/PolyMesh) на пересобранный `dst` (PolyMesh или
    Mesh) по геометрии (АРХ §22.7а). Ключи, уже имеющиеся у `dst`, не трогаются. → dst (таблица
    углов дополнена на месте)."""
    h = _builder_h(h)
    h.stress()
    keys = {k: c for k, c in _corner_keys(sources, parents is not None).items() if k not in dst.corners.keys()}
    if not keys:
        return dst
    clash = set(keys) & set(dst.channels)
    if clash:
        raise MalformedError("transfer_corners: the result has vertex keys %s" % sorted(clash))
    src = _Source(h, sources, keys, parents is not None)
    pos = dst.positions
    faces = _dst_faces(dst)                        # [(строки углов, вершины)]
    rows = len(dst.corners)
    out = {k: h.alloc_array(tc, rows*c, 0) for k, (c, tc) in keys.items()}
    h.stress_amount(rows * len(keys) / 64.0)
    for row, (crow, verts) in enumerate(faces):
        h.stress()
        pts = [(pos[3*v], pos[3*v+1], pos[3*v+2]) for v in verts]
        triangle, flip = None, False
        if parents is not None:
            side, face, tri, _ = parents[row]
            f = src.face_base[side] + face
            triangle = None if tri is None else src.tri_base[side] + tri
            flip = reverse and side == 1
        else:
            cen = tuple(sum(p[i] for p in pts) / len(pts) for i in range(3))
            nv = _newell_normal([Vec3(*q) for q in pts])
            f = src.nearest_face(cen, (nv.x, nv.y, nv.z))
        steps = len(src.face_tris[f]) if triangle is None else 1
        h.stress_amount(steps*len(pts)*len(keys)/16)
        for j, (r, p) in enumerate(zip(crow, pts)):
            for k, (comp, tc) in keys.items():
                if k == "sharp_edge":
                    if comp != 1:
                        raise MalformedError("sharp_edge needs one flag per edge")
                    val = src.edge_flag(f,p,pts[(j+1)%len(pts)],triangle)
                else:
                    val = src.value(f, p, k, triangle)
                if k == "normal":
                    length = math.hypot(*val) or 1.0
                    val = tuple((-x if flip else x)/length for x in val)
                d = out[k]
                for i in range(comp):
                    x = val[i]
                    if tc not in "fd":
                        if not math.isclose(x, round(x), abs_tol=1e-7):
                            raise MalformedError("cannot interpolate discrete corner attribute %r" % k)
                        x = round(x)
                    try:
                        d[r*comp+i] = x
                    except OverflowError as exc:
                        raise MalformedError("corner attribute %r cannot be stored losslessly" % k) from exc
    for k, (c, _tc) in keys.items():
        dst.corners.add(k, out[k], c)
    return dst


def _area(pts):
    """Площадь многоугольника (половина длины вектора Ньюэлла)."""
    nx = ny = nz = 0.0
    k = len(pts)
    for i in range(k):
        a = pts[i]; b = pts[(i + 1) % k]
        nx += (a[1] - b[1]) * (a[2] + b[2]); ny += (a[2] - b[2]) * (a[0] + b[0])
        nz += (a[0] - b[0]) * (a[1] + b[1])
    return 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)


def transfer_faces(h, sources, dst, *, parents=None):
    """Перенести идентичность и колонки граней источников (Mesh/PolyMesh) на пересобранный
    PolyMesh `dst` по геометрии (АРХ §23.2): родитель грани — ближайшая грань источников.
    `debug_id`: совпавшая бит-в-бит грань — id родителя; иначе у родителя наследует бо́льший по
    площади потомок (ровня — меньший номер), прочие — `child_face_id(родитель, k)` с `born_from`.
    Id источника номер ≥ 1 солятся его номером. Прочие колонки — строкой родителя (у источника
    без колонки — нули / None). Колонки граней `dst`, кроме material_id, заменяются. → dst."""
    h = _builder_h(h)
    h.stress()
    if not isinstance(dst, PolyMesh):
        raise MalformedError("transfer_faces: the result is a PolyMesh")
    src = _Source(h, sources, {}, parents is not None)
    tabs = [s.faces for s in sources]
    sids = []
    for si, s in enumerate(sources):
        fid = face_ids(s)
        sids.append(list(fid) if si == 0 else [salted_face_id(si, v) for v in fid])
    keys = {}                                          # ключ → (компоненты, list|код массива)
    for t in tabs:
        for k, (comp, data) in t.columns().items():
            if k in ("material_id", "debug_id", BORN_FROM):
                continue
            kind = "list" if isinstance(data, list) else data.typecode
            _merge_column(keys,k,comp,kind)
    pos = dst.positions
    nf = dst.face_count
    h.stress_amount(nf / 16.0)
    h.charge(nf * (64 + 32 * len(keys)))
    parent = []; ident = []; area = []
    for f in range(nf):
        h.stress()
        vs = dst.face_vertices(f)
        pts = [(pos[3 * v], pos[3 * v + 1], pos[3 * v + 2]) for v in vs]
        if parents is None:
            cen = tuple(sum(p[i] for p in pts) / len(pts) for i in range(3))
            nv = _newell_normal([Vec3(*q) for q in pts])
            g = src.nearest_face(cen, (nv.x, nv.y, nv.z))
        else:
            side, face, _, _ = parents[f]
            g = src.face_base[side] + face
            material = tabs[side].column("material_id")
            dst.f_material[f] = material[1][face] if material else 0
        parent.append(g)
        ident.append(set(pts) == src.face_points(g))
        area.append(_area(pts))

    def pid(g):
        si, lf = src.face_src[g]
        return sids[si][lf]

    new = [None] * nf
    born = _array.array("q", bytes(8 * nf))
    claimed = set()
    for f in range(nf):                                # совпавшие бит-в-бит — id родителя
        g = parent[f]
        if ident[f] and g not in claimed:
            new[f] = pid(g); claimed.add(g)
    groups = {}
    for f in range(nf):
        if new[f] is None:
            groups.setdefault(parent[f], []).append(f)
    for g in sorted(groups):
        fs = groups[g]
        if g not in claimed:                           # бо́льший по площади наследует
            best = max(fs, key=lambda f: (area[f], -f))
            new[best] = pid(g); claimed.add(g)
        k = 0
        for f in fs:
            if new[f] is None:
                k += 1
                new[f] = child_face_id(pid(g), k)
                born[f] = pid(g)
    for f in range(nf):                                # унаследованный id — и родословная родителя
        if not born[f]:
            si, lf = src.face_src[parent[f]]
            c = tabs[si].column(BORN_FROM)
            if c is not None and new[f] == pid(parent[f]):
                born[f] = c[1][lf]
    cols = {"debug_id": (1, _array.array("q", new)), BORN_FROM: (1, born)}
    for k, (comp, kind) in keys.items():
        data = [] if kind == "list" else _array.array(kind)
        for f in range(nf):
            si, lf = src.face_src[parent[f]]
            c = tabs[si].column(k)
            if kind == "list":
                data.append(c[1][lf] if c is not None else None)
            elif c is not None:
                values = c[1][lf * comp:(lf + 1) * comp]
                try:
                    data.extend(values if values.typecode == kind else tuple(values))
                except OverflowError as exc:
                    raise MalformedError("face attribute %r cannot be stored losslessly" % k) from exc
            else:
                data.extend((0,) * comp)
        cols[k] = (comp, data)
    dst._adopt_face_cols(cols)
    return dst


def _dst_faces(dst):
    """Грани результата: (строки таблицы углов, вершины) — у PolyMesh полурёбра грани, у Mesh
    треугольник."""
    if hasattr(dst, "face_halfedges"):
        out = []
        for f in range(dst.face_count):
            hs = dst.face_halfedges(f)
            out.append((hs, [dst.he_vertex[e] for e in hs]))
        return out
    idx = dst.indices
    return [((3 * t, 3 * t + 1, 3 * t + 2), (idx[3 * t], idx[3 * t + 1], idx[3 * t + 2]))
            for t in range(dst.triangle_count)]
