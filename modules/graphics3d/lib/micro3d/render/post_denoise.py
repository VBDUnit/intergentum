# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.post_denoise — подавитель светлячков и шумодав (АРХ_ПОСТПРОЦЕСС §4; ТЗ П3).

Звенья графа (каждое — обычный `PostProcessor` со своей локальностью):
  `Fireflies`   — пиксель намного ярче окрестности (медиана + k·MAD и floor·медиана) срезается до
                  порога; `energy=True` — срезанное раздаётся соседям (сбором, без гонок тайлов);
  `Demodulate`  — освещённость = сцена / альбедо (текстура не мажется фильтром), `Remodulate` — назад;
  `Variance`    — дисперсия яркости освещённости: пространственная (окно 7×7) или из второго
                  момента `beauty.surface.m2` при известном числе сэмплов (`spp=`);
  `AtrousStep`  — итерация вейвлета «à trous» (B3-сплайн 5×5, шаг 2^i) с весами краёв по нормали,
                  расстоянию, альбедо и яркости (σ — от дисперсии), дисперсия переносится весами²;
  `NLMeans`     — нелокальные средние по патчам яркости (расстояние за вычетом дисперсии) × те же
                  веса гидов.
`Denoise` — СБОРКА (макро) звеньев одной строкой: демодуляция → дисперсия → À-trous ×N или NLM →
ремодуляция → (по умолчанию) пересвод `Display(output="color")`.
"""
import math

from ..core.errors import MalformedError
from .post import Display, Halo, PIXEL, PostMacro, PostProcessor, _out, _rows

_INF = float("inf")
_KR, _KG, _KB = 0.2126, 0.7152, 0.0722
_B3 = (1.0 / 16.0, 1.0 / 4.0, 3.0 / 8.0, 1.0 / 4.0, 1.0 / 16.0)
_EPS_ALB = 1e-3


def _lum(p, j):
    return _KR * p[j] + _KG * p[j + 1] + _KB * p[j + 2]


def _check_pos(name, v, allow_inf=False):
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        raise MalformedError("%s: a positive number" % name)
    if not (f > 0.0) or (f == _INF and not allow_inf):
        raise MalformedError("%s: a positive number" % name)
    return f


def _check_int(name, v, lo, hi):
    if isinstance(v, bool) or not isinstance(v, int) or not (lo <= v <= hi):
        raise MalformedError("%s: an integer in [%d, %d]" % (name, lo, hi))
    return v


def _scene_rgb(els, name, who):
    e = els[name]
    if e.referred != "scene" or e.comps < 3:
        raise MalformedError("%s: %r is not a scene color buffer (%s)" % (who, name, e.referred))


# ─────────────────────────────────────────────────────────────────────────────
# ПОДАВИТЕЛЬ СВЕТЛЯЧКОВ
# ─────────────────────────────────────────────────────────────────────────────

def _median(v):
    v.sort()
    n = len(v)
    return v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2])


class Fireflies(PostProcessor):
    """Светлячок — яркость L > max(медиана + k·MAD, floor·медиана) окрестности (2r+1)² без самого
    пикселя: цвет масштабируется до порога (оттенок сохраняется). `energy=True` — срезанный избыток
    раздаётся соседям окрестности поровну (сбором: пиксель прибавляет доли избытков светлячков
    вокруг) — поток кадра сохраняется. Выход — новая версия источника."""
    blurs_scene = True

    def __init__(self, source="beauty.surface", k=6.0, floor=3.0, radius=1, energy=False):
        self.source = source
        self.k = _check_pos("Fireflies.k", k, allow_inf=True)
        self.floor = _check_pos("Fireflies.floor", floor, allow_inf=True)
        self.radius = _check_int("Fireflies.radius", radius, 1, 8)
        self.energy = bool(energy)
        self.locality = Halo(2 * self.radius if self.energy else self.radius)

    locality = Halo(1)

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return (self.source,)

    def check(self, els):
        _scene_rgb(els, self.source, "Fireflies")

    def declare(self, els):
        return [_out(self.source, els[self.source].comps, "scene")]

    def _excess(self, src, W, H, x, y, c):
        """(масштаб ≤ 1, избыток RGB) пикселя (x, y): 1 и None — не светлячок."""
        r = self.radius
        i = y * W + x
        L = _lum(src, i * c)
        if L <= 0.0:
            return 1.0, None
        nb = []
        for dy in range(-r, r + 1):
            yy = y + dy
            if yy < 0 or yy >= H:
                continue
            for dx in range(-r, r + 1):
                xx = x + dx
                if (dx or dy) and 0 <= xx < W:
                    nb.append(_lum(src, (yy * W + xx) * c))
        if not nb:
            return 1.0, None
        med = _median(nb)
        mad = _median([abs(v - med) for v in nb])
        thr = max(med + self.k * mad, self.floor * med)
        if not (L > thr):
            return 1.0, None
        s = thr / L
        j = i * c
        return s, (src[j] * (1.0 - s), src[j + 1] * (1.0 - s), src[j + 2] * (1.0 - s))

    def work(self, rect):
        """Величина работы звена на тайл (её списывает `run`; из неё — честная цена тайла)."""
        return (rect[2] - rect[0]) * (rect[3] - rect[1]) * (2 * self.radius + 1) ** 2 * (4 if self.energy else 1) / 256.0

    def run(self, bufs, rect, params, h):
        src = bufs.read(self.source)
        W, H = bufs.width, bufs.height
        c = bufs.element(self.source).comps
        x0, y0, x1, y1 = rect
        r = self.radius
        h.stress()
        h.stress_amount(self.work(rect))
        out = []
        cache = {}

        def exc(x, y):
            k = (x, y)
            v = cache.get(k)
            if v is None:
                v = cache[k] = self._excess(src, W, H, x, y, c)
            return v
        for y in range(y0, y1):
            for x in range(x0, x1):
                s, _e = exc(x, y)
                j = (y * W + x) * c
                vals = [src[j + q] for q in range(c)]
                if s < 1.0:
                    vals[0] *= s; vals[1] *= s; vals[2] *= s
                if self.energy:
                    for dy in range(-r, r + 1):
                        yy = y + dy
                        if yy < 0 or yy >= H:
                            continue
                        for dx in range(-r, r + 1):
                            xx = x + dx
                            if not (dx or dy) or not (0 <= xx < W):
                                continue
                            s2, e2 = exc(xx, yy)
                            if e2 is None:
                                continue
                            nn = sum(1 for ddy in range(-r, r + 1) for ddx in range(-r, r + 1)
                                     if (ddx or ddy) and 0 <= xx + ddx < W and 0 <= yy + ddy < H)
                            vals[0] += e2[0] / nn; vals[1] += e2[1] / nn; vals[2] += e2[2] / nn
                out.append((j, vals))
        dst = bufs.write(self.source)
        for j, vals in out:
            for q in range(c):
                dst[j + q] = vals[q]


# ─────────────────────────────────────────────────────────────────────────────
# ДЕМОДУЛЯЦИЯ И ДИСПЕРСИЯ
# ─────────────────────────────────────────────────────────────────────────────

class Demodulate(PostProcessor):
    """Освещённость = сцена / альбедо по каналам (альбедо < 10⁻³ — пиксель как есть)."""
    locality = PIXEL

    def __init__(self, source="beauty.surface", albedo="albedo", output="denoise.irradiance"):
        self.source = source; self.albedo = albedo; self.output = output

    def inputs(self):
        return (self.source, self.albedo)

    def outputs(self):
        return (self.output,)

    def check(self, els):
        _scene_rgb(els, self.source, "Demodulate")

    def declare(self, els):
        return [_out(self.output, 3, "scene")]

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source); a = bufs.read(self.albedo); o = bufs.write(self.output)
        c = bufs.element(self.source).comps
        h.stress()
        h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 1024.0)
        for _y, x0, x1 in _rows(rect, bufs.width):
            for i in range(x0, x1):
                for q in range(3):
                    al = a[3 * i + q]
                    v = s[i * c + q]
                    o[3 * i + q] = v / al if al > _EPS_ALB else v


class Remodulate(PostProcessor):
    """Обратно: сцена = освещённость × альбедо (по тому же правилу порога), в версию `output`."""
    locality = PIXEL

    def __init__(self, source="denoise.irradiance", albedo="albedo", output="beauty.surface"):
        self.source = source; self.albedo = albedo; self.output = output

    def inputs(self):
        return (self.source, self.albedo)

    def outputs(self):
        return (self.output,)

    def declare(self, els):
        return [_out(self.output, 3, "scene")]

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source); a = bufs.read(self.albedo); o = bufs.write(self.output)
        h.stress()
        h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 1024.0)
        for _y, x0, x1 in _rows(rect, bufs.width):
            for i in range(x0, x1):
                for q in range(3):
                    al = a[3 * i + q]
                    v = s[3 * i + q]
                    o[3 * i + q] = v * al if al > _EPS_ALB else v


class Variance(PostProcessor):
    """Дисперсия яркости освещённости → `output` (1 компонента). По умолчанию — пространственная
    (окно 7×7 по пикселям с поверхностью); `spp` и `m2` — из второго момента: дисперсия среднего
    = (m2/f − (b/f)²)/(f·spp) / яркость(альбедо/f)²."""
    locality = Halo(3)

    def __init__(self, source="denoise.irradiance", valid="distance", output="denoise.variance", spp=None,
                 m2="beauty.surface.m2", beauty="beauty.surface", albedo="albedo", coverage="coverage.surface"):
        self.source = source; self.valid = valid; self.output = output
        self.spp = None if spp is None else _check_pos("Variance.spp", spp)
        self.m2 = m2; self.beauty = beauty; self.albedo = albedo; self.coverage = coverage

    def inputs(self):
        if self.spp is not None:
            return (self.source, self.valid, self.m2, self.beauty, self.albedo, self.coverage)
        return (self.source, self.valid)

    def outputs(self):
        return (self.output,)

    def declare(self, els):
        return [_out(self.output, 1, "data")]

    def work(self, rect):
        """Величина работы звена на тайл (её списывает `run`; из неё — честная цена тайла)."""
        return (rect[2] - rect[0]) * (rect[3] - rect[1]) * 49 / 256.0

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source); vd = bufs.read(self.valid); o = bufs.write(self.output)
        W, H = bufs.width, bufs.height
        x0, y0, x1, y1 = rect
        h.stress()
        h.stress_amount(self.work(rect))
        if self.spp is not None:
            m2 = bufs.read(self.m2); bb = bufs.read(self.beauty); al = bufs.read(self.albedo)
            fc = bufs.read(self.coverage)
            for y in range(y0, y1):
                for x in range(x0, x1):
                    i = y * W + x
                    f = fc[i]
                    if f <= 0.0:
                        o[i] = 0.0
                        continue
                    mu = _lum(bb, 3 * i) / f
                    var = max(0.0, _lum(m2, 3 * i) / f - mu * mu) / (f * self.spp)
                    la = _lum(al, 3 * i) / f
                    o[i] = var / (la * la) if la > _EPS_ALB else var
            return
        for y in range(y0, y1):
            for x in range(x0, x1):
                i = y * W + x
                if vd[i] == _INF:
                    o[i] = 0.0
                    continue
                n = 0; sm = 0.0; sq = 0.0
                for yy in range(max(0, y - 3), min(H, y + 4)):
                    for xx in range(max(0, x - 3), min(W, x + 4)):
                        q = yy * W + xx
                        if vd[q] == _INF:
                            continue
                        L = _lum(s, 3 * q)
                        n += 1; sm += L; sq += L * L
                mu = sm / n
                o[i] = max(0.0, sq / n - mu * mu)


# ─────────────────────────────────────────────────────────────────────────────
# ВЕСА ГИДОВ (общие À-trous и NLM)
# ─────────────────────────────────────────────────────────────────────────────

class _Guides:
    __slots__ = ("n", "d", "a", "sn", "sz", "sa")

    def __init__(self, bufs, normal, distance, albedo, sn, sz, sa):
        self.n = bufs.read(normal); self.d = bufs.read(distance); self.a = bufs.read(albedo)
        self.sn = sn; self.sz = sz; self.sa = sa

    def weight(self, p, q, dist_px):
        """Вес края гидов между пикселями p и q (смещение dist_px пикселей); 0 — сосед вне поверхности."""
        dq = self.d[q]
        if dq == _INF:
            return 0.0
        n = self.n
        nn = n[3 * p] * n[3 * q] + n[3 * p + 1] * n[3 * q + 1] + n[3 * p + 2] * n[3 * q + 2]
        if nn <= 0.0:
            return 0.0
        w = nn ** self.sn
        dp = self.d[p]
        w *= math.exp(-abs(dp - dq) / (self.sz * (dp * 0.01 * dist_px) + 1e-9))
        a = self.a
        da = abs(a[3 * p] - a[3 * q]) + abs(a[3 * p + 1] - a[3 * q + 1]) + abs(a[3 * p + 2] - a[3 * q + 2])
        return w * math.exp(-da / self.sa)


class AtrousStep(PostProcessor):
    """Итерация À-trous `level` (шаг 2^level): освещённость и её дисперсия → новые версии.
    `strength` — доля фильтрованного (0 — тождество)."""

    def __init__(self, level, source="denoise.irradiance", variance="denoise.variance", normal="normal",
                 distance="distance", albedo="albedo", sigma_l=4.0, sigma_n=128.0, sigma_z=1.0, sigma_a=0.1,
                 strength=1.0):
        self.level = _check_int("AtrousStep.level", level, 0, 12)
        self.source = source; self.variance = variance
        self.normal = normal; self.distance = distance; self.albedo = albedo
        self.sl = _check_pos("sigma_l", sigma_l); self.sn = _check_pos("sigma_n", sigma_n)
        self.sz = _check_pos("sigma_z", sigma_z); self.sa = _check_pos("sigma_a", sigma_a)
        try:
            self.strength = float(strength)
        except (TypeError, ValueError):
            raise MalformedError("strength: a number in [0, 1]")
        if not (0.0 <= self.strength <= 1.0):
            raise MalformedError("strength: a number in [0, 1]")
        self.locality = Halo(2 << self.level)

    locality = Halo(2)

    def inputs(self):
        return (self.source, self.variance, self.normal, self.distance, self.albedo)

    def outputs(self):
        return (self.source, self.variance)

    def declare(self, els):
        return [_out(self.source, 3, "scene"), _out(self.variance, 1, "data")]

    def work(self, rect):
        """Величина работы звена на тайл (её списывает `run`; из неё — честная цена тайла)."""
        return (rect[2] - rect[0]) * (rect[3] - rect[1]) * 25 * 4 / 256.0

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source); va = bufs.read(self.variance)
        g = _Guides(bufs, self.normal, self.distance, self.albedo, self.sn, self.sz, self.sa)
        W, H = bufs.width, bufs.height
        x0, y0, x1, y1 = rect
        st = 1 << self.level
        k = self.strength
        h.stress()
        h.stress_amount(self.work(rect))
        res = []
        for y in range(y0, y1):
            for x in range(x0, x1):
                p = y * W + x
                j = 3 * p
                if g.d[p] == _INF or k == 0.0:
                    res.append((p, s[j], s[j + 1], s[j + 2], va[p]))
                    continue
                Lp = _lum(s, j)
                sig = self.sl * math.sqrt(max(va[p], 0.0)) + 1e-6
                ws = 0.0; ar = ag = ab = 0.0; av = 0.0
                for ky in range(5):
                    yy = y + (ky - 2) * st
                    if yy < 0 or yy >= H:
                        continue
                    hy = _B3[ky]
                    for kx in range(5):
                        xx = x + (kx - 2) * st
                        if xx < 0 or xx >= W:
                            continue
                        q = yy * W + xx
                        dpx = st * math.hypot(kx - 2, ky - 2)
                        w = hy * _B3[kx] * (1.0 if q == p else g.weight(p, q, dpx))
                        if w <= 0.0:
                            continue
                        jq = 3 * q
                        w *= math.exp(-abs(Lp - _lum(s, jq)) / sig)
                        ws += w
                        ar += w * s[jq]; ag += w * s[jq + 1]; ab += w * s[jq + 2]
                        av += w * w * va[q]
                if ws <= 0.0:
                    res.append((p, s[j], s[j + 1], s[j + 2], va[p]))
                    continue
                fr = ar / ws; fg = ag / ws; fb = ab / ws
                res.append((p, s[j] + k * (fr - s[j]), s[j + 1] + k * (fg - s[j + 1]),
                            s[j + 2] + k * (fb - s[j + 2]), va[p] + k * (av / (ws * ws) - va[p])))
        o = bufs.write(self.source); ov = bufs.write(self.variance)
        for p, r, g_, b, v in res:
            o[3 * p] = r; o[3 * p + 1] = g_; o[3 * p + 2] = b; ov[p] = v


class NLMeans(PostProcessor):
    """Нелокальные средние: окно поиска (2·search+1)², патч (2·patch+1)²; расстояние патчей яркости
    за вычетом дисперсии, нормированное на k²·(var_p + var_q); × веса гидов."""

    def __init__(self, source="denoise.irradiance", variance="denoise.variance", normal="normal",
                 distance="distance", albedo="albedo", search=5, patch=1, k=0.5, sigma_n=128.0, sigma_z=1.0,
                 sigma_a=0.1, strength=1.0):
        self.source = source; self.variance = variance
        self.normal = normal; self.distance = distance; self.albedo = albedo
        self.search = _check_int("NLMeans.search", search, 1, 32)
        self.patch = _check_int("NLMeans.patch", patch, 0, 8)
        self.k = _check_pos("NLMeans.k", k)
        self.sn = _check_pos("sigma_n", sigma_n); self.sz = _check_pos("sigma_z", sigma_z)
        self.sa = _check_pos("sigma_a", sigma_a)
        try:
            self.strength = float(strength)
        except (TypeError, ValueError):
            raise MalformedError("strength: a number in [0, 1]")
        if not (0.0 <= self.strength <= 1.0):
            raise MalformedError("strength: a number in [0, 1]")
        self.locality = Halo(self.search + self.patch)

    locality = Halo(6)

    def inputs(self):
        return (self.source, self.variance, self.normal, self.distance, self.albedo)

    def outputs(self):
        return (self.source,)

    def declare(self, els):
        return [_out(self.source, 3, "scene")]

    def work(self, rect):
        """Величина работы звена на тайл (её списывает `run`; из неё — честная цена тайла)."""
        return (rect[2] - rect[0]) * (rect[3] - rect[1]) * (2 * self.search + 1) ** 2 * (2 * self.patch + 1) ** 2 / 256.0

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source); va = bufs.read(self.variance)
        g = _Guides(bufs, self.normal, self.distance, self.albedo, self.sn, self.sz, self.sa)
        W, H = bufs.width, bufs.height
        x0, y0, x1, y1 = rect
        S = self.search; P = self.patch
        k2 = self.k * self.k
        kk = self.strength
        h.stress()
        h.stress_amount(self.work(rect))
        L = {}

        def lum_at(xx, yy):
            xx = 0 if xx < 0 else (W - 1 if xx >= W else xx)
            yy = 0 if yy < 0 else (H - 1 if yy >= H else yy)
            q = yy * W + xx
            v = L.get(q)
            if v is None:
                v = L[q] = (_lum(s, 3 * q), va[q])
            return v
        res = []
        npatch = (2 * P + 1) ** 2
        for y in range(y0, y1):
            for x in range(x0, x1):
                p = y * W + x
                j = 3 * p
                if g.d[p] == _INF or kk == 0.0:
                    res.append((p, s[j], s[j + 1], s[j + 2]))
                    continue
                ws = 0.0; ar = ag = ab = 0.0
                wmax = 0.0
                cand = []
                for dy in range(-S, S + 1):
                    yy = y + dy
                    if yy < 0 or yy >= H:
                        continue
                    for dx in range(-S, S + 1):
                        xx = x + dx
                        if xx < 0 or xx >= W:
                            continue
                        q = yy * W + xx
                        if q == p:
                            continue
                        wg = g.weight(p, q, math.hypot(dx, dy))
                        if wg <= 0.0:
                            continue
                        d2 = 0.0
                        for oy in range(-P, P + 1):
                            for ox in range(-P, P + 1):
                                lp, vp = lum_at(x + ox, y + oy)
                                lq, vq = lum_at(xx + ox, yy + oy)
                                sv = vp + vq
                                d2 += ((lp - lq) ** 2 - sv) / (k2 * sv + 1e-10)
                        d2 /= npatch
                        cand.append((wg, d2 if d2 > 0.0 else 0.0, q))
                # веса нормируются — сдвиг расстояний на наименьшее не меняет их отношения, но не даёт
                # exp(−d²) обнулиться у выброса, непохожего ни на кого; вес самого пикселя — наибольший
                # из весов соседей (Буадес и др.), а не 1: одиночный выброс усредняется с лучшими
                if cand:
                    dmin = min(c_[1] for c_ in cand)
                    for wg, d2, q in cand:
                        w = wg * math.exp(dmin - d2)
                        if w > wmax:
                            wmax = w
                        jq = 3 * q
                        ws += w; ar += w * s[jq]; ag += w * s[jq + 1]; ab += w * s[jq + 2]
                wc = wmax if wmax > 0.0 else 1.0
                ws += wc; ar += wc * s[j]; ag += wc * s[j + 1]; ab += wc * s[j + 2]
                fr = ar / ws; fg = ag / ws; fb = ab / ws
                res.append((p, s[j] + kk * (fr - s[j]), s[j + 1] + kk * (fg - s[j + 1]),
                            s[j + 2] + kk * (fb - s[j + 2])))
        o = bufs.write(self.source)
        for p, r, g_, b in res:
            o[3 * p] = r; o[3 * p + 1] = g_; o[3 * p + 2] = b


# ─────────────────────────────────────────────────────────────────────────────
# СБОРКА
# ─────────────────────────────────────────────────────────────────────────────

class Denoise(PostMacro):
    """Шумодав одной строкой: `method` — "atrous" (по умолчанию) | "nlm"; источник — сцена ТОЛЬКО
    попаданий (`beauty.surface`); гиды — `normal`, `distance`, `albedo`; `demodulate` — по альбедо;
    `display=True` — в конце пересвод в `color`. `spp` — сэмплов на пиксель для дисперсии из
    второго момента (None — пространственная оценка)."""

    def __init__(self, method="atrous", source="beauty.surface", iterations=5, search=5, patch=1, k=0.5,
                 sigma_l=4.0, sigma_n=128.0, sigma_z=1.0, sigma_a=0.1, strength=1.0, demodulate=True,
                 display=True, spp=None):
        if method not in ("atrous", "nlm"):
            raise MalformedError("Denoise.method: atrous | nlm")
        self.method = method; self.source = source
        self.iterations = _check_int("Denoise.iterations", iterations, 1, 12)
        self.search = _check_int("Denoise.search", search, 1, 32)
        self.patch = _check_int("Denoise.patch", patch, 0, 8)
        self.k = k; self.sl = sigma_l; self.sn = sigma_n; self.sz = sigma_z; self.sa = sigma_a
        self.strength = strength; self.demodulate = bool(demodulate); self.display = bool(display)
        self.spp = spp
        self.expand()                                   # параметры звеньев — проверка сразу

    def persist_args(self):
        return {"method": self.method, "source": self.source, "iterations": self.iterations, "search": self.search,
                "patch": self.patch, "k": self.k, "sigma_l": self.sl, "sigma_n": self.sn, "sigma_z": self.sz,
                "sigma_a": self.sa, "strength": self.strength, "demodulate": self.demodulate, "display": self.display,
                "spp": self.spp}

    def expand(self):
        out = []
        if self.strength == 0.0:                        # нулевая сила — тождество (АРХ §2.7)
            return [Display(self.source, output="color")] if self.display else []
        irr = "denoise.irradiance" if self.demodulate else self.source
        if self.demodulate:
            out.append(Demodulate(self.source, "albedo", irr))
        out.append(Variance(irr, "distance", "denoise.variance", spp=self.spp, beauty=self.source))
        if self.method == "atrous":
            for i in range(self.iterations):
                out.append(AtrousStep(i, irr, "denoise.variance", sigma_l=self.sl, sigma_n=self.sn, sigma_z=self.sz,
                                      sigma_a=self.sa, strength=self.strength))
        else:
            out.append(NLMeans(irr, "denoise.variance", search=self.search, patch=self.patch, k=self.k,
                               sigma_n=self.sn, sigma_z=self.sz, sigma_a=self.sa, strength=self.strength))
        if self.demodulate:
            out.append(Remodulate(irr, "albedo", self.source))
        if self.display:
            out.append(Display(self.source, output="color"))
        return out
