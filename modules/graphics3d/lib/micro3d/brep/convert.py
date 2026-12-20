# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""brep.convert — модуль пакета micro3d (см. ARCHITECTURE.md)."""
from ..mesh.topology import float_positions
from ..core.ident import UniqueNames, stable_id
from ..core.errors import MalformedError, UnsupportedError
import math
from array import array
import contextlib as _contextlib
import warnings as _warnings
import abc as _abc
import enum as _enum
from fractions import Fraction as _Fraction
import zlib as _zlib
import struct as _struct
import base64 as _b64
import lzma as _lzma

from .section_quality import deviation
from .topology import (BCoEdge, BEdge, BFace, BRep, BShell, BSolid, BVertex)
from ..core.limits import (_builder_h)
from ..geom.curve import (Line)
from ..geom.surface import (PlaneSurface)
from ..mesh.geometry import Mesh, _poly_from_samples
from ..mesh.shading import _next, _pairs, assign_groups, record_surface
from ..mesh.table import PropertyTable
from ..mesh.triangulate import _fit_plane
from .tess import brep_tessellate_faces
from .validate import require_brep
from ..mesh.topology import require_solid
from .analytic import _link_loop


# --- B-1.4 Мост mesh/poly → B-rep (полигон = планарная грань, ребро = линейное) ---

def _planar_face(vertices, indices, surface, edges):
    """Assemble an oriented polygon with shared B-rep edges."""
    coedges = []
    for i, vi in enumerate(indices):
        vj = indices[(i + 1) % len(indices)]
        key = frozenset((vi, vj))
        a, b = vertices[vi], vertices[vj]
        edge = edges.get(key)
        if edge is None:
            direction = b.point - a.point
            edge = BEdge(Line(a.point, direction), a, b, t1=direction.length())
            edges[key] = edge
        coedge = BCoEdge(edge, orientation=edge.v_start is a)
        edge.coedges.append(coedge)
        a.coedges.append(coedge)
        coedges.append(coedge)
    return BFace(surface, [_link_loop(coedges)])


def _pair_coedges(edges):
    for edge in edges.values():
        if len(edge.coedges) == 2:
            a, b = edge.coedges
            a.mate, b.mate = b, a


def polymesh_to_brep(pm, *, h=None):
    """
    Поднять PolyMesh (half-edge) в B-rep (B-1.4). Полигон → планарная BFace (PlaneSurface через
    ориентированный контур), ребро → линейное BEdge, вершина → BVertex. Соседние грани делят ОДИН
    BEdge (общее ребро по построению). Возвращает BRep. Топология сохраняется 1:1.
    """
    h = _builder_h(h)
    h.stress()
    n = len(pm.he_vertex)
    h.bits_cost(n, 30)
    h.stress_amount((n+pm.vertex_count)/16)
    h.charge(n*896 + pm.face_count*512 + pm.vertex_count*160)
    pos = pm.positions
    nv = pm.vertex_count
    bverts = [BVertex((pos[i*3], pos[i*3+1], pos[i*3+2])) for i in range(nv)]
    edge_map = {}      # frozenset({vi,vj}) → BEdge
    bfaces = []

    for f in range(pm.face_count):
        vids = pm.face_vertices(f)
        points = [tuple(pos[3*i:3*i+3]) for i in vids]
        plane = _fit_plane(points,tol=math.inf,h=h)
        if plane is None:
            raise MalformedError("PolyMesh to B-rep: face %d has no oriented plane" % f)
        normal = plane[3]
        p0 = points[0]
        span = max(math.dist(v,p0) for v in points)
        if any(abs(math.fsum((v[j]-p0[j])*normal[j] for j in range(3))) > span*2**-22 for v in points):
            raise UnsupportedError("PolyMesh to B-rep: face %d is nonplanar" % f,
                                   hint="triangulate the nonplanar faces first")
        surf = PlaneSurface(origin=p0,normal=normal)
        bfaces.append(_planar_face(bverts, vids, surf, edge_map))

    _pair_coedges(edge_map)

    shell = BShell(bfaces, closed=all(len(e.coedges) == 2 for e in edge_map.values()))
    return BRep([BSolid([shell])])



def brep_face_identities(brep, tags=None):
    """
    Идентичность каждой грани тела (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §14.1) — ОДИН источник и для
    меша (свойства граней), и для текста CAD-операций (`face_manifest`):
    `{id(грань): {"name", "debug_id", "tags", "surface", "stable", "collision"}}`.

    Имя — отсортированные теги происхождения через «|». Грань без тегов получает имя по виду
    поверхности и порядковому номеру — оно стабильно, пока стабилен порядок граней, и помечено
    `stable=False`. Совпадающие имена различаются суффиксом «#k» (в порядке граней).
    Совпадение ХЕШЕЙ разных имён не склеивается: имя солится, `collision=True`.
    """
    tags = tags if tags is not None else {}
    faces = list(brep.faces())
    out = {}
    names = UniqueNames()
    seen_ids = {}
    for k, f in enumerate(faces):
        ftags = sorted(tags.get(id(f), ()))
        kind = getattr(f.surface, "kind", "surface") if f.surface is not None else "none"
        stable = bool(ftags)
        base = "|".join(ftags) if ftags else "%s#%d" % (kind, k)
        name, n = names.take(base)
        did = stable_id(name)
        collision = False
        salt = 0
        while did in seen_ids and seen_ids[did] != name:
            salt += 1
            collision = True
            did = stable_id("%s\x00%d" % (name, salt))
        seen_ids[did] = name
        out[id(f)] = {"name": name, "debug_id": did, "tags": ftags, "surface": kind,
                      "stable": stable and n == 0, "collision": collision}
    return out


