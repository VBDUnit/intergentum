# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.primitives.teapot — модуль пакета micro3d (см. ARCHITECTURE.md)."""
import math
import array as _array
import contextlib as _contextlib
import warnings as _warnings
import abc as _abc
import enum as _enum
from fractions import Fraction as _Fraction
import zlib as _zlib
import struct as _struct
import base64 as _b64
import lzma as _lzma

from ...core.errors import (DecodeError, MalformedError)
from ...core.limits import (_chk_seg)
from ...mesh.geometry import (Mesh)
from .base import (GeneratedObject)


# ─────────────────────────────────────────────────────────────────────────────
# ЧАЙНИК ЮТЫ (Этап 6). Мартин Ньюэлл, 1975 — public domain.
# 32 БИКУБИЧЕСКИХ патча Безье по 16 контрольных точек. Данные подлинные
# (teapotCGA.bpt, holmes3d.net), встроены как zlib+base85 — оба модуля в stdlib.
#
# ПОЧЕМУ ПАТЧИ, А НЕ ГОТОВЫЙ МЕШ: тесселяция становится параметром (segments),
# а нормали берутся АНАЛИТИЧЕСКИ из производных патча — точные, не усреднённые.
# 1536 float против тысяч вершин меша.
#
# СВЕРЕНО С 3ds Max (экспорт Дмитрия, детализация 8):
#   пропорции длина/высота 2.0423 и глубина/высота 1.2698 совпали до 4 знаков;
#   масштаб 16.6898 даёт длину 107.368 и глубину 66.759 — ровно как в экспорте;
#   разбиение на части и число треугольников совпали точно (см. _TEAPOT_GROUPS);
#   у Макса вся модель в ОДНОЙ группе сглаживания → у нас тоже.
# ─────────────────────────────────────────────────────────────────────────────

_TEAPOT_B85 = (
    "c-ozq0g~f52t}`w3y_jzDNgQxv9SQb2fMrDsjb}wwQ$};IEhoA{ZSt6_-{S_rSjb0ol}Wuu5#*"
    "OeQw)6xN2;*jkPd~`^Q!#BmJYTo>q>_=F4@x+`B*_XQY1&m+SFz!-V7_%SUvE>x^thNt#kmI4@"
    "omJm^}OuDe60E}m8B+L^8!M5jiABt?CSy&-QJC`#z^68b<umy(LDL}f`&195IxKV42%qOYW<fj"
    "D;y+{VMDIr1sM2yX!&d+Y{ILN>b6yzI!u3}l@v$IEtHoW2>MXy`$_S#I4n^|{Myy!Ro=QS^E10"
    "*A!Qx)8D^U7NwNT$>~uktW5Wx%s%B?Va)3I^zPt?Rk$}bmFFy8U=I5q<~Msj7->I2^9$4XbImQ"
    "-H4_ckZTNwf~LmE4mD`mp`eh$I=F6?vsnMXGlc;t(`KD?4md<MIqm@`03+0NvdqDU?aQH)jeWq"
    "*K45FNGw<uesXUv0P{~0`?h~syCabW<x*E$WRMmU4=8P2BDQJ<|20F^@l;sG`k&zNVB|QT3uZP"
    "YteP<uAwXZSg3C-^_G{Zwlk_9oH8p^6y)o-WI;E)(q;2Z!hvL=;y0uB^Nqec{b@l9HqCWqtZ`B"
    "*uA<j%Mqt5!D?tZT8Zg}NQ<_E5KB)s||GHw38QYzwh&K}zv<{?{Yey$}T%v5HO64aA*s3l)2;*"
    "ki@wUFd7SCzs(L-fQ>RN7&D~Rcywvnf07MJT=Q-x^T?ywy%}qso%G2+wAIRWiQE!gm=uHaBbcO"
    "?lwmdj%b_)^zjI8AP$fmF8KB^tEF1?H9OyV+~e2ll+S9}IitpNCVQIPVOFy}tJS<UFB-2&s}H@"
    "uc&)Cl3Y?X;zAUVG*Uwy?0R8(0SCDLdD_oQu1^8%IfVd#7!?UPYMQ>!}_b$iZ9^kf|opJLGq7{"
    ">i=x^_KOc_V~{rl~E_GvZbBSKbqeq^m!-sIg}>v`g<*Y{xyqc&YBE3?;LuUr>hOIb<O-*h6AYK"
    "}4t;J(<4NGchKu(q3G7m&BvCVeeTbQa2-p7CqIyDcRCVANDP{9Y9p&lh<A9w;jJk6S)JjX9msJ"
    "b7&>gkSIi1|>vF2843oAUg^rN=gz0dS6f@iNpxmrT44kPM3j0LL{vGjmLU>tIJLi@dEqp{u)DM"
    "3*d2Z?v9YY1r7%1_10HD!`W`lA+CD&YdC*xY424w!}+U>m04WjEgq_REb3m<|9i%qm9hwBQ^GC"
    ")E@c<WvILC)Xi7embjcg>9|MWF5(kwT!=br0uu2Rb62qZI=K|PnfkoYF`u({D-h?0R!Z|r?WKU"
    "}0gp4qdM=kd)Kl~%#9w2(|pEq0V{DVRIt3BG3Jv{W3Jv<SW-Jg|g=hc(aFVA~_5mQ8@$WM-rAe"
    "0~}IS~2*PI@rSkFDVM6E*;8NX9C`c}Iyn;Thj;2zyT1?T4QSe*O95Z-)q+e6aNhmteC^Y(2#%Z"
    "3>UtboH$L4@atp!2"
)


