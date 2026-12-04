# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.proximity — геометрические запросы между узлами сцены (АРХ_МЕРЫ_И_СМЫСЛ §4, ТЗ С2).

Один модуль на всех потребителей: проверку сцены (`scene.check`), меры и зазоры (`Scene.measure`,
`Scene.gap`, `Scene.contacts`), сверку реестра имён (`scene.names` — подписи и меры граней) и
`diag.mesh_stats`. Здесь — только ДАННЫЕ: числа, точки, номера граней; имена, цвета и текст делают
вызывающие (`scene.names`, конвертер текста).

  digest(...)        — один обход треугольников: рёбра по позициям (граница, не-многообразие), объём,
                       площадь, габарит, накопители граней (нормаль, центр, площадь);
  Part               — узел в мире: треугольники, грань каждого треугольника, сетка, погрешность поверхности;
  distance(A, B)     — честное наименьшее расстояние (без отсечки по допуску) с точками и местом точки
                       на каждой стороне (грань / ребро / вершина сетки — номерами граней);
  relate(A, B, band) — вид отношения: separate / touching (point / edge / face) / intersecting / inside.
"""
import math

from ..core.errors import MalformedError
from ..core.linalg import _seg_seg_closest as _seg_seg
from ..mesh.faceid import face_ids
from .entity import is_geometry

_INF = float("inf")


# ——— векторы ————————————————————————————————————————————————————————————————————
def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def _dist2(a, b):
    d = _sub(a, b)
    return _dot(d, d)


# ——— один обход треугольников ——————————————————————————————————————————————————————
class Digest:
    """Итог обхода треугольников: рёбра по позициям, объём, площадь, габарит; по граням — Σ нормалей,
    Σ центр·площадь, площадь (подписи граней реестра и грани нулевой площади)."""
    __slots__ = ("tris", "edges", "boundary", "nonmanifold", "volume", "area", "box", "faces", "tjunctions")

    @property
    def closed(self):
        return self.tris > 0 and self.boundary == 0 and self.nonmanifold == 0

    @property
    def diag(self):
        b = self.box
        return math.sqrt(sum((b[i + 3] - b[i]) ** 2 for i in range(3))) if b is not None else 0.0


def digest(positions, indices, tri_face, nfaces, h, per_face=True):
    """Обход треугольников (плоские массивы xyz и тройки индексов; `tri_face` — грань треугольника или
    None — грань = треугольник). Рёбра — по ПОЗИЦИЯМ (вершины расщеплены по нормалям и швам: по
    индексам замкнутый куб выглядел бы дырявым). Непарные швы сверяются на сетке 1e-7 габарита."""
    h.stress()
    n = len(indices) // 3
    h.stress_amount(n / 32.0)
    h.charge(n * 160 + (nfaces * 120 if per_face else 0))
    d = Digest()
    d.tris = n
    P = positions
    if n == 0:
        d.edges = d.boundary = d.nonmanifold = d.tjunctions = 0
        d.volume = d.area = 0.0
        d.box = None
        d.faces = [] if per_face else None
        return d
    xs = P[0::3]; ys = P[1::3]; zs = P[2::3]
    d.box = (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))
    q = 1e7 / (d.diag or 1.0)
    cnt = {}
    vol = 0.0
    area = 0.0
    acc = [[0.0] * 7 for _ in range(nfaces)] if per_face else None
    for t in range(n):
        ia = indices[3 * t] * 3; ib = indices[3 * t + 1] * 3; ic = indices[3 * t + 2] * 3
        a = (P[ia], P[ia + 1], P[ia + 2]); b = (P[ib], P[ib + 1], P[ib + 2]); c = (P[ic], P[ic + 1], P[ic + 2])
        for u, v in ((a, b), (b, c), (c, a)):
            if u != v:
                k = (u, v) if u < v else (v, u)
                cnt[k] = cnt.get(k, 0) + 1
        vol += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
                + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6.0
        nrm = _cross(_sub(b, a), _sub(c, a))
        ar = 0.5 * math.sqrt(_dot(nrm, nrm))
        area += ar
        if per_face:
            f = tri_face[t] if tri_face is not None else t
            s = acc[f]
            s[0] += nrm[0]; s[1] += nrm[1]; s[2] += nrm[2]
            s[3] += ar * (a[0] + b[0] + c[0]) / 3.0
            s[4] += ar * (a[1] + b[1] + c[1]) / 3.0
            s[5] += ar * (a[2] + b[2] + c[2]) / 3.0
            s[6] += ar
    # Exact position pairs already join UV/normal splits. Only fall back to
    # the tolerance grid when the boundaries actually need seam matching.
    if any(v & 1 for v in cnt.values()):
        h.stress_amount(len(cnt) / 32.0)
        temporary = h.charge(len(cnt) * 256)
        try:
            rounded = {}
            for (u, v), count in cnt.items():
                a = tuple(round(x * q) for x in u)
                b = tuple(round(x * q) for x in v)
                if a != b:
                    edge = (a, b) if a < b else (b, a)
                    rounded[edge] = rounded.get(edge, 0) + count
            cnt = rounded
        finally:
            h.release(temporary)
    d.edges = len(cnt)
    # нечётное число треугольников у ребра — один «лишний» край (1 — свободное, 3 — два своих + край Т-стыка)
    free = [k for k, v in cnt.items() if v & 1]
    holes, covered = _uncovered(free, h)
    d.boundary = holes
    d.tjunctions = len(covered)
    d.nonmanifold = sum(1 for k, v in cnt.items() if v > 2 and not (v == 3 and k in covered))
    d.volume = vol
    d.area = area
    d.faces = acc
    return d


_TJ_MAX = 4096


def _uncovered(free, h):
    """→ (сколько свободных рёбер — настоящие дыры, множество покрытых). Свободное ребро, целиком
    покрытое коллинеарными свободными рёбрами с другой стороны (Т-стык: длинное ребро одной грани против
    двух коротких соседней — так режет булеан), — шов без щели: поверхность замкнута, объём верен.
    Целые числа квантования; допуск — 2 кванта. Больше `_TJ_MAX` свободных — без разбора (как есть)."""
    n = len(free)
    covered = set()
    if n == 0 or n > _TJ_MAX:
        return n, covered
    h.stress_amount(n * n / 4096.0)
    holes = 0
    for i, (u, v) in enumerate(free):
        d = (v[0] - u[0], v[1] - u[1], v[2] - u[2])
        L2 = d[0] * d[0] + d[1] * d[1] + d[2] * d[2]
        if L2 == 0:
            continue
        tol2 = 4 * L2                                     # |d × w|² ≤ (2 кванта · |d|)²
        spans = []
        for j, (w, z) in enumerate(free):
            if j == i:
                continue
            ok = True
            ts = []
            for p in (w, z):
                r = (p[0] - u[0], p[1] - u[1], p[2] - u[2])
                c = (d[1] * r[2] - d[2] * r[1], d[2] * r[0] - d[0] * r[2], d[0] * r[1] - d[1] * r[0])
                if c[0] * c[0] + c[1] * c[1] + c[2] * c[2] > tol2:
                    ok = False
                    break
                ts.append((d[0] * r[0] + d[1] * r[1] + d[2] * r[2]) / float(L2))
            if ok:
                spans.append((min(ts), max(ts)))
        if not spans:
            holes += 1
            continue
        spans.sort()
        eps = 2.0 / math.sqrt(L2)
        reach = 0.0
        for a, b in spans:
            if a > reach + eps:
                break
            reach = max(reach, b)
        if reach < 1.0 - eps:
            holes += 1
        else:
            covered.add((u, v))
    return holes, covered


def face_signature(s):
    """Накопитель грани digest → подпись (единичная нормаль, центр, площадь) — та, что сверяет реестр."""
    L = math.sqrt(s[0] * s[0] + s[1] * s[1] + s[2] * s[2]) or 1.0
    ar = s[6] or 1.0
    return ((s[0] / L, s[1] / L, s[2] / L), (s[3] / ar, s[4] / ar, s[5] / ar), s[6])


def zero_area_faces(dg, rel=1e-12):
    """Номера граней с площадью ≤ rel·габарит² (вырожденные)."""
    lim = rel * (dg.diag ** 2 or 1.0)
    return [f for f, s in enumerate(dg.faces or ()) if s[6] <= lim]


# ——— узел в мире ———————————————————————————————————————————————————————————————————
def expected_closed(payload):
    """Ждём ли замкнутую поверхность: генератор объявил `closed`; CAD-тело — да; стек — по базе;
    сырой меш — неизвестно (None)."""
    if hasattr(payload, "stack") and hasattr(payload, "base"):
        if type(payload).__name__ == "CADBody":
            return True
        return expected_closed(payload.base)
    return getattr(type(payload), "closed", None)


class Part:
    """Узел в мире: треугольники (тройки точек), грань каждого треугольника (номер строки таблицы граней
    рендер-меша), локальные id граней, габарит, сетка, погрешность поверхности начинки."""
    __slots__ = ("node", "name", "tris", "tri_face", "lids", "faces", "box", "diag", "closed", "error", "dg", "_grid",
                 "_adj", "closed_ok", "boundary", "edges", "volume")

    def __init__(self, node, tris, tri_face, lids, closed, error, dg, faces=None):
        self.node = node
        self.faces = faces
        self.name = node.name
        self.tris = tris
        self.tri_face = tri_face
        self.lids = lids
        self.closed = closed
        self.error = error
        self.dg = dg
        b = dg.box
        self.box = b
        self.diag = dg.diag
        self.boundary = dg.boundary
        self.edges = dg.edges
        self.volume = dg.volume
        self.closed_ok = dg.closed
        self._grid = None
        self._adj = None

    def grid(self):
        if self._grid is None:
            self._grid = _Grid(self.tris, self.box)
        return self._grid

    def face_of(self, t):
        return self.tri_face[t] if self.tri_face is not None else t

    def _adjacency(self):
        """Позиция вершины → грани; ребро по позициям → грани (место точки: грань / ребро / вершина)."""
        if self._adj is None:
            q = 1e7 / (self.diag or 1.0)
            vf = {}
            ef = {}
            for t, tri in enumerate(self.tris):
                f = self.face_of(t)
                ks = [(round(p[0] * q), round(p[1] * q), round(p[2] * q)) for p in tri]
                for i in range(3):
                    vf.setdefault(ks[i], set()).add(f)
                    a, b = ks[i], ks[(i + 1) % 3]
                    if a != b:
                        ef.setdefault((a, b) if a < b else (b, a), set()).add(f)
            self._adj = (q, vf, ef)
        return self._adj

    def site(self, t, p, eps):
        """Где лежит точка p треугольника t: ("face", (f,)) | ("edge", (f1, f2)) | ("vertex", (f1, f2, f3, …)).
        Ребро и вершина — только на стыке РАЗНЫХ граней; ребро триангуляции внутри грани — грань."""
        q, vf, ef = self._adjacency()
        tri = self.tris[t]
        f0 = self.face_of(t)
        ks = [(round(v[0] * q), round(v[1] * q), round(v[2] * q)) for v in tri]
        e2 = eps * eps
        for i in range(3):
            if _dist2(p, tri[i]) <= e2:
                fs = sorted(vf.get(ks[i], {f0}))
                if len(fs) >= 3:
                    return "vertex", tuple(fs)
                if len(fs) == 2:
                    return "edge", tuple(fs)
                return "face", (f0,)
        for i in range(3):
            a, b = tri[i], tri[(i + 1) % 3]
            ab = _sub(b, a)
            L = _dot(ab, ab)
            if L <= 0.0:
                continue
            s = max(0.0, min(1.0, _dot(_sub(p, a), ab) / L))
            if _dist2(p, _lerp(a, b, s)) <= e2:
                ka, kb = ks[i], ks[(i + 1) % 3]
                fs = sorted(ef.get((ka, kb) if ka < kb else (kb, ka), {f0}))
                if len(fs) >= 2:
                    return "edge", tuple(fs[:2])
                return "face", (f0,)
        return "face", (f0,)


def surface_error(payload):
    """Погрешность поверхности начинки относительно её настоящей формы (АРХ §9 п.1): у CAD — прогиб хорды
    тесселяции; у мешей и генераторов — 0 (сетка и есть форма)."""
    fn = getattr(payload, "surface_error", None)
    if fn is None:
        return 0.0
    try:
        e = float(fn())
    except (TypeError, ValueError):
        return 0.0
    return e if e == e and 0.0 <= e < _INF else 0.0


def world_part(node, h):
    """Часть узла в мире (или None — нет геометрии или треугольников)."""
    pl = node.payload
    if pl is None or not is_geometry(pl):
        return None
    return mesh_part(node, pl.render_mesh(h), node.world_matrix(), expected_closed(pl), surface_error(pl), h)


def mesh_part(node, rm, W, closed, error, h):
    """Часть по рендер-мешу `rm` в мире матрицей `W` (узел — для имени и ссылок; `closed` — ждём ли
    замкнутую; `error` — погрешность поверхности в координатах меша). Её же строит `world_part`;
    отдельно — инструмент фичи (ТЗ С7: тело-операнд в координатах тела)."""
    P = rm.positions; I = rm.indices
    n = rm.triangle_count
    h.stress()
    h.stress_amount(n / 32.0)
    h.charge(n * 400)
    if not n:
        return None
    wp = [W.transform_point(P[3 * i], P[3 * i + 1], P[3 * i + 2]) for i in range(len(P) // 3)]
    tris = [(wp[I[3 * t]], wp[I[3 * t + 1]], wp[I[3 * t + 2]]) for t in range(n)]
    flat = [c for p in wp for c in p]
    tf = rm.tri_face
    dg = digest(flat, I, tf, len(rm.faces) if tf is not None else n, h, per_face=True)
    lids = list(face_ids(rm)) if tf is not None else list(range(n))
    # погрешность — в мировых единицах: масштаб узла растягивает и прогиб хорды
    sx = math.sqrt(sum(W.transform_dir(1.0, 0.0, 0.0)[i] ** 2 for i in range(3)))
    sy = math.sqrt(sum(W.transform_dir(0.0, 1.0, 0.0)[i] ** 2 for i in range(3)))
    sz = math.sqrt(sum(W.transform_dir(0.0, 0.0, 1.0)[i] ** 2 for i in range(3)))
    return Part(node, tris, tf, lids, closed, error * max(sx, sy, sz), dg, rm.faces)


def world_parts(scene, h):
    """Части всех узлов с геометрией (те же источники, что у пакета рендера)."""
    out = []
    for nd in scene.iter_nodes():
        p = world_part(nd, h)
        if p is not None:
            out.append(p)
    return out


def scene_size(parts):
    """Диагональ общего габарита частей (0 — частей нет)."""
    if not parts:
        return 0.0
    lo = [min(p.box[i] for p in parts) for i in range(3)]
    hi = [max(p.box[i + 3] for p in parts) for i in range(3)]
    return math.sqrt(sum((hi[i] - lo[i]) ** 2 for i in range(3)))


# ——— сетка ———————————————————————————————————————————————————————————————————————
class _Grid:
    """Равномерная сетка треугольников части: запрос по габариту → номера кандидатов."""
    __slots__ = ("lo", "cell", "cells", "kmin", "kmax")

    def __init__(self, tris, box):
        n = max(1, len(tris))
        ext = max(box[3] - box[0], box[4] - box[1], box[5] - box[2]) or 1.0
        self.lo = box[:3]
        self.cell = ext / max(1, int(round(n ** (1.0 / 3.0))))
        self.cells = {}
        for i, t in enumerate(tris):
            for key in self._range(_tri_box(t)):
                self.cells.setdefault(key, []).append(i)
        ks = list(self.cells) or [(0, 0, 0)]
        self.kmin = [min(k[i] for k in ks) for i in range(3)]
        self.kmax = [max(k[i] for k in ks) for i in range(3)]

    def _span(self, bx):
        lo = self.lo; cs = self.cell
        return ([int(math.floor((bx[k] - lo[k]) / cs)) for k in range(3)],
                [int(math.floor((bx[k + 3] - lo[k]) / cs)) for k in range(3)])

    def _range(self, bx):
        i0, i1 = self._span(bx)
        for x in range(i0[0], i1[0] + 1):
            for y in range(i0[1], i1[1] + 1):
                for z in range(i0[2], i1[2] + 1):
                    yield (x, y, z)

    def query(self, bx):
        """Кандидаты в габарите `bx`; запрос шире сетки зажат её ячейками (пустота не перебирается)."""
        out = set()
        i0, i1 = self._span(bx)
        i0 = [max(i0[k], self.kmin[k]) for k in range(3)]
        i1 = [min(i1[k], self.kmax[k]) for k in range(3)]
        if any(i0[k] > i1[k] for k in range(3)):
            return out
        span = (i1[0] - i0[0] + 1) * (i1[1] - i0[1] + 1) * (i1[2] - i0[2] + 1)
        if span > len(self.cells):
            for key, lst in self.cells.items():
                if all(i0[k] <= key[k] <= i1[k] for k in range(3)):
                    out.update(lst)
            return out
        for x in range(i0[0], i1[0] + 1):
            for y in range(i0[1], i1[1] + 1):
                for z in range(i0[2], i1[2] + 1):
                    out.update(self.cells.get((x, y, z), ()))
        return out


def _tri_box(t, pad=0.0):
    a, b, c = t
    return (min(a[0], b[0], c[0]) - pad, min(a[1], b[1], c[1]) - pad, min(a[2], b[2], c[2]) - pad,
            max(a[0], b[0], c[0]) + pad, max(a[1], b[1], c[1]) + pad, max(a[2], b[2], c[2]) + pad)


def box_gap(a, b):
    dx = max(0.0, max(a[0], b[0]) - min(a[3], b[3]))
    dy = max(0.0, max(a[1], b[1]) - min(a[4], b[4]))
    dz = max(0.0, max(a[2], b[2]) - min(a[5], b[5]))
    return math.sqrt(dx * dx + dy * dy + dz * dz)


# ——— примитивы расстояния ——————————————————————————————————————————————————————————
def closest_on_tri(p, a, b, c):
    """Ближайшая к p точка треугольника, в том числе вырожденного в отрезок или точку."""
    ab = _sub(b, a); ac = _sub(c, a); ap = _sub(p, a)
    d1 = _dot(ab, ap); d2 = _dot(ac, ap)
    if d1 <= 0 and d2 <= 0:
        return a
    bp = _sub(p, b); d3 = _dot(ab, bp); d4 = _dot(ac, bp)
    if d3 >= 0 and d4 <= d3:
        return b
    # Компоненты векторного произведения проверяем по очереди в горячем цикле.
    if (ab[0] * ac[1] - ab[1] * ac[0] == 0.0
            and ab[0] * ac[2] - ab[2] * ac[0] == 0.0
            and ab[1] * ac[2] - ab[2] * ac[1] == 0.0):
        # Выпуклая оболочка коллинеарных вершин — самое длинное ребро.
        start, end = max(((a, b), (a, c), (b, c)), key=lambda edge: _dist2(*edge))
        return _seg_seg(p, p, start, end)[1]
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        v = d1 / (d1 - d3)
        return (a[0] + v * ab[0], a[1] + v * ab[1], a[2] + v * ab[2])
    cp = _sub(p, c); d5 = _dot(ab, cp); d6 = _dot(ac, cp)
    if d6 >= 0 and d5 <= d6:
        return c
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        w = d2 / (d2 - d6)
        return (a[0] + w * ac[0], a[1] + w * ac[1], a[2] + w * ac[2])
    va = d3 * d6 - d5 * d4
    if va <= 0 and (d4 - d3) >= 0 and (d5 - d6) >= 0:
        bc = _sub(c, b)
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        return (b[0] + w * bc[0], b[1] + w * bc[1], b[2] + w * bc[2])
    den = 1.0 / (va + vb + vc)
    v = vb * den; w = vc * den
    return (a[0] + ab[0] * v + ac[0] * w, a[1] + ab[1] * v + ac[1] * w, a[2] + ab[2] * v + ac[2] * w)


def seg_tri(p, q, a, b, c):
    """Пересекает ли отрезок p→q треугольник; точка пересечения или None (Möller–Trumbore для отрезка)."""
    d = _sub(q, p)
    e1 = _sub(b, a); e2 = _sub(c, a)
    s = _cross(d, e2)
    det = _dot(e1, s)
    if abs(det) < 1e-18:
        return None
    inv = 1.0 / det
    t0 = _sub(p, a)
    u = _dot(t0, s) * inv
    if u < 0.0 or u > 1.0:
        return None
    qv = _cross(t0, e1)
    v = _dot(d, qv) * inv
    if v < 0.0 or u + v > 1.0:
        return None
    t = _dot(e2, qv) * inv
    return _lerp(p, q, t) if 0.0 <= t <= 1.0 else None


def _tri_tri(s, t):
    """Наименьшее расстояние двух непересекающихся треугольников: вершина–треугольник в обе стороны и
    ребро–ребро. → (d², точка на s, точка на t)."""
    best = (_INF, None, None)
    for p in s:
        q = closest_on_tri(p, *t)
        d2 = _dist2(p, q)
        if d2 < best[0]:
            best = (d2, p, q)
    for p in t:
        q = closest_on_tri(p, *s)
        d2 = _dist2(p, q)
        if d2 < best[0]:
            best = (d2, q, p)
    for i in range(3):
        for j in range(3):
            x, y = _seg_seg(s[i], s[(i + 1) % 3], t[j], t[(j + 1) % 3])
            d2 = _dist2(x, y)
            if d2 < best[0]:
                best = (d2, x, y)
    return best


# ——— пересечение, «внутри» ————————————————————————————————————————————————————————————
def crossings(A, B, h, limit=None):
    """Где рёбра одной части пронзают треугольники другой: [(точка, треугольник A, треугольник B)]
    (не больше `limit`; None — все)."""
    out = []
    for X, Y, flip in ((A, B, False), (B, A, True)):
        g = Y.grid()
        for i, t in enumerate(X.tris):
            h.stress()
            cand = g.query(_tri_box(t))
            if not cand:
                continue
            for (p, q) in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
                for j in cand:
                    x = seg_tri(p, q, *Y.tris[j])
                    if x is not None:
                        out.append((x, j, i) if flip else (x, i, j))
                        if limit is not None and len(out) >= limit:
                            return out
    return out


def intersects(A, B, h):
    """Пересекаются ли поверхности частей (ребро одной пронзает треугольник другой)."""
    if box_gap(A.box, B.box) > 0.0:
        return False
    return bool(crossings(A, B, h, limit=1))


_RAY = (1.0, 0.0003127, 0.0007219)                     # «некруглое» направление луча чётности


def inside(p, part):
    """Точка В ВЕЩЕСТВЕ замкнутой части: чётность пересечений луча, обращённая у вывернутой (объём < 0)."""
    far = (p[0] + _RAY[0] * (part.diag * 4 + abs(part.box[3] - p[0]) + 1.0), p[1] + _RAY[1], p[2] + _RAY[2])
    bx = (min(p[0], far[0]), min(p[1], far[1]), min(p[2], far[2]), max(p[0], far[0]), max(p[1], far[1]), max(p[2], far[2]))
    n = 0
    for j in part.grid().query(bx):
        if seg_tri(p, far, *part.tris[j]) is not None:
            n += 1
    return (n % 2 == 1) != (part.volume < 0)


# ——— расстояние ————————————————————————————————————————————————————————————————————
class Nearest:
    """Ближайшая пара точек двух частей: расстояние, точки, треугольники (номера в своих частях)."""
    __slots__ = ("distance", "pa", "pb", "ta", "tb")

    def __init__(self, distance, pa, pb, ta, tb):
        self.distance = distance
        self.pa = pa
        self.pb = pb
        self.ta = ta
        self.tb = tb


def distance(A, B, h, representative=True):
    """Честное наименьшее расстояние поверхностей частей (без отсечки по допуску); пересекающиеся
    поверхности — 0 (точки — первая найденная точка пересечения). → Nearest. `representative=False` —
    без поиска представительной пары (выбор ближайшего из многих: пару уточняют у победителя —
    `representative_pair`)."""
    h.stress()
    xs = crossings(A, B, h, limit=1) if box_gap(A.box, B.box) <= 0.0 else []
    if xs:
        p, i, j = xs[0]
        nr = Nearest(0.0, p, p, i, j)
        return _representative(A, B, nr, h) if representative else nr
    # верхняя оценка: от вершины A, ближайшей к центру габарита B, — до ближайшей вершины B
    cb = tuple(0.5 * (B.box[i] + B.box[i + 3]) for i in range(3))
    va = min((v for t in A.tris for v in t), key=lambda v: _dist2(v, cb))
    vb = min((v for t in B.tris for v in t), key=lambda v: _dist2(v, va))
    ub = math.sqrt(_dist2(va, vb))
    best = (ub * ub * (1.0 + 1e-9) + 1e-300, va, vb, None, None)   # чуть выше — пара треугольников его заменит
    # мелкая часть — снаружи цикла, крупная — сеткой
    X, Y, flip = (A, B, False) if len(A.tris) <= len(B.tris) else (B, A, True)
    g = Y.grid()
    h.stress_amount(len(X.tris) / 16.0)
    # треугольники X — от ближних к габариту Y: дальше текущего лучшего — конец перебора
    order = sorted(range(len(X.tris)), key=lambda i: box_gap(_tri_box(X.tris[i]), Y.box))
    for i in order:
        t = X.tris[i]
        r = math.sqrt(best[0])
        if box_gap(_tri_box(t), Y.box) > r:
            break
        h.stress()
        tbx = _tri_box(t)
        cand = sorted(g.query(_tri_box(t, r)), key=lambda j: box_gap(tbx, _tri_box(Y.tris[j])))
        for j in cand:
            if box_gap(tbx, _tri_box(Y.tris[j])) ** 2 > best[0]:
                break
            d2, p, q = _tri_tri(t, Y.tris[j])
            if d2 < best[0]:
                best = (d2, p, q, i, j)
    d2, p, q, i, j = best
    if flip:
        p, q, i, j = q, p, j, i
    nr = Nearest(math.sqrt(d2), p, q, i, j)
    return _representative(A, B, nr, h) if representative else nr


def _closest_in(part, p, h, r0):
    """Ближайшая к p точка поверхности части (окно сетки растёт) → (точка, треугольник)."""
    r = max(r0, part.diag * 1e-6, 1e-300)
    g = part.grid()
    while True:
        h.stress()
        best = (_INF, None, None)
        for j in g.query((p[0] - r, p[1] - r, p[2] - r, p[0] + r, p[1] + r, p[2] + r)):
            q = closest_on_tri(p, *part.tris[j])
            d2 = _dist2(p, q)
            if d2 < best[0]:
                best = (d2, q, j)
        if best[1] is not None and math.sqrt(best[0]) <= r:
            return best[1], best[2]
        if r > 4.0 * part.diag + box_gap((p[0], p[1], p[2]) * 2, part.box):
            return best[1], best[2]
        r *= 2.0


def representative_pair(A, B, near, h):
    """Уточнить пару ближайшего сближения `distance(..., representative=False)` — до представительной."""
    return _representative(A, B, near, h)


def _representative(A, B, near, h):
    """Представительная пара точек ближайшего сближения: центр множества точек, на которых расстояние
    достигается (грани параллельны — середина площадки, ребро — середина ребра, угол — угол). Место точки
    (грань / ребро / вершина) берётся по ней — агенту называется то, что на самом деле сблизилось."""
    if near.ta is None or near.tb is None:
        return near
    d = near.distance
    eps = max(A.diag, B.diag) * 1e-7 + d * 1e-7
    pts = []
    g = B.grid()
    seen = set()
    for t in A.tris:
        for p in t:
            if p in seen:
                continue
            seen.add(p)
            r = d + eps
            bx = (p[0] - r, p[1] - r, p[2] - r, p[0] + r, p[1] + r, p[2] + r)
            if box_gap(bx, B.box) > 0.0:
                continue
            for j in g.query(bx):
                if _dist2(p, closest_on_tri(p, *B.tris[j])) <= r * r:
                    pts.append(p)
                    break
    gA = A.grid()
    seen = set()
    for t in B.tris:
        for p in t:
            if p in seen:
                continue
            seen.add(p)
            r = d + eps
            bx = (p[0] - r, p[1] - r, p[2] - r, p[0] + r, p[1] + r, p[2] + r)
            if box_gap(bx, A.box) > 0.0:
                continue
            best = None
            for j in gA.query(bx):
                q = closest_on_tri(p, *A.tris[j])
                if _dist2(p, q) <= r * r and (best is None or _dist2(p, q) < _dist2(p, best)):
                    best = q
            if best is not None:
                pts.append(best)
    h.stress_amount(len(pts) / 64.0)
    if len(pts) < 2:
        return near
    c = tuple(sum(p[i] for p in pts) / len(pts) for i in range(3))
    pa, ta = _closest_in(A, c, h, d + eps)
    pb, tb = _closest_in(B, pa, h, d + eps)
    if pa is None or pb is None or abs(math.sqrt(_dist2(pa, pb)) - d) > eps * 10 + d * 1e-6:
        return near                                    # центр «выпал» (невыпуклое сближение) — прежняя пара
    return Nearest(d, pa, pb, ta, tb)


# ——— отношение ——————————————————————————————————————————————————————————————————————
class Relation:
    """Отношение двух частей (АРХ §4): kind — separate | touching | intersecting | inside;
    `touch` — point | edge | face (у касания); `inner` — какая часть внутри (у inside: "a" | "b");
    расстояние и ближайшие точки, глубина и объём пересечения (None — не оценивался), полоса."""
    __slots__ = ("kind", "touch", "inner", "near", "depth", "volume", "volume_exact", "band")

    def __init__(self):
        self.kind = None
        self.touch = None
        self.inner = None
        self.near = None
        self.depth = None
        self.volume = None
        self.volume_exact = False
        self.band = None


def band_width(size, unit, settings):
    """Ширина полосы касания (АРХ §4а): доля размера сцены, зажатая абсолютными пределами в метрах
    (через `Scene.unit` — метров в единице). → ширина в единицах сцены."""
    u = unit if unit > 0 else 1.0
    lo = settings.min_abs / u
    hi = settings.max_abs / u
    return min(max(settings.rel * size, lo), hi)


def _touch_dim(points, scale):
    """Размерность облака точек касания: 0 — точка, 1 — отрезок (ребро), 2 — площадка (грань)."""
    if len(points) < 2:
        return 0
    c = tuple(sum(p[i] for p in points) / len(points) for i in range(3))
    m = [[0.0] * 3 for _ in range(3)]
    for p in points:
        d = _sub(p, c)
        for i in range(3):
            for j in range(3):
                m[i][j] += d[i] * d[j]
    n = float(len(points))
    m = [[m[i][j] / n for j in range(3)] for i in range(3)]
    # собственные числа симметричной 3×3 — по инвариантам (без итераций)
    p1 = m[0][1] ** 2 + m[0][2] ** 2 + m[1][2] ** 2
    q = (m[0][0] + m[1][1] + m[2][2]) / 3.0
    if p1 <= 1e-300:
        ev = sorted((m[0][0], m[1][1], m[2][2]), reverse=True)
    else:
        p2 = (m[0][0] - q) ** 2 + (m[1][1] - q) ** 2 + (m[2][2] - q) ** 2 + 2.0 * p1
        pp = math.sqrt(p2 / 6.0)
        B = [[(m[i][j] - (q if i == j else 0.0)) / pp for j in range(3)] for i in range(3)]
        detB = (B[0][0] * (B[1][1] * B[2][2] - B[1][2] * B[2][1]) - B[0][1] * (B[1][0] * B[2][2] - B[1][2] * B[2][0])
                + B[0][2] * (B[1][0] * B[2][1] - B[1][1] * B[2][0]))
        r = max(-1.0, min(1.0, detB / 2.0))
        phi = math.acos(r) / 3.0
        e1 = q + 2.0 * pp * math.cos(phi)
        e3 = q + 2.0 * pp * math.cos(phi + 2.0 * math.pi / 3.0)
        ev = sorted((e1, 3.0 * q - e1 - e3, e3), reverse=True)
    thr = (scale * 1e-3) ** 2
    return sum(1 for e in ev[:2] if e > thr)


def _contact_points(A, B, eps, h):
    """Точки касания: вершины одной части в пределах eps от другой (в обе стороны) и точки, где рёбра
    одной пронзают треугольники другой."""
    pts = []
    for X, Y in ((A, B), (B, A)):
        g = Y.grid()
        seen = set()
        for t in X.tris:
            for p in t:
                if p in seen:
                    continue
                seen.add(p)
                bx = (p[0] - eps, p[1] - eps, p[2] - eps, p[0] + eps, p[1] + eps, p[2] + eps)
                if box_gap(bx, Y.box) > 0.0:
                    continue
                h.stress()
                for j in g.query(bx):
                    if _dist2(p, closest_on_tri(p, *Y.tris[j])) <= eps * eps:
                        pts.append(p)
                        break
    pts.extend(x[0] for x in crossings(A, B, h, limit=4096))
    return pts


def _depth(A, B, h):
    """Глубина взаимного проникновения: наибольшее расстояние вершины одной части, лежащей в веществе
    другой, до поверхности другой (обе замкнуты; иначе — по тем, что замкнуты)."""
    best = 0.0
    for X, Y in ((A, B), (B, A)):
        if not Y.closed_ok:
            continue
        g = Y.grid()
        seen = set()
        for t in X.tris:
            for p in t:
                if p in seen:
                    continue
                seen.add(p)
                bx = Y.box
                if not (bx[0] <= p[0] <= bx[3] and bx[1] <= p[1] <= bx[4] and bx[2] <= p[2] <= bx[5]):
                    continue
                h.stress()
                if not inside(p, Y):
                    continue
                r = best if best > 0.0 else max(Y.diag * 0.01, 1e-12)
                d = _INF
                while d == _INF:
                    for j in g.query((p[0] - r, p[1] - r, p[2] - r, p[0] + r, p[1] + r, p[2] + r)):
                        d = min(d, math.sqrt(_dist2(p, closest_on_tri(p, *Y.tris[j]))))
                    if d > r:                           # ближайший мог быть вне окна — шире
                        d = _INF if r < Y.diag * 4 else d
                        r *= 2.0
                best = max(best, d)
    return best


def _depth_samples(A, B, h, n=8):
    """Глубина по сэмплам общего габарита: точка в обеих частях на расстоянии dA от поверхности A и dB от
    B; слой толщины t даёт в середине min(dA, dB) = t/2 → глубина 2·max(min(dA, dB))."""
    if not (A.closed_ok and B.closed_ok):
        return 0.0
    bx = tuple(max(A.box[i], B.box[i]) for i in range(3)) + tuple(min(A.box[i + 3], B.box[i + 3]) for i in range(3))
    ext = [bx[i + 3] - bx[i] for i in range(3)]
    if any(e <= 0.0 for e in ext):
        return 0.0
    h.stress()
    h.stress_amount(n * n * n * (len(A.tris) + len(B.tris)) / 4096.0)
    best = 0.0
    for a in range(n):
        for b in range(n):
            for c in range(n):
                p = (bx[0] + (a + 0.5) * ext[0] / n, bx[1] + (b + 0.5) * ext[1] / n, bx[2] + (c + 0.5) * ext[2] / n)
                if not (inside(p, A) and inside(p, B)):
                    continue
                qa, _ta = _closest_in(A, p, h, best * 0.5)
                qb, _tb = _closest_in(B, p, h, best * 0.5)
                m_ = min(math.sqrt(_dist2(p, qa)), math.sqrt(_dist2(p, qb)))
                best = max(best, 2.0 * m_)
    return best


def overlap_volume(A, B, h, n=10):
    """Объём пересечения выборкой: доля сэмплов общего габарита, лежащих в обеих частях (обе замкнуты)."""
    if not (A.closed_ok and B.closed_ok):
        return None
    bx = tuple(max(A.box[i], B.box[i]) for i in range(3)) + tuple(min(A.box[i + 3], B.box[i + 3]) for i in range(3))
    ext = [bx[i + 3] - bx[i] for i in range(3)]
    if any(e <= 0.0 for e in ext):
        return 0.0
    h.stress()
    h.stress_amount(n * n * n * (len(A.tris) + len(B.tris)) / 4096.0)
    hit = 0
    for a in range(n):
        for b in range(n):
            for c in range(n):
                p = (bx[0] + (a + 0.5) * ext[0] / n, bx[1] + (b + 0.5) * ext[1] / n, bx[2] + (c + 0.5) * ext[2] / n)
                if inside(p, A) and inside(p, B):
                    hit += 1
    return hit / float(n * n * n) * ext[0] * ext[1] * ext[2]


def relate(A, B, band, h, volume="sample", exact_volume=None):
    """Отношение частей при полосе касания `band` (ширина в единицах сцены, к ней прибавляются погрешности
    поверхностей пары): separate — зазор > полосы; touching — зазор ≤ полосы или проникновение ≤ полосы
    (с размерностью касания); intersecting — глубже (глубина, объём выборкой или `exact_volume(A, B)`);
    inside — поверхности не встречаются, одна часть в веществе другой."""
    if volume not in ("sample", "exact", None):
        raise MalformedError("relate: volume — sample | exact | None")
    h.stress()
    r = Relation()
    w = band + A.error + B.error
    r.band = w
    near = distance(A, B, h)
    r.near = near
    if near.distance > 0.0:
        if near.distance > w:
            # не касаются; одна в другой? (поверхности не пересекаются — проверка одной вершины)
            for X, Y, tag in ((A, B, "a"), (B, A, "b")):
                if Y.closed_ok and _box_in(X.box, Y.box) and inside(X.tris[0][0], Y):
                    r.kind = "inside"
                    r.inner = tag
                    return r
            r.kind = "separate"
            return r
        r.kind = "touching"
        r.touch = ("point", "edge", "face")[_touch_dim(_contact_points(A, B, w, h), min(A.diag, B.diag))]
        return r
    depth = max(_depth(A, B, h), _depth_samples(A, B, h))
    r.depth = depth
    if depth <= w:
        r.kind = "touching"
        r.touch = ("point", "edge", "face")[_touch_dim(_contact_points(A, B, w, h), min(A.diag, B.diag))]
        return r
    r.kind = "intersecting"
    if volume == "exact" and exact_volume is not None:
        v = exact_volume(A, B)
        r.volume, r.volume_exact = (v, True) if v is not None else (overlap_volume(A, B, h), False)
    elif volume is not None:
        r.volume = overlap_volume(A, B, h)
    return r


def _box_in(a, b):
    return all(a[i] >= b[i] for i in range(3)) and all(a[i + 3] <= b[i + 3] for i in range(3))
