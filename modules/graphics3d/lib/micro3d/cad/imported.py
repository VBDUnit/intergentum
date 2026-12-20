# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Persistent analytic geometry at the base of an editable CAD stack."""
import math

from ..brep.analytic import AnalyticBoundaryError, _link_loop, _new_coedge, _shell_loops
from ..brep.align import align_edge_curve
from ..brep.topology import BEdge, BFace, BRep, BShell, BSolid, BVertex
from ..core.constants import KIND_BODY, Payload
from ..core.errors import MalformedError, UnsupportedError
from ..core.linalg import Vec3
from ..core.limits import _builder_h
from ..geom.curve import Circle, Ellipse, Line
from ..geom.surface import ConeSurface, CylinderSurface, PlaneSurface
from .body import CadBody
from .features import Feature


def _freeze(value, h):
    if type(value) in (list, tuple):
        with h.descend():
            h.charge(56 + 8 * len(value))
            h.stress_amount(len(value) / 16)
            return tuple(_freeze(item, h) for item in value)
    if type(value) in (int, float, str, bool):
        return value
    raise MalformedError("ImportedSolid: invalid geometry value")


def _shape(value, count):
    if type(value) is not tuple or len(value) != count:
        raise MalformedError("ImportedSolid: invalid geometry record")
    return value


def _sequence(value):
    if type(value) is not tuple or not value:
        raise MalformedError("ImportedSolid: expected a non-empty geometry list")
    return value


def _number(value):
    if type(value) in (int, float):
        try:
            number = float(value)
            if math.isfinite(number):
                return number
        except OverflowError:
            pass
    raise MalformedError("ImportedSolid: non-finite or invalid number")


def _vector(value):
    return Vec3(*map(_number, _shape(value, 3)))


def _flag(value):
    if type(value) is not bool:
        raise MalformedError("ImportedSolid: expected a boundary flag")
    return value


def _ref(table, index):
    if type(index) is not int or not 0 <= index < len(table):
        raise MalformedError("ImportedSolid: reference outside geometry table")
    return table[index]


def _curve(fields):
    kind, origin, parameters = _shape(fields, 3)
    if kind == "line":
        return Line(_vector(origin), _vector(parameters))
    if kind == "ellipse":
        a, b, u, v = _shape(parameters, 4)
        u, v = _vector(u), _vector(v)
        return Ellipse(_vector(origin), u, _number(a), v, _number(b), u.cross(v))
    if kind == "circle":
        radius, axis, u, v = _shape(parameters, 4)
        return Circle(_vector(origin), _number(radius), _vector(axis), _vector(u), _vector(v))
    raise MalformedError("ImportedSolid: unknown curve")


def _surface(fields):
    kind, origin, axis, parameter = _shape(fields, 4)
    if kind == "plane":
        return PlaneSurface(_vector(origin), _vector(axis), _vector(parameter))
    if kind in ("cylinder", "cone"):
        direction = _vector(axis)
        if not math.isclose(math.hypot(*direction), 1.0, abs_tol=1e-10):
            raise MalformedError("ImportedSolid: invalid %s axis" % kind)
        if kind == "cylinder":
            return CylinderSurface(_vector(origin), direction, _number(parameter))
        r0, r1, height = map(_number, _shape(parameter, 3))
        if r0 <= 0 or r1 <= 0 or height <= 0:
            raise MalformedError("ImportedSolid: invalid cone dimensions")
        return ConeSurface(_vector(origin), direction, r0, r1, height)
    raise MalformedError("ImportedSolid: unknown surface")


