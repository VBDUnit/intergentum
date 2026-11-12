# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.native_shadows — карты теней рендерера `FastNativeAccelerated` (`АРХ_РЕНДЕР_GPU.md` §6в).

Карта — текстура r32f с метрическим расстоянием ближайшего заслонителя (орто — вдоль взгляда,
перспектива — от глаза); матрица карты — строками (клип = M·(p, 1), z в соглашении GL).
Карты — у дельта-источников; мягкие (площадные, меши, небо, солнце с угловым размером) — лучами (§6г).

  * направленная — ортография вдоль направления к источнику, вписанная в габарит пакета;
  * прожектор — перспектива по внешнему конусу;
  * точечная — куб 90°; грань, во фрустум которой габарит не попадает, не рисуется.

Только данные и шейдер — вызовы устройства делает `render.native`.
"""
import math

from ..gpu.shader import Shader
from ..scene.lights import LK_DIR, LK_POINT, LK_SPOT

#: сторона карты теней, пикселей
RES = 2048
#: карт на кадр — не больше (текстур одного шейдера у слоя — 8)
MAX_MAPS = 8
#: грани куба: (направление взгляда, верх)
CUBE = (((1, 0, 0), (0, -1, 0)), ((-1, 0, 0), (0, -1, 0)), ((0, 1, 0), (0, 0, 1)),
        ((0, -1, 0), (0, 0, -1)), ((0, 0, 1), (0, -1, 0)), ((0, 0, -1), (0, -1, 0)))

#: строк float4 на карту в буфере карт: матрица (4), глаз (xyz, орто), направление взгляда
MROWS = 6

# в карте — МЕТРИЧЕСКОЕ расстояние заслонителя (орто — вдоль взгляда, перспектива — от глаза):
# линейное, одно для поиска заслонителей и полутени (PCSS) у всех видов
_SHADOW_VS = """
float4 p = LOAD(corners, VERTEX_ID);
float4 q = float4(p.xyz, 1.0);
POSITION = float4(dot(m0, q), dot(m1, q), dot(m2, q), dot(m3, q));
POSITION.z = (POSITION.z + POSITION.w) * 0.5;
wp = p.xyz;
// non-casting (flag bit 1) and "never" material (bit 3) do not go into the map
if ((LOAD(tris, VERTEX_ID / 3u).w & 10u) != 0u) { POSITION = float4(2.0, 2.0, 2.0, 1.0); }
"""
_SHADOW_FS = """
float dd = length(wp - eye.xyz);
if (eye.w > 0.5) { dd = dot(wp - eye.xyz, fwd.xyz); }
COLOR0 = float4(dd, 0.0, 0.0, 1.0);
"""
_SHADOW_CONSTS = [("m0", "float4"), ("m1", "float4"), ("m2", "float4"), ("m3", "float4"),
                  ("eye", "float4"), ("fwd", "float4")]
SHADOW = Shader("raster", name="native_shadow", constants=_SHADOW_CONSTS,
                buffers=[("corners", "float4", "read"), ("tris", "uint4", "read")], outputs=["float4"],
                varyings=[("wp", "float3", "smooth")], vs=_SHADOW_VS, fs=_SHADOW_FS)


def _shadow_shader(cut, functions):
    """Карта теней с вырезом MASK (АРХ §6е): у прозрачного треугольника (бит 4 флагов) — проницаемость в
    точке (`cut` — текст `render.native._OPAC`: пишет `tp_`); прошедший насквозь фрагмент отбрасывается.
    BLEND в карте — заслон целиком (доли карта не выражает)."""
    return Shader("raster", name="native_shadow", constants=_SHADOW_CONSTS + [("fsz", "float4")],
                  buffers=[("corners", "float4", "read"), ("tris", "uint4", "read"), ("mtab", "float4", "read"),
                           ("attrs", "float4", "read"), ("aux", "float4", "read")], outputs=["float4"],
                  varyings=[("wp", "float3", "smooth"), ("vtri", "uint", "flat")], functions=functions,
                  vs=_SHADOW_VS + "vtri = VERTEX_ID / 3u;\n", fs="""