#: части, как галочки Teapot в 3ds Max
TEAPOT_PARTS = ("body", "lid", "spout", "handle")


#: какие патчи какая часть (определено СВЕРКОЙ габаритов с экспортом из Макса)
_TEAPOT_GROUPS = {
    "body":   tuple(range(0, 12)) + tuple(range(28, 32)),   # обод + тулово + дно
    "handle": (12, 13, 14, 15),
    "spout":  (16, 17, 18, 19),
    "lid":    tuple(range(20, 28)),                          # крышка + набалдашник
}


#: радиус тулова в исходных единицах Ньюэлла (по нему нормируем параметр radius)
_TEAPOT_BODY_R = 2.0


def _teapot_control(h):
    """Развернуть контрольные точки: 32 патча × 16 точек (x, y, z), ось Z вверх."""
    h.stress()
    txt = _zlib.decompress(_b64.b85decode(_TEAPOT_B85))
    vals = [float(t) for t in txt.split()]
    if len(vals) != 32 * 16 * 3:
        raise DecodeError("teapot: broken control points")
    out = []
    for p in range(32):
        b = p * 48
        out.append([(vals[b+k*3], vals[b+k*3+1], vals[b+k*3+2]) for k in range(16)])
    return out


def _bez(t):
    """Базис Бернштейна степени 3."""
    u = 1.0 - t
    return (u*u*u, 3.0*u*u*t, 3.0*u*t*t, t*t*t)


def _dbez(t):
    """Производная базиса Бернштейна степени 3."""
    u = 1.0 - t
    return (-3.0*u*u, 3.0*u*u - 6.0*u*t, 6.0*u*t - 3.0*t*t, 3.0*t*t)


def _patch_point(cp, u, v):
    """Точка бикубического патча и обе касательные (для АНАЛИТИЧЕСКОЙ нормали)."""
    bu = _bez(u); bv = _bez(v); du = _dbez(u); dv = _dbez(v)
    px = py = pz = 0.0
    tux = tuy = tuz = 0.0
    tvx = tvy = tvz = 0.0
    for i in range(4):
        for j in range(4):
            c = cp[i*4 + j]
            w = bu[i]*bv[j];  px += w*c[0]; py += w*c[1]; pz += w*c[2]
            wu = du[i]*bv[j]; tux += wu*c[0]; tuy += wu*c[1]; tuz += wu*c[2]
            wv = bu[i]*dv[j]; tvx += wv*c[0]; tvy += wv*c[1]; tvz += wv*c[2]
    return (px, py, pz), (tux, tuy, tuz), (tvx, tvy, tvz)


