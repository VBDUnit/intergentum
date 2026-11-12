# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.native_passes — общие функции шейдеров и полноэкранные проходы рендерера `FastNativeAccelerated`
(`АРХ_РЕНДЕР_GPU.md` §6а–§6е): сведение сэмплов в пиксель, промахи (фон и видимое окружение), сведение OIT,
стекла и Matte/Shadow, оверлеи (§6ж). Только описания шейдеров — вызовы устройства в `render.native`."""
import struct as _struct
from ..gpu.shader import Shader
from .display import FILMIC_CONTRAST, _FILMIC_C
from . import native_fields as _NF

# тонмапы и вывод на экран (`render.display`) — общие с просмотрщиком (`io.viewer_shaders`, DRY):
# tm — 0 нейтральный, 1 плёночный, 2 Рейнхард, прочее — без тонмапа
TONE_FUNCS = """
float lum709(float3 c) { return 0.2126 * c.x + 0.7152 * c.y + 0.0722 * c.z; }
float3 tm_neutral(float3 c) {
    float x = min(c.x, min(c.y, c.z));
    float off = 0.04;
    if (x < 0.08) { off = x - 6.25 * x * x; }
    c = c - float3(off, off, off);
    float peak = max(c.x, max(c.y, c.z));
    float st = 0.76;
    if (peak < st) { return c; }
    if (peak > 3.0e38) { return float3(1.0, 1.0, 1.0); }
    float d = 1.0 - st;
    float np = 1.0 - d * d / (peak + d - st);
    c = c * (np / peak);
    float gm = 1.0 - 1.0 / (0.15 * (peak - np) + 1.0);
    return c + (float3(np, np, np) - c) * gm;
}
float tm_film1(float x) {
    if (x <= 0.0) { return 0.0; }
    if (x > 3.0e38) { return 1.0; }
    float xp = pow(x, FILM_K);
    return xp / (xp + FILM_C);
}
float3 tm_reinhard(float3 c) {
    float l = lum709(c);
    if (l <= 0.0) { return c; }
    if (l > 3.0e38) { return float3(1.0, 1.0, 1.0); }
    return c * (1.0 / (1.0 + l));
}
float3 display_rgb(float3 c, float ex, uint tm) {
    c = c * ex;
    if (c.x != c.x) { c.x = 0.0; }
    if (c.y != c.y) { c.y = 0.0; }
    if (c.z != c.z) { c.z = 0.0; }
    if (tm == 0u) { c = tm_neutral(c); }
    else if (tm == 1u) { c = float3(tm_film1(c.x), tm_film1(c.y), tm_film1(c.z)); }
    else if (tm == 2u) { c = tm_reinhard(c); }
    return max(c, float3(0.0, 0.0, 0.0));
}
""".replace("FILM_K", repr(float(FILMIC_CONTRAST))).replace("FILM_C", repr(float(_FILMIC_C)))

_FUNCS = """
uint hash32(uint a, uint b) {
    uint x = a * 2654435761u;
    x = x ^ (x >> 15u);
    x = (x + b) * 2654435761u;
    x = x ^ (x >> 13u);
    x = x * 2654435761u;
    return x ^ (x >> 16u);
}
// GGX: Smith Λ, distribution D, visible-normal sampling density (`lobes._smith_lambda`, `_pdf_vndf`)
float ggx_lam(float mu, float a2) {
    mu = abs(mu);
    if (mu >= 1.0) { return 0.0; }
    return 0.5 * (-1.0 + sqrt(1.0 + a2 * (1.0 - mu * mu) / (mu * mu)));
}
float ggx_d(float hz, float a2) {
    float den = hz * hz * (a2 - 1.0) + 1.0;
    return a2 / (3.14159265358979 * den * den);
}
float pdf_vndf(float3 wo, float3 wi, float a2) {
    float3 hh = wo + wi;
    float hl = length(hh);
    if (hl == 0.0) { return 0.0; }
    return ggx_d(hh.z / hl, a2) / (1.0 + ggx_lam(wo.z, a2)) / (4.0 * wo.z);
}
// dielectric Fresnel (`lobes.fresnel_dielectric`)
float fres_diel(float ci, float eta) {
    ci = min(abs(ci), 1.0);
    float s2 = (1.0 - ci * ci) / (eta * eta);
    if (s2 >= 1.0) { return 1.0; }
    float ct = sqrt(1.0 - s2);
    float rs = (ci - eta * ct) / (ci + eta * ct);
    float rp = (eta * ci - ct) / (eta * ci + ct);
    return 0.5 * (rs * rs + rp * rp);
}
// microfacet normal from GGX visible normals (`lobes._vndf_sample`); w = 0 — none
float4 vndf(float3 wo, float ag, float u1, float u2) {
    float3 vv = normalize(float3(ag * wo.x, ag * wo.y, wo.z));
    float lsq = vv.x * vv.x + vv.y * vv.y;
    float3 t1 = float3(1.0, 0.0, 0.0);
    if (lsq > 0.0) { float il = 1.0 / sqrt(lsq); t1 = float3(-vv.y * il, vv.x * il, 0.0); }
    float3 t2 = cross(vv, t1);
    float r = sqrt(u1);
    float ph = 6.283185307179586 * u2;
    float p1 = r * cos(ph);
    float p2 = r * sin(ph);
    float sh = 0.5 * (1.0 + vv.z);
    p2 = (1.0 - sh) * sqrt(max(0.0, 1.0 - p1 * p1)) + sh * p2;
    float p3 = sqrt(max(0.0, 1.0 - p1 * p1 - p2 * p2));
    float3 nh = t1 * p1 + t2 * p2 + vv * p3;
    float3 e = float3(ag * nh.x, ag * nh.y, max(nh.z, 0.0));
    float el = length(e);
    if (el == 0.0) { return float4(0.0, 0.0, 1.0, 0.0); }
    return float4(e / el, 1.0);
}
// layer coupling with the bottom color field (`Layer.__init__`): K = min(1/(1 − Ē·c), 1/(c·max WT)), ∞ → 0
float3 layer_k(float3 c, float3 et, float3 wm) {
    float3 k = float3(0.0, 0.0, 0.0);
    for (int i = 0; i < 3; i++) {
        float ci = c.x; float ei = et.x; float wi = wm.x;
        if (i == 1) { ci = c.y; ei = et.y; wi = wm.y; }
        if (i == 2) { ci = c.z; ei = et.z; wi = wm.z; }
        float kk = 3.0e38;
        if (ei * ci < 1.0) { kk = 1.0 / (1.0 - ei * ci); }
        float xm = wi * ci;
        if (xm > 0.0) { kk = min(kk, 1.0 / xm); }
        if (kk >= 3.0e38) { kk = 0.0; }
        if (i == 0) { k.x = kk; } else if (i == 1) { k.y = kk; } else { k.z = kk; }
    }
    return k;
}
// GGX multiple-scattering fraction from the F0 field (`lobes._k_ms`)
float3 kms_of(float3 f0, float e1) {
    float3 fa = (f0 * 20.0 + float3(1.0, 1.0, 1.0)) * (1.0 / 21.0);
    return fa * fa * e1 / (float3(1.0, 1.0, 1.0) - fa * (1.0 - e1));
}
// barycentrics (b1, b2, valid) of the screen ray (sx, sy) hitting the triangle plane (`hit._plane_bary`)
float3 plane_bary(float4 i0, float4 i1, float4 i2, float4 i3, float2 sz, float sx, float sy, float3 a,
                  float3 e1, float3 e2, float3 n) {
    float nx = 2.0 * sx / sz.x - 1.0;
    float ny = 1.0 - 2.0 * sy / sz.y;
    float4 pa = float4(nx, ny, -1.0, 1.0);
    float4 pb = float4(nx, ny, 1.0, 1.0);
    float aw = dot(i3, pa);
    float bw = dot(i3, pb);
    if (aw == 0.0) { aw = 1e-12; }
    if (bw == 0.0) { bw = 1e-12; }
    float3 o = float3(dot(i0, pa), dot(i1, pa), dot(i2, pa)) / aw;
    float3 d = float3(dot(i0, pb), dot(i1, pb), dot(i2, pb)) / bw - o;
    float den = dot(n, d);
    if (den == 0.0) { return float3(0.0, 0.0, 0.0); }
    float t = dot(n, a - o) / den;
    float3 q = o + d * t - a;
    float d00 = dot(e1, e1);
    float d01 = dot(e1, e2);
    float d11 = dot(e2, e2);
    float d20 = dot(q, e1);
    float d21 = dot(q, e2);
    float det = d00 * d11 - d01 * d01;
    if (det == 0.0) { return float3(0.0, 0.0, 0.0); }
    return float3((d11 * d20 - d01 * d21) / det, (d00 * d21 - d01 * d20) / det, 1.0);
}
// screen ray direction (sx, sy), unit (`Miss._d` over `ScreenFrame.ray`)
float3 ray_dir(float4 i0, float4 i1, float4 i2, float4 i3, float2 sz, float sx, float sy) {
    float nx = 2.0 * sx / sz.x - 1.0;
    float ny = 1.0 - 2.0 * sy / sz.y;
    float4 pa = float4(nx, ny, -1.0, 1.0);
    float4 pb = float4(nx, ny, 1.0, 1.0);
    float aw = dot(i3, pa);
    float bw = dot(i3, pb);
    if (aw == 0.0) { aw = 1e-12; }
    if (bw == 0.0) { bw = 1e-12; }
    float3 d = float3(dot(i0, pb), dot(i1, pb), dot(i2, pb)) / bw - float3(dot(i0, pa), dot(i1, pa), dot(i2, pa)) / aw;
    float l = length(d);
    if (l == 0.0) { l = 1.0; }
    return d / l;
}
""" + TONE_FUNCS + _NF.FUNCS


# сведение стекла (АРХ §6е): e = p·e_слоя + T·exp(−σa·толщина)·e_за (в точке экрана, куда вышел преломлённый луч);
# толщина — до изнанки стекла в том же сэмпле; om — как у OIT (0 rgb, 1 — w доля, 2 — xy доли)
GLASSC = Shader("raster", name="native_glassc",
                constants=[("pv0", "float4"), ("pv1", "float4"), ("pv2", "float4"), ("pv3", "float4"),
                           ("fsz", "float4"), ("om", "uint4"), ("org", "float4")],
                textures=[("base", "float", None), ("layer", "float", None), ("i0", "float", None),
                          ("i1", "float", None), ("i2", "float", None), ("i3", "float", None), ("back", "float", None)],
                outputs=["float4"], functions="float lum709(float3 c) { return 0.2126 * c.x + 0.7152 * c.y + 0.0722 * c.z; }",
                vs="""
