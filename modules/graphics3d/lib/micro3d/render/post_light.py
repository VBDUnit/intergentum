# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.post_light — свет экранного пространства: SSAO и наложение AO (АРХ_ПОСТПРОЦЕСС §5; ТЗ П4),
свечение и туман (§6; ТЗ П5).

`SSAO` — дёшево и у любого рендерера: по `position` и `normal` (мир) соседей в экранном круге —
доля, загороженная поверхностью над касательной плоскостью точки в радиусе `radius` (единицы сцены).
`ApplyAO` — свет окружения (`environment`) сцены гасится долей закрытой полусферы: `src − env·(1 − ao)`.
"""
import math

from ..core.errors import MalformedError
from .post import Display, Halo, PIXEL, PostMacro, PostProcessor, _out, _rows
from ..scene.lights import R2_A1, R2_A2, hash32

_INV32 = 1.0 / 4294967296.0


def _pos(name, v, allow_zero=False):
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        raise MalformedError("%s: a positive number" % name)
    if not (f > 0.0 or (allow_zero and f == 0.0)) or f == float("inf"):
        raise MalformedError("%s: a positive number" % name)
    return f


class SSAO(PostProcessor):
    """Экранный AO: `samples` соседей в круге `radius_px` (R2, поворот по хешу пикселя — без узора и
    повторяемо); вклад соседа q — max(0, n·v̂ − bias), v = P(q) − P(p), если |v| < `radius`;
    ssao = 1 − 2·среднее вкладов (половина касательной полусферы закрыта стеной — 0.5), в [0, 1]."""

    def __init__(self, radius=0.5, radius_px=8, samples=16, bias=0.05, position="position", normal="normal",
                 output="ssao"):
        self.radius = _pos("SSAO.radius", radius)
        if isinstance(radius_px, bool) or not isinstance(radius_px, int) or not (1 <= radius_px <= 64):
            raise MalformedError("SSAO.radius_px: an integer in [1, 64]")
        if isinstance(samples, bool) or not isinstance(samples, int) or not (1 <= samples <= 256):
            raise MalformedError("SSAO.samples: an integer in [1, 256]")
        self.radius_px = radius_px; self.samples = samples
        self.bias = float(bias); self.position = position; self.normal = normal; self.output = output
        self.locality = Halo(radius_px)

    locality = Halo(8)

    def inputs(self):
        return (self.position, self.normal)

    def outputs(self):
        return (self.output,)

    def declare(self, els):
        return [_out(self.output, 1, "data", clear=(1.0,))]

    def work(self, rect):
        """Величина работы звена на тайл (её списывает `run`; из неё — честная цена тайла)."""
        return (rect[2] - rect[0]) * (rect[3] - rect[1]) * self.samples / 256.0

    def run(self, bufs, rect, params, h):
        P = bufs.read(self.position); N = bufs.read(self.normal); o = bufs.write(self.output)
        W, H = bufs.width, bufs.height
        x0, y0, x1, y1 = rect
        S = self.samples; Rp = self.radius_px; R = self.radius; bias = self.bias
        h.stress()
        h.stress_amount(self.work(rect))
        for y in range(y0, y1):
            for x in range(x0, x1):
                p = y * W + x
                nx = N[3 * p]; ny = N[3 * p + 1]; nz = N[3 * p + 2]
                if nx == 0.0 and ny == 0.0 and nz == 0.0:
                    o[p] = 1.0                          # промах — открыто
                    continue
                px_ = P[3 * p]; py_ = P[3 * p + 1]; pz_ = P[3 * p + 2]
                hsh = hash32(x, y)
                r1 = hsh * _INV32; r2 = hash32(hsh, 7) * _INV32
                acc = 0.0; cnt = 0
                for i in range(S):
                    u = (r1 + i * R2_A1) % 1.0; v = (r2 + i * R2_A2) % 1.0
                    rr = math.sqrt(u) * Rp; ph = 6.283185307179586 * v
                    qx = int(round(x + rr * math.cos(ph))); qy = int(round(y + rr * math.sin(ph)))
                    if qx < 0 or qx >= W or qy < 0 or qy >= H or (qx == x and qy == y):
                        continue
                    q = qy * W + qx
                    if N[3 * q] == 0.0 and N[3 * q + 1] == 0.0 and N[3 * q + 2] == 0.0:
                        cnt += 1                        # промах — открыто
                        continue
                    vx = P[3 * q] - px_; vy = P[3 * q + 1] - py_; vz = P[3 * q + 2] - pz_
                    d = math.sqrt(vx * vx + vy * vy + vz * vz)
                    cnt += 1
                    if d <= 1e-12 or d >= R:
                        continue
                    c = (nx * vx + ny * vy + nz * vz) / d - bias
                    if c > 0.0:
                        acc += c
                a = 1.0 - 2.0 * acc / cnt if cnt else 1.0
                o[p] = 0.0 if a < 0.0 else (1.0 if a > 1.0 else a)


class ApplyAO(PostProcessor):
    """Свет окружения сцены гасится AO: `output = source − environment·(1 − ao)` (по умолчанию —
    в новую версию `beauty.surface`; дальше — пересвод `Display(output="color")`). ao ≡ 1 — тождество."""
    locality = PIXEL

    def __init__(self, source="beauty.surface", environment="environment", ao="ao", output=None):
        self.source = source; self.environment = environment; self.ao = ao
        self.output = output or source

    def inputs(self):
        return (self.source, self.environment, self.ao)

    def outputs(self):
        return (self.output,)

    def check(self, els):
        for n in (self.source, self.environment):
            if els[n].referred != "scene" or els[n].comps < 3:
                raise MalformedError("ApplyAO: %r is not a scene color buffer" % n)

    def declare(self, els):
        return [_out(self.output, els[self.source].comps, "scene")]

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source); e = bufs.read(self.environment); a = bufs.read(self.ao)
        c = bufs.element(self.source).comps; ce = bufs.element(self.environment).comps
        h.stress()
        h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 1024.0)
        res = []
        for _y, x0, x1 in _rows(rect, bufs.width):
            for i in range(x0, x1):
                k = 1.0 - a[i]
                res.append((i, [s[i * c + q] - (e[i * ce + q] * k if q < 3 else 0.0) for q in range(c)]))
        o = bufs.write(self.output)
        for i, vals in res:
            for q in range(c):
                o[i * c + q] = vals[q]


# ─────────────────────────────────────────────────────────────────────────────
# СВЕЧЕНИЕ (АРХ_ПОСТПРОЦЕСС §6.1)
# ─────────────────────────────────────────────────────────────────────────────

_BIN = (1.0 / 16.0, 4.0 / 16.0, 6.0 / 16.0, 4.0 / 16.0, 1.0 / 16.0)
_KR, _KG, _KB = 0.2126, 0.7152, 0.0722


def _scene3(els, n, who):
    e = els[n]
    if e.referred != "scene" or e.comps < 3:
        raise MalformedError("%s: %r is not a scene color buffer (%s)" % (who, n, e.referred))


class BrightPass(PostProcessor):
    """Яркое над порогом: цвет × max(мягкое, L − T)/L, мягкое — квадратичный переход шириной 2·knee
    вокруг порога (knee 0 — жёсткий порог: яркость выхода ровно L − T)."""
    locality = PIXEL

    def __init__(self, source="beauty.surface", output="glow.bright", threshold=1.0, knee=0.5):
        self.source = source; self.output = output
        self.t = _pos("threshold", threshold)
        self.k = _pos("knee", knee, allow_zero=True)

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return (self.output,)

    def check(self, els):
        _scene3(els, self.source, "BrightPass")

    def declare(self, els):
        return [_out(self.output, 3, "scene")]

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source); o = bufs.write(self.output); c = bufs.element(self.source).comps
        T = self.t; K = self.k
        h.stress()
        h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 1024.0)
        for _y, x0, x1 in _rows(rect, bufs.width):
            for i in range(x0, x1):
                j = i * c
                L = _KR * s[j] + _KG * s[j + 1] + _KB * s[j + 2]
                w = 0.0
                if L > 0.0:
                    hard = L - T
                    if K > 0.0:
                        soft = L - T + K
                        soft = 0.0 if soft < 0.0 else (2 * K if soft > 2 * K else soft)
                        soft = soft * soft / (4.0 * K)
                        hard = soft if soft > hard else hard
                    w = hard / L if hard > 0.0 else 0.0
                o[3 * i] = s[j] * w; o[3 * i + 1] = s[j + 1] * w; o[3 * i + 2] = s[j + 2] * w


class BlurStep(PostProcessor):
    """Ступень каскада размытия: биномиальное ядро 5 отсчётов (1 4 6 4 1)/16 с шагом 2^level —
    по обеим осям (`direction=None`) или вдоль направления (dx, dy) (лучи блика). Веса отсчётов вне
    кадра — отбрасываются с перенормировкой. Выход — `output` (по умолчанию — версия источника)."""

    def __init__(self, source, level, direction=None, output=None):
        if isinstance(level, bool) or not isinstance(level, int) or not (0 <= level <= 12):
            raise MalformedError("BlurStep.level: an integer in [0, 12]")
        self.source = source; self.level = level; self.output = output or source
        if direction is not None:
            dx, dy = float(direction[0]), float(direction[1])
            n = math.hypot(dx, dy)
            if n == 0.0:
                raise MalformedError("BlurStep.direction: a non-zero vector")
            direction = (dx / n, dy / n)
        self.direction = direction
        self.locality = Halo(2 << level)

    locality = Halo(2)

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return (self.output,)

    def declare(self, els):
        return [_out(self.output, 3, els[self.source].referred)]

    def work(self, rect):
        """Величина работы звена на тайл (её списывает `run`; из неё — честная цена тайла)."""
        return (rect[2] - rect[0]) * (rect[3] - rect[1]) * (5 if self.direction else 25) / 256.0

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source)
        W, H = bufs.width, bufs.height
        x0, y0, x1, y1 = rect
        st = 1 << self.level
        h.stress()
        h.stress_amount(self.work(rect))
        if self.direction is None:
            taps = [((kx - 2) * st, (ky - 2) * st, _BIN[kx] * _BIN[ky]) for ky in range(5) for kx in range(5)]
        else:
            dx, dy = self.direction
            taps = [(int(round((k - 2) * st * dx)), int(round((k - 2) * st * dy)), _BIN[k]) for k in range(5)]
        res = []
        for y in range(y0, y1):
            for x in range(x0, x1):
                ws = 0.0; r = g = b = 0.0
                for ox, oy, w in taps:
                    xx = x + ox; yy = y + oy
                    if 0 <= xx < W and 0 <= yy < H:
                        q = 3 * (yy * W + xx)
                        ws += w; r += w * s[q]; g += w * s[q + 1]; b += w * s[q + 2]
                res.append((y * W + x, r / ws, g / ws, b / ws))
        o = bufs.write(self.output)
        for i, r, g, b in res:
            o[3 * i] = r; o[3 * i + 1] = g; o[3 * i + 2] = b


class AddScaled(PostProcessor):
    """`output = base + k · add` по RGB (свечение прибавкой к сцене; альфа и прочие компоненты — base)."""
    locality = PIXEL

    def __init__(self, base, add, k, output=None):
        self.base = base; self.add = add; self.k = float(k); self.output = output or base

    def inputs(self):
        return (self.base, self.add)

    def outputs(self):
        return (self.output,)

    def declare(self, els):
        return [_out(self.output, els[self.base].comps, els[self.base].referred)]

    def run(self, bufs, rect, params, h):
        b = bufs.read(self.base); a = bufs.read(self.add)
        c = bufs.element(self.base).comps; ca = bufs.element(self.add).comps
        k = self.k
        h.stress()
        h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 1024.0)
        res = []
        for _y, x0, x1 in _rows(rect, bufs.width):
            for i in range(x0, x1):
                res.append((i, [b[i * c + q] + (k * a[i * ca + q] if q < 3 else 0.0) for q in range(c)]))
        o = bufs.write(self.output)
        for i, vals in res:
            for q in range(c):
                o[i * c + q] = vals[q]


def _levels(radius):
    """Ступеней каскада, чтобы шаг последней ≥ радиус/2 (σ² каскада = Σ шагов²)."""
    n = 1
    while (1 << (n - 1)) * 2 < radius:
        n += 1
    return n


class Bloom(PostMacro):
    """Свечение (сцена, до отображения): яркое над порогом → каскад размытия до `radius` пикселей →
    прибавка × `intensity` к источнику; `display=True` — пересвод в `color`. intensity 0 или порог
    выше всего — тождество."""

    persist = ("threshold", "knee", "intensity", "radius", "source", "display")

    def __init__(self, threshold=1.0, knee=0.5, intensity=0.1, radius=16, source="beauty.surface", display=True):
        self.threshold = _pos("Bloom.threshold", threshold)
        self.knee = _pos("Bloom.knee", knee, allow_zero=True)
        self.intensity = float(intensity)
        if not (self.intensity >= 0.0):
            raise MalformedError("Bloom.intensity: ≥ 0")
        if isinstance(radius, bool) or not isinstance(radius, int) or not (1 <= radius <= 4096):
            raise MalformedError("Bloom.radius: an integer in [1, 4096]")
        self.radius = radius; self.source = source; self.display = bool(display)

    def expand(self):
        out = []
        if self.intensity > 0.0:
            out.append(BrightPass(self.source, "glow.bright", self.threshold, self.knee))
            out.extend(BlurStep("glow.bright", i) for i in range(_levels(self.radius)))
            out.append(AddScaled(self.source, "glow.bright", self.intensity))
        if self.display:
            out.append(Display(self.source, output="color"))
        return out


class GlareRays(PostProcessor):
    """Лучи-звёзды (АРХ_ПОСТПРОЦЕСС §6.1): РАЗБРОС от ярких пикселей `source` в окрестности
    Halo(length + 1) тайла — каждый кладёт вдоль n ОДНОСТОРОННИХ лучей (направления angle + 2πj/n)
    профиль w(t) ∝ (1 − t/length)², t = 1 … length, Σw = 1, по 1/n на луч, билинейно; в тайл
    пишется только своё. Источники — в порядке строк: сумма в пикселе от нарезки не зависит."""

    def __init__(self, source, streaks, length, angle=0.0, output="glare.rays"):
        if isinstance(streaks, bool) or not isinstance(streaks, int) or not (2 <= streaks <= 16):
            raise MalformedError("Glare.streaks: an integer in [2, 16]")
        if isinstance(length, bool) or not isinstance(length, int) or not (1 <= length <= 4096):
            raise MalformedError("Glare.length: an integer in [1, 4096]")
        self.source = source; self.streaks = streaks; self.length = length
        self.angle = float(angle); self.output = output
        self.locality = Halo(length + 1)

    locality = Halo(2)

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return (self.output,)

    def declare(self, els):
        return [_out(self.output, 3, "scene")]

    def tile_cost(self, rect):
        """Честная цена тайла: пол, проход по тайлу, строка ореола — `stress`, каждый светящийся
        пиксель ореола — лучи (`streaks × length`, верхняя граница: все пиксели ореола светятся)."""
        R = self.length + 1
        hw = (rect[2] - rect[0]) + 2 * R
        hh = (rect[3] - rect[1]) + 2 * R
        return (2.0 + (rect[2] - rect[0]) * (rect[3] - rect[1]) / 1024.0 + 3.0 * hh
                + hw * hh * (1.0 + self.streaks * self.length / 256.0))

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source)
        W, H = bufs.width, bufs.height
        x0, y0, x1, y1 = rect
        L = self.length; n = self.streaks
        tw = [(1.0 - t / float(L)) ** 2 for t in range(1, L + 1)]
        tot = sum(tw) * n
        tw = [w / tot for w in tw]
        dirs = [(math.cos(self.angle + 2.0 * math.pi * j / n), math.sin(self.angle + 2.0 * math.pi * j / n))
                for j in range(n)]
        R = L + 1
        h.stress()
        h.stress_amount((x1 - x0) * (y1 - y0) / 1024.0)
        tw_ = x1 - x0
        acc = [0.0] * ((x1 - x0) * (y1 - y0) * 3)
        for sy in range(max(0, y0 - R), min(H, y1 + R)):
            h.stress()
            for sx in range(max(0, x0 - R), min(W, x1 + R)):
                q = 3 * (sy * W + sx)
                r = s[q]; g = s[q + 1]; b = s[q + 2]
                if r == 0.0 and g == 0.0 and b == 0.0:
                    continue
                h.stress_amount(n * L / 256.0)
                for dx, dy in dirs:
                    for t in range(L):
                        fx = sx + dx * (t + 1); fy = sy + dy * (t + 1)
                        ix = math.floor(fx); iy = math.floor(fy)
                        if ix + 1 < x0 or ix >= x1 or iy + 1 < y0 or iy >= y1:
                            continue
                        ax = fx - ix; ay = fy - iy; w = tw[t]
                        for px, py, k in ((ix, iy, (1 - ax) * (1 - ay)), (ix + 1, iy, ax * (1 - ay)),
                                          (ix, iy + 1, (1 - ax) * ay), (ix + 1, iy + 1, ax * ay)):
                            if x0 <= px < x1 and y0 <= py < y1 and k:
                                j = 3 * ((py - y0) * tw_ + px - x0)
                                kw = k * w
                                acc[j] += kw * r; acc[j + 1] += kw * g; acc[j + 2] += kw * b
        o = bufs.write(self.output)
        for yy in range(y0, y1):
            for xx in range(x0, x1):
                j = 3 * ((yy - y0) * tw_ + xx - x0); q = 3 * (yy * W + xx)
                o[q] = acc[j]; o[q + 1] = acc[j + 1]; o[q + 2] = acc[j + 2]


class Glare(PostMacro):
    """Блик-звезда: яркое над порогом → `streaks` ОДНОСТОРОННИХ лучей (любое n в [2, 16]; первый —
    под углом `angle`) длиной `length` пикселей (`GlareRays`) → прибавка × intensity (энергия всех
    лучей = intensity · поток яркого)."""

    persist = ("threshold", "knee", "intensity", "length", "streaks", "angle", "source", "display")

    def __init__(self, threshold=1.0, knee=0.5, intensity=0.1, length=32, streaks=4, angle=0.0,
                 source="beauty.surface", display=True):
        self.threshold = _pos("Glare.threshold", threshold)
        self.knee = _pos("Glare.knee", knee, allow_zero=True)
        self.intensity = float(intensity)
        if not (self.intensity >= 0.0):
            raise MalformedError("Glare.intensity: ≥ 0")
        GlareRays("glow.bright", streaks, length, angle)              # проверка параметров — сразу
        self.length = length; self.streaks = streaks; self.angle = float(angle)
        self.source = source; self.display = bool(display)

    def expand(self):
        out = []
        if self.intensity > 0.0:
            out.append(BrightPass(self.source, "glow.bright", self.threshold, self.knee))
            out.append(GlareRays("glow.bright", self.streaks, self.length, self.angle))
            out.append(AddScaled(self.source, "glare.rays", self.intensity))
        if self.display:
            out.append(Display(self.source, output="color"))
        return out


# ─────────────────────────────────────────────────────────────────────────────
# ТУМАН (АРХ_ПОСТПРОЦЕСС §6.2)
# ─────────────────────────────────────────────────────────────────────────────

class _FogStep(PostProcessor):
    """Туман над сценой попаданий: T = exp(−τ), τ = σ·d (однородный) или интеграл σ·exp(−(y − h)/f)
    вдоль луча от глаза до точки (высотный, аналитически); `out = T·src + (1 − T)·цвет·f`
    (f — `coverage.surface`: доля попаданий в пикселе). Промахи не туманятся."""
    locality = PIXEL

    def __init__(self, source, density, color, height, falloff, eye):
        self.source = source; self.density = density; self.color = color
        self.height = height; self.falloff = falloff; self.eye = eye

    def inputs(self):
        base = (self.source, "distance", "coverage.surface")
        return base + (("position",) if self.height is not None else ())

    def outputs(self):
        return (self.source,)

    def check(self, els):
        _scene3(els, self.source, "Fog")

    def declare(self, els):
        return [_out(self.source, els[self.source].comps, "scene")]

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source); d = bufs.read("distance"); fc = bufs.read("coverage.surface")
        P = bufs.read("position") if self.height is not None else None
        c = bufs.element(self.source).comps
        sig = self.density; col = self.color
        h.stress()
        h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 1024.0)
        res = []
        for _y, x0, x1 in _rows(rect, bufs.width):
            for i in range(x0, x1):
                f = fc[i]; dist = d[i]
                vals = [s[i * c + q] for q in range(c)]
                if f > 0.0 and dist != float("inf") and sig > 0.0:
                    if P is None:
                        tau = sig * dist
                    else:
                        fall = self.falloff
                        y0 = self.eye[1]; y1 = P[3 * i + 1] / f if f < 1.0 else P[3 * i + 1]
                        dy = (y1 - y0) / fall
                        base = math.exp(-(y0 - self.height) / fall)
                        tau = sig * dist * base * ((1.0 - math.exp(-dy)) / dy if abs(dy) > 1e-9 else 1.0)
                    t = math.exp(-tau)
                    for q in range(3):
                        vals[q] = t * vals[q] + (1.0 - t) * col[q] * f
                res.append((i, vals))
        o = bufs.write(self.source)
        for i, vals in res:
            for q in range(c):
                o[i * c + q] = vals[q]


class Fog(PostMacro):
    """Туман: `density` σ (1/единица сцены), `color` (сцена, RGB); `height`/`falloff`/`eye` — высотный
    (σ·exp(−(y − height)/falloff), `eye` — позиция камеры). density 0 — тождество."""

    def __init__(self, density=0.1, color=(0.5, 0.5, 0.5), height=None, falloff=1.0, eye=None,
                 source="beauty.surface", display=True):
        try:
            self.density = float(density)
        except (TypeError, ValueError):
            raise MalformedError("Fog.density: ≥ 0")
        if not (self.density >= 0.0) or self.density == float("inf"):
            raise MalformedError("Fog.density: finite ≥ 0")
        self.color = tuple(float(v) for v in color)[:3]
        if height is not None:
            if eye is None:
                raise MalformedError("Fog: height fog needs the eye position (eye=(x, y, z) of the camera)")
            self.falloff = _pos("Fog.falloff", falloff)
            self.height = float(height)
            self.eye = tuple(float(v) for v in eye)[:3]
        else:
            self.height = None; self.falloff = 1.0; self.eye = None
        self.source = source; self.display = bool(display)

    def expand(self):
        out = []
        if self.density > 0.0:
            out.append(_FogStep(self.source, self.density, self.color, self.height, self.falloff, self.eye))
        if self.display:
            out.append(Display(self.source, output="color"))
        return out
