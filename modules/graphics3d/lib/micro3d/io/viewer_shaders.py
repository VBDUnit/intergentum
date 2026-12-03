# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""io.viewer_shaders — шейдеры веб-просмотрщика ДАННЫМИ слоя «GPU ОС» (`АРХ_РЕНДЕР_GPU.md` §6к, ТЗ F1б):
один источник → GLSL ES 3.00 страницы (`tools/gen_viewer_page.py` вписывает тексты и макеты блока постоянных
в `viewer/micro3d_viewer.html`) и те же шейдеры в HLSL / GLSL 4.30 / MSL (гейт сборки на устройстве).

Данные — текстурами (у GLSL ES нет хранилищ), ширина строки — `DATA_W` текселей:
    vtx   RGBA32F, 4 текселя на вершину: (позиция, 0), (нормаль, 0), (uv, 0, 0), касательная (xyz, знак)
    tris  RGBA32UI, тексель на треугольник: (i0, i1, i2, грань) — рисуется без индексов, VERTEX_ID / 3
    edges RGBA32F, 4 текселя на ребро: (p0, cos двугранного), (p1, флаги), n1, n2 — 6 вершин на экземпляр
    lights RGBA32F 4×8: (вид, позиция), (ось, карта тени или −1), (цвет, 0), (cos края, 1/мягкость, площадь, двусторонняя)
    shadow — атлас 2×2 карт глубины (окно карты k: x = (k & 1)·S, y = (k >> 1)·S, S = shq.w… см. `shp`)
    face  RGBA8 — цвет грани по номеру грани модели (уровень разметки)
