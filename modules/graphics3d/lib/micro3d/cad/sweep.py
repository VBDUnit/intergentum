# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Normal translation of an already trimmed face with a clear sweep path.

The calling feature is responsible for clearance. As for a new prism, each
source trim creates a matching top trim and one side per oriented edge.
"""
import math

from ..core.errors import UnsupportedError
from ..core.limits import _builder_h
from ..core.linalg import Vec3
from ..geom.curve import Line, Circle
from ..geom.surface import PlaneSurface
from ..brep.topology import BEdge, BVertex
from .boundary import append_faces, tag, wire
from .prism import side_faces


def _translated(edge, delta, vertices):
    c = edge.curve
    if isinstance(c,Circle):
        c = Circle(c.center+delta,c.radius,c.axis,c.u_dir,c.v_dir)
    elif isinstance(c,Line):
        c = Line(c.origin+delta,c.direction)
    elif c is not None:
        raise UnsupportedError("sweep requires line or circle trims",code="SWEEP_TOPOLOGY")
    a,b = edge.v_start,edge.v_end
    for v in (a,b):
        if v not in vertices:
            vertices[v] = BVertex(v.point+delta)
    upper = BEdge(c,vertices[a],vertices[b],edge.t0,edge.t1,edge.tol)
    upper.flags.update(edge.flags)
    return upper


def extrude_face(brep, face, d, tag_prefix=None, tags=None, *, h=None):
    """Move a cap of a lamina or a planar region in a shell, retaining all loops."""
    h = _builder_h(h)
    h.stress()
    delta = d if isinstance(d,Vec3) else Vec3(*d)
    if not math.isfinite(delta.length()) or delta.length() < 1e-12:
        raise UnsupportedError("extrusion needs finite nonzero depth",code="EXTRUDE_ZERO_DEPTH")
    if not isinstance(face.surface,PlaneSurface) or not face.loops:
        raise UnsupportedError("extrude_face requires a planar face",code="SKETCH_PLANE_NOT_PLANAR")
    count = sum(len(loop.coedges) for loop in face.loops)
    h.bits_cost(count,30)
    h.stress_amount(count)
    h.charge(6144*count)
    normal = face.surface.normal*(1 if face.orientation else -1)
    if normal.cross(delta).length() > 1e-10*delta.length():
        raise UnsupportedError("extrude along the face normal",code="OBLIQUE_UNSUPPORTED")
    # A two-sided lamina can grow in either direction. On a trimmed host the
    # original outward normal instead determines whether this is a pocket.
    back = None
    if len(face.shell.faces)==2:
        other = next(f for f in face.shell.faces if f is not face)
        if isinstance(other.surface, PlaneSurface):
            back = other
            if normal.dot(delta)<0:
                face,back = back,face
                normal = normal*(-1)
    vertices = {}
    prepared = []
    for loop in face.loops:
        edges = [c.edge for c in loop.coedges]
        if not edges or any(len(e.coedges)!=2 or e.coedges[0].orientation==e.coedges[1].orientation
                            for e in edges):
            raise UnsupportedError("sweep requires paired boundary edges",code="SWEEP_TOPOLOGY")
        top = [_translated(e,delta,vertices) for e in edges]
        prepared.append((loop,edges,top,[c.orientation for c in loop.coedges]))

    sides = []
    face.loops = []
    for loop,base,top,senses in prepared:
        for c in loop.coedges:
            c.edge.coedges.remove(c)
            if c in c.start_vertex().coedges:
                c.start_vertex().coedges.remove(c)
            c.edge.pcurves.pop(face,None)
        sides.extend(side_faces(base,top,senses,normal,delta,True))
        upper = wire(zip(top,senses),outer=loop.is_outer)
        upper.face = face
        face.loops.append(upper)
    face.surface = PlaneSurface(origin=face.surface.origin+delta,normal=face.surface.normal)
    append_faces(brep,sides,face)
    if tag_prefix:
        tag(tags,face,tag_prefix+".end")
        if back is not None:
            tag(tags,back,tag_prefix+".start")
        for i,side in enumerate(sides):
            tag(tags,side,"%s.side_%d" % (tag_prefix,i))
    return sides
