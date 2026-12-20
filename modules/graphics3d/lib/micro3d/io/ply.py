# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""io.ply — PLY (текстовый и двоичный): декод из БАЙТОВ и энкод (АРХ_IO §1, §5)."""
import math
import array as _array
import struct as _struct

from ..core.linalg import normal_matrix
from ..core.colorspace import unit_to_byte
from ..core.errors import (MalformedError, UnsupportedError)
from ..mesh.geometry import PolyMesh
from ..mesh.sets import (PointSet)
from .common import mesh_export_nodes, require_faces
from .common import Format, ImportResult, Report, as_bytes, file_frame, register
from .obj import _faces_of
from ..scene.entity import (_proc_fn)
from ..scene.scene import (Scene)


# ─────────────────────────────────────────────────────────────────────────────
# 18. ФОРМАТ PLY (ascii) — декод и энкод. Меши (с нормалями) и ОБЛАКА ТОЧЕК
#     (с цветами) — мостик к point clouds / 3DGS. Бинарный PLY — следующим шагом.
#     §25: счётчики из заголовка заряжают серотонин ДО чтения тела (верь худшему).
# ─────────────────────────────────────────────────────────────────────────────

_PLY_TYPE = {
    "char": ("b", 1), "int8": ("b", 1), "uchar": ("B", 1), "uint8": ("B", 1),
    "short": ("h", 2), "int16": ("h", 2), "ushort": ("H", 2), "uint16": ("H", 2),
    "int": ("i", 4), "int32": ("i", 4), "uint": ("I", 4), "uint32": ("I", 4),
    "float": ("f", 4), "float32": ("f", 4), "double": ("d", 8), "float64": ("d", 8),
}


_PLY_FLOAT = ("float", "float32", "double", "float64")
_P_COUNT = 10 ** 8             # заявленных вершин/граней: тяжело 10⁷ → ×10
_P_FACE = 4096                 # вершин в грани: норма 3–8, тяжело ≈ 400 → ×10


def _index_prop(props):
    """Номер свойства-списка индексов грани (vertex_indices / vertex_index, иначе первый список)."""
    lists = [k for k, p in enumerate(props) if p[0] == "list"]
    if not lists:
        raise MalformedError("PLY: face has no index list")
    for k in lists:
        if props[k][-1] in ("vertex_indices", "vertex_index"):
            return k
    return lists[0]


def _build(scene, name, parent, positions, normals, colors, faces, have_n, have_c, h):
    """Грани есть — PolyMesh n-угольников (ear_clip ядра при триангуляции) с нормалями и цветами
    вершин; нет — облако точек."""
    if not faces:
        return scene.add_points(positions, parent=parent, name=name, colors=colors if have_c else None)
    vc = len(positions) // 3
    ch = {}
    if have_n:
        ch["normal"] = (3, _array.array("f", normals))
    if have_c:
        ch["color"] = (3, _array.array("f", colors))
    pm = PolyMesh.from_faces(h, _array.array("f", positions), vc, faces, channels=ch or None)
    return scene.add_body(pm, parent=parent, name=name)