Режимы главного: 1 плоский, 2 гладкий, 3 качество (PBR, лампы, PCSS); разметка и выбор id — свои шейдеры.
Своё у просмотрщика (превью, решение Дмитрия): PBR, PCSS, FXAA; тонмапы — общие с рендером (`TONE_FUNCS`).
"""
from ..gpu.shader import Shader
from ..render.native import ENV_LEVELS, env_sample
from ..render.native_passes import TONE_FUNCS

#: ширина строки текстур данных (вершины, треугольники, рёбра, таблица граней), текселей — низ WebGL2
DATA_W = 2048
#: ламп в таблице и карт теней в атласе
MAX_LIGHTS = 8
MAX_SHADOWS = 4

_DATA_FUNCS = """
uint2 dxy(uint i) { return uint2(i % DATA_Wu, i / DATA_Wu); }
float3 to_srgb(float3 c) {
    c = saturate(c);
    float3 lo = c * 12.92;
    float3 hi = 1.055 * pow(c, float3(1.0 / 2.4, 1.0 / 2.4, 1.0 / 2.4)) - float3(0.055, 0.055, 0.055);
    return float3(c.x <= 0.0031308 ? lo.x : hi.x, c.y <= 0.0031308 ? lo.y : hi.y, c.z <= 0.0031308 ? lo.z : hi.z);
}
float3 srgb_dec(float3 c) {
    float3 lo = c / 12.92;
    float3 hi = pow((c + float3(0.055, 0.055, 0.055)) / 1.055, float3(2.4, 2.4, 2.4));
    return float3(c.x <= 0.04045 ? lo.x : hi.x, c.y <= 0.04045 ? lo.y : hi.y, c.z <= 0.04045 ? lo.z : hi.z);
}
""".replace("DATA_W", str(DATA_W))

# вершина треугольника по VERTEX_ID: индексы и грань — из tris, данные вершины — из vtx
_PULL = """
uint tri = VERTEX_ID / 3u;
uint corner = VERTEX_ID - tri * 3u;
uint4 tq = FETCH(tris, dxy(tri), 0);
uint vi = tq.x;
if (corner == 1u) { vi = tq.y; }
if (corner == 2u) { vi = tq.z; }
float4 vp = FETCH(vtx, dxy(vi * 4u), 0);
"""
_PULL_ALL = _PULL + """
float4 vn = FETCH(vtx, dxy(vi * 4u + 1u), 0);
float4 vu = FETCH(vtx, dxy(vi * 4u + 2u), 0);
float4 vt = FETCH(vtx, dxy(vi * 4u + 3u), 0);
"""
_DATA_TEX = [("vtx", "float", None), ("tris", "uint", None)]

# ── главный: плоский, гладкий, качество ──────────────────────────────────────
_PIXEL_HASH = """
float vhash(float2 p) { return fract(sin(dot(p, float2(12.9898, 78.233))) * 43758.5453); }
"""
_SHADE_FUNCS = TONE_FUNCS + _DATA_FUNCS + _PIXEL_HASH + """
float2 poisson(int i, float a, int n) {
    float r = sqrt((float(i) + 0.5) / float(max(n, 1)));
    float th = float(i) * 2.39996323 + a;
    return r * float2(cos(th), sin(th));
}
float linz(float z, float n, float f) { return n * f / (f - z * (f - n)); }
"""

# тень карты k в точке w (PCSS): атлас 2×2, выборка FETCH внутри окна карты; результат — vis
_SHADOW = """
float4x4 sm = shm0;
float4 sp = shp0;
float4 sq = shq0;
if (sk == 1) { sm = shm1; sp = shp1; sq = shq1; }
if (sk == 2) { sm = shm2; sp = shp2; sq = shq2; }
if (sk == 3) { sm = shm3; sp = shp3; sq = shq3; }
float4 sc = mul(sm, float4(w + gn * sq.w, 1.0));
float3 p = float3(sc.xy / sc.w * 0.5 + float2(0.5, 0.5), sc.z / sc.w);
if (p.x > 0.0 && p.x < 1.0 && p.y > 0.0 && p.y < 1.0 && p.z < 1.0) {
    bool persp = sp.x > 0.5;
    float texel = sp.w;
    float bias = sq.z;
    float msz = 1.0 / texel;
    float2 org = float2(float(sk & 1), float(sk >> 1)) * msz;
    float ang = vhash(FRAG_COORD.xy) * 6.2831853;
    float dr = p.z;
    if (persp) { dr = linz(p.z, sq.x, sq.y); }
    float sr = sp.y * 0.35;
    if (persp) { sr = sp.y / (2.0 * dr * sp.z); }
    sr = max(sr, texel * 3.0);
    float bsum = 0.0;
    float bn = 0.0;
    for (int i = 0; i < 20; i++) {
        float2 q = clamp((p.xy + poisson(i, ang, npcss) * sr) * msz, float2(0.0, 0.0), float2(msz - 1.0, msz - 1.0));
        float d = FETCH(shadow, uint2(org + q), 0).x;
        if (d < p.z - bias) { bsum += persp ? linz(d, sq.x, sq.y) : d; bn += 1.0; }
    }
    if (bn > 0.5) {
        float db = bsum / bn;
        float pen = (dr - db) * sp.y;
        if (persp) { pen = (dr - db) / max(db, 1e-5) * sp.y / (2.0 * dr * sp.z); }
        pen = clamp(pen, texel, 0.08);
        float lt = 0.0;
        for (int i = 0; i < 64; i++) {
            if (i >= npcss) { break; }
            float2 q = clamp((p.xy + poisson(i, ang + 1.7, npcss) * pen) * msz, float2(0.0, 0.0), float2(msz - 1.0, msz - 1.0));
            float d = FETCH(shadow, uint2(org + q), 0).x;
            if (d >= p.z - bias) { lt += 1.0; }
        }
        vis = lt / float(npcss);
    }
}
"""

# отражение окружения просмотрщика: та же выборка цепочки, что у рендерера на видеокарте; атлас — строки текстуры
# ламп с `MAX_LIGHTS` (у страницы восемь текстур — все заняты)
_ENV_FETCH = (lambda x, y: "FETCH(lights, uint2(uint(%s), uint(%s + %d)), 0).xyz" % (x, y, MAX_LIGHTS))
_ENV = env_sample("N * (2.0 * NV) - V", "rough", "envg", "envv.y", _ENV_FETCH, "envm")
# рассеянная часть — уровень r = 1.0 по нормали (АРХ_ОКРУЖЕНИЕ §9, как у рендерера); свой блок — свои имена
_ENV_D = env_sample("N", "1.0", "envg", "envv.y", _ENV_FETCH, "envm")

# выборки текстур и производные — в начале пиксельной стадии, до ветвлений и отброса: градиенты вне управляющих
# конструкций во всех диалектах (fxc иначе отказывает); тексты шейдеров — только ASCII (WebGL)
SHADE = Shader(
    "raster", name="viewer_shade",
    constants=[("mmod", "float4x4"), ("mnrm", "float4x4"), ("mvp", "float4x4"),
               ("cam", "float4"),          # xyz — глаз, w — 1 орто
               ("vdir", "float4"),         # xyz — направление взгляда
               ("mode", "uint4"),          # режим 1…3, тонмап, альфа (0 непрозр., 1 MASK, 2 BLEND), флаги текстур
               ("lit", "uint4"),           # число ламп, сэмплов PCSS, тени вкл
               ("disp", "float4"),         # экспозиция, порог MASK, масштаб карты нормалей, металл
               ("base", "float4"), ("emis", "float4"),   # emis.w — шероховатость
               ("amb", "float4"),
               # отражение окружения (ТЗ_ОКРУЖЕНИЕ E5): (вкл, сила, 0, 0); уровни цепочки — (ширина, высота,
               # строка атласа, шероховатость), атлас — строки текстуры ламп ниже `MAX_LIGHTS`
               ("envv", "float4")] + [("envg%d" % k, "float4") for k in range(ENV_LEVELS)] +
              [("envm%d" % k, "float4") for k in range(3)] + [   # R⁻¹ осей сцены (АРХ_ОСИ): мир → канон неба
               ("shm0", "float4x4"), ("shm1", "float4x4"), ("shm2", "float4x4"), ("shm3", "float4x4"),
               ("shp0", "float4"), ("shp1", "float4"), ("shp2", "float4"), ("shp3", "float4"),
               ("shq0", "float4"), ("shq1", "float4"), ("shq2", "float4"), ("shq3", "float4")],
    textures=_DATA_TEX + [("tbase", "float", "smp"), ("tmr", "float", "smp"), ("tnrm", "float", "smp"),
                          ("temis", "float", "smp"), ("shadow", "float", None), ("lights", "float", None)],
    samplers=["smp"],
    varyings=[("w", "float3", "smooth"), ("n", "float3", "smooth"), ("uv", "float2", "smooth"), ("tg", "float4", "smooth")],
    outputs=["float4"], functions=_SHADE_FUNCS,
    vs=_PULL_ALL + """