uint2 c = uint2((VERTEX_ID << 1u) & 2u, VERTEX_ID & 2u);
POSITION = float4(float(c.x) * 2.0 - 1.0, float(c.y) * 2.0 - 1.0, 0.0, 1.0);
""", fs="""
uint2 pc = uint2(FRAG_COORD.xy);
float4 b = FETCH(base, pc, 0);
COLOR0 = b;
float4 g3 = FETCH(i3, pc, 0);
if (g3.w > 0.5) {
    float4 g0 = FETCH(i0, pc, 0);
    float3 r = FETCH(i1, pc, 0).xyz;
    float3 T = FETCH(i2, pc, 0).xyz;
    float4 bk = FETCH(back, pc, 0);
    float th = 0.0;
    if (bk.w > 0.5) { th = length(bk.xyz - g0.xyz); }
    float4 ex = float4(g0.xyz + r * th, 1.0);
    float cw = dot(pv3, ex);
    uint2 qc = pc;
    if (cw > 0.0) {
        float sx = (dot(pv0, ex) / cw * 0.5 + 0.5) * fsz.x - org.x;     // global → region
        float sy = (1.0 - (dot(pv1, ex) / cw * 0.5 + 0.5)) * fsz.y - org.y;
        qc = uint2(uint(clamp(sx, 0.0, org.z - 1.0)), uint(clamp(sy, 0.0, org.w - 1.0)));
    }
    float4 bb = FETCH(base, qc, 0);
    float3 tr = T * float3(exp(-g3.x * th), exp(-g3.y * th), exp(-g3.z * th));
    float q = lum709(tr);
    float4 L = FETCH(layer, pc, 0);
    float p = g0.w;
    if (om.x == 2u) {
        COLOR0 = float4(p * L.x + q * bb.x, p * L.y + q * bb.y, b.z, b.w);
    } else if (om.x == 3u) {                    // backdrop: glass is a hit (zero), behind it — the transmitted part
        COLOR0 = float4(tr * bb.xyz, q * bb.w);
    } else {
        COLOR0 = float4(p * L.xyz + tr * bb.xyz, b.w);
        if (om.x == 1u) { COLOR0.w = p * L.w + q * bb.w; }
    }
}
""")


# сведение сэмплов в пиксель — фильтрами элементов (`MeanFilter`, `MinFilter`, `NearestFilter`):
# сетка сэмплов та же, что у CPU (s×s на пиксель, центры (i + 0.5) / s), порядок «ближайшего» — из
# `TileSamples.order`; у nearest попадание — w > 0.5
# промахи (АРХ §22.6, F4): фон-поле и видимое окружение — программами полей над точкой-промахом (направление
# луча сэмпла и его след, экран); сэмпл с попаданием (покрытие прохода цвета) остаётся как есть.
# Режим 0 — цвет (фон как есть, иначе окружение отображением, если фон не задан явно), 1 — beauty и environment
_MISS_FS = """
float fsx = FRAG_COORD.x + org.x;             // global sample coordinates (region)
float fsy = FRAG_COORD.y + org.y;
float3 md0 = ray_dir(pvi0, pvi1, pvi2, pvi3, fsz.xy, fsx, fsy);
float4 vdir = float4(md0, 0.0);
float4 vdx = float4(ray_dir(pvi0, pvi1, pvi2, pvi3, fsz.xy, fsx + 1.0, fsy) - md0, 0.0);
float4 vdy = float4(ray_dir(pvi0, pvi1, pvi2, pvi3, fsz.xy, fsx, fsy + 1.0) - md0, 0.0);
uint mb = 0u;
bool fpok = true;
uint2 pc_ = uint2(FRAG_COORD.xy);
float4 c0 = FETCH(t0, pc_, 0);
float4 c1 = FETCH(t1, pc_, 0);
COLOR0 = c0;
COLOR1 = c1;
float4 cv_ = FETCH(cov, pc_, 0);
if (cv_.y < 0.5 || cv_.z > 0.5) {               // miss or Matte (behind it — the same miss)
    if (mprog.w == 0u) { COLOR0 = clr; } else { COLOR0 = float4(0.0, 0.0, 0.0, 0.0); COLOR1 = COLOR0; }
    float4 bg = float4(0.0, 0.0, 0.0, 0.0);
    float3 en = float3(0.0, 0.0, 0.0);
    for (uint sk = 0u; sk < 2u; sk++) {
        uint fp_ = mprog.x;
        if (sk == 1u) { fp_ = mprog.y; }
        uint fcb = sk * %(MC)du;
        float3 fv = float3(0.0, 0.0, 0.0);
        float4 fv4 = float4(0.0, 0.0, 0.0, 0.0);
        @PROGS@
        if (sk == 0u) { bg = fv4; } else { en = fv; }
    }
    if (mprog.w == 0u) {
        if (mprog.x > 0u) {
            COLOR0 = bg;
        } else if (mprog.y > 0u && mprog.z == 0u) {
            float3 lc = en;
            if (mode.w == 1u) { float y = lum709(lc); lc = float3(y, y, y); }
            COLOR0 = float4(display_rgb(lc, disp.x, mode.x), 1.0);
        }
    } else if (mprog.y > 0u) {
        COLOR0 = float4(en, 1.0);
        COLOR1 = float4(en, 1.0);
    }
}
""" % {"MC": _NF.MAX_CONSTS}


def _miss_shader(progs):
    """Шейдер промахов с программами полей кадра (номер — индекс + 1)."""
    body = " else ".join("if (fp_ == %du) {\n%s\n}" % (k + 1, pg) for k, pg in enumerate(progs)) or ""
    return Shader("raster", name="native_miss",
                  constants=[("pvi0", "float4"), ("pvi1", "float4"), ("pvi2", "float4"), ("pvi3", "float4"),
                             ("fsz", "float4"), ("disp", "float4"), ("mode", "uint4"), ("mprog", "uint4"),
                             ("clr", "float4"), ("org", "float4")],
                  buffers=[("mtab", "float4", "read"), ("aux", "float4", "read")],
                  textures=[("t0", "float", None), ("t1", "float", None), ("cov", "float", None)],
                  outputs=["float4", "float4"], functions=_FUNCS, vs="""
