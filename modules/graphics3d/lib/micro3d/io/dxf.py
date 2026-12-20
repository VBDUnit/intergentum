# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Text DXF. Keep source curves in drawing space until choosing a CAD or spline consumer."""
import math

from ..cad.contours import build_contours
from ..cad.sketch2d import Arc2, Circle2, Seg2, Sketch
from ..core.axes import Axes
from ..core.errors import MalformedError, UnsupportedError
from ..core.linalg import Vec3
from ..core.limits import _builder_h
from ..scene.entity import Empty, _proc_fn
from ..scene.scene import Scene
from ..scene.spline import Shape, Spline, SplineVertex
from .common import ExportResult, Format, ImportResult, Report, as_bytes, export_frames, file_frame, register, unchecked_groups

# Metres per drawing unit, in the order of the DXF $INSUNITS enumeration.
_UNITS = (None, .0254, .3048, 1609.344, .001, .01, 1., 1000., 2.54e-8, .0000254,
          .9144, 1e-10, 1e-9, 1e-6, .1, 10., 100., 1e9, 149597870700., 9.4607304725808e15,
          3.085677581491367e16, 1200/3937, 100/3937, 3600/3937, 6336000/3937)
_PAIRS = 50_000_000
_SPLINE = 100_000
_X, _Y, _Z = Vec3(1, 0, 0), Vec3(0, 1, 0), Vec3(0, 0, 1)


def _require(ok, reason):
    if not ok:
        raise MalformedError("DXF: " + reason)


def _number(raw, cast=float):
    try:
        v = cast(raw)
    except (ValueError, TypeError):
        raise MalformedError("DXF: missing or invalid %s" % cast.__name__) from None
    if cast is float:
        _require(math.isfinite(v), "non-finite coordinate or parameter")
    return v


