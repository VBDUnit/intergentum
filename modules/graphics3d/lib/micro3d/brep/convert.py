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

from .topology import (BCoEdge, BEdge, BFace, BLoop, BRep, BShell, BSolid, BVertex)
from ..core.limits import (_builder_h)
from ..geom.curve import (Line)
from ..geom.surface import (PlaneSurface)
from ..mesh.geometry import (PolyMesh)


# --- B-1.4 Мост mesh/poly → B-rep (полигон = планарная грань, ребро = линейное) ---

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

    def get_edge(vi, vj):
        key = frozenset((vi, vj))
        e = edge_map.get(key)
        if e is None:
            line = Line(bverts[vi].point, (bverts[vj].point - bverts[vi].point))
            e = BEdge(line, bverts[vi], bverts[vj])
            # диапазон параметра линии = длина ребра
            e.t0 = 0.0; e.t1 = (bverts[vj].point - bverts[vi].point).length()
            edge_map[key] = e
        return e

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
        coedges = []
        for i in range(len(vids)):
            vi = vids[i]; vj = vids[(i + 1) % len(vids)]
            e = get_edge(vi, vj)
            # ориентация coedge: совпадает ли обход (vi→vj) с направлением ребра (v_start→v_end)
            fwd = (e.v_start is bverts[vi])
            ce = BCoEdge(e, orientation=fwd)
            e.coedges.append(ce)
            bverts[vi].coedges.append(ce)
            coedges.append(ce)
        # связать next/prev по кругу
        for i in range(len(coedges)):
            coedges[i].next = coedges[(i + 1) % len(coedges)]
            coedges[i].prev = coedges[(i - 1) % len(coedges)]
        loop = BLoop(coedges, is_outer=True)
        bfaces.append(BFace(surf, [loop], orientation=True))

    # связать mate: у ребра с 2 coedge — они взаимные mate
    for e in edge_map.values():
        if len(e.coedges) == 2:
            e.coedges[0].mate = e.coedges[1]
            e.coedges[1].mate = e.coedges[0]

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