uint2 c = uint2((VERTEX_ID << 1u) & 2u, VERTEX_ID & 2u);
POSITION = float4(float(c.x) * 2.0 - 1.0, float(c.y) * 2.0 - 1.0, 0.0, 1.0);
""", fs=_MISS_FS.replace("@PROGS@", body).replace("@FC@u", "fcb"))


# сведение OIT (АРХ §6е): e = Σwe/Σw·(1 − Π) + e_непрозр·Π, Π = exp(Σ log(1 − a)); режим — что в w цели:
# 0 — только rgb (w = 1), 1 — w как доля покрытия (альфа цвета, покрытие альбедо), 2 — xy как доли (альфа, покрытие),
# 3 — backdrop (только непрозрачное·Π)
OIT = Shader("raster", name="native_oit", constants=[("om", "uint4")],
             textures=[("base", "float", None), ("acc", "float", None), ("wsum", "float", None),
                       ("rev", "float", None)], outputs=["float4"], vs="""
uint2 c = uint2((VERTEX_ID << 1u) & 2u, VERTEX_ID & 2u);
POSITION = float4(float(c.x) * 2.0 - 1.0, float(c.y) * 2.0 - 1.0, 0.0, 1.0);
""", fs="""
uint2 pc = uint2(FRAG_COORD.xy);
float4 b = FETCH(base, pc, 0);
float4 a = FETCH(acc, pc, 0);
float sw = FETCH(wsum, pc, 0).w;
float P = exp(FETCH(rev, pc, 0).w);
COLOR0 = b;
if (sw > 0.0) {
    float q = 1.0 - P;
    if (om.x == 2u) {
        COLOR0 = float4(q + b.x * P, q + b.y * P, b.z, b.w);
    } else if (om.x == 3u) {                    // backdrop: BLEND is a hit (zero), behind it — fraction Π
        COLOR0 = b * P;
    } else {
        COLOR0 = float4(a.xyz / sw * q + b.xyz * P, b.w);
        if (om.x == 1u) { COLOR0.w = q + b.w * P; }
    }
}
""")


# сведение Matte/Shadow (АРХ_РЕНДЕРЕРЫ §6а.1, пишущие matte CPU): om 0 — цвет (тень «поверх» фона промаха, блики —
# добавкой в отображении), 1 — beauty (промах·(1 − a) + цвет тени·a + блики), 2 — environment (промах·(1 − a) +
# отражения), 3 — ноль (излучение matte)
MATTEC = Shader("raster", name="native_matte", constants=[("om", "uint4"), ("disp", "float4"), ("mode", "uint4")],
                textures=[("info", "float", None), ("post", "float", None), ("sc", "float", None),
                          ("mark", "float", None)], outputs=["float4"], functions=_FUNCS, vs="""
