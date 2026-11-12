# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.native_lights — тексты шейдера света рендерера `FastNativeAccelerated` (`АРХ_РЕНДЕР_GPU.md` §6в, §6г):
видимость по картам теней, выборки площадных ламп, светящихся мешей, неба и стопки (MIS), зеркальная часть, лучи
теней по BVH пакета. Только текст для подмножества шейдеров слоя — сборка шейдеров и вызовы устройства в
`render.native`."""
from . import native_shadows as _SH
from .native_stacks import ENV, LEAF, MISO, MU

#: треугольников светящегося меша, по которым идёт луч к нему (MIS, зеркало)
SELF_TRIS = 256
#: соль зерна выборок лепестка (`shading._MIS_SALT`) и шаг их выбора (`shading._PHI1`)
MIS_SALT = 0x3C6EF372
PHI1 = 0.6180339887498949
#: float4 на лампу: вид и позиция, цвет и конус, ось, пучок, карты теней (2 строки)
LSTRIDE = 10


def _lerp_mu(var, mu, base):
    """Текст: `float4 var` — таблица в узлах μ с начала `base` (float4), значение при `mu` по правилу
    `lobes._iw` (μ ≤ первого узла — первый, ≥ последнего — последний)."""
    return ("float x_%(v)s = (%(mu)s) * %(N)d.0 - 0.5; uint i_%(v)s = 0u; float w_%(v)s = 0.0;\n"
            "if (x_%(v)s >= %(L)d.0) { i_%(v)s = %(L1)du; w_%(v)s = 1.0; }\n"
            "else if (x_%(v)s > 0.0) { i_%(v)s = uint(x_%(v)s); w_%(v)s = x_%(v)s - float(i_%(v)s); }\n"
            "float4 %(v)s = mix(LOAD(mtab, %(b)s + i_%(v)s), LOAD(mtab, %(b)s + i_%(v)s + 1u), w_%(v)s);\n"
            % {"v": var, "mu": mu, "b": base, "N": MU, "L": MU - 1, "L1": MU - 2})


def _fetch_sm(dst, idx, xy):
    """Текст: `dst` — значение карты теней номер `idx` (выбор текстуры цепочкой — у слоя нет массивов
    текстур) в текселе `xy`."""
    return " ".join("%sif (%s == %d) { %s = FETCH(sm%d, %s, 0).x; }" % ("" if k == 0 else "else ", idx, k, dst, k, xy)
                    for k in range(_SH.MAX_MAPS))


# видимость лампы по карте теней (АРХ §6в): грань куба точечной — по главной оси от лампы; точка
# сдвигается по геометрической нормали к лампе на размер текселя карты; PCF 3×3
_VIS = """
float vis = 1.0;
if (on && nl > 0.0 && l8.y < 0.5) {
    float4 l4 = LOAD(lights, li * %(LS)du + 4u);
    float4 l5b = LOAD(lights, li * %(LS)du + 5u);
    float lsz = LOAD(lights, li * %(LS)du + 7u).w;
    float mf = l4.x;
    if ((l0.x > 0.5 && l0.x < 1.5) || l0.x > 2.5) {
        float3 dd = wpos - l0.yzw;
        float3 ad = abs(dd);
        if (ad.x >= ad.y && ad.x >= ad.z) { mf = l4.y; if (dd.x > 0.0) { mf = l4.x; } }
        else if (ad.y >= ad.z) { mf = l4.w; if (dd.y > 0.0) { mf = l4.z; } }
        else { mf = l5b.y; if (dd.z > 0.0) { mf = l5b.x; } }
    }
    if (mf > -0.5) {
        int smi = int(mf + 0.5);
        uint sb = uint(smi) * %(MR)du;
        float4 s0 = LOAD(aux, auxb.x + sb);
        float4 s1 = LOAD(aux, auxb.x + sb + 1u);
        float4 s2 = LOAD(aux, auxb.x + sb + 2u);
        float4 s3 = LOAD(aux, auxb.x + sb + 3u);
        float4 se = LOAD(aux, auxb.x + sb + 4u);
        float4 sf = LOAD(aux, auxb.x + sb + 5u);
        float3 gn = g;
        if (dot(gn, L) < 0.0) { gn = -gn; }
        float4 q0 = float4(wpos, 1.0);
        float w0 = dot(s3, q0);
        float ws = (2.0 / %(RES)d.0) * max(abs(w0), 1e-6) / max(length(s0.xyz), 1e-12);
        float cl = max(dot(gn, L), 0.05);
        float slope = min(sqrt(max(1.0 - cl * cl, 0.0)) / cl, 6.0);
        float3 qp = wpos + gn * (ws * (1.5 + slope));
        float4 q = float4(qp, 1.0);
        float4 c = float4(dot(s0, q), dot(s1, q), dot(s2, q), dot(s3, q));
        float dr = length(qp - se.xyz);
        if (se.w > 0.5) { dr = dot(qp - se.xyz, sf.xyz); }
        float bias = ws * 0.5;
        if (c.w > 0.0) {
            float3 nd = c.xyz / c.w;
            if (abs(nd.x) < 1.0 && abs(nd.y) < 1.0 && nd.z < 1.0) {
                float fx = (nd.x * 0.5 + 0.5) * %(RES)d.0;
                float fy = (0.5 - nd.y * 0.5) * %(RES)d.0;
                if (lsz <= 0.0) {
                    int ix = int(fx);
                    int iy = int(fy);
                    float lit = 0.0;
                    for (int oy = -1; oy <= 1; oy++) {
                        for (int ox = -1; ox <= 1; ox++) {
                            int2 tc = int2(clamp(ix + ox, 0, %(R1)d), clamp(iy + oy, 0, %(R1)d));
                            float sd = 3.0e38;
                            %(FETCH)s
                            if (dr - bias <= sd) { lit = lit + 1.0; }
                        }
                    }
                    vis = lit / 9.0;
                } else {
                    // PCSS: blocker search → penumbra from the source size → variable-kernel PCF
                    float ang = float(hash32(uint(FRAG_COORD.x + org.x), uint(FRAG_COORD.y + org.y) + 7919u)) * (6.283185307179586 / 4294967296.0);
                    float rs = clamp(0.5 * lsz / ws, 1.5, 48.0);
                    if (se.w > 0.5) { rs = clamp(0.5 * lsz * dr / ws, 1.5, 48.0); }
                    float bsum = 0.0;
                    float bn = 0.0;
                    for (int k = 0; k < %(TAPS)d; k++) {
                        float rr = sqrt((float(k) + 0.5) / %(TAPS)d.0) * rs;
                        float th = float(k) * 2.399963229728653 + ang;
                        int2 tc = int2(clamp(int(fx + rr * cos(th)), 0, %(R1)d), clamp(int(fy + rr * sin(th)), 0, %(R1)d));
                        float sd = 3.0e38;
                        %(FETCH)s
                        if (sd < dr - bias) { bsum = bsum + sd; bn = bn + 1.0; }
                    }
                    if (bn > 0.5) {
                        float db = max(bsum / bn, 1e-6);
                        float pen = lsz * (dr - db) / db;
                        if (se.w > 0.5) { pen = lsz * (dr - db); }
                        float pr = clamp(0.5 * pen / ws, 1.0, 48.0);          // penumbra width → kernel radius
                        float lit = 0.0;
                        for (int k = 0; k < %(TAPS)d; k++) {
                            float rr = sqrt((float(k) + 0.5) / %(TAPS)d.0) * pr;
                            float th = float(k) * 2.399963229728653 + ang + 1.7;
                            int2 tc = int2(clamp(int(fx + rr * cos(th)), 0, %(R1)d), clamp(int(fy + rr * sin(th)), 0, %(R1)d));
                            float sd = 3.0e38;
                            %(FETCH)s
                            if (dr - bias <= sd) { lit = lit + 1.0; }
                        }
                        vis = lit / %(TAPS)d.0;
                    }
                }
            }
        }
    }
}
""" % {"LS": LSTRIDE, "RES": _SH.RES, "R1": _SH.RES - 1, "FETCH": _fetch_sm("sd", "smi", "tc"), "MR": _SH.MROWS,
       "TAPS": 16}

# выборка площадной лампы (`AreaRecord.sample`): прямоугольник / диск (концентрическое отображение) /
# сфера (конус видимости); номер выборки → R2 со сдвигом (как у CPU)
_AREA = """
float u1 = fract(r1 + float(si) * 0.7548776662466927);
float u2 = fract(r2 + float(si) * 0.5698402909980532);
if (l1.w < 1.5) {
    float sa = 2.0 * u1 - 1.0;
    float ta = 2.0 * u2 - 1.0;
    if (l1.w > 0.5) {
        float a_ = sa;
        float b_ = ta;
        sa = 0.0;
        ta = 0.0;
        if (abs(a_) > abs(b_)) {
            float ph = 0.7853981633974483 * (b_ / a_);
            sa = a_ * cos(ph);
            ta = a_ * sin(ph);
        } else if (b_ != 0.0) {
            float ph = 1.5707963267948966 - 0.7853981633974483 * (a_ / b_);
            sa = b_ * cos(ph);
            ta = b_ * sin(ph);
        }
    }
    float3 qa = l0.yzw + l2.xyz * sa + l3.xyz * ta;
    float3 dq = qa - wpos;
    float d2 = dot(dq, dq);
    if (d2 == 0.0) { on = false; d2 = 1.0; }
    float dist = sqrt(d2);
    ld = dist;
    L = dq / dist;
    float cl = -dot(L, l6.xyz);
    if (l5.z > 0.5) { cl = abs(cl); }
    if (cl <= 0.0) { on = false; }
    kc = l1.xyz * 0.0 + LOAD(lights, li * %(LS)du + 7u).xyz * (l2.w * cl / (float(ns) * d2));
} else {
    float3 cc = l0.yzw - wpos;
    float dc2 = dot(cc, cc);
    float R = l3.w;
    float3 col = LOAD(lights, li * %(LS)du + 7u).xyz;
    if (dc2 <= R * R) {
        float ct = 1.0 - 2.0 * u1;
        float st = sqrt(max(0.0, 1.0 - ct * ct));
        float ph = 6.283185307179586 * u2;
        L = float3(st * cos(ph), st * sin(ph), ct);
        ld = R;
        kc = col * (12.566370614359172 / float(ns));
    } else {
        float dc = sqrt(dc2);
        float3 w = cc / dc;
        float cmax = sqrt(max(0.0, 1.0 - R * R / dc2));
        float ct = 1.0 - u1 * (1.0 - cmax);
        float st = sqrt(max(0.0, 1.0 - ct * ct));
        float ph = 6.283185307179586 * u2;
        float sg = 1.0;
        if (w.z < 0.0) { sg = -1.0; }
        float aa = -1.0 / (sg + w.z);
        float bb = w.x * w.y * aa;
        float3 tb = float3(1.0 + sg * w.x * w.x * aa, sg * bb, -sg * w.x);
        float3 bt = float3(bb, sg + w.y * w.y * aa, -w.y);
        L = tb * (st * cos(ph)) + bt * (st * sin(ph)) + w * ct;
        float dsc = R * R - dc2 * st * st;
        ld = dc * ct - sqrt(max(dsc, 0.0));
        kc = col * (6.283185307179586 * (1.0 - cmax) / float(ns));
    }
}
""" % {"LS": LSTRIDE}

# выборка светящегося меша (`EmissiveRecord.sample`): треугольник — по CDF мощности (bisect_right),
# точка — b1 = √v·(1 − u2), b2 = √v·u2; вклад — свечение / (N · pdf)
_MESH = """
uint eb = uint(l1.x + 0.5);
uint ec = uint(l1.y + 0.5);
float u1 = fract(r1 + float(si) * 0.7548776662466927);
float u2 = fract(r2 + float(si) * 0.5698402909980532);
uint lo_ = 0u;
uint hi_ = ec;
for (int it = 0; it < 32; it++) {
    if (lo_ < hi_) {
        uint mid = (lo_ + hi_) / 2u;
        if (u1 < LOAD(aux, (eb + mid) * 2u).x) { hi_ = mid; } else { lo_ = mid + 1u; }
    }
}
uint ei = min(lo_, ec - 1u);
float4 er = LOAD(aux, (eb + ei) * 2u);
float clo = 0.0;
if (ei > 0u) { clo = LOAD(aux, (eb + ei - 1u) * 2u).x; }
float pi_ = er.x - clo;
if (pi_ <= 0.0) { on = false; pi_ = 1.0; }
float vv_ = min(max((u1 - clo) / pi_, 0.0), 0.99999994);
float sq_ = sqrt(vv_);
float b1_ = sq_ * (1.0 - u2);
float b2_ = sq_ * u2;
uint et3 = uint(er.w + 0.5) * 3u;
float3 ea = LOAD(corners, et3).xyz;
float3 eb_ = LOAD(corners, et3 + 1u).xyz;
float3 ecc = LOAD(corners, et3 + 2u).xyz;
float3 qm = ea * (1.0 - b1_ - b2_) + eb_ * b1_ + ecc * b2_;
float3 dq = qm - wpos;
float d2 = dot(dq, dq);
if (d2 == 0.0) { on = false; d2 = 1.0; }
float dist = sqrt(d2);
L = dq / dist;
float3 eg = normalize(cross(eb_ - ea, ecc - ea));
float cl = -dot(L, eg);
if (er.z > 0.5) { cl = abs(cl); }
if (cl <= 0.0) { on = false; cl = 1.0; }
float pdf = pi_ / er.y * d2 / cl;
kc = LOAD(aux, (eb + ei) * 2u + 1u).xyz * (1.0 / (float(ns) * pdf));
ld = dist;
"""

# параметры листа с полем цвета (АРХ §6б F3б-2): диффуз — множитель × цвет/π × K слоя(цвет), GGX — F0 = цвет,
# cm — по `_k_ms`; у GGX-поля таблица связи — 1 (лист вне слоя); поле — строка 2.w (1 / 2), значения sv0, sv1
_LEAFP = """
float4 hm = LOAD(mtab, lb + 1u);
float4 r2_ = LOAD(mtab, lb + 2u);
float4 r3_ = LOAD(mtab, lb + 3u);
float3 hmx = hm.xyz;
float3 f0x = r2_.xyz;
float3 cmx = r3_.xyz;
bool cone = false;
if (r2_.w > 0.5) {
    float3 sc_ = sv0;
    if (r2_.w > 1.5) { sc_ = sv1; }
    if (h0.x < 1.5) {
        float3 kk_ = float3(1.0, 1.0, 1.0);
        if (r3_.w > 0.5) { kk_ = layer_k(sc_, r2_.xyz, r3_.xyz); }
        hmx = hm.xyz * sc_ * kk_ * 0.3183098861837907;
    } else {
        f0x = sc_;
        cmx = float3(0.0, 0.0, 0.0);
        if (r3_.w < 1.0) { cmx = kms_of(sc_, r3_.w) / (3.14159265358979 * (1.0 - r3_.w)); }
        cone = true;
    }
}
"""

# --- блоки MIS, неба и зеркала (АРХ §6в, `shading._light_vector`): те же выборки и веса, что у CPU

def _tok(text, **kw):
    """Подстановка @ИМЯ@ в текст шейдера (без %-формата: в тексте бывают проценты)."""
    for k, v in kw.items():
        text = text.replace("@%s@" % k, str(v))
    return text


def _comp(dst, vec, idx):
    """Текст: `dst` — компонента `idx` (0…3) вектора float4 `vec`."""
    return ("%(d)s = %(v)s.x; if (%(i)s == 1u) { %(d)s = %(v)s.y; } else if (%(i)s == 2u) { %(d)s = %(v)s.z; } "
            "else if (%(i)s == 3u) { %(d)s = %(v)s.w; }" % {"d": dst, "v": vec, "i": idx})


def _skyf(d, out):
    """Текст: яркость неба-поля по направлению `d` в `out` (программа неба `l7_.w`, константы с `mtab[l7_.x]`;
    точка — `DirectionPoint`: след нулевой, экран (0.5, 0.5)); `@SKYPROG@` — выбор программы неба, ставит сборка."""
    return _tok("""
