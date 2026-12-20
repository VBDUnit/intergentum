# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Triangle topology shared by construction, measurements and scene reports.

All exact tests identify coincident XYZ triples without modifying the source.
The tolerant boundary estimate is used only to describe proximity and seams.
"""
import math
from array import array

from ..core.errors import MalformedError, UnsupportedError


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


# ——— один обход треугольников ——————————————————————————————————————————————————————
class Digest:
    """Итог обхода треугольников: рёбра по позициям, объём, площадь, габарит; по граням — Σ нормалей,
    Σ центр·площадь, площадь (подписи граней реестра и грани нулевой площади)."""
    __slots__ = ("tris", "edges", "boundary", "nonmanifold", "volume", "area", "box", "faces", "tjunctions",
                 "unpaired", "multiple", "misoriented", "degenerate", "euler", "duplicates",
                 "components", "split_vertices", "reversed_shells")

    @property
    def watertight(self):
        return bool(self.tris and not (self.unpaired or self.multiple or self.degenerate or self.duplicates))

    @property
    def solid(self):
        return (self.watertight and not self.misoriented and not self.split_vertices
                and not self.reversed_shells and math.isfinite(self.volume) and self.volume > 0)

    @property
    def closed(self):
        return self.tris > 0 and self.boundary == 0 and self.nonmanifold == 0

    @property
    def diag(self):
        b = self.box
        return math.sqrt(sum((b[i + 3] - b[i]) ** 2 for i in range(3))) if b is not None else 0.0


def float_positions(h, positions, indices, target, *, allow_double=False,
                    normals=None, indexed=False, normal_map=None):
    """Check the actual binary32 coordinates before committing to a buffer.

    Split normals may repeat an original position. Distinct positions
    must remain distinct and each positive-area triangle must stay in
    the same open hemisphere. When analytic normals accompany a mesh,
    also check the source and packed facets against all three corners.
    Smooth shading normals of ordinary meshes are not geometric witnesses.
    """
    h.stress()
    if normals is None and getattr(positions, "typecode", None) == "f":
        return positions
    h.stress_amount(1+(len(positions)+len(indices))/8)
    with h.scope():
        h.charge(1024+4*len(positions)+128*len(positions))
        packed = array("f", positions)
        failure = None
        seen = {}
        for i in range(0,len(packed),3):
            p = packed[i],packed[i+1],packed[i+2]
            if not all(map(math.isfinite,p)):
                failure = "vertex %d is out of range" % (i//3)
                break
            j = seen.setdefault(p,i)
            if j != i and any(positions[i+k] != positions[j+k] for k in range(3)):
                failure = "vertices %d and %d coincide" % (j//3,i//3)
                break

        def normal(values, a,b,c):
            p = values[a],values[a+1],values[a+2]
            q = values[b],values[b+1],values[b+2]
            r = values[c],values[c+1],values[c+2]
            return _cross(_sub(q,p),_sub(r,p))

        def agrees(n, i):
            for j in range(i,i+3):
                k = 3*(indices[j] if indexed else j)
                v = normals[k],normals[k+1],normals[k+2]
                if normal_map is not None:
                    v = normal_map(v)
                if not _dot(n,v)>0:
                    return False
            return True

        if normals is not None:
            h.stress_amount(1+len(indices))
            if len(normals)!=(len(positions) if indexed else 3*len(indices)):
                raise MalformedError("wrong number of surface normals")
        if failure is None:
            for i in range(0,len(indices),3):
                a,b,c = 3*indices[i],3*indices[i+1],3*indices[i+2]
                n = normal(positions,a,b,c)
                rounded = normal(packed,a,b,c)
                if normals is not None:
                    if not agrees(n,i):
                        raise UnsupportedError("%s: triangle %d disagrees with its surface" % (target,i//3),
                                               code="POSITION_PRECISION",
                                               hint="Check the world transform and local precision.")
                    if not agrees(rounded,i):
                        failure = "triangle %d turns away from its surface" % (i//3)
                        break
                product = _dot(n,rounded)
                if any(n) and not (product > 0 and math.isfinite(product)):
                    failure = "triangle %d collapses or reverses" % (i//3)
                    break
        if failure is not None:
            if allow_double:
                return positions
            raise UnsupportedError("%s: %s in float32" % (target,failure), code="POSITION_PRECISION",
                                   hint="Keep the original CAD or M3D data. Move geometry closer to "
                                        "the local origin or simplify sub-resolution details before export.")
    h.charge(4*len(packed))
    return packed


def digest(positions, indices, tri_face, nfaces, h, per_face=True, *, exact_only=False, indexed_shells=0):
    """Обход треугольников (плоские массивы xyz и тройки индексов; `tri_face` — грань треугольника или
    None — грань = треугольник). Рёбра — по ПОЗИЦИЯМ (вершины расщеплены по нормалям и швам: по
    индексам замкнутый куб выглядел бы дырявым). Непарные швы сверяются на сетке 1e-7 габарита.
    При заданном indexed_shells топология известна по индексам. У независимых оболочек
    могут совпадать координаты концов ребра. Геометрические дубликаты граней проверяются всегда."""
    h.stress()
    if len(positions) % 3 or len(indices) % 3:
        raise MalformedError("triangle mesh needs complete XYZ and index triples")
    n = len(indices) // 3
    h.stress_amount(n / 16.0)
    h.stress_amount(len(positions) / 96.0)
    if per_face:
        h.charge(nfaces * 320)
    with h.scope():
        h.charge(len(positions) * 8)
        return _collect(positions, indices, tri_face, nfaces, h, per_face, exact_only, indexed_shells)


def _collect(positions, indices, tri_face, nfaces, h, per_face, exact_only, indexed_shells):
    n = len(indices) // 3
    d = Digest()
    d.tris = n
    d.unpaired = d.multiple = d.misoriented = d.degenerate = d.euler = 0
    d.duplicates = d.split_vertices = d.reversed_shells = 0
    d.components = None
    P = positions
    if n == 0:
        d.edges = d.boundary = d.nonmanifold = d.tjunctions = 0
        d.volume = d.area = 0.0
        d.box = None
        d.faces = [] if per_face else None
        return d
    if not all(math.isfinite(x) for x in P):
        raise MalformedError("mesh contains non-finite coordinates")
    if min(indices) < 0 or max(indices) >= len(P) // 3:
        raise MalformedError("triangle vertex index outside position buffer")
    xs = P[0::3]; ys = P[1::3]; zs = P[2::3]
    d.box = (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))
    q = 1e7 / (d.diag or 1.0)
    # Each edge records multiplicity and the direction of its first visit.
    # A negative pair means both visits had the same direction. Keep the
    # exact results before the optional display/contact tolerance pass.
    h.charge(n * 1000)
    seen = set()
    vertices = set()
    cnt = {}
    origin = (P[0], P[1], P[2])
    vol = 0.0
    area = 0.0
    acc = [[0.0] * 7 for _ in range(nfaces)] if per_face else None
    for t in range(n):
        ia = indices[3 * t] * 3; ib = indices[3 * t + 1] * 3; ic = indices[3 * t + 2] * 3
        a = (P[ia], P[ia + 1], P[ia + 2]); b = (P[ib], P[ib + 1], P[ib + 2]); c = (P[ic], P[ic + 1], P[ic + 2])
        triangle = tuple(sorted((a, b, c)))
        if triangle in seen:
            d.duplicates += 1
        seen.add(triangle)
        if indexed_shells:
            vertices.update((ia, ib, ic))
            edges = ((ia, ib), (ib, ic), (ic, ia))
        else:
            vertices.update((a, b, c))
            edges = ((a, b), (b, c), (c, a))
        for u, v in edges:
            if u != v:
                k = (u, v) if u < v else (v, u)
                previous = cnt.get(k, 0)
                direction = 1 if u < v else -1
                if not previous:
                    cnt[k] = direction
                elif abs(previous) == 1:
                    cnt[k] = -2 if previous == direction else 2
                else:
                    cnt[k] = abs(previous) + 1
        nrm = _cross(_sub(b, a), _sub(c, a))
        vol += _dot(_sub(a, origin), nrm) / 6.0
        ar = 0.5 * math.sqrt(_dot(nrm, nrm))
        if not ar or not math.isfinite(ar):
            d.degenerate += 1
        area += ar
        if per_face:
            f = tri_face[t] if tri_face is not None else t
            s = acc[f]
            s[0] += nrm[0]; s[1] += nrm[1]; s[2] += nrm[2]
            s[3] += ar * (a[0] + b[0] + c[0]) / 3.0
            s[4] += ar * (a[1] + b[1] + c[1]) / 3.0
            s[5] += ar * (a[2] + b[2] + c[2]) / 3.0
            s[6] += ar
    d.euler = len(vertices) - len(cnt) + n
    d.unpaired = sum(abs(v) == 1 for v in cnt.values())
    d.multiple = sum(v > 2 for v in cnt.values())
    d.misoriented = sum(v == -2 for v in cnt.values())
    vertex_count = len(vertices)
    del vertices, seen
    if not d.unpaired and not d.multiple and not d.degenerate and not d.duplicates:
        vol = _shells(d, P, indices, vertex_count, h, indexed_shells)
    if exact_only or indexed_shells:
        d.edges, d.boundary, d.nonmanifold = len(cnt), d.unpaired, d.multiple
        d.tjunctions, d.volume, d.area, d.faces = 0, vol, area, acc
        return d
    # Exact position pairs already join UV/normal splits. Only fall back to
    # the tolerance grid when the boundaries actually need seam matching.
    if d.unpaired or d.multiple:
        h.stress_amount(len(cnt) / 32.0)
        temporary = h.charge(len(cnt) * 256)
        try:
            rounded = {}
            for (u, v), count in cnt.items():
                a = tuple(round(x * q) for x in u)
                b = tuple(round(x * q) for x in v)
                if a != b:
                    edge = (a, b) if a < b else (b, a)
                    rounded[edge] = rounded.get(edge, 0) + abs(count)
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


def _shells(d, positions, indices, vertex_count, h, indexed_shells):
    """Connect face neighbours and corners around each vertex independently.

    Two shells touching at a single point have perfectly paired edges but
    the link of that point consists of two rings. Count the excess rings.
    An indexed CAD compound can keep them separate. Require the exact
    shell count and shared indices *along* every paired edge in that case.
    Coordinate-only inputs still require one ring per spatial position.
    """
    h.stress()
    n = d.tris
    h.stress_amount(n / 8.0)
    h.charge(n * 768)
    parent = list(range(4 * n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(i, j):
        a, b = find(i), find(j)
        if a != b:
            parent[max(a, b)] = min(a, b)

    points = {}
    pending = {}
    triangles = []
    for i in range(n):
        corners = []
        for j in range(3):
            offset = 3 * indices[3*i + j]
            point = (positions[offset], positions[offset+1], positions[offset+2])
            key = offset if indexed_shells else points.setdefault(point, len(points))
            corners.append((key, n + 3*i + j, point))
        triangles.append(tuple(entry[2] for entry in corners))
        for j, (u, start, _) in enumerate(corners):
            v, end, _ = corners[(j+1) % 3]
            if u > v:
                u, v, start, end = v, u, end, start
            other = pending.pop((u, v), None)
            if other is None:
                pending[u, v] = i, start, end
            else:
                join(i, other[0])
                join(start, other[1])
                join(end, other[2])
    if indexed_shells and pending:
        raise UnsupportedError("CAD tessellation changed edge connectivity", code="INVALID_SOLID")
    d.split_vertices = sum(parent[i] == i for i in range(n, 4*n)) - vertex_count
    del points, pending
    groups = {}
    for i, triangle in enumerate(triangles):
        groups.setdefault(find(i), []).append(triangle)
    d.components = len(groups)
    if indexed_shells and d.components != indexed_shells:
        raise UnsupportedError("CAD tessellation changed the number of boundary shells",
                               code="INVALID_SOLID")
    signed = []
    for faces in groups.values():
        # Local origins keep the error small for widely separated components.
        origin = faces[0][0]
        signed.append(math.fsum(_dot(_sub(a, origin), _cross(_sub(b, a), _sub(c, a)))
                                for a, b, c in faces) / 6.0)
    if d.components == 1:
        d.reversed_shells = int(signed[0] <= 0)
    else:
        d.reversed_shells = _orientation(list(groups.values()), signed, h)
    return math.fsum(signed)


def _orientation(groups, signed, h):
    """Boundaries of cavities wind inwards, islands in cavities outwards.

    For disjoint boundaries one witness per component suffices. Box containment
    only culls candidates. A concave shell can surround a point with its bounds
    while the point is still in air. This is not a self-intersection test.
    """
    h.stress()
    h.stress_amount(len(groups) ** 2 / 16)
    h.charge(512 * len(groups))
    boxes = []
    for faces in groups:
        boxes.append(tuple(op(p[k] for tri in faces for p in tri)
                           for op in (min, max) for k in range(3)))
    wrong = 0
    for i, box in enumerate(boxes):
        depth = 0
        for j, outer in enumerate(boxes):
            if i == j or any(box[k] < outer[k] or box[k+3] > outer[k+3] for k in range(3)):
                continue
            h.stress()
            h.stress_amount(len(groups[j]) / 4)
            p = groups[i][0][0]
            winding = abs(math.fsum(_angle(p, tri) for tri in groups[j])) / (4 * math.pi)
            if not (winding <= 1e-6 or abs(winding - 1) <= 1e-6):
                wrong += 1
                break
            depth += int(winding > .5)
        else:
            wrong += int(signed[i] == 0 or (signed[i] < 0) != bool(depth % 2))
    return wrong


def _angle(point, triangle):
    """Signed solid angle subtended by one triangle at a point."""
    a, b, c = (_sub(v, point) for v in triangle)
    x, y, z = math.hypot(*a), math.hypot(*b), math.hypot(*c)
    return 2 * math.atan2(_dot(a, _cross(b, c)),
                          x*y*z + _dot(a, b)*z + _dot(b, c)*x + _dot(c, a)*y)


def require_solid(geometry, h, operation, *, indexed_shells=0):
    """Check the triangles actually consumed downstream, including polygon tessellation."""
    with h.scope():
        h.stress()
        data = geometry.provide(["positions", "triangles"], h)
        d = digest(data["positions"], data["triangles"], None, 0, h, False, exact_only=True,
                   indexed_shells=indexed_shells)
        if not d.tris:
            raise UnsupportedError("%s: empty result, no solid to commit" % operation,
                                   code="EMPTY_SOLID", hint="check operand overlap and operation order")
        if not d.solid:
            raise UnsupportedError(
                "%s: solid check failed (unpaired edges %d, non-manifold %d, inconsistent winding %d, "
                "degenerate triangles %d, duplicates %d, split vertices %d, incorrect shell orientations %d, "
                "signed volume %.8g)" % (operation, d.unpaired, d.multiple, d.misoriented,
                                          d.degenerate, d.duplicates, d.split_vertices, d.reversed_shells, d.volume),
                code="INVALID_SOLID", hint="check the boundaries, orientation and tessellation before retrying")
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
