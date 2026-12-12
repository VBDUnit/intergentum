# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.native — рендерер `FastNativeAccelerated`: растр на видеокарте поверх слоя «GPU ОС»
(`АРХ_РЕНДЕР_GPU.md`, этап F2 — §6а).

  * Геометрия — пакет рендера (`pkg.wp`, `pkg.wn`, `tri_*`), тот же, что у сканлайна и рейкаста.
  * Кадр — в те же элементы и плоскости (`_mesh_pass` без тайлов: запрос, план цепочки, кадр,
    контекст разметки), плоскости заполняются чтением GPU, дальше общий `_post_pass`.
  * Проходы: цвет (MSAA, затенение и отображение на GPU) и данные (без MSAA, центр пикселя).
  * Материал с постоянной стопкой — таблицами, посчитанными на CPU ТОЙ ЖЕ стопкой: диффузная часть
    `eval_iso_parts` по сетке (n·l, n·v), отклик на окружение `albedo_mu(n·v)`; зеркальная часть
    лепестков — этап F3 (до него `color` — approx).
  * Приближённое кадра (тени, площадные лампы, поля материалов…) — `GpuApproxWarning` с перечнем.
  * По умолчанию при отказе устройства — `GpuFallbackWarning` и кадр сканлайна теми же аргументами.

Ни одного вызова API видеокарты: только контракт слоя (`gpu.device`, `gpu.shader`).
"""
import array as _array
import contextlib
import math
import struct as _struct
import warnings as _warnings

from ..core.errors import (GpuApproxWarning, GpuExecutionError, GpuFallbackWarning, GpuLostError, GpuReadbackWarning,
                           LimitExceededError, MalformedError, UnsupportedError)
from ..gpu.device import gpu_limits, gpu_open
from ..gpu.shader import Shader
from ..core.linalg import _mat4_inverse
from ..materials.envchain import env_atlas
from ..materials.graph import FACE
from ..scene.lights import LK_AREA, LK_DIR, LK_POINT, LK_SPOT, R2_A1, R2_A2, SkyRecord
from .background import MissProgram, clear_of, reflection_chain, resolve as _resolve_env_bg
from .camera import resolve_camera
from .cutout import NEVER as _CUT_NEVER, _kind as _cut_kind, glass_mode
from .display import check_tonemap, resolve_exposure
from .emissive import EmissiveRecord, attach_emission_lights
from .raycast import _bvh_build, _bvh_from_package
from .trace import AO_SALT, ShadowTest
from .parallel import TileRunner
from .post import legacy_chain
from .prepare import attach_color_salts, build_render_package
from .cube import render_cube, render_dof_stack
from .renderer import ProjectionRenderer, Renderer
from . import native_fields as _NF
from . import native_shadows as _SH
from .native_passes import (GLASSC, ID_NONE_U, IDRED, MATTEC, MAX_SAMPLES, OIT, OVL, REDUCE, _FUNCS, _miss_shader,
                            _order, _ovl_lists, BACKDROP)
from .overlay import legacy_overlays, prepare_overlays
from .elements import MEAN, MIN, NEAREST, TOPN, TileSamples, raster_support, resolve_derived
from .native_lights import (LSTRIDE, MIS_SALT, SELF_TRIS, _AREA, _HARD, _LEAFP, _LOBE, _MESH, _MIRROR,
                            _MISW, _PRE, _RVIS, _SKY, _VIS, _lerp_mu, _tok, _trace)
from .native_stacks import ENV, FCO, GRO, MTO, LEAF, MSTRIDE, NFIELDS, NRO, SPO, _attr_rows, _f4, _stacks
from .native_check import SuspiciousFrame, inspect_frame
from .shading import (RenderJob, _check_pass, _mesh_pass, attach_ao, _post_pass, apply_lighting, apply_shadow_mode, check_lighting,
                      check_shadows)

#: элементы этапа F2 и их статус (АРХ §6а п.3, п.5)
SUPPORT = {
    "color": ("exact", ""),
    "depth": ("exact", ""), "normal": ("exact", ""), "normal.geometric": ("exact", ""),
    "position": ("exact", ""), "coverage": ("exact", ""), "alpha": ("exact", ""),
    "albedo": ("exact", ""), "beauty": ("exact", ""),
    "diffuse.direct": ("exact", ""), "environment": ("exact", ""), "emission": ("exact", ""),
    "specular.direct": ("exact", ""),
    # id первого попадания на сэмпл, сведение top-N на устройстве (F7, АРХ §6ж); `face.<ключ>` — из `face`
    "face": ("exact", ""), "object": ("exact", ""), "material": ("exact", ""),
    # группы прохода света и данных (F8, АРХ §6з): слоты интегратора, поверхность для шумодава, лучи AO
    "shadow": ("exact", ""), "matte.shadow": ("exact", ""), "beauty.surface": ("exact", ""),
    "beauty.surface.m2": ("exact", ""), "coverage.surface": ("exact", ""), "backdrop": ("exact", ""),
    "distance": ("exact", ""), "ao": ("exact", ""),
}
#: что заполняет проход на устройстве; прочие элементы растра — кадром сканлайна (до своих этапов);
#: семейства `light.<имя>` и `vertex.<ключ>` — тоже на устройстве (`_native_name`)
NATIVE = frozenset(SUPPORT)


def _native_name(name):
    return name in NATIVE or name.startswith("light.") or name.startswith("vertex.")
#: тонмапы в шейдере
TONEMAPS = {"neutral": 0, "filmic": 1, "reinhard": 2, "none": 3}
FREQS = ("phong", "flat", "gouraud")

#: уровней цепочки отражения окружения (`materials.envchain.ROUGHNESS`)
ENV_LEVELS = 6
#: ширина уровня 0 атласа цепочки на устройстве — не больше (зеркальный уровень: мип источника)
ENV_W0 = 1024


def _env_bil(dst, L, fetch):
    """Текст: `float3 dst` — билинейная выборка уровня `L` (float4: ширина, высота, строка атласа, шероховатость)
    атласа цепочки (как `EnvLevel.bilinear`: u — по кругу, v = 1 — строка 0 уровня; у полюсов — к строкам полюсов
    атласа `yo + H` (север), `yo + H + 1` (юг)); `fetch(x, y)` —
    текст выборки текселя атласа (столбец, строка — выражения int)."""
    return """float3 %(d)s = float3(0.0, 0.0, 0.0);
        {
            float ex_ = eu * %(L)s.x - 0.5;
            float ey_ = (1.0 - ev) * %(L)s.y - 0.5;
            float fx0_ = floor(ex_);
            float fy0_ = floor(ey_);
            float fx_ = ex_ - fx0_;
            float fy_ = ey_ - fy0_;
            int W_ = int(%(L)s.x + 0.5);
            int H_ = int(%(L)s.y + 0.5);
            int yo_ = int(%(L)s.z + 0.5);
            int ix_ = int(fx0_);
            int x0_ = ((ix_ %% W_) + W_) %% W_;
            int x1_ = (x0_ + 1) %% W_;
            int y0_ = clamp(int(fy0_), 0, H_ - 1) + yo_;
            int y1_ = clamp(int(fy0_) + 1, 0, H_ - 1) + yo_;
            float3 c00_ = %(f00)s;
            float3 c10_ = %(f10)s;
            float3 c01_ = %(f01)s;
            float3 c11_ = %(f11)s;
            %(d)s = mix(mix(c00_, c10_, fx_), mix(c01_, c11_, fx_), fy_);
            if (ey_ < 0.0) { %(d)s = mix(%(pn)s, %(d)s, clamp(ey_ * 2.0 + 1.0, 0.0, 1.0)); }
            if (ey_ > float(H_ - 1)) { %(d)s = mix(%(d)s, %(ps)s, clamp((ey_ - float(H_ - 1)) * 2.0, 0.0, 1.0)); }
        }""" % {"d": dst, "L": L, "f00": fetch("x0_", "y0_"), "f10": fetch("x1_", "y0_"),
                "f01": fetch("x0_", "y1_"), "f11": fetch("x1_", "y1_"),
                "pn": fetch("0", "(yo_ + H_)"), "ps": fetch("0", "(yo_ + H_ + 1)")}


def env_sample(rd, rough, lv, scale, fetch, rot):
    """Текст: `float3 envs` — цепочка отражения окружения по направлению `rd` (float3, не обязательно
    единичному) и шероховатости `rough` (как `EnvChain.sample`): уровни — константы `lv0 … lv5`, множитель —
    `scale`; `rot0 … rot2` — строки R⁻¹ осей сцены (АРХ_ОСИ §3: мир → канон неба, у Y — единичная).
    Один текст на рендерер на видеокарте (атлас в `aux`) и просмотрщик (атлас в текстуре ламп)."""
    return """        float3 rdw_ = %(rd)s;
        float3 rdn_ = float3(dot(%(rot)s0.xyz, rdw_), dot(%(rot)s1.xyz, rdw_), dot(%(rot)s2.xyz, rdw_));
        float rl_ = length(rdn_);
        if (rl_ > 0.0) { rdn_ = rdn_ / rl_; }
        // atan2(0, 0) is undefined (NaN on a D3D11 GPU; a floor normal is exactly the pole): at the pole any u
        // (the pole value, `EnvLevel.poles`), a zero direction -> the equator
        float rh_ = sqrt(rdn_.x * rdn_.x + rdn_.z * rdn_.z);
        float eu = 0.5;
        if (rh_ > 0.0) { eu = atan2(rdn_.x, -rdn_.z) / 6.283185307179586 + 0.5; }
        float ev = 0.5;
        if (rh_ > 0.0 || rdn_.y != 0.0) { ev = atan2(rdn_.y, rh_) / 3.14159265358979 + 0.5; }
        float er = clamp(%(r)s, 0.0, 1.0);
        float4 la = %(lv)s0;
        float4 lb = %(lv)s1;
""" % {"rd": rd, "r": rough, "lv": lv, "rot": rot} + "".join(
        "        if (er > %(lv)s%(k)d.w) { la = %(lv)s%(k)d; lb = %(lv)s%(k1)d; }\n" % {"lv": lv, "k": k, "k1": k + 1}
        for k in range(1, ENV_LEVELS - 1)) + """        float et = clamp((er - la.w) / max(lb.w - la.w, 1e-6), 0.0, 1.0);
        """ + _env_bil("ca_", "la", fetch) + """
        float3 envs = ca_;
        if (et > 0.0) {
            """ + _env_bil("cb_", "lb", fetch) + """
            envs = mix(ca_, cb_, et);
        }
        envs = envs * (%s);
