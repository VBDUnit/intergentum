# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ACIS SAT 7.0 reader for bounded analytic solid geometry."""
import math
import re

from ..brep.analytic import (AnalyticBoundaryError, _check_edge, _cone_trim, _link_loop, _new_coedge,
                             _plane_loop_area, _require, _shell_loops, _signed_volume)
from ..brep.topology import BEdge, BFace, BRep, BShell, BSolid, BVertex
from ..cad.imported import ImportedSolid
from ..core.axes import Axes
from ..core.errors import DecodeError, MalformedError, UnsupportedError
from ..core.linalg import Mat4, Vec3
from ..core.limits import _builder_h
from ..geom.curve import Circle, Line
from ..geom.surface import ConeSurface, CylinderSurface, PlaneSurface
from ..ops.boolean import brep_relation
from ..scene.cad_object import CADBody
from ..scene.entity import Empty, Node
from ..scene.factory import _geom_bytes
from ..scene.scene import Scene
from .common import ImportResult, Report, as_bytes, file_frame


_WHITE = b" \t\r\n\v\f"
_WORD = re.compile(rb"[^ \t\r\n\v\f#{}]+|[#{}]")
_ENDING = re.compile(rb"[ \t\r\n\v\f]*\Z")
_ENTITY = re.compile(rb"[A-Za-z][A-Za-z0-9_.-]*\Z")
_INTEGER = re.compile(rb"[+-]?[0-9]+\Z")
_NULL = -1
_NORM_TOL = 1e-10


def _need(condition, why):
    if not condition:
        raise DecodeError("SAT: " + why)


def _integer(word, h):
    _need(isinstance(word, bytes), "expected an integer")
    h.stress_amount(len(word) / 32)
    _need(_INTEGER.fullmatch(word) is not None, "expected an integer")
    try:
        return h.charge_str_to_int(word)
    except MalformedError as exc:
        raise DecodeError("SAT: invalid integer") from exc


def _real(word, h):
    _need(isinstance(word, bytes), "expected a real number")
    h.stress_amount(len(word) / 32)
    h.strangeness(len(word), 80)  # ordinary doubles take fewer than 30 characters
    try:
        value = float(word)
    except ValueError as exc:
        raise DecodeError("SAT: invalid real number") from exc
    _need(math.isfinite(value), "non-finite real number")
    return value


class _Tokens:
    """Byte-counted strings are opaque. They may contain whitespace, # or $ references."""

    def __init__(self, data, h, start=0, end=None):
        self.data = data
        self.h = h
        self.pos = start
        self.end = len(data) if end is None else end

    def take(self):
        self.h.stress()
        token = _WORD.search(self.data, self.pos, self.end)
        if token is None:
            return b""
        self.h.charge(48 + token.end() - token.start())
        self.pos = token.end()
        word = token.group()
        if word.startswith(b"@"):
            self.string(word[1:])
            return None
        return word

    def string(self, length):
        size = _integer(length, self.h)
        end = self.pos + 1 + size
        _need(size >= 0 and end <= self.end and self.data[self.pos:self.pos + 1] in (b" ", b"\t"),
              "invalid counted string")
        _need(end == self.end or self.data[end] in _WHITE + b"#}", "invalid counted string boundary")
        self.pos = end

    def end_of_input(self):
        return _ENDING.match(self.data, self.pos, self.end) is not None