if (l7_.w > 0.5) {
    uint mb = uint(l7_.x + 0.5);
    uint fcb = 0u;
    uint fp_ = uint(l7_.w + 0.5);
    float4 vdir = float4(@D@, 0.0);
    float4 vdx = float4(0.0, 0.0, 0.0, 0.0);
    float4 vdy = vdx;
    bool fpok = true;
    float fsx = 0.5 * fsz.y;
    float fsy = 0.5 * fsz.y;
    float3 fv = float3(0.0, 0.0, 0.0);
    float4 fv4 = float4(0.0, 0.0, 0.0, 0.0);
    @SKYPROG@
    @O@ = fv;
}
""", D=d, O=out)


# выборка неба (`SkyRecord.sample`): косинусная полусфера вокруг затеняющей нормали, вес L·π/(N·cos)
_SKY = _tok("""
float u1 = fract(r1 + float(si) * 0.7548776662466927);
float u2 = fract(r2 + float(si) * 0.5698402909980532);
float rr_ = sqrt(u1);
float ph_ = 6.283185307179586 * u2;
float cz_ = sqrt(max(0.0, 1.0 - u1));
if (cz_ <= 0.0) { on = false; cz_ = 1.0; }
L = tb_ * (rr_ * cos(ph_)) + bt_ * (rr_ * sin(ph_)) + nn * cz_;
float4 l7_ = LOAD(lights, li * @LS@u + 7u);
float3 sk_ = l7_.xyz;
@SKF@
kc = sk_ * (3.14159265358979 / (float(ns) * cz_));
""", LS=LSTRIDE, SKF=_skyf("L", "sk_"))


def _lrad(d):
    """Текст: яркость источника по направлению `d` и плотность его выборки в этом направлении
    (`radiance`, `pdf_dir` площадной, светящегося меша, неба) → rh_, rad_, rt_, pl_ (объявлены снаружи)."""
    return _tok("""{
float3 dl_ = @D@;
float4 l7_ = LOAD(lights, li * @LS@u + 7u);
if (l0.x > 4.5) {
    rh_ = true; rad_ = l7_.xyz; rt_ = 3.0e38;
    @SKF@
    float c_ = dot(nn, dl_);
    if (c_ > 0.0) { pl_ = c_ * 0.3183098861837907; }
} else if (l0.x > 3.5) {
    uint eb = uint(l1.x + 0.5);
    uint ec = uint(l1.y + 0.5);
    float ee_ = l2.x;
    float3 o_ = wpos + dl_ * ee_;
    float bt = 1e30;
    uint bj = 4294967295u;
    uint en = min(ec, @SELF@u);
    for (uint j = 0u; j < en; j++) {
        uint tj = uint(LOAD(aux, (eb + j) * 2u).w + 0.5) * 3u;
        float3 p0 = LOAD(corners, tj).xyz;
        float3 e1 = LOAD(corners, tj + 1u).xyz - p0;
        float3 e2 = LOAD(corners, tj + 2u).xyz - p0;
        float3 pv = cross(dl_, e2);
        float det = dot(e1, pv);
        if (abs(det) >= 1e-12) {
            float idt = 1.0 / det;
            float3 tv = o_ - p0;
            float uu = dot(tv, pv) * idt;
            float3 qv = cross(tv, e1);
            float vb = dot(dl_, qv) * idt;
            float tt = dot(e2, qv) * idt;
            if (uu >= 0.0 && uu <= 1.0 && vb >= 0.0 && uu + vb <= 1.0 && tt > 1e-7 && tt < bt) { bt = tt; bj = j; }
        }
    }
    if (bj != 4294967295u) {
        float4 er_ = LOAD(aux, (eb + bj) * 2u);
        uint tj = uint(er_.w + 0.5) * 3u;
        float3 p0 = LOAD(corners, tj).xyz;
        float3 eg_ = normalize(cross(LOAD(corners, tj + 1u).xyz - p0, LOAD(corners, tj + 2u).xyz - p0));
        float cl_ = -dot(dl_, eg_);
        if (er_.z > 0.5) { cl_ = abs(cl_); }
        if (cl_ > 0.0) {
            float clo_ = 0.0;
            if (bj > 0u) { clo_ = LOAD(aux, (eb + bj - 1u) * 2u).x; }
            rh_ = true; rt_ = bt + ee_;
            rad_ = LOAD(aux, (eb + bj) * 2u + 1u).xyz;
            pl_ = (er_.x - clo_) / er_.y * rt_ * rt_ / cl_;
        }
    }
} else if (l1.w > 1.5) {
    float3 cx_ = wpos - l0.yzw;
    float R_ = l3.w;
    float b_ = dot(cx_, dl_);
    float dc2_ = dot(cx_, cx_);
    float disc_ = b_ * b_ - (dc2_ - R_ * R_);
    if (disc_ >= 0.0) {
        float sq_ = sqrt(disc_);
        float t_ = -b_ - sq_;
        if (t_ <= 0.0) { t_ = -b_ + sq_; }
        if (t_ > 0.0) { rh_ = true; rt_ = t_; rad_ = l7_.xyz; }
    }
    if (dc2_ <= R_ * R_) { pl_ = 1.0 / 12.566370614359172; }
    else if (rh_) { pl_ = 1.0 / (6.283185307179586 * (1.0 - sqrt(max(0.0, 1.0 - R_ * R_ / dc2_)))); }
} else {
    float den_ = dot(dl_, l6.xyz);
    if (den_ != 0.0 && (den_ < 0.0 || l5.z > 0.5)) {
        float t_ = dot(l0.yzw - wpos, l6.xyz) / den_;
        if (t_ > 0.0) {
            float3 q_ = wpos + dl_ * t_ - l0.yzw;
            float s_ = dot(q_, l2.xyz) / dot(l2.xyz, l2.xyz);
            float r_ = dot(q_, l3.xyz) / dot(l3.xyz, l3.xyz);
            bool in_ = abs(s_) <= 1.0 && abs(r_) <= 1.0;
            if (l1.w > 0.5) { in_ = s_ * s_ + r_ * r_ <= 1.0; }
            if (in_) {
                rh_ = true; rt_ = t_; rad_ = l7_.xyz;
                float cl_ = abs(den_);
                if (cl_ > 0.0) { pl_ = t_ * t_ / (l2.w * cl_); }
            }
        }
    }
}
}""", D=d, LS=LSTRIDE, SELF=SELF_TRIS, SKF=_skyf("dl_", "rad_"))


# плотность выборки стопки (`Lobe.pdf` смеси листьев: Σ выбор листа(μo) · pdf листа) в локальном wi_ → pbs
_PDFB = _tok("""
pbs = 0.0;
if (wi_.z > 0.0) {
    for (uint lf = 0u; lf < nleaf; lf++) {
        float ps_ = 0.0;
        float qm_ = 0.0;
        @SEL@
        @MSQ@
        if (ps_ > 0.0) {
            float4 h0 = LOAD(mtab, mb + @LB@u + lf * @LEAF@u);
            float q_ = 0.0;
            if (h0.x < 1.5) { q_ = wi_.z * 0.3183098861837907; }
            else if (h0.y > 0.0) {
                if (h0.x < 2.5) { q_ = (1.0 - qm_) * pdf_vndf(wol, wi_, h0.y) + qm_ * wi_.z * 0.3183098861837907; }
                else {
                    float3 hh_ = wol + wi_;
                    float hl_ = length(hh_);
                    if (hl_ > 0.0) {
                        hh_ = hh_ / hl_;
                        float c_ = dot(wol, hh_);
                        if (c_ > 0.0) {
                            q_ = fres_diel(c_, h0.z) * ggx_d(hh_.z, h0.y) / (1.0 + ggx_lam(wol.z, h0.y)) / (4.0 * wol.z);
                        }
                    }
                }
            }
            pbs = pbs + ps_ * q_;
        }
    }
}
""", LB=3 + ENV, LEAF=LEAF, SEL=_comp("ps_", "psel", "lf"), MSQ=_comp("qm_", "pms", "lf"))

# выборка стопки (`_sum_sample` развёрнутый: выбор листа по uc, его выборка) — MIS к выборкам ламп
_LOBE = _tok("""
uint sj = si - ns;
float u1 = fract(q1 + float(sj) * 0.7548776662466927);
float u2 = fract(q2 + float(sj) * 0.5698402909980532);
float uc = fract(qc + float(sj) * @PHI@);
uint pk = 99u;
float acc = 0.0;
float ucc = 0.0;
uint lp = 99u;
float lacc = 0.0;
float lps = 1.0;
for (uint lf = 0u; lf < nleaf; lf++) {
    float ps_ = 0.0;
    @SEL@
    if (ps_ > 0.0) {
        if (pk == 99u && uc < acc + ps_) { pk = lf; ucc = (uc - acc) / ps_; }
        lp = lf; lacc = acc; lps = ps_;
    }
    acc = acc + ps_;
}
if (pk == 99u && lp != 99u) { pk = lp; ucc = (uc - lacc) / lps; }
ucc = clamp(ucc, 0.0, 0.99999994);
float3 wi_ = float3(0.0, 0.0, 1.0);
on = pk != 99u;
if (on) {
    float4 h0 = LOAD(mtab, mb + @LB@u + pk * @LEAF@u);
    float qm_ = 0.0;
    @MSQ@
    if (h0.x > 1.5 && h0.y <= 0.0) { on = false; }
    else if (h0.x < 1.5 || (h0.x < 2.5 && ucc < qm_)) {
        float rr_ = sqrt(u1);
        float ph_ = 6.283185307179586 * u2;
        float z_ = sqrt(max(0.0, 1.0 - u1));
        wi_ = float3(rr_ * cos(ph_), rr_ * sin(ph_), z_);
    } else {
        float4 hm_ = vndf(wol, h0.w, u1, u2);
        if (hm_.w < 0.5) { on = false; }
        float c_ = dot(wol, hm_.xyz);
        if (h0.x > 2.5 && (c_ <= 0.0 || ucc >= fres_diel(c_, h0.z))) { on = false; }
        wi_ = hm_.xyz * (2.0 * c_) - wol;
    }
    if (wi_.z <= 0.0) { on = false; }
}
float pbs = 0.0;
if (on) {
    @PDFB@
    if (pbs <= 0.0) { on = false; }
}
L = tb_ * wi_.x + bt_ * wi_.y + nn * wi_.z;
float pl_ = 0.0;
float3 rad_ = float3(0.0, 0.0, 0.0);
bool rh_ = false;
float rt_ = 0.0;
if (on) {
    @LRAD@
    if (!rh_) { on = false; }
}
kc = rad_ * (1.0 / (float(ns) * max(pl_ + pbs, 1e-30)));
ld = rt_;
""", PHI=repr(PHI1), LB=3 + ENV, LEAF=LEAF, SEL=_comp("ps_", "psel", "lf"), MSQ=_comp("qm_", "pms", "pk"),
     PDFB=_PDFB, LRAD=_lrad("L"))

# зеркальная (дельта) часть видит источник по отражённому лучу (АРХ_РЕНДЕРЕРЫ §5.2)
_MIRROR = _tok("""
L = nn * (2.0 * nv) - v;
float pl_ = 0.0;
float3 rad_ = float3(0.0, 0.0, 0.0);
bool rh_ = false;
float rt_ = 0.0;
@LRAD@
on = rh_;
kc = mwt * rad_;
ld = rt_;
""", LRAD=_lrad("L"))

# вес balance выборки лампы у глянца: p_л / (p_л + p_леп)
_MISW = _tok("""
if (md == 0u && area && gls && on) {
    float pl_ = 0.0;
    float3 rad_ = float3(0.0, 0.0, 0.0);
    bool rh_ = false;
    float rt_ = 0.0;
    @LRAD@
    float3 wi_ = float3(dot(L, tb_), dot(L, bt_), dot(nn, L));
    float pbs = 0.0;
    @PDFB@
    if (pl_ > 0.0) { kc = kc * (pl_ / (pl_ + pbs)); }
}
""", LRAD=_lrad("L"), PDFB=_PDFB)

# на точку: базис затеняющей нормали (`lights._basis`), wo в нём, таблицы MIS при μo, вес зеркальной части
_PRE = _tok("""
float sgn_ = 1.0;
if (nn.z < 0.0) { sgn_ = -1.0; }
float aa_ = -1.0 / (sgn_ + nn.z);
float bb_ = nn.x * nn.y * aa_;
float3 tb_ = float3(1.0 + sgn_ * nn.x * nn.x * aa_, sgn_ * bb_, -sgn_ * nn.x);
float3 bt_ = float3(bb_, sgn_ + nn.y * nn.y * aa_, -nn.y);
float3 wol = float3(dot(v, tb_), dot(v, bt_), nv);
bool gls = LOAD(mtab, mb).y > 0.5;
@PSEL@
@PMS@
float3 mwt = float3(0.0, 0.0, 0.0);
for (uint lf = 0u; lf < nleaf; lf++) {
    uint lb = mb + @LB@u + lf * @LEAF@u;
    float4 h0 = LOAD(mtab, lb);
    if (h0.x > 1.5 && h0.y <= 0.0) {
        @CMW@
        @LEAFP@
        float3 fm_ = float3(1.0, 1.0, 1.0) * fres_diel(nv, h0.z);
        if (h0.x < 2.5) {
            float t5 = max(1.0 - nv, 0.0);
            fm_ = f0x + (float3(1.0, 1.0, 1.0) - f0x) * ((t5 * t5) * (t5 * t5) * t5);
        }
        float3 cw2 = cmw.xyz * cmw.xyz;
        if (cone) { cw2 = float3(1.0, 1.0, 1.0); }
        mwt = mwt + hmx * cw2 * fm_;
    }
}
bool mir = mwt.x != 0.0 || mwt.y != 0.0 || mwt.z != 0.0;
""", LB=3 + ENV, LEAF=LEAF, LEAFP=_LEAFP, PSEL=_lerp_mu("psel", "nv", "mb + %du" % MISO),
            PMS=_lerp_mu("pms", "nv", "mb + %du" % (MISO + MU)), CMW=_lerp_mu("cmw", "nv", "lb + 4u"))


# луч тени по BVH пакета (АРХ §6г; `ShadowTest.visible` + `_occluded_bvh`): начало — p ± ε·g на сторону
# лампы, цель — точка на расстоянии (≥ 1e37 — бесконечность, до far), конец — не доходя ε; обход в
# прямом порядке с указателем «дальше», любой удар — тень; заслонитель не отбрасывающий тень и вне
# связи лампы — пропускается
def _trace(occ, d, dist, skip="10u"):
    return _tok("""