float4 wp = mul(mmod, float4(vp.xyz, 1.0));
w = wp.xyz;
n = mul(mnrm, float4(vn.xyz, 0.0)).xyz;
uv = vu.xy;
tg = float4(mul(mnrm, float4(vt.xyz, 0.0)).xyz, vt.w);
POSITION = mul(mvp, wp);
""", fs="""
uint md = mode.x;
uint fl = mode.w;
float4 xb = SAMPLE(tbase, smp, uv);
float4 xmr = SAMPLE(tmr, smp, uv);
float4 xn = SAMPLE(tnrm, smp, uv);
float4 xe = SAMPLE(temis, smp, uv);
float3 gn = normalize(cross(DDX(w), DDY(w)));
float4 bc = base;
if ((fl & 1u) != 0u) { bc = bc * xb; }
if (mode.z == 1u && bc.w < disp.y) { DISCARD(); }
float3 V = normalize(cam.xyz - w);
if (cam.w > 0.5) { V = -vdir.xyz; }
if (dot(gn, V) < 0.0) { gn = -gn; }
float3 N = normalize(n);
if (md == 1u || length(n) < 1e-6) { N = gn; }
if (!FRONT_FACING) { N = -N; gn = -gn; }
if (md == 3u && (fl & 4u) != 0u && (fl & 16u) != 0u) {
    float3 T = normalize(tg.xyz - N * dot(N, tg.xyz));
    float3 B = cross(N, T) * tg.w;
    float3 tn = xn.xyz * 2.0 - float3(1.0, 1.0, 1.0);
    tn = float3(tn.xy * disp.z, tn.z);
    N = normalize(T * tn.x + B * tn.y + N * tn.z);
}
if (dot(N, V) < 0.0) { N = gn; }
float3 radiance;
if (md != 3u) {
    float3 L = normalize(V + envm0.xyz * 0.25 + envm1.xyz * 0.5);   // R*(0.25, 0.5, 0): slightly above, scene axes
    float d = max(dot(N, L), 0.0);
    radiance = bc.xyz * (0.28 + 0.72 * d);
} else {
    float rough = clamp(emis.w, 0.03, 1.0);
    float metal = disp.w;
    if ((fl & 2u) != 0u) {
        float4 mr = xmr;
        rough = clamp(rough * mr.y, 0.03, 1.0);
        metal = metal * mr.z;
    }
    float3 albedo = bc.xyz;
    float3 F0 = mix(float3(0.04, 0.04, 0.04), albedo, metal);
    float a2 = rough * rough * rough * rough;
    float NV = max(dot(N, V), 1e-4);
    float3 col = float3(0.0, 0.0, 0.0);
    int nl = int(lit.x);
    int npcss = max(int(lit.y), 1);
    for (int li = 0; li < 8; li++) {
        if (li >= nl) { break; }
        float4 l0 = FETCH(lights, uint2(0u, uint(li)), 0);
        float4 l1 = FETCH(lights, uint2(1u, uint(li)), 0);
        float4 l2 = FETCH(lights, uint2(2u, uint(li)), 0);
        float4 l3 = FETCH(lights, uint2(3u, uint(li)), 0);
        int ty = int(l0.x + 0.5);
        float3 L = normalize(l0.yzw);
        float3 E = l2.xyz;
        if (ty != 0) {
            float3 dd = l0.yzw - w;
            float d2 = max(dot(dd, dd), 1e-8);
            L = dd / sqrt(d2);
            E = E / d2;
            if (ty == 2) {
                float cd = -dot(L, l1.xyz);
                if (cd <= l3.x) { continue; }
                float tt = (cd - l3.x) * l3.y;
                if (l3.y > 0.0 && tt < 1.0) { E = E * (tt * tt); }
            }
            if (ty == 3) {
                float ce = dot(-L, l1.xyz);
                if (l3.w > 0.5) { ce = abs(ce); }
                E = E * (max(ce, 0.0) * l3.z);
            }
        }
        float NL = dot(N, L);
        if (NL <= 0.0) { continue; }
        float vis = 1.0;
        int sk = int(floor(l1.w + 0.5));
        if (lit.z != 0u && sk >= 0) {
""" + _SHADOW + """
        }
        if (vis <= 0.0) { continue; }
        float3 H = normalize(V + L);
        float NH = max(dot(N, H), 0.0);
        float VH = max(dot(V, H), 0.0);
        float dn = NH * NH * (a2 - 1.0) + 1.0;
        float D = a2 / (3.14159265 * dn * dn);
        float k = (rough + 1.0) * (rough + 1.0) / 8.0;
        float G = (NV / (NV * (1.0 - k) + k)) * (NL / (NL * (1.0 - k) + k));
        float3 F = F0 + (float3(1.0, 1.0, 1.0) - F0) * pow(1.0 - VH, 5.0);
        float3 spec = D * G * F / max(4.0 * NV * NL, 1e-4);
        float3 diff = (float3(1.0, 1.0, 1.0) - F) * (1.0 - metal) * albedo / 3.14159265;
        col += (diff + spec) * E * (NL * vis);
    }
    float3 Fa = F0 + (max(float3(1.0 - rough, 1.0 - rough, 1.0 - rough), F0) - F0) * pow(1.0 - NV, 5.0);
    float3 aspec = amb.xyz;
    float3 adiff = amb.xyz;
    if (envv.x > 0.5) {
        {
""" + _ENV_D + """
        adiff = envs;
        }
""" + _ENV + """
        aspec = envs;
    }
    col += adiff * ((float3(1.0, 1.0, 1.0) - Fa) * (1.0 - metal) * albedo) + aspec * (Fa * (1.0 - rough * 0.5));
    float3 em = emis.xyz;
    if ((fl & 8u) != 0u) { em = em * srgb_dec(xe.xyz); }
    col += em;
    radiance = col;
}
if (mode.y == 4u) {
    float L = dot(radiance, float3(0.2126, 0.7152, 0.0722)) * disp.x;
    if (mode.z == 2u && bc.w < 0.01) { DISCARD(); }
    float code = floor(clamp((log2(max(L, 5.421011e-20)) + 64.0) / 128.0, 0.0, 1.0) * 65535.0 + 0.5);
    float hi = floor(code / 256.0);
    COLOR0 = float4(hi / 255.0, (code - hi * 256.0) / 255.0, 0.0, L > 0.0 ? (mode.z == 2u ? bc.w : 1.0) : 0.0);
} else {
    float3 rgb = md == 3u ? display_rgb(radiance, disp.x, mode.y) : radiance * disp.x;
    COLOR0 = float4(to_srgb(rgb), mode.z == 2u ? bc.w : 1.0);
}
""")

# ── разметка: цвет грани (или узла) по таблице, тень по экранной нормали ────────
MARKUP = Shader(
    "raster", name="viewer_markup",
    constants=[("mmod", "float4x4"), ("mvp", "float4x4"), ("cam", "float4"), ("vdir", "float4"),
               ("mk", "uint4"),            # номер первой грани узла в модели, 1 — цвет узла
               ("ncol", "float4")],
    textures=_DATA_TEX + [("face", "float", None)],
    varyings=[("w", "float3", "smooth"), ("slot", "uint", "flat")],
    outputs=["float4"], functions=_DATA_FUNCS,
    vs=_PULL + """