class _Document:
    def __init__(self, data, h):
        self.h = h
        self.records = {}
        self.bodies = []
        starts = [0]
        for _ in range(3):
            end = data.find(b"\n", starts[-1])
            _need(end >= 0, "incomplete header")
            starts.append(end + 1)
        header = _Tokens(data, h, 0, starts[1])
        version, count, roots, flags = (_integer(header.take(), h) for _ in range(4))
        _need(header.end_of_input() and count >= 0 and roots >= 0 and flags >= 0, "invalid header")
        if version != 700:
            raise UnsupportedError("SAT version %d is unsupported; expected 700" % version, code="SAT_VERSION")
        if flags & 1:
            raise UnsupportedError("SAT history streams are unsupported", code="SAT_HISTORY")

        metadata = _Tokens(data, h, starts[1], starts[2])
        for _ in range(3):
            word = metadata.take()
            if word is not None:
                metadata.string(word)
        _need(metadata.end_of_input(), "invalid header product fields")
        units = _Tokens(data, h, starts[2], starts[3])
        self.mm_per_unit, self.resolution, normal_resolution = (_real(units.take(), h) for _ in range(3))
        _need(units.end_of_input() and self.resolution > 0 and normal_resolution > 0, "invalid header resolution")
        self._read_records(_Tokens(data, h, starts[3]), count)

    def _read_records(self, tokens, count):
        while True:
            self.h.stress()
            word = tokens.take()
            if word == b"End-of-ACIS-data":
                _need(tokens.end_of_input(), "unexpected data after the end marker")
                break
            _need(word not in (b"", None), "missing or invalid end marker")
            index = len(self.records)
            if word.startswith(b"-"):
                index = -_integer(word, self.h)
                word = tokens.take()
            _need(isinstance(word, bytes) and _ENTITY.fullmatch(word) is not None, "invalid entity name")
            _need(index not in self.records, "duplicate entity #%d" % index)
            self.h.charge(192)
            record = [word]
            while True:
                token = tokens.take()
                if token == b"#":
                    break
                _need(token not in (b"", b"End-of-ACIS-data"), "unterminated entity #%d" % index)
                if isinstance(token, bytes) and token.startswith(b"$"):
                    token = _integer(token[1:], self.h)
                self.h.charge(16)
                record.append(token)
            self.records[index] = record
            if word == b"body":
                self.bodies.append(index)
        _need(count == 0 or len(self.records) == count, "record count disagrees with header")
        for index, record in self.records.items():
            self.h.stress_amount(len(record) / 16)
            for ref in record:
                if type(ref) is int:
                    _need(ref == _NULL or ref in self.records, "record #%d refers outside the file" % index)

    def record(self, index, kind=None, minimum=1):
        self.h.stress()
        _need(type(index) is int and index in self.records, "invalid entity reference")
        row = self.records[index]
        _need(kind is None or row[0] == kind, "record #%d has the wrong entity type" % index)
        _need(len(row) >= minimum, "incomplete record #%d" % index)
        return row

    def chain(self, index, kind, minimum):
        seen = set()
        while index != _NULL:
            row = self.record(index, kind, minimum)
            _need(index not in seen, "cycle in the %s chain" % kind.decode("ascii"))
            self.h.charge(48)
            seen.add(index)
            yield index, row
            index = row[4]


class _Placement:
    """Map ACIS model coordinates and metric parameters to the destination scene."""

    def __init__(self, doc, transform, unit_scale):
        self.scale = unit_scale
        self.rotation = Mat4.identity()
        self.translation = Vec3(0, 0, 0)
        if transform != _NULL:
            row = doc.record(transform, b"transform", 19)
            values = [_real(v, doc.h) for v in row[3:16]]
            x, y, z = (Vec3(*values[i:i + 3]) for i in (0, 3, 6))
            uniform = values[12]
            _require(uniform > 0 and row[17:19] == [b"no_reflect", b"no_shear"]
                     and all(abs(v.length() - 1) <= _NORM_TOL for v in (x, y, z))
                     and abs(x.dot(y)) <= _NORM_TOL and abs(x.dot(z)) <= _NORM_TOL
                     and abs(y.dot(z)) <= _NORM_TOL and x.cross(y).dot(z) > 0,
                     "unsupported SAT transform; expected a positive similarity")
            # The nine SAT values are the images of the coordinate basis, in order.
            self.rotation = Mat4((x.x, y.x, z.x, 0, x.y, y.y, z.y, 0, x.z, y.z, z.z, 0, 0, 0, 0, 1))
            self.translation = Vec3(*values[9:12]) * unit_scale
            self.scale *= uniform
        self.tolerance = doc.resolution * self.scale
        _require(math.isfinite(self.tolerance) and self.tolerance > 0, "SAT resolution is outside the scene length range")

    def direction(self, vector):
        return Vec3(*self.rotation.transform_dir(*vector))

    def point(self, vector):
        point = self.direction(vector * self.scale) + self.translation
        _require(all(math.isfinite(v) and math.ulp(v) <= self.tolerance for v in point),
                 "SAT coordinates exceed the target scene resolution")
        return point


def _sense(token):
    _need(token in (b"forward", b"reversed"), "invalid forward/reversed flag")
    return token == b"forward"