""" % scale


# выборка цепочки рендерера на видеокарте: атлас — в конце `aux` (с `envr.z`, строка — `envr.w` текселей)
_ENV_FETCH = (lambda x, y: "LOAD(aux, uint(envr.z + 0.5) + uint(%s) * uint(envr.w + 0.5) + uint(%s)).xyz" % (y, x))
_ENV_SAMPLE = env_sample("rd", "esp.w", "envl", "envr.y", _ENV_FETCH, "envm")
# рассеянная часть — уровень r = 1.0 по нормали (АРХ_ОКРУЖЕНИЕ §9, как `_light_vector`); свой блок — свои имена
_ENV_DIFFUSE = "        float3 envd = env.xyz;\n        {\n" + env_sample("nn", "1.0", "envl", "envr.y", _ENV_FETCH, "envm") + \
    "        envd = envs;\n        }\n"


def env_rows(axes):
    """Строки R⁻¹ осей сцены для `env_sample` (мир → канон неба, АРХ_ОСИ §3): три float4; None/Y — единичные."""
    if axes is None or axes.identity:
        return ((1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0))
    r = axes.mat3                                      # R row-major → R⁻¹ = Rᵀ: строка i — столбец i
    return tuple((r[i], r[3 + i], r[6 + i], 0.0) for i in range(3))

_COMMON = dict(
    constants=[("pv0", "float4"), ("pv1", "float4"), ("pv2", "float4"), ("pv3", "float4"),
               ("cam", "float4"), ("toward", "float4"), ("env", "float4"), ("disp", "float4"),
               ("mode", "uint4"), ("rays", "float4"), ("auxb", "uint4"),
               ("pvi0", "float4"), ("pvi1", "float4"), ("pvi2", "float4"), ("pvi3", "float4"), ("fsz", "float4"),
               ("opass", "uint4"), ("lsel", "uint4"), ("rgn", "float4"), ("org", "float4"),
               # цепочка отражения окружения (E5): (вкл, сила, начало атласа в aux, ширина атласа); уровни —
               # (ширина, высота, строка атласа, шероховатость)
               ("envr", "float4")] + [("envl%d" % k, "float4") for k in range(ENV_LEVELS)] +
              [("envm%d" % k, "float4") for k in range(3)],    # R⁻¹ осей сцены (АРХ_ОСИ): мир → канон неба
    # aux: таблица ламп-мешей (с 0), матрицы карт теней (с auxb.x), BVH (с auxb.y, узлов auxb.z);
    # lmask: маски связей ламп, затем перестановка треугольников листьев BVH (с auxb.w) — АРХ §6г
    buffers=[("corners", "float4", "read"), ("normals", "float4", "read"), ("tris", "uint4", "read"),
             ("mtab", "float4", "read"), ("lights", "float4", "read"), ("aux", "float4", "read"),
             ("lmask", "uint", "read"), ("attrs", "float4", "read")],
    textures=[("sm%d" % k, "float", None) for k in range(_SH.MAX_MAPS)],
    varyings=[("wpos", "float3", "smooth"), ("wnrm", "float3", "smooth"), ("vtri", "uint", "flat")],
)

_VS = """
float4 p = LOAD(corners, VERTEX_ID);
float4 n = LOAD(normals, VERTEX_ID);
float4 q = float4(p.xyz, 1.0);
POSITION = float4(dot(pv0, q), dot(pv1, q), dot(pv2, q), dot(pv3, q));
POSITION.z = (POSITION.z + POSITION.w) * 0.5;
POSITION.xy = POSITION.xy * rgn.xy + rgn.zw * POSITION.w;      // frame region: region NDC
wpos = p.xyz;
wnrm = n.xyz;
vtri = VERTEX_ID / 3u;
// "never" material (MASK below cutoff, BLEND 0 — `cutout._kind`): the triangle is not drawn
if ((LOAD(tris, vtri).w & 8u) != 0u) { POSITION = float4(2.0, 2.0, 2.0, 1.0); }
"""

# геометрия точки: геометрическая нормаль треугольника (как `Hit.set`), лицо, направление к камере,
# затеняющая нормаль (частота flat — геометрическая)
_GEOM = """
uint t3 = vtri * 3u;
float3 pa = LOAD(corners, t3).xyz;
float3 pb = LOAD(corners, t3 + 1u).xyz;
float3 pc = LOAD(corners, t3 + 2u).xyz;
float3 g = cross(pb - pa, pc - pa);
float gl = length(g);
if (gl > 0.0) { g = g / gl; }
float3 v = toward.xyz;
if (cam.w < 0.5) { v = cam.xyz - wpos; }
bool front = dot(g, v) >= 0.0;
float vl = length(v);
if (vl > 0.0) { v = v / vl; }
float3 nn = wnrm;
float nl_ = length(nn);
if (nl_ > 0.0) { nn = nn / nl_; } else { nn = g; }
if (mode.y == 1u) { nn = g; }
"""

# затенение (интегратор растра `_light_vector`): стопка — листьями той же формулы (АРХ §6б),
# окружение — `albedo_mu` таблицей
# начало каждого прохода геометрии: стопка треугольника, поля точки, отсечение MASK (`Cutout`: фрагмент есть,
# если непрозрачность ≥ порога; у прозрачного материала альфа выжившего — 1)
_PRELUDE = """
uint4 tr = LOAD(tris, vtri);
uint mb = tr.x * %(MS)du;
float4 emop = LOAD(mtab, mb + %(EO)du);
float4 mfl = LOAD(mtab, mb + %(EO)du + 1u);
uint nleaf = uint(LOAD(mtab, mb).x + 0.5);
float3 emis = emop.xyz;
float opa = emop.w;
@FIELDS@
if (mfl.w >= 0.0) {
    if (opa < mfl.w) { DISCARD(); }
    opa = 1.0;
}
// pass classes: 0 — opaque, 1 — BLEND (OIT, weight — opacity), 2 — glass front faces,
// 3 — glass back faces (thickness)
float oa = clamp(opa, 0.0, 1.0);
bool glz = LOAD(mtab, mb + %(GRO)du).x > 0.5;
uint cls_ = 0u;
if (glz) { cls_ = 2u; } else if (mfl.w < -1.5) { cls_ = 1u; }
uint want_ = opass.x;
if (want_ == 3u) { want_ = 2u; }
if (cls_ != want_) { DISCARD(); }
if (opass.x == 2u && !front) { DISCARD(); }
if (opass.x == 3u && front) { DISCARD(); }
if (mfl.w < -1.5) { opa = 1.0; }
""" % {"MS": MSTRIDE, "EO": 1 + ENV, "GRO": GRO}

_SHADE = _PRELUDE + """
float3 beauty = emis;
float3 alb = float3(0.0, 0.0, 0.0);
float3 dsum = float3(0.0, 0.0, 0.0);
float3 ssum = float3(0.0, 0.0, 0.0);
float3 envt = float3(0.0, 0.0, 0.0);
float swt = 0.0;
float svs = 0.0;
float4 mtt = LOAD(mtab, mb + %(MTO)du);
float4 mtc = LOAD(mtab, mb + %(MTO)du + 1u);
float mta = 0.0;
bool dark = vl == 0.0;
if (!dark && !front) {
    if (mfl.x > 0.5) { nn = -nn; g = -g; } else { dark = true; }
}
float nv = 0.0;
if (!dark) {
    nv = dot(nn, v);
    if (nv <= 0.0) { nn = g; nv = dot(nn, v); dark = nv <= 0.0; }
}
if (!dark) {
    %(PRE)s
    for (uint li = 0u; li < mode.z; li++) {
        if (lsel.x > 0u && li + 1u != lsel.x) { continue; }   // "single light" group (`light.<name>`)
        float4 l0 = LOAD(lights, li * %(LS)du);
        float4 l1 = LOAD(lights, li * %(LS)du + 1u);
        float4 l2 = LOAD(lights, li * %(LS)du + 2u);
        float4 l3 = LOAD(lights, li * %(LS)du + 3u);
        float4 l5 = LOAD(lights, li * %(LS)du + 5u);
        float4 l6 = LOAD(lights, li * %(LS)du + 6u);
        bool area = l0.x > 2.5;
        float4 l8 = LOAD(lights, li * %(LS)du + 8u);
        bool sflag = LOAD(lights, li * %(LS)du + 9u).x > 0.5;
        bool linked = true;
        if (l8.x > -0.5) {                     // include/exclude links: node bit in the light mask
            uint wd = LOAD(lmask, uint(l8.x + 0.5) + tr.z / 32u);
            linked = ((wd >> (tr.z %% 32u)) & 1u) != 0u;
        }
        uint ns = 1u;
        float r1 = 0.0;
        float r2 = 0.0;
        float q1 = 0.0;
        float q2 = 0.0;
        float qc = 0.0;
        if (area) {
            ns = uint(l5.w + 0.5);
            // sample seed and R2 shift — the same as on the CPU (`sample_seed`, `r2_shift`)
            uint sd = hash32(uint(FRAG_COORD.x + org.x), uint(FRAG_COORD.y + org.y));
            uint lo = uint(l6.w + 0.5);
            r1 = float(hash32(sd, 2u * lo + 1u)) * (1.0 / 4294967296.0);
            r2 = float(hash32(sd, 2u * lo + 2u)) * (1.0 / 4294967296.0);
            if (gls) {                         // lobe samples: seed with its own salt (`_MIS_SALT`)
                uint ms_ = lo + %(SALT)du;
                q1 = float(hash32(sd, 2u * ms_ + 1u)) * (1.0 / 4294967296.0);
                q2 = float(hash32(sd, 2u * ms_ + 2u)) * (1.0 / 4294967296.0);
                qc = float(hash32(sd, ms_)) * (1.0 / 4294967296.0);
            }
        }
        %(HARD)s
        uint nt = ns;
        if (area && gls) { nt = nt + ns; }
        if (area && mir) { nt = nt + 1u; }
        if (!linked) { nt = 0u; }
        for (uint si = 0u; si < nt; si++) {
        uint md = 0u;                          // 0 — light sample, 1 — lobe sample, 2 — mirror
        if (si >= ns) { md = 2u; if (gls && si < ns + ns) { md = 1u; } }
        float3 L = l0.yzw;
        float e = 1.0;
        float3 kc = l1.xyz;
        bool on = true;
        float ld = 3.0e38;                     // distance to the sample point (shadow ray; ≥ 1e37 — ∞)
        if (md == 2u) {
            %(MIRROR)s
        } else if (md == 1u) {
            %(LOBE)s
        } else if (area && l0.x > 4.5) {
            %(SKY)s
        } else if (area && l0.x > 3.5) {
            %(MESH)s
        } else if (area) {
            %(AREA)s
        } else if (l0.x < 0.5) {
            if (l3.x >= 0.0) {
                float3 o = wpos - l3.yzw;
                float tt = dot(o, L);
                if (dot(o, o) - tt * tt > l3.x) { on = false; }
            }
        } else {
            float3 dl = l0.yzw - wpos;
            float d2 = dot(dl, dl);
            if (d2 == 0.0) { on = false; d2 = 1.0; }
            L = dl * rsqrt(d2);
            e = 1.0 / d2;
            if (l0.x > 1.5) {
                float cd = -dot(L, l2.xyz);
                if (cd <= l1.w) { on = false; }
                if (l2.w > 0.0) {
                    float ts = (cd - l1.w) * l2.w;
                    if (ts < 1.0) { e = e * ts * ts; }
                }
            }
        }
        %(MISW)s
        float nl = dot(nn, L);
        float3 hv = v + L;
        float hl = length(hv);
        %(VIS)s
        %(RVIS)s
        if ((tr.w & 4u) != 0u) { vis = 1.0; }  // does not receive shadows
        if (on && md == 2u) {
            ssum = ssum + kc * vis;
            if (sflag) { float wq = lum709(abs(kc)); swt = swt + wq; svs = svs + wq * vis; }
        } else if (on && nl > 0.0 && hl > 0.0) {
            hv = hv / hl;
            float nh = dot(nn, hv);
            float vh = dot(v, hv);
            float3 fd = float3(0.0, 0.0, 0.0);
            float3 fs = float3(0.0, 0.0, 0.0);
            for (uint lf = 0u; lf < nleaf; lf++) {
                uint lb = mb + %(LB)du + lf * %(LEAF)du;
                float4 h0 = LOAD(mtab, lb);
                %(LEAFP)s
                %(CNV)s
                %(CNL)s
                float3 cpl = hmx * cnv.xyz * cnl.xyz;
                if (cone) { cpl = hmx; }
                if (h0.x < 1.5) {
                    fd = fd + cpl;
                } else if (h0.y > 0.0) {
                    float a2 = h0.y;
                    float den = nh * nh * (a2 - 1.0) + 1.0;
                    float om = 1.0 - a2;
                    float dv = (a2 / (3.14159265358979 * den * den)) * 0.5 /
                               (nl * sqrt(nv * nv * om + a2) + nv * sqrt(nl * nl * om + a2));
                    if (h0.x < 2.5) {
                        float3 f0 = f0x;
                        float3 cmv = cmx;
                        float t5 = max(1.0 - vh, 0.0);
                        float sch = (t5 * t5) * (t5 * t5) * t5;
                        float3 F = f0 + (float3(1.0, 1.0, 1.0) - f0) * sch;
                        float mk = (1.0 - cnv.w) * (1.0 - cnl.w);
                        fs = fs + cpl * (F * dv + cmv * mk);
                    } else {
                        float eta = h0.z;
                        float ci = min(abs(vh), 1.0);
                        float s2 = (1.0 - ci * ci) / (eta * eta);
                        float fr = 1.0;
                        if (s2 < 1.0) {
                            float ct = sqrt(1.0 - s2);
                            float rs = (ci - eta * ct) / (ci + eta * ct);
                            float rp = (eta * ci - ct) / (eta * ci + ct);
                            fr = 0.5 * (rs * rs + rp * rp);
                        }
                        fs = fs + cpl * (fr * dv);
                    }
                }
            }
            float3 k3 = kc * (e * nl * vis);
            dsum = dsum + fd * k3;
            ssum = ssum + fs * k3;
            if (sflag) {                       // Matte shadow fraction (`_light_vector`: light contribution weight, visible part)
                float wq = lum709(abs((fd + fs) * (kc * (e * nl))));
                swt = swt + wq;
                svs = svs + wq * vis;
            }
        }
        }
    }
    %(ALB)s
    alb = ealb.xyz;
    float3 aspf = float3(0.0, 0.0, 0.0);       // reflective part of the albedo from leaves with a color field (E5)
    // leaf color fields: leaf contribution to the albedo (the stack table has none, `_stack_rows`)
    for (uint lf = 0u; lf < nleaf; lf++) {
        uint lb = mb + %(LB)du + lf * %(LEAF)du;
        float4 r2a = LOAD(mtab, lb + 2u);
        if (r2a.w > 0.5) {
            float4 h0 = LOAD(mtab, lb);
            float4 r1a = LOAD(mtab, lb + 1u);
            float4 r3a = LOAD(mtab, lb + 3u);
            float3 sc = sv0;
            if (r2a.w > 1.5) { sc = sv1; }
            %(CAL)s
            if (h0.x < 1.5) {
                float3 kk = float3(1.0, 1.0, 1.0);
                if (r3a.w > 0.5) { kk = layer_k(sc, r2a.xyz, r3a.xyz); }
                alb = alb + r1a.xyz * kk * sc * cal.w;
            } else {
                float3 ga = r1a.xyz * (sc * cal.w + (float3(1.0, 1.0, 1.0) - sc) * cal.x
                                       + kms_of(sc, r3a.w) * (1.0 - cal.w));
                alb = alb + ga;
                aspf = aspf + ga;
            }
        }
    }
    envt = env.xyz * alb;
    if (envr.x > 0.5 && (env.x != 0.0 || env.y != 0.0 || env.z != 0.0)) {
        // directional environment (E5, §9, as `_light_vector`): the diffuse part — the r = 1.0 level along the
        // normal (normalized irradiance), the reflective one — by the roughness chain along the reflected view;
        // the parts sum to the albedo
        %(ESP)s
        float3 asp = esp.xyz + aspf;
        float3 rd = nn * (2.0 * nv) - v;
%(ENVD)s
%(ENVS)s
        envt = envd * (alb - asp) + envs * asp;
    }
    if (opass.x == 2u) {                        // glass layer: light of the surviving fragment / p (`presence`, as on the CPU)
        float gmu = abs(dot(g, v));
        %(GT)s
        float pg = 1.0 - lum709(gT.xyz);
        float ip = 0.0;
        if (pg > 0.0) { ip = 1.0 / pg; }
        dsum = dsum * ip; ssum = ssum * ip; envt = envt * ip;
    }
    beauty = beauty + dsum + ssum + envt;
    if (mtt.x > 0.5) {                          // Matte/Shadow: no diffuse and no emission, highlights × fraction, shadow fraction
        float shf = 1.0;
        if (swt > 0.0) { shf = svs / swt; }
        float araw = 0.0;
        if (mtt.y > 0.5) { araw = 1.0 - shf; }
        dsum = float3(0.0, 0.0, 0.0);
        ssum = ssum * mtt.z;
        envt = envt * mtt.z;
        beauty = ssum + envt;
        emis = float3(0.0, 0.0, 0.0);
        mta = 0.0;
        if (mtc.w > 0.5) { mta = araw; }
    }
}
""" % {"MS": MSTRIDE, "EO": 1 + ENV, "LB": 3 + ENV, "LEAF": LEAF, "LS": LSTRIDE, "VIS": _VIS, "AREA": _AREA,
       "MESH": _MESH, "SKY": _SKY, "LOBE": _LOBE, "MIRROR": _MIRROR, "MISW": _MISW, "PRE": _PRE, "HARD": _HARD, "RVIS": _RVIS, "SALT": MIS_SALT,
       "CNV": _lerp_mu("cnv", "nv", "lb + 4u"), "CNL": _lerp_mu("cnl", "nl", "lb + 4u"),
       "ALB": _lerp_mu("ealb", "nv", "mb + 1u"), "CAL": _lerp_mu("cal", "nv", "lb + 4u"), "LEAFP": _LEAFP,
       "GT": _lerp_mu("gT", "gmu", "mb + %du" % (GRO + 2)), "MTO": MTO,
       "ESP": _lerp_mu("esp", "nv", "mb + %du" % SPO), "ENVS": _ENV_SAMPLE, "ENVD": _ENV_DIFFUSE}

#: поля кадра без программ — значения полей цвета не нужны
_NOFIELDS = "float3 sv0 = float3(0.0, 0.0, 0.0);\nfloat3 sv1 = sv0;"

# точка поля (`native_fields`): барицентрики из позиции (плоскость треугольника), экранная позиция в сэмплах,
# след — лучи соседних сэмплов на плоскость (`Hit.footprint`)
_FPT = """
float3 fe1 = pb - pa;
float3 fe2 = pc - pa;
float3 fgn = cross(fe1, fe2);
float fd00 = dot(fe1, fe1);
float fd01 = dot(fe1, fe2);
float fd11 = dot(fe2, fe2);
float3 fq = wpos - pa;
float fd20 = dot(fq, fe1);
float fd21 = dot(fq, fe2);
float fdet = fd00 * fd11 - fd01 * fd01;
float fb1 = 0.0;
float fb2 = 0.0;
if (fdet != 0.0) { fb1 = (fd11 * fd20 - fd01 * fd21) / fdet; fb2 = (fd00 * fd21 - fd01 * fd20) / fdet; }
float fb0 = 1.0 - fb1 - fb2;
float4 fw4 = float4(wpos, 1.0);
float fcw = dot(pv3, fw4);
if (fcw == 0.0) { fcw = 1e-12; }
float fsx = (dot(pv0, fw4) / fcw * 0.5 + 0.5) * fsz.x;
float fsy = (1.0 - (dot(pv1, fw4) / fcw * 0.5 + 0.5)) * fsz.y;
float3 fr0 = plane_bary(pvi0, pvi1, pvi2, pvi3, fsz.xy, fsx, fsy, pa, fe1, fe2, fgn);
float3 fr1 = plane_bary(pvi0, pvi1, pvi2, pvi3, fsz.xy, fsx + 1.0, fsy, pa, fe1, fe2, fgn);
float3 fr2 = plane_bary(pvi0, pvi1, pvi2, pvi3, fsz.xy, fsx, fsy + 1.0, pa, fe1, fe2, fgn);
bool fpok = fr0.z > 0.5 && fr1.z > 0.5 && fr2.z > 0.5;
float4 fpd = float4(fr1.x - fr0.x, fr1.y - fr0.y, fr2.x - fr0.x, fr2.y - fr0.y);
if (!fpok) { fpd = float4(0.0, 0.0, 0.0, 0.0); }
float3 sv0 = float3(0.0, 0.0, 0.0);
float3 sv1 = sv0;
float4 fhd = LOAD(mtab, mb);
float4 fnr = LOAD(mtab, mb + %(NRO)du);
float3 nmv = float3(0.0, 0.0, 0.0);
for (uint sk = 0u; sk < %(NF)du; sk++) {
    uint fp_ = uint(fhd.z + 0.5);
    if (sk == 1u) { fp_ = uint(fhd.w + 0.5); }
    if (sk == 2u) { fp_ = uint(mfl.y + 0.5); }
    if (sk == 3u) { fp_ = uint(mfl.z + 0.5); }
    if (sk == 4u) { fp_ = uint(fnr.x + 0.5); }
    uint fcb = %(FCO)du + sk * %(MC)du;
    float3 fv = float3(0.0, 0.0, 0.0);
    @PROGS@
    if (sk == 0u) { sv0 = fv; } else if (sk == 1u) { sv1 = fv; }
    else if (sk == 2u) { if (fp_ > 0u) { emis = fv; } }
    else if (sk == 3u) { if (fp_ > 0u) { opa = fv.x; } }
    else { nmv = fv; }
}
// normal map (`NormalMap`, tangent frame `Hit.tangent_frame`): world ← object by the linear map
// of the triangle, n = norm(s·x·T + s·y·B + z·N)
if (fnr.x > 0.5) {
    float4 tq0 = LOAD(attrs, (vtri * 3u) * @NA@u + @A:TG@);
    float4 tq1 = LOAD(attrs, (vtri * 3u + 1u) * @NA@u + @A:TG@);
    float4 tq2 = LOAD(attrs, (vtri * 3u + 2u) * @NA@u + @A:TG@);
    float4 nq0 = LOAD(attrs, (vtri * 3u) * @NA@u + @A:NT@);
    float4 nq1 = LOAD(attrs, (vtri * 3u + 1u) * @NA@u + @A:NT@);
    float4 nq2 = LOAD(attrs, (vtri * 3u + 2u) * @NA@u + @A:NT@);
    float3 oq0 = LOAD(attrs, (vtri * 3u) * @NA@u + @A:OP@).xyz;
    float3 oq1 = LOAD(attrs, (vtri * 3u + 1u) * @NA@u + @A:OP@).xyz;
    float3 oq2 = LOAD(attrs, (vtri * 3u + 2u) * @NA@u + @A:OP@).xyz;
    float3 hn_ = wnrm;
    if (length(hn_) > 0.0) { hn_ = normalize(hn_); } else { hn_ = g; }
    if (nq0.w > 0.5) {
        float4 t4 = tq0 * fb0 + tq1 * fb1 + tq2 * fb2;
        float3 no_ = nq0.xyz * fb0 + nq1.xyz * fb1 + nq2.xyz * fb2;
        float3 bo_ = cross(no_, t4.xyz) * t4.w;
        float3 o1 = oq1 - oq0;
        float3 o2 = oq2 - oq0;
        float3 on_ = cross(o1, o2);
        float3 wn_ = cross(fe1, fe2);
        float lo_ = dot(on_, on_);
        float lw_ = length(wn_);
        if (lo_ > 0.0 && lw_ > 0.0) {
            float sc_ = sqrt(lw_ / sqrt(lo_));
            float d00 = dot(o1, o1);
            float d01 = dot(o1, o2);
            float d11 = dot(o2, o2);
            float det_ = d00 * d11 - d01 * d01;
            float3 tw_ = float3(0.0, 0.0, 0.0);
            float3 bw_ = float3(0.0, 0.0, 0.0);
            for (int q = 0; q < 2; q++) {
                float3 vv = t4.xyz;
                if (q == 1) { vv = bo_; }
                float cc = dot(vv, on_) / lo_;
                float3 rr = vv - on_ * cc;
                float r0 = dot(rr, o1);
                float r1 = dot(rr, o2);
                float3 ww = fe1 * ((d11 * r0 - d01 * r1) / det_) + fe2 * ((d00 * r1 - d01 * r0) / det_) + wn_ * (cc / sc_);
                if (q == 0) { tw_ = ww; } else { bw_ = ww; }
            }
            float3 T_ = tw_ - hn_ * dot(tw_, hn_);
            float lt_ = length(T_);
            if (lt_ > 1e-30) {
                T_ = T_ / lt_;
                float3 B_ = bw_ - hn_ * dot(bw_, hn_);
                B_ = B_ - T_ * dot(B_, T_);
                float lb_ = length(B_);
                if (lb_ > 1e-30) {
                    B_ = B_ / lb_;
                    float xs = (2.0 * nmv.x - 1.0) * fnr.y;
                    float ys = (2.0 * nmv.y - 1.0) * fnr.y;
                    float zs = 2.0 * nmv.z - 1.0;
                    float3 pn_ = T_ * xs + B_ * ys + hn_ * zs;
                    float ln_ = length(pn_);
                    nn = hn_;
                    if (ln_ > 0.0) { nn = pn_ / ln_; }
                }
            }
        }
    }
}
""" % {"NF": NFIELDS, "FCO": FCO, "MC": _NF.MAX_CONSTS, "NRO": NRO}


def _progs_body(progs, attrs):
    """Выбор программы поля по номеру `fp_` (1…): текст с базой констант `fcb` и `attrs` на угол."""
    body = " else ".join("if (fp_ == %du) {\n%s\n}" % (k + 1, pg) for k, pg in enumerate(progs))
    return body.replace("@FC@u", "fcb").replace("@NA@", str(max(1, len(attrs))))


def _fields_text(progs, attrs):
    """Текст полей кадра: программы по номеру (1…), каналы ключей вершин `attrs` (по порядку в буфере)."""
    if not progs:
        return _NOFIELDS
    txt = _FPT.replace("@PROGS@", _progs_body(progs, attrs)).replace("@NA@", str(max(1, len(attrs))))
    for tag, ch in (("TG", _NF.TANGENT4), ("NT", _NF.NORMAL_TF), ("OP", _NF.OBJPOS)):
        txt = txt.replace("@A:%s@" % tag, ("%du" % attrs.index(ch)) if ch in attrs else "0u")
    return txt


# вес OIT (weighted blended: сумма с весами — порядок рисования не важен): непрозрачность × убывание с
# расстоянием до камеры (ближнее весит больше)
_OIT_W = """
float ow = 1.0;
if (opass.x == 1u) {
    float dz = length(wpos - cam.xyz);
    if (cam.w > 0.5) { dz = dot(wpos - cam.xyz, -toward.xyz); }
    float zz = dz / fsz.z;
    ow = oa * clamp(0.03 / (1e-5 + zz * zz * zz * zz), 1e-2, 3e3);
}
"""
_COLOR_TAIL = """
float3 lit = beauty;
if (mode.w == 1u) { float y = lum709(lit); lit = float3(y, y, y); }
COLOR0 = float4(display_rgb(lit, disp.x, mode.x), opa);
COLOR1 = float4(alb, 1.0);
COLOR2 = float4(opa, 1.0, 0.0, 1.0);
COLOR3 = float4(emis, 1.0);
if (mtt.x > 0.5) {                              // Matte: highlights (linear) and shadow fraction; the background — by the resolve after misses
    COLOR0 = float4(beauty, mta);
    float am = min(1.0, max(mta, 0.0));
    if (mtt.w > 0.5) { am = 1.0; }
    COLOR2 = float4(am, 1.0, 1.0, 0.0);
    COLOR3 = float4(mtc.xyz, mtt.w);
}
""" + _OIT_W + """
if (opass.x == 1u) {
    // accumulators: values × weight, Σ weight — in color w, Σ log(1 − a) — in albedo w
    COLOR0 = float4(COLOR0.xyz * ow, ow);
    COLOR1 = float4(alb * ow, log(max(1.0 - oa, 1e-6)));
    COLOR2 = float4(0.0, 0.0, 0.0, 0.0);
    COLOR3 = float4(emis * ow, 0.0);
}
"""
# группы прохода света (`lsel.y`, АРХ §6з): 0 — beauty, диффуз, окружение, блики; 1 — поверхность (beauty
# попаданий, её квадрат, доля тени, matte.shadow, покрытие без Matte); 2 — свет одной лампы `lsel.x − 1`
# (её диффуз + блики, у Matte — ноль)
_LIGHT_TAIL = """
float shf1 = 1.0;
if (swt > 0.0) { shf1 = svs / swt; }
bool mte = mtt.x > 0.5;
float3 o0 = beauty;
float3 o1 = dsum;
float3 o2 = envt;
float3 o3 = ssum;
float w0 = 1.0;
float w2 = 1.0;
if (mte) { w0 = mta; w2 = mta; }
if (lsel.y == 1u) {
    float msh = 0.0;
    if (mte && mtt.y > 0.5) { msh = 1.0 - shf1; }
    o0 = beauty;
    if (mte) { o0 = float3(0.0, 0.0, 0.0); }
    o1 = o0 * o0;
    o2 = float3(shf1, msh, 1.0);
    if (mte) { o2.z = 0.0; }
    o3 = float3(0.0, 0.0, 0.0);
    w0 = 1.0;
    w2 = 1.0;
} else if (lsel.y == 2u) {
    o0 = dsum + ssum;
    if (mte) { o0 = float3(0.0, 0.0, 0.0); }
    o1 = float3(0.0, 0.0, 0.0);
    o2 = o1;
    o3 = o1;
    w0 = 1.0;
    w2 = 1.0;
}
COLOR0 = float4(o0, w0);
COLOR1 = float4(o1, 1.0);
COLOR2 = float4(o2, w2);
COLOR3 = float4(o3, 1.0);
""" + _OIT_W + """
if (opass.x == 1u) {
    COLOR0 = float4(o0 * ow, ow);
    COLOR1 = float4(o1 * ow, ow);
    COLOR2 = float4(o2 * ow, ow);
    COLOR3 = float4(o3 * ow, ow);
}
"""


# проницаемость треугольника, задетого лучом тени (`Cutout.exists_shadow` в ожидании): MASK — 0 или 1 по порогу,
# BLEND — 1 − непрозрачность; поле непрозрачности — программой в точке удара (следа у луча тени нет)
_OPAC = """
{
    uint mb = tq_.x * %(MS)du;
    float4 mfl = LOAD(mtab, mb + %(EO)du + 1u);
    float opa = LOAD(mtab, mb + %(EO)du).w;
    uint vtri = tr_;
    float fb1 = uu;
    float fb2 = vb;
    float fb0 = 1.0 - uu - vb;
    float3 wpos = o_ + d_ * tt;
    float3 fe1 = e1;
    float3 fe2 = e2;
    bool fpok = false;
    float4 fpd = float4(0.0, 0.0, 0.0, 0.0);
    float fsx = 0.0;
    float fsy = 0.0;
    uint fp_ = uint(mfl.z + 0.5);
    uint fcb = %(FCO)du + 3u * %(MC)du;
    float3 fv = float3(opa, opa, opa);
    @PROGS@
    opa = fv.x;
    if (mfl.w >= 0.0) { if (opa < mfl.w) { tp_ = 1.0; } }
    else if (mfl.w < -1.5) { tp_ = clamp(1.0 - opa, 0.0, 1.0); }
    if (LOAD(mtab, mb + %(GRO)du).x > 0.5) {     // glass: exists with probability presence(μ), μ = |g·d|
        float gmu = abs(dot(normalize(cross(e1, e2)), d_));
        %(GT)s
        tp_ = 1.0 - (1.0 - tp_) * (1.0 - lum709(gT.xyz));
    }
}
""" % {"MS": MSTRIDE, "EO": 1 + ENV, "FCO": FCO, "MC": _NF.MAX_CONSTS, "GRO": GRO,
       "GT": _lerp_mu("gT", "gmu", "mb + %du" % (GRO + 2))}


def _shade_pair(fields, progs_body="", sky_body=""):
    """Шейдеры цвета и света с текстом полей кадра (`_fields_text`), программами полей для лучей тени и
    программами неба-поля (`sky_body`, выбор по `fp_`)."""
    sh = _SHADE.replace("@FIELDS@", fields).replace("@OPAC@", _OPAC.replace("@PROGS@", progs_body)) \
        .replace("@SKYPROG@", sky_body)
    return (Shader("raster", name="native_color", outputs=["float4", "float4", "float4", "float4"], functions=_FUNCS,
                   vs=_VS, fs=_GEOM + sh + _COLOR_TAIL, **_COMMON),
            Shader("raster", name="native_light", outputs=["float4", "float4", "float4", "float4"], vs=_VS,
                   functions=_FUNCS, fs=_GEOM + sh + _LIGHT_TAIL, **_COMMON))


COLOR, LIGHT = _shade_pair(_NOFIELDS)

_DATA_TAIL = """
nn = nn_data;                               // normal element — the point normal without the normal map (`_Normal`)
float3 ns = nn;
float3 vv = cam.xyz - wpos;                 // toward the viewer — from the point to the camera position (as `_Normal`)
if (dot(ns, vv) < 0.0) { ns = -ns; }
float3 gg = g;
if (dot(gg, vv) < 0.0) { gg = -gg; }
COLOR0 = float4(2.0 * FRAG_COORD.z - 1.0, 0.0, 0.0, 1.0);
COLOR1 = float4(ns, 1.0);
COLOR2 = float4(gg, 1.0);
COLOR3 = float4(wpos, 1.0);
if (lsel.y >= 1u) {                         // data groups: 1 — distance and AO, vertex keys — 3 at a time
    float aov = 1.0;
    if (lsel.y == 1u && rays.w > 0.5) {     // AO (`AOTest`): cosine R2 rays with the sample seed shift, length rays.x
        float3 tv_ = cam.xyz - wpos;
        if (cam.w > 0.5) { tv_ = -toward.xyz; }
        float3 ga = g;
        if (dot(ga, tv_) < 0.0) { ga = -ga; }
        float3 na = nn_data;
        if (dot(na, ga) < 0.0) { na = -na; }
        float sga = 1.0;
        if (na.z < 0.0) { sga = -1.0; }
        float aaa = -1.0 / (sga + na.z);
        float bba = na.x * na.y * aaa;
        float3 tba = float3(1.0 + sga * na.x * na.x * aaa, sga * bba, -sga * na.x);
        float3 bta = float3(bba, sga + na.y * na.y * aaa, -na.y);
        uint sda = hash32(uint(FRAG_COORD.x + org.x), uint(FRAG_COORD.y + org.y));
        float q1a = float(hash32(sda, @AOS1@u)) * (1.0 / 4294967296.0);
        float q2a = float(hash32(sda, @AOS2@u)) * (1.0 / 4294967296.0);
        uint nao = uint(rays.w + 0.5);
        float fre = 0.0;
        for (uint ai = 0u; ai < nao; ai++) {
            float u1 = fract(q1a + float(ai) * @A1@);
            float u2 = fract(q2a + float(ai) * @A2@);
            float rra = sqrt(u1);
            float pha = 6.283185307179586 * u2;
            float3 lda = (rra * cos(pha)) * tba + (rra * sin(pha)) * bta + sqrt(max(0.0, 1.0 - u1)) * na;
            if (dot(ga, lda) > 0.0) {
                float3 g = ga;
                float4 l8 = float4(-1.0, 0.0, 0.0, 0.0);
                @TRACE@
                fre = fre + aoc_t;
            }
        }
        aov = fre / float(nao);
    }
    float3 pa_ = LOAD(corners, vtri * 3u).xyz;
    float3 e1_ = LOAD(corners, vtri * 3u + 1u).xyz - pa_;
    float3 e2_ = LOAD(corners, vtri * 3u + 2u).xyz - pa_;
    // barycentrics of the sample point (position — perspective-correct interpolation) in the triangle plane
    float3 q_ = wpos - pa_;
    float d00 = dot(e1_, e1_);
    float d01 = dot(e1_, e2_);
    float d11 = dot(e2_, e2_);
    float d20 = dot(q_, e1_);
    float d21 = dot(q_, e2_);
    float den_ = d00 * d11 - d01 * d01;
    float3 bb_ = float3(0.0, 0.0, 0.0);
    if (den_ != 0.0) { bb_ = float3((d11 * d20 - d01 * d21) / den_, (d00 * d21 - d01 * d20) / den_, 0.0); }
    float b0_ = 1.0 - bb_.x - bb_.y;
    for (uint j = 0u; j < 3u; j++) {
        uint sl = lsel.z + (lsel.y - 1u) * 3u + j;
        float4 vq = float4(0.0, 0.0, 0.0, 0.0);
        if (sl < lsel.w) {
            vq = b0_ * LOAD(attrs, (vtri * 3u) * lsel.w + sl) + bb_.x * LOAD(attrs, (vtri * 3u + 1u) * lsel.w + sl)
                 + bb_.y * LOAD(attrs, (vtri * 3u + 2u) * lsel.w + sl);
        }
        vq.w = 1.0;                         // hit mark ("nearest" resolve)
        if (j == 0u) { COLOR1 = vq; } else if (j == 1u) { COLOR2 = vq; } else { COLOR3 = vq; }
    }
    COLOR0 = float4(length(wpos - cam.xyz), aov, 0.0, 1.0);
}
"""


# стекло (АРХ §6е): данные лица стекла для сведения — позиция и p (`presence`), преломлённый луч, пропускание
# `transmit_mu` при μ = |g·v|, σa среды
_GLASSI_TAIL = """
float gmu = abs(dot(g, v));
%(GT)s
float4 gr0 = LOAD(mtab, mb + %(GRO)du);
float4 gr1 = LOAD(mtab, mb + %(GRO)du + 1u);
float3 nr = nn;
if (dot(nr, v) < 0.0) { nr = -nr; }
float3 rr = refract(-v, nr, 1.0 / max(gr0.y, 1e-6));
if (dot(rr, rr) == 0.0) { rr = -v; }
COLOR0 = float4(wpos, 1.0 - lum709(gT.xyz));
COLOR1 = float4(rr, 1.0);
COLOR2 = float4(gT.xyz, 1.0);
COLOR3 = float4(gr1.xyz, 1.0);
""" % {"GT": _lerp_mu("gT", "gmu", "mb + %du" % (GRO + 2)), "GRO": GRO}


def _glassi_shader(fields):
    return Shader("raster", name="native_glassi", outputs=["float4", "float4", "float4", "float4"], vs=_VS,
                  functions=_FUNCS, fs=_GEOM + _PRELUDE.replace("@FIELDS@", fields) + _GLASSI_TAIL, **_COMMON)


# id первого попадания сэмпла (F7): грань пакета, узел, материал (бит 8+ флагов треугольника)
# id + 1: очистка целей — нулём (у D3D11 очистка цели uint идёт через float: 2³² − 1 не представим, АРХ_GPU_ОС)
_IDS_TAIL = """
COLOR0 = uint4(tr.y + 1u, 0u, 0u, 0u);
COLOR1 = uint4(tr.z + 1u, 0u, 0u, 0u);
COLOR2 = uint4((tr.w >> 8u) + 1u, 0u, 0u, 0u);
"""


def _ids_shader(fields):
    return Shader("raster", name="native_ids", outputs=["uint4", "uint4", "uint4"], vs=_VS, functions=_FUNCS,
                  fs=_GEOM + _PRELUDE.replace("@FIELDS@", fields) + _IDS_TAIL, **_COMMON)


def _data_shader(fields, progs_body=""):
    """Шейдер данных; лучи AO — тем же обходом BVH, что тени (заслон — любой треугольник, кроме «никогда»)."""
    tail = _tok(_DATA_TAIL, TRACE=_trace("aoc_", "lda", "rays.x", "8u"), AOS1=2 * AO_SALT + 1, AOS2=2 * AO_SALT + 2,
                A1=repr(R2_A1), A2=repr(R2_A2)).replace("@OPAC@", _OPAC.replace("@PROGS@", progs_body))
    return Shader("raster", name="native_data", outputs=["float4", "float4", "float4", "float4"], vs=_VS,
                  functions=_FUNCS, fs=_GEOM + "float3 nn_data = nn;\n" + _PRELUDE.replace("@FIELDS@", fields)
                  + tail, **_COMMON)


DATA = _data_shader(_NOFIELDS)


def _ray_light(L):
    """Тень лампы — лучами по BVH (АРХ §6г): мягкие источники и солнце с угловым размером (не hard);
    дельта — картами (§6в)."""
    return bool(L.shadows) and (not L.delta or (L.kind == LK_DIR and L.spread > 0.0 and not L.hard))


def _bvh_rows(bvh, h):
    """BVH → строки float4 в прямом порядке (3 на узел: min и «дальше», max, лист: начало, число, флаг) и
    перестановка треугольников листьев (АРХ §6г)."""
    nodes = bvh.node_tuples()
    if not nodes or bvh.tri_count == 0:
        return [], []
    order = []
    esc = {}
    stack = [(0, 0)]
    while stack:
        if not len(order) & 4095:
            h.stress()
        k, ph = stack.pop()
        if ph:
            esc[k] = len(order)
            continue
        order.append(k)
        stack.append((k, 1))
        if nodes[k][6] != -1:
            stack.append((nodes[k][7], 0))
            stack.append((nodes[k][6], 0))
    rows = []
    for k in order:
        x0, y0, z0, x1, y1, z1, left, _r, st, ct = nodes[k]
        leaf = left == -1
        rows += [_f4(x0, y0, z0, float(esc[k])), _f4(x1, y1, z1, 0.0),
                 _f4(float(st) if leaf else 0.0, float(ct) if leaf else 0.0, 1.0 if leaf else 0.0, 0.0)]
    return rows, list(bvh.perm)


def _light_rows(pkg, notes, per=None, sky_field=None):
    """Строки ламп (float4 × LSTRIDE): поля записи лампы и номера её карт теней (−1 — нет); грани
    куба точечной и площадной — в порядке `native_shadows.CUBE`. Строка 6 — нормаль излучения и
    номер лампы в пакете (зерно выборки, как у CPU), 7 — цвет площадной; у неба-поля — (база констант в
    `mtab`, 0, 0, номер программы неба) от `sky_field(поле)`."""
    rows = []
    masks = []
    etab = []
    n = 0
    per = per or {}
    nodes = len(pkg.nodes)
    words = max(1, (nodes + 31) // 32)
    for li, L in enumerate(pkg.lights):
        lb = -1.0
        if L.only is not None or L.skip is not None:
            bits = [0] * words
            for ni in range(nodes):
                if L.affects(ni):
                    bits[ni // 32] |= 1 << (ni % 32)
            lb = float(len(masks))
            masks += bits
        ray = _ray_light(L)
        link = _f4(lb, 1.0 if ray else 0.0, 1.0 if (ray and L.hard) else 0.0,
                   math.cos(L.spread) if L.kind == LK_DIR else 0.0)
        mi = [float(x) for x in per.get(li, ())] + [-1.0] * 6
        if isinstance(L, EmissiveRecord):
            base = len(etab) // 2
            prev = 0.0
            for i, t in enumerate(L.tris):
                e = L._emit(t, 1.0 / 3.0, 1.0 / 3.0)
                etab += [_f4(L.cdf[i], L.area[i], 1.0 if L.two[i] else 0.0, float(t)), _f4(e[0], e[1], e[2], 0.0)]
            lo, hi = [min(pkg.wp[t * 9 + k + 3 * c] for t in L.tris for c in range(3)) for k in range(3)], \
                     [max(pkg.wp[t * 9 + k + 3 * c] for t in L.tris for c in range(3)) for k in range(3)]
            size = math.sqrt(sum((hi[k] - lo[k]) ** 2 for k in range(3)))
            if len(L.tris) > SELF_TRIS:
                notes.add("ray to an emissive mesh (MIS, mirror) — over the first %d triangles" % SELF_TRIS)
            rows += [_f4(4.0, L.x, L.y, L.z),
                     _f4(float(base), float(len(L.tris)), 0.0, 0.0),
                     _f4(L.eps, 0, 0, 0),
                     _f4(0, 0, 0, 0), _f4(*mi[0:4]), _f4(mi[4], mi[5], 0.0, float(L.samples)),
                     _f4(0, 0, 0, float(li)), _f4(0, 0, 0, 0.0 if L.hard else size), link,
                     _f4(1.0 if L.shadows else 0.0, 0, 0, 0)]
            if any(cm.levels[cm.outputs["emission"]] > FACE for cm in pkg.materials):
                notes.add("emission field on emissive meshes — the value at the triangle center")
            n += 1
            continue
        if isinstance(L, SkyRecord):                   # небо: константа или поле по направлению (программа неба)
            l7 = _f4(L.r, L.g, L.b, 0.0)
            if L.field is not None:
                base, idx = sky_field(L.field)
                l7 = _f4(float(base), 0.0, 0.0, float(idx))
            rows += [_f4(5.0, 0, 0, 0), _f4(0, 0, 0, 0), _f4(0, 0, 0, 0), _f4(0, 0, 0, 0), _f4(*mi[0:4]),
                     _f4(mi[4], mi[5], 0.0, float(L.samples)), _f4(0, 0, 0, float(li)), l7, link,
                     _f4(1.0 if L.shadows else 0.0, 0, 0, 0)]
            n += 1
            continue
        if not L.delta:
            if L.kind != LK_AREA:
                notes.add("light %s — not on the device (does not illuminate)" % type(L).__name__)
                continue
            shape = {"rect": 0.0, "disk": 1.0, "sphere": 2.0}[L.shape]
            rows += [_f4(3.0, L.x, L.y, L.z), _f4(0.0, 0.0, 0.0, shape), _f4(L.ax, L.ay, L.az, L.area),
                     _f4(L.vx, L.vy, L.vz, L.radius), _f4(*mi[0:4]),
                     _f4(mi[4], mi[5], 1.0 if L.two_sided else 0.0, float(L.samples)),
                     _f4(L.ex, L.ey, L.ez, float(li)),
                     _f4(L.r, L.g, L.b, 0.0 if L.hard else ((2.0 * L.radius) if L.shape == "sphere" else math.sqrt(L.area))),
                     link, _f4(1.0 if L.shadows else 0.0, 0, 0, 0)]
            n += 1
            continue
        kind = {LK_DIR: 0.0, LK_POINT: 1.0, LK_SPOT: 2.0}.get(L.kind)
        if kind is None:
            continue
        beam = -1.0 if L.beam_r2 == float("inf") else L.beam_r2
        rows += [_f4(kind, L.x, L.y, L.z), _f4(L.r, L.g, L.b, L.cos_outer),
                 _f4(L.ax, L.ay, L.az, L.inv_soft), _f4(beam, L.ox, L.oy, L.oz),
                 _f4(*mi[0:4]), _f4(mi[4], mi[5], 0.0, float(L.samples) if ray else 1.0), _f4(0.0, 0.0, 0.0, float(li)),
                 _f4(0, 0, 0, 2.0 * math.tan(L.spread) if (L.kind == LK_DIR and L.spread > 0.0 and not L.hard) else 0.0),
                 link, _f4(1.0 if L.shadows else 0.0, 0, 0, 0)]
        n += 1
    if not rows:
        rows = [_f4(0, 0, 0, 0)] * LSTRIDE
    return b"".join(rows), n, _array.array("I", masks or [0]).tobytes(), b"".join(etab) or _f4(0, 0, 0, 0)


#: строки картинок текстур по объекту картинки (раз на картинку, не на кадр; старейшая уходит)
_IMAGES = {}


def _image_bytes(tx, h):
    key = id(tx.image)
    got = _IMAGES.get(key)
    if got is None or got[0] is not tx.image or got[1] != (tx.colorspace, len(tx.mips)):
        if len(_IMAGES) >= 16:
            del _IMAGES[next(iter(_IMAGES))]
        got = _IMAGES[key] = (tx.image, (tx.colorspace, len(tx.mips)), _NF._image_rows(tx, h))
    return got[2]


#: пары шейдеров цвета и света по тексту полей кадра (новый текст — новая пара; старейшая уходит)
_PAIRS = {}


def _shaders(fields, body="", sky=""):
    key = (fields, body, sky)
    got = _PAIRS.get(key)
    if got is None:
        if len(_PAIRS) >= 8:
            del _PAIRS[next(iter(_PAIRS))]
        got = _PAIRS[key] = ((_shade_pair(fields, body, sky) + (_data_shader(fields, body),) if key != (_NOFIELDS, "", "")
                              else (COLOR, LIGHT, DATA)) + (_glassi_shader(fields), _ids_shader(fields)))
    return got


def _soup(pkg, h, tri_stack):
    """Углы и нормали углов float4, данные треугольников uint4 — из пакета (АРХ §6а п.1)."""
    n = pkg.count
    h.stress()
    h.stress_amount(n / 64.0)
    wp = pkg.wp; wn = pkg.wn
    pos = _array.array("f", bytes(16 * 3 * n))
    nrm = _array.array("f", bytes(16 * 3 * n))
    for c in range(3):
        pos[c::4] = _array.array("f", wp[c::3])
        nrm[c::4] = _array.array("f", wn[c::3])
    pos[3::4] = _array.array("f", [1.0]) * (3 * n)
    tri = _array.array("I", bytes(16 * n))
    tri[0::4] = tri_stack
    tri[1::4] = _array.array("I", pkg.tri_face)
    tri[2::4] = _array.array("I", pkg.tri_node)
    # флаги (АРХ §6г, §6е): бит 1 — не отбрасывает тень, бит 2 — не принимает, бит 3 — материал «никогда»,
    # бит 4 — прозрачный (MASK/BLEND): луч тени спрашивает проницаемость
    nc = pkg.no_cast or ()
    nr = pkg.no_receive or ()
    glass = pkg.glass == "presence"
    never = [(8 if _cut_kind(cm)[0] == _CUT_NEVER else 0)
             | (16 if cm.alpha_mode != "OPAQUE" or (glass and getattr(cm, "may_transmit", False)) else 0)
             for cm in pkg.materials]
    if nc or nr or any(never) or len(pkg.materials) > 1:   # бит 8+ — номер материала (элемент `material`)
        tn = pkg.tri_node; tm = pkg.tri_mat
        for t in range(n):
            if not t & 4095:
                h.stress()
            ni = tn[t]
            tri[4 * t + 3] = (2 if ni in nc else 0) | (4 if ni in nr else 0) | never[tm[t]] | (tm[t] << 8)
    return pos.tobytes(), nrm.tobytes(), tri.tobytes()


#: режим сведения `REDUCE` по фильтру элемента
_REDUCE_MODE = {MEAN: 0, MIN: 1, NEAREST: 2}


def _fill(fb, name, comps, raw, first=0, into=0, stride=None, rect=None, src=None, typ="f", sch=4):
    """Плоскость элемента ← прочитанная цель (строки сверху вниз, `sch` каналов `typ` на пиксель): `comps`
    каналов с `first` — в компоненты элемента с `into` (у элемента `stride` компонент, по умолчанию `comps`).
    `rect` (x0, y0, x1, y1) — пиксели кадра региона, `src` (x0, y0, ширина) — где лежит прочитанное (регион
    с полем, АРХ §6и); без них — весь кадр."""
    plane = fb.planes.get(name)
    if plane is None:
        return
    a = _array.array(typ)
    itemsize = a.itemsize
    if rect is None:
        required = fb.width * fb.height * sch * itemsize
    else:
        x0, y0, x1, y1 = rect
        sx0, sy0, sw = src
        required = ((y1 - 1 - sy0) * sw + x1 - sx0) * sch * itemsize
    if len(raw) < required or len(raw) % (sch * itemsize) or (rect is None and len(raw) != required):
        raise GpuLostError('native readback: truncated or invalid texture bytes for %s' % name)
    a.frombytes(raw)
    st = stride or comps
    conv = (lambda v: v) if a.typecode == plane.typecode else (lambda v: _array.array(plane.typecode, v))
    if rect is None:
        for c in range(comps):
            plane[into + c::st] = conv(a[first + c::sch])
        return
    x0, y0, x1, y1 = rect
    sx0, sy0, sw = src
    W = fb.width
    nx = x1 - x0
    for y in range(y0, y1):
        d0 = (y * W + x0) * st
        s0 = ((y - sy0) * sw + (x0 - sx0)) * sch
        for c in range(comps):
            plane[d0 + into + c:d0 + nx * st:st] = conv(a[s0 + first + c:s0 + nx * sch:sch])


class FastNativeAcceleratedRenderer(Renderer):
    """Растр на видеокарте (`АРХ_РЕНДЕР_GPU.md`): Windows — Direct3D 11 (видеокарта → WARP), Linux —
    OpenGL 4.3 (драйвер → llvmpipe), macOS — Metal. Интерфейс тот же, что у растров; выход — тот же
    `RenderResult`, постпроцесс и манифест — общие. По умолчанию при отказе устройства — сканлайн с
    `GpuFallbackWarning`. При `scanline_fallback=False` отказ возвращается вызывающему, а подозрительный
    результат остаётся кадром GPU с `GpuReadbackWarning`.
    На устройстве — все элементы растра (стопка материала, поля, картинки, тени картами и лучами, MIS, небо,
    прозрачность, стекло экранным преломлением, Matte/Shadow, id и разметка, оверлеи и рёбра, AO, ключи
    вершин, свет по лампам); нелинейные камеры — кубом, линза — накоплением; кадр — регионами по потолку
    памяти GPU. Что приближено — одним `GpuApproxWarning` на кадр."""
    name = "native"
    shades = True

    def __init__(self, reflect_environment=True, *, scanline_fallback=True):
        super().__init__(reflect_environment=reflect_environment)
        self._scanline_fallback = scanline_fallback
        self._batch_depth = 0
        self._fallback_reason = None

    @contextlib.contextmanager
    def batch(self):
        """Remember a confirmed failure for this operation only; nested scopes share it."""
        self._batch_depth += 1
        try:
            yield self
        finally:
            self._batch_depth -= 1
            if not self._batch_depth:
                self._fallback_reason = None

    def element_support(self, name):
        st = SUPPORT.get(name)
        if st is not None:
            return st
        # семейства (`light.<имя>`, `vertex.<ключ>`, `face.<ключ>`, `overlay.<слой>`) — ответ растра (АРХ §6з)
        return raster_support(name)

    def _render_frame(self, scene, camera_node, width, height, want_normal=False, **kw):
        fb, _ = self._render_frame_and_engine(scene, camera_node, width, height, want_normal=want_normal, **kw)
        return fb

    def _render_frame_and_engine(self, scene, camera_node, width, height, want_normal=False, **kw):
        """Маршрут кадра — как у растров (АРХ_СВЕТ_КАМЕРЫ §4.1, `render/cube.py`): нелинейная камера — кубом из 6
        проходов на устройстве, глубина резкости — накоплением проходов по линзе; иначе — один проход. Устройство —
        одно на все проходы; при включённом резерве отказ устройства переводит весь кадр на сканлайн."""
        cam = resolve_camera(scene, camera_node, kw.get("aspect") or width / float(height))
        # канон §5: пугаемся до действия — нижняя оценка цены кадра (пиксели, без сэмплов и целей; полная —
        # в `_regions`) ДО открытия устройства: запуск процесса GPU — секунды, абсурдный кадр гибнет раньше
        h = scene._active_h if scene._active_h is not None else scene.h
        h.stress()
        h.stress_amount(width * height / 256.0)
        if self._fallback_reason is not None:
            return self._scanline(scene, camera_node, width, height, want_normal, kw), ProjectionRenderer.name
        dev, why, suspicion = None, None, None
        notes = set()

        def one(scene_, node, w, h_, want_normal=False, **pkw):
            fb_ = _native_frame(dev, scene_, node, w, h_, want_normal, notes=notes,
                                confirm_suspicion=self._scanline_fallback, **pkw)
            if isinstance(fb_, str):
                raise _NotOnDevice(fb_)
            return fb_
        try:
            dev = gpu_open()
            if dev is None:
                raise _NotOnDevice("there is no GPU and no software fallback of the GPU OS layer")
            if not cam.payload.linear:
                fb = render_cube(one, scene, cam, width, height, want_normal, kw)
            elif getattr(cam.payload, "dof", False):
                fb = render_dof_stack(one, scene, cam, width, height, want_normal, kw)
            else:
                fb = one(scene, cam, width, height, want_normal=want_normal, **kw)
        except _NotOnDevice as e:
            if not self._scanline_fallback:
                raise GpuExecutionError(str(e)) from e
            why = str(e)
        except (GpuLostError, GpuExecutionError) as e:
            if not self._scanline_fallback:
                raise
            why = "GPU execution failed: %s" % e
        except SuspiciousFrame as e:
            suspicion = e.check
        finally:
            if dev is not None:
                dev.close()
        # Device and temporary native buffers are released before reserving software resources.
        if why is not None:
            self._failure(why)
            return self._scanline(scene, camera_node, width, height, want_normal, kw), ProjectionRenderer.name
        if suspicion is not None:
            fb = self._scanline(scene, camera_node, width, height, want_normal, kw)
            try:
                check = inspect_frame(fb, h, original=True)
                if suspicion.differs(check):
                    self._failure('%s; scanline confirmation differs' % suspicion.reason)
            except BaseException:
                fb.close_shm()
                raise
            # Legitimately uniform/dark/empty: software agrees, no false device-failure warning.
            # Reuse the single software confirmation instead of rendering a third time.
            return fb, ProjectionRenderer.name
        if notes:
            _warnings.warn(GpuApproxWarning("FastNativeAccelerated: approximated — " + "; ".join(sorted(notes))),
                           stacklevel=3)
        return fb, "native_software" if dev.software else self.name

    def _failure(self, why):
        if self._batch_depth:
            self._fallback_reason = why
        _warnings.warn(GpuFallbackWarning("FastNativeAccelerated: %s — frame by the scanline renderer" % why), stacklevel=3)

    def _scanline(self, scene, camera_node, width, height, want_normal, kw):
        return ProjectionRenderer()._render_frame(scene, camera_node, width, height, want_normal=want_normal, **kw)


def _native_frame(dev, scene, camera_node, width, height, want_normal=False, background=None, ambient=None,
                  aspect=None, shading="phong", luma=False, exposure=None, ev100=None, tonemap="neutral",
                  overrides=None, elements=(), samples=1, post=(), shadows=None, lighting=None, glass=None,
                  workers=1, tile=64, aa=None, image_edges=None, image_edge_color=(0.0, 0.0, 0.0),
                  image_depth_rel=0.02, image_normal_cos=0.6, progress=None, emission_lights=True, overlays=(),
                  point_size=1, line_mode="adaptive", line_width=1.0, line_z_test=True, wu_threshold=100000,
                  edges=None, edge_color=(0.0, 0.0, 0.0), edge_width=1.0, edge_z_test=True, edge_bias_px=0.75,
                  edge_hard_angle=30.0, edge_vis_filter=False, mesh_pass="shaded", ao_radius=None, ao_samples=16,
                  notes=None, reflect_environment=True, confirm_suspicion=True, **rest):
    """Кадр на устройстве слоя → кадр с плоскостями элементов и планом цепочки (как у `_mesh_pass`)."""
    ignored = sorted(k for k, v in rest.items() if v not in (None, False, (), [], 0))
    if shading not in FREQS:
        raise MalformedError("shading: %s" % "|".join(FREQS))
    check_tonemap(tonemap)
    check_shadows(shadows)
    lighting = check_lighting(lighting)
    glass = glass_mode(glass, "presence")
    if not isinstance(samples, int) or isinstance(samples, bool) or not 1 <= samples <= 16:
        raise MalformedError("samples: an integer 1…16")
    _check_pass("phong", mesh_pass, edges, image_edges)
    # оверлеи (АРХ §6ж): генераторы те же, что у сканлайна; их постпроцессоры — первыми в цепочке, слои — элементы
    gens = legacy_overlays(point_size=point_size, line_mode=line_mode, line_width=line_width,
                           line_z_test=line_z_test, wu_threshold=wu_threshold, edges=edges, edge_color=edge_color,
                           edge_width=edge_width, edge_z_test=edge_z_test, edge_bias_px=edge_bias_px,
                           edge_hard_angle=edge_hard_angle, edge_vis_filter=edge_vis_filter,
                           image_depth_rel=image_depth_rel) + list(overlays)
    chain = [pp for g in gens for pp in g.post()] + legacy_chain(image_edges, image_edge_color, image_depth_rel,
                                                                 image_normal_cos, aa)
    chain.extend(post)
    layers = [n for g in gens for n in g.layers()]
    elements = tuple(elements) + tuple(n for n in dict.fromkeys(layers) if n not in elements)
    h = scene.h
    notes = set() if notes is None else notes
    if ignored:
        notes.add("parameters without effect at stage F2: %s" % ", ".join(ignored))
    if shading == "gouraud":
        notes.add("shading='gouraud' — as phong")
    env, bg = _resolve_env_bg(scene, ambient, background)
    cam_node = resolve_camera(scene, camera_node, aspect if aspect is not None else width / float(height))
    if not cam_node.payload.linear:
        raise UnsupportedError("FastNativeAccelerated, stage F2: a non-linear camera — stage F8 (by cube)")
    if exposure is None and ev100 is None:
        ev100 = cam_node.payload.ev100()
    ex = resolve_exposure(exposure, ev100)
    with TileRunner(1, None) as runner:
        pkg = build_render_package(scene, cam_node, aspect if aspect is not None else width / float(height),
                                   env, overrides, h, runner)
        attach_color_salts(pkg, scene)
        pkg.glass = glass
        pkg.miss = MissProgram.of(env, bg, h)
        attach_emission_lights(pkg, h, _bvh_build, runner, apply_lighting(pkg, lighting, env, h) and emission_lights)
        pkg.envchain = reflection_chain(env, pkg, reflect_environment, lighting, h)   # отражение окружения (E5)
        apply_shadow_mode(pkg, shadows, h)
        job = RenderJob()
        job.pkg = pkg; job.width = width; job.height = height; job.samples = samples
        job.request = None; job.kernel = None; job.overlay = None; job.shadow = None; job.view = None
        fb, plan = _mesh_pass(h, job, runner, "off", width, height, clear_of(bg), tile, want_normal,
                              tuple(elements), exposure, ev100, tonemap, luma, shading, chain, (), scene,
                              cam_node, None)
        later = sorted(e for e in fb.elements if not _native_name(e)
                       and not any(d.name == e for d in job.request.derived) and e not in layers)
        if later:
            fb.close_shm()
            return "elements of later stages: %s" % ", ".join(later)
        try:
            attach_ao(pkg, h, lambda: _bvh_from_package(pkg, h), tuple(fb.elements), chain, ao_radius, ao_samples,
                      width * height * min(samples, MAX_SAMPLES) ** 2)
            S_ = min(samples, MAX_SAMPLES)
            ov = prepare_overlays(gens, scene, cam_node, pkg.pv, width, height, S_, tile, h, runner)
            stages = _Stages(progress, 1)
            _draw(dev, fb, pkg, width, height, samples, ex, tonemap, luma, shading, notes, h, job.request, ov,
                  mesh_pass, stages)
            check = inspect_frame(fb, h, geometry=bool(len(pkg.tri_node)))
            if check.reason:
                if confirm_suspicion:
                    raise SuspiciousFrame(check)
                _warnings.warn(GpuReadbackWarning(f"GPU samples before postprocessing: {check.reason}"), stacklevel=3)
        except _MissOutside as e:
            fb.close_shm()
            return str(e)
        except BaseException:
            fb.close_shm()
            raise
        fb = _post_pass(h, runner, fb, plan, width, height, tile)
        stages.step()
        return fb


class _NotOnDevice(Exception):
    """Кадр (или проход куба/линзы) не рисуется на устройстве — весь кадр сканлайном (причина — текст)."""


class _Stages:
    """Ход кадра на устройстве (АРХ §1, ТЗ_ПРОГРЕСС): единица — проход (тени, цвет, свет, id, данные,
    постпроцесс); всего — известно до первого прохода."""
    __slots__ = ("watch", "done", "total")

    def __init__(self, watch, total):
        self.watch = watch
        self.done = 0
        self.total = total

    def step(self):
        self.done += 1
        if self.watch is not None and self.done <= self.total:
            self.watch.step(self.done, self.total, "stages")


#: сэмплов региона по стороне — не больше (АРХ §6и)
REGION_SIDE = 2048
#: поле региона (пиксели) у кадра со стеклом — экранное преломление видит соседей
REGION_MARGIN = 64


class _Scoped:
    """Ресурсы региона (АРХ §6и): текстуры и буферы, созданные через него, отпускаются разом после чтения."""
    __slots__ = ("dev", "made")

    def __init__(self, dev):
        self.dev = dev
        self.made = []

    def texture(self, *a, **kw):
        r = self.dev.texture(*a, **kw)
        self.made.append(r)
        return r

    def buffer(self, *a, **kw):
        r = self.dev.buffer(*a, **kw)
        self.made.append(r)
        return r

    def release(self, h):
        for r in reversed(self.made):
            r.release()
        self.made = []


def _region_targets(pkg, req, fb, miss, matte, glass, blend, want_data, want_ids, olist):
    """Оценка целей rgba32f региона на сэмпл (сверху: все цели региона живут до его чтения)."""
    groups = 0
    if any(nm in req for nm in ("beauty", "diffuse.direct", "environment", "specular.direct")):
        groups += 1
    if any(nm in req for nm in ("beauty.surface", "beauty.surface.m2", "shadow", "matte.shadow", "coverage.surface")):
        groups += 1
    groups += sum(1 for nm in req if nm.startswith("light."))
    nv = sum(-(-req[nm].comps // 3) for nm in req if nm.startswith("vertex."))
    ndg = max(1 if ("distance" in req or "ao" in req) else 0, -(-nv // 3))
    t = 6 + (2 if miss else 0) + (3 if matte else 0) + (3 if "backdrop" in req else 0) + \
        (19 if glass else 0) + (8 if blend else 0) + 4 * (want_data or olist is not None) + 4 * ndg + \
        (4 if want_ids else 0) + (3 * len(olist[2]) if olist is not None else 0) + \
        groups * (4 + (9 if glass else 0) + (8 if blend else 0)) + (4 if miss or matte else 0)
    return t


def _regions(width, height, S, targets, static, dev, glass, h):
    """Регионы кадра (АРХ §6и) и поле: сторона — из потолка памяти GPU за вычетом постоянного; цена всего кадра —
    до первой команды (мерой платы слоя). → ([(x0, y0, x1, y1)], поле в пикселях)."""
    h.stress()
    h.bits_cost(width * height * S * S, 40)
    work = width * height * S * S * targets / 256.0
    h.stress_amount(work)               # мерой платы слоя (АРХ_GPU_ОС §5); ×K программного — у сроков процесса GPU
    avail = gpu_limits()["max_bytes"] - static
    per_px = targets * 16 * S * S
    side = min(REGION_SIDE // S, int(math.sqrt(max(0, avail) / float(per_px))) if per_px else REGION_SIDE)
    if side >= width and side >= height:
        return [(0, 0, width, height)], 0
    margin = REGION_MARGIN if glass else 0
    side -= 2 * margin
    if side < 16:
        raise LimitExceededError(("FastNativeAccelerated: a frame region does not fit the GPU memory ceiling (%d bytes, constant %d, "
                                  "%d targets per sample) — refused before upload")
                                 % (gpu_limits()["max_bytes"], static, targets))
    return [(x, y, min(width, x + side), min(height, y + side)) for y in range(0, height, side)
            for x in range(0, width, side)], margin


class _MissOutside(Exception):
    """Поле промаха вне генератора полей — кадр сканлайном (причина — текст)."""


def _draw(dev, fb, pkg, width, height, samples, ex, tonemap, luma, shading, notes, h, req_obj=None, ov=None,
          mesh_pass="shaded", stages=None):
    """Проходы на устройстве и заполнение плоскостей кадра. `mesh_pass` — как у сканлайна: "off" — мешей нет (одни
    промахи и оверлеи), "depth" — меши только в глубину: цвет несёт очистку и оверлеи. `stages` — ход (`_Stages`):
    число проходов ставится здесь до первого, постпроцесс — последним у вызывающего."""
    stages = stages if stages is not None else _Stages(None, 1)
    req = fb.elements
    n = pkg.count if mesh_pass != "off" else 0
    mats, tri_stack, fs = _stacks(pkg, notes, h)
    if not mats:
        mats = [_f4(0, 0, 0, 0)] * MSTRIDE
    smaps, per = _SH.plan(pkg, notes)
    def sky_field(field):
        """Поле неба → программа по направлению (`DirectionPoint`: след нулевой) и константы — в конец `mtab`."""
        got = fs.sky_program(field)
        if got is None:
            raise _MissOutside("sky field outside the field generator")
        idx, consts = got
        base = len(mats)
        mats.extend(_f4(*_NF._const_row(v)) for v in consts)
        return base, idx
    lights, nl, lmask, etab = _light_rows(pkg, notes, per, sky_field)
    pv = pkg.pv
    tw = pkg.toward
    cons = {"pv0": pv[0:4], "pv1": pv[4:8], "pv2": pv[8:12], "pv3": pv[12:16],
            "cam": tuple(pkg.cam_pos) + (0.0 if tw is None else 1.0,),
            "toward": (tuple(tw) if tw is not None else (0.0, 0.0, 0.0)) + (0.0,),
            "env": tuple(pkg.env) + (0.0,), "disp": (ex, 0.0, 0.0, 0.0),
            "envr": (0.0, 0.0, 0.0, 0.0),
            "envm0": env_rows(pkg.axes)[0], "envm1": env_rows(pkg.axes)[1], "envm2": env_rows(pkg.axes)[2],
            "mode": (TONEMAPS[tonemap], 1 if shading == "flat" else 0, nl, 1 if luma else 0),
            "rgn": (1.0, 1.0, 0.0, 0.0)}
    S = min(samples, MAX_SAMPLES)
    pvi = _mat4_inverse(tuple(pv))
    for r in range(4):
        cons["pvi%d" % r] = tuple(pvi[r * 4:r * 4 + 4])
    bb = pkg.bbox
    diag = math.sqrt(sum((bb[k + 3] - bb[k]) ** 2 for k in range(3))) if all(math.isfinite(v) for v in bb) else 1.0
    cons["fsz"] = (float(width * S), float(height * S), max(diag, 1e-6), 0.0)
    col_clear = req["color"].clear if "color" in req else (0.0, 0.0, 0.0, 0.0)
    want_data = any(k in req for k in ("depth", "normal", "normal.geometric", "position"))
    olist = _ovl_lists(ov, S, h) if ov is not None else None
    want_light = any(nm in req for nm in ("beauty", "diffuse.direct", "environment", "specular.direct",
                                           "beauty.surface", "beauty.surface.m2", "shadow", "matte.shadow",
                                           "coverage.surface")) or any(nm.startswith("light.") for nm in req)
    want_ids = any(nm + "#id" in fb.planes for nm in ("face", "object", "material"))
    want_dg = any(nm in req for nm in ("distance", "ao")) or any(nm.startswith("vertex.") for nm in req)
    if n == 0 and pkg.miss is None and olist is None:
        return                                   # пустой кадр — очистка элементов уже в кадре
    pos, nrm, tri = _soup(pkg, h, tri_stack) if n else (None, None, None)
    if n == 0:                                   # только промахи: буферы геометрии — по строке-заглушке
        pos = nrm = _f4(0, 0, 0, 0)
        tri = bytes(16)
    smat = b"".join(b"".join(_f4(*M[r * 4:r * 4 + 4]) for r in range(4)) + _f4(*(tuple(ey) + (1.0 if orth else 0.0,)))
                    + _f4(*(tuple(fw) + (0.0,))) for M, _li, ey, fw, orth in smaps)
    # лучи теней мягких источников (АРХ §6г): BVH пакета — в aux, перестановка — в lmask; ε и far — как у CPU
    bvh_rows, perm = [], []
    eps = far = 0.0
    ao = getattr(pkg, "ao", None)
    if any(_ray_light(L) for L in pkg.lights) or ao is not None:
        bvh = _bvh_from_package(pkg, h)
        st_ = ShadowTest(bvh, pkg.bbox)
        eps, far = st_.eps, st_.far
        bvh_rows, perm = _bvh_rows(bvh, h)
    sm0 = len(etab) // 16
    bv0 = sm0 + len(smat) // 16
    pm0 = len(lmask) // 4
    # промахи (АРХ §22.6): программы фона и видимого окружения — до картинок (их тексели — тоже в aux)
    mprog = (0, 0, 0, 0)
    if pkg.miss is not None:
        mp = pkg.miss
        pb_ = fs.miss_program(mp.background, True) if mp.background is not None else 0
        pe_ = fs.miss_program(mp.environment, False) if mp.environment is not None else 0
        if pb_ is None or pe_ is None:
            raise _MissOutside("background field or visible environment outside the field generator")
        mprog = (pb_, pe_, 1 if mp.explicit_bg else 0, 0)
    aux = etab + smat + b"".join(bvh_rows)
    # картинки текстур полей (АРХ §6б F4): строки уровней и линейные тексели — в конце aux
    progs_text = list(fs.progs)
    miss_text = [t for t, _c in fs.mprogs]
    sky_text = list(fs.sprogs)
    for k, tx in enumerate(fs.textures):
        base = len(aux) // 16
        aux += _image_bytes(tx, h)
        progs_text = [t.replace("@T:%d@" % k, "%du" % base) for t in progs_text]
        miss_text = [t.replace("@T:%d@" % k, "%du" % base) for t in miss_text]
        sky_text = [t.replace("@T:%d@" % k, "%du" % base) for t in sky_text]
    # ключи вершин элементов `vertex.<ключ>` — каналами `attrs` после каналов полей (АРХ §6з)
    # (по 3 компоненты на канал: w цели — метка попадания для «ближайшего»)
    vkeys = [(nm, off, min(3, req[nm].comps - off)) for nm in req if nm.startswith("vertex.")
             for off in range(0, req[nm].comps, 3)]
    attrs = list(fs.attrs) + [("@el", nm[7:], off) for nm, off, _c in vkeys]
    sky_text = [t.replace("@FC@u", "fcb") for t in sky_text]
    color_sh, light_sh, data_sh, glassi_sh, ids_sh = _shaders(_fields_text(progs_text, attrs),
                                           _progs_body(progs_text, attrs) if progs_text else "",
                                           " else ".join("if (fp_ == %du) {\n%s\n}" % (k + 1, t)
                                                         for k, t in enumerate(sky_text)))
    # цепочка отражения окружения (E5): атлас уровней — в конце aux, геометрия уровней — константами
    atl = env_atlas(pkg.envchain, ENV_W0, h) if getattr(pkg, "envchain", None) is not None else None
    for k in range(ENV_LEVELS):
        cons["envl%d" % k] = (1.0, 1.0, 0.0, float(k))
    if atl is not None:
        aw, _ah, adata, geo = atl
        cons["envr"] = (1.0, float(pkg.envchain.strength), float(len(aux) // 16), float(aw))
        aux += adata.tobytes()
        for k, gq in enumerate(geo):
            cons["envl%d" % k] = gq
    lmask = lmask + _array.array("I", perm).tobytes()
    cons["rays"] = (ao.radius if ao is not None else 0.0, eps, far, float(ao.samples) if ao is not None else 0.0)
    cons["auxb"] = (sm0, bv0, len(bvh_rows) // 3, pm0)
    mtab = b"".join(mats)
    arow = _attr_rows(pkg, attrs, h)
    # постоянное на устройстве — до загрузки сверено с потолком памяти GPU (АРХ §6и)
    static = sum(len(b_) for b_ in (pos, nrm, tri, mtab, lights, lmask, aux, arow)) + \
        ((_SH.RES * _SH.RES * 4 * (len(smaps) + 1)) if smaps else 0) + \
        ((len(olist[0]) + len(olist[1])) if olist is not None else 0)
    if static > gpu_limits()["max_bytes"]:
        raise LimitExceededError(("FastNativeAccelerated: constant frame resources %d bytes exceed the GPU memory ceiling %d "
                                  "(geometry, tables, images, shadow maps) — refused before upload")
                                 % (static, gpu_limits()["max_bytes"]))
    blend = any(cm.alpha_mode == "BLEND" for cm in pkg.materials)
    glass = pkg.glass == "presence" and any(getattr(cm, "may_transmit", False) for cm in pkg.materials)
    matte = any(getattr(cm, "may_matte", False) for cm in pkg.materials)
    regs, margin = _regions(width, height, S, _region_targets(pkg, req, fb, pkg.miss is not None or matte, matte, glass,
                                                              blend, want_data, want_ids, olist), static, dev, glass, h)
    bufs = {"corners": dev.buffer(pos, h=h), "normals": dev.buffer(nrm, h=h), "tris": dev.buffer(tri, h=h),
            "mtab": dev.buffer(mtab, h=h), "lights": dev.buffer(lights, h=h),
            "lmask": dev.buffer(lmask, stride=4, h=h), "aux": dev.buffer(aux, h=h),
            "attrs": dev.buffer(arow, h=h)}
    # вырез MASK в картах теней — если в кадре есть прозрачные материалы (иначе — простой шейдер карты)
    cut_sh = _SH.SHADOW
    if any(cm.alpha_mode == "MASK" for cm in pkg.materials):
        cut_sh = _SH._shadow_shader(_OPAC.replace("@PROGS@", _progs_body(progs_text, attrs) if progs_text else ""),
                                   _FUNCS)
        if any(cm.alpha_mode == "BLEND" for cm in pkg.materials) and smaps:
            notes.add("BLEND in shadow maps of delta lights — a full blocker")
    if smaps and pkg.glass == "presence" and any(getattr(cm, "may_transmit", False) for cm in pkg.materials):
        notes.add("glass in shadow maps of delta lights — a full blocker")
    progs = {sh.name: dev.program(sh, h=h) for sh in (color_sh, light_sh, data_sh, REDUCE, cut_sh)}
    if glass:
        for sh in (glassi_sh, GLASSC):
            progs[sh.name] = dev.program(sh, h=h)
        notes.add("glass — screen-space refraction (one nearest glass; the back side — by thickness)")
    if blend:
        progs["native_oit"] = dev.program(OIT, h=h)
        oitc = {om: dev.buffer(OIT.pack_constants({"om": (om, 0, 0, 0)}), kind="constant", h=h) for om in (0, 1, 2, 3)}
        notes.add(("BLEND — OIT blending (weighted, order-independent); in data (depth, normal, position, distance, AO, "
                   "vertex keys) — opaque"))
    miss = None
    if pkg.miss is not None or matte:
        msh = _miss_shader(miss_text)
        rows_ = []
        for blk in range(2):
            fc = fs.mprogs[mprog[blk] - 1][1] if mprog[blk] else []
            rows_ += [_f4(*_NF._const_row(v)) for v in fc] + [_f4(0, 0, 0, 0)] * (_NF.MAX_CONSTS - len(fc))
        miss = [dev.program(msh, h=h), dev.buffer(b"".join(rows_), h=h), None, msh]
    # карты теней (АРХ §6в): по карте — проход глубины всей геометрии вида лампы
    dummy = dev.texture("r32f", 1, 1, data=_struct.pack("<f", 1.0), h=h)
    sms = [dummy] * _SH.MAX_MAPS
    if smaps:
        sdep = dev.texture("depth32f", _SH.RES, _SH.RES, target=True, h=h)
        for k, (M, _li, ey, fw, orth) in enumerate(smaps):
            st = dev.texture("r32f", _SH.RES, _SH.RES, target=True, h=h)
            scb = dev.buffer(cut_sh.pack_constants({"m0": M[0:4], "m1": M[4:8], "m2": M[8:12], "m3": M[12:16],
                                                        "eye": tuple(ey) + (1.0 if orth else 0.0,),
                                                        "fwd": tuple(fw) + (0.0,)}),
                             kind="constant", h=h)
            dev.draw(progs["native_shadow"], [st], depth=sdep, count=3 * n,
                     bind=dict({"corners": bufs["corners"], "tris": bufs["tris"], "constants": scb},
                               **({"mtab": bufs["mtab"], "attrs": bufs["attrs"], "aux": bufs["aux"]}
                                  if cut_sh is not _SH.SHADOW else {})),
                     clear=(3.0e38, 0.0, 0.0, 0.0),
                     clear_depth=1.0, depth_test=True, depth_write=True, h=h)
            sms[k] = st
    if smaps:
        stages.step()
    for k in range(_SH.MAX_MAPS):
        bufs["sm%d" % k] = sms[k]

    if samples > MAX_SAMPLES:
        notes.add("samples=%d — %d per axis (stage F2)" % (samples, MAX_SAMPLES))
    order = _order(S) + [0] * (16 - S * S)
    red = {}
    for mode in (0, 1, 2):
        red[mode] = dev.buffer(REDUCE.pack_constants({"red": (S, mode, 0, 0), "ord0": order[0:4], "ord1": order[4:8],
                                                      "ord2": order[8:12], "ord3": order[12:16]}),
                               kind="constant", h=h)
    inf = float("inf")

    def region(rd, x0, y0, x1, y1, ex0, ey0, ex1, ey1):
        """Все проходы региона: цели — на пиксели [ex0, ex1) × [ey0, ey1) (с полем), в кадр — [x0, x1) × [y0, y1)."""
        ew, eh = ex1 - ex0, ey1 - ey0
        WS, HS = ew * S, eh * S
        org = (float(ex0 * S), float(ey0 * S), float(WS), float(HS))
        gw, gh = float(width * S), float(height * S)
        cr = dict(cons, org=org, rgn=(gw / WS, gh / HS, (gw - 2.0 * org[0]) / WS - 1.0, 1.0 - gh / HS + 2.0 * org[1] / HS))

        def fill(name, comps, raw, first=0, into=0, stride=None, typ="f", sch=4):
            _fill(fb, name, comps, raw, first, into, stride, (x0, y0, x1, y1), (ex0, ey0, ew), typ, sch)

        def gcb(om):
            return rd.buffer(GLASSC.pack_constants(dict({k: cons[k] for k in ("pv0", "pv1", "pv2", "pv3", "fsz")},
                                                        om=(om, 0, 0, 0), org=org)), kind="constant", h=h)

        def mcb(mm):
            return rd.buffer(miss[3].pack_constants(dict(
                {k: cons[k] for k in ("pvi0", "pvi1", "pvi2", "pvi3", "fsz", "disp", "mode")},
                mprog=mprog[:3] + (mm,), clr=tuple(col_clear), org=org)), kind="constant", h=h)

        cb = {sh.name: rd.buffer(sh.pack_constants(cr), kind="constant", h=h) for sh in (color_sh, data_sh)}
        cbo = {sh.name: rd.buffer(sh.pack_constants(dict(cr, opass=(1, 0, 0, 0))), kind="constant", h=h)
               for sh in (color_sh,)} if blend else {}
        cbg = {sh.name: rd.buffer(sh.pack_constants(dict(cr, opass=(2 if sh is not data_sh else 3, 0, 0, 0))),
                                   kind="constant", h=h) for sh in (color_sh, data_sh, glassi_sh)} if glass else {}

        def depth_copy(src):
            d = rd.texture("depth32f", WS, HS, target=True, h=h)
            dev.copy(src, d, h=h)
            return d

        def glass_layer(prog, dep_, cbuf=None):
            """Лица стекла (ближайшие, за непрозрачным — нет) в 4 цели прохода."""
            lay = [rd.texture("rgba32f", WS, HS, target=True, h=h) for _ in range(4)]
            dev.draw(progs[prog], lay, depth=depth_copy(dep_), count=3 * n,
                     bind=dict(bufs, constants=cbuf if cbuf is not None else cbg[prog]),
                     clear=[(0.0, 0.0, 0.0, 0.0)] * 4, depth_test=True, depth_write=True, h=h)
            return lay

        if matte:
            progs["native_matte"] = dev.program(MATTEC, h=h)
            mtc = {om: rd.buffer(MATTEC.pack_constants({"om": (om, 0, 0, 0), "disp": cons["disp"], "mode": cons["mode"]}),
                                  kind="constant", h=h) for om in range(4)}

        def matte_mix(info, post, om):
            out_ = rd.texture("rgba32f", WS, HS, target=True, h=h)
            dev.draw(progs["native_matte"], [out_], count=3,
                     bind={"info": info, "post": post, "sc": pre[3], "mark": pre[2], "constants": mtc[om]}, h=h)
            return out_

        def glass_mix(base, layer, om):
            out_ = rd.texture("rgba32f", WS, HS, target=True, h=h)
            dev.draw(progs["native_glassc"], [out_], count=3,
                     bind={"base": base, "layer": layer, "i0": ginfo[0], "i1": ginfo[1], "i2": ginfo[2],
                           "i3": ginfo[3], "back": gback, "constants": gcb(om)}, h=h)
            return out_

        def oit(prog, base, dep_, cbuf=None):
            """Проход BLEND в накопители (сложение, глубина непрозрачного без записи) и сведение по целям."""
            acc = [rd.texture("rgba32f", WS, HS, target=True, h=h) for _ in range(4)]
            dev.draw(progs[prog], acc, depth=dep_, count=3 * n,
                     bind=dict(bufs, constants=cbuf if cbuf is not None else cbo[prog]),
                     clear=[(0.0, 0.0, 0.0, 0.0)] * 4, depth_test=True, depth_write=False, blend="add", h=h)
            return acc

        def oit_mix(base, acc, wsum, rev, om):
            out_ = rd.texture("rgba32f", WS, HS, target=True, h=h)
            dev.draw(progs["native_oit"], [out_], count=3, bind={"base": base, "acc": acc, "wsum": wsum, "rev": rev,
                                                                 "constants": oitc[om]}, h=h)
            return out_
        out = rd.texture("rgba32f", ew, eh, target=True, h=h)

        def reduce_read(src, mode):
            """Сэмплы → пиксели фильтром элемента (на устройстве) → байты rgba32f строками сверху вниз."""
            dev.draw(progs["native_reduce"], [out], count=3, bind={"src": src, "constants": red[mode]}, h=h)
            return dev.read(out, h=h)

        # проход цвета: сэмплы сеткой s×s (как у CPU), затенение и отображение на сэмпл
        tgt = [rd.texture("rgba32f", WS, HS, target=True, h=h) for _ in range(4)]
        dep = rd.texture("depth32f", WS, HS, target=True, h=h)
        dev.draw(progs["native_color"], tgt, depth=dep, count=3 * n, bind=dict(bufs, constants=cb["native_color"]),
                 clear=[tuple(col_clear)] + [(0.0, 0.0, 0.0, 0.0)] * 3, clear_depth=1.0,
                 depth_test=True, depth_write=True, h=h)
        pre = list(tgt)
        if miss is not None:                        # промахи цвета: фон / окружение поверх очистки
            mt = [rd.texture("rgba32f", WS, HS, target=True, h=h) for _ in range(2)]
            dev.draw(miss[0], mt, count=3, bind={"mtab": miss[1], "aux": bufs["aux"], "t0": tgt[0], "t1": tgt[1],
                                                 "cov": tgt[2], "constants": mcb(0)}, h=h)
            tgt[0] = mt[0]
        if matte:                                   # Matte/Shadow поверх промаха
            tgt[0] = matte_mix(pre[0], tgt[0], 0)
            tgt[3] = matte_mix(pre[3], pre[3], 3)
        bd = None
        if "backdrop" in fb.planes:                 # отображённый цвет только промахов и Matte (попадание — ноль)
            bd = rd.texture("rgba32f", WS, HS, target=True, h=h)
            dev.draw(dev.program(BACKDROP, h=h), [bd], count=3, bind={"col": tgt[0], "mark": pre[2]}, h=h)
        ginfo = gback = None
        if glass:                                   # стекло: лица, изнанки (толщина), слой стекла и сведение
            ginfo = glass_layer("native_glassi", dep)
            gback = glass_layer("native_data", dep)[3]
            lay = glass_layer("native_color", dep)
            tgt = [glass_mix(tgt[0], lay[0], 1), glass_mix(tgt[1], lay[1], 1), glass_mix(tgt[2], lay[2], 2),
                   glass_mix(tgt[3], lay[3], 0)]
            if bd is not None:
                bd = glass_mix(bd, lay[0], 3)
        rev = None
        if blend:                                   # прозрачное BLEND поверх непрозрачного и промахов
            ac = oit("native_color", tgt, dep, None)
            rev = ac[1]
            tgt = [oit_mix(tgt[0], ac[0], ac[0], rev, 1), oit_mix(tgt[1], ac[1], ac[0], rev, 1),
                   oit_mix(tgt[2], ac[2], ac[0], rev, 2), oit_mix(tgt[3], ac[3], ac[0], rev, 0)]
            if bd is not None:
                bd = oit_mix(bd, ac[0], ac[0], rev, 3)
        if mesh_pass == "depth":                   # цвет без записи мешей и промахов: очистка (+ оверлеи ниже)
            tgt[0] = rd.texture("rgba32f", WS, HS, target=True, h=h)
            dev.draw(progs["native_reduce"], [tgt[0]], count=0, bind={"src": dummy, "constants": red[0]},
                     clear=tuple(col_clear), h=h)
        dt = None
        if want_data or olist is not None:
            dt = [rd.texture("rgba32f", WS, HS, target=True, h=h) for _ in range(4)]
            dev.draw(progs["native_data"], dt, depth=dep, count=3 * n, bind=dict(bufs, constants=cb["native_data"]),
                     clear=[(inf, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 0.0)],
                     clear_depth=1.0, depth_test=True, depth_write=True, h=h)
        if olist is not None:                       # оверлеи (АРХ §6ж): цикл тайла CPU в каждом сэмпле, по цели — проход
            pbytes, tlb, otg, ots, otx = olist
            prog_o = dev.program(OVL, h=h)
            ob = {"prim": opb[0], "tl": opb[1], "zt": dt[0]}
            for k, t in enumerate(otg):
                if t == "color":
                    src = tgt[0]
                else:
                    src = rd.texture("rgba32f", WS, HS, target=True, h=h)
                    dev.draw(progs["native_reduce"], [src], count=0, bind={"src": dummy, "constants": red[0]},
                             clear=tuple(req[t].clear), h=h)
                oc = rd.buffer(OVL.pack_constants({"ovl": (float(k), 0.0, float(ots), float(otx)), "org": org}),
                               kind="constant", h=h)
                res = [rd.texture("rgba32f", WS, HS, target=True, h=h) for _ in range(2)]
                dev.draw(prog_o, res, count=3, bind=dict(ob, base=src, constants=oc), h=h)
                if t == "color":
                    tgt[0] = res[0]
                elif t in fb.planes:
                    fill(t, 4, reduce_read(res[0], 0))
                zdep = res[1]
            dt[0] = zdep                            # глубина элемента — с записями оверлеев (как хранилище CPU)
        # читается только то, у чего в кадре есть плоскость (чтение — главная цена кадра)
        if "color" in fb.planes:
            fill("color", 4, reduce_read(tgt[0], 0))
        if "albedo" in fb.planes:
            fill("albedo", 3, reduce_read(tgt[1], 0))
        if "emission" in fb.planes:
            fill("emission", 3, reduce_read(tgt[3], 0))
        if "alpha" in fb.planes or "coverage" in fb.planes:
            raw = reduce_read(tgt[2], 0)
            fill("alpha", 1, raw, 0)
            fill("coverage", 1, raw, 1)
        if bd is not None:
            fill("backdrop", 4, reduce_read(bd, 0))
        lcb = {}

        def light_set(grp, k=0):
            """Проход света группы `grp` (лампа `k` — с 1, 0 — все) и сведения: промахи и Matte — у группы 0."""
            def cbuf(op):
                if (op, grp, k) not in lcb:
                    lcb[(op, grp, k)] = rd.buffer(light_sh.pack_constants(dict(cr, opass=(op, 0, 0, 0),
                                                                                 lsel=(k, grp, 0, 0))),
                                                   kind="constant", h=h)
                return lcb[(op, grp, k)]
            lt = [rd.texture("rgba32f", WS, HS, target=True, h=h) for _ in range(4)]
            dev.draw(progs["native_light"], lt, depth=dep, count=3 * n, bind=dict(bufs, constants=cbuf(0)),
                     clear=[(0.0, 0.0, 0.0, 0.0)] * 4, clear_depth=1.0, depth_test=True, depth_write=True, h=h)
            lpre = list(lt)
            if grp == 0 and miss is not None:       # видимое окружение — в beauty и environment промахов
                mt = [rd.texture("rgba32f", WS, HS, target=True, h=h) for _ in range(2)]
                dev.draw(miss[0], mt, count=3, bind={"mtab": miss[1], "aux": bufs["aux"], "t0": lt[0], "t1": lt[2],
                                                     "cov": pre[2], "constants": mcb(1)}, h=h)
                lt[0], lt[2] = mt
            if grp == 0 and matte:
                lt[0] = matte_mix(lpre[0], lt[0], 1)
                lt[2] = matte_mix(lpre[2], lt[2], 2)
            if glass:
                lay = glass_layer("native_light", dep, cbuf(2))
                lt = [glass_mix(lt[i], lay[i], 0) for i in range(4)]
            if blend:
                la = oit("native_light", lt, dep, cbuf(1))
                lt = [oit_mix(lt[i], la[i], la[0], rev, 0) for i in range(4)]
            return lt
        stages.step()
        lights_els = (("beauty", 3), ("diffuse.direct", 3), ("environment", 3), ("specular.direct", 3))
        if any(nm in fb.planes for nm, _c in lights_els):
            for t, (nm, c) in zip(light_set(0), lights_els):
                if nm in fb.planes:
                    fill(nm, c, reduce_read(t, 0))
        surf_els = ("beauty.surface", "beauty.surface.m2", "shadow", "matte.shadow", "coverage.surface")
        if any(nm in fb.planes for nm in surf_els):
            lt = light_set(1)
            fill("beauty.surface", 3, reduce_read(lt[0], 0))
            fill("beauty.surface.m2", 3, reduce_read(lt[1], 0))
            if any(nm in fb.planes for nm in surf_els[2:]):
                raw = reduce_read(lt[2], 0)
                for q, nm in enumerate(surf_els[2:]):
                    fill(nm, 1, raw, q)
        for nm in req:
            if nm.startswith("light.") and nm in fb.planes:
                fill(nm, 3, reduce_read(light_set(2, pkg.light_names.index(nm[6:]) + 1)[0], 0))
        if want_light:
            stages.step()
        id_els = [nm for nm in ("face", "object", "material") if nm + "#id" in fb.planes]
        if id_els:                                  # id сэмплов → top-N на устройстве → плоскости `#id`, `#w`
            if blend:
                notes.add("face ids — of the opaque (BLEND does not take part in them)")
            progs["native_ids"] = dev.program(ids_sh, h=h)
            progs["native_idred"] = dev.program(IDRED, h=h)
            it = [rd.texture("r32ui", WS, HS, target=True, h=h) for _ in range(3)]
            dev.draw(progs["native_ids"], it, depth=rd.texture("depth32f", WS, HS, target=True, h=h), count=3 * n,
                     bind=dict(bufs, constants=cb[color_sh.name]), clear=[(0, 0, 0, 0)] * 3, clear_depth=1.0,
                     depth_test=True, depth_write=True, h=h)
            oid = rd.texture("r32ui", ew, eh, target=True, h=h)
            ow = rd.texture("r32f", ew, eh, target=True, h=h)
            for nm in id_els:
                src = it[("face", "object", "material").index(nm)]
                for q in range(TOPN):
                    rq = rd.buffer(IDRED.pack_constants({"red": (S, q, 0, 0)}), kind="constant", h=h)
                    dev.draw(progs["native_idred"], [oid, ow], count=3, bind={"ids": src, "constants": rq}, h=h)
                    fill(nm + "#id", 1, dev.read(oid, h=h), into=q, stride=TOPN, typ="i", sch=1)   # ID_NONE_U — −1
                    fill(nm + "#w", 1, dev.read(ow, h=h), into=q, stride=TOPN, sch=1)
        if want_ids:
            stages.step()
        if want_data:
            for t, (nm, c, mode) in zip(dt, (("depth", 1, 1), ("normal", 3, 2), ("normal.geometric", 3, 2),
                                              ("position", 3, 2))):
                if nm in fb.planes:
                    fill(nm, c, reduce_read(t, mode))
        # группы данных (АРХ §6з): 1 — расстояние (MIN) и AO (MEAN, промах 1), ключи вершин — по 3 на группу
        ngrp = max(1 if ("distance" in fb.planes or "ao" in fb.planes) else 0, -(-len(vkeys) // 3))
        for grp in range(1, ngrp + 1):
            dg = [rd.texture("rgba32f", WS, HS, target=True, h=h) for _ in range(4)]
            cd = rd.buffer(data_sh.pack_constants(dict(cr, lsel=(0, grp, len(fs.attrs), max(1, len(attrs))))),
                            kind="constant", h=h)
            dev.draw(progs["native_data"], dg, depth=dep, count=3 * n, bind=dict(bufs, constants=cd),
                     clear=[(inf, 1.0, 0.0, 0.0)] + [(0.0, 0.0, 0.0, 0.0)] * 3, clear_depth=1.0, depth_test=True,
                     depth_write=True, h=h)
            if grp == 1:
                if "distance" in fb.planes:
                    fill("distance", 1, reduce_read(dg[0], 1))
                if "ao" in fb.planes:
                    fill("ao", 1, reduce_read(dg[0], 0), 1)
            for q in range(3):
                kq = (grp - 1) * 3 + q
                if kq < len(vkeys):
                    nm, off, cnt = vkeys[kq]
                    el = req[nm]                       # ключ вершин — фильтр «ближайший» (как у CPU)
                    fill(nm, cnt, reduce_read(dg[1 + q], _REDUCE_MODE[el.filter]), into=off, stride=el.comps)
        if want_data or want_dg:
            stages.step()

    # кадр регионами (АРХ §6и): цели, сведения и чтения — на регион; постоянное — выше, раз на кадр
    opb = None
    if olist is not None:
        opb = (dev.buffer(olist[0], h=h), dev.buffer(olist[1], stride=4, h=h))
    if len(regs) > 1 and glass:
        notes.add("frame by regions: glass refraction — within a margin of %d px around the region" % margin)
    stages.total = (1 if smaps else 0) + len(regs) * (1 + (1 if want_light else 0) + (1 if want_ids else 0) +
                                                      (1 if (want_data or want_dg) else 0)) + 1
    for (x0, y0, x1, y1) in regs:
        ex0, ey0 = max(0, x0 - margin), max(0, y0 - margin)
        ex1, ey1 = min(width, x1 + margin), min(height, y1 + margin)
        rd = _Scoped(dev)
        try:
            region(rd, x0, y0, x1, y1, ex0, ey0, ex1, ey1)
        finally:
            rd.release(h)
    if req_obj is not None and req_obj.derived and any(nm + "#id" in fb.planes for nm in ("face", "object", "material")):
        resolve_derived(req_obj, pkg, TileSamples((0, 0, width, height), S), fb, h)


