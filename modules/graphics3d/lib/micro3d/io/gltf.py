# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""io.gltf — glTF 2.0 (АРХ_IO §3): экспорт сцены в `.glb` (байты) или `.gltf` + `.bin` + картинки
(`ExportResult`), импорт `.gltf`/`.glb` (байты + разрешитель ресурсов).

Соответствия (у нас и в glTF совпадают без пересчёта): Y вверх, камера и лампы смотрят вдоль −Z
узла, кватернион (x, y, z, w), сила точечной лампы — кд, направленной — лк. Метры: `Scene.unit`
≠ 1 — корневой узел с масштабом. UV: у нас v вверх (строка 0 картинки — верх), в glTF v вниз —
TEXCOORD_0 = (u, 1 − v). Чем glTF беднее нас — в отчёте: генераторы/стеки/CAD → меш, граф
материала → PBR-приближение, процедурные текстуры → запечённые PNG (`bake_size`, по умолчанию 1024 —
решение Дмитрия), площадные лампы и небо — пропуск, связи — запечённая матрица.
"""
import json
import math
import struct
import array as _array


from ..mesh.topology import float_positions
from ..core.constants import LITTLE_ENDIAN
from ..core.colorspace import linear_to_srgb8, unit_to_byte
from ..core.errors import DecodeError, MalformedError, UnsupportedError
from ..core.linalg import Mat4, Quat, Vec3, _mat3_to_quat, _mat4_inverse, _mat4_mul
from ..image.decode import decode_image
from ..image.model import Image
from ..image.png import encode_png
from .common import export_frames, import_scale, require_complete, require_faces
from .common import (ExportResult, Format, ImportResult, Report, Resolver, as_bytes, file_frame, json_guarded, register,
                     reframe_trs, unchecked_groups)
from ..materials.mapping import FieldMap, Mapping, UVMap
from ..mesh.geometry import Mesh
from ..scene.entity import Empty
from ..scene.scene import Scene
from ..materials import graph as _graph
from ..materials.material import GlassMaterial, MatteShadowMaterial, MultiMaterial, StandardMaterial
from ..materials.texture import ImageTexture
from ..mesh.sets import LineSet, PointSet
from ..scene.cameras import OrthographicCamera, PerspectiveCamera, Camera
from ..scene.entity import is_geometry
from ..scene.lights import DirectionalLight, Light, PointLight, SpotLight

_P_BAKE = 8192                    # сторона запекания: норма 512–2048, тяжело 4096 → ×2
_FLOAT, _U8, _U16, _U32 = 5126, 5121, 5123, 5125
_ARRAY_BUFFER, _ELEMENT_BUFFER = 34962, 34963
_WRAP = {"repeat": 10497, "clamp": 33071, "mirror": 33648}
_FILTER = {"nearest": (9728, 9728), "bilinear": (9729, 9729), "trilinear": (9729, 9987)}
GLB_MAGIC = 0x46546C67
_BIG = not LITTLE_ENDIAN
_CH_JSON, _CH_BIN = 0x4E4F534A, 0x004E4942
_TEXTURE_BAKE_ERRORS = (MalformedError, UnsupportedError, TypeError, ValueError, KeyError)


def _reframe(g, f):
    """Узел-корень glTF (словарь) в другой рамке: поворот f слева."""
    if "matrix" in g:
        M = _row_major(g["matrix"])
        F = f.matrix.m
        g["matrix"] = _col_major(_mat4_mul(F, M))
        return
    t = Vec3(*g.get("translation", [0.0, 0.0, 0.0]))
    r = Quat(*g.get("rotation", [0.0, 0.0, 0.0, 1.0]))
    t, r = reframe_trs(f, t, r)
    g["translation"] = [t.x, t.y, t.z]
    g["rotation"] = [r.x, r.y, r.z, r.w]


def _row_major(c16):
    return tuple(float(c16[c * 4 + r]) for r in range(4) for c in range(4))


def _col_major(m16):
    """Наша матрица (по строкам) → glTF (по столбцам)."""
    return [m16[r * 4 + c] for c in range(4) for r in range(4)]


class _Out:
    """Сборщик буфера, аксессоров, картинок и прочих таблиц glTF."""

    def __init__(self, h, report, bake_size, binary):
        self.h = h
        self.rep = report
        self.bake = bake_size
        self.binary = binary
        self.buf = bytearray()
        self.doc = {"asset": {"version": "2.0", "generator": "micro3d"},
                    "buffers": [], "bufferViews": [], "accessors": [], "meshes": [], "nodes": [],
                    "materials": [], "textures": [], "images": [], "samplers": [], "cameras": []}
        self.lights = []
        self.used = set()
        self.mat_index = {}           # id(материал) → номер
        self.keep = []

    def view(self, raw, target=None, stride=None):
        h = self.h
        h.charge(len(raw))
        self.buf += b"\0" * (-len(self.buf) % 4)
        v = {"buffer": 0, "byteOffset": len(self.buf), "byteLength": len(raw)}
        if target is not None:
            v["target"] = target
        if stride is not None:
            v["byteStride"] = stride
        self.buf += raw
        self.doc["bufferViews"].append(v)
        return len(self.doc["bufferViews"]) - 1

    def accessor(self, arr, comp, ctype, kind, target=None, minmax=False, normalized=False):
        h = self.h
        h.stress()
        h.stress_amount(len(arr) / 4096.0)
        a = arr if isinstance(arr, _array.array) else _array.array("f", arr)
        if ctype == _FLOAT and a.typecode != "f":
            h.charge(4*len(a))
            a = arr = _array.array("f",a)
        if a.itemsize > 1 and _BIG:
            a = _array.array(a.typecode, a)
            a.byteswap()
        bv = self.view(a.tobytes(), target)
        count = len(arr) // comp
        acc = {"bufferView": bv, "componentType": ctype, "count": count, "type": kind}
        if normalized:
            acc["normalized"] = True
        if minmax and count:
            acc["min"] = [min(arr[i::comp]) for i in range(comp)]
            acc["max"] = [max(arr[i::comp]) for i in range(comp)]
        self.doc["accessors"].append(acc)
        return len(self.doc["accessors"]) - 1

    def image(self, png, name):
        if self.binary:
            img = {"bufferView": self.view(png), "mimeType": "image/png", "name": name}
        else:
            uri = "%s_%d.png" % (_safe(name), len(self.doc["images"]))
            self.files[uri] = png
            img = {"uri": uri, "name": name}
        self.doc["images"].append(img)
        return len(self.doc["images"]) - 1

    def texture(self, png, name, wrap=("repeat", "repeat"), filt="trilinear"):
        mag, minf = _FILTER.get(filt, _FILTER["trilinear"])
        smp = {"wrapS": _WRAP[wrap[0]], "wrapT": _WRAP[wrap[1]], "magFilter": mag, "minFilter": minf}
        self.doc["samplers"].append(smp)
        self.doc["textures"].append({"source": self.image(png, name), "sampler": len(self.doc["samplers"]) - 1})
        return len(self.doc["textures"]) - 1


def _safe(name):
    """Имя файла картинки — только ASCII (URI glTF), иначе «tex»."""
    out = "".join(c for c in str(name) if (c.isascii() and c.isalnum()) or c in "-_").strip("_-")[:40]
    return out or "tex"


# ─────────────────────────────────────────────────────────────────────────────
# Материалы
# ─────────────────────────────────────────────────────────────────────────────

def _is_field(v):
    return isinstance(v, _graph.Node) or hasattr(v, "as_node")


def _const3(v, default):
    try:
        t = tuple(float(x) for x in v)
    except TypeError:
        t = (float(v),) * 3
    return (t + tuple(default[len(t):]))[:len(default)] if len(t) < len(default) else t[:len(default)]


class _UVBakeUnavailable(UnsupportedError):
    """Полю для вычисления недостаточно точки стандартной UV-развёртки."""


def _uv_field(h, value):
    field = _graph.CompiledField(_graph.as_node(value), h)
    for node in field.nodes:
        if isinstance(node, Mapping) and type(node) not in (UVMap, FieldMap):
            raise _UVBakeUnavailable("%s requires coordinates beyond the base UV grid" % type(node).__name__)
    missing = sorted(field.reads - {("vertex", "uv")})
    if missing:
        table, key = missing[0]
        raise _UVBakeUnavailable("attribute %s.%s is unavailable on the base UV grid" % (table, key))
    return field


def _bake_png(out, value, what, srgb, channels):
    """Поле (текстура или граф) → PNG `bake_size`² в UV-пространстве (центры текселей; строка 0 —
    v = 1). Цвет — sRGB-код (`srgb`), данные (нормали, металл/шероховатость) — линейно."""
    h = out.h
    n = out.bake
    h.strangeness(n, _P_BAKE)
    fld = _uv_field(h, value)
    h.stress_amount(n * n / 256.0)
    h.charge(n * n * channels * 2)
    px = bytearray(n * n * channels)
    i = 0
    for y in range(n):
        h.stress()
        v = 1.0 - (y + 0.5) / n
        for x in range(n):
            val = fld.evaluate(_graph._PointUV((x + 0.5) / n, v))
            t = val if isinstance(val, (tuple, list)) else (val,)
            for c in range(channels):
                f = float(t[c] if c < len(t) else (t[-1] if c < 3 else 1.0))
                px[i] = linear_to_srgb8(f) if (srgb and c < 3) else unit_to_byte(f)
                i += 1
    out.rep.note("baked: %s %d²" % (what, n))
    return encode_png(n, n, channels, px, h)


def _image_png(out, tex):
    """ImageTexture с проекцией по умолчанию — её картинка как есть (8 бит, sRGB) или запекание."""
    img = tex.image
    if tex.mapping is None and img.depth == "B" and img.colorspace == "srgb":
        return encode_png(img.width, img.height, img.channels, img.data, out.h)
    return None


def _tex_ref(out, value, what, srgb, channels, fallback):
    if isinstance(value, ImageTexture):
        png = _image_png(out, value)
        if png is not None:
            out.rep.note("image: %s" % what)
            return {"index": out.texture(png, what, value.wrap, value.filter)}
    try:
        png = _bake_png(out, value, what, srgb, channels)
    except _TEXTURE_BAKE_ERRORS as e:
        out.rep.skip("texture %s" % what, "not baked into UV (%s); %s" % (str(e)[:130], fallback))
        return None
    return {"index": out.texture(png, what)}


def _uv_component(out, value, name, default):
    """Сохраняет второй канал объединённой карты, если одному каналу нужен контекст поверхности."""
    if _is_field(value):
        try:
            _uv_field(out.h, value)
        except _TEXTURE_BAKE_ERRORS as error:
            out.rep.skip("texture %s" % name, "%s; constant %g used" % (error, default))
            return default
    return value


def _material(out, mat):
    """Материал → индекс материала glTF (общий материал — один раз)."""
    k = out.mat_index.get(id(mat))
    if k is not None:
        return k
    h = out.h
    h.stress()
    gm = {"name": getattr(mat, "name", "material"), "pbrMetallicRoughness": {}}
    pbr = gm["pbrMetallicRoughness"]
    nm = gm["name"]
    if isinstance(mat, (StandardMaterial, GlassMaterial)) or type(mat).__name__ == "Material":
        p = mat.effective_params(h)
    else:
        p = {}
    if isinstance(mat, StandardMaterial):
        defaults = mat.defaults()
        bc = p.get("base_color")
        if _is_field(bc):
            ref = _tex_ref(out, bc, nm + "_base", True, 4, "constant base color used")
            if ref:
                pbr["baseColorTexture"] = ref
            else:
                pbr["baseColorFactor"] = list(defaults["base_color"])
        else:
            pbr["baseColorFactor"] = list(_const3(bc, (0.8, 0.8, 0.8, 1.0)))
        met = _uv_component(out, p["metallic"], nm + "_metallic", defaults["metallic"])
        rough = _uv_component(out, p["roughness"], nm + "_roughness", defaults["roughness"])
        ref = None
        if _is_field(met) or _is_field(rough):
            mr = _graph.Add(_graph.Mul(_graph.as_node(rough if rough is not None else 0.0), (0.0, 1.0, 0.0)),
                            _graph.Mul(_graph.as_node(met if met is not None else 0.0), (0.0, 0.0, 1.0)))
            ref = _tex_ref(out, mr, nm + "_mr", False, 3, "constants used for metallic and roughness")
        if ref:
            pbr["metallicRoughnessTexture"] = ref
        else:
            pbr["metallicFactor"] = defaults["metallic"] if _is_field(met) else float(met)
            pbr["roughnessFactor"] = defaults["roughness"] if _is_field(rough) else float(rough)
        em = p.get("emissive")
        if _is_field(em):
            ref = _tex_ref(out, em, nm + "_emissive", True, 3, "emission omitted")
            if ref:
                gm["emissiveTexture"] = ref
                gm["emissiveFactor"] = [1.0, 1.0, 1.0]
        elif em is not None:
            e = _const3(em, (0.0, 0.0, 0.0))
            mx = max(e)
            if mx > 1.0:
                gm["emissiveFactor"] = [c / mx for c in e]
                gm.setdefault("extensions", {})["KHR_materials_emissive_strength"] = {"emissiveStrength": mx}
                out.used.add("KHR_materials_emissive_strength")
            elif mx > 0.0:
                gm["emissiveFactor"] = list(e)
        nmap = p.get("normal")
        if nmap is not None:
            src = nmap.inputs.get("value") if isinstance(nmap, _graph.NormalMap) else nmap
            ref = _tex_ref(out, src, nm + "_normal", False, 3, "geometry normals used")
            if ref:
                if isinstance(nmap, _graph.NormalMap):
                    ref["scale"] = float(_graph._scalar(nmap.inputs["strength"].value)) \
                        if isinstance(nmap.inputs["strength"], _graph.Const) else 1.0
                gm["normalTexture"] = ref
        tr = p.get("transmission")
        if tr is not None and not _is_field(tr) and float(tr) > 0.0:
            gm.setdefault("extensions", {})["KHR_materials_transmission"] = {"transmissionFactor": float(tr)}
            out.used.add("KHR_materials_transmission")
        ior = p.get("ior")
        if ior is not None and not _is_field(ior) and float(ior) != 1.5:
            gm.setdefault("extensions", {})["KHR_materials_ior"] = {"ior": float(ior)}
            out.used.add("KHR_materials_ior")
        gm["alphaMode"] = mat.alpha_mode
        if mat.alpha_mode == "MASK":
            gm["alphaCutoff"] = mat.alpha_cutoff
        if mat.double_sided:
            gm["doubleSided"] = True
    elif isinstance(mat, GlassMaterial):
        col = p.get("color")
        pbr["baseColorFactor"] = list(_const3(col, (1.0, 1.0, 1.0))) + [1.0] if not _is_field(col) else [1, 1, 1, 1]
        pbr["metallicFactor"] = 0.0
        r = p.get("roughness")
        pbr["roughnessFactor"] = float(r) if not _is_field(r) else 0.0
        gm["extensions"] = {"KHR_materials_transmission": {"transmissionFactor": 1.0},
                            "KHR_materials_ior": {"ior": float(p.get("ior")) if not _is_field(p.get("ior")) else 1.5}}
        out.used.update(("KHR_materials_transmission", "KHR_materials_ior"))
        out.rep.note("glass → transmission + ior: %s" % nm)
        if mat.double_sided:
            gm["doubleSided"] = True
    else:
        why = ("matte/shadow — not in glTF" if isinstance(mat, MatteShadowMaterial)
               else "node graph — no PBR equivalent")
        out.rep.skip("material %r" % nm, why + "; default gray")
        pbr["baseColorFactor"] = [0.8, 0.8, 0.8, 1.0]
    out.doc["materials"].append(gm)
    out.keep.append(mat)
    k = out.mat_index[id(mat)] = len(out.doc["materials"]) - 1
    return k


# ─────────────────────────────────────────────────────────────────────────────
# Узлы
# ─────────────────────────────────────────────────────────────────────────────

def _mesh(out, nd):
    """Геометрия узла → индекс меша glTF (примитивы по под-материалу) или None."""
    h = out.h
    p = nd.payload
    mat = nd.material
    if isinstance(p, (PointSet, LineSet)):
        attrs = {"POSITION": out.accessor(p.positions, 3, _FLOAT, "VEC3", _ARRAY_BUFFER, True)}
        prim = {"attributes": attrs, "mode": 0 if isinstance(p, PointSet) else 1}
        if isinstance(p, LineSet):
            prim["indices"] = out.accessor(_array.array("I", p.segments), 1, _U32, "SCALAR", _ELEMENT_BUFFER)
        if mat is not None:
            prim["material"] = _material(out, mat)
        out.doc["meshes"].append({"name": nd.name, "primitives": [prim]})
        return len(out.doc["meshes"]) - 1
    if not is_geometry(p):
        return None
    if type(p).__name__ not in ("Mesh",):
        out.rep.note('into the mesh: %s "%s"' % (type(p).__name__, nd.name))
    require_complete(p, nd.name, h)
    rm = p.render_mesh(h)
    require_faces(rm.triangle_count, "glTF", nd)
    subs = mat.submaterials if isinstance(mat, MultiMaterial) else [mat]
    attrs = mesh_attributes(out, rm, subs, nd.name)
    idx = rm.indices
    tc = rm.triangle_count
    mid = rm.material_id if isinstance(mat, MultiMaterial) else None
    groups = {}
    for t in range(tc):
        g = mid[t] if mid is not None else 0
        groups.setdefault(g, []).append(t)
    if len(groups) > 1 or mid is not None:
        h.stress_amount(tc / 1024.0)
    big = rm.vertex_count > 65535
    prims = []
    names = _face_names(out, nd, rm)
    for g in sorted(groups):
        tris = groups[g]
        ii = _array.array("I" if big else "H")
        for t in tris:
            ii.extend((idx[3 * t], idx[3 * t + 1], idx[3 * t + 2]))
        prim = {"attributes": attrs, "indices": out.accessor(ii, 1, _U32 if big else _U16, "SCALAR", _ELEMENT_BUFFER),
                "mode": 4}
        sub = mat.sub(g) if isinstance(mat, MultiMaterial) else mat
        if sub is not None:
            prim["material"] = _material(out, sub)
        if names is not None:
            prim["extras"] = {"micro3d_face_names": [names[t] for t in tris]}
        prims.append(prim)
    out.doc["meshes"].append({"name": nd.name, "primitives": prims})
    return len(out.doc["meshes"]) - 1


def mesh_attributes(out, rm, subs, name):
    """Атрибуты вершин рендер-меша → аксессоры glTF (позиция, нормаль, UV с v вниз, касательные — только
    под карту нормалей материалов `subs`, цвет вершин); прочие каналы — в отчёт. Одно место для
    `encode_gltf` и снимка просмотрщика (`io.view`)."""
    h = out.h
    surface = None
    if "cad_chord_estimate" in rm.faces and "normal" in rm.channels:
        surface = rm.channels["normal"][1]
    pos = float_positions(h, rm.positions, rm.indices, "glTF "+str(name), normals=surface, indexed=True)
    attrs = {"POSITION": out.accessor(pos, 3, _FLOAT, "VEC3", _ARRAY_BUFFER, True)}
    ch = rm.channels
    if "normal" in ch:
        attrs["NORMAL"] = out.accessor(ch["normal"][1], 3, _FLOAT, "VEC3", _ARRAY_BUFFER)
    if "uv" in ch:
        uv = ch["uv"][1]
        flip = _array.array("f", uv)
        for i in range(1, len(flip), 2):
            flip[i] = 1.0 - flip[i]
        attrs["TEXCOORD_0"] = out.accessor(flip, 2, _FLOAT, "VEC2", _ARRAY_BUFFER)
    wants_t = any(isinstance(sm, StandardMaterial) and sm.effective_params(h).get("normal") is not None for sm in subs)
    if "tangent" in ch and ch["tangent"][0] == 4 and wants_t:          # касательные — только под карту нормалей
        attrs["TANGENT"] = out.accessor(ch["tangent"][1], 4, _FLOAT, "VEC4", _ARRAY_BUFFER)
    if "color" in ch:
        comp = ch["color"][0]
        attrs["COLOR_0"] = out.accessor(ch["color"][1], comp, _FLOAT, "VEC%d" % comp, _ARRAY_BUFFER)
    for cn in ch:
        if cn not in ("normal", "uv", "tangent", "color"):
            out.rep.skip('vertex channel %r "%s"' % (cn, name), "no glTF equivalent")
    return attrs


def _face_names(out, nd, rm):
    """Короткие имена граней по треугольникам рендер-меша (extras) или None."""
    reg = out.names
    if reg is None:
        return None
    nm = reg.node_names(nd)
    if not nm:
        return None
    ids = rm.faces.column("debug_id")
    if ids is None:
        return None
    ids = ids[1]
    tf = rm.tri_face
    return [nm.get(ids[tf[t] if tf is not None else t], "") for t in range(rm.triangle_count)]


def _camera(out, cam, name):
    if isinstance(cam, PerspectiveCamera):
        c = {"type": "perspective", "perspective": {"yfov": cam.fov_y, "znear": cam.near, "zfar": cam.far}}
    elif isinstance(cam, OrthographicCamera):
        hh = cam.height / 2.0
        c = {"type": "orthographic", "orthographic": {"xmag": hh, "ymag": hh, "znear": cam.near, "zfar": cam.far}}
        out.rep.note("ortho camera: xmag = ymag (aspect — of the frame)")
    else:
        out.rep.skip('camera "%s" (%s)' % (name, type(cam).__name__), "glTF has only perspective and ortho")
        return None
    c["name"] = name
    out.doc["cameras"].append(c)
    return len(out.doc["cameras"]) - 1


def _light(out, lt, name):
    if isinstance(lt, SpotLight):
        d = {"type": "spot", "spot": {"innerConeAngle": lt.cone_inner, "outerConeAngle": lt.cone_outer}}
    elif isinstance(lt, PointLight):
        d = {"type": "point"}
    elif isinstance(lt, DirectionalLight):
        d = {"type": "directional"}
        if math.isfinite(lt.beam_radius) or lt.angular_diameter:
            out.rep.skip('sun "%s": beam radius/angular size' % name, "not in glTF")
    else:
        out.rep.skip('light "%s" (%s)' % (name, type(lt).__name__), "glTF has only point, spot, sun")
        return None
    if lt.include is not None or lt.exclude is not None:
        out.rep.skip('light links "%s" (include/exclude)' % name, "not in glTF")
    d["name"] = name
    d["color"] = list(lt.color)
    d["intensity"] = float(lt.intensity if lt.intensity is not None else 0.0) if lt.enabled else 0.0
    out.lights.append(d)
    out.used.add("KHR_lights_punctual")
    return len(out.lights) - 1


def _node(out, nd, *, frame_child=None):
    h = out.h
    h.stress()
    g = {"name": nd.name}
    if nd._constraint is not None:
        par = nd.parent.world_matrix().m if nd.parent is not None else Mat4.identity().m
        local = _mat4_mul(_mat4_inverse(par), nd.world_matrix().m)
        g["matrix"] = _col_major(local)
        out.rep.note('link baked into the matrix: "%s"' % nd.name)
    else:
        t, r, s = nd.translation, nd.rotation, nd.scale
        if (t.x, t.y, t.z) != (0.0, 0.0, 0.0):
            g["translation"] = [t.x, t.y, t.z]
        if (r.x, r.y, r.z, r.w) != (0.0, 0.0, 0.0, 1.0):
            g["rotation"] = [r.x, r.y, r.z, r.w]
        if (s.x, s.y, s.z) != (1.0, 1.0, 1.0):
            g["scale"] = [s.x, s.y, s.z]
    if frame_child is not None:
        g["children"] = [frame_child]
        out.doc["nodes"].append(g)
        return len(out.doc["nodes"]) - 1
    p = nd.payload
    if isinstance(p, Camera):
        k = _camera(out, p, nd.name)
        if k is not None:
            g["camera"] = k
    elif isinstance(p, Light):
        k = _light(out, p, nd.name)
        if k is not None:
            g.setdefault("extensions", {})["KHR_lights_punctual"] = {"light": k}
    elif p is not None and (is_geometry(p) or isinstance(p, (PointSet, LineSet))):
        k = _mesh(out, nd)
        if k is not None:
            g["mesh"] = k
    elif p is not None and type(p).__name__ != "Empty":
        out.rep.skip("«%s» (%s)" % (nd.name, type(p).__name__), "no glTF equivalent")
    out.doc["nodes"].append(g)
    me = len(out.doc["nodes"]) - 1
    kids = [_node(out, c) for c in nd.children]
    if kids:
        out.doc["nodes"][me]["children"] = kids
    return me


def encode_gltf(scene, node=None, binary=False, name="scene", bake_size=1024, report=None):
    """Сцена (или поддерево) → `.glb` байтами (`binary=True`) или `ExportResult` {name.gltf, name.bin,
    картинки}. Отчёт (что запечено, что пропущено) — в `report` (Report), если дан."""
    with scene._process():
        h = scene.h
        rep = report if report is not None else Report()
        if not isinstance(bake_size, int) or bake_size < 1:
            raise MalformedError("encode_gltf: bake_size — an integer ≥ 1")
        out = _Out(h, rep, bake_size, binary)
        out.files = {}
        out.names = scene.names
        start = node if node is not None else scene.root
        parents = export_frames(scene, node)
        tops = [_node(out, c) for c in (start.children if start is scene.root else [start])]
        # Nonuniform scales and rotations can produce shear. Retain the chain of frames.
        for parent in parents:
            tops[0] = _node(out, parent, frame_child=tops[0])
        f = file_frame(rep, "glTF", "Y", scene.axes, export=True)    # glTF — Y вверх по спецификации (АРХ_ОСИ §5)
        if not f.identity:
            for k in tops:
                _reframe(out.doc["nodes"][k], f)
        if scene.unit != 1.0:
            out.doc["nodes"].append({"name": "<unit>", "scale": [scene.unit] * 3, "children": tops})
            tops = [len(out.doc["nodes"]) - 1]
            rep.note("scene units → root with scale %g (glTF is in meters)" % scene.unit)
        doc = out.doc
        doc["scenes"] = [{"name": name, "nodes": tops}]
        doc["scene"] = 0
        if out.lights:
            doc.setdefault("extensions", {})["KHR_lights_punctual"] = {"lights": out.lights}
        if out.used:
            doc["extensionsUsed"] = sorted(out.used)
        for key in ("bufferViews", "accessors", "meshes", "materials", "textures", "images", "samplers",
                    "cameras", "buffers"):
            if not doc[key]:
                del doc[key]
        out.buf += b"\0" * (-len(out.buf) % 4)
        if out.buf:
            doc["buffers"] = [{"byteLength": len(out.buf)}]
            if not binary:
                doc["buffers"][0]["uri"] = name + ".bin"
        js = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if binary:
            return pack_glb(js, out.buf)
        files = {name + ".gltf": js}
        if out.buf:
            files[name + ".bin"] = bytes(out.buf)
        files.update(out.files)
        return ExportResult(files, name + ".gltf", rep)


def pack_glb(js, buf):
    """Контейнер GLB: заголовок, блок JSON (дополнен пробелами до 4 байт), блок BIN (если есть)."""
    js = js + b" " * (-len(js) % 4)
    chunks = struct.pack("<II", len(js), _CH_JSON) + js
    if buf:
        chunks += struct.pack("<II", len(buf), _CH_BIN) + bytes(buf)
    return struct.pack("<III", GLB_MAGIC, 2, 12 + len(chunks)) + chunks


# ─────────────────────────────────────────────────────────────────────────────
# Импорт
# ─────────────────────────────────────────────────────────────────────────────

_P_COUNT = 1 << 28              # элементов аксессора: тяжело 2·10⁷ → ×10
_P_JSON_ITEMS = 1_000_000       # записей таблицы (узлы, аксессоры…): тяжело 10⁵ → ×10
_CTYPE = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
_NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
_NORM = {"b": 127.0, "B": 255.0, "h": 32767.0, "H": 65535.0}
_WRAP_OF = {v: k for k, v in _WRAP.items()}
SUPPORTED = ("KHR_lights_punctual", "KHR_materials_emissive_strength", "KHR_materials_transmission",
             "KHR_materials_ior", "KHR_texture_transform")


def _need(cond, what):
    if not cond:
        raise DecodeError("glTF: " + what)


def _int(v, what, lo=0, hi=None):
    _need(type(v) is int and v >= lo and (hi is None or v < hi), "%s — an integer in range" % what)
    return v


def _num(v, what):
    """Одно конечное число поля glTF (int/float, не bool) → float; иное — DecodeError (письмо канона К5)."""
    _need(type(v) in (int, float) and math.isfinite(v), "%s — a finite number" % what)
    return float(v)


def _nums(v, n, what):
    _need(isinstance(v, list) and len(v) == n and all(type(x) in (int, float) and math.isfinite(x) for x in v),
          "%s — %d finite numbers" % (what, n))
    return [float(x) for x in v]


class _In:
    """Читатель документа glTF: таблицы, буферы, аксессоры (кэш), под существом."""

    def __init__(self, doc, binchunk, resources, h, rep, limits):
        self.doc = doc
        self.bin = binchunk
        self.res = resources
        self.h = h
        self.rep = rep
        self.limits = limits
        self.buffers = {}
        self.acc_cache = {}
        self.tex_cache = {}
        self.mat_cache = {}

    def table(self, key):
        t = self.doc.get(key, [])
        _need(isinstance(t, list), "%s — an array" % key)
        self.h.strangeness(len(t), _P_JSON_ITEMS)
        return t

    def item(self, key, i):
        t = self.table(key)
        _int(i, "%s[%r]" % (key, i), 0, len(t))
        it = t[i]
        _need(isinstance(it, dict), "%s[%d] — an object" % (key, i))
        return it

    def buffer(self, i):
        b = self.buffers.get(i)
        if b is not None:
            return b
        it = self.item("buffers", i)
        n = _int(it.get("byteLength"), "buffers[%d].byteLength" % i, 0)
        uri = it.get("uri")
        if uri is None:
            _need(i == 0 and self.bin is not None, "buffer %d without uri outside GLB" % i)
            data = self.bin
        else:
            _need(isinstance(uri, str), "buffers[%d].uri — a string" % i)
            if self.res is None and not uri.startswith("data:"):
                raise DecodeError("glTF: external buffer %r — no resources given (resources=)" % uri)
            data = (self.res if self.res is not None else Resolver())(uri)
        _need(len(data) >= n, "buffer %d shorter than byteLength (%d < %d)" % (i, len(data), n))
        b = self.buffers[i] = memoryview(data)[:n]
        return b

    def view(self, i):
        it = self.item("bufferViews", i)
        buf = self.buffer(_int(it.get("buffer"), "bufferView.buffer"))
        off = _int(it.get("byteOffset", 0), "bufferView.byteOffset")
        ln = _int(it.get("byteLength"), "bufferView.byteLength", 1)
        _need(off + ln <= len(buf), "bufferView %d past the buffer" % i)
        st = it.get("byteStride")
        if st is not None:
            _int(st, "byteStride", 4, 253)
        return buf[off:off + ln], st

    def accessor(self, i):
        """→ (список float/int плоско, число компонент). Нормализованные — в [0,1]/[-1,1]."""
        got = self.acc_cache.get(i)
        if got is not None:
            return got
        h = self.h
        h.stress()
        a = self.item("accessors", i)
        ct = a.get("componentType")
        _need(ct in _CTYPE, "accessor %d: componentType %r" % (i, ct))
        tc, size = _CTYPE[ct]
        kind = a.get("type")
        _need(kind in _NCOMP, "accessor %d: type %r" % (i, kind))
        nc = _NCOMP[kind]
        count = _int(a.get("count"), "accessor.count", 1)
        h.strangeness(count, _P_COUNT)                 # страх ДО постройки
        h.stress_amount(count * nc / 1024.0)
        h.charge(count * nc * 8)
        norm = bool(a.get("normalized", False))
        if "bufferView" in a:
            raw, st = self.view(_int(a["bufferView"], "accessor.bufferView"))
            off = _int(a.get("byteOffset", 0), "accessor.byteOffset")
            el = size * nc
            stride = st or el
            _need(off % size == 0, "accessor %d: byteOffset is not a multiple of the component size" % i)
            _need(off + stride * (count - 1) + el <= len(raw), "accessor %d past the bufferView" % i)
            if stride == el:
                arr = _array.array(tc)
                arr.frombytes(bytes(raw[off:off + el * count]))
            else:
                arr = _array.array(tc)
                for k in range(count):
                    arr.frombytes(bytes(raw[off + k * stride: off + k * stride + el]))
            if _BIG and size > 1:
                arr.byteswap()
            vals = list(arr)
        else:
            vals = [0] * (count * nc)
        sp = a.get("sparse")
        if sp is not None:
            _need(isinstance(sp, dict), "sparse — an object")
            n = _int(sp.get("count"), "sparse.count", 1, count + 1)
            ix, va = sp.get("indices"), sp.get("values")
            _need(isinstance(ix, dict) and isinstance(va, dict), "sparse.indices/values")
            ict = ix.get("componentType")
            _need(ict in (5121, 5123, 5125), "sparse.indices.componentType")
            itc, isz = _CTYPE[ict]
            rawi, _s = self.view(_int(ix.get("bufferView"), "sparse.indices.bufferView"))
            io = _int(ix.get("byteOffset", 0), "sparse.indices.byteOffset")
            _need(io + isz * n <= len(rawi), "sparse.indices past the bufferView")
            ia = _array.array(itc)
            ia.frombytes(bytes(rawi[io:io + isz * n]))
            rawv, _s = self.view(_int(va.get("bufferView"), "sparse.values.bufferView"))
            vo = _int(va.get("byteOffset", 0), "sparse.values.byteOffset")
            _need(vo + size * nc * n <= len(rawv), "sparse.values past the bufferView")
            vv = _array.array(tc)
            vv.frombytes(bytes(rawv[vo:vo + size * nc * n]))
            if _BIG:
                if isz > 1:
                    ia.byteswap()
                if size > 1:
                    vv.byteswap()
            for k in range(n):
                j = ia[k]
                _need(j < count, "sparse: index %d past count" % j)
                vals[j * nc:(j + 1) * nc] = vv[k * nc:(k + 1) * nc]
        if norm:
            _need(tc in _NORM, "accessor %d: normalized on float/u32" % i)
            d = _NORM[tc]
            vals = [max(x / d, -1.0) for x in vals]
        got = self.acc_cache[i] = (vals, nc)
        return got

    # — текстуры и материалы —
    def texture(self, ref, colorspace):
        _need(isinstance(ref, dict), "texture reference — an object")
        ti = _int(ref.get("index"), "textureInfo.index")
        key = (ti, colorspace)
        got = self.tex_cache.get(key)
        if got is not None:
            return got
        if ref.get("texCoord", 0) != 0:
            self.rep.skip("texture %d: texCoord %r" % (ti, ref.get("texCoord")), "we have one UV set — 0 taken")
        t = self.item("textures", ti)
        src = t.get("source")
        if src is None:
            raise UnsupportedError("glTF: texture %d without source (image extensions are not supported)" % ti)
        im = self.item("images", _int(src, "texture.source"))
        if "bufferView" in im:
            raw, _s = self.view(_int(im["bufferView"], "image.bufferView"))
            data = bytes(raw)
        else:
            uri = im.get("uri")
            _need(isinstance(uri, str), "image without uri and bufferView")
            if self.res is None and not uri.startswith("data:"):
                raise DecodeError("glTF: image %r — no resources given (resources=)" % uri)
            data = (self.res if self.res is not None else Resolver())(uri)
        img = decode_image(data, h=self.h)
        if colorspace == "linear" and img.colorspace != "linear":
            img = Image(img.width, img.height, img.channels, img.data, "linear")
        wrap, filt = ("repeat", "repeat"), "trilinear"
        if "sampler" in t:
            sm = self.item("samplers", _int(t["sampler"], "texture.sampler"))
            wrap = (_WRAP_OF.get(sm.get("wrapS", 10497), "repeat"), _WRAP_OF.get(sm.get("wrapT", 10497), "repeat"))
            mf = sm.get("minFilter")
            filt = "nearest" if sm.get("magFilter") == 9728 and mf in (None, 9728) else \
                ("trilinear" if mf in (None, 9984, 9985, 9986, 9987) else "bilinear")
        mapping = None
        ext = (ref.get("extensions") or {}).get("KHR_texture_transform")
        if isinstance(ext, dict):
            sc = _nums(ext.get("scale", [1, 1]), 2, "texture_transform.scale")
            of = _nums(ext.get("offset", [0, 0]), 2, "texture_transform.offset")
            if ext.get("rotation", 0):
                self.rep.skip("KHR_texture_transform rotation", "not converted (v up here)")
            mapping = UVMap(tiling=sc, offset=(of[0], 1.0 - sc[1] - of[1]))
        tex = ImageTexture(img, wrap=wrap, filter=filt, colorspace=colorspace, mapping=mapping, h=self.h)
        self.tex_cache[key] = tex
        return tex

    def material(self, i):
        got = self.mat_cache.get(i)
        if got is not None:
            return got
        g = self.item("materials", i)
        pbr = g.get("pbrMetallicRoughness") or {}
        _need(isinstance(pbr, dict), "pbrMetallicRoughness — an object")
        ext = g.get("extensions") or {}
        kw = {}
        bc = _nums(pbr.get("baseColorFactor", [1, 1, 1, 1]), 4, "baseColorFactor")
        if "baseColorTexture" in pbr:
            t = self.texture(pbr["baseColorTexture"], "srgb")
            kw["base_color"] = t if bc == [1.0, 1.0, 1.0, 1.0] else _graph.Mul(t, tuple(bc))
        else:
            kw["base_color"] = tuple(bc)
        met = _num(pbr.get("metallicFactor", 1.0), "metallicFactor")
        rough = _num(pbr.get("roughnessFactor", 1.0), "roughnessFactor")
        if "metallicRoughnessTexture" in pbr:
            t = self.texture(pbr["metallicRoughnessTexture"], "linear")
            kw["metallic"] = _graph.Mul(_graph.Component(t, 2), met)
            kw["roughness"] = _graph.Mul(_graph.Component(t, 1), rough)
        else:
            kw["metallic"] = met
            kw["roughness"] = rough
        em = _nums(g.get("emissiveFactor", [0, 0, 0]), 3, "emissiveFactor")
        es = (ext.get("KHR_materials_emissive_strength") or {}).get("emissiveStrength", 1.0)
        em = [c * _num(es, "emissiveStrength") for c in em]
        if "emissiveTexture" in g:
            kw["emissive"] = _graph.Mul(self.texture(g["emissiveTexture"], "srgb"), tuple(em))
        elif any(em):
            kw["emissive"] = tuple(em)
        if "normalTexture" in g:
            nt = g["normalTexture"]
            kw["normal"] = _graph.NormalMap(self.texture(nt, "linear"), strength=_num(nt.get("scale", 1.0), "normalTexture.scale"))
        if "occlusionTexture" in g:
            self.rep.skip("occlusionTexture of material %d" % i, "AO here is a render element, not a material")
        tr = ext.get("KHR_materials_transmission")
        if isinstance(tr, dict):
            kw["transmission"] = _num(tr.get("transmissionFactor", 0.0), "transmissionFactor")
        ior = ext.get("KHR_materials_ior")
        if isinstance(ior, dict):
            kw["ior"] = _num(ior.get("ior", 1.5), "ior")
        am = g.get("alphaMode", "OPAQUE")
        _need(am in ("OPAQUE", "MASK", "BLEND"), "alphaMode %r" % (am,))
        mat = StandardMaterial(str(g.get("name", "material_%d" % i)), alpha_mode=am,
                               alpha_cutoff=_num(g.get("alphaCutoff", 0.5), "alphaCutoff"),
                               double_sided=bool(g.get("doubleSided", False)), **kw)
        self.mat_cache[i] = mat
        return mat


def _read_glb(data):
    _need(len(data) >= 20, "GLB: truncated header")
    magic, ver, length = struct.unpack_from("<III", data, 0)
    _need(ver == 2, "GLB: version %d (2 needed)" % ver)
    _need(length <= len(data) and length >= 20, "GLB: length %d ≠ file %d" % (length, len(data)))
    off = 12
    js = binc = None
    while off + 8 <= length:
        cl, ct = struct.unpack_from("<II", data, off)
        _need(off + 8 + cl <= length, "GLB: chunk past the end of the file")
        body = data[off + 8:off + 8 + cl]
        if ct == _CH_JSON and js is None:
            js = body
        elif ct == _CH_BIN and binc is None:
            _need(js is not None, "GLB: BIN before JSON")
            binc = body
        off += 8 + cl + (-cl % 4)
    _need(js is not None, "GLB: no JSON chunk")
    return js, binc


def _decompose(m16):
    """Матрица узла glTF (по столбцам) → (T, R, S) у нас."""
    m = [m16[c * 4 + r] for r in range(4) for c in range(4)]
    t = Vec3(m[3], m[7], m[11])
    sx = math.sqrt(m[0] ** 2 + m[4] ** 2 + m[8] ** 2)
    sy = math.sqrt(m[1] ** 2 + m[5] ** 2 + m[9] ** 2)
    sz = math.sqrt(m[2] ** 2 + m[6] ** 2 + m[10] ** 2)
    det = (m[0] * (m[5] * m[10] - m[6] * m[9]) - m[1] * (m[4] * m[10] - m[6] * m[8])
           + m[2] * (m[4] * m[9] - m[5] * m[8]))
    if det < 0:
        sx = -sx
    mm = list(m)
    for r in range(3):
        mm[r * 4 + 0] = m[r * 4 + 0] / (sx or 1.0)
    return t, _mat3_to_quat(mm), Vec3(sx, sy, sz)


def decode_gltf(data, scene=None, name="gltf", limits=None, parent=None, resources=None):
    """glTF 2.0 (`.gltf` JSON или `.glb`) → `ImportResult`. Внешние буферы и картинки — через
    `resources` (словарь, вызываемое или `Resolver`; `load` даёт папку файла дверью); `data:` URI —
    сами. Морфы, скины, анимации — пропуск с отчётом; неизвестное в `extensionsRequired` — отказ."""
    data = as_bytes(data, "decode_gltf")
    if scene is None:
        scene = Scene(limits)
    with scene.appending(parent if parent is not None else scene.root):
        h = scene.h
        rep = Report()
        h.stress()
        h.stress_amount(len(data) / 4096.0)
        if data[:4] == b"glTF":
            js, binc = _read_glb(data)
        else:
            js, binc = data, None
        doc = json_guarded(bytes(js), h, "glTF")
        _need(isinstance(doc, dict), "the root is an object")
        asset = doc.get("asset")
        _need(isinstance(asset, dict) and isinstance(asset.get("version"), str), "no asset.version")
        major = asset["version"].split(".")[0]
        if major != "2":
            raise UnsupportedError("glTF: version %r (2.x is read)" % asset["version"])
        req = doc.get("extensionsRequired") or []
        _need(isinstance(req, list), "extensionsRequired — an array")
        unknown = [e for e in req if e not in SUPPORTED]
        if unknown:
            raise UnsupportedError("glTF: required extensions are not supported: %s" % ", ".join(map(str, unknown)))
        for e in doc.get("extensionsUsed") or []:
            if e not in SUPPORTED:
                rep.skip("extension %s" % e, "not supported (not required)")
        res = resources if isinstance(resources, Resolver) or resources is None else Resolver(resources, h)
        rd = _In(doc, binc, res, h, rep, limits)
        for key, why in (("animations", "animation — after the animation subsystem"), ("skins", "skins — after the animation subsystem")):
            if doc.get(key):
                rep.skip("%s ×%d" % (key, len(doc[key])), why)
        lights = ((doc.get("extensions") or {}).get("KHR_lights_punctual") or {}).get("lights") or []
        scenes = rd.table("scenes")
        si = doc.get("scene", 0 if scenes else None)
        if si is None:
            roots = list(range(len(rd.table("nodes"))))
            rep.note("no scene — all nodes are roots")
        else:
            sc_ = rd.item("scenes", _int(si, "scene"))
            roots = sc_.get("nodes") or []
            _need(isinstance(roots, list), "scene.nodes — an array")
            if len(scenes) > 1:
                rep.skip("glTF scenes other than #%d (%d)" % (si, len(scenes) - 1), "the default scene is read")
        factor = import_scale(rep, "glTF", 1.0, scene)
        top = None
        if len(roots) != 1 or factor != 1.0:
            top = scene.add(Empty(name), parent, name, scale=(factor,) * 3)
        frame = file_frame(rep, "glTF", "Y", scene.axes)          # glTF — Y вверх; корни — в оси сцены
        seen = set()
        made = []

        def build(ni, par):
            _int(ni, "knot", 0, len(rd.table("nodes")))
            if ni in seen:
                raise DecodeError("glTF: node %d appears twice (a ring or a shared child)" % ni)
            seen.add(ni)
            g = rd.item("nodes", ni)
            nm = str(g.get("name", "node_%d" % ni))
            if "matrix" in g:
                t, r, s = _decompose(_nums(g["matrix"], 16, "node.matrix"))
            else:
                t = Vec3(*_nums(g.get("translation", [0, 0, 0]), 3, "translation"))
                r = Quat(*_nums(g.get("rotation", [0, 0, 0, 1]), 4, "rotation")).normalized()
                s = Vec3(*_nums(g.get("scale", [1, 1, 1]), 3, "scale"))
            payloads = []
            if "mesh" in g:
                payloads.append(_mesh_in(rd, _int(g["mesh"], "node.mesh"), nm))
                if "skin" in g or "weights" in g:
                    rep.skip('skin/weights of node "%s"' % nm, "after the animation subsystem")
            if "camera" in g:
                payloads.append((_camera_in(rd, _int(g["camera"], "node.camera")), None))
            le = (g.get("extensions") or {}).get("KHR_lights_punctual")
            if isinstance(le, dict):
                li = _int(le.get("light"), "light", 0, len(lights))
                payloads.append((_light_in(lights[li], rep), None))
            first = payloads[0] if payloads else (Empty(nm), None)
            if ni in root_set:
                t, r = reframe_trs(frame, t, r)
            nd = scene.add(first[0], par, nm, first[1], translation=t, rotation=r, scale=s)
            made.append(nd)
            for k, (pl, mat) in enumerate(payloads[1:]):
                made.append(scene.add(pl, nd, "%s.%d" % (nm, k + 1), mat))
            kids = g.get("children") or []
            _need(isinstance(kids, list), "children — an array")
            with h.descend():
                for c in kids:
                    build(c, nd)

        root_set = set(roots)
        for ri in roots:
            build(ri, top if top is not None else parent)
        root = top if top is not None else (made[0] if made else scene.root)
        rep.note("nodes", len(made))
        unchecked_groups(scene, root)        # группы файла — без FLOATING (детали врозь — замысел)
        return ImportResult(scene, root, rep)


def _mesh_in(rd, mi, nm):
    """Меш glTF → (Mesh, материал): примитивы-треугольники сливаются в один меш; разные материалы —
    MultiMaterial и material_id граней."""
    h = rd.h
    g = rd.item("meshes", mi)
    prims = g.get("primitives")
    _need(isinstance(prims, list) and prims, "mesh.primitives — a non-empty array")
    pos, idx, mids = _array.array("f"), _array.array("I"), _array.array("I")
    chans = {}
    mats, mat_ix = [], {}
    base = 0
    for pi, p in enumerate(prims):
        _need(isinstance(p, dict), "primitive — an object")
        mode = p.get("mode", 4)
        if mode not in (4, 5, 6):
            rd.rep.skip('primitive %d "%s" (mode %r)' % (pi, nm, mode), "points/lines do not go into the mesh")
            continue
        at = p.get("attributes")
        _need(isinstance(at, dict) and "POSITION" in at, "primitive without POSITION")
        if p.get("targets"):
            rd.rep.skip('morphs of primitive %d "%s"' % (pi, nm), "after the animation subsystem")
        P, nc = rd.accessor(_int(at["POSITION"], "POSITION"))
        _need(nc == 3, "POSITION — VEC3")
        vc = len(P) // 3
        local = {}
        for key, ch, want in (("NORMAL", "normal", 3), ("TEXCOORD_0", "uv", 2), ("TANGENT", "tangent", 4),
                              ("COLOR_0", "color", None)):
            if key in at:
                vals, c = rd.accessor(_int(at[key], key))
                _need(len(vals) // c == vc and (want is None or c == want), "%s: count/width ≠ POSITION" % key)
                if ch == "uv":
                    vals = list(vals)
                    for i in range(1, len(vals), 2):
                        vals[i] = 1.0 - vals[i]
                local[ch] = (c, vals)
        for key in at:
            if key not in ("POSITION", "NORMAL", "TEXCOORD_0", "TANGENT", "COLOR_0"):
                rd.rep.skip('attribute %s "%s"' % (key, nm), "not supported")
        if "indices" in p:
            ii, c = rd.accessor(_int(p["indices"], "indices"))
            _need(c == 1, "indices — SCALAR")
        else:
            ii = list(range(vc))
        tri = _triangles(ii, mode)
        for v in tri:
            _need(type(v) is int and 0 <= v < vc, "vertex index past POSITION")
        if pi and set(local) != set(chans):
            rd.rep.skip('columns of primitive %d "%s"' % (pi, nm), "differ between primitives — the common ones kept")
        for ch in list(chans):
            if ch not in local:
                del chans[ch]
        for ch, (c, vals) in local.items():
            if pi == 0 or ch in chans:
                cur = chans.setdefault(ch, (c, _array.array("f")))
                cur[1].extend(vals)
        pos.extend(P)
        idx.extend(v + base for v in tri)
        mk = p.get("material")
        key = mk if mk is not None else -1
        if key not in mat_ix:
            mat_ix[key] = len(mats)
            mats.append(rd.material(_int(mk, "primitive.material")) if mk is not None else None)
        mids.extend([mat_ix[key]] * (len(tri) // 3))
        base += vc
        h.stress()
    _need(base > 0, 'mesh "%s" without triangles' % nm)
    vcount = base
    chans = {k: v for k, v in chans.items() if len(v[1]) == v[0] * vcount}
    mesh = Mesh(pos, vcount, idx, len(idx) // 3, channels=chans or None,
                material_id=mids if len(mats) > 1 else None)
    if len(mats) > 1:
        mat = MultiMaterial([m_ if m_ is not None else StandardMaterial("default") for m_ in mats],
                            name=str(g.get("name", nm)))
    else:
        mat = mats[0] if mats else None
    return mesh, mat


def _triangles(ii, mode):
    ii = [int(x) for x in ii]
    if mode == 4:
        _need(len(ii) % 3 == 0, "TRIANGLES: index count is not a multiple of 3")
        return ii
    out = []
    for k in range(len(ii) - 2):
        if mode == 5:
            a, b, c = (ii[k], ii[k + 1], ii[k + 2]) if k % 2 == 0 else (ii[k + 1], ii[k], ii[k + 2])
        else:
            a, b, c = ii[0], ii[k + 1], ii[k + 2]
        out.extend((a, b, c))
    return out


def _camera_in(rd, ci):
    c = rd.item("cameras", ci)
    t = c.get("type")
    if t == "perspective":
        p = c.get("perspective") or {}
        far = p.get("zfar")
        return PerspectiveCamera(fov_y=_num(p.get("yfov"), "yfov"), near=_num(p.get("znear", 0.01), "znear"),
                                 far=_num(far, "zfar") if far is not None else 10000.0)
    if t == "orthographic":
        o = c.get("orthographic") or {}
        return OrthographicCamera(height=2.0 * _num(o.get("ymag"), "ymag"), near=_num(o.get("znear", 0.01), "znear"),
                                  far=_num(o.get("zfar", 10000.0), "zfar"))
    raise DecodeError("glTF: camera %d — type %r" % (ci, t))


def _light_in(d, rep):
    _need(isinstance(d, dict), "light — an object")
    col = tuple(_nums(d.get("color", [1, 1, 1]), 3, "light.color"))
    inten = _num(d.get("intensity", 1.0), "light.intensity")
    if "range" in d:
        rep.skip("light range %r" % d.get("name"), "we have physical falloff without a cutoff")
    t = d.get("type")
    if t == "point":
        return PointLight(intensity=inten, color=col)
    if t == "spot":
        sp = d.get("spot") or {}
        return SpotLight(intensity=inten, color=col, cone_inner=_num(sp.get("innerConeAngle", 0.0), "innerConeAngle"),
                         cone_outer=_num(sp.get("outerConeAngle", math.pi / 4), "outerConeAngle"))
    if t == "directional":
        return DirectionalLight(intensity=inten, color=col)
    raise DecodeError("glTF: light — type %r" % (t,))


def _encode_glb(scene, node=None, **kw):
    return encode_gltf(scene, node, True, **kw)


register(Format("glb", (".glb",), decode_gltf, _encode_glb))
register(Format("gltf", (".gltf",), decode_gltf, encode_gltf, multi=True))