def _ply_body_binary(elements, buf, endian, h):
    """Разбор бинарного тела PLY. → (positions, normals, colors, indices, have_n, have_c)."""
    n = len(buf)
    off = 0
    unpack = _struct.unpack_from
    positions = []; normals = []; colors = []; indices = []
    have_n = False; have_c = False
    for el in elements:
        props = el["props"]; names = [p[-1] for p in props]
        if el["name"] == "vertex":
            layout = []
            for p in props:
                if p[0] == "list":
                    raise MalformedError("PLY: a list property on vertex is not supported")
                tc = _PLY_TYPE.get(p[1])
                if tc is None:
                    raise UnsupportedError("PLY type %r" % (p[1],))
                layout.append((endian + tc[0], tc[1]))
            ix = names.index("x"); iy = names.index("y"); iz = names.index("z")
            inx = names.index("nx") if "nx" in names else -1
            iny = names.index("ny") if "ny" in names else -1
            inz = names.index("nz") if "nz" in names else -1
            ir = names.index("red") if "red" in names else -1
            ig = names.index("green") if "green" in names else -1
            ib = names.index("blue") if "blue" in names else -1
            cdiv = 1.0 if (ir >= 0 and props[ir][1] in _PLY_FLOAT) else 255.0
            for v in range(el["count"]):
                vals = []
                for (fc, sz) in layout:
                    if off + sz > n:
                        raise MalformedError("PLY binary: not enough data (vertex)")
                    vals.append(unpack(fc, buf, off)[0]); off += sz
                positions.extend((float(vals[ix]), float(vals[iy]), float(vals[iz])))
                if inx >= 0:
                    normals.extend((float(vals[inx]), float(vals[iny]), float(vals[inz])))
                    have_n = True
                if ir >= 0:
                    colors.extend((vals[ir] / cdiv, vals[ig] / cdiv, vals[ib] / cdiv))
                    have_c = True
                if (v & 0x3fff) == 0:
                    h.stress()
                    h.stress_amount(15)
        elif el["name"] == "face":
            nv = len(positions) // 3
            ii = _index_prop(props)
            for _f in range(el["count"]):
                fidx = []
                for k, p in enumerate(props):
                    if p[0] == "list":
                        ct = _PLY_TYPE.get(p[1]); it_ = _PLY_TYPE.get(p[2])
                        if ct is None or it_ is None:
                            raise UnsupportedError("PLY face: list type")
                        if off + ct[1] > n:
                            raise MalformedError("PLY binary: not enough (face count)")
                        cnt = unpack(endian + ct[0], buf, off)[0]; off += ct[1]
                        if cnt < 0:
                            raise MalformedError("PLY: negative list length")
                        h.strangeness(cnt, _P_FACE)
                        isz = it_[1]
                        if off + cnt * isz > n:
                            raise MalformedError("PLY binary: not enough (face idx)")
                        if k == ii:
                            fidx = list(_struct.unpack_from(endian + it_[0] * cnt, buf, off))
                        off += cnt * isz
                    else:
                        tc = _PLY_TYPE.get(p[1])
                        if tc is None or off + tc[1] > n:
                            raise MalformedError("PLY binary: not enough (face scalar)")
                        off += tc[1]
                for x in fidx:
                    if x < 0 or x >= nv:
                        raise MalformedError("PLY: face index out of range")
                if len(fidx) < 3:
                    raise MalformedError("PLY: face with < 3 vertices")
                indices.append(fidx)
                h.stress()
        else:
            for _r in range(el["count"]):                  # пропустить чужой элемент
                for p in props:
                    if p[0] == "list":
                        ct = _PLY_TYPE.get(p[1]); it_ = _PLY_TYPE.get(p[2])
                        if ct is None or it_ is None or off + ct[1] > n:
                            raise MalformedError("PLY binary: broken list")
                        cnt = unpack(endian + ct[0], buf, off)[0]; off += ct[1]
                        off += cnt * it_[1]
                    else:
                        tc = _PLY_TYPE.get(p[1])
                        if tc is None:
                            raise UnsupportedError("PLY type %r" % (p[1],))
                        off += tc[1]
                if off > n:
                    raise MalformedError("PLY binary: not enough data")
    return positions, normals, colors, indices, have_n, have_c


def decode_ply(data, scene=None, name="ply", limits=None, parent=None):
    """PLY (байты) → `ImportResult`: грани → меш (+нормали), без граней → облако точек (+цвета)."""
    data = as_bytes(data, "decode_ply")
    if scene is None:
        scene = Scene(limits)
    with scene.appending(parent if parent is not None else scene.root):
        rep = Report()
        file_frame(rep, 'PLY', None, scene.axes)
        rep.note("PLY: no unit metadata — coordinates in scene units")               # осей формат не несёт (АРХ_ОСИ §5)
        nd = _decode_ply_impl(data, scene, name, parent, rep)
        return ImportResult(scene, nd, rep)