bool @O@ = false;
float @O@t = 1.0;                           // ray transmittance (transparent — CPU expected existence)
{
    float3 d_ = @D@;
    float ds_ = @DS@;
    float e_ = rays.y;
    if (dot(g, d_) < 0.0) { e_ = -rays.y; }
    float3 o_ = wpos + g * e_;
    float tm_ = rays.z;
    if (ds_ < 1e37) {
        float3 q_ = wpos + d_ * ds_ - o_;
        float dq_ = length(q_);
        tm_ = 0.0;
        if (dq_ > 0.0) { d_ = q_ / dq_; tm_ = dq_ - rays.y; }
    }
    if (tm_ > 0.0) {
        float3 id_ = float3(1e30, 1e30, 1e30);
        if (d_.x != 0.0) { id_.x = 1.0 / d_.x; }
        if (d_.y != 0.0) { id_.y = 1.0 / d_.y; }
        if (d_.z != 0.0) { id_.z = 1.0 / d_.z; }
        uint ni_ = 0u;
        for (uint it_ = 0u; it_ < auxb.z; it_++) {
            if (ni_ >= auxb.z) { break; }
            uint nb_ = auxb.y + ni_ * 3u;
            float4 b0_ = LOAD(aux, nb_);
            float4 b1_ = LOAD(aux, nb_ + 1u);
            float3 t1_ = (b0_.xyz - o_) * id_;
            float3 t2_ = (b1_.xyz - o_) * id_;
            float3 lo_ = min(t1_, t2_);
            float3 hi_ = max(t1_, t2_);
            float tn_ = max(lo_.x, max(lo_.y, lo_.z));
            float tx_ = min(hi_.x, min(hi_.y, hi_.z));
            if (tx_ < max(tn_, 0.0) || tn_ > tm_) {
                ni_ = uint(b0_.w + 0.5);
            } else {
                float4 b2_ = LOAD(aux, nb_ + 2u);
                if (b2_.z > 0.5) {
                    uint st_ = uint(b2_.x + 0.5);
                    uint ct_ = uint(b2_.y + 0.5);
                    for (uint k_ = 0u; k_ < ct_; k_++) {
                        uint tr_ = LOAD(lmask, auxb.w + st_ + k_);
                        uint4 tq_ = LOAD(tris, tr_);
                        bool sk_ = (tq_.w & @SK@) != 0u;               // does not cast shadows or "never"
                        if (l8.x > -0.5) {
                            uint wd_ = LOAD(lmask, uint(l8.x + 0.5) + tq_.z / 32u);
                            if (((wd_ >> (tq_.z % 32u)) & 1u) == 0u) { sk_ = true; }
                        }
                        if (!sk_ && !@O@) {
                            float3 p0 = LOAD(corners, tr_ * 3u).xyz;
                            float3 e1 = LOAD(corners, tr_ * 3u + 1u).xyz - p0;
                            float3 e2 = LOAD(corners, tr_ * 3u + 2u).xyz - p0;
                            float3 pv = cross(d_, e2);
                            float det = dot(e1, pv);
                            if (abs(det) >= 1e-12) {
                                float idt = 1.0 / det;
                                float3 tv = o_ - p0;
                                float uu = dot(tv, pv) * idt;
                                float3 qv = cross(tv, e1);
                                float vb = dot(d_, qv) * idt;
                                float tt = dot(e2, qv) * idt;
                                if (uu >= 0.0 && uu <= 1.0 && vb >= 0.0 && uu + vb <= 1.0 && tt > 1e-7 && tt < tm_) {
                                    float tp_ = 0.0;
                                    if ((tq_.w & 16u) != 0u) {
                                        @OPAC@
                                    }
                                    @O@t = @O@t * tp_;
                                    if (@O@t <= 0.0) { @O@ = true; }
                                }
                            }
                        }
                    }
                    if (@O@) { break; }
                    ni_ = uint(b0_.w + 0.5);
                } else {
                    ni_ = ni_ + 1u;
                }
            }
        }
    }
}
""", O=occ, D=d, DS=dist, SK=skip)


# видимость лучами (мягкие источники и солнце с угловым размером; АРХ §6г): цель — точка выборки;
# солнце — доля видимых направлений диска (`spread_dir`, R2 со сдвигом лампы); hard — луч к центру
_RVIS = _tok("""
if (on && nl > 0.0 && l8.y > 0.5) {
    if (l8.z > 0.5 && md != 2u) {
        vis = hvt;
    } else {
        bool sun_ = l0.x < 0.5;
        uint nr_ = 1u;
        float s1_ = 0.0;
        float s2_ = 0.0;
        float3 ta_ = float3(1.0, 0.0, 0.0);
        float3 tc_ = float3(0.0, 1.0, 0.0);
        if (sun_) {
            uint sd2 = hash32(uint(FRAG_COORD.x + org.x), uint(FRAG_COORD.y + org.y));
            uint lo2 = uint(l6.w + 0.5);
            s1_ = float(hash32(sd2, 2u * lo2 + 1u)) * (1.0 / 4294967296.0);
            s2_ = float(hash32(sd2, 2u * lo2 + 2u)) * (1.0 / 4294967296.0);
            nr_ = uint(l5.w + 0.5);
            float3 w = l0.yzw;
            float sg = 1.0;
            if (w.z < 0.0) { sg = -1.0; }
            float aa = -1.0 / (sg + w.z);
            float bb = w.x * w.y * aa;
            ta_ = float3(1.0 + sg * w.x * w.x * aa, sg * bb, -sg * w.x);
            tc_ = float3(bb, sg + w.y * w.y * aa, -w.y);
        }
        float hit_ = 0.0;
        for (uint k2 = 0u; k2 < nr_; k2++) {
            float3 rd_ = L;
            float rds_ = ld;
            if (sun_) {
                float w1 = fract(s1_ + float(k2) * 0.7548776662466927);
                float w2 = fract(s2_ + float(k2) * 0.5698402909980532);
                float ct = 1.0 - w1 * (1.0 - l8.w);
                float st = sqrt(max(0.0, 1.0 - ct * ct));
                float ph = 6.283185307179586 * w2;
                rd_ = ta_ * (st * cos(ph)) + tc_ * (st * sin(ph)) + l0.yzw * ct;
                rds_ = 3.0e38;
            }
            @TR@
            hit_ = hit_ + roc_t;
        }
        vis = hit_ / float(max(nr_, 1u));
    }
}
""", TR=_trace("roc_", "rd_", "rds_"))


# shadows="hard" у мягкого источника (`center_ray`): один луч к центру — на все выборки лампы и лепестка
_HARD = _tok("""
float hvt = 1.0;
if (l8.y > 0.5 && l8.z > 0.5 && linked) {
    float3 hd = nn;
    float hds = 3.0e38;
    if (l0.x < 4.5) {
        float3 dc_ = l0.yzw - wpos;
        float dd_ = length(dc_);
        hds = 0.0;
        if (dd_ > 0.0) {
            hd = dc_ / dd_;
            hds = dd_;
            if (l0.x < 3.5) { hds = max(0.0, dd_ - l3.w); }
        }
    }
    @TR@
    hvt = hoc_t;
}
""", TR=_trace("hoc_", "hd", "hds"))