float4 wp = mul(mmod, float4(vp.xyz, 1.0));
w = wp.xyz;
slot = tq.w;
POSITION = mul(mvp, wp);
""", fs="""
float3 c = ncol.xyz;
if (mk.y == 0u) { c = FETCH(face, dxy(slot + mk.x), 0).xyz; }
float3 dn = normalize(cross(DDX(w), DDY(w)));
float3 V = normalize(cam.xyz - w);
if (cam.w > 0.5) { V = -vdir.xyz; }
COLOR0 = float4(c * (0.82 + 0.18 * abs(dot(dn, V))), 1.0);
""")

# ── выбор грани: номер грани модели + 1 (0 — фон) ───────────────────────────
PICK = Shader(
    "raster", name="viewer_pick",
    constants=[("mmod", "float4x4"), ("mvp", "float4x4"), ("mk", "uint4")],
    textures=_DATA_TEX, varyings=[("slot", "uint", "flat")], outputs=["uint4"], functions=_DATA_FUNCS,
    vs=_PULL + """
slot = tq.w;
POSITION = mul(mvp, mul(mmod, float4(vp.xyz, 1.0)));
""", fs="""
COLOR0 = uint4(slot + mk.x + 1u, 0u, 0u, 1u);
""")

# ── глубина карты тени ─────────────────────────────────────────────────────
DEPTH = Shader(
    "raster", name="viewer_depth", constants=[("mvp", "float4x4")], textures=_DATA_TEX, outputs=["float4"],
    functions=_DATA_FUNCS, vs=_PULL + """
