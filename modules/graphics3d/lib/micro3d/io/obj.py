# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""io.obj — OBJ + MTL (АРХ_IO §1, §4): декод из БАЙТОВ (MTL и карты — через `Resolver`), энкод в
байты OBJ (`encode_obj`) или в набор файлов {.obj, .mtl, картинки} (`encode_obj_files`, его берёт
`save`).

Импорт: грани — n-угольники `PolyMesh` (невыпуклые режет ear_clip ядра при триангуляции, не веер);
вершины — позиции файла (топология цела), uv — ключи углов (швы развёртки без разрезания вершин);
`o`/`g` — отдельные узлы (`merge=True` — один); `usemtl` → номер под-материала грани (несколько —
MultiMaterial); группы сглаживания `s N` — по спецификации НОМЕР (`smoothing="number"`), у файлов
Макса — МАСКА (`smoothing="mask"`, находка ТЗ_ЛОГОТИП); нормали `vn` — ключ вершин `normal`
(позиция с разными нормалями режется — жёсткое ребро), экспорт — `vn` из своих нормалей объекта. MTL: Kd, Ks (в отчёт), Ns → шероховатость, d/Tr — альфа, Ke,
Ni, PBR-расширение Pr/Pm, карты map_Kd, map_d, map_Pr, map_Pm, norm/map_Bump/bump с опциями -s -o
-bm. Цвета MTL — линейные (как у нас).
"""
import math
import array as _array

from ..core.errors import DecodeError, MalformedError, UnsupportedError
from ..image.decode import decode_image
from ..image.png import encode_png
from .common import mesh_export_nodes, require_faces
from .common import ExportResult, Format, ImportResult, Report, Resolver, as_bytes, file_frame, register, unchecked_groups
from .gltf import _UVBakeUnavailable, _bake_png, _const3, _is_field, _safe
from ..materials import graph as _graph
from ..materials.mapping import UVMap
from ..materials.material import MultiMaterial, StandardMaterial
from ..materials.texture import ImageTexture
from ..mesh.geometry import Mesh, PolyMesh
from ..mesh.shading import corner_normals
from ..core.linalg import normal_matrix
from ..scene.entity import Empty, MeshFacade, _proc_fn
from ..scene.scene import Scene

_P_FACE = 4096                 # вершин в грани: норма 3–8, тяжело ≈ 400 → ×10
_KNOWN = ("v", "vn", "vt", "f", "usemtl", "s", "mtllib", "o", "g", "l", "p")


def _obj_ref(tok, nv, nt, nn):
    """'v', 'v/vt', 'v/vt/vn', 'v//vn' → (vi, ti, ni) 0-based, с проверкой границ."""
    parts = tok.split("/")

    def resolve(s, count):
        if s == "":
            return None
        try:
            i = int(s)                            # CPython режет >4300 цифр → ValueError (§14)
        except ValueError:
            raise MalformedError("OBJ: broken index")
        if i > 0:
            i -= 1
        elif i < 0:
            i = count + i                         # отрицательный = относительный
        else:
            raise MalformedError("OBJ: index 0")
        if i < 0 or i >= count:
            raise MalformedError("OBJ: index out of range")
        return i
    vi = resolve(parts[0], nv)
    ti = resolve(parts[1], nt) if len(parts) > 1 else None
    ni = resolve(parts[2], nn) if len(parts) > 2 else None
    if vi is None:
        raise MalformedError("OBJ: face without a position")
    return vi, ti, ni


def _smooth_token(tok, mode):
    """Keep labels distinct until the complete set of a mesh is known."""
    if tok.lower() == "off":
        return 0
    if mode == "number" and tok.lower() == "on":
        return 1
    if tok.isdecimal():
        digits = tok.lstrip("0") or "0"
        if len(digits) <= 10:
            n = int(digits)
            if mode == "number":
                return 1 << (n - 1) if 1 <= n <= 32 else (digits if n else 0)
            if n.bit_length() <= 32:
                return n
        elif mode == "number":
            return digits
    elif mode == "number" and not tok.startswith(("-", "+")):
        return tok
    raise MalformedError("OBJ: invalid smoothing %s %r (mask requires unsigned 32 bits)" %
                         (mode, tok[:64]))


def _group_masks(tokens, rep):
    if all(t is None for t in tokens):
        return None
    reserved, labels = 0, {}
    for value in tokens:
        if isinstance(value, str):
            labels[value] = None
            if len(labels) > 32:
                break
        elif value:
            reserved |= value
    if len(labels) + reserved.bit_count() > 32:
        raise UnsupportedError("OBJ: more than 32 smoothing groups in one mesh. "
                               "Split the object or export vertex normals instead.", code="SMOOTHING_GROUP_LIMIT")
    if labels:
        free = (1 << i for i in range(32) if not reserved & (1 << i))
        for label in labels:
            labels[label] = next(free)
        rep.note("OBJ smoothing labels mapped to unused groups", len(labels))
    return [labels.get(value, value or 0) for value in tokens]


# ─────────────────────────────────────────────────────────────────────────────
# MTL
# ─────────────────────────────────────────────────────────────────────────────

_MAPS = {"map_Kd": "base_color", "map_d": "alpha", "map_Pr": "roughness", "map_Pm": "metallic",
         "norm": "normal", "map_Bump": "normal", "bump": "normal", "map_bump": "normal", "map_Ke": "emissive"}


def _floats(t, n, what):
    try:
        v = [float(x) for x in t[1:1 + n]]
    except ValueError:
        raise MalformedError("MTL: broken %s" % what) from None
    if len(v) < n or not all(math.isfinite(x) for x in v):
        raise MalformedError("MTL: %s — %d finite numbers" % (what, n))
    return v


def _map_args(t):
    """`map_X [-s u v w] [-o u v w] [-bm k] … файл` → (файл, tiling, offset, bm)."""
    i = 1
    s = o = None
    bm = 1.0
    while i < len(t) and t[i].startswith("-"):
        opt = t[i]
        if opt in ("-s", "-o"):
            vals = []
            j = i + 1
            while j < len(t) and len(vals) < 3:
                try:
                    vals.append(float(t[j]))
                except ValueError:
                    break
                j += 1
            if len(vals) < 2:
                raise MalformedError("MTL: %s without numbers" % opt)
            if opt == "-s":
                s = (vals[0], vals[1])
            else:
                o = (vals[0], vals[1])
            i = j
        elif opt == "-bm":
            bm = float(t[i + 1]) if i + 1 < len(t) else 1.0
            i += 2
        else:                                     # прочие опции — с одним аргументом (-blendu on …)
            i += 2
    if i >= len(t):
        raise MalformedError("MTL: %s without a file name" % t[0])
    return " ".join(t[i:]), s, o, bm


def _parse_mtl(text, h, rep, res):
    """MTL → {имя: StandardMaterial}."""
    h.stress()
    h.stress_amount(len(text) / 1024.0)
    raw = {}
    cur = None
    skipped = set()
    for line in text.splitlines():
        t = line.split()
        if not t or t[0].startswith("#"):
            continue
        k = t[0]
        h.stress()
        if k == "newmtl":
            cur = raw[" ".join(t[1:]) or "material"] = {}
            continue
        if cur is None:
            continue
        if k in ("Kd", "Ke", "Ks"):
            cur[k] = _floats(t, 3, k)
        elif k in ("Ns", "d", "Tr", "Ni", "Pr", "Pm"):
            cur[k] = _floats(t, 1, k)[0]
        elif k in _MAPS:
            cur[k] = _map_args(t)
        elif k not in skipped:
            skipped.add(k)
            rep.skip("MTL %s" % k, "not transferred")
    out = {}
    tex_cache = {}

    def tex(spec, colorspace):
        fn, s, o, _bm = spec
        key = (fn, s, o, colorspace)
        if key in tex_cache:
            return tex_cache[key]
        try:
            img = decode_image(res(fn), h=h)
        except (MalformedError, UnsupportedError, DecodeError) as e:
            rep.skip("map %s" % fn, str(e)[:120])
            tex_cache[key] = None
            return None
        mp = UVMap(tiling=s, offset=o) if (s is not None or o is not None) else None
        t_ = tex_cache[key] = ImageTexture(img, colorspace=colorspace, mapping=mp, h=h)
        return t_
    for nm, d in raw.items():
        kw = {}
        kd = d.get("Kd", [0.8, 0.8, 0.8])
        alpha = d.get("d", 1.0 - d["Tr"] if "Tr" in d else 1.0)
        bc = tex(d["map_Kd"], "srgb") if "map_Kd" in d else None
        kw["base_color"] = bc if bc is not None else (kd[0], kd[1], kd[2], alpha)
        if "Pr" in d:
            kw["roughness"] = d["Pr"]
        elif "Ns" in d:
            kw["roughness"] = min(1.0, math.sqrt(2.0 / (max(d["Ns"], 0.0) + 2.0)))
        if "Pm" in d:
            kw["metallic"] = d["Pm"]
        for mk, param in (("map_Pr", "roughness"), ("map_Pm", "metallic")):
            if mk in d:
                t_ = tex(d[mk], "linear")
                if t_ is not None:
                    kw[param] = _graph.Component(t_, 0)
        if "Ke" in d and any(d["Ke"]):
            kw["emissive"] = tuple(d["Ke"])
        if "Ni" in d:
            kw["ior"] = d["Ni"]
        for mk in ("norm", "map_Bump", "bump", "map_bump"):
            if mk in d:
                t_ = tex(d[mk], "linear")
                if t_ is not None:
                    kw["normal"] = _graph.NormalMap(t_, strength=d[mk][3])
                break
        if "Ks" in d:
            rep.skip("MTL Ks «%s»" % nm, "specular — from roughness/metal (PBR)")
        am = "BLEND" if alpha < 1.0 else "OPAQUE"
        if "map_d" in d:
            rep.skip("map_d «%s»" % nm, "alpha map is not transferred (alpha — from d)")
        out[nm] = StandardMaterial(name=nm, alpha_mode=am, **kw)
    rep.note("MTL materials", len(out))
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Импорт
# ─────────────────────────────────────────────────────────────────────────────

class _Group:
    __slots__ = ("name", "faces", "uvf", "nf", "sg", "mtl")

    def __init__(self, name):
        self.name = name
        self.faces = []       # [[vi…]]
        self.uvf = []         # [[ti или None…]]
        self.nf = []          # [[ni или None…]]
        self.sg = []          # group token per face
        self.mtl = []         # имя материала на грань


def decode_obj(data, scene=None, name="obj", limits=None, parent=None, materials=None, resources=None,
               smoothing="number", merge=False):
    """OBJ (байты) → `ImportResult`. `resources` — словарь/вызываемое/`Resolver` для `mtllib` и карт
    (АРХ_IO §1); `materials` — {имя: Material} — свои вместо MTL; `smoothing` — "number" (спецификация)
    | "mask" (Макс); `merge=True` — один узел вместо узла на `o`/`g`."""
    data = as_bytes(data, "decode_obj")
    if smoothing not in ("number", "mask"):
        raise MalformedError("decode_obj: smoothing — number|mask")
    if scene is None:
        scene = Scene(limits)
    with scene.appending(parent if parent is not None else scene.root):
        return _decode(data, scene, name, parent, materials, resources, smoothing, merge)


def _decode(data, scene, name, parent, materials, resources, smode, merge):
    h = scene.h
    rep = Report()
    file_frame(rep, 'OBJ', None, scene.axes)
    rep.note("OBJ: no unit metadata — coordinates in scene units")               # осей формат не несёт (АРХ_ОСИ §5)
    res = resources if isinstance(resources, Resolver) else Resolver(resources, h)
    text = bytes(data).decode("utf-8", "replace")
    h.stress()
    h.stress_amount(len(text) / 1024.0)            # заряд по длине ДО парса (§14)
    verts, uvs, norms = [], [], []
    groups = [_Group(name)]
    cur_mtl, cur_sg = None, None
    mtl_mats = {}
    skipped = set()
    try:
        for line in text.splitlines():
            if not line or line[0] == "#":
                continue
            parts = line.split()
            if not parts:
                continue
            tag = parts[0]
            if tag == "v":
                verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif tag == "vt":
                uvs.append((float(parts[1]), float(parts[2]) if len(parts) > 2 else 0.0))
            elif tag == "vn":
                norms.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif tag == "f":
                k = len(parts) - 1
                if k < 3:
                    raise MalformedError("OBJ: face with < 3 vertices")
                h.strangeness(k, _P_FACE)
                h.stress()
                h.stress_amount(k / 64.0)
                refs = [_obj_ref(t, len(verts), len(uvs), len(norms)) for t in parts[1:]]
                g = groups[-1]
                g.faces.append([r[0] for r in refs])
                g.uvf.append([r[1] for r in refs])
                g.nf.append([r[2] for r in refs])
                g.sg.append(cur_sg)
                g.mtl.append(cur_mtl)
            elif tag in ("o", "g"):
                nm = " ".join(parts[1:]) or name
                if not merge:
                    if groups[-1].faces:
                        groups.append(_Group(nm))
                    else:
                        groups[-1].name = nm
            elif tag == "usemtl":
                cur_mtl = " ".join(parts[1:]) or None
            elif tag == "s":
                cur_sg = _smooth_token(parts[1] if len(parts) > 1 else "off", smode)
            elif tag == "mtllib":
                for lib in parts[1:]:
                    try:
                        mtl_text = res(lib).decode("utf-8", "replace")
                    except (MalformedError, DecodeError) as e:
                        rep.skip("mtllib %s" % lib, str(e))
                        continue
                    mtl_mats.update(_parse_mtl(mtl_text, h, rep, res))
            elif tag in ("l", "p"):
                if tag not in skipped:
                    skipped.add(tag)
                    rep.skip("directive %s" % tag, "lines/points are not part of the OBJ import")
            elif tag not in skipped:
                skipped.add(tag)
                rep.skip("directive %s" % tag, "not read by the OBJ import")
    except (IndexError, ValueError):
        raise MalformedError("OBJ: broken token") from None
    groups = [g for g in groups if g.faces]
    if not groups:
        raise MalformedError("OBJ: no faces")
    made = []
    top = None
    if len(groups) > 1:
        top = scene.add(Empty(name), parent, name)
    for g in groups:
        pm, mat = _group_mesh(scene, g, verts, uvs, norms, materials, mtl_mats, rep, h)
        nd = scene.add_body(pm, parent=top if top is not None else parent, name=g.name, material=mat)
        made.append(nd)
        rep.note('faces "%s"' % g.name, len(g.faces))
    unchecked_groups(scene, top)        # группы файла — без FLOATING (детали врозь — замысел)
    return ImportResult(scene, top if top is not None else made[0], rep)


def _group_mesh(scene, g, verts, uvs, norms, materials, mtl_mats, rep, h):
    """Each position index belongs to the editable surface. UV and vn belong to corners."""
    remap = {}
    pos = _array.array("f")
    faces = []
    for f in g.faces:
        h.stress()
        h.stress_amount(len(f)/16)
        loop = []
        for v in f:
            if v not in remap:
                remap[v] = len(remap)
                pos.extend(verts[v])
            loop.append(remap[v])
        faces.append(loop)
    corners = {}
    if any(n is not None for fn in g.nf for n in fn):
        count = sum(map(len, g.nf))
        h.charge(count*12)
        h.stress_amount(count/16)
        vn = _array.array("f")
        for fn in g.nf:
            for n in fn:
                vn.extend(norms[n] if n is not None else (0,0,0))
        corners["normal"] = (3, vn)
        rep.note('vn normals "%s" (per corner)' % g.name)
    have_uv = any(t is not None for fu in g.uvf for t in fu)
    if have_uv:
        uvc = _array.array("f")
        miss = 0
        for fu in g.uvf:
            for t in fu:
                if t is None:
                    miss += 1
                    uvc.extend((0.0, 0.0))
                else:
                    uvc.extend(uvs[t])
        if miss:
            rep.skip('uv on %d corners "%s"' % (miss, g.name), "no vt — (0, 0)")
        corners["uv"] = (2, uvc)
    names = []
    for mn in g.mtl:
        if mn not in names:
            names.append(mn)
    mids = None
    if len(names) > 1:
        ix = {n: i for i, n in enumerate(names)}
        mids = [ix[mn] for mn in g.mtl]
    sg = _group_masks(g.sg, rep)
    pm = PolyMesh.from_faces(h, pos, len(remap), faces, smoothing=sg, material_id=mids, corners=corners)

    def mat_of(mn):
        if mn is None:
            return None
        if materials and mn in materials:
            return materials[mn]
        if mn in mtl_mats:
            return mtl_mats[mn]
        rep.skip("material %s" % mn, "not in MTL — default gray")
        mtl_mats[mn] = StandardMaterial(name=mn)
        return mtl_mats[mn]
    if len(names) > 1:
        subs = [mat_of(n) or StandardMaterial(name="default") for n in names]
        return pm, MultiMaterial(subs, name=g.name)
    return pm, mat_of(names[0])


# ─────────────────────────────────────────────────────────────────────────────
# Экспорт
# ─────────────────────────────────────────────────────────────────────────────

def _obj_normals(g, h, masks, bake):
    """Emit the effective authored or analytical field in boundary order."""
    if "normal" not in g.channels and "normal" not in g.corners and "sharp_edge" not in g.corners:
        if masks is None or bake == "mask" or (bake == "number" and not any(m & (m-1) for m in masks)):
            return None
    directions = corner_normals(h, g.to_mesh(h))
    if not isinstance(g, PolyMesh):
        return directions
    result = h.alloc_array("f", 3*len(g.he_vertex))
    for j, edge in enumerate(g._tri_he):
        result[3*edge:3*edge+3] = directions[3*j:3*j+3]
    return result


def _faces_of(obj, h, bake="number"):
    """Грани объекта для OBJ: (позиции, [[вершины грани]], [[uv угла или None]], маски, номера мат.).
    PolyMesh — n-угольники как есть; прочее — треугольники меша."""
    g = obj._mesh_in(h) if isinstance(obj, MeshFacade) else obj
    if isinstance(g, PolyMesh):
        faces = [g.face_vertices(f) for f in range(g.face_count)]
        hes = [g.face_halfedges(f) for f in range(g.face_count)]
        uv = _uv_source(g, h)
        cuv = None
        if uv is not None:
            kind, data = uv
            if kind == "corner":
                cuv = [[(data[2 * e], data[2 * e + 1]) for e in loop] for loop in hes]
            else:
                cuv = [[(data[2 * v], data[2 * v + 1]) for v in f] for f in faces]
        masks = list(g.f_smoothing) if g._has_masks or any(g.f_smoothing) else None
        normals = _obj_normals(g, h, masks, bake)
        if normals is not None:
            # The half-edge arena need not follow the face traversal order.
            ordered = h.alloc_array("f", len(normals))
            for j, edge in enumerate(e for loop in hes for e in loop):
                ordered[3*j:3*j+3] = normals[3*edge:3*edge+3]
            normals = ordered
        return g.positions, faces, cuv, masks, list(g.f_material), normals
    tm = g.to_mesh(h) if not isinstance(g, Mesh) else g
    idx = tm.indices
    faces = [[idx[3 * t], idx[3 * t + 1], idx[3 * t + 2]] for t in range(tm.triangle_count)]
    uv = _uv_source(tm, h)
    cuv = None
    if uv is not None:
        kind, data = uv
        if kind == "corner":
            cuv = [[(data[2 * (3 * t + k)], data[2 * (3 * t + k) + 1]) for k in range(3)] for t in range(len(faces))]
        else:
            cuv = [[(data[2 * v], data[2 * v + 1]) for v in f] for f in faces]
    sm = tm.smoothing
    mid = tm.material_id
    return (tm.positions, faces, cuv, list(sm) if sm is not None else None,
            list(mid) if mid is not None else [0] * len(faces), _obj_normals(tm, h, sm, bake))


def _uv_source(g, h):
    col = g.corners.column("uv") if g.corners is not None else None
    if col is not None:
        return "corner", col[1]
    ch = g.channels.get("uv")
    if ch is not None:
        return "vertex", ch[1]
    return None


def _mtl_block(mat, rep, files, bake, h):
    """Материал → строки MTL (+ картинки в `files`)."""
    nm = mat.name
    lines = ["newmtl %s" % nm]
    if not isinstance(mat, StandardMaterial):
        rep.skip("material %r (%s)" % (nm, type(mat).__name__), "MTL has only a PBR approximation of StandardMaterial; gray")
        lines.append("Kd 0.8 0.8 0.8")
        return lines
    p = mat.effective_params(h)
    bc = p.get("base_color")
    if _is_field(bc):
        fn = "%s_%d_Kd.png" % (_safe(nm), len(files))       # имя файла — ASCII и уникальное
        if isinstance(bc, ImageTexture) and (bc.filter != "trilinear" or bc.wrap != ("repeat", "repeat")):
            rep.skip('map filter/repeat "%s"' % nm, "MTL does not store them (the reader has defaults)")
        try:
            if isinstance(bc, ImageTexture) and bc.mapping is None and bc.image.depth == "B" and bc.image.colorspace == "srgb":
                files[fn] = encode_png(bc.image.width, bc.image.height, bc.image.channels, bc.image.data, h)
            else:
                files[fn] = _bake_png(_Bk(h, rep, bake), bc, nm + " Kd", True, 3)
        except _UVBakeUnavailable as error:
            rep.skip("texture %s Kd" % nm, "%s; constant base color used" % error)
            bc = mat.defaults()["base_color"]
        else:
            lines += ["Kd 1 1 1", "map_Kd %s" % fn]
    if not _is_field(bc):
        c = _const3(bc, (0.8, 0.8, 0.8, 1.0))
        lines.append("Kd %r %r %r" % (c[0], c[1], c[2]))
        if c[3] < 1.0:
            lines.append("d %r" % c[3])
    for key, tag in (("roughness", "Pr"), ("metallic", "Pm")):
        v = p.get(key)
        if v is not None and not _is_field(v):
            lines.append("%s %r" % (tag, float(v)))
        elif v is not None:
            rep.skip('%s "%s" as a field' % (key, nm), "cannot be expressed as a constant in MTL")
    em = p.get("emissive")
    if em is not None and not _is_field(em) and any(_const3(em, (0, 0, 0))):
        e = _const3(em, (0.0, 0.0, 0.0))
        lines.append("Ke %r %r %r" % (e[0], e[1], e[2]))
    ior = p.get("ior")
    if ior is not None and not _is_field(ior):
        lines.append("Ni %r" % float(ior))
    if p.get("normal") is not None:
        rep.skip('normal map "%s"' % nm, "not transferred to the MTL export")
    return lines


class _Bk:
    """Минимальный контекст запекания (`gltf._bake_png` ждёт h, отчёт, размер)."""
    __slots__ = ("h", "rep", "bake")

    def __init__(self, h, rep, bake):
        self.h = h
        self.rep = rep
        self.bake = bake


def _write(scene, node, name, smoothing, bake, rep):
    h = scene.h
    nodes = mesh_export_nodes(scene, node, "OBJ", rep)
    if smoothing not in ("number", "mask"):
        raise MalformedError("encode_obj: smoothing — number|mask")
    lines = ["# micro3d OBJ export"]
    mats, mat_names = [], {}
    body = []
    voff = toff = noff = 0
    cur_s = None                                  # по спецификации файл начинается без сглаживания
    multi = 0
    for nd in nodes:
        obj = nd.payload
        h.stress()
        pos, faces, cuv, sm, mid, nch = _faces_of(obj, h, smoothing)
        if nch is not None:
            rep.note("OBJ corner normals", len(nch) // 3)
        require_faces(len(faces), "OBJ", nd)
        vc = len(pos) // 3
        h.bits_cost(vc, 30)
        h.stress_amount((vc + len(faces)) / 256.0)
        W = nd.world_matrix()
        flip = W.reflected
        body.append("o %s" % nd.name)
        for v in range(vc):
            wx, wy, wz = W.transform_point(pos[3 * v], pos[3 * v + 1], pos[3 * v + 2])
            body.append("v %r %r %r" % (wx, wy, wz))
        if cuv is not None:
            for fu in cuv:
                for (u, v) in fu:
                    body.append("vt %r %r" % (u, v))
        nv = nch
        if nv is not None:
            transform = normal_matrix(W.m)
            h.stress_amount(len(nv)/48)
            for i in range(0, len(nv), 3):
                n = [sum(transform[3*k+j]*nv[i+j] for j in range(3)) for k in range(3)]
                size = math.hypot(*n) or 1.0
                body.append("vn %r %r %r" % tuple(v/size for v in n))
        mat = nd.material
        cur_m = None
        for fi, f in enumerate(faces):
            if mat is not None:
                sub = mat.sub(mid[fi]) if isinstance(mat, MultiMaterial) else mat
                if id(sub) not in mat_names:
                    nm = sub.name
                    while nm in mat_names.values():
                        nm = nm + "_"
                    mat_names[id(sub)] = nm
                    mats.append((sub, nm))
                mn = mat_names[id(sub)]
                if mn != cur_m:
                    body.append("usemtl %s" % mn)
                    cur_m = mn
            mask = sm[fi] if sm is not None else 0
            if mask == 0:
                s = "off"
            elif smoothing == "mask":
                s = str(mask)
            else:
                s = str((mask & -mask).bit_length())       # номер — младший бит маски
                if mask & (mask - 1):
                    multi += 1
            if s != cur_s and (sm is not None or cur_s is not None):
                body.append("s %s" % s)
                cur_s = s
            if cuv is not None and nv is not None:
                body.append("f " + " ".join("%d/%d/%d" % (v + voff + 1, toff + k + 1, k + noff + 1)
                                            for k, v in enumerate(f)))
            elif cuv is not None:
                body.append("f " + " ".join("%d/%d" % (v + voff + 1, toff + k + 1) for k, v in enumerate(f)))
            elif nv is not None:
                body.append("f " + " ".join("%d//%d" % (v + voff + 1, k + noff + 1) for k,v in enumerate(f)))
            else:
                body.append("f " + " ".join(str(v + voff + 1) for v in f))
            if flip:
                # A reference carries position, UV and normal together.
                refs = body[-1].split()
                body[-1] = " ".join(refs[:2] + refs[:1:-1])
            if cuv is not None:
                toff += len(f)
            if nv is not None:
                noff += len(f)
        voff += vc
    if multi:
        rep.skip("smoothing masks of several groups ×%d" % multi,
                 'the OBJ number is one group (the lowest); lossless — smoothing="mask" (Max)')
    files = {}
    mtl = None
    if mats:
        mlines = ["# micro3d MTL export"]
        for mat, nm in mats:
            blk = _mtl_block(mat, rep, files, bake, h)
            blk[0] = "newmtl %s" % nm
            mlines += blk + [""]
        mtl = "\n".join(mlines).encode("utf-8")
        lines.append("mtllib %s.mtl" % name)
    lines += body
    rep.note("nodes", len(nodes))
    return "\n".join(lines).encode("utf-8") + b"\n", mtl, files


@_proc_fn
def encode_obj(scene, node=None, name="scene", smoothing="number", bake_size=1024, report=None):
    """Меши поддерева → байты OBJ (мировые координаты, n-угольники PolyMesh как есть, `vt` углов,
    `usemtl` по материалам, `s` — номер или маска). Ссылка `mtllib <name>.mtl` — если есть
    материалы (сам MTL — `encode_obj_files`)."""
    obj, _mtl, _files = _write(scene, node, name, smoothing, bake_size, report if report is not None else Report())
    return obj


@_proc_fn
def encode_obj_files(scene, node=None, name="scene", smoothing="number", bake_size=1024):
    """Меши поддерева → `ExportResult` {name.obj, name.mtl, картинки карт}."""
    rep = Report()
    obj, mtl, files = _write(scene, node, name, smoothing, bake_size, rep)
    out = {name + ".obj": obj}
    if mtl is not None:
        out[name + ".mtl"] = mtl
    out.update(files)
    return ExportResult(out, name + ".obj", rep)


register(Format("obj", (".obj",), decode_obj, encode_obj_files, multi=True))