def _unit(vector):
    length = math.hypot(*vector)
    _need(math.isfinite(length) and length > 0, "degenerate direction")
    return Vec3(*(x / length for x in vector))


class _Boundary:
    """Restore one shell; references remain shared until the native boundary is complete."""

    def __init__(self, doc, placement):
        self.doc = doc
        self.h = doc.h
        self.placement = placement
        self.vertices = {}
        self.edges = {}
        self.coedges = {}

    def vec(self, fields):
        return Vec3(*(_real(v, self.h) for v in fields))

    def vertex(self, index):
        if index not in self.vertices:
            v = self.doc.record(index, minimum=6)
            _require(v[0] == b"vertex", "unsupported vertex record #%d" % index)
            p = self.doc.record(v[5], b"point", 7)
            self.h.charge(352)
            self.vertices[index] = BVertex(self.placement.point(self.vec(p[4:7])), self.placement.tolerance)
        return self.vertices[index]

    def edge(self, index):
        if index not in self.edges:
            row = self.doc.record(index, minimum=11)
            _require(row[0] == b"edge", "unsupported edge record #%d" % index)
            a, b = self.vertex(row[4]), self.vertex(row[6])
            t0, t1 = _real(row[5], self.h), _real(row[7], self.h)
            sign = 1 if _sense(row[10]) else -1
            cid = row[9]
            c = self.doc.record(cid)
            place = self.placement
            self.h.charge(768)
            if c[0] == b"straight-curve":
                _need(len(c) >= 12, "incomplete straight curve #%d" % cid)
                _require(c[10:] == [b"I", b"I"], "unsupported straight curve parameter bounds #%d" % cid)
                d = _unit(place.direction(self.vec(c[7:10]))) * sign
                curve = Line(place.point(self.vec(c[4:7])), d)
                t0, t1 = t0 * place.scale, t1 * place.scale
            elif c[0] == b"ellipse-curve":
                _need(len(c) >= 16, "incomplete ellipse #%d" % cid)
                _require(_real(c[13], self.h) == 1, "non-circular ellipse #%d" % cid)
                _require(c[14:] == [b"I", b"I"], "unsupported ellipse parameter bounds #%d" % cid)
                axis = _unit(place.direction(self.vec(c[7:10]))) * sign
                major = place.direction(self.vec(c[10:13]))
                u = _unit(major)
                _need(abs(u.dot(axis)) <= _NORM_TOL, "circle axis and major direction are not perpendicular")
                curve = Circle(place.point(self.vec(c[4:7])), math.hypot(*major) * place.scale, axis, u, axis.cross(u))
            else:
                raise AnalyticBoundaryError("unsupported curve %s #%d" % (c[0].decode("ascii"), cid))
            edge = BEdge(curve, a, b, t0, t1, place.tolerance)
            _check_edge(edge, place.tolerance)
            self.edges[index] = edge
        return self.edges[index]

    def surface(self, index, orientation, loops):
        s = self.doc.record(index)
        place = self.placement
        if s[0] == b"plane-surface":
            _need(len(s) >= 18, "incomplete plane #%d" % index)
            _require(s[13:] == [b"forward_v", b"I", b"I", b"I", b"I"], "unsupported plane frame #%d" % index)
            origin = place.point(self.vec(s[4:7]))
            axis = _unit(place.direction(self.vec(s[7:10])))
            u = _unit(place.direction(self.vec(s[10:13])))
            _need(abs(axis.dot(u)) <= _NORM_TOL, "plane directions are not perpendicular")
            return PlaneSurface(origin, axis, u), orientation
        if s[0] == b"cone-surface":
            _need(len(s) >= 24, "incomplete cone or cylinder #%d" % index)
            sine = _real(s[16], self.h)
            cosine = _real(s[17], self.h)
            kind = "cone" if sine else "cylinder"
            _require(_real(s[13], self.h) == 1 and s[14:16] == [b"I", b"I"]
                     and s[19:] == [b"forward", b"I", b"I", b"I", b"I"],
                     "unsupported %s frame #%d" % (kind, index))
            axis = _unit(place.direction(self.vec(s[7:10])))
            major = self.vec(s[10:13])
            _need(abs(axis.dot(_unit(place.direction(major)))) <= _NORM_TOL,
                  "%s directions are not perpendicular" % kind)
            radius = math.hypot(*major) * place.scale
            origin = place.point(self.vec(s[4:7]))
            outward = orientation == (cosine > 0)
            if sine == 0:
                _require(abs(cosine) == 1, "unsupported cylinder frame #%d" % index)
                return CylinderSurface(origin, axis, radius), outward
            _require(cosine != 0 and abs(math.hypot(sine, cosine) - 1) <= _NORM_TOL
                     and _real(s[18], self.h) > 0, "invalid cone angle or parameter scale #%d" % index)
            try:
                sections, _ = _cone_trim(loops, origin, axis, radius, sine / cosine, place.tolerance)
            except AnalyticBoundaryError as exc:
                raise AnalyticBoundaryError("cone #%d: %s" % (index, exc)) from None
            (z0, r0, _), (z1, r1, _) = sections
            return ConeSurface(origin + axis * z0, axis, r0, r1, z1 - z0), outward
        raise AnalyticBoundaryError("unsupported surface %s #%d" % (s[0].decode("ascii"), index))

    def loop(self, index, row):
        first = row[5]
        _need(first != _NULL, "empty loop #%d" % index)
        current = first
        coedges = []
        previous = None
        while True:
            r = self.doc.record(current, b"coedge", 11)
            _need(current not in self.coedges and r[9] == index, "invalid coedge ownership or cycle #%d" % current)
            _need(previous is None or r[5] == previous, "inconsistent previous coedge #%d" % current)
            _require(r[10] == _NULL, "unsupported pcurve on coedge #%d" % current)
            self.h.charge(288)
            ce = _new_coedge(self.edge(r[7]), _sense(r[8]))
            self.coedges[current] = ce
            coedges.append(ce)
            previous, current = current, r[4]
            if current == first:
                _need(self.doc.records[first][5] == previous, "coedge ring does not close")
                break
        return _link_loop(coedges)

    def shell(self, index, row):
        _require(row[5] == row[7] == _NULL, "unsupported subshell or wire #%d" % index)
        faces = []
        for fi, face in self.doc.chain(row[6], b"face", 11):
            _need(face[6] == index, "face #%d belongs to a different shell" % fi)
            _require(face[7] == _NULL and face[10] == b"single", "face #%d does not bound a solid" % fi)
            self.h.charge(704)
            loops = []
            for li, data in self.doc.chain(face[5], b"loop", 7):
                _need(data[6] == fi, "loop #%d belongs to a different face" % li)
                loops.append(self.loop(li, data))
            surface, orientation = self.surface(face[8], _sense(face[9]), loops)
            f = BFace(surface, loops, orientation)
            if type(surface) is PlaneSurface:
                for loop in loops:
                    loop.is_outer = _plane_loop_area(f, loop, self.placement.tolerance, self.h) > 0
            faces.append(f)
        for i, ce in self.coedges.items():
            self.h.stress()
            partner = self.doc.records[i][6]
            _require(partner != _NULL, "open shell at coedge #%d" % i)
            other = self.coedges.get(partner)
            _need(other is not None and self.doc.records[partner][6] == i and other.edge is ce.edge,
                  "invalid partner of coedge #%d" % i)
            ce.mate = other
        for vi, vertex in self.vertices.items():
            self.h.stress()
            edge = self.edges.get(self.doc.records[vi][4])
            _need(edge is not None and vertex in (edge.v_start, edge.v_end), "invalid incident edge of vertex #%d" % vi)
        for ei, edge in self.edges.items():
            self.h.stress()
            coedge = self.coedges.get(self.doc.records[ei][8])
            _need(coedge is not None and coedge.edge is edge, "invalid incident coedge of edge #%d" % ei)
        shell = BShell(faces)
        with self.h.scope():
            trims = _shell_loops(shell, self.placement.tolerance, self.h)
            seams = [(f, loops[0][0], loops[1][0]) for f, loops in trims.items()
                     if type(f.surface) in (CylinderSurface, ConeSurface) and len(f.loops) == 2]
            del trims
        if seams:
            self.h.charge(96 * len(seams))
            _sew_periodic_faces(seams, self.placement.tolerance, self.h)
            with self.h.scope():
                _shell_loops(shell, self.placement.tolerance, self.h)
        return shell