POSITION = mul(mvp, float4(vp.xyz, 1.0));
""", fs="""
COLOR0 = float4(1.0, 1.0, 1.0, 1.0);
""")

# ── рёбра, линии и точки: квад на экземпляр, ширина в пикселях ──────────────
# флаги ребра: 1 граница, 2 ребро грани, 4 диагональ; 32 — всегда (отрезки и точки сцены)
EDGE = Shader(
    "raster", name="viewer_edge",
    constants=[("mmod", "float4x4"), ("mnrm", "float4x4"), ("mview", "float4x4"), ("mproj", "float4x4"),
               ("cam", "float4"), ("vdir", "float4"),
               ("vpw", "float4"),          # ширина и высота буфера, ширина линии (пикс.), сдвиг к глазу
               ("show", "uint4"),          # маска показа: 1, 2, 4 — флаги, 8 — только жёсткие, 16 — силуэт
               ("ethr", "float4"),         # cos порога жёсткости
               ("col", "float4")],
    textures=[("edges", "float", None)], outputs=["float4"], functions=_DATA_FUNCS,
    vs="""
uint e = INSTANCE_ID;
uint c = VERTEX_ID;
float cx = (c == 1u || c == 4u || c == 5u) ? 1.0 : 0.0;
float cy = (c == 2u || c == 3u || c == 5u) ? 1.0 : -1.0;
float4 e0 = FETCH(edges, dxy(e * 4u), 0);
float4 e1 = FETCH(edges, dxy(e * 4u + 1u), 0);
float4 en1 = FETCH(edges, dxy(e * 4u + 2u), 0);
float4 en2 = FETCH(edges, dxy(e * 4u + 3u), 0);
uint f = uint(e1.w + 0.5);
uint sh = show.x;
bool hard = e0.w < ethr.x;
bool vis = (f & 32u) != 0u || ((f & 1u) != 0u && (sh & 1u) != 0u)
           || ((f & 2u) != 0u && (sh & 2u) != 0u && ((sh & 8u) == 0u || hard)) || ((f & 4u) != 0u && (sh & 4u) != 0u);