uint2 c = uint2((VERTEX_ID << 1u) & 2u, VERTEX_ID & 2u);
POSITION = float4(float(c.x) * 2.0 - 1.0, float(c.y) * 2.0 - 1.0, 0.0, 1.0);
""", fs="""
uint2 pc = uint2(FRAG_COORD.xy);
float4 b = FETCH(post, pc, 0);
COLOR0 = b;
if (FETCH(mark, pc, 0).z > 0.5) {
    float4 inf = FETCH(info, pc, 0);
    float4 s4 = FETCH(sc, pc, 0);
    float a = inf.w;
    if (om.x == 0u) {
        float3 c0 = b.xyz;
        float a0 = b.w;
        if (a > 0.0) {
            float ao = a + a0 * (1.0 - a);
            float k = a0 * (1.0 - a);
            c0 = (s4.xyz * a + c0 * k) / ao;
            a0 = ao;
        }
        float3 rr = inf.xyz;
        if (rr.x != 0.0 || rr.y != 0.0 || rr.z != 0.0) {
            if (mode.w == 1u) { float y = lum709(rr); rr = float3(y, y, y); }
            float3 dd = display_rgb(rr, disp.x, mode.x);
            float an = min(1.0, max(a0, lum709(dd)));
            if (s4.w > 0.5) { an = 1.0; }
            if (an > 0.0) { c0 = (c0 * a0 + dd) / an; }
            a0 = an;
        } else if (s4.w > 0.5) {
            a0 = 1.0;
        }
        COLOR0 = float4(c0, a0);
    } else if (om.x == 1u) {
        COLOR0 = float4(b.xyz * (1.0 - a) + s4.xyz * a + inf.xyz, b.w);
    } else if (om.x == 2u) {
        COLOR0 = float4(b.xyz * (1.0 - a) + inf.xyz, b.w);
    } else {
        COLOR0 = float4(0.0, 0.0, 0.0, b.w);
    }
}
""")


REDUCE = Shader("raster", name="native_reduce",
                constants=[("red", "uint4"), ("ord0", "uint4"), ("ord1", "uint4"), ("ord2", "uint4"),
                           ("ord3", "uint4")],
                textures=[("src", "float", None)], outputs=["float4"],
                vs="""