def _records(data, h):
    """Tokenize a text drawing, keeping repeated codes in input order."""
    if data.startswith(b"AutoCAD Binary DXF"):
        raise UnsupportedError("DXF: binary is not supported (save as text)")
    h.stress_amount(1 + len(data)/256)
    h.charge(12 * len(data))
    lines = data.decode("utf-8-sig", "replace").splitlines()
    h.strangeness(len(lines) // 2, _PAIRS)
    h.charge(160 * len(lines))
    if len(lines) % 2 and not lines[-1].strip():
        lines.pop()
    _require(len(lines) % 2 == 0, "missing group value")
    kind, group = None, []
    for i in range(0, len(lines), 2):
        h.stress()
        code = _number(lines[i].strip(), int)
        value = lines[i+1].strip()
        if code == 999:
            continue
        if code == 0:
            if kind is not None:
                yield kind, group
            kind, group = value.upper(), []
        else:
            _require(kind is not None, "group outside a record")
            group.append((code, value))
    if kind is not None:
        yield kind, group


def _document(data, h, report, include, exclude, *, exact=False):
    if include and exclude:
        raise MalformedError("DXF: specify either include or exclude layers")
    def layers(values):
        if values is None:
            return set()
        _require(isinstance(values, (tuple, list, set)) and all(type(v) is str for v in values),
                 "expected a list of layer names")
        h.charge(192 * len(values))
        return {v.casefold() for v in values}
    yes, no = layers(include), layers(exclude)
    section = poly = None
    ended = False
    source = 0
    entities = []
    ignored = 0
    for kind, group in _records(as_bytes(data, "decode_dxf"), h):
        _require(not ended, "data after EOF")
        if poly is not None:
            if kind == "SEQEND":
                entities.append(("POLYLINE", *poly))
                poly = None
            else:
                _require(kind == "VERTEX", "POLYLINE missing SEQEND")
                poly[1].append(dict(group))
        elif kind == "SECTION":
            _require(section is None and group and group[0][0] == 2, "invalid SECTION")
            section = group[0][1].upper()
            if section == "HEADER":
                for i, pair in enumerate(group):
                    if pair == (9, "$INSUNITS"):
                        _require(i+1 < len(group) and group[i+1][0] == 70, "invalid $INSUNITS")
                        source = _number(group[i+1][1], int)
                        _require(0 <= source < len(_UNITS), "unsupported $INSUNITS")
        elif kind == "ENDSEC":
            _require(section is not None, "extra ENDSEC")
            section = None
        elif kind == "EOF":
            _require(section is None, "missing ENDSEC")
            ended = True
        elif section == "ENTITIES":
            if kind == "POLYLINE":
                poly = (group, [])
            elif kind in ("VERTEX", "SEQEND"):
                raise MalformedError("DXF: orphan " + kind)
            else:
                entities.append((kind, group, None))
    _require(ended and section is None, "incomplete drawing (expected EOF)")
    unit = _UNITS[source] or .001
    report.note("units $INSUNITS=%d" % source if source else "no drawing units; assuming millimetres")
    paths = []
    missing = {}
    for kind, group, vertices in entities:
        fields = dict(group)
        layer = fields.get(8, "0").casefold()
        if (yes and layer not in yes) or layer in no:
            ignored += 1
            continue
        h.stress_amount(1 + len(group) + len(vertices or ()))
        h.charge(1024 + 320 * (len(group) + len(vertices or ())))
        try:
            if _number(fields.get(67, 0), int):
                raise UnsupportedError("paper space")
            if _number(fields.get(39, 0)):
                raise UnsupportedError("nonzero thickness")
            if exact and kind == "SPLINE":
                raise UnsupportedError("SPLINE cannot be represented exactly in a line/arc sketch")
            pieces, closed = _entity(kind, fields, group, vertices, h, report)
        except UnsupportedError as exc:
            what = (kind, str(exc))
            missing[what] = missing.get(what, 0) + 1
            continue
        _require(pieces and all(math.isfinite(x) for seg in pieces for p in seg[:3] for x in p),
                 "%s: empty or non-finite curve" % kind)
        paths.append((kind, pieces, closed))
    if ignored:
        report.note("filtered out by layer", ignored)
    for (kind, why), count in sorted(missing.items()):
        report.skip("%s ×%d" % (kind, count), why)
    if not paths:
        raise UnsupportedError("DXF: no supported outlines on the selected layers\n" + report.text())
    if missing:
        report.warning = "Partial DXF import: omitted entities = %d" % sum(missing.values())
    return paths, unit


def _vec(g, code=10):
    return Vec3(_number(g.get(code)), _number(g.get(code+10)), _number(g.get(code+20, 0)))


def _normal(g):
    n = Vec3(*(_number(g.get(c, int(c == 230))) for c in (210, 220, 230)))
    size = math.hypot(*n)
    _require(math.isfinite(size) and size > 0, "invalid extrusion vector")
    return Vec3(*(v / size for v in n))


def _basis(n):
    # DXF arbitrary axis algorithm, including the near-pole convention.
    ref = _Y if max(abs(n.x), abs(n.y)) < 1 / 64 else _Z
    x = ref.cross(n).normalized()
    return x, n.cross(x)


def _angles(start, end):
    d = end - start
    _require(0 < abs(d) <= math.tau + 1e-12, "invalid arc span")
    return math.remainder(start, math.tau), math.tau if abs(d) >= math.tau else d % math.tau


def _segments(points, bulges, closed, n):
    _require(len(points) >= 2, "fewer than two vertices")
    result = []
    for i in range(len(points) if closed else len(points)-1):
        a, b = points[i], points[(i+1) % len(points)]
        amount = bulges[i]
        if not amount:
            if tuple(a) != tuple(b):
                result.append((a, b))
            continue
        chord = b - a
        _require(chord.length() > 0, "bulge without chord")
        center = a + chord * .5 + n.cross(chord) * ((1/amount - amount) * .25)
        u = a - center
        sweep = 4 * math.atan(amount)
        _require(0 < abs(sweep) < math.tau, "bulge outside numeric resolution")
        result.append((center, u, n.cross(u), 0., sweep))
    return result, closed


def _entity(kind, g, pairs, vertices, h, report):
    # A line is (A,B). A conic is C + U cos(t) + V sin(t), with a signed sweep.
    if kind == "LINE":
        a, b = _vec(g), _vec(g, 11)
        _require(tuple(a) != tuple(b), "zero-length LINE")
        return [(a, b)], False
    if kind == "SPLINE":
        return _spline(g, pairs, h, report)
    if kind not in ("ARC", "CIRCLE", "ELLIPSE", "LWPOLYLINE", "POLYLINE"):
        raise UnsupportedError("not a supported model-space outline (explode block references first)"
                               if kind == "INSERT" else "not a supported model-space outline")
    n = _normal(g)
    x, y = _basis(n)
    def world(p):
        return x * p.x + y * p.y + n * p.z
    if kind in ("CIRCLE", "ARC", "ELLIPSE"):
        size = _number(g.get(40))
        _require(size > 0, "nonpositive radius or axis ratio")
        center = _vec(g)
        if kind == "ELLIPSE":
            u = _vec(g, 11)
            _require(size <= 1 and u.length() > 0 and abs(n.dot(u)) <= u.length() * 1e-10,
                     "invalid ellipse axes")
            v = n.cross(u) * size
            start, sweep = _angles(_number(g.get(41, 0)), _number(g.get(42, math.tau)))
        else:
            center, u, v = world(center), x * size, y * size
            start, sweep = (0., math.tau) if kind == "CIRCLE" else _angles(
                math.radians(_number(g.get(50))), math.radians(_number(g.get(51))))
        return [(center, u, v, start, sweep)], sweep == math.tau
    flags = _number(g.get(70, 0), int)
    if flags & (2 | 4 | 16 | 64):
        raise UnsupportedError("fitted polyline or polygon mesh")
    if vertices is None:
        vertices = []
        for k, v in pairs:
            if k == 10:
                vertices.append({})
            if k in (10, 20, 42, 40, 41):
                _require(vertices and k not in vertices[-1], "unordered LWPOLYLINE fields")
                vertices[-1][k] = v
        _require(_number(g.get(90, len(vertices)), int) == len(vertices), "wrong polyline vertex count")
    if _number(g.get(43, 0)) or any(_number(q.get(k, 0)) for q in [g, *vertices] for k in (40, 41)):
        raise UnsupportedError("polyline width would be lost")
    bulge = [_number(q.get(42, 0)) for q in vertices]
    if flags & 8:
        _require(kind == "POLYLINE" and not any(bulge), "3D POLYLINE cannot have bulges")
        pts = [_vec(q) for q in vertices]
    else:
        z = _number(g.get(38 if kind == "LWPOLYLINE" else 30, 0))
        if kind == "POLYLINE":
            _require(all(not (_number(q.get(70, 0), int) & 32) and
                         _number(q.get(30, 0)) in (0., z) for q in vertices),
                     "2D POLYLINE cannot have independent 3D vertices")
        pts = [world(Vec3(_number(q.get(10)), _number(q.get(20)), z)) for q in vertices]
    return _segments(pts, bulge, bool(flags & 1), n)


def _flat_points(net, tolerance, h):
    """Positive homogeneous Bezier controls bound the curve by their convex hull."""
    stack = [net]
    while stack:
        h.stress_amount(1 + len(net)**2)
        h.charge(96)
        controls = stack.pop()
        pts = [Vec3(*(v / p[3] for v in p[:3])) for p in controls]
        a, b = pts[0], pts[-1]
        ab = b - a
        sq = ab.dot(ab)
        _require(math.isfinite(sq), "unresolved curve span")
        def deviation(p):
            t = max(0., min(1., (p-a).dot(ab) / sq)) if sq else 0.
            return (p-a-ab*t).length()
        if all(deviation(p) <= tolerance for p in pts[1:-1]):
            h.charge(320)
            yield b
            continue
        h.charge(416 * len(net))
        original = controls
        left, right = [], []
        while controls:
            left.append(controls[0])
            right.append(controls[-1])
            controls = [tuple(.5*x + .5*y for x,y in zip(p,q)) for p,q in zip(controls, controls[1:])]
        _require(left != original and right[::-1] != original, "unresolved curve subdivision")
        stack.extend((right[::-1], left))


def _spline(g, pairs, h, report):
    def column(code):
        return [_number(v) for k,v in pairs if k == code]
    degree = _number(g.get(71), int)
    knots, weights = column(40), column(41)
    xs, ys, zs = column(10), column(20), column(30)
    count = len(xs)
    h.strangeness(count, _SPLINE)
    if not count and 11 in g:
        raise UnsupportedError("SPLINE with fit points only has no control net")
    _require(1 <= degree <= 10 and count > degree and len(ys) == count and len(zs) in (0, count)
             and len(knots) == count + degree + 1 and _number(g.get(72, len(knots)), int) == len(knots)
             and _number(g.get(73, count), int) == count, "SPLINE: degree, knots and controls disagree")
    _require(len(weights) in (0, count) and all(w > 0 for w in weights), "SPLINE: invalid rational weights")
    _require(all(a <= b for a,b in zip(knots, knots[1:])) and knots[degree] < knots[count]
             and all(knots[i] < knots[i+degree+1] for i in range(count)),
             "SPLINE: invalid knots")
    h.stress_amount(count * (degree+1)**3)
    h.charge(512 * count)
    points = list(zip(xs, ys, zs or [0.]*count))
    net = [(x*w, y*w, z*w, w) for (x,y,z), w in zip(points, weights or [1.]*count)]
    _require(all(math.isfinite(v) for p in net for v in p), "SPLINE: non-finite homogeneous point")
    extent = max(max(col)-min(col) for col in zip(*points))
    _require(math.isfinite(extent) and extent * 1e-5 > 0, "SPLINE: invalid extent")
    tol = extent * 1e-5
    def blossom(i, j):
        # The j-th Bezier control on this knot span is the polar form
        # evaluated with k-j left and j right arguments.
        row = net[i-degree:i+1]
        for r in range(1, degree+1):
            t = knots[i + int(r > degree-j)]
            for m in range(degree, r-1, -1):
                a = i + m - degree
                u = (t-knots[a]) / (knots[a+degree+1-r]-knots[a])
                row[m] = tuple((1-u)*x+u*y for x,y in zip(row[m-1], row[m]))
        return row[degree]
    path = []
    for i in range(degree, count):
        if knots[i] == knots[i+1]:
            continue
        curve = [blossom(i, j) for j in range(degree+1)]
        p = Vec3(*(v / curve[0][3] for v in curve[0][:3]))
        if path:
            _require((path[-1]-p).length() <= tol, "discontinuous SPLINE")
        else:
            path.append(p)
        path.extend(_flat_points(curve, tol, h))
    closed = bool(_number(g.get(70, 0), int) & 3)
    if closed:
        _require((path[0]-path[-1]).length() <= tol, "open endpoints on closed SPLINE")
        path.pop()
    report.note("SPLINE converted to chords, control hull tolerance %g drawing units" % tol)
    return _segments(path, [0.]*len(path), closed, _Z)


def decode_dxf_profiles(data, *, tol=1e-6, include=None, exclude=None, unit=.001, h=None):
    """Strict XY CAD regions in target units, with holes. No implicit projection or closing line."""
    h = _builder_h(h)
    _require(math.isfinite(tol) and tol > 0 and math.isfinite(unit) and unit > 0, "invalid tolerance or unit")
    report = Report()
    paths, source = _document(data, h, report, include, exclude, exact=True)
    if report.skipped:
        raise UnsupportedError("DXF: incomplete sketch; filter layers or explode unsupported objects\n" + report.text())
    scale = source / unit
    def xy(p):
        if abs(p.z * scale) > tol:
            raise UnsupportedError("DXF: expected an XY sketch at Z=0; use scene import for positioned curves")
        return (p.x * scale, p.y * scale)
    entities = []
    for _, pieces, _ in paths:
        h.stress_amount(1 + len(pieces))
        h.charge(512 * len(pieces))
        for seg in pieces:
            if len(seg) == 2:
                entities.append(Seg2(xy(seg[0]), xy(seg[1])))
                continue
            center, u, v, start, sweep = seg
            a, b = xy(u), xy(v)
            radius = math.hypot(*a)
            if abs(radius - math.hypot(*b)) > 8 * math.ulp(radius):
                raise UnsupportedError("DXF: elliptical arc cannot be represented as a circular CAD arc")
            if sweep == math.tau:
                entities.append(Circle2(xy(center), radius))
            else:
                sign = 1 if u.cross(v).z > 0 else -1
                begin = math.atan2(a[1], a[0]) + start * sign
                entities.append(Arc2(xy(center), radius, begin, begin + sweep * sign))
    return build_contours(Sketch("DXF", None, entities, tol), h)


def _vertices(pieces, closed, scale, frame, h):
    """One cubic per at most 45 degrees. Handles are relative, positions absolute."""
    def place(p):
        coords = frame.vector(tuple(p * scale))
        _require(all(map(math.isfinite, coords)), "coordinate exceeds scene range")
        return coords
    verts = []
    incoming = None
    for seg in pieces:
        h.stress()
        if len(seg) == 2:
            verts.append([place(seg[0]), incoming, None])
            end, incoming = place(seg[1]), None
            continue
        c, u, v, start, sweep = seg
        n = max(1, math.ceil(abs(sweep) / (math.pi / 4)))
        h.charge(n*896)
        step = sweep / n
        k = (4/3) * math.tan(step/4)
        for i in range(n+1):
            t = start + step * i
            end = place(c + u*math.cos(t) + v*math.sin(t))
            handle = (v*math.cos(t) - u*math.sin(t)) * k
            if i != n:
                verts.append([end, incoming if i == 0 else place(handle * -1.), place(handle)])
            incoming = place(handle * -1.)
    if closed:
        verts[0][1] = incoming
    else:
        verts.append([end, incoming, None])
    _require(len(verts) >= 2, "degenerate outline")
    return [SplineVertex(p, "bezier_corner" if left or right else "corner", left, right)
            for p, left, right in verts]


def _shapes(splines, frame, h):
    """Use the same containment tree as the CAD sketcher, independent of record order."""
    lookup = {}
    entities = []
    plane = None
    for _, sp in splines:
        if not sp.closed:
            continue
        points = [frame.inv_vector(p) for p in sp.flatten(h)[0]]
        h.charge(512 * len(points))
        for a,b in zip(points, points[1:] + points[:1]):
            if plane is None:
                plane = a[2]
            _require(abs(a[2] - plane) <= 1e-9, "as_shape needs coplanar drawing-XY outlines")
            edge = Seg2(a[:2], b[:2])
            entities.append(edge)
            lookup[edge] = sp
    if entities:
        for outer in build_contours(Sketch("DXF", None, entities, 1e-9), h):
            yield Shape([lookup[c.entities[0]] for c in [outer, *outer.holes]])


def decode_dxf(data, scene=None, name="dxf", limits=None, parent=None, as_shape=False, *, axes=None, h=None):
    """Read model-space curves. Convert OCS to WCS before framing and scaling the drawing."""
    if scene is not None and scene._active_h is not None:
        h = scene.h
    if h is None and scene is not None:
        h = scene._new_creature() if limits is None else _builder_h(None, limits)
        if limits is not None:
            h.charge(scene._live_bytes)
    h = _builder_h(h, limits)
    rep = Report()
    fresh = scene is None
    with h.scope():
        paths, source = _document(data, h, rep, None, None)
        if fresh:
            scene = Scene(limits, unit=source, _h=h)
        frame = file_frame(rep, "DXF", axes or Axes.Z, scene.axes)
        scale = source / scene.unit
        splines = []
        conics = 0
        for kind, pieces, closed in paths:
            h.charge(1024 + 640*len(pieces))
            conics += sum(len(seg) == 5 for seg in pieces)
            vs = _vertices(pieces, closed, scale, frame, h)
            splines.append((kind, Spline(vs, closed=closed)))
        if conics:
            rep.note("conic arcs approximated by cubic Beziers (up to 45 degrees each)", conics)
        if as_shape:
            shapes = list(_shapes(splines, frame, h))
            splines = [("shape", shape) for shape in shapes] + [(k,s) for k,s in splines if not s.closed]
        count = len(paths)
        del paths
    with scene._process(shared=h), scene.appending(parent or scene.root):
        if fresh:
            h.charge(scene._live_bytes)
        cursor = parent
        while cursor is not None and cursor is not scene.root:
            h.stress()
            cursor = cursor.parent
        _require(parent is None or cursor is not None, "detached parent")
        top = scene.add(Empty(name), parent, name)
        for i, (kind, sp) in enumerate(splines):
            h.stress()
            scene.add(sp, top, "%s_%d" % (kind, i))
        rep.note("curves", count)
        unchecked_groups(scene, top)
    return ImportResult(scene, top, rep)


def _chords(sp, matrix, frame, scale, tolerance, h):
    """Bound world-space chord error in millimetres after the node transform."""
    def place(p):
        point = frame.vector(matrix.transform_point(*p))
        result = Vec3(*(v * scale for v in point))
        _require(all(map(math.isfinite, result)), "non-finite transformed vertex")
        return result
    n = len(sp.verts)
    h.stress_amount(1 + n)
    h.charge(896*n)
    handles = sp._auto_handles()
    points = [place(sp.verts[0].p)]
    curves = 0
    for i in range(n if sp.closed else n-1):
        a, b = sp.verts[i], sp.verts[(i+1) % n]
        left, right = handles[i][1], handles[(i+1) % n][0]
        if left is None and right is None:
            points.append(place(b.p))
        else:
            curves += 1
            q = (a.p, Vec3(*a.p) + Vec3(*(left or (0,0,0))),
                 Vec3(*b.p) + Vec3(*(right or (0,0,0))), b.p)
            points.extend(_flat_points([(*place(p), 1.) for p in q], tolerance, h))
    if sp.closed:
        points.pop()
    _require(len(points) >= (3 if sp.closed else 2) and
             all(tuple(p) != tuple(points[i-1]) for i,p in enumerate(points) if i or sp.closed),
             "polyline collapses at output precision; reduce chord tolerance")
    return points, curves


@_proc_fn
def encode_dxf(scene, node=None, *, report=None, tolerance=.01, axes=None):
    """R12 POLYLINE in millimetres. Cubic chord tolerance is also in millimetres."""
    h = scene.h
    rep = report if report is not None else Report()
    export_frames(scene, node)
    _require(math.isfinite(tolerance) and tolerance > 0, "positive chord tolerance required")
    frame = file_frame(rep, "DXF", axes or Axes.Z, scene.axes, export=True)
    out = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009",
           "0", "ENDSEC", "0", "SECTION", "2", "TABLES",
           "0", "TABLE", "2", "LTYPE", "70", "1",
           "0", "LTYPE", "2", "CONTINUOUS", "70", "0", "3", "Solid line",
           "72", "65", "73", "0", "40", "0", "0", "ENDTAB",
           "0", "TABLE", "2", "LAYER", "70", "1",
           "0", "LAYER", "2", "0", "70", "0", "62", "7", "6", "CONTINUOUS",
           "0", "ENDTAB", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    count = curves = 0
    for nd in scene.iter_nodes(node):
        h.stress()
        p = nd.payload
        if isinstance(p, Spline):
            splines = [p]
        elif isinstance(p, Shape):
            splines = p.splines
        else:
            if p is not None and not isinstance(p, Empty):
                rep.skip(nd.name, "R12 export takes outlines only")
            continue
        matrix = nd.world_matrix()
        for sp in splines:
            points, n = _chords(sp, matrix, frame, scene.unit * 1000, tolerance, h)
            h.charge(1024 + 640*len(points))
            h.stress_amount(1 + len(points))
            z = points[0].z
            spatial = any(q.z != z for q in points)
            flags = int(sp.closed) | (8 if spatial else 0)
            out += ["0", "POLYLINE", "8", "0", "66", "1", "10", "0", "20", "0",
                    "30", "0" if spatial else repr(z), "70", str(flags)]
            for q in points:
                out += ["0", "VERTEX", "8", "0", "10", repr(q.x), "20", repr(q.y),
                        "30", repr(q.z) if spatial else "0"]
                # Omit the default VERTEX flags. Some R12 readers otherwise
                # replace the parent POLYLINE closed bit with the last zero.
                if spatial:
                    out += ["70", "32"]
            out += ["0", "SEQEND", "8", "0"]
            count += 1
            curves += n
    if not count:
        raise UnsupportedError("DXF: no splines or shapes to export")
    if rep.skipped:
        rep.warning = "Partial DXF export: only spline and shape outlines were written"
    rep.note("R12 POLYLINE in millimetres (no $INSUNITS in R12)", count)
    if curves:
        rep.note("Bezier segments converted to chords, tolerance %g mm" % tolerance, curves)
    out += ["0", "ENDSEC", "0", "EOF"]
    return ("\r\n".join(out) + "\r\n").encode("ascii")


def _write(scene, node=None, name="scene", report=None, **options):
    rep = report if report is not None else Report()
    data = encode_dxf(scene, node, report=rep, **options)
    filename = name if name.lower().endswith(".dxf") else name + ".dxf"
    return ExportResult({filename: data}, filename, rep)


register(Format("dxf", (".dxf",), decode_dxf, _write, shared_decode=True))
