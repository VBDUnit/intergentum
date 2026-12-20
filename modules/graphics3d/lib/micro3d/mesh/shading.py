# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Shading domains on an indexed surface. All indices here refer to source corners."""
from array import array
import hashlib
import math

from ..core.errors import MalformedError, UnsupportedError


def fingerprint(h, *buffers):
    """The public arrays are writable, including through memoryview."""
    h.stress()
    result = hashlib.blake2b(digest_size=16)
    for data in buffers:
        if data is None:
            result.update(b'-')
            continue
        h.stress_amount(len(data) / 4096)
        result.update(len(data).to_bytes(8, "little"))
        if isinstance(data, array):
            result.update(data.typecode.encode("ascii"))
            result.update(data)
        else:
            for item in data:
                result.update(repr(item).encode("utf-8"))
                result.update(b'\0')
    return result.digest()


def shading_key(h, obj):
    """Keep render data and stack cache coherent after in-place attribute edits."""
    poly = hasattr(obj, 'he_vertex')
    arrays = ([obj.positions, obj.f_half, obj.he_vertex, obj.he_next, obj.he_twin,
               obj.f_smoothing, obj.f_material, (obj._has_masks,)]
              if poly else [obj.positions, obj.indices, obj.smoothing, obj.tri_face])
    for table in (obj.channels, obj.corners.columns(), obj.faces.columns()):
        h.stress_amount(len(table) / 16)
        for key, (width, data) in table.items():
            arrays.extend(((key, width), data))
    return fingerprint(h, *arrays)


def _geometry_stamp(h, obj):
    if hasattr(obj,"he_vertex"):
        idx = obj._triangulate(h)[0]
        owners = obj._tri_face
    else:
        idx,owners = obj.indices,obj.tri_face
    data = fingerprint(h,obj.positions,idx,owners)
    return int.from_bytes(data[:8],"little",signed=True)


def record_surface(h, obj):
    """Bind the analytical directions to the sampled coordinates and topology."""
    if "cad_smoothing" in obj.faces:
        stamp = _geometry_stamp(h,obj)
        obj.faces.add("cad_shape",h.alloc_array("q",len(obj.faces),stamp))
    return obj


def current_surface(h, obj):
    """Treat a missing or outdated provenance record conservatively."""
    if "cad_smoothing" not in obj.faces:
        return True
    column = obj.faces.column("cad_shape")
    if not column:
        return False
    stamp = _geometry_stamp(h,obj)
    h.stress_amount(len(column[1])/128)
    return all(x == stamp for x in column[1])


def _next(i):
    return i - 2 if i % 3 == 2 else i + 1


def _pairs(idx, sharp):
    """Pair only the two opposite uses of a manifold, unmarked edge."""
    edges = {}
    for i, a in enumerate(idx):
        b = idx[_next(i)]
        key = (a, b) if a < b else (b, a)
        if key not in edges:
            edges[key] = i
        else:
            j = edges[key]
            edges[key] = (j, i) if type(j) is int and idx[j] == b else None
    for use in edges.values():
        if isinstance(use, tuple) and (not sharp or not any(sharp[1][k] for k in use)):
            yield use


def _cross(pos, a, b, c):
    x, y, z = pos[3*a:3*a+3]
    u, v, w = pos[3*b]-x, pos[3*b+1]-y, pos[3*b+2]-z
    r, s, t = pos[3*c]-x, pos[3*c+1]-y, pos[3*c+2]-z
    return (v*t-w*s, w*r-u*t, u*s-v*r)


def _unit(v):
    size = math.hypot(*v)
    if not size or not math.isfinite(size):
        return None
    return tuple(x / size for x in v)


def _components(n, links):
    parents = list(range(n))

    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    for a, b in links:
        a, b = root(a), root(b)
        parents[max(a, b)] = min(a, b)
    return [root(i) for i in range(n)]


def recover_indices(h, pos, idx):
    """Infer adjacency for an unindexed triangle list. A point match alone is insufficient."""
    h.stress()
    n = len(idx)
    if n != len(pos)//3:
        return idx
    h.stress_amount(n/16)
    with h.scope():
        h.charge(n*96)
        if len(set(idx)) != n:
            return idx
        h.charge(n*520)
        points = {}
        ids = [points.setdefault(tuple(pos[3*v:3*v+3]), len(points)) for v in idx]
        if len(points) == n:
            return idx

        def links():
            for i, j in _pairs(ids, None):
                # Oppositely wound copies of the same triangle do not attest adjacency.
                if ids[_next(_next(i))] != ids[_next(_next(j))]:
                    yield idx[i], idx[_next(j)]
                    yield idx[_next(i)], idx[j]

        roots = _components(n, links())
        result = array("I", (roots[v] for v in idx))
    h.charge(n*4)
    return result