uint2 c = uint2((VERTEX_ID << 1u) & 2u, VERTEX_ID & 2u);
POSITION = float4(float(c.x) * 2.0 - 1.0, float(c.y) * 2.0 - 1.0, 0.0, 1.0);
""", fs="""
uint s = red.x;
uint2 base = uint2(FRAG_COORD.xy) * s;
if (red.y == 0u) {
    float4 acc = float4(0.0, 0.0, 0.0, 0.0);
    for (uint j = 0u; j < s; j++) {
        for (uint i = 0u; i < s; i++) { acc = acc + FETCH(src, base + uint2(i, j), 0); }
    }
    COLOR0 = acc * (1.0 / float(s * s));
} else if (red.y == 1u) {
    float mn = FETCH(src, base, 0).x;
    for (uint j = 0u; j < s; j++) {
        for (uint i = 0u; i < s; i++) { mn = min(mn, FETCH(src, base + uint2(i, j), 0).x); }
    }
    COLOR0 = float4(mn, 0.0, 0.0, 0.0);
} else {
    COLOR0 = float4(0.0, 0.0, 0.0, 0.0);
    for (uint k = 0u; k < s * s; k++) {
        uint4 q = ord0;
        if (k >= 12u) { q = ord3; } else if (k >= 8u) { q = ord2; } else if (k >= 4u) { q = ord1; }
        uint r = k % 4u;
        uint code = q.x;
        if (r == 1u) { code = q.y; } else if (r == 2u) { code = q.z; } else if (r == 3u) { code = q.w; }
        float4 v = FETCH(src, base + uint2(code % s, code / s), 0);
        if (v.w > 0.5) { COLOR0 = v; break; }
    }
}
""")
#: сэмплов на ось у этапа F2 — не больше (s² ≤ 16 — порядок ближайшего в четырёх uint4)
MAX_SAMPLES = 4


def _order(s):
    """Порядок сэмплов пикселя по удалению от центра (как `TileSamples.order`): коды i + j·s."""
    c = (s - 1) / 2.0
    return [k for _d, k in sorted((((i - c) ** 2 + (j - c) ** 2, j * s + i) for j in range(s) for i in range(s)))]


#: id «нет попадания» в целях id (r32ui) — `elements.ID_NONE` (−1) в 32 битах
ID_NONE_U = 4294967295
# сведение id сэмплов пикселя в top-N (`TopNFilter.resolve`): гистограмма попавших сэмплов в порядке сетки
# (строка за строкой), слот `red.y` — по убыванию счёта, при равенстве — раньше встреченный; вес — счёт / s²
IDRED = Shader("raster", name="native_idred", constants=[("red", "uint4")],
               textures=[("ids", "uint", None)], outputs=["uint4", "float4"], vs="""