class ImportedSolid(Feature):
    """The exact starting solid for subsequent CAD features. Geometry is stored by value."""

    persist = ("geometry", "tolerance", "name")
    persist_h = "h"
    _normalizes_before_commit = True

    def __init__(self, geometry, tolerance, name="imported", *, h=None):
        super().__init__(name)
        h = _builder_h(h)
        h.stress()
        self.tolerance = _number(tolerance)
        if self.tolerance <= 0:
            raise MalformedError("ImportedSolid: tolerance must be positive")
        start = h.live_bytes
        self._geometry = _shape(_freeze(geometry, h), 3)
        self._geometry_bytes = h.live_bytes - start
        self._token = object()

    @property
    def geometry(self):
        """Read-only source tables. Replace the feature to change its boundary."""
        return self._geometry

    def _frozen_dependency(self, name, h):
        # Only the constructor owns these deeply immutable tables. Neither
        # tolerance nor inherited feature fields are covered by this token.
        if name == "geometry" and self.geometry is self._geometry:
            h.stress()
            h.charge(self._geometry_bytes)
            return self._token
        return None

    @classmethod
    def from_solid(cls, solid, tolerance, *, h=None):
        """Capture native boundary tables while keeping shared vertices and edges."""
        h = _builder_h(h)
        vertices, edges, shells = [], [], []
        vertex_ids, edge_ids = {}, {}

        def vertex_id(vertex):
            if vertex not in vertex_ids:
                h.charge(192)
                vertex_ids[vertex] = len(vertices)
                vertices.append(tuple(vertex.point))
            return vertex_ids[vertex]

        def edge_id(edge):
            if edge not in edge_ids:
                h.charge(288)
                a, b = vertex_id(edge.v_start), vertex_id(edge.v_end)
                c = edge.curve
                if type(c) is Circle:
                    curve = ("circle", tuple(c.center), (c.radius, tuple(c.axis), tuple(c.u_dir), tuple(c.v_dir)))
                    start, end = edge.t0, edge.t1
                elif type(c) is Ellipse:
                    curve = ("ellipse", tuple(c.center), (c.semi_u, c.semi_v, tuple(c.u_dir), tuple(c.v_dir)))
                    start, end = edge.t0, edge.t1
                elif type(c) is Line:
                    curve = ("line", tuple(c.origin), tuple(c.direction))
                    start, end = edge.t0, edge.t1
                elif c is None:
                    direction = edge.v_end.point - edge.v_start.point
                    curve = ("line", tuple(edge.v_start.point), tuple(direction.normalized()))
                    start, end = 0.0, direction.length()
                else:
                    raise UnsupportedError("ImportedSolid: unsupported curve %s" % type(c).__name__)
                edge_ids[edge] = len(edges)
                edges.append((a, b, start, end, "seam" in edge.flags, curve))
            return edge_ids[edge]

        for shell in solid.shells:
            h.charge(64 + 8 * len(shell.faces))
            faces = []
            for face in shell.faces:
                h.stress()
                h.charge(192 + 64 * len(face.loops))
                s = face.surface
                if type(s) is PlaneSurface:
                    surface = ("plane", tuple(s.origin), tuple(s.normal), tuple(s.u_axis))
                elif type(s) is CylinderSurface:
                    surface = ("cylinder", tuple(s.origin), tuple(s.axis), s.radius)
                elif type(s) is ConeSurface:
                    surface = ("cone", tuple(s.origin), tuple(s.axis), (s.radius1, s.radius2, s.height))
                else:
                    raise UnsupportedError("ImportedSolid: unsupported surface %s" % type(s).__name__)
                loops = []
                for loop in face.loops:
                    h.stress_amount(len(loop.coedges) / 16)
                    h.charge(64 * len(loop.coedges))
                    loops.append((loop.is_outer, [(edge_id(ce.edge), ce.orientation) for ce in loop.coedges]))
                faces.append((surface, face.orientation, loops))
            shells.append(faces)
        return cls((vertices, edges, shells), tolerance, h=h)

    def apply(self, h, payload):
        base = self._body(payload)
        if base.brep.solids:
            raise UnsupportedError("ImportedSolid must start an empty CAD body", code="CAD_IMPORT_BASE")
        points, edge_fields, shell_fields = map(_sequence, self.geometry)
        h.stress_amount(len(points) / 16)
        h.charge(192 * len(points))
        vertices = [BVertex(_vector(v), self.tolerance) for v in points]
        edges = []
        for fields in edge_fields:
            h.stress()
            h.charge(608)
            start, end, t0, t1, seam, c = _shape(fields, 6)
            e = BEdge(_curve(c), _ref(vertices, start), _ref(vertices, end),
                      _number(t0), _number(t1), self.tolerance)
            if _flag(seam):
                e.flags.add("seam")
            edges.append(e)
        shells = []
        for faces in shell_fields:
            h.stress()
            h.charge(96)
            boundary = []
            for fields in _sequence(faces):
                h.stress()
                h.charge(640)
                surface, orientation, loop_fields = _shape(fields, 3)
                loops = []
                for loop in _sequence(loop_fields):
                    outer, uses = _shape(loop, 2)
                    uses = _sequence(uses)
                    h.stress_amount(len(uses) / 16)
                    h.charge(128 + 224 * len(uses))
                    coedges = []
                    for use in uses:
                        index, forward = _shape(use, 2)
                        coedges.append(_new_coedge(_ref(edges, index), _flag(forward)))
                    loops.append(_link_loop(coedges, _flag(outer)))
                boundary.append(BFace(_surface(surface), loops, _flag(orientation)))
            shells.append(BShell(boundary))
        for edge in edges:
            h.stress()
            if len(edge.coedges) != 2:
                raise MalformedError("ImportedSolid: each boundary edge needs two uses")
            a, b = edge.coedges
            a.mate, b.mate = b, a
        solid = BSolid(shells)
        try:
            with h.scope():
                for shell in shells:
                    _shell_loops(shell, self.tolerance, h)
        except AnalyticBoundaryError as exc:
            raise MalformedError("ImportedSolid: %s" % exc) from exc
        for edge in edges:
            h.stress()
            align_edge_curve(edge, tol=self.tolerance)
        body = CadBody(BRep([solid]), eps_overlap=base.eps_overlap)
        for i, face in enumerate(solid.faces(), 1):
            h.stress()
            h.charge(256)
            body.tags[id(face)] = {"%s.face.%d" % (self.name, i)}
        return Payload(KIND_BODY, body)