def _sew_periodic_faces(seams, tol, h):
    """Assign a common meridian to a connected family of full rims, then close each UV chart."""
    neighbors = {}
    for _, low, high in seams:
        h.stress()
        h.charge(224)
        neighbors.setdefault(low.edge, []).append(high.edge)
        neighbors.setdefault(high.edge, []).append(low.edge)
    visited = set()
    for rim in neighbors:
        if rim in visited:
            continue
        radial = rim.v_start.point - rim.curve.center
        pending = [rim]
        visited.add(rim)
        while pending:
            edge = pending.pop()
            h.stress()
            _require(all(ce.edge is edge for ce in edge.v_start.coedges), "circular rim has a shared seam vertex")
            c = edge.curve
            t = math.atan2(radial.dot(c.v_dir), radial.dot(c.u_dir))
            edge.v_start.point = c.point(t)
            edge.t0, edge.t1 = t, t + math.tau
            for other in neighbors[edge]:
                if other not in visited:
                    visited.add(other)
                    pending.append(other)
    for face, low, high in seams:
        h.stress()
        h.charge(1024)
        a, b = low.start_vertex(), high.start_vertex()
        d = b.point - a.point
        edge = BEdge(Line(a.point, d), a, b, 0, d.length(), tol)
        edge.flags.add("seam")
        up, down = _new_coedge(edge, True), _new_coedge(edge, False)
        up.mate, down.mate = down, up
        ring = _link_loop([low, up, high, down])
        ring.face = face
        face.loops = [ring]