uint2 c = uint2((VERTEX_ID << 1u) & 2u, VERTEX_ID & 2u);
POSITION = float4(float(c.x) * 2.0 - 1.0, float(c.y) * 2.0 - 1.0, 0.0, 1.0);
""", fs="""
uint s = red.x;
uint n = s * s;
uint2 base = uint2(FRAG_COORD.xy) * s;
uint pc = 100000u;                              // previously chosen: count and index of the first appearance
uint pk = 0u;
uint bid = %(NONE)du;
uint bc = 0u;
for (uint q = 0u; q <= red.y; q++) {
    bid = %(NONE)du;
    bc = 0u;
    uint bk = 0u;
    for (uint k = 0u; k < n; k++) {
        uint v = FETCH(ids, base + uint2(k %% s, k / s), 0).x;    // id + 1; 0 — miss (cleared with zero)
        if (v != 0u) {
            bool first = true;
            for (uint j = 0u; j < k; j++) {
                if (FETCH(ids, base + uint2(j %% s, j / s), 0).x == v) { first = false; }
            }
            if (first) {
                uint cnt = 0u;
                for (uint j = k; j < n; j++) {
                    if (FETCH(ids, base + uint2(j %% s, j / s), 0).x == v) { cnt = cnt + 1u; }
                }
                bool below = cnt < pc || (cnt == pc && k > pk);
                if (below && (cnt > bc || bid == %(NONE)du)) { bid = v; bc = cnt; bk = k; }
            }
        }
    }
    pc = bc;
    pk = bk;
    if (bid == %(NONE)du) { pc = 0u; }
}
uint oid_ = %(NONE)du;
if (bid != %(NONE)du) { oid_ = bid - 1u; }
COLOR0 = uint4(oid_, 0u, 0u, 0u);
COLOR1 = float4(float(bc) / float(n), 0.0, 0.0, 0.0);
""" % {"NONE": ID_NONE_U})



# backdrop (АРХ §6з, `_Backdrop`): отображённый цвет сэмпла — только у промахов и Matte (метка прохода цвета: y —
# попадание, z — Matte), у попаданий — ноль
BACKDROP = Shader("raster", name="native_backdrop", textures=[("col", "float", None), ("mark", "float", None)],
                  outputs=["float4"], vs="""