if (!vis && (sh & 16u) != 0u) {
    float3 wm = mul(mmod, float4((e0.xyz + e1.xyz) * 0.5, 1.0)).xyz;
    float3 v = cam.xyz - wm;
    if (cam.w > 0.5) { v = -vdir.xyz; }
    vis = dot(mul(mnrm, float4(en1.xyz, 0.0)).xyz, v) * dot(mul(mnrm, float4(en2.xyz, 0.0)).xyz, v) < 0.0;
}
POSITION = float4(2.0, 2.0, 2.0, 1.0);
if (vis) {
    float4 v0 = mul(mview, mul(mmod, float4(e0.xyz, 1.0)));
    float4 v1 = mul(mview, mul(mmod, float4(e1.xyz, 1.0)));
    if (cam.w > 0.5) { v0.z += vpw.w; v1.z += vpw.w; }
    else { v0 = float4(v0.xyz * (1.0 - vpw.w), v0.w); v1 = float4(v1.xyz * (1.0 - vpw.w), v1.w); }
    float4 c0 = mul(mproj, v0);
    float4 c1 = mul(mproj, v1);
    if (c0.w >= 1e-5 && c1.w >= 1e-5) {
        float2 hv = vpw.xy * 0.5;
        float2 s0 = c0.xy / c0.w * hv;
        float2 s1 = c1.xy / c1.w * hv;
        float2 d = s1 - s0;
        float l = length(d);
        d = l > 1e-6 ? d / l : float2(1.0, 0.0);
        float2 np = float2(-d.y, d.x);
        float4 q = cx < 0.5 ? c0 : c1;
        float2 off = (np * cy + d * (cx < 0.5 ? -1.0 : 1.0)) * (vpw.z * 0.5) / hv * q.w;
        POSITION = float4(q.xy + off, q.z, q.w);
    }
}
""", fs="""
COLOR0 = col;
""")

# ── глубина поверхностей для SSAO ──────────────────────────────────────────
# В R32UI ноль означает фон. 24 бита логарифма расстояния дают относительную
# точность по всему диапазону камеры, включая близкое приближение.
_AO_DEPTH_MAX = "16777214.0"

AO_DEPTH = Shader(
    "raster", name="viewer_ao_depth",
    constants=[("mview", "float4x4"), ("mvp", "float4x4"),
               ("zrange", "float4"), ("cutout", "float4")],
    textures=_DATA_TEX + [("tbase", "float", "smp")], samplers=["smp"],
    varyings=[("view_z", "float", "smooth"), ("uv", "float2", "smooth")],
    outputs=["uint4"], functions=_DATA_FUNCS, vs=_PULL + """