def _solid_shells(shells, tol, h):
    """Confirm the exterior and any cavities with the existing CAD relation query."""
    outer = None
    voids = []
    minimum = tol * tol * tol
    for shell in shells:
        volume = _signed_volume(shell, tol, h)
        _require(math.isfinite(volume) and abs(volume) > minimum, "shell has no finite enclosed volume")
        if volume > 0:
            _require(outer is None, "lump has more than one outward shell")
            outer = shell
        else:
            voids.append(shell)
    _require(outer is not None, "lump has no outward shell")
    if voids:
        exterior = BRep([BSolid([outer])])
        cavities = []
        try:
            for void in voids:
                h.stress()
                h.charge(192)
                inside = BRep([BSolid([void])])
                rel = brep_relation(exterior, inside, tol=tol, h=h)
                _require(rel["b_in_a"] and not rel["crossing"], "a cavity is not enclosed by the outer shell")
                for previous in cavities:
                    rel = brep_relation(previous, inside, tol=tol, h=h)
                    _require(not any(rel[k] for k in ("crossing", "a_in_b", "b_in_a")), "cavities overlap or nest")
                cavities.append(inside)
        except UnsupportedError as exc:
            raise AnalyticBoundaryError("cannot verify cavity containment: %s" % exc) from exc
    return BSolid([outer, *voids])


def _prepare_lump(doc, index, row, placement, scene):
    shells = []
    for si, sr in doc.chain(row[5], b"shell", 9):
        _need(sr[8] == index, "shell #%d belongs to a different lump" % si)
        shells.append(_Boundary(doc, placement).shell(si, sr))
    _require(shells, "lump has no closed shell")
    h = doc.h
    solid = _solid_shells(shells, placement.tolerance, h)
    feature = ImportedSolid.from_solid(solid, placement.tolerance, h=h)
    body = CADBody(eps_overlap=1e-5 / scene.unit, stack=[feature])
    body.on_axes(scene.axes)
    mesh = body._mesh_in(h)
    # Keep the accepted boundary, its stored tables and the generated mesh in the
    # budget while subsequent lumps are parsed. The record graph and CAD scratch are temporary.
    points, edges, shell_data = feature.geometry
    occupied = 1024 + 512 * len(points) + 1280 * len(edges) + _geom_bytes(mesh)
    curved = False
    for faces in shell_data:
        for surface, _, loops in faces:
            h.stress()
            curved = curved or surface[0] in ("cylinder", "cone")
            occupied += 1024 + 192 * len(loops) + 256 * sum(len(uses) for _, uses in loops)
    return body, occupied, curved