uint2 c = uint2((VERTEX_ID << 1u) & 2u, VERTEX_ID & 2u);
POSITION = float4(float(c.x) * 2.0 - 1.0, float(c.y) * 2.0 - 1.0, 0.0, 1.0);
""", fs="""
uint2 pc = uint2(FRAG_COORD.xy);
float4 mk = FETCH(mark, pc, 0);
COLOR0 = float4(0.0, 0.0, 0.0, 0.0);
if (mk.y < 0.5 || mk.z > 0.5) { COLOR0 = FETCH(col, pc, 0); }
""")

# оверлеи (F7, АРХ §6ж): план `prepare_overlays` CPU (отбор, проекция, сдвиг к камере, раскладка по тайлам) — и
# полноэкранный проход, который в каждом сэмпле повторяет цикл тайла CPU (`draw_overlays`): примитивы корзины тайла
# в порядке эмиссии, покрытие по правилам `render.raster` (0 — точка, 1 — DDA, 2 — Ву, 3 — толстая с мягким краем,
# 4 — с жёстким), тест и запись глубины, смешивание `_line_put` (цвет по a = покрытие·альфа, альфа — max). Глубина
# одна на все цели (как хранилище depth CPU); цвет — только у примитивов своей цели. Примитив — 4 float4:
# (вид, x0, y0, z0), (x1, y1, z1, альфа), (цвет0, толщина | размер точки), (цвет1, тест + 2·цель);
# `tl` — смещения корзин тайлов (T+1), затем номера примитивов
OVL = Shader("raster", name="native_ovl", constants=[("ovl", "float4"), ("org", "float4")],
             buffers=[("prim", "float4", "read"), ("tl", "uint", "read")],
             textures=[("base", "float", None), ("zt", "float", None)], outputs=["float4", "float4"],
             vs="""
