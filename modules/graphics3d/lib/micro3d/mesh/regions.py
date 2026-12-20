# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Lossless reduction of triangulated regions, shared by CAD and mesh conversion."""
from array import array
import math

from ..core.errors import MalformedError
from .faceid import _split_lineage
from .shading import _cross, _unit, _pairs, _next, _components
from .table import PropertyTable
from .triangulate import _triangulate_face_indices


def simple_boundary(edges):
    """Return one oriented cycle only when it consumes every boundary halfedge."""
    step = {}
    for a, b in edges:
        if a == b or a in step:
            return None
        step[a] = b
    if len(step) < 3 or len(set(step.values())) != len(step):
        return None
    v = next(iter(step))
    path = []
    while v in step:
        path.append(v)
        v = step.pop(v)
    return path if not step and v == path[0] else None


def _disk(h, group, pos, idx, neighbours, vectors, corners, channels):
    """Prove disk topology and injective planar projection before dropping diagonals."""
    rows = {}
    border = []
    for t in group:
        for i in range(3*t, 3*t+3):
            a = idx[i]
            rows.setdefault(a, i)
            if i not in neighbours:
                border.append((a, idx[_next(i)]))
    # Extra cycles, an internal vertex, repeated boundary or a crease: retain the partition.
    if len(border) != len(group)+2 or len(rows) != len(border):
        return None
    path = simple_boundary(border)
    if not path or len(path) != len(rows):
        return None
    direction = vectors[group[0]]
    drop = max(range(3), key=lambda k: abs(direction[k]))
    x, y = (drop+1)%3, (drop+2)%3
    a = pos[path[0]*3:path[0]*3+3]
    coords = [tuple(pos[v*3+k]-a[k] for k in range(3)) for v in path]
    span = max(math.hypot(*p) for p in coords)
    # A local roundoff allowance is independent of the distance to the world origin.
    if any(abs(sum(p[k]*direction[k] for k in range(3))) > span*2**-23 for p in coords):
        return None
    if any(vectors[t][drop]*direction[drop] <= 0 for t in group):
        return None
    points = [(p[x],p[y]) for p in coords]
    # Certify the replacement in the same precision and projection as the
    # consumer. When a new diagonal grazes a vertex, keep the input triangles.
    boundary = [tuple(pos[v*3:v*3+3]) for v in path]
    try:
        with h.scope():
            triangles = _triangulate_face_indices(boundary,h)
    except MalformedError:
        return None
    for i in range(0,len(triangles),3):
        a,b,c = (path[j] for j in triangles[i:i+3])
        oriented = _cross(pos,a,b,c)[drop] * direction[drop]
        scale = max(math.dist(boundary[triangles[i+k]],boundary[triangles[i+(k+1)%3]]) for k in range(3))
        if oriented <= scale*scale*2**-23:
            return None
    # A new diagonal must interpolate the same fields. Require an affine function
    # on the whole disk (including any vertex channels retained by the mesh).
    base = idx[group[0]*3]
    b,c = idx[group[0]*3+1:group[0]*3+3]
    xy = dict(zip(path, points))
    def det(v, w, u):
        ax,ay = xy[v]
        bx,by = xy[w]
        cx,cy = xy[u]
        return (bx-ax)*(cy-ay)-(by-ay)*(cx-ax)
    area = det(base,b,c)
    if not area:
        return None
    for table, ids in ((corners, rows), (channels, None)):
        for comp,data in table.values():
            for k in range(comp):
                def value(v):
                    return data[(ids[v] if ids is not None else v)*comp+k]
                first, second, third = value(base),value(b),value(c)
                for v in path:
                    expected = (first*det(v,b,c)+second*det(base,v,c)+third*det(base,b,v))/area
                    if not math.isclose(value(v), expected, rel_tol=2e-7, abs_tol=1e-12):
                        return None
    return [rows[v] for v in path]


def regions(h, pos, idx, masks, parents, table, channels, corners, angle):
    """Record polygon corners as source triangle corners, preserving seams and provenance."""
    h.stress()
    if not math.isfinite(angle) or not 0 <= angle <= 180:
        raise MalformedError("coplanar_angle_deg must be between 0 and 180")
    n = len(idx)//3
    width = sum(c for cols in (channels,corners,table.columns()) for c,_ in cols.values())
    h.stress_amount(n*(16+width)/32)
    h.charge(n*(1360+width*36))
    vectors = [_unit(_cross(pos,*idx[i:i+3])) for i in range(0,len(idx),3)]
    neighbours = set()
    links = []
    threshold = math.cos(math.radians(angle))
    compare = table.keys()-{'debug_id'} if parents is None else ()
    identities = table.column('debug_id') if parents is None else None
    def same(i,j):
        return all(d[c*i:c*i+c]==d[c*j:c*j+c] for c,d in corners.values())
    for i,j in _pairs(idx, corners.get('sharp_edge')):
        t,u = i//3,j//3
        if not vectors[t] or not vectors[u]:
            continue
        if masks is not None and masks[t] != masks[u]:
            continue
        if parents is not None and parents[t] != parents[u]:
            continue
        if identities and (identities[1][t] != t or identities[1][u] != u) and identities[1][t] != identities[1][u]:
            continue
        if any(table.value(t,k)!=table.value(u,k) for k in compare):
            continue
        if not same(i,_next(j)) or not same(_next(i),j):
            continue
        if sum(a*b for a,b in zip(vectors[t],vectors[u])) < threshold:
            continue
        links.append((t,u))
        neighbours.update((i,j))
    sets = {}
    for i,r in enumerate(_components(n, links)):
        sets.setdefault(r,[]).append(i)
    order, faces, rows, groups = [], [], [], array('I')
    for ts in sets.values():
        loop = _disk(h,ts,pos,idx,neighbours,vectors,corners,channels) if len(ts)>1 else None
        for walk in ([loop] if loop else (range(3*t,3*t+3) for t in ts)):
            t = walk[0]//3
            faces.append([idx[j] for j in walk])
            rows.append(parents[t] if parents is not None else t)
            if masks is not None:
                groups.append(masks[t])
            order.extend(walk)
    face_table = table.subset(rows)
    if 'debug_id' in face_table:
        _split_lineage(face_table, rows)
    material = face_table.column('material_id')
    face_table.remove('material_id')
    data = PropertyTable(len(idx),corners).subset(order) if corners else None
    return dict(positions=pos, vertex_count=len(pos)//3, faces=faces, channels=channels,
                material_id=material[1] if material else None, face_table=face_table,
                corners=data, smoothing=groups if masks is not None else None)