class Teapot(GeneratedObject):
    """
    Чайник Юты (3ds Max Teapot). Части включаются флагами, как галочками в Максе.
    `radius` — радиус тулова; основание лежит на y = 0 (как в Максе).
    Нормали АНАЛИТИЧЕСКИЕ (векторное произведение касательных патча), поэтому
    auto_normals выключен. Вся поверхность — одна группа сглаживания (как в Максе).
    """
    dimensions = ("radius",)  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = False  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2): открыта по устройству
    persist = ("radius", "segments", "body", "lid", "spout", "handle")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("radius", "segments", "body", "lid", "spout", "handle")
    type_name = "teapot"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)
    auto_normals = False

    def __init__(self, radius=1.0, segments=8,
                 body=True, lid=True, spout=True, handle=True):
        super().__init__()
        self.radius = float(radius); self.segments = segments
        self.body = bool(body); self.lid = bool(lid)
        self.spout = bool(spout); self.handle = bool(handle)

    def _build(self, h):
        N = _chk_seg(h, "segments", self.segments, 1)
        parts = [p for p in TEAPOT_PARTS if getattr(self, p)]
        if not parts:
            raise MalformedError("Teapot: enable at least one part")
        idxs = sorted(set(i for p in parts for i in _TEAPOT_GROUPS[p]))
        npatch = len(idxs)
        nv = npatch * (N + 1) * (N + 1)
        nt = npatch * N * N * 2
        h.bits_cost(nv, 30); h.bits_cost(nt, 30)
        h.stress()
        h.stress_amount(nv / 32.0)
        h.charge(nv * 3 * 4 * 2 + nt * 3 * 4)      # позиции + нормали + индексы
        cps = _teapot_control(h)
        s = self.radius / _TEAPOT_BODY_R
        pos = h.alloc_array("f", nv * 3)
        nrm = h.alloc_array("f", nv * 3)
        uvs = h.alloc_array("f", nv * 2)     # развёртка (§22.7а): параметры патча — вершины патча свои
        idx = h.alloc_array("I", nt * 3)
        vo = 0; io = 0
        for pi in idxs:
            cp = cps[pi]
            base = vo
            for a in range(N + 1):
                u = a / float(N)
                for b in range(N + 1):
                    v = b / float(N)
                    P, TU, TV = _patch_point(cp, u, v)
                    nx = TU[1]*TV[2] - TU[2]*TV[1]
                    ny = TU[2]*TV[0] - TU[0]*TV[2]
                    nz = TU[0]*TV[1] - TU[1]*TV[0]
                    L = math.sqrt(nx*nx + ny*ny + nz*nz)
                    if L < 1e-12:                  # вырожденный угол патча (набалдашник)
                        uu = min(max(u, 1e-4), 1.0 - 1e-4)
                        vv = min(max(v, 1e-4), 1.0 - 1e-4)
                        _P, TU, TV = _patch_point(cp, uu, vv)
                        nx = TU[1]*TV[2] - TU[2]*TV[1]
                        ny = TU[2]*TV[0] - TU[0]*TV[2]
                        nz = TU[0]*TV[1] - TU[1]*TV[0]
                        L = math.sqrt(nx*nx + ny*ny + nz*nz) or 1.0
                    nx /= L; ny /= L; nz /= L
                    # Ньюэлл (z вверх) → наши оси (y вверх), поворот, det = +1.
                    # Нормаль ИНВЕРТИРУЕМ: параметризация патчей Ньюэлла даёт
                    # TU × TV внутрь тела (проверено: верх набалдашника давал −1).
                    # Намотка треугольников перевёрнута согласованно, ниже.
                    k = vo * 3
                    pos[k] = P[0]*s; pos[k+1] = P[2]*s; pos[k+2] = -P[1]*s
                    nrm[k] = -nx; nrm[k+1] = -nz; nrm[k+2] = ny
                    uvs[vo * 2] = u; uvs[vo * 2 + 1] = v
                    vo += 1
            row = N + 1
            for a in range(N):
                for b in range(N):
                    v00 = base + a*row + b; v10 = v00 + row
                    v01 = v00 + 1;          v11 = v10 + 1
                    idx[io] = v00; idx[io+1] = v11; idx[io+2] = v10; io += 3
                    idx[io] = v00; idx[io+1] = v01; idx[io+2] = v11; io += 3
        ch = {"normal": (3, nrm), "uv": (2, uvs)}
        return Mesh(pos, nv, idx, nt, ch, smoothing=_array.array("I", [1] * nt))
