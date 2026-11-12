# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""gpu.shader — общий источник шейдеров слоя «GPU ОС» (`АРХ_GPU_ОС.md` §3, §2.4): шейдер описан
ДАННЫМИ (вид, ресурсы, переменные между стадиями, выходы, общая память, размер группы) и телом в
общем подмножестве; генератор пишет вход шейдера сам и выдаёт диалект бэкенда:

    hlsl   — HLSL 5.0 (d3d11)          glsl   — GLSL 4.30 core (gl)
    msl    — Metal Shading Language    gles   — GLSL ES 3.00 (только растр, для просмотрщика)

Тело — операторы; встроенные и макросы общего подмножества (одинаковы во всех диалектах):

    вершинный:   VERTEX_ID, INSTANCE_ID (uint); пишет POSITION (float4) и переменные `varyings`
    пиксельный:  FRAG_COORD (float4, пиксели, начало — верх-лево); читает `varyings`; пишет COLOR0…
    вычисления:  GLOBAL_ID, GROUP_ID, LOCAL_ID (uint3), LOCAL_INDEX (uint)
    SAMPLE(t, s, uv)  SAMPLE_LOD(t, s, uv, l)  FETCH(t, xy, l)
    LOAD(b, i)  STORE(b, i, v)  ALOAD(b, i)  ASTORE(b, i, v)          (A… — у атомарных буферов)
    ATOMIC_ADD(b, i, v)  ATOMIC_MIN(…)  ATOMIC_MAX(…)  ATOMIC_ADD_OLD(b, i, v, old)
    IMAGE_STORE(img, xy, float4)  IMAGE_STORE_U(img, xy, uint4)  GROUP_BARRIER()
    DISCARD()    (пиксельный: фрагмент отброшен — не пишет цели и глубину)
    DDX(v) DDY(v) (пиксельный: производная по FRAG_COORD.x / .y)   FRONT_FACING (пиксельный, bool: лицо —
                 против часовой в NDC, как у отсечения)
    типы float2/3/4, uint2/3/4, int2/3/4, float4x4; mix, saturate, mul(m, v), rsqrt, fract, atan2

