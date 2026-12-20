# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""io.threemf — 3MF (АРХ_IO §6): ZIP (`io.zipc`) + XML модели (`xml.etree` stdlib) — ядро
спецификации: меши (вершины, треугольники), базовые материалы (`basematerials`, цвет), объекты из
компонентов с матрицами, сборка (`build/item`), единицы модели. Расширения (текстуры, лучи, срезы)
— пропуск с отчётом.

XML [Р]: `xml.etree` (expat) — после своей проверки: DOCTYPE/ENTITY запрещены (3MF их не
использует; «миллиард смеха» закрыт до разбора), длина — заряд, глубина вложенности — страх.
Матрица 3MF — 3×4 строками (точка-строка × матрица): x' = x·m00 + y·m10 + z·m20 + m30. Ось Z вверх
(печать) → у нас Y вверх: корень импорта повёрнут на −90° вокруг X.
"""
import math
import re
import array as _array
import xml.etree.ElementTree as _ET

from ..core.colorspace import linear_to_srgb8
from ..core.errors import DecodeError, MalformedError, UnsupportedError
from ..core.linalg import Mat4, Quat, Vec3, _mat3_to_quat
from .common import import_scale, mesh_export_nodes, require_faces
from .common import Format, ImportResult, Report, as_bytes, file_frame, register, unchecked_groups
from .zipc import read_zip, unpack, write_zip
from ..materials.material import MultiMaterial, StandardMaterial
from ..mesh.geometry import PolyMesh
from ..scene.entity import Empty, _proc_fn
from ..scene.scene import Scene

NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
_Q = "{%s}" % NS
_UNITS = {"micron": 1e-6, "millimeter": 1e-3, "centimeter": 1e-2, "inch": 0.0254, "foot": 0.3048, "meter": 1.0}
_P_DEPTH = 64
_P_ITEMS = 50_000_000          # вершин/треугольников модели: тяжело 5·10⁶ → ×10
_TAG = re.compile(rb"<(/?)([^\s>/!?]*)[^>]*?(/?)>")


def _xml(raw, h, who):
    """XML под существом: DOCTYPE/ENTITY — отказ, глубина — страх, разбор expat."""
    h.stress()
    h.stress_amount(len(raw) / 1024.0)
    h.charge(len(raw) * 4)
    low = raw[:4096].lower() + raw[-4096:].lower() if len(raw) > 8192 else raw.lower()
    if b"<!doctype" in low or b"<!entity" in raw.lower():
        raise UnsupportedError("%s: DOCTYPE/ENTITY is not allowed in XML" % who)
    depth = 0
    for m in _TAG.finditer(raw):
        if m.group(1):
            depth -= 1
        elif not m.group(3):
            depth += 1
            h.strangeness(depth, _P_DEPTH)
    try:
        return _ET.fromstring(raw)
    except _ET.ParseError as e:
        raise DecodeError("%s: broken XML (%s)" % (who, e)) from None


def _num(s, what):
    try:
        v = float(s)
    except (TypeError, ValueError):
        raise MalformedError("3MF: %s — not a number (%r)" % (what, s)) from None
    if not math.isfinite(v):
        raise MalformedError("3MF: %s — not finite" % what)
    return v


def _matrix(s):
    """`transform` 3MF (12 чисел) → наша Mat4 (по строкам, точка-столбец)."""
    if s is None:
        return None
    v = [_num(x, "transform") for x in s.split()]
    if len(v) != 12:
        raise MalformedError("3MF: transform — 12 numbers")
    m00, m01, m02, m10, m11, m12, m20, m21, m22, m30, m31, m32 = v
    return Mat4((m00, m10, m20, m30, m01, m11, m21, m31, m02, m12, m22, m32, 0, 0, 0, 1))


def _trs(m):
    t = Vec3(m.m[3], m.m[7], m.m[11])
    sx = math.sqrt(m.m[0] ** 2 + m.m[4] ** 2 + m.m[8] ** 2)
    sy = math.sqrt(m.m[1] ** 2 + m.m[5] ** 2 + m.m[9] ** 2)
    sz = math.sqrt(m.m[2] ** 2 + m.m[6] ** 2 + m.m[10] ** 2)
    det = (m.m[0] * (m.m[5] * m.m[10] - m.m[6] * m.m[9]) - m.m[1] * (m.m[4] * m.m[10] - m.m[6] * m.m[8])
           + m.m[2] * (m.m[4] * m.m[9] - m.m[5] * m.m[8]))
    if det < 0:
        sx = -sx
    mm = list(m.m)
    for r in range(3):
        mm[r * 4] = m.m[r * 4] / (sx or 1.0)
    return t, _mat3_to_quat(mm), Vec3(sx, sy, sz)


def _color(s):
    if not s or s[0] != "#" or len(s) not in (7, 9):
        raise MalformedError("3MF: color %r" % (s,))
    try:
        v = [int(s[i:i + 2], 16) / 255.0 for i in range(1, len(s), 2)]
    except ValueError:
        raise MalformedError("3MF: color %r" % (s,)) from None
    from_srgb = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in v[:3]]
    return tuple(from_srgb) + ((v[3],) if len(v) == 4 else (1.0,))


def decode_3mf(data, scene=None, name="3mf", limits=None, parent=None):
    """3MF (байты) → `ImportResult`: объекты сборки — узлы (компоненты — дети), материалы — по
    `pid/p1` граней (несколько — MultiMaterial), единицы — `Scene.unit` новой сцены."""
    data = as_bytes(data, "decode_3mf")
    fresh = scene is None
    if fresh:
        scene = Scene(limits)
    with scene.appending(parent if parent is not None else scene.root):
        h = scene.h
        rep = Report()
        h.stress_amount(len(data) / 4096.0)
        h.charge(len(data))
        z = read_zip(data, h)
        mpath = None
        if "_rels/.rels" in z:
            rels = _xml(unpack(data, z["_rels/.rels"], h, "_rels/.rels"), h, "3MF .rels")
            for r in rels:
                if r.get("Type", "").endswith("/3dmodel"):
                    mpath = r.get("Target", "").lstrip("/")
        if mpath is None:
            mpath = "3D/3dmodel.model"
        if mpath not in z:
            raise MalformedError("3MF: no model %r" % mpath)
        root = _xml(unpack(data, z[mpath], h, mpath), h, "3MF model")
        if root.tag != _Q + "model":
            raise MalformedError("3MF: the root is not model (%s)" % root.tag)
        req = root.get("requiredextensions")
        if req:
            raise UnsupportedError("3MF: required extensions are not supported: %s" % req)
        unit = root.get("unit", "millimeter")
        if unit not in _UNITS:
            raise MalformedError("3MF: units %r" % unit)
        if fresh:
            scene.unit = _UNITS[unit]
        factor = import_scale(rep, "3MF", _UNITS[unit], scene)
        res = root.find(_Q + "resources")
        if res is None:
            raise MalformedError("3MF: no resources")
        mats = {}
        objs = {}
        for el in res:
            h.stress()
            if el.tag == _Q + "basematerials":
                lst = []
                for b in el.findall(_Q + "base"):
                    lst.append(StandardMaterial(name=b.get("name", "base"), base_color=_color(b.get("displaycolor", "#CCCCCC"))))
                mats[el.get("id")] = lst
            elif el.tag == _Q + "object":
                objs[el.get("id")] = el
            else:
                rep.skip("resource %s" % el.tag.replace(_Q, ""), "3MF extension is not supported")
        f = file_frame(rep, "3MF", "Z", scene.axes)           # 3MF — Z вверх по спецификации (АРХ_ОСИ §5)
        top = scene.add(Empty(name), parent, name, rotation=None if f.identity else f.quat,
                        scale=(factor,) * 3)
        build = root.find(_Q + "build")
        if build is None:
            raise MalformedError("3MF: no build")
        made = []
        seen = []

        def place(oid, par):
            h.stress()
            ob = objs.get(oid)
            if ob is None:
                raise MalformedError("3MF: reference to object %r, which does not exist" % oid)
            if oid in seen:
                raise MalformedError("3MF: object %r is its own component (ring)" % oid)
            seen.append(oid)
            nm = ob.get("name") or "object_%s" % oid
            mesh = ob.find(_Q + "mesh")
            if mesh is not None:
                pm, mat = _mesh(mesh, ob, mats, h, rep, nm)
                nd = scene.add_body(pm, parent=par, name=nm, material=mat)
            else:
                nd = scene.add(Empty(nm), par, nm)
                comps = ob.find(_Q + "components")
                if comps is None:
                    raise MalformedError("3MF: object %r without a mesh and components" % oid)
                with h.descend():
                    for c in comps.findall(_Q + "component"):
                        cn = place(c.get("objectid"), nd)
                        _pose(scene, cn, c.get("transform"))
            seen.pop()
            made.append(nd)
            return nd
        for it in build.findall(_Q + "item"):
            nd = place(it.get("objectid"), top)
            _pose(scene, nd, it.get("transform"))
        rep.note("nodes", len(made))
        unchecked_groups(scene, top)        # группы файла — без FLOATING (детали врозь — замысел)
        return ImportResult(scene, top, rep)


def _pose(scene, nd, tr):
    m = _matrix(tr)
    if m is not None:
        t, r, s = _trs(m)
        scene.set_transform(nd, translation=t, rotation=r, scale=s)


def _mesh(mesh, ob, mats, h, rep, nm):
    vs = mesh.find(_Q + "vertices")
    ts = mesh.find(_Q + "triangles")
    if vs is None or ts is None:
        raise MalformedError('3MF: "%s" — no vertices/triangles' % nm)
    vl, tl = list(vs), list(ts)
    h.strangeness(len(vl), _P_ITEMS)
    h.strangeness(len(tl), _P_ITEMS)
    h.stress_amount((len(vl) + len(tl)) / 256.0)
    pos = _array.array("f")
    for v in vl:
        pos.extend((_num(v.get("x"), "x"), _num(v.get("y"), "y"), _num(v.get("z"), "z")))
    nv = len(vl)
    faces = []
    keys = []
    dpid, dp1 = ob.get("pid"), ob.get("pindex", "0")
    for t in tl:
        try:
            f = [int(t.get("v1")), int(t.get("v2")), int(t.get("v3"))]
        except (TypeError, ValueError):
            raise MalformedError("3MF: triangle without v1/v2/v3") from None
        if min(f) < 0 or max(f) >= nv:
            raise MalformedError("3MF: vertex index past %d" % nv)
        faces.append(f)
        keys.append((t.get("pid", dpid), t.get("p1", dp1 if t.get("pid") is None else "0")))
    if not faces:
        raise MalformedError('3MF: "%s" — no triangles' % nm)
    order = []
    for k in keys:
        if k not in order:
            order.append(k)
    subs = []
    for pid, p1 in order:
        if pid is None:
            subs.append(None)
            continue
        lst = mats.get(pid)
        try:
            idx = int(p1)
        except (TypeError, ValueError):
            raise MalformedError("3MF: p1 %r" % (p1,)) from None
        if lst is None or not (0 <= idx < len(lst)):
            rep.skip('material %s[%s] "%s"' % (pid, p1, nm), "not in basematerials (or an extension)")
            subs.append(None)
        else:
            subs.append(lst[idx])
    mid = [order.index(k) for k in keys] if len(order) > 1 else None
    pm = PolyMesh.from_faces(h, pos, nv, faces, material_id=mid)
    if len(order) > 1:
        return pm, MultiMaterial([s if s is not None else StandardMaterial("default") for s in subs], name=nm)
    return pm, subs[0]


# ─────────────────────────────────────────────────────────────────────────────
# Экспорт
# ─────────────────────────────────────────────────────────────────────────────

def _hex(c):
    def enc(x):
        return linear_to_srgb8(float(x))
    return "#%02X%02X%02X" % (enc(c[0]), enc(c[1]), enc(c[2]))


@_proc_fn
def encode_3mf(scene, node=None, unit=None, *, report=None):
    """Меши поддерева → байты 3MF: объект на узел (треугольники в МИРОВЫХ координатах сцены, Y → Z
    вверх), базовые материалы — цвет base_color; единицы — из `Scene.unit` (или `unit=`)."""
    h = scene.h
    rep_unit = unit
    if rep_unit is None:
        rep_unit = min(_UNITS, key=lambda k: abs(math.log(_UNITS[k] / scene.unit)))
    if rep_unit not in _UNITS:
        raise MalformedError("encode_3mf: unit — %s" % ", ".join(_UNITS))
    k = scene.unit / _UNITS[rep_unit]
    nodes = mesh_export_nodes(scene, node, "3MF", report)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<model unit="%s" xml:lang="en-US" xmlns="%s">' % (rep_unit, NS), "<resources>"]
    bases, bidx = [], {}
    objs = []
    for nd in nodes:
        h.stress()
        tm = nd.payload.to_mesh(h)
        require_faces(tm.triangle_count, "3MF", nd)
        W = nd.world_matrix()
        mat = nd.material
        tri_mat = None
        if isinstance(mat, MultiMaterial) and tm.material_id is not None:
            tri_mat = [mat.sub(i) for i in tm.material_id]
        elif mat is not None:
            tri_mat = [mat] * tm.triangle_count
        objs.append((nd, tm, W, tri_mat))
        for mm in tri_mat or ():
            if id(mm) not in bidx:
                bidx[id(mm)] = len(bases)
                bases.append(mm)
    if bases:
        out.append('<basematerials id="1">')
        for mm in bases:
            p = mm.effective_params(h) if isinstance(mm, StandardMaterial) else {}
            bc = p.get("base_color", (0.8, 0.8, 0.8, 1.0))
            if not isinstance(bc, tuple):
                bc = (0.8, 0.8, 0.8, 1.0)
            out.append('<base name="%s" displaycolor="%s"/>' % (_esc(mm.name), _hex(bc)))
        out.append("</basematerials>")
    f = file_frame(report if report is not None else Report(), "3MF", "Z", scene.axes, export=True)
    for i, (nd, tm, W, tri_mat) in enumerate(objs):
        out.append('<object id="%d" name="%s" type="model"><mesh><vertices>' % (i + 2, _esc(nd.name)))
        P = tm.positions
        h.stress_amount((tm.vertex_count + tm.triangle_count) / 256.0)
        for v in range(tm.vertex_count):
            x, y, z = f.vector(W.transform_point(P[3 * v], P[3 * v + 1], P[3 * v + 2]))
            out.append('<vertex x="%r" y="%r" z="%r"/>' % (x * k, y * k, z * k))       # оси сцены → Z вверх
        out.append("</vertices><triangles>")
        I = tm.indices
        flip = int(W.reflected)
        for t in range(tm.triangle_count):
            a = '<triangle v1="%d" v2="%d" v3="%d"' % (I[3 * t], I[3 * t + 1 + flip], I[3 * t + 2 - flip])
            if tri_mat is not None:
                a += ' pid="1" p1="%d"' % bidx[id(tri_mat[t])]
            out.append(a + "/>")
        out.append("</triangles></mesh></object>")
    out.append("</resources><build>")
    for i in range(len(objs)):
        out.append('<item objectid="%d"/>' % (i + 2))
    out.append("</build></model>")
    model = "\n".join(out).encode("utf-8")
    ct = (b'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
          b'content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
          b'relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing'
          b'-3dmodel+xml"/></Types>')
    rels = (b'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/'
            b'2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.'
            b'microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
    return write_zip({"[Content_Types].xml": ct, "_rels/.rels": rels, "3D/3dmodel.model": model}, h)


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


register(Format("3mf", (".3mf",), decode_3mf, encode_3mf))
