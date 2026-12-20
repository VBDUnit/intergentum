# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ACIS SAT 7.0 exchange of supported solid boundaries, in millimetres."""
import math

from ..brep.analytic import AnalyticBoundaryError, _circle_axis, _require, _shell_loops
from ..brep.query import _edge_geom
from ..core.errors import MalformedError, StackError, UnsupportedError
from ..core.linalg import Mat4, Vec3
from ..geom.curve import Circle, Ellipse, Line
from ..geom.surface import ConeSurface, CylinderSurface, PlaneSurface
from ..mesh.geometry import Mesh, PolyMesh
from ..scene.entity import Empty, _proc_fn
from ..scene.modifiers import ModifiedObject
from ..scene.multi import MultiObject
from ..scene.primitives.base import GeneratedObject
from .common import ExportResult, Format, Report, export_frames, register, require_complete
from .sat_facets import faceted_solids
from .sat_read import decode_sat


_RESABS = 1e-6  # mm, ACIS linear resolution in the file header
_RESNOR = 1e-10  # ACIS normal resolution in the file header
_TAU = 2 * math.pi
_RECORD_MEMORY = 768  # record, Python fields and references, before formatting
_END = b"End-of-ACIS-data\n"


def _sense(forward):
    return "forward" if forward else "reversed"


def _world_point_mm(matrix, mm_per_unit, p):
    q = tuple(x * mm_per_unit for x in matrix.transform_point(*p))
    _require(all(math.isfinite(x) and math.ulp(x) <= _RESABS for x in q),
             "world coordinates exceed SAT resolution")
    return q