def _publish(scene, parent, name, prepared, frame):
    """Prepare a detached subtree before the only attachment to the destination scene."""
    before = (scene._next_id, scene._next_salt, scene.node_count, scene._live_bytes)
    root = None
    try:
        root = scene._mk_node(name, Empty(name), rotation=frame.quat)
        for label, body in prepared:
            scene.add_body(body, parent=root, name=label)
        scene.check.ignore(root, "FLOATING")
        scene._attach(root, parent)
    except BaseException:
        if root is not None:
            scene.check.unignore(root, "FLOATING")
            if root.parent is not None and root.parent.children and root.parent.children[-1] is root:
                root.parent.children.pop()
            root.parent = None
        scene._next_id, scene._next_salt, scene.node_count, scene._live_bytes = before
        raise
    return root


def decode_sat(data, scene=None, name="sat", limits=None, parent=None, *, axes=None, h=None):
    """Read analytic SAT 7.0 solids into editable CAD bodies; return scene and a report."""
    if not isinstance(name, str) or not name:
        raise MalformedError("SAT import: name must be a non-empty string")
    if parent is not None and (scene is None or not isinstance(parent, Node) or parent._scene is not scene):
        raise MalformedError("SAT import: parent must belong to the destination scene")
    if axes is not None:
        axes = Axes.of(axes)
    if scene is not None and scene._active_h is not None:
        h = scene.h
    if h is None and scene is not None:
        h = _builder_h(None, limits) if limits is not None else scene._new_creature()
        if limits is not None:
            h.charge(scene._live_bytes)
    h = _builder_h(h, limits)
    report = Report()
    with h.scope():
        size = data.nbytes if isinstance(data, memoryview) else len(data) if isinstance(data, (bytes, bytearray)) else 0
        h.stress()
        h.stress_amount(size / 512)
        if not isinstance(data, bytes):
            h.charge(size)
        doc = _Document(as_bytes(data, "SAT"), h)
        mm = doc.mm_per_unit
        if mm <= 0:
            mm = 1.0
            report.note("SAT units unspecified; assumed millimetres")
        if scene is None:
            live = 0
            scene = Scene(unit=mm * 0.001, limits=limits, _h=h)
        else:
            live = scene._live_bytes
        scale = mm * 0.001 / scene.unit
        _need(math.isfinite(scale) and scale > 0, "units are outside the scene length range")
        with scene._process(shared=h):
            cursor = parent
            while cursor is not None and cursor is not scene.root:
                h.stress()
                cursor = cursor.parent
            if parent is not None and cursor is None:
                raise MalformedError("SAT import: detached parent")
            frame = file_frame(report, "SAT", axes, scene.axes)
            prepared = _prepare_bodies(doc, scene, name, scale, report)
            root = _publish(scene, parent, name, prepared, frame)
    h.charge(scene._live_bytes - live)
    return ImportResult(scene, root, report)


def _prepare_bodies(doc, scene, name, scale, report):
    h = doc.h
    prepared = []
    labels = set()
    for index in doc.bodies:
        row = doc.record(index, b"body", 7)
        label = "body #%d" % index
        h.charge(256)
        try:
            _require(row[4] != _NULL and row[5] == _NULL, "body has a wire or no solid lump")
            placement = _Placement(doc, row[6], scale)
        except AnalyticBoundaryError as exc:
            report.skip(label, str(exc))
            continue
        for lump, entry in doc.chain(row[4], b"lump", 7):
            _need(lump not in labels and entry[6] == index, "invalid lump ownership #%d" % lump)
            labels.add(lump)
            h.charge(512 + 4 * len(name))
            piece = "%s / lump #%d" % (label, lump)
            try:
                with h.scope():
                    body, occupied, curved = _prepare_lump(doc, lump, entry, placement, scene)
            except AnalyticBoundaryError as exc:
                report.skip(piece, str(exc))
                continue
            h.charge(occupied)
            prepared.append(("%s.%d" % (name, len(prepared) + 1), body))
            report.note("SAT %s (%s)" % (piece, "analytic" if curved else "planar faces"))
    if not prepared:
        raise UnsupportedError("SAT import: no representable solid bodies\n" + report.text(), code="SAT_NO_BODIES")
    attrs = {}
    for row in doc.records.values():
        h.stress()
        kind = row[0]
        if kind.endswith(b"-attrib") or kind in (b"bdycol-kcp", b"eye_refinement"):
            h.charge(96)
            attrs[kind] = attrs.get(kind, 0) + 1
    for kind, count in sorted(attrs.items()):
        report.skip("SAT attribute %s ×%d" % (kind.decode("ascii"), count), "metadata is not imported")
    return prepared