uint4 tq_ = LOAD(tris, vtri);
if ((tq_.w & 16u) != 0u) {
    uint tr_ = vtri;
    float3 p0 = LOAD(corners, vtri * 3u).xyz;
    float3 e1 = LOAD(corners, vtri * 3u + 1u).xyz - p0;
    float3 e2 = LOAD(corners, vtri * 3u + 2u).xyz - p0;
    float3 q_ = wp - p0;
    float d00 = dot(e1, e1);
    float d01 = dot(e1, e2);
    float d11 = dot(e2, e2);
    float dt_ = d00 * d11 - d01 * d01;
    float uu = 0.0;
    float vb = 0.0;
    if (dt_ != 0.0) { uu = (d11 * dot(q_, e1) - d01 * dot(q_, e2)) / dt_; vb = (d00 * dot(q_, e2) - d01 * dot(q_, e1)) / dt_; }
    float3 o_ = wp;
    float3 d_ = float3(0.0, 0.0, 0.0);
    float tt = 0.0;
    float tp_ = 0.0;
""" + cut + """
    if (tp_ >= 1.0) { DISCARD(); }
}
""" + _SHADOW_FS)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a):
    l = math.sqrt(_dot(a, a))
    return (a[0] / l, a[1] / l, a[2] / l) if l > 0.0 else (0.0, 0.0, 1.0)


def _mul(a, b):
    """4×4 строками: a·b."""
    return tuple(sum(a[r * 4 + k] * b[k * 4 + c] for k in range(4)) for r in range(4) for c in range(4))


def _view(eye, fwd, up):
    f = _norm(fwd)
    if abs(_dot(f, _norm(up))) > 0.999:
        up = (1.0, 0.0, 0.0) if abs(f[0]) < 0.9 else (0.0, 0.0, 1.0)
    r = _norm(_cross(f, up))
    u = _cross(r, f)
    return (r[0], r[1], r[2], -_dot(r, eye), u[0], u[1], u[2], -_dot(u, eye),
            -f[0], -f[1], -f[2], _dot(f, eye), 0.0, 0.0, 0.0, 1.0)


def _ortho(h, n, f):
    return (1.0 / h, 0.0, 0.0, 0.0, 0.0, 1.0 / h, 0.0, 0.0,
            0.0, 0.0, -2.0 / (f - n), -(f + n) / (f - n), 0.0, 0.0, 0.0, 1.0)


def _persp(fovy, n, f):
    t = 1.0 / math.tan(fovy * 0.5)
    return (t, 0.0, 0.0, 0.0, 0.0, t, 0.0, 0.0,
            0.0, 0.0, -(f + n) / (f - n), -2.0 * f * n / (f - n), 0.0, 0.0, -1.0, 0.0)


def _corners(bb):
    return [(x, y, z) for x in (bb[0], bb[3]) for y in (bb[1], bb[4]) for z in (bb[2], bb[5])]


def _sees(M, pts):
    """Попадает ли габарит (его углы) во фрустум матрицы: нет — все углы за одной плоскостью."""
    cl = [tuple(M[r * 4] * p[0] + M[r * 4 + 1] * p[1] + M[r * 4 + 2] * p[2] + M[r * 4 + 3] for r in range(4))
          for p in pts]
    for ax in range(3):
        if all(c[ax] > c[3] for c in cl) or all(c[ax] < -c[3] for c in cl):
            return False
    return True


def plan(pkg, notes):
    """Карты кадра: [(матрица, номер лампы, глаз, взгляд, орто)] и у каждой лампы — номера карт (−1 — нет). Только лампам
    с тенями (после `apply_shadow_mode`): тени включены — у любой лампы, выключены — ни у какой."""
    bb = pkg.bbox
    if not all(math.isfinite(v) for v in bb):
        return [], {}
    c = ((bb[0] + bb[3]) * 0.5, (bb[1] + bb[4]) * 0.5, (bb[2] + bb[5]) * 0.5)
    R = max(1e-6, 0.5 * math.sqrt((bb[3] - bb[0]) ** 2 + (bb[4] - bb[1]) ** 2 + (bb[5] - bb[2]) ** 2))
    pts = _corners(bb)
    maps = []
    per = {}
    for li, L in enumerate(pkg.lights):
        if not L.shadows or not L.delta or L.power() == 0.0 or (L.kind == LK_DIR and L.spread > 0.0 and not L.hard):
            continue                                   # мягкие — лучами (АРХ §6г); без вклада — карт не тратит
        if L.kind == LK_DIR:
            d = _norm((L.x, L.y, L.z))
            eye = (c[0] + d[0] * 2 * R, c[1] + d[1] * 2 * R, c[2] + d[2] * 2 * R)
            fw = (-d[0], -d[1], -d[2])
            ms = [(_mul(_ortho(R, 0.01 * R, 4.0 * R), _view(eye, fw, (0.0, 1.0, 0.0))), eye, fw, True)]
        elif L.kind in (LK_SPOT, LK_POINT):
            eye = (L.x, L.y, L.z)
            dist = math.sqrt(_dot(_sub(c, eye), _sub(c, eye)))
            far = dist + R * 1.01
            near = max(1e-4 * far, (dist - R) * 0.5 if dist > R else 1e-3 * far)
            if L.kind == LK_SPOT:
                ang = min(math.radians(170.0), 2.0 * math.acos(max(-1.0, min(1.0, L.cos_outer))) * 1.05)
                ms = [(_mul(_persp(ang, near, far), _view(eye, (L.ax, L.ay, L.az), (0.0, 1.0, 0.0))), eye,
                       (L.ax, L.ay, L.az), False)]
            else:
                ms = [(_mul(_persp(math.pi * 0.5, near, far), _view(eye, fw, up)), eye, fw, False) for fw, up in CUBE]
        else:
            continue
        idx = []
        for M, ey, fw, orth in ms:
            if not _sees(M, pts) or len(maps) >= MAX_MAPS:
                if len(maps) >= MAX_MAPS and _sees(M, pts):
                    notes.add("more than %d shadow maps — the remaining lights without shadows" % MAX_MAPS)
                idx.append(-1)
                continue
            idx.append(len(maps))
            maps.append((M, li, ey, fw, orth))
        per[li] = idx
    return maps, per