float4 pos = float4(vp.xyz, 1.0);
view_z = -mul(mview, pos).z;
uv = FETCH(vtx, dxy(vi * 4u + 2u), 0).xy;
POSITION = mul(mvp, pos);
""", fs="""
float alpha = SAMPLE(tbase, smp, uv).w;
if (cutout.x > 0.5 && cutout.y * (cutout.z > 0.5 ? alpha : 1.0) < cutout.w) { DISCARD(); }
float value = clamp((log2(max(view_z, zrange.z)) - zrange.x) * zrange.y, 0.0, 1.0);
COLOR0 = uint4(1u + uint(value * """ + _AO_DEPTH_MAX + """), 0u, 0u, 1u);
""")

# ── вывод на холст: FXAA и SSAO по глубине ───────────────────────────────────
BLIT = Shader(
    "raster", name="viewer_blit",
    constants=[("tx", "float4"),           # 1/ширина, 1/высота
               ("fx", "uint4"),            # FXAA, выборки AO (0 — выкл)
               ("ao", "float4"),           # радиус в мире, орто, масштаб проекции в UV
               ("iproj", "float4x4"), ("zrange", "float4")],
    textures=[("src", "float", "smp"), ("depth", "uint", None)],
    samplers=["smp"], varyings=[("vuv", "float2", "smooth")],
    outputs=["float4"], functions=_PIXEL_HASH + """
float flum(float3 c) { return dot(c, float3(0.299, 0.587, 0.114)); }
float depth_at(float2 uv) {
    if (uv.x <= 0.0 || uv.x >= 1.0 || uv.y <= 0.0 || uv.y >= 1.0) { return 0.0; }
    uint code = FETCH(depth, uint2(floor(uv / tx.xy)), 0).x;
    if (code == 0u) { return 0.0; }
    return exp2(zrange.x + float(code - 1u) * (zrange.y / """ + _AO_DEPTH_MAX + """));
}
float3 view_pos(float2 uv, float z) {
    float4 p = mul(iproj, float4(uv * 2.0 - float2(1.0, 1.0), 0.0, 1.0));
    return float3(p.xy * (ao.y > 0.5 ? 1.0 / p.w : z / -p.z), -z);
}
// Use the neighbor on the center pixel's side of a depth discontinuity.
float3 tangent(float2 uv, float z, float2 step, float3 p) {
    float za = depth_at(uv - step);
    float zb = depth_at(uv + step);
    if (za > 0.0 && (zb <= 0.0 || abs(za - z) < abs(zb - z))) { return p - view_pos(uv - step, za); }
    if (zb > 0.0) { return view_pos(uv + step, zb) - p; }
    return float3(0.0, 0.0, 0.0);
}
float occlusion(float2 uv, int samples) {
    float z = depth_at(uv);
    if (z <= 0.0) { return 1.0; }
    float3 p = view_pos(uv, z);
    float3 n = cross(tangent(uv, z, float2(tx.x, 0.0), p) / ao.x,
                     tangent(uv, z, float2(0.0, tx.y), p) / ao.x);
    float normal_length = length(n);
    if (normal_length <= 1e-14) { return 1.0; }
    n = n / normal_length;
    float depth_scale = ao.y > 0.5 ? 1.0 : max(-p.z, 1e-9);
    float2 r = min(ao.x * ao.zw / depth_scale, 48.0 * tx.xy);
    // Jitter the disk per pixel, with no time input to flicker between draws.
    float2 pixel = floor(uv / tx.xy);
    float angle = vhash(pixel) * 6.283185307179586;
    float radial = vhash(pixel.yx + float2(17.0, 59.0));
    float sum = 0.0;
    for (int i = 0; i < 32; i++) {
        if (i >= samples) { break; }
        float a = angle + float(i) * 2.39996323;
        float2 q = uv + r * sqrt((float(i) + radial) / float(samples)) * float2(cos(a), sin(a));
        if (q.x <= 0.0 || q.x >= 1.0 || q.y <= 0.0 || q.y >= 1.0) { continue; }
        q = (floor(q / tx.xy) + 0.5) * tx.xy;
        float dz = depth_at(q);
        if (dz <= 0.0) { continue; }
        float3 d = (view_pos(q, dz) - p) / ao.x;
        float len = length(d);
        if (len <= 1e-4 || len >= 1.0) { continue; }
        sum += max(0.0, dot(n, d) / len - 0.12) * (1.0 - len);
    }
    return 1.0 - min(0.5, 2.5 * sum / float(samples));
}
""",
    vs="""