def _fan_links(fan, idx, sg, sharp):
    """Match the two directed edges incident to each corner of this vertex only."""
    outgoing, incoming = {}, {}
    flags = sharp[1] if sharp else None
    for local,i in enumerate(fan):
        j = _next(_next(i))
        a,b = idx[_next(i)],idx[j]
        outgoing[a] = -1 if a in outgoing or (flags and flags[i]) else local
        incoming[b] = -1 if b in incoming or (flags and flags[j]) else local
    for other,a in outgoing.items():
        b = incoming.get(other,-1)
        if a >= 0 and b >= 0 and sg[fan[a]//3] & sg[fan[b]//3]:
            yield a,b


def _fill_fans(h, mesh, missing, out):
    """One compact incidence list. The only temporary maps scale with local valence."""
    idx, sg = mesh.indices, mesh.smoothing
    topology = recover_indices(h, mesh.positions, idx) if "facet_normal" in mesh.faces else idx
    head = h.alloc_array("i", mesh.vertex_count, -1)
    prev = h.alloc_array("i", len(idx))
    vectors = h.alloc_array("d",len(idx))
    for i, v in enumerate(topology):
        prev[i] = head[v]
        head[v] = i
        if i%3 == 0:
            vectors[i], vectors[i+1], vectors[i+2] = _cross(mesh.positions,*idx[i:i+3])
    sharp = mesh.corners.column('sharp_edge')
    capacity = 0
    for first in head:
        fan = []
        i = first
        while i >= 0:
            if len(fan) == capacity:
                h.charge(16*1024)
                capacity += 16
            fan.append(i)
            i = prev[i]
        if not fan or not any(missing[i] for i in fan):
            continue
        fan.reverse()
        roots = _components(len(fan),_fan_links(fan,topology,sg,sharp))
        groups = {}
        for j,root in enumerate(roots):
            groups.setdefault(root,[]).append(fan[j])
        cache = {}
        for j,i in enumerate(fan):
            if not missing[i]:
                continue
            root,mask = roots[j],sg[i//3]
            key = root,mask
            if key not in cache:
                neighbours = groups[root]
                if len(neighbours) > 16:
                    h.stress_amount(len(neighbours)/16)
                # Mask overlap is pairwise. A face with mask 3 cannot join 1 to 2.
                offsets = [k-k%3 for k in neighbours if k == i or sg[k//3] & mask]
                total = [math.fsum(vectors[k+c] for k in offsets) for c in range(3)]
                start = i-i%3
                cache[key] = array("f", _unit(total) or _unit(vectors[start:start+3]) or (0,0,0))
            out[i*3:i*3+3] = cache[key]


def corner_normals(h, mesh):
    """Generate only missing directions. Join through edges, never through a point."""
    idx, pos, sg = mesh.indices, mesh.positions, mesh.smoothing
    h.stress()
    h.stress_amount(len(idx) / 32)
    normal = mesh.corners.column('normal')
    authored = mesh.channels.get('normal')
    cad = mesh.faces.column('cad_smoothing')
    out = h.alloc_array("f", len(idx)*3)
    with h.scope():
        invalid = set()
        if cad is not None:
            h.charge(mesh.vertex_count*112)
            current = current_surface(h,mesh)
            sharp = mesh.corners.column('sharp_edge')
            if sharp is not None:
                for i, flag in enumerate(sharp[1]):
                    if flag:
                        invalid.update((idx[i], idx[_next(i)]))
            for t in range(mesh.triangle_count):
                f = mesh.tri_face[t] if mesh.tri_face is not None else t
                if cad[1][f] >= 0 and (not current or sg is None or cad[1][f] != sg[t]):
                    invalid.update(idx[3*t:3*t+3])
        missing = h.alloc_array("B",len(idx),1)
        col = normal or authored
        if col:
            if col[0] != 3:
                raise MalformedError("normal requires three components")
            for i,v in enumerate(idx):
                face = mesh.tri_face[i//3] if mesh.tri_face is not None else i//3
                if v in invalid and cad[1][face] >= 0:
                    continue
                start = 3*(i if normal else v)
                stored = _unit(col[1][start:start+3])
                if stored is not None:
                    missing[i] = 0
                    out[i*3:i*3+3] = array("f",stored)
            if not any(missing):
                return out
        if sg is None or not any(sg):
            for i in range(0,len(idx),3):
                value = array("f",_unit(_cross(pos,*idx[i:i+3])) or (0,0,0))
                for j in range(i,i+3):
                    if missing[j]:
                        out[3*j:3*j+3] = value
        else:
            _fill_fans(h,mesh,missing,out)
    return out


def assign_groups(h, count, smooth, hard):
    """Colour smooth regions. A hard cut inside one region needs overlapping masks."""
    h.stress()
    h.stress_amount((count+len(smooth)+len(hard))/16)
    out = h.alloc_array('I', count)
    with h.scope():
        h.charge(count*448 + (len(smooth)+len(hard))*96)
        roots = _components(count, smooth)
        neighbours = {}
        for a, b in hard:
            i, j = roots[a], roots[b]
            if i == j:
                return _overlapping(h, count, smooth, hard, out)
            neighbours.setdefault(i, set()).add(j)
            neighbours.setdefault(j, set()).add(i)
        for i, root in enumerate(roots):
            if i == root:
                used = 0
                for other in neighbours.get(i, ()):
                    used |= out[other]
                if used == 0xffffffff:
                    raise UnsupportedError("smoothing requires more than 32 independent groups")
                out[i] = (used+1) & ~used
            else:
                out[i] = out[root]
    return out


def _overlapping(h, count, smooth, hard, out):
    blocked = [0]*count
    edges = {}
    for a, b in hard:
        edges.setdefault(a, []).append(b)
        edges.setdefault(b, []).append(a)
    for a, b in smooth:
        if out[a] & out[b]:
            continue
        used = blocked[a] | blocked[b]
        if used == 0xffffffff:
            raise UnsupportedError("auto_smooth: no free bit for this edge")
        bit = (used+1) & ~used
        for f in (a, b):
            out[f] |= bit
            h.stress_amount(len(edges.get(f, ()))/32)
            for x in edges.get(f, ()):
                blocked[x] |= bit
    if any(out[a] & out[b] for a, b in hard):
        raise UnsupportedError("auto_smooth: conflicting edge constraints")
    return out


def _bits(value):
    while value:
        bit = value & -value
        yield bit
        value ^= bit


def compact_masks(h, result, lineage):
    """Reuse bits away from the contact. Preserve pairwise overlap within each fan.

    Up to 64 source bits are possible after a two-operand operation. A conflict
    is local to a vertex, even if a bit occurs in many disconnected regions.
    """
    h.stress()
    h.stress_amount((len(result.he_vertex)+result.vertex_count)/8)
    with h.scope():
        h.charge(result.vertex_count*64 + len(lineage)*48 + 16384)
        masks = [mask << (32*side) for side,_,_,mask in lineage]
        incident = [0]*result.vertex_count
        for i,v in enumerate(result.he_vertex):
            incident[v] |= masks[result.he_face[i]]
        conflicts = {}
        for mask in incident:
            h.stress_amount(mask.bit_count()/32)
            for bit in _bits(mask):
                conflicts[bit] = conflicts.get(bit,0) | (mask ^ bit)
        palette = {}
        h.stress_amount(len(conflicts)**2/16)
        for bit in sorted(conflicts, key=lambda x: -conflicts[x].bit_count()):
            blocked = 0
            for other in _bits(conflicts[bit]):
                blocked |= palette.get(other,0)
            if blocked == 0xffffffff:
                raise UnsupportedError("Boolean: cannot preserve all incident smoothing groups in 32 bits",
                                       hint="simplify the input masks or explicitly reset smoothing")
            palette[bit] = (blocked+1) & ~blocked
        h.stress_amount(len(masks))
        out = array("I",(sum(palette[b] for b in _bits(mask)) for mask in masks))
    h.charge(len(out)*4)
    return out


def angle_masks(h, mesh, angle):
    """Only explicit Auto Smooth uses an angle. Work on original faces."""
    h.stress()
    if not math.isfinite(angle) or not 0 <= angle <= 180:
        raise MalformedError("auto_smooth angle must be between 0 and 180 degrees")
    poly = hasattr(mesh, 'he_vertex')
    count = mesh.face_count if poly else mesh.triangle_count
    if angle == 0:
        return h.alloc_array("I", count)
    n = len(mesh.he_vertex) if poly else len(mesh.indices)
    h.stress_amount(n/16)
    h.charge(n*240 + count*256)
    vectors = []
    pos = mesh.positions
    for f in range(count):
        verts = mesh.face_vertices(f) if poly else mesh.indices[3*f:3*f+3]
        spans = [_cross(pos, verts[0], verts[i-1], verts[i]) for i in range(2, len(verts))]
        vectors.append(_unit([math.fsum(v[k] for v in spans) for k in range(3)]))
    sharp = mesh.corners.column('sharp_edge')
    if poly:
        pairs = ((mesh.he_face[i], mesh.he_face[j]) for i, j in enumerate(mesh.he_twin)
                 if i < j and not (sharp and (sharp[1][i] or sharp[1][j])))
    else:
        idx = recover_indices(h, pos, mesh.indices) if "facet_normal" in mesh.faces else mesh.indices
        pairs = ((i//3, j//3) for i, j in _pairs(idx, sharp))
    threshold = math.cos(math.radians(angle))
    smooth, hard = [], []
    for a, b in pairs:
        va, vb = vectors[a], vectors[b]
        match = va and vb and sum(x*y for x,y in zip(va,vb)) >= threshold - 1e-15
        (smooth if match else hard).append((a,b))
    return assign_groups(h, count, smooth, hard)