def _decode_ply_impl(data, scene, name, parent, rep):
    h = scene.h
    data = bytes(data)
    if data[:3] != b"ply":
        raise MalformedError("not PLY")
    epos = data.find(b"end_header")
    if epos < 0:
        raise MalformedError("PLY: no end_header")
    header = data[:epos].decode("latin-1", "replace")
    nl = data.find(b"\n", epos)
    body = data[nl + 1:] if nl >= 0 else b""

    fmt = None
    elements = []
    cur = None
    for ln in header.splitlines():
        t = ln.split()
        if not t:
            continue
        if t[0] == "format":
            fmt = t[1]
        elif t[0] == "element":
            if len(t) < 3:
                raise MalformedError("PLY: element without a count")
            h.charge_str_to_int(t[2])
            try:
                cnt = int(t[2])
            except ValueError:
                raise MalformedError("PLY: element count %r" % t[2]) from None
            if cnt < 0:
                raise MalformedError("PLY: negative element count")
            cur = {"name": t[1], "count": cnt, "props": []}
            elements.append(cur)
        elif t[0] == "property" and cur is not None:
            if t[1] == "list":
                cur["props"].append(("list", t[2], t[3], t[4]))   # count_type, idx_type, имя
            else:
                cur["props"].append(("scalar", t[1], t[2]))       # type, имя
    if fmt is None:
        raise MalformedError("PLY: no format")
    if fmt not in ("ascii", "binary_little_endian", "binary_big_endian"):
        raise UnsupportedError("PLY format %r is not supported" % fmt)
    for el in elements:                                    # §25: заряд по заявленному
        h.strangeness(el["count"], _P_COUNT)             # страх ДО постройки (верь худшему)
        h.bits_cost(el["count"], 30)     # заявленное число (§25 верь худшему); >1млрд абсурд
        h.stress()                       # §1 пол + §2 упорство
        h.stress_amount(el["count"] / 128.0)   # §3 величина по ЗАЯВЛЕННОМУ размеру

    if fmt != "ascii":                                     # БИНАРНЫЙ PLY
        endian = "<" if fmt.endswith("little_endian") else ">"
        h.stress()
        h.stress_amount(len(body)   / 1024.0)                 # §14: по длине тела
        positions, normals, colors, indices, have_n, have_c = \
            _ply_body_binary(elements, body, endian, h)
        return _build(scene, name, parent, positions, normals, colors, indices, have_n, have_c, h)

    text = body.decode("latin-1", "replace")
    h.stress()
    h.stress_amount(len(text)   / 1024.0)                     # §14: по длине тела
    it = iter(text.split())

    positions = []; normals = []; colors = []; indices = []
    have_n = False; have_c = False
    try:
        for el in elements:
            props = el["props"]
            names = [p[-1] for p in props]
            if el["name"] == "vertex":
                ix = names.index("x"); iy = names.index("y"); iz = names.index("z")
                inx = names.index("nx") if "nx" in names else -1
                iny = names.index("ny") if "ny" in names else -1
                inz = names.index("nz") if "nz" in names else -1
                ir = names.index("red") if "red" in names else -1
                ig = names.index("green") if "green" in names else -1
                ib = names.index("blue") if "blue" in names else -1
                nc = len(props)
                for v in range(el["count"]):
                    row = [next(it) for _ in range(nc)]
                    positions.extend((float(row[ix]), float(row[iy]), float(row[iz])))
                    if inx >= 0:
                        normals.extend((float(row[inx]), float(row[iny]), float(row[inz])))
                        have_n = True
                    if ir >= 0:
                        cd = 1.0 if props[ir][1] in _PLY_FLOAT else 255.0
                        colors.extend((float(row[ir]) / cd, float(row[ig]) / cd, float(row[ib]) / cd))
                        have_c = True
                    if (v & 0x3fff) == 0:
                        h.stress()
                        h.stress_amount(15)
            elif el["name"] == "face":
                nv = len(positions) // 3
                ii = _index_prop(props)
                if len(props) > 1:
                    rep.skip("face properties %s" % [p[-1] for k, p in enumerate(props) if k != ii],
                             "we have indices only")
                for _f in range(el["count"]):
                    fidx = None
                    for k, p in enumerate(props):
                        if p[0] == "list":
                            cnt = int(next(it))
                            if cnt < 0:
                                raise MalformedError("PLY: negative list length")
                            h.strangeness(cnt, _P_FACE)
                            vals = [int(next(it)) if k == ii else next(it) for _ in range(cnt)]
                            if k == ii:
                                fidx = vals
                        else:
                            next(it)
                    cnt = len(fidx)
                    for x in fidx:
                        if x < 0 or x >= nv:
                            raise MalformedError("PLY: face index out of range")
                    if cnt < 3:
                        raise MalformedError("PLY: face with < 3 vertices")
                    indices.append(fidx)
                    h.stress()
            else:
                rep.skip("element %s" % el["name"], "neither vertices nor faces")
                for _r in range(el["count"]):              # пропустить чужой элемент
                    for p in props:
                        if p[0] == "list":
                            c = int(next(it))
                            for _ in range(c):
                                next(it)
                        else:
                            next(it)
    except (StopIteration, ValueError, IndexError):
        raise MalformedError("PLY: broken body / not enough data")

    return _build(scene, name, parent, positions, normals, colors, indices, have_n, have_c, h)