Соглашения одни (АРХ §2.4): клип z ∈ [0, 1], строка 0 картинки — верх; GL приводится в конце
вершинного шейдера. Вспомогательные функции (`functions`) — чистые: ресурсы и постоянные получают
параметрами (в MSL ресурсы — параметры входа). Постоянные — `float4`, `uint4`, `int4`, `float4x4`
(столбцами) — макет совпадает у std140, cbuffer и Metal.
"""
import re
import struct

from ..core.errors import MalformedError, UnsupportedError

DIALECTS = ("hlsl", "glsl", "msl", "gles")
CONST_TYPES = {"float4": 16, "uint4": 16, "int4": 16, "float4x4": 64}
BUF_TYPES = {"float": 4, "uint": 4, "float4": 16, "uint4": 16}
VAR_TYPES = ("float", "float2", "float3", "float4", "uint", "uint2", "uint3", "uint4", "int", "int2", "int3", "int4")
OUT_TYPES = ("float4", "uint4")
IMAGE_FORMATS = ("rgba8", "rgba16f", "rgba32f", "r32ui")
#: служебные слоты слоя (АРХ §2.4): постоянные «база групп» резки вычислений
SLOT_INTERNAL = {"hlsl": 13, "glsl": 13, "msl": 30}
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,40}$")
_RESERVED = {"POSITION", "FRAG_COORD", "FRONT_FACING", "DDX", "DDY", "VERTEX_ID", "INSTANCE_ID", "GLOBAL_ID", "GROUP_ID", "LOCAL_ID",
             "LOCAL_INDEX", "main", "constants", "texture", "sampler", "buffer", "shared", "image",
             "vertex", "fragment", "kernel", "in", "out", "uniform", "input", "output", "point", "line",
             "sample", "half", "float", "uint", "int", "bool", "struct", "device", "constant", "thread",
             "level", "position", "flat", "access", "read", "write", "threadgroup", "metal", "discard"}
_MAX_RES = 8                      # ресурсов одного класса — гарантированный низ у всех API
_MAX_TEXT = 1 << 20               # текст тела и функций — не больше 1 МБ


class Shader:
    """Описание шейдера. kind: "raster" (vs + fs) | "compute" (cs).

    constants — [(имя, тип)] одного блока (привязка под именем "constants");
    buffers   — [(имя, тип, "read" | "rw" | "atomic")]; textures — [(имя, "float" | "uint", сэмплер|None)];
    samplers  — [имя]; images — [(имя, формат)]; varyings — [(имя, тип, "smooth" | "flat")];
    outputs   — [тип] целей растра по порядку (COLOR0…); shared — [(имя, тип, длина)];
    group     — (x, y, z) потоков группы; functions — текст чистых функций; vs, fs, cs — тела.
    """

    def __init__(self, kind, constants=(), buffers=(), textures=(), samplers=(), images=(), varyings=(),
                 outputs=(), shared=(), group=None, functions="", vs="", fs="", cs="", name="shader"):
        for what, seq, lim in (("constants", constants, 64), ("buffers", buffers, _MAX_RES), ("textures", textures, _MAX_RES),
                               ("samplers", samplers, _MAX_RES), ("images", images, _MAX_RES), ("varyings", varyings, 16),
                               ("outputs", outputs, 4), ("shared", shared, _MAX_RES)):
            if len(seq) > lim:                                              # до копирования: длина — O(1)
                raise MalformedError("shader: %s — at most %d" % (what, lim))
        for what, txt in (("functions", functions), ("vs", vs), ("fs", fs), ("cs", cs), ("name", name)):
            if not isinstance(txt, str) or len(txt) > _MAX_TEXT:
                raise MalformedError("shader: %s — a string no longer than %d" % (what, _MAX_TEXT))
        self.kind = kind
        self.constants = tuple(tuple(c) for c in constants)
        self.buffers = tuple(tuple(b) for b in buffers)
        self.textures = tuple(tuple(t) for t in textures)
        self.samplers = tuple(samplers)
        self.images = tuple(tuple(i) for i in images)
        self.varyings = tuple(tuple(v) for v in varyings)
        self.outputs = tuple(outputs)
        self.shared = tuple(tuple(x) for x in shared)
        self.group = tuple(group) if group is not None else None
        self.functions = functions
        self.vs, self.fs, self.cs = vs, fs, cs
        self.name = name
        validate(self)

    def layout(self):
        """Привязки по имени: имя → (класс, номер в классе); класс — constants | buffer | texture |
        image | sampler. Номера — по порядку объявления; слоты API из них считает бэкенд."""
        out = {}
        if self.constants:
            out["constants"] = ("constants", 0)
        for i, b in enumerate(self.buffers):
            out[b[0]] = ("buffer", i)
        for i, t in enumerate(self.textures):
            out[t[0]] = ("texture", i)
        for i, im in enumerate(self.images):
            out[im[0]] = ("image", i)
        for i, s in enumerate(self.samplers):
            out[s] = ("sampler", i)
        return out

    def constants_size(self):
        return sum(CONST_TYPES[t] for _n, t in self.constants)

    def pack_constants(self, values):
        """Байты блока постоянных: словарь имя → значение (float4 — 4 числа, float4x4 — 16 чисел
        СТОЛБЦАМИ). Недостающее — нули; лишнее имя — MalformedError."""
        extra = set(values) - {n for n, _t in self.constants}
        if extra:
            raise MalformedError("pack_constants: no constants %s" % sorted(extra))
        out = b""
        for n, t in self.constants:
            v = values.get(n)
            cnt = 16 if t == "float4x4" else 4
            v = [0] * cnt if v is None else list(v)
            if len(v) != cnt:
                raise MalformedError("pack_constants: %s — %d numbers, given %d" % (n, cnt, len(v)))
            out += struct.pack("<%d%s" % (cnt, {"float4": "f", "float4x4": "f", "uint4": "I", "int4": "i"}[t]), *v)
        return out


def _name_ok(n, where):
    if not isinstance(n, str) or not _NAME.match(n) or n in _RESERVED or n.startswith("gl") or "__" in n \
            or re.match(r"^COLOR[0-9]+$", n):
        raise MalformedError("shader: name %r (%s) — Latin letters, digits, _, not reserved" % (n, where))


def validate(sh):
    """Проверка описания до генерации: имена, типы, классы ресурсов по виду шейдера, пределы."""
    if sh.kind not in ("raster", "compute"):
        raise MalformedError("shader: kind — raster | compute")
    names = []
    for n, t in sh.constants:
        _name_ok(n, "constant")
        if t not in CONST_TYPES:
            raise MalformedError("shader: constant %s — type %s (%s)" % (n, t, "/".join(CONST_TYPES)))
        names.append(n)
    for b in sh.buffers:
        if len(b) != 3 or b[1] not in BUF_TYPES or b[2] not in ("read", "rw", "atomic"):
            raise MalformedError("shader: buffer %r — (name, %s, read|rw|atomic)" % (b, "|".join(BUF_TYPES)))
        if b[2] == "atomic" and b[1] != "uint":
            raise MalformedError("shader: atomic buffer %s — uint only" % b[0])
        _name_ok(b[0], "buffer")
        names.append(b[0])
    for t in sh.textures:
        if len(t) != 3 or t[1] not in ("float", "uint") or (t[2] is not None and t[2] not in sh.samplers):
            raise MalformedError("shader: texture %r — (name, float|uint, a sampler from samplers or None)" % (t,))
        if t[1] == "uint" and t[2] is not None:
            raise MalformedError("shader: uint texture %s — FETCH only, without a sampler" % t[0])
        _name_ok(t[0], "texture")
        names.append(t[0])
    for s in sh.samplers:
        _name_ok(s, "sampler")
        names.append(s)
    for im in sh.images:
        if len(im) != 2 or im[1] not in IMAGE_FORMATS:
            raise MalformedError("shader: image %r — (name, %s)" % (im, "|".join(IMAGE_FORMATS)))
        _name_ok(im[0], "image")
        names.append(im[0])
    for v in sh.varyings:
        if len(v) != 3 or v[1] not in VAR_TYPES or v[2] not in ("smooth", "flat"):
            raise MalformedError("shader: varying %r — (name, type, smooth|flat)" % (v,))
        if v[1][0] in "ui" and v[2] != "flat":
            raise MalformedError("shader: integer varying %s — flat only" % v[0])
        _name_ok(v[0], "varying")
        names.append(v[0])
    for x in sh.shared:
        if len(x) != 3 or x[1] not in ("float", "uint", "int") or not (isinstance(x[2], int) and 1 <= x[2] <= 8192):
            raise MalformedError("shader: shared memory %r — (name, float|uint|int, 1…8192)" % (x,))
        _name_ok(x[0], "shared memory")
        names.append(x[0])
    if len(set(names)) != len(names):
        raise MalformedError("shader: names repeat")
    for cls, lst in (("buffers", sh.buffers), ("textures", sh.textures), ("images", sh.images),
                     ("samplers", sh.samplers)):
        if len(lst) > _MAX_RES:
            raise MalformedError("shader: %s more than %d" % (cls, _MAX_RES))
    if sh.kind == "raster":
        if sh.images or sh.shared or any(b[2] != "read" for b in sh.buffers):
            raise MalformedError("raster shader: resources are read-only (writes, atomics, shared memory — in compute)")
        if not sh.vs or not sh.fs or sh.cs:
            raise MalformedError("raster shader: needs vs and fs, without cs")
        if not (1 <= len(sh.outputs) <= 4) or any(o not in OUT_TYPES for o in sh.outputs):
            raise MalformedError("raster shader: outputs — 1…4 of %s" % "/".join(OUT_TYPES))
        if sh.group is not None:
            raise MalformedError("raster shader: group — only in compute")
    else:
        if sh.varyings or sh.outputs or sh.vs or sh.fs or not sh.cs:
            raise MalformedError("compute shader: cs only (without varyings, outputs, vs, fs)")
        g = sh.group
        if g is None or len(g) != 3 or not all(isinstance(x, int) and x >= 1 for x in g) or g[0] * g[1] * g[2] > 1024:
            raise MalformedError("compute shader: group — (x, y, z), at most 1024 threads")


# ── прелюдии общего подмножества ──────────────────────────────────────────────
_GLSL_PRE = """#define float2 vec2
#define float3 vec3
#define float4 vec4
#define uint2 uvec2
#define uint3 uvec3
#define uint4 uvec4
#define int2 ivec2
#define int3 ivec3
#define int4 ivec4
#define float4x4 mat4
#define saturate(x) clamp((x), 0.0, 1.0)
#define mul(m, v) ((m) * (v))
#define rsqrt inversesqrt
#define atan2(y, x) atan((y), (x))
#define SAMPLE(t, s, uv) texture(t, (uv))
#define SAMPLE_LOD(t, s, uv, l) textureLod(t, (uv), float(l))
#define FETCH(t, xy, l) texelFetch(t, ivec2(xy), int(l))
#define DISCARD() discard
#define DDX(v) dFdx(v)
#define DDY(v) dFdy(v)
"""
_GLSL_CS = """#define LOAD(b, i) b[i]
#define STORE(b, i, v) b[i] = (v)
#define ALOAD(b, i) b[i]
#define ASTORE(b, i, v) b[i] = (v)
#define ATOMIC_ADD(b, i, v) atomicAdd(b[i], (v))
#define ATOMIC_MIN(b, i, v) atomicMin(b[i], (v))
#define ATOMIC_MAX(b, i, v) atomicMax(b[i], (v))
#define ATOMIC_ADD_OLD(b, i, v, o) o = atomicAdd(b[i], (v))
#define IMAGE_STORE(img, xy, v) imageStore(img, ivec2(xy), (v))
#define IMAGE_STORE_U(img, xy, v) imageStore(img, ivec2(xy), (v))
#define GROUP_BARRIER() memoryBarrierShared(); barrier()
"""
_HLSL_PRE = """#define mix lerp
#define fract frac
#define SAMPLE(t, s, uv) t.Sample(s, (uv))
#define SAMPLE_LOD(t, s, uv, l) t.SampleLevel(s, (uv), (l))
#define FETCH(t, xy, l) t.Load(int3(int2(xy), int(l)))
#define LOAD(b, i) b[i]
#define STORE(b, i, v) b[i] = (v)
#define ALOAD(b, i) b[i]
#define ASTORE(b, i, v) b[i] = (v)
#define ATOMIC_ADD(b, i, v) InterlockedAdd(b[i], (v))
#define ATOMIC_MIN(b, i, v) InterlockedMin(b[i], (v))
#define ATOMIC_MAX(b, i, v) InterlockedMax(b[i], (v))
#define ATOMIC_ADD_OLD(b, i, v, o) InterlockedAdd(b[i], (v), o)
#define IMAGE_STORE(img, xy, v) img[uint2(xy)] = (v)
#define IMAGE_STORE_U(img, xy, v) img[uint2(xy)] = (v).x
#define GROUP_BARRIER GroupMemoryBarrierWithGroupSync
#define DDX(v) ddx(v)
#define DDY(v) ddy(v)
"""
# fxc не принимает макрос-функцию без параметров (`#define DISCARD() discard` — X1500): у HLSL `DISCARD()`
# подставляет генератор, в тексте пиксельной стадии
_HLSL_DISCARD = ("DISCARD()", "discard")
_MSL_PRE = """#include <metal_stdlib>
using namespace metal;
#define mul(m, v) ((m) * (v))
#define SAMPLE(t, s, uv) t.sample(s, (uv))
#define SAMPLE_LOD(t, s, uv, l) t.sample(s, (uv), level(l))
#define FETCH(t, xy, l) t.read(uint2(xy), uint(l))
#define LOAD(b, i) b[i]
#define STORE(b, i, v) b[i] = (v)
#define ALOAD(b, i) atomic_load_explicit(&(b)[i], memory_order_relaxed)
#define ASTORE(b, i, v) atomic_store_explicit(&(b)[i], (v), memory_order_relaxed)
#define ATOMIC_ADD(b, i, v) atomic_fetch_add_explicit(&(b)[i], (v), memory_order_relaxed)
#define ATOMIC_MIN(b, i, v) atomic_fetch_min_explicit(&(b)[i], (v), memory_order_relaxed)
#define ATOMIC_MAX(b, i, v) atomic_fetch_max_explicit(&(b)[i], (v), memory_order_relaxed)
#define ATOMIC_ADD_OLD(b, i, v, o) o = atomic_fetch_add_explicit(&(b)[i], (v), memory_order_relaxed)
#define IMAGE_STORE(img, xy, v) img.write((v), uint2(xy))
#define IMAGE_STORE_U(img, xy, v) img.write((v), uint2(xy))
#define GROUP_BARRIER() threadgroup_barrier(mem_flags::mem_threadgroup)
#define DISCARD() discard_fragment()
#define DDX(v) dfdx(v)
#define DDY(v) dfdy(v)
"""

_GLSL_T = {"float4x4": "mat4", "float4": "vec4", "uint4": "uvec4", "int4": "ivec4", "float": "float", "uint": "uint"}
_ZERO = {"float": "0.0", "uint": "0u", "int": "0"}


def _zero(t, dialect="glsl"):
    """Нулевое значение типа: у HLSL векторный конструктор из одного числа не собирается — приведение."""
    base = "float" if t.startswith("float") else ("uint" if t.startswith("uint") else "int")
    n = t[len(base):] or ""
    if not n:
        return _ZERO[base]
    return "(%s)0" % t if dialect == "hlsl" else "%s(%s)" % (t, _ZERO[base])


def generate(sh, dialect):
    """Текст шейдера диалекта → {"vs": …, "fs": …} (растр) или {"cs": …} (вычисления); входы —
    `vs_main`, `fs_main`, `cs_main` (у GLSL — `main` каждой стадии)."""
    if dialect not in DIALECTS:
        raise MalformedError("generate: dialect — %s" % "|".join(DIALECTS))
    if dialect == "gles":
        if sh.kind != "raster":
            raise UnsupportedError("GLSL ES 3.00: no compute shaders (WebGL2)")
        if sh.buffers:
            raise UnsupportedError("GLSL ES 3.00: no storage (WebGL2) — vertices from textures")
    fn = {"hlsl": _hlsl, "glsl": _glsl, "msl": _msl, "gles": _glsl}[dialect]
    return fn(sh, dialect)


# ── HLSL 5.0 ─────────────────────────────────────────────────────────────────
def _hlsl_res(sh):
    out = []
    if sh.constants:
        out.append("cbuffer C0 : register(b0) {\n%s\n};" % "\n".join("    %s %s;" % (t, n) for n, t in sh.constants))
    t_slot = u_slot = 0
    for n, ty, acc in sh.buffers:
        if acc == "read":
            out.append("StructuredBuffer<%s> %s : register(t%d);" % (ty, n, t_slot)); t_slot += 1
        else:
            out.append("RWStructuredBuffer<%s> %s : register(u%d);" % (ty, n, u_slot)); u_slot += 1
    for n, k, _s in sh.textures:
        out.append("Texture2D<%s> %s : register(t%d);" % ("float4" if k == "float" else "uint4", n, t_slot)); t_slot += 1
    for n, f in sh.images:
        out.append("RWTexture2D<%s> %s : register(u%d);" % ("uint" if f == "r32ui" else "float4", n, u_slot)); u_slot += 1
    for i, s in enumerate(sh.samplers):
        out.append("SamplerState %s : register(s%d);" % (s, i))
    return "\n".join(out)


def _hlsl(sh, dialect):
    head = _HLSL_PRE + _hlsl_res(sh) + "\n"
    if sh.kind == "compute":
        gx, gy, gz = sh.group
        sh_mem = "\n".join("groupshared %s %s[%d];" % (t, n, c) for n, t, c in sh.shared)
        return {"cs": head + "cbuffer L_ : register(b%d) { uint4 _group_base; };\n%s\n%s\n"
                "[numthreads(%d, %d, %d)]\nvoid cs_main(uint3 _gid : SV_DispatchThreadID, uint3 _grp : SV_GroupID, "
                "uint3 _lid : SV_GroupThreadID, uint _lix : SV_GroupIndex) {\n"
                "    uint3 GLOBAL_ID = _gid + _group_base.xyz * uint3(%d, %d, %d);\n"
                "    uint3 GROUP_ID = _grp + _group_base.xyz;\n    uint3 LOCAL_ID = _lid;\n    uint LOCAL_INDEX = _lix;\n"
                "    {\n%s\n    }\n}\n" % (SLOT_INTERNAL["hlsl"], sh_mem, sh.functions, gx, gy, gz, gx, gy, gz, sh.cs)}
    vstruct = "struct VOut_ {\n    float4 POSITION_ : SV_Position;\n%s\n};\n" % "\n".join(
        "    %s%s %s : TEXCOORD%d;" % ("nointerpolation " if q == "flat" else "", t, n, i)
        for i, (n, t, q) in enumerate(sh.varyings))
    vloc = "\n".join("    %s %s = %s;" % (t, n, _zero(t, "hlsl")) for n, t, _q in sh.varyings)
    vcopy = "\n".join("    o_.%s = %s;" % (n, n) for n, _t, _q in sh.varyings)
    vs = (head + vstruct + sh.functions + "\nVOut_ vs_main(uint VERTEX_ID : SV_VertexID, uint INSTANCE_ID : SV_InstanceID) {\n"
          "    float4 POSITION = float4(0.0, 0.0, 0.0, 1.0);\n%s\n    {\n%s\n    }\n    VOut_ o_;\n"
          "    o_.POSITION_ = POSITION;\n%s\n    return o_;\n}\n" % (vloc, sh.vs, vcopy))
    fstruct = "struct FOut_ {\n%s\n};\n" % "\n".join("    %s COLOR%d : SV_Target%d;" % (t, i, i) for i, t in enumerate(sh.outputs))
    floc = "\n".join("    %s %s = i_.%s;" % (t, n, n) for n, t, _q in sh.varyings)
    cloc = "\n".join("    %s COLOR%d = %s;" % (t, i, _zero(t, "hlsl")) for i, t in enumerate(sh.outputs))
    ccopy = "\n".join("    o_.COLOR%d = COLOR%d;" % (i, i) for i in range(len(sh.outputs)))
    fs = (head + vstruct + fstruct + sh.functions + "\nFOut_ fs_main(VOut_ i_, bool FRONT_FACING : SV_IsFrontFace) {\n    float4 FRAG_COORD = i_.POSITION_;\n"
          "%s\n%s\n    {\n%s\n    }\n    FOut_ o_;\n%s\n    return o_;\n}\n" % (floc, cloc, sh.fs.replace(*_HLSL_DISCARD), ccopy))
    return {"vs": vs, "fs": fs}


# ── GLSL 4.30 core и GLSL ES 3.00 ────────────────────────────────────────────
def _glsl_res(sh, es, stage):
    out = []
    if sh.constants:
        out.append("layout(std140%s) uniform C0 {\n%s\n};" % ("" if es else ", binding = 0", "\n".join(
            "    %s %s;" % (_GLSL_T[t], n) for n, t in sh.constants)))
    for i, (n, ty, acc) in enumerate(sh.buffers):
        out.append("layout(std430, binding = %d) %sbuffer B_%s { %s %s[]; };" % (
            i, "readonly " if acc == "read" else "", n, _GLSL_T[ty], n))
    for i, (n, k, _s) in enumerate(sh.textures):
        prec = "highp " if es else ""
        out.append("%suniform %s%s %s;" % ("" if es else "layout(binding = %d) " % i, prec,
                                           "sampler2D" if k == "float" else "usampler2D", n))
    for i, (n, f) in enumerate(sh.images):
        out.append("layout(binding = %d, %s) writeonly uniform %s %s;" % (i, f, "uimage2D" if f == "r32ui" else "image2D", n))
    return "\n".join(out)


def _glsl(sh, dialect):
    es = dialect == "gles"
    ver = "#version 300 es\nprecision highp float;\nprecision highp int;\n" if es else "#version 430 core\n"
    pre = _GLSL_PRE
    if sh.kind == "compute":
        gx, gy, gz = sh.group
        sh_mem = "\n".join("shared %s %s[%d];" % (t, n, c) for n, t, c in sh.shared)
        return {"cs": ver + pre + _GLSL_CS + "layout(local_size_x = %d, local_size_y = %d, local_size_z = %d) in;\n" % (gx, gy, gz)
                + "layout(std140, binding = %d) uniform L_ { uvec4 _group_base; };\n" % SLOT_INTERNAL["glsl"]
                + _glsl_res(sh, False, "cs") + "\n" + sh_mem + "\n"
                + "#define GLOBAL_ID (gl_GlobalInvocationID + _group_base.xyz * gl_WorkGroupSize)\n"
                  "#define GROUP_ID (gl_WorkGroupID + _group_base.xyz)\n#define LOCAL_ID gl_LocalInvocationID\n"
                  "#define LOCAL_INDEX gl_LocalInvocationIndex\n" + sh.functions
                + "\nvoid main() {\n    {\n%s\n    }\n}\n" % sh.cs}
    if not es:
        pre += "#define LOAD(b, i) b[i]\n"
    # ES 3.00: location у переменных между стадиями запрещён — связь по имени
    loc = (lambda i: "") if es else (lambda i: "layout(location = %d) " % i)
    vary_out = "\n".join("%s%sout %s %s;" % (loc(i), "flat " if q == "flat" else "", t, n)
                         for i, (n, t, q) in enumerate(sh.varyings))
    vary_in = "\n".join("%s%sin %s %s;" % (loc(i), "flat " if q == "flat" else "", t, n)
                        for i, (n, t, q) in enumerate(sh.varyings))
    # GL → соглашения слоя (АРХ §2.4): строка 0 — верх (y → −y), клип z [0, 1] → [−1, 1]
    fix = "" if es else "    gl_Position.y = -gl_Position.y;\n"
    vs = (ver + pre + _glsl_res(sh, es, "vs") + "\n" + vary_out + "\n#define VERTEX_ID uint(gl_VertexID)\n"
          "#define INSTANCE_ID uint(gl_InstanceID)\n" + sh.functions + "\nvoid main() {\n"
          "    float4 POSITION = float4(0.0, 0.0, 0.0, 1.0);\n    {\n%s\n    }\n    gl_Position = POSITION;\n%s"
          "    gl_Position.z = 2.0 * gl_Position.z - gl_Position.w;\n}\n" % (sh.vs, fix))
    outs = "\n".join("layout(location = %d) out %s COLOR%d;" % (i, t, i) for i, t in enumerate(sh.outputs))
    fs = (ver + pre + _glsl_res(sh, es, "fs") + "\n" + vary_in + "\n" + outs + "\n#define FRAG_COORD gl_FragCoord\n#define FRONT_FACING gl_FrontFacing\n"
          + sh.functions + "\nvoid main() {\n%s\n    {\n%s\n    }\n}\n" % (
              "\n".join("    COLOR%d = %s;" % (i, _zero(t)) for i, t in enumerate(sh.outputs)), sh.fs))
    return {"vs": vs, "fs": fs}


# ── Metal Shading Language ───────────────────────────────────────────────────
def _msl_res(sh):
    """Параметры входа MSL: (текст параметров, текст #define полей постоянных)."""
    params = []
    defs = ""
    if sh.constants:
        params.append("constant C0_t& C0_ [[buffer(0)]]")
        defs = "".join("#define %s (C0_.%s)\n" % (n, n) for n, _t in sh.constants)
    for i, (n, ty, acc) in enumerate(sh.buffers):
        if acc == "read":
            params.append("const device %s* %s [[buffer(%d)]]" % (ty, n, i + 1))
        elif acc == "rw":
            params.append("device %s* %s [[buffer(%d)]]" % (ty, n, i + 1))
        else:
            params.append("device atomic_uint* %s [[buffer(%d)]]" % (n, i + 1))
    for i, (n, k, _s) in enumerate(sh.textures):
        params.append("texture2d<%s> %s [[texture(%d)]]" % (k, n, i))
    for i, (n, f) in enumerate(sh.images):
        params.append("texture2d<%s, access::write> %s [[texture(%d)]]" % (
            "uint" if f == "r32ui" else "float", n, len(sh.textures) + i))
    for i, s in enumerate(sh.samplers):
        params.append("sampler %s [[sampler(%d)]]" % (s, i))
    return params, defs


def _msl(sh, dialect):
    head = _MSL_PRE
    if sh.constants:
        head += "struct C0_t {\n%s\n};\n" % "\n".join("    %s %s;" % (t, n) for n, t in sh.constants)
    params, defs = _msl_res(sh)
    if sh.kind == "compute":
        gx, gy, gz = sh.group
        head += "struct L_t { uint4 _group_base; };\n" + sh.functions + "\n" + defs
        p = params + ["constant L_t& L_ [[buffer(%d)]]" % SLOT_INTERNAL["msl"],
                      "uint3 _gid [[thread_position_in_grid]]", "uint3 _grp [[threadgroup_position_in_grid]]",
                      "uint3 _lid [[thread_position_in_threadgroup]]", "uint _lix [[thread_index_in_threadgroup]]"]
        sh_mem = "\n".join("    threadgroup %s %s[%d];" % (t, n, c) for n, t, c in sh.shared)
        return {"cs": head + "kernel void cs_main(%s) {\n" % ",\n    ".join(p)
                + "    uint3 GLOBAL_ID = _gid + L_._group_base.xyz * uint3(%d, %d, %d);\n" % (gx, gy, gz)
                + "    uint3 GROUP_ID = _grp + L_._group_base.xyz;\n    uint3 LOCAL_ID = _lid;\n    uint LOCAL_INDEX = _lix;\n"
                + sh_mem + "\n    {\n%s\n    }\n}\n" % sh.cs}
    vstruct = "struct VOut_ {\n    float4 POSITION_ [[position]];\n%s\n};\n" % "\n".join(
        "    %s %s%s;" % (t, n, " [[flat]]" if q == "flat" else "") for n, t, q in sh.varyings)
    fstruct = "struct FOut_ {\n%s\n};\n" % "\n".join("    %s COLOR%d [[color(%d)]];" % (t, i, i) for i, t in enumerate(sh.outputs))
    head += vstruct + fstruct + sh.functions + "\n" + defs
    vloc = "\n".join("    %s %s = %s;" % (t, n, _zero(t)) for n, t, _q in sh.varyings)
    vcopy = "\n".join("    o_.%s = %s;" % (n, n) for n, _t, _q in sh.varyings)
    vs = ("vertex VOut_ vs_main(%s) {\n" % ",\n    ".join(["uint VERTEX_ID [[vertex_id]]", "uint INSTANCE_ID [[instance_id]]"] + params)
          + "    float4 POSITION = float4(0.0, 0.0, 0.0, 1.0);\n%s\n    {\n%s\n    }\n    VOut_ o_;\n"
            "    o_.POSITION_ = POSITION;\n%s\n    return o_;\n}\n" % (vloc, sh.vs, vcopy))
    floc = "\n".join("    %s %s = i_.%s;" % (t, n, n) for n, t, _q in sh.varyings)
    cloc = "\n".join("    %s COLOR%d = %s;" % (t, i, _zero(t)) for i, t in enumerate(sh.outputs))
    ccopy = "\n".join("    o_.COLOR%d = COLOR%d;" % (i, i) for i in range(len(sh.outputs)))
    fs = ("fragment FOut_ fs_main(%s) {\n" % ",\n    ".join(["VOut_ i_ [[stage_in]]", "bool FRONT_FACING [[front_facing]]"]
                                                            + params)
          + "    float4 FRAG_COORD = i_.POSITION_;\n%s\n%s\n    {\n%s\n    }\n    FOut_ o_;\n%s\n    return o_;\n}\n" % (
              floc, cloc, sh.fs, ccopy))
    return {"vs": head + vs, "fs": head + fs, "msl": head + vs + fs}