def _transform_basis(matrix):
    columns = [Vec3(*matrix.transform_dir(*axis)) for axis in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
    lengths = [math.hypot(*c) for c in columns]
    _require(all(math.isfinite(x) and x > 0 for x in lengths), "degenerate world transform")
    return tuple(Vec3(*(x / length for x in c)) for c, length in zip(columns, lengths)), lengths


class _Placement:
    """Bake an orientation-preserving similarity into world geometry and edge parameters."""

    def __init__(self, matrix, mm_per_unit):
        (x, y, z), lengths = _transform_basis(matrix)
        scale = lengths[0]
        _require(all(abs(x / scale - 1) <= _RESNOR for x in lengths), "non-uniform world scale")
        _require(abs(x.dot(y)) <= _RESNOR and abs(x.dot(z)) <= _RESNOR and abs(y.dot(z)) <= _RESNOR,
                 "sheared world transform")
        _require(x.cross(y).dot(z) > 0, "reflected world transform")
        self.matrix = matrix
        self.reverse_scale = 1 / scale
        self.mm_per_unit = mm_per_unit
        self.distance_scale = scale * mm_per_unit
        _require(math.isfinite(self.distance_scale) and self.distance_scale > 0
                 and math.isfinite(self.reverse_scale),
                 "world transform is outside the SAT length range")
        self.tolerance = _RESABS / self.distance_scale

    def point(self, p):
        return _world_point_mm(self.matrix, self.mm_per_unit, p)

    def direction(self, d):
        return tuple(x * self.reverse_scale for x in self.matrix.transform_dir(*d))


def _curve_record(edge, placement):
    c = edge.curve
    if c is None or type(c) is Line:
        if c is None:
            _, origin, direction, t0, t1 = _edge_geom(edge)
        else:
            origin, direction, t0, t1 = c.origin, c.direction, edge.t0, edge.t1
        return ("straight-curve", *placement.point(origin), *placement.direction(direction), "I", "I"), (
            t0 * placement.distance_scale, t1 * placement.distance_scale)
    if type(c) is Ellipse:
        # Only a circle permits an arbitrary change of phase. SAT measures
        # the parameter from the major axis, in the sense of the u,v frame.
        a, b, major, phase = c.semi_u, c.semi_v, c.u_dir, 0.0
        if b > a:
            a, b, major, phase = b, a, c.v_dir, math.pi / 2
        radius = a * placement.distance_scale
        return ("ellipse-curve", *placement.point(c.center), *placement.direction(_circle_axis(c)),
                *(d * radius for d in placement.direction(major)), b / a, "I", "I"), (
                    edge.t0 - phase, edge.t1 - phase)
    radius = c.radius * placement.distance_scale
    # SAT circle parameters start at the major vector. Put that vector at the
    # actual trim start, so a full circle has the conventional range [0, 2π].
    major = c.u_dir * math.cos(edge.t0) + c.v_dir * math.sin(edge.t0)
    span = _TAU if edge.v_start is edge.v_end else edge.t1 - edge.t0
    return ("ellipse-curve", *placement.point(c.center), *placement.direction(_circle_axis(c)),
            *(d * radius for d in placement.direction(major)), "1", "I", "I"), (0.0, span)


def _surface_record(s, loops, placement):
    if type(s) is PlaneSurface:
        return ("plane-surface", *placement.point(s.origin), *placement.direction(s.normal), *placement.direction(s.u_axis),
                "forward_v", "I", "I", "I", "I")
    origin = s.origin
    sine, cosine = 0.0, 1.0
    if type(s) is ConeSurface:
        lower = loops[0][0].edge.curve.center
        axial = (lower - s.origin).dot(s.axis)
        origin = s.origin + s.axis * axial
        radius = s._radius_at_axial(axial)
        slope = (s.radius2 - s.radius1) / s.height
        normalizer = math.hypot(1, slope)
        sine, cosine = slope / normalizer, 1 / normalizer
    else:
        radius = s.radius
    radius *= placement.distance_scale
    major = placement.direction(s.frame()[0])
    return ("cone-surface", *placement.point(origin), *placement.direction(s.axis), *(d * radius for d in major),
            "1", "I", "I", sine, cosine, radius, "forward", "I", "I", "I", "I")


class _Records:
    """One SAT graph. Body records lead the file, then all referenced records."""

    def __init__(self, h):
        self.h = h
        self.bodies = []
        self.rows = []
        self.incomplete = False

    def omit(self, report, label, reason):
        """Mark lost geometry separately from unsupported scene metadata."""
        self.incomplete = True
        report.skip(label, reason)

    def reserve(self, count):
        self.h.stress()
        self.h.stress_amount(count / 64)
        self.h.charge(count * _RECORD_MEMORY)
        start = len(self.rows)
        self.rows.extend([None] * count)
        return range(start, start + count)

    def add(self, *row):
        rid = self.reserve(1).start
        self.rows[rid] = row
        return rid

    def _shell(self, shell_id, shell_next, lump, faces, placement):
        face_ids = self.reserve(len(faces))
        self.rows[shell_id] = ("shell", shell_next, None, face_ids.start, None, lump)
        vertex_ids = {}
        edge_ids = {}
        coedge_ids = {}
        for loops in faces.values():
            for loop in loops:
                for ce, idx in zip(loop, self.reserve(len(loop))):
                    coedge_ids[ce] = idx

        def vertex_id(vertex, edge_id):
            if vertex not in vertex_ids:
                point = self.add("point", *placement.point(vertex.point))
                vertex_ids[vertex] = self.add("vertex", edge_id, point)
            return vertex_ids[vertex]

        for (face, loops), fid in zip(faces.items(), face_ids):
            surface = self.add(*_surface_record(face.surface, loops, placement))
            lids = self.reserve(len(loops))
            self.rows[fid] = ("face", fid + 1 if fid + 1 < face_ids.stop else None,
                              lids.start, shell_id, None, surface, _sense(face.orientation), "single")
            for lid, loop in zip(lids, loops):
                self.rows[lid] = ("loop", lid + 1 if lid + 1 < lids.stop else None, coedge_ids[loop[0]], fid)
                for i, ce in enumerate(loop):
                    e = ce.edge
                    if e not in edge_ids:
                        eid = self.reserve(1).start
                        edge_ids[e] = eid
                        curve, (t0, t1) = _curve_record(e, placement)
                        self.rows[eid] = ("edge", vertex_id(e.v_start, eid), t0, vertex_id(e.v_end, eid), t1,
                                          coedge_ids[ce], self.add(*curve), "forward", "@7 unknown")
                    self.rows[coedge_ids[ce]] = ("coedge", coedge_ids[loop[(i + 1) % len(loop)]],
                                                 coedge_ids[loop[i - 1]], coedge_ids[ce.mate], edge_ids[e],
                                                 _sense(ce.orientation), lid, None)

    def solid(self, solid, placement):
        """Write a solid as a unit. Unsupported geometry never leaves orphan records."""
        start = len(self.rows)
        curved = False
        try:
            with self.h.scope():
                _require(bool(solid.shells), "empty solid")
                self.h.charge(64 * len(solid.shells))
                _require(len(set(solid.shells)) == len(solid.shells), "duplicate shell")
                lump = self.reserve(1).start
                shells = self.reserve(len(solid.shells))
                self.rows[lump] = ("lump", None, shells.start, -len(self.bodies) - 1)
                for shell, sid in zip(solid.shells, shells):
                    _require(shell.solid is solid, "shell belongs to a different solid")
                    faces = _shell_loops(shell, placement.tolerance, self.h)
                    curved = curved or any(type(face.surface) in (CylinderSurface, ConeSurface) for face in faces)
                    self._shell(sid, sid + 1 if sid + 1 < shells.stop else None, lump, faces, placement)
                    del faces
        except AnalyticBoundaryError:
            del self.rows[start:]
            raise
        self.h.charge((len(self.rows) - start + 1) * _RECORD_MEMORY)
        self.bodies.append(("body", lump, None, None))
        return curved

    def bytes(self):
        count = len(self.bodies)
        self.h.charge(128 + 2 * (count + len(self.rows)) * _RECORD_MEMORY)
        self.h.stress()
        self.h.stress_amount((count + len(self.rows)) / 8)

        def token(value):
            if value is None:
                return "$-1"
            if isinstance(value, int):
                return "$%d" % (value + count if value >= 0 else -value - 1)
            if isinstance(value, float):
                return format(value, ".17g")
            return value

        header = ("700 0 %d 0\n@7 micro3d @7 SAT 7.0 @0 \n1 %g %g\n" % (count, _RESABS, _RESNOR)).encode("ascii")
        pieces = [header]
        for rows in (self.bodies, self.rows):
            for row in rows:
                pieces.append((row[0] + " $-1 -1 $-1 " + " ".join(map(token, row[1:])) + " #\n").encode("ascii"))
        pieces.append(_END)
        return b"".join(pieces)


def _write_facets(mesh, name, matrix, mm_per_unit, out, report):
    h = out.h
    try:
        (x, y, z), _ = _transform_basis(matrix)
        sense = x.cross(y).dot(z)
        _require(abs(sense) > _RESNOR, "singular or nearly singular world transform")
        before = h.live_bytes
        with h.scope():
            solids, rejected = faceted_solids(mesh, lambda p: _world_point_mm(matrix, mm_per_unit, p),
                                              sense < 0, _RESABS, h)
            temporary = h.live_bytes - before
    except AnalyticBoundaryError as exc:
        out.omit(report, name, str(exc))
        return
    h.charge(temporary)
    try:
        placement = _Placement(Mat4.identity(), 1.0)
        for index, reason in rejected:
            h.charge(512 + 4 * (len(name) + len(reason)))
            out.omit(report, "%s / component %d" % (name, index), reason)
        for index, solid in solids:
            h.stress()
            h.charge(512 + 4 * len(name))
            label = "%s / component %d" % (name, index)
            try:
                out.solid(solid, placement)
            except AnalyticBoundaryError as exc:
                out.omit(report, label, str(exc))
            else:
                report.note("SAT body %s (planar faces from %s)" % (label, type(mesh).__name__))
    finally:
        h.release(temporary)


def _write_payload(payload, name, matrix, mm_per_unit, out, report):
    h = out.h
    h.stress()
    h.charge(512 + 4 * len(name))  # report entry and temporary formatting
    if isinstance(payload, MultiObject):
        with h.descend():
            h.charge(8 * len(payload.bodies))
            members = payload.explode()
            try:
                for index, body in enumerate(members, 1):
                    _write_payload(body, "%s / member %d" % (name, index), matrix, mm_per_unit, out, report)
            finally:
                h.release(8 * len(members))
        if not members:
            out.omit(report, name, "empty MultiObject")
        return
    body = None
    mesh = payload
    try:
        if isinstance(payload, ModifiedObject):
            require_complete(payload, name, h)
            body = payload.body(h=h)
            for diag in payload.stack_report(h=h):
                h.stress()
                if diag.status == "converted":
                    details = (diag.message, diag.hint, getattr(diag.item, "name", None))
                    h.charge(256 + 8 * sum(len(s) for s in details if isinstance(s, str)))
                    report.skip(name, str(diag))
            if body is None:
                mesh = payload._mesh_in(h)
        elif isinstance(payload, GeneratedObject):
            mesh = payload._mesh_in(h)
    except StackError as exc:
        if exc.code == "INTERNAL":
            raise
        h.charge(8 * sum(len(arg) for arg in exc.args if isinstance(arg, str)))
        out.omit(report, name, "stack evaluation failed: %s" % exc)
        return
    if body is None:
        if isinstance(mesh, (Mesh, PolyMesh)):
            _write_facets(mesh, name, matrix, mm_per_unit, out, report)
        else:
            report.skip(name, "%s has no exportable solid geometry" % type(payload).__name__)
        return
    if not body.brep.solids:
        out.omit(report, name, "the evaluated stack has no non-empty BODY output")
        return
    try:
        placement = _Placement(matrix, mm_per_unit)
    except AnalyticBoundaryError as exc:
        out.omit(report, name, str(exc))
        return
    for index, solid in enumerate(body.brep.solids, 1):
        h.stress()
        h.charge(512 + 4 * len(name))
        label = name if len(body.brep.solids) == 1 else "%s / solid %d" % (name, index)
        try:
            curved = out.solid(solid, placement)
        except AnalyticBoundaryError as exc:
            out.omit(report, label, str(exc))
        else:
            report.note("SAT body %s (%s)" % (label, "analytic" if curved else "planar faces"))


@_proc_fn
def encode_sat(scene, node=None):
    """Export evaluated solids in a single SAT 7.0 file with an ExportResult report."""
    h = scene.h
    export_frames(scene, node)
    mm_per_unit = scene.unit * 1000
    if not math.isfinite(mm_per_unit) or mm_per_unit <= 0:
        raise MalformedError("SAT export: scene unit is outside the SAT length range")
    report = Report()
    with h.scope():
        out = _Records(h)
        for nd in scene.iter_nodes(node):
            if nd.payload is None or (isinstance(nd.payload, Empty) and (nd is scene.root or nd.children)):
                continue
            _write_payload(nd.payload, nd.name, nd.world_matrix(), mm_per_unit, out, report)
        if not out.bodies:
            raise UnsupportedError("SAT export: no representable solid bodies\n" + report.text(),
                                   code="SAT_NO_BODIES",
                                   hint="keep the original .m3d for complete geometry and history")
        if out.incomplete:
            report.warning = ("Partial SAT export. Bodies written: %d. Geometry was omitted. "
                              "Check the skipped entries and keep the original .m3d." % len(out.bodies))
        report.skip("scene data", "SAT transfers solid geometry and placement; names, hierarchy, CAD history "
                    "and appearance are kept in .m3d")
        return ExportResult({"scene.sat": out.bytes()}, "scene.sat", report)


register(Format("sat", (".sat",), decode_sat, encode_sat, shared_decode=True))
