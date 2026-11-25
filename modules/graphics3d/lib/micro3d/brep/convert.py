# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""brep.convert — модуль пакета micro3d (см. ARCHITECTURE.md)."""
from ..core.limits import armed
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

from .topology import (BCoEdge, BEdge, BFace, BRep, BShell, BSolid, BVertex)
from ..core.limits import (_builder_h)
from ..geom.curve import (Line)
from ..geom.surface import (PlaneSurface)
from ..mesh.geometry import (PolyMesh)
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


@armed(size_of=lambda pm, *a, **k: pm.face_count, bytes_per=512)
def polymesh_to_brep(pm):
    """
    Поднять PolyMesh (half-edge) в B-rep (B-1.4). Полигон → планарная BFace (PlaneSurface через
    3 точки), ребро → линейное BEdge (Conic.line), вершина → BVertex. Соседние грани делят ОДИН
    BEdge (общее ребро по построению). Возвращает BRep. Топология сохраняется 1:1.
    """
    pos = pm.positions
    nv = pm.vertex_count
    bverts = [BVertex((pos[i*3], pos[i*3+1], pos[i*3+2])) for i in range(nv)]
    edge_map = {}      # frozenset({vi,vj}) → BEdge
    bfaces = []

    for f in range(pm.face_count):
        vids = pm.face_vertices(f)
        if len(vids) < 3:
            continue
        # плоскость грани через первые 3 не-коллинеарные точки
        p0 = bverts[vids[0]].point
        surf = None
        for k in range(1, len(vids) - 1):
            a = bverts[vids[k]].point - p0
            b = bverts[vids[k+1]].point - p0
            n = a.cross(b)
            if n.length() > 1e-9:
                surf = PlaneSurface(origin=p0, normal=n * (1.0 / n.length()))
                break
        if surf is None:
            continue
        bfaces.append(_planar_face(bverts, vids, surf, edge_map))

    _pair_coedges(edge_map)

    shell = BShell(bfaces, closed=all(len(e.coedges) == 2 for e in edge_map.values()))
    return BRep([BSolid([shell])])


# --- B-1.5 Мост B-rep → poly (планарные грани → PolyMesh) ---

def brep_to_polymesh(brep, h=None):
    """
    Опустить B-rep в PolyMesh (B-1.5). Планарные грани → полигоны напрямую (вершины петли).
    Не-планарные грани (цилиндр/сфера/конус) — требуют тесселяции (B-5), здесь берётся внешняя
    петля как многоугольник (приближение). Возвращает PolyMesh. Обратен polymesh_to_brep для
    планарных тел (round-trip без потерь).
    """
    hh = _builder_h(h)
    vmap = {}
    positions = _array.array("f")
    faces = []

    def gvid(pt):
        key = (round(pt.x, 9), round(pt.y, 9), round(pt.z, 9))
        gi = vmap.get(key)
        if gi is None:
            gi = len(positions) // 3
            positions.extend([pt.x, pt.y, pt.z])
            vmap[key] = gi
        return gi

    for f in brep.faces():
        lp = f.outer_loop()
        if lp is None:
            continue
        vids = [gvid(ce.start_vertex().point) for ce in lp.coedges]
        if len(vids) >= 3:
            faces.append(vids)
    return PolyMesh.from_faces(hh, positions, len(positions) // 3, faces)