def _encode_clouds(nodes, binary, h, report):
    colors = [nd.payload.channel("color") for nd in nodes]
    have_color = all(col is not None for col in colors)
    if not have_color and any(col is not None for col in colors):
        if report is None:
            raise UnsupportedError("PLY: only some point clouds have colors. Select one or supply report=Report().")
        report.skip("vertex colors", "not present on every point cloud")
    rows = []
    for nd, color in zip(nodes, colors):
        pos = nd.payload.positions
        h.bits_cost(nd.payload.vertex_count, 30)
        h.stress_amount(1 + nd.payload.vertex_count / 256)
        W = nd.world_matrix()
        for v in range(0, len(pos), 3):
            row = list(W.transform_point(*pos[v:v+3]))
            if have_color:
                row += [unit_to_byte(color[v + k]) for k in range(3)]
            rows.append(row)
    if not rows:
        raise UnsupportedError("PLY: empty point cloud")
    props = [("float", "x"), ("float", "y"), ("float", "z")]
    if have_color:
        props += [("uchar", "red"), ("uchar", "green"), ("uchar", "blue")]
    return _ply_bytes(props, rows, None, binary, h)


def _with_normals(pos, faces, normals, W, rows, out, h):
    """Split only the output rows that actually carry distinct corner directions."""
    transform = normal_matrix(W.m)
    flip = W.reflected
    start, corner = len(rows), 0
    size = sum(map(len, faces))
    h.charge(264 * size)
    h.stress_amount(1 + size / 16)
    rows.extend([None] * (len(pos) // 3))
    variants = {}
    for face in faces:
        indices = []
        for v in face:
            normal = tuple(normals[corner:corner+3]) if normals is not None else (0, 0, 0)
            corner += 3
            key = v, normal
            index = variants.get(key)
            if index is None:
                index = start + v
                if rows[index] is not None:
                    index = len(rows)
                    rows.append(None)
                n = [sum(transform[3*k+j]*normal[j] for j in range(3)) for k in range(3)]
                length = math.hypot(*n) or 1.0
                rows[index] = list(W.transform_point(*pos[3*v:3*v+3])) + [x/length for x in n]
                variants[key] = index
            indices.append(index)
        if flip:
            indices[1:] = indices[:0:-1]
        out.append(indices)
    for i in range(len(pos) // 3):
        if rows[start+i] is None:
            rows[start+i] = list(W.transform_point(*pos[3*i:3*i+3])) + [0, 0, 0]
    return len(rows) - start - len(pos) // 3


@_proc_fn
def encode_ply(scene, node=None, binary=False, triangles=False, *, report=None):
    """Мировые координаты, n-угольники или треугольники, нормали на вершинах.
    Разрывы нормалей разделяют только вершины файла. Отдельно поддержаны облака точек."""
    h = scene.h
    nodes = mesh_export_nodes(scene, node, "PLY", report, points=True)
    if isinstance(nodes[0].payload, PointSet):
        return _encode_clouds(nodes, binary, h, report)
    geo = [(nd, _faces_of(nd.payload.to_mesh(h) if triangles else nd.payload, h, "normals"))
           for nd in nodes]
    total_v = sum(len(g[0]) // 3 for _nd, g in geo)
    total_f = sum(len(g[1]) for _nd, g in geo)
    h.bits_cost(total_v, 30)
    h.bits_cost(total_f, 30)
    h.stress_amount(1 + (total_v + total_f) / 256)
    any_n = any(g[5] is not None for _nd, g in geo)
    rows, faces = [], []
    splits = 0
    for nd, (pos, fcs, _cuv, _sm, _mid, nch) in geo:
        require_faces(len(fcs), "PLY", nd)
        W = nd.world_matrix()
        if any_n:
            with h.scope():
                splits += _with_normals(pos, fcs, nch, W, rows, faces, h)
        else:
            offset = len(rows)
            flip = W.reflected
            rows.extend(list(W.transform_point(*pos[v:v+3])) for v in range(0, len(pos), 3))
            for f in fcs:
                face = [v + offset for v in f]
                if flip:
                    face[1:] = face[:0:-1]
                faces.append(face)
        h.stress()
    props = [("float", "x"), ("float", "y"), ("float", "z")]
    if any_n:
        props += [("float", "nx"), ("float", "ny"), ("float", "nz")]
        if report is not None:
            report.note("PLY vertex normals", len(rows))
            if splits:
                report.note("vertices split at normal seams", splits)
    return _ply_bytes(props, rows, faces, binary, h)


def _ply_bytes(props, rows, faces, binary, h):
    """Заголовок и тело PLY (ascii — точные десятичные float, binary — little endian)."""
    fmt = "binary_little_endian" if binary else "ascii"
    head = ["ply", "format %s 1.0" % fmt, "comment micro3d export", "element vertex %d" % len(rows)]
    head += ["property %s %s" % p for p in props]
    big = faces is not None and any(len(f) > 255 for f in faces)
    if faces is not None:
        head += ["element face %d" % len(faces),
                 "property list %s int vertex_indices" % ("uint" if big else "uchar")]
    head.append("end_header")
    out = bytearray(("\n".join(head) + "\n").encode("ascii"))
    codes = "".join("f" if t == "float" else "B" for t, _n in props)
    h.charge(len(rows) * 4 * len(props) + (sum(len(f) + 1 for f in faces) * 4 if faces else 0))
    if binary:
        pk = _struct.Struct("<" + codes)
        for r in rows:
            out += pk.pack(*r)
        for f in faces or ():
            out += _struct.pack("<" + ("I" if big else "B") + "i" * len(f), len(f), *f)
        return bytes(out)
    lines = []
    for r in rows:
        lines.append(" ".join(repr(float(x)) if c == "f" else str(int(x)) for c, x in zip(codes, r)))
    for f in faces or ():
        lines.append("%d %s" % (len(f), " ".join(str(v) for v in f)))
    return bytes(out) + ("\n".join(lines) + "\n").encode("ascii")


register(Format("ply", (".ply",), decode_ply, encode_ply))