def _groups(h, idx, owners, normals, count):
    """Compare oriented surface normals at both ends of a shared edge."""
    def tangent(i, j):
        return sum((normals[3*i+k]-normals[3*j+k])**2 for k in range(3)) <= 1e-12

    smooth, hard = set(), set()
    for i, j in _pairs(idx, None):
        a, b = owners[i//3], owners[j//3]
        if a == b:
            continue
        target = smooth if tangent(i, _next(j)) and tangent(_next(i), j) else hard
        target.add((min(a, b), max(a, b)))
    # A bitmask cannot represent two different contacts of the same two faces.
    # Analytic corner normals still distinguish the smooth parts of that contact.
    return assign_groups(h, count, smooth-hard, hard)


def _brep_to_mesh(brep, ang_step=0.2, h=None, identities=None, *, poly=False):
    """Build either indexed triangles or editable regions from the same B-rep data."""
    h = _builder_h(h)
    h.stress()
    if not math.isfinite(ang_step) or ang_step <= 0:
        raise MalformedError("tessellation requires a finite positive angle in radians")
    with h.scope():
        result = record_surface(h, _sample(brep, ang_step, h, identities, poly))
    h.charge(sum(a.itemsize*len(a) for a in result._kernel_buffers()) + len(result.faces)*192)
    return result


def _sample(brep, ang_step, h, identities, poly):
    trips = brep_tessellate_faces(brep, ang_step, h=h)
    nt = len(trips)
    h.stress_amount(nt / 8)
    h.charge(nt * 1816)
    if identities is None:
        identities = brep_face_identities(brep)
    pos = array("d")
    nrm, uvn, uvm = (array("f") for _ in range(3))
    idx, tri_face = array("I"), array("I")
    vertices = {}
    face_row = {}
    f_ids = array("q")
    f_names, f_surf = [], []
    sag = array("d") if brep.regions is not None else None
    for f, tri, ns in trips:
        row = face_row.get(id(f))
        if row is None:
            row = len(f_names)
            face_row[id(f)] = row
            info = identities.get(id(f))
            if info is None:                 # грань вне идентичностей тела — честно без тегов
                info = {"name": "%s#%d" % (getattr(f.surface, "kind", "surface"), row),
                        "debug_id": None, "surface": getattr(f.surface, "kind", "surface")}
            did = info["debug_id"]
            f_ids.append(did if did is not None else stable_id(info["name"]))
            if sag is not None:
                sag.append(0.)
            f_names.append(info["name"])
            f_surf.append(info["surface"])
        tri_face.append(row)
        surf = f.surface
        a, b, c = tri
        implicit = sag is not None
        if implicit:
            # Local chord sag estimate from the endpoint tangent planes.
            # An indicator for proximity, not a certified export tolerance.
            h.stress_amount(4)
            sag[row] = max(sag[row],deviation(tri,ns))
        near = None if implicit else surf.uv_at((a + b + c) * (1.0 / 3.0))[0]
        for v, nv in zip(tri, ns):
            (nu, nvv), (mu, mv) = surf.uv_at(v,h=h) if implicit else surf.uv_at(v, near)
            point = v.x, v.y, v.z
            key = (id(f.shell), *point)
            j = vertices.get(key)
            if j is None:
                vertices[key] = j = len(vertices)
                pos.extend(point)
            idx.append(j)
            nrm.extend((nv.x, nv.y, nv.z))
            uvn.extend((nu, nvv))
            uvm.extend((mu, mv))
    pos = float_positions(h, pos, idx, "CAD sampling", allow_double=True,
                          normals=nrm if sag is not None else None)
    faces = PropertyTable(len(f_names))
    faces.add("debug_id", f_ids)
    faces.add("name", f_names)
    faces.add("surface", f_surf)
    if sag is not None:
        faces.add("cad_chord_estimate", sag)
    masks = _groups(h, idx, tri_face, nrm, len(f_names))
    faces.add("cad_smoothing", masks)
    smoothing = array("I", (masks[r] for r in tri_face))
    corners = {"normal": (3, nrm), "uv.natural": (2, uvn), "uv.metric": (2, uvm), "uv": (2, uvm)}
    if poly:
        return _poly_from_samples(h, pos, idx, smoothing, tri_face, faces, {}, corners, 1.0)
    return Mesh(pos, len(vertices), idx, nt, smoothing=smoothing,
                faces=faces, tri_face=tri_face, corners=corners)


def brep_to_polymesh(brep, h=None, *, ang_step=0.2):
    """Sample all loops and oriented surfaces, including open B-rep sheets."""
    h = _builder_h(h)
    h.stress()
    closed = bool(brep.solids)
    for solid in brep.solids:
        h.stress_amount(1+len(solid.shells)/16)
        closed = closed and all(shell.closed for shell in solid.shells)
    if closed:
        require_brep(brep,h,"B-rep to PolyMesh")
    result = _brep_to_mesh(brep, ang_step, h, poly=True)
    if closed:
        require_solid(result,h,"B-rep to PolyMesh",
                      indexed_shells=sum(len(s.shells) for s in brep.solids))
    return result