uint2 c = uint2((VERTEX_ID << 1u) & 2u, VERTEX_ID & 2u);
vuv = float2(c);
POSITION = float4(vuv * 2.0 - float2(1.0, 1.0), 0.0, 1.0);
""", fs="""
float4 c = SAMPLE_LOD(src, smp, vuv, 0.0);
COLOR0 = c;
if (fx.x != 0u) {
    float2 t = tx.xy;
    float3 nw = SAMPLE_LOD(src, smp, vuv + t * float2(-1.0, -1.0), 0.0).xyz;
    float3 ne = SAMPLE_LOD(src, smp, vuv + t * float2(1.0, -1.0), 0.0).xyz;
    float3 sw = SAMPLE_LOD(src, smp, vuv + t * float2(-1.0, 1.0), 0.0).xyz;
    float3 se = SAMPLE_LOD(src, smp, vuv + t * float2(1.0, 1.0), 0.0).xyz;
    float lnw = flum(nw);
    float lne = flum(ne);
    float lsw = flum(sw);
    float lse = flum(se);
    float lm = flum(c.xyz);
    float mn = min(lm, min(min(lnw, lne), min(lsw, lse)));
    float mx = max(lm, max(max(lnw, lne), max(lsw, lse)));
    if (mx - mn >= max(0.0312, mx * 0.125)) {
        float2 dir = float2(-((lnw + lne) - (lsw + lse)), (lnw + lsw) - (lne + lse));
        float rd = max((lnw + lne + lsw + lse) * 0.25 * 0.125, 1.0 / 128.0);
        float rcp = 1.0 / (min(abs(dir.x), abs(dir.y)) + rd);
        dir = clamp(dir * rcp, float2(-8.0, -8.0), float2(8.0, 8.0)) * t;
        float4 a = 0.5 * (SAMPLE_LOD(src, smp, vuv + dir * (1.0 / 3.0 - 0.5), 0.0) + SAMPLE_LOD(src, smp, vuv + dir * (2.0 / 3.0 - 0.5), 0.0));
        float4 b = a * 0.5 + 0.25 * (SAMPLE_LOD(src, smp, vuv - dir * 0.5, 0.0) + SAMPLE_LOD(src, smp, vuv + dir * 0.5, 0.0));
        float lb = flum(b.xyz);
        COLOR0 = (lb < mn || lb > mx) ? a : b;
    }
}
if (fx.y != 0u) {
    COLOR0 = float4(COLOR0.xyz * occlusion(vuv, int(fx.y)), COLOR0.w);
}
""")

#: все шейдеры страницы: имя в странице → описание
SHADERS = {"shade": SHADE, "markup": MARKUP, "pick": PICK, "depth": DEPTH, "edge": EDGE,
           "ao_depth": AO_DEPTH, "blit": BLIT}