uint2 c = uint2((VERTEX_ID << 1u) & 2u, VERTEX_ID & 2u);
POSITION = float4(float(c.x) * 2.0 - 1.0, float(c.y) * 2.0 - 1.0, 0.0, 1.0);
""", fs="""
uint2 pp = uint2(FRAG_COORD.xy);
uint2 gp = pp + uint2(uint(org.x + 0.5), uint(org.y + 0.5));    // global sample (region)
float px = float(gp.x);
float py = float(gp.y);
float4 c = FETCH(base, pp, 0);
float d = FETCH(zt, pp, 0).x;
uint ts = uint(ovl.z + 0.5);
uint ti = (gp.y / ts) * uint(ovl.w + 0.5) + gp.x / ts;
uint ja = LOAD(tl, ti);
uint jb = LOAD(tl, ti + 1u);
for (uint j = ja; j < jb; j++) {
    uint oi = LOAD(tl, j);
    float4 p0 = LOAD(prim, oi * 4u);
    float4 p1 = LOAD(prim, oi * 4u + 1u);
    float4 ca = LOAD(prim, oi * 4u + 2u);
    float4 cb = LOAD(prim, oi * 4u + 3u);
    uint md = uint(p0.x + 0.5);
    float x0 = p0.y;
    float y0 = p0.z;
    float x1 = p1.x;
    float y1 = p1.y;
    uint fl = uint(cb.w + 0.5);
    bool zt_ = (fl & 1u) != 0u;
    bool own = (fl >> 1u) == uint(ovl.x + 0.5);
    for (int k = -1; k <= 1; k++) {
        float cov = 0.0;
        float t = 0.0;
        if (md == 0u) {
            float r = max(ca.w - 1.0, 0.0);
            if (k == 0 && abs(px - trunc(x0)) <= r && abs(py - trunc(y0)) <= r) { cov = 1.0; }
        } else if (md == 1u) {
            float dx = x1 - x0;
            float dy = y1 - y0;
            float steps = trunc(max(abs(dx), abs(dy)));
            if (steps <= 0.0) { steps = 1.0; }
            float te = 0.0;
            if (abs(dx) >= abs(dy)) {
                if (dx != 0.0) { te = (px + 0.5 - x0) / dx; }
            } else {
                if (dy != 0.0) { te = (py + 0.5 - y0) / dy; }
            }
            float i = floor(te * steps + 0.5) + float(k);
            float tt = i / steps;
            if (i >= 0.0 && i <= steps && trunc(x0 + dx * tt) == px && trunc(y0 + dy * tt) == py) {
                cov = 1.0;
                t = tt;
            }
        } else if (k == 0 && md == 2u) {
            bool steep = abs(y1 - y0) > abs(x1 - x0);
            float ax0 = x0;
            float ay0 = y0;
            float ax1 = x1;
            float ay1 = y1;
            float qx = px;
            float qy = py;
            if (steep) { ax0 = y0; ay0 = x0; ax1 = y1; ay1 = x1; qx = py; qy = px; }
            bool sw = ax0 > ax1;
            if (sw) {
                float tx = ax0; ax0 = ax1; ax1 = tx;
                float ty = ay0; ay0 = ay1; ay1 = ty;
            }
            float dx = ax1 - ax0;
            float dy = ay1 - ay0;
            float grad = 1.0;
            if (dx != 0.0) { grad = dy / dx; }
            if (qx >= floor(ax0 + 0.5) && qx <= floor(ax1 + 0.5)) {
                if (dx != 0.0) { t = clamp((qx - ax0) / dx, 0.0, 1.0); }
                float y = ay0 + grad * (qx - ax0);
                float yi = floor(y);
                float fr = y - yi;
                if (qy == yi) { cov = 1.0 - fr; } else if (qy == yi + 1.0) { cov = fr; }
                if (sw) { t = 1.0 - t; }
            }
        } else if (k == 0 && md >= 3u) {
            float dx = x1 - x0;
            float dy = y1 - y0;
            float ln2 = max(dx * dx + dy * dy, 1e-12);
            t = clamp(((px + 0.5 - x0) * dx + (py + 0.5 - y0) * dy) / ln2, 0.0, 1.0);
            float ddx = px + 0.5 - (x0 + t * dx);
            float ddy = py + 0.5 - (y0 + t * dy);
            float dist = sqrt(ddx * ddx + ddy * ddy);
            float hw = ca.w * 0.5;
            if (md == 3u) { cov = min(hw + 0.5 - dist, 1.0); } else if (dist <= hw) { cov = 1.0; }
        }
        if (cov > 0.0) {
            float z = p0.w + (p1.z - p0.w) * t;
            float3 col = ca.xyz + (cb.xyz - ca.xyz) * t;
            if (md == 0u) {
                if (z < d) {
                    if (own) { c = float4(ca.xyz, p1.w); }
                    d = z;
                }
            } else if (md == 1u) {
                if (!zt_ || z < d) {
                    if (own) { c = float4(col, p1.w); }
                    if (zt_) { d = z; }
                }
            } else if (!zt_ || z < d) {
                float a = cov * p1.w;
                if (a > 0.0) {
                    if (own) { c = float4(c.xyz * (1.0 - a) + col * a, max(c.w, a)); }
                    if (zt_ && cov >= 0.5) { d = z; }
                }
            }
        }
    }
}
COLOR0 = c;
COLOR1 = float4(d, 0.0, 0.0, 1.0);
""")


def _ovl_lists(ov, S, h):
    """План оверлеев CPU → (байты примитивов `OVL`, байты корзин `tl`, цели по номеру, сторона тайла в сэмплах,
    тайлов по x) или None — примитивов в корзинах нет."""
    p = ov.prim
    tb = ov.bins
    if not len(tb.bins):
        return None
    styles = ov.styles
    targets = sorted({st[5] for st in styles}, key=lambda t: (t != "color", t))
    rows = []
    for b in range(0, len(p), 15):
        if not len(rows) & 4095:
            h.stress()
        if p[b] < 0.0:
            rows.append(bytes(64))
            continue
        z_test, wu, thick, width_s, size, target = styles[int(p[b + 14])]
        if p[b] > 0.0:
            md = (3 if wu else 4) if thick else (2 if wu else 1)
            wp = width_s if thick else 0.0
            c1 = (p[b + 10], p[b + 11], p[b + 12])
        else:
            md, wp, z_test = 0, float(size), True
            c1 = (p[b + 7], p[b + 8], p[b + 9])
        rows.append(_struct.pack("<16f", md, p[b + 1], p[b + 2], p[b + 3], p[b + 4], p[b + 5], p[b + 6], p[b + 13],
                                 p[b + 7], p[b + 8], p[b + 9], wp, c1[0], c1[1], c1[2],
                                 (1.0 if z_test else 0.0) + 2.0 * targets.index(target)))
    T = tb.tx * tb.ty
    offs = [0] * (T + 1)
    idx = []
    for bi in range(T):
        for lo, hi in tb.spans(bi):
            idx.extend(tb.bins[lo:hi])
        offs[bi + 1] = len(idx)
    base = T + 1
    tl = _struct.pack("<%dI" % (T + 1 + len(idx)), *([o + base for o in offs] + idx))
    return b"".join(rows), tl, targets, ov.tile * S, tb.tx
