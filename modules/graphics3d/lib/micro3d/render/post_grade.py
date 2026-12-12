# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.post_grade — цветокор и линза (АРХ_ПОСТПРОЦЕСС §7; ТЗ П6).

Сцена (до отображения, линейный свет): `ChannelGain`, `WhiteBalance` (множители по цветовой
температуре `core.colorspace.kelvin_rgb`), `AutoExposure` (лог-средняя попаданий свёрткой → EV,
отчёт в `RenderResult.post`), `Vignette` (физическая cos⁴θ по `local_dir` камеры или
художественная). Отображение (`color`, премультиплицирован): цветовые звенья — над rgb/a
(`Curves`, `Levels`, `Saturation`, `Contrast`, `LUT` из `.cube`), пространственные — над
премультиплицированным (`ChromaticAberration`, `Grain`, `Sharpen`). Нейтральные параметры —
бит-в-бит (наблюдатель `test_post_invariants`).
"""
import math
from array import array
from functools import partial

from ..core import host as _host
from ..core.colorspace import kelvin_rgb, linear_to_srgb, srgb_to_linear
from ..core.errors import MalformedError, UnsupportedError, AbstractMethodError
from ..core.limits import _builder_h
from .display import REC709
from .post import Display, Halo, PIXEL, PostMacro, PostProcessor, _out, _rows
from ..scene.cameras import Camera
from ..scene.lights import hash32

_KR, _KG, _KB = REC709
_FIX = 4294967296.0                                   # фиксированная точка суммы логарифмов (2⁻³²)
_INV32 = 1.0 / 4294967296.0


def _num(name, v, lo=None, hi=None, lo_open=False):
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        raise MalformedError("%s: a number" % name)
    if f != f or abs(f) == float("inf"):
        raise MalformedError("%s: a finite number" % name)
    if lo is not None and (f < lo or (lo_open and f == lo)):
        raise MalformedError("%s: %s %g" % (name, ">" if lo_open else "≥", lo))
    if hi is not None and f > hi:
        raise MalformedError("%s: ≤ %g" % (name, hi))
    return f


def _int(name, v, lo, hi):
    if isinstance(v, bool) or not isinstance(v, int) or not (lo <= v <= hi):
        raise MalformedError("%s: an integer in [%d, %d]" % (name, lo, hi))
    return v


def _scene_color(els, n, who):
    e = els[n]
    if e.referred != "scene" or e.comps < 3:
        raise MalformedError("%s: %r is not a scene color buffer (%s)" % (who, n, e.referred))


def _display_color(els, n, who):
    e = els[n]
    if e.referred != "display" or e.comps < 3:
        raise MalformedError("%s: %r is not a display color buffer (%s); the scene — before Display" % (who, n, e.referred))


def _clamp01(v):
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)


# ─────────────────────────────────────────────────────────────────────────────
# СЦЕНА: множители, баланс белого, автоэкспозиция, виньетка
# ─────────────────────────────────────────────────────────────────────────────

class ChannelGain(PostProcessor):
    """`output = source × gains` по RGB (прочие компоненты — как есть); (1, 1, 1) — тождество."""
    locality = PIXEL

    def __init__(self, source, gains, output=None):
        g = tuple(gains)
        if len(g) != 3:
            raise MalformedError("ChannelGain.gains: three multipliers")
        self.gains = (_num("gain", g[0]), _num("gain", g[1]), _num("gain", g[2]))
        self.source = source; self.output = output or source

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return (self.output,)

    def check(self, els):
        _scene_color(els, self.source, "ChannelGain")

    def declare(self, els):
        return [_out(self.output, els[self.source].comps, "scene")]

    def run(self, bufs, rect, params, h):
        _gain_rect(bufs, self.source, self.output, rect, self.gains, h)


def _gain_rect(bufs, source, output, rect, gains, h):
    s = bufs.read(source); c = bufs.element(source).comps
    gr, gg, gb = gains
    h.stress()
    h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 1024.0)
    res = []
    for _y, x0, x1 in _rows(rect, bufs.width):
        for i in range(x0, x1):
            j = i * c
            res.append((j, s[j] * gr, s[j + 1] * gg, s[j + 2] * gb, [s[j + q] for q in range(3, c)]))
    o = bufs.write(output)
    for j, r, g, b, rest in res:
        o[j] = r; o[j + 1] = g; o[j + 2] = b
        for q, v in enumerate(rest):
            o[j + 3 + q] = v


class WhiteBalance(PostMacro):
    """Баланс белого: сцена, снятая под светом цветовой температуры `temperature` K (и `tint` — Duv),
    приводится к белому 6504 K — множители 1/`kelvin_rgb(T, tint)`, нормированные так, что яркость
    Rec.709 серого под этим светом не меняется. (6504, 0) — множители ровно 1."""

    persist = ("temperature", "tint", "source", "display")

    def __init__(self, temperature=6504.0, tint=0.0, source="beauty.surface", display=True):
        k = kelvin_rgb(temperature, tint)
        n = (_KR * k[0] + _KG * k[1] + _KB * k[2]) / (_KR + _KG + _KB)
        self.gains = (n / k[0], n / k[1], n / k[2])
        self.temperature = float(temperature); self.tint = float(tint)
        self.source = source; self.display = bool(display)

    def expand(self):
        out = [ChannelGain(self.source, self.gains)]
        if self.display:
            out.append(Display(self.source, output="color"))
        return out


class AutoExposureStep(PostProcessor):
    """Автоэкспозиция: свёртка — лог-средняя яркость ПОПАДАНИЙ (source/f, f = `coverage.surface`)
    суммой логарифмов в фиксированной точке (сумма целых ассоциативна — нарезка тайлов не меняет
    результат); EV = log₂(key/L̄) в [ev_min, ev_max]; выход — source × 2^EV. Отчёт `note` — в
    главном (`merge`)."""
    locality = PIXEL
    needs_gather = True
    partial_bytes = 512  # Four integer accumulators, report tuple, mapping and merge references.

    def __init__(self, source="beauty.surface", key=0.18, ev_min=-32.0, ev_max=32.0, output=None):
        self.key = _num("AutoExposure.key", key, 0.0, lo_open=True)
        self.ev_min = _num("AutoExposure.ev_min", ev_min, -64.0, 64.0)
        self.ev_max = _num("AutoExposure.ev_max", ev_max, -64.0, 64.0)
        if self.ev_max < self.ev_min:
            raise MalformedError("AutoExposure: ev_max ≥ ev_min")
        self.source = source; self.output = output or source
        self.note = None

    def inputs(self):
        return (self.source, "coverage.surface")

    def outputs(self):
        return (self.output,)

    def check(self, els):
        _scene_color(els, self.source, "AutoExposure")

    def declare(self, els):
        return [_out(self.output, els[self.source].comps, "scene")]

    def gather(self, bufs, rect):
        s = bufs.read(self.source); fc = bufs.read("coverage.surface"); c = bufs.element(self.source).comps
        acc = valid = covered = invalid = 0
        for _y, x0, x1 in _rows(rect, bufs.width):
            for i in range(x0, x1):
                f = fc[i]
                if f > 0.0:
                    covered += 1
                    j = i * c
                    lum = (_KR * s[j] + _KG * s[j + 1] + _KB * s[j + 2]) / f
                    if not math.isfinite(lum):
                        invalid += 1
                    elif lum > 0.0:
                        acc += round(math.log2(lum) * _FIX)
                        valid += 1
        return acc, valid, covered, invalid

    def merge(self, partials):
        acc = valid = covered = invalid = 0
        for subtotal, count, hits, bad in partials:
            acc += subtotal
            valid += count
            covered += hits
            invalid += bad
        lavg = required = None
        ev = 0.0
        if valid:
            log_mean = acc / _FIX / valid
            lavg = 2.0 ** log_mean
            required = math.log2(self.key) - log_mean
            ev = min(self.ev_max, max(self.ev_min, required))
            status = "limited" if ev != required else "ok"
        elif not covered:
            status = "no_surface"
        elif invalid:
            status = "invalid_signal"
        else:
            status = "no_signal"
        self.note = {"stage": "AutoExposure", "ev": ev, "required_ev": required,
                     "log_average": lavg, "pixels": covered, "valid_pixels": valid,
                     "invalid_pixels": invalid, "key": self.key, "status": status}
        return 2.0 ** ev

    def run(self, bufs, rect, params, h):
        k = 1.0 if params is None else params
        _gain_rect(bufs, self.source, self.output, rect, (k, k, k), h)


class SceneExposureDisplay(Display):
    """Meter the linear surface and recompose color without changing HDR elements."""
    needs_gather = True
    partial_bytes = AutoExposureStep.partial_bytes

    def __init__(self, base_gain, display):
        super().__init__("beauty.surface", output="color")
        self.meter = AutoExposureStep()
        self.display = display
        self.base_gain = base_gain
        self.note = None

    def gather(self, bufs, rect):
        return self.meter.gather(bufs, rect)

    def merge(self, partials):
        self.meter.merge(partials)
        self.note = dict(self.meter.note)
        required = self.note["required_ev"]
        if required is None or not (0 < self.base_gain < math.inf):
            self.note["ev"] = 0.0
            return 1.0
        required -= math.log2(self.base_gain)
        ev = min(self.meter.ev_max, max(self.meter.ev_min, required))
        self.note.update(required_ev=required, ev=ev, display_gain=self.display[0] * 2.0 ** ev, status="ok" if ev == required else "limited")
        return 2.0 ** ev

    def run(self, bufs, rect, params, h):
        self._recompose(bufs, rect, h, params, self.display)


class AutoExposure(PostMacro):
    """Автоэкспозиция (сборка): `AutoExposureStep` + пересвод в `color`."""

    def __init__(self, key=0.18, ev_min=-32.0, ev_max=32.0, source="beauty.surface", display=True):
        AutoExposureStep(source, key, ev_min, ev_max)           # проверка параметров — сразу
        self.key = key; self.ev_min = ev_min; self.ev_max = ev_max
        self.source = source; self.display = bool(display)

    def expand(self):
        out = [AutoExposureStep(self.source, self.key, self.ev_min, self.ev_max)]
        if self.display:
            out.append(Display(self.source, output="color"))
        return out


def _cam_payload(camera):
    cam = getattr(camera, "payload", camera)
    if not isinstance(cam, Camera):
        raise MalformedError("Vignette: physical=True needs a camera (a camera node or a Camera)")
    return cam


class VignetteStep(PostProcessor):
    """Виньетка на RGB буфера (прочие компоненты — как есть): физическая — cos⁴θ, θ — угол луча
    пикселя к оси камеры (`camera.local_dir`); художественная — 1 − amount·r^falloff, r —
    расстояние центра пикселя от центра кадра в полудиагоналях (зажим ≥ 0)."""
    locality = PIXEL

    def __init__(self, source, amount=0.0, falloff=2.0, physical=False, camera=None):
        self.amount = _num("Vignette.amount", amount, 0.0, 1.0)
        self.falloff = _num("Vignette.falloff", falloff, 0.0, 64.0, lo_open=True)
        self.physical = bool(physical)
        self.camera = _cam_payload(camera) if self.physical else None
        self.source = source

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return (self.source,)

    def check(self, els):
        if els[self.source].comps < 3:
            raise MalformedError("Vignette: %r is not a color buffer" % self.source)

    def declare(self, els):
        e = els[self.source]
        return [_out(self.source, e.comps, e.referred)]

    def factor(self, x, y, W, H):
        if self.physical:
            d = self.camera.local_dir(2.0 * (x + 0.5) / W - 1.0, 1.0 - 2.0 * (y + 0.5) / H, W / float(H))
            if d is None:
                return 1.0
            c = -d[2] / math.sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2])
            return c * c * c * c if c > 0.0 else 0.0
        cx = W * 0.5; cy = H * 0.5
        r = math.hypot(x + 0.5 - cx, y + 0.5 - cy) / math.hypot(cx, cy)
        f = 1.0 - self.amount * r ** self.falloff
        return f if f > 0.0 else 0.0

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source); c = bufs.element(self.source).comps
        W, H = bufs.width, bufs.height
        h.stress()
        h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 512.0)
        res = []
        for y in range(rect[1], rect[3]):
            for x in range(rect[0], rect[2]):
                k = self.factor(x, y, W, H)
                j = (y * W + x) * c
                res.append((j, s[j] * k, s[j + 1] * k, s[j + 2] * k, [s[j + q] for q in range(3, c)]))
        o = bufs.write(self.source)
        for j, r, g, b, rest in res:
            o[j] = r; o[j + 1] = g; o[j + 2] = b
            for q, v in enumerate(rest):
                o[j + 3 + q] = v


class Vignette(PostMacro):
    """Виньетка (сборка): гасит `source` (сцена попаданий) и — при пересводе — `backdrop` (фон линзы
    темнеет тоже), затем `Display(output="color")`."""

    def __init__(self, amount=0.0, falloff=2.0, physical=False, camera=None, source="beauty.surface",
                 display=True):
        self._step = VignetteStep(source, amount, falloff, physical, camera)
        self.source = source; self.display = bool(display)

    def expand(self):
        st = self._step
        out = [VignetteStep(self.source, st.amount, st.falloff, st.physical, st.camera)]
        if self.display:
            out.append(VignetteStep("backdrop", st.amount, st.falloff, st.physical, st.camera))
            out.append(Display(self.source, output="color"))
        return out


# ─────────────────────────────────────────────────────────────────────────────
# ОТОБРАЖЕНИЕ: цветовые звенья над rgb/a
# ─────────────────────────────────────────────────────────────────────────────

class _DisplayColor(PostProcessor):
    """Цветовое звено отображения: rgb/a → (sRGB-кодирование, `encoded=True`) → `_rgb` → зажим [0, 1]
    → (декодирование) → ×a; a = 0 — как есть; альфа и прочие компоненты — как есть. Новая версия
    `source`. Кадр отображения линеен (кодируется в sRGB при записи PNG); кривые, уровни, LUT —
    по смыслу над ЗАКОДИРОВАННЫМИ значениями (как у microimg и любого редактора)."""
    locality = PIXEL
    cost = 1.0
    encoded = True

    def _enc(self, encoded):
        self.encoded = bool(encoded)

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return (self.source,)

    def check(self, els):
        _display_color(els, self.source, type(self).__name__)

    def declare(self, els):
        return [_out(self.source, els[self.source].comps, "display")]

    def _rgb(self, r, g, b):
        raise AbstractMethodError()

    def work(self, rect):
        """Величина работы звена на тайл (её списывает `run`; из неё — честная цена тайла)."""
        return (rect[2] - rect[0]) * (rect[3] - rect[1]) * self.cost / 1024.0

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source); c = bufs.element(self.source).comps
        h.stress()
        h.stress_amount(self.work(rect))
        fn = self._rgb
        if self.encoded:
            raw = fn
            enc = linear_to_srgb; dec = srgb_to_linear

            def fn(r, g, b):
                r, g, b = raw(enc(r), enc(g), enc(b))
                return dec(_clamp01(r)), dec(_clamp01(g)), dec(_clamp01(b))
        res = []
        for _y, x0, x1 in _rows(rect, bufs.width):
            for i in range(x0, x1):
                j = i * c
                a = s[j + 3] if c >= 4 else 1.0
                if a > 0.0:
                    if a == 1.0:
                        r, g, b = fn(s[j], s[j + 1], s[j + 2])
                        res.append((j, _clamp01(r), _clamp01(g), _clamp01(b)))
                    else:
                        ia = 1.0 / a
                        r, g, b = fn(s[j] * ia, s[j + 1] * ia, s[j + 2] * ia)
                        res.append((j, _clamp01(r) * a, _clamp01(g) * a, _clamp01(b) * a))
                else:
                    res.append((j, s[j], s[j + 1], s[j + 2]))
        o = bufs.write(self.source)
        for j, r, g, b in res:
            o[j] = r; o[j + 1] = g; o[j + 2] = b
        for _y, x0, x1 in _rows(rect, bufs.width):
            for i in range(x0, x1):
                for q in range(3, c):
                    o[i * c + q] = s[i * c + q]


def _points(pts, who):
    try:
        p = sorted((_clamp01(float(x)), _clamp01(float(y))) for x, y in pts)
    except (TypeError, ValueError):
        raise MalformedError("%s: points (x, y)" % who)
    if not p:
        raise MalformedError("%s: at least one point is needed" % who)
    if any(v != v for xy in p for v in xy):
        raise MalformedError("%s: points are finite numbers" % who)
    return tuple(p)


def _piecewise(pts, x):
    """Кусочно-линейная кривая по точкам (за краями — значение крайней точки)."""
    if x <= pts[0][0]:
        return pts[0][1]
    if x >= pts[-1][0]:
        return pts[-1][1]
    for k in range(1, len(pts)):
        x1, y1 = pts[k]
        if x <= x1:
            x0, y0 = pts[k - 1]
            if x1 == x0:
                return y1
            return y0 + (y1 - y0) * ((x - x0) / (x1 - x0))
    return pts[-1][1]


class Curves(_DisplayColor):
    """Кривые: `points` — одна кривая на R, G, B; `channels` — {0|1|2: точки} по каналам (прочие —
    как есть). Кривая — кусочно-линейная по точкам в [0, 1] (как microimg)."""

    def __init__(self, points=None, channels=None, source="color", encoded=True):
        self._enc(encoded)
        if (points is None) == (channels is None):
            raise MalformedError("Curves: points OR channels")
        if points is not None:
            p = _points(points, "Curves")
            self.pts = (p, p, p)
        else:
            ch = dict(channels)
            if not ch or any(k not in (0, 1, 2) for k in ch):
                raise MalformedError("Curves.channels: keys 0, 1, 2 (R, G, B)")
            self.pts = tuple(_points(ch[k], "Curves") if k in ch else None for k in (0, 1, 2))
        self.source = source

    @property
    def curves(self):
        return [partial(_piecewise, p) if p is not None else (lambda x: x) for p in self.pts]

    def _rgb(self, r, g, b):
        pr, pg, pb = self.pts
        return (_piecewise(pr, r) if pr else r, _piecewise(pg, g) if pg else g, _piecewise(pb, b) if pb else b)


class Levels(_DisplayColor):
    """Уровни: t = (x − in_black)/(in_white − in_black) в [0, 1], t^(1/gamma), out_black + t·(out_white −
    out_black) (формула microimg)."""

    def __init__(self, in_black=0.0, in_white=1.0, gamma=1.0, out_black=0.0, out_white=1.0, source="color",
                 encoded=True):
        self._enc(encoded)
        self.ib = _num("Levels.in_black", in_black); self.iw = _num("Levels.in_white", in_white)
        if self.iw <= self.ib:
            raise MalformedError("Levels: in_white > in_black")
        self.g = _num("Levels.gamma", gamma, 0.0, lo_open=True)
        self.ob = _num("Levels.out_black", out_black); self.ow = _num("Levels.out_white", out_white)
        self.source = source

    def persist_args(self):
        return {"in_black": self.ib, "in_white": self.iw, "gamma": self.g, "out_black": self.ob,
                "out_white": self.ow, "source": self.source, "encoded": self.encoded}

    def _one(self, x):
        t = (x - self.ib) / (self.iw - self.ib)
        t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
        if self.g != 1.0 and t > 0.0:
            t = t ** (1.0 / self.g)
        return self.ob + t * (self.ow - self.ob)

    def _rgb(self, r, g, b):
        return self._one(r), self._one(g), self._one(b)


class Saturation(_DisplayColor):
    """Насыщенность вокруг яркости Rec.709: Y + s·(x − Y); s = 0 — ч/б, 1 — тождество."""

    persist = ("s", "source", "encoded")

    def __init__(self, s=1.0, source="color", encoded=True):
        self._enc(encoded)
        self.s = _num("Saturation.s", s, 0.0, 16.0); self.source = source

    def _rgb(self, r, g, b):
        Y = _KR * r + _KG * g + _KB * b
        s = self.s
        return Y + s * (r - Y), Y + s * (g - Y), Y + s * (b - Y)


class Contrast(_DisplayColor):
    """Контраст вокруг опорной: p + c·(x − p); c = 1 — тождество."""

    def __init__(self, c=1.0, pivot=0.5, source="color", encoded=True):
        self._enc(encoded)
        self.c = _num("Contrast.c", c, 0.0, 16.0); self.p = _num("Contrast.pivot", pivot, 0.0, 1.0)
        self.source = source

    def persist_args(self):
        return {"c": self.c, "pivot": self.p, "source": self.source, "encoded": self.encoded}

    def _rgb(self, r, g, b):
        c = self.c; p = self.p
        return p + c * (r - p), p + c * (g - p), p + c * (b - p)


# ─────────────────────────────────────────────────────────────────────────────
# LUT .cube
# ─────────────────────────────────────────────────────────────────────────────

class Cube:
    """3D LUT: `size` N, домен `lo`/`hi` (RGB), таблица N³·3 (r — быстрее всех)."""
    __slots__ = ("size", "lo", "hi", "data")

    def __init__(self, size, lo, hi, data):
        self.size = size; self.lo = tuple(lo); self.hi = tuple(hi); self.data = data


_CUBE_MAX = 256


def parse_cube(text, h=None):
    """Текст `.cube` → `Cube` (враждебный вход, АРХ_ПОСТПРОЦЕСС §9): длина текста — заряд до разбора;
    размер N по заголовку — гормоном (N³ строк) ДО чтения строк; числа — конечные; строк ровно N³;
    `LUT_1D_SIZE` — UnsupportedError; прочие ключевые слова (TITLE …) — пропуск."""
    h = _builder_h(h)
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8", "replace")
    if not isinstance(text, str):
        raise MalformedError("parse_cube: text")
    h.stress()
    h.stress_amount(len(text) / 64.0)
    h.charge(len(text) * 2)
    lines = text.splitlines()
    size = None; lo = (0.0, 0.0, 0.0); hi = (1.0, 1.0, 1.0)
    body = 0
    for k, ln in enumerate(lines):
        t = ln.strip()
        if not t or t.startswith("#"):
            continue
        w = t.split()
        key = w[0].upper()
        if key == "LUT_1D_SIZE":
            raise UnsupportedError("parse_cube: 1D LUT is not supported (only LUT_3D_SIZE)")
        if key == "LUT_3D_SIZE":
            if len(w) != 2 or not w[1].isdigit():
                raise MalformedError("parse_cube: LUT_3D_SIZE N")
            n = int(w[1])
            h.bits_cost(n, 30)
            h.stress_amount(n * n * n / 16.0)            # N³ строк — до их чтения
            h.charge(n * n * n * 3 * 8)
            if not (2 <= n <= _CUBE_MAX):
                raise MalformedError("parse_cube: LUT_3D_SIZE in [2, %d]" % _CUBE_MAX)
            size = n
        elif key in ("DOMAIN_MIN", "DOMAIN_MAX"):
            v = _triple(w[1:], k)
            if key == "DOMAIN_MIN":
                lo = v
            else:
                hi = v
        elif key[0].isalpha() and key not in ("NAN", "INF", "INFINITY", "E"):
            continue                                   # TITLE и прочие ключевые слова
        else:
            body = k
            break
    else:
        body = len(lines)
    if size is None:
        raise MalformedError("parse_cube: no LUT_3D_SIZE")
    if any(hi[q] <= lo[q] for q in range(3)):
        raise MalformedError("parse_cube: DOMAIN_MAX > DOMAIN_MIN")
    need = size ** 3
    data = array("d")
    for k in range(body, len(lines)):
        t = lines[k].strip()
        if not t or t.startswith("#"):
            continue
        if len(data) >= need * 3:
            raise MalformedError("parse_cube: more lines than N³ = %d" % need)
        data.extend(_triple(t.split(), k))
    if len(data) != need * 3:
        raise MalformedError("parse_cube: %d lines, N³ = %d needed" % (len(data) // 3, need))
    return Cube(size, lo, hi, data)


def _triple(w, k):
    if len(w) != 3:
        raise MalformedError("parse_cube: line %d — three numbers" % (k + 1))
    try:
        v = tuple(float(x) for x in w)
    except ValueError:
        raise MalformedError("parse_cube: line %d — not numbers" % (k + 1))
    if any(x != x or abs(x) == float("inf") for x in v):
        raise MalformedError("parse_cube: line %d — numbers are not finite" % (k + 1))
    return v


def identity_cube(n, h=None):
    """Тождественный куб N³ (узлы i/(N − 1)) — образец и основа своих LUT."""
    n = _int("identity_cube.n", n, 2, _CUBE_MAX)
    h = _builder_h(h)
    h.stress()
    h.stress_amount(n * n * n / 16.0)
    h.charge(n * n * n * 3 * 8)
    s = n - 1
    data = array("d")
    for b in range(n):
        for g in range(n):
            for r in range(n):
                data.extend((r / s, g / s, b / s))
    return Cube(n, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0), data)


def _lerp(a, b, t):
    return a + (b - a) * t


class LUT(_DisplayColor):
    """3D LUT (`.cube`): `cube=` (Cube), `path=` (файл; размер — заряд до чтения) или `text=`;
    вход нормируется доменом, трилинейная интерполяция."""
    cost = 4.0

    def __init__(self, cube=None, path=None, text=None, source="color", encoded=True, h=None):
        self._enc(encoded)
        given = [v is not None for v in (cube, path, text)]
        if sum(given) != 1:
            raise MalformedError("LUT: exactly one of cube=, path=, text=")
        if path is not None:
            hh = _builder_h(h)
            hh.stress()
            text = _host.read_file(path, hh)           # через дверь хоста (письмо канона К12)
            hh.stress_amount(len(text) / 64.0)
            cube = parse_cube(text, h=hh)
        elif text is not None:
            cube = parse_cube(text, h=h)
        if not isinstance(cube, Cube):
            raise MalformedError("LUT.cube: Cube (parse_cube / identity_cube)")
        self.cube = cube; self.source = source

    def _rgb(self, r, g, b):
        cb = self.cube
        n = cb.size; d = cb.data; lo = cb.lo; hi = cb.hi
        idx = []
        for q, v in enumerate((r, g, b)):
            u = (v - lo[q]) / (hi[q] - lo[q])
            u = 0.0 if u < 0.0 else (1.0 if u > 1.0 else u)
            x = u * (n - 1)
            i = int(x)
            if i > n - 2:
                i = n - 2
            idx.append((i, x - i))
        (ir, tr), (ig, tg), (ib, tb) = idx
        out = []
        for q in range(3):
            def at(rr, gg, bb):
                return d[((bb * n + gg) * n + rr) * 3 + q]
            c00 = _lerp(at(ir, ig, ib), at(ir + 1, ig, ib), tr)
            c10 = _lerp(at(ir, ig + 1, ib), at(ir + 1, ig + 1, ib), tr)
            c01 = _lerp(at(ir, ig, ib + 1), at(ir + 1, ig, ib + 1), tr)
            c11 = _lerp(at(ir, ig + 1, ib + 1), at(ir + 1, ig + 1, ib + 1), tr)
            out.append(_lerp(_lerp(c00, c10, tg), _lerp(c01, c11, tg), tb))
        return out[0], out[1], out[2]


# ─────────────────────────────────────────────────────────────────────────────
# ОТОБРАЖЕНИЕ: пространственные (над премультиплицированным)
# ─────────────────────────────────────────────────────────────────────────────

class _DisplaySpatial(PostProcessor):
    locality = Halo(1)

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return (self.source,)

    def check(self, els):
        _display_color(els, self.source, type(self).__name__)

    def declare(self, els):
        return [_out(self.source, els[self.source].comps, "display")]


def _bilinear(s, c, q, W, H, fx, fy):
    """Значение канала q в непрерывной точке (fx, fy) в координатах индексов пикселей — билинейно,
    зажим края."""
    x0 = math.floor(fx); y0 = math.floor(fy)
    tx = fx - x0; ty = fy - y0
    xa = 0 if x0 < 0 else (W - 1 if x0 > W - 1 else x0)
    xb = 0 if x0 + 1 < 0 else (W - 1 if x0 + 1 > W - 1 else x0 + 1)
    ya = 0 if y0 < 0 else (H - 1 if y0 > H - 1 else y0)
    yb = 0 if y0 + 1 < 0 else (H - 1 if y0 + 1 > H - 1 else y0 + 1)
    a = _lerp(s[(ya * W + xa) * c + q], s[(ya * W + xb) * c + q], tx) if tx else s[(ya * W + xa) * c + q]
    if not ty:
        return a
    b = _lerp(s[(yb * W + xa) * c + q], s[(yb * W + xb) * c + q], tx) if tx else s[(yb * W + xa) * c + q]
    return _lerp(a, b, ty)


class ChromaticAberration(_DisplaySpatial):
    """Хроматическая аберрация: R берётся в c + (p − c)(1 − k), B — в c + (p − c)(1 + k), k =
    pixels/|угол − c| (`pixels` — сдвиг в углу кадра); G и альфа — как есть."""

    persist = ("pixels", "source")

    def __init__(self, pixels=0.0, source="color"):
        self.pixels = _num("ChromaticAberration.pixels", pixels, 0.0, 256.0)
        self.source = source
        self.locality = Halo(int(math.ceil(self.pixels)) + 1)

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source); c = bufs.element(self.source).comps
        W, H = bufs.width, bufs.height
        h.stress()
        h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 256.0)
        cx = W * 0.5; cy = H * 0.5
        k = self.pixels / math.hypot(cx, cy)
        res = []
        for y in range(rect[1], rect[3]):
            for x in range(rect[0], rect[2]):
                dx = x + 0.5 - cx; dy = y + 0.5 - cy
                r = _bilinear(s, c, 0, W, H, cx + dx * (1.0 - k) - 0.5, cy + dy * (1.0 - k) - 0.5)
                b = _bilinear(s, c, 2, W, H, cx + dx * (1.0 + k) - 0.5, cy + dy * (1.0 + k) - 0.5)
                res.append(((y * W + x) * c, r, b))
        o = bufs.write(self.source)
        for y in range(rect[1], rect[3]):
            for x in range(rect[0], rect[2]):
                j = (y * W + x) * c
                for q in range(c):
                    o[j + q] = s[j + q]
        for j, r, b in res:
            o[j] = r; o[j + 2] = b


class Grain(PostProcessor):
    """Плёночное зерно: равномерный шум в [−amount, amount] по хешу клетки size×size и `seed`, одна
    прибавка ко всем RGB (яркостное) — над rgb/a и, при `encoded=True` (по умолчанию), над sRGB-кодом
    (зерно ровное на глаз; над линейным оно огромно в тенях и пропадает в светах — найдено осмотром
    П6), зажим [0, 1], затем ×a."""
    locality = PIXEL
    persist = ("amount", "size", "seed", "source", "encoded")

    def __init__(self, amount=0.0, size=1, seed=0, source="color", encoded=True):
        self.encoded = bool(encoded)
        self.amount = _num("Grain.amount", amount, 0.0, 1.0)
        self.size = _int("Grain.size", size, 1, 4096)
        self.seed = _int("Grain.seed", seed, 0, 2 ** 31)
        self.source = source

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return (self.source,)

    def check(self, els):
        _display_color(els, self.source, "Grain")

    def declare(self, els):
        return [_out(self.source, els[self.source].comps, "display")]

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source); c = bufs.element(self.source).comps
        W = bufs.width; sz = self.size; amt = self.amount; seed = self.seed; enc = self.encoded
        h.stress()
        h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 1024.0)
        res = []
        for y in range(rect[1], rect[3]):
            for x in range(rect[0], rect[2]):
                j = (y * W + x) * c
                a = s[j + 3] if c >= 4 else 1.0
                n = hash32(hash32(x // sz, y // sz), seed) * (2.0 * _INV32) - 1.0
                d = amt * n
                vals = []
                if a <= 0.0 or d == 0.0:
                    vals = [s[j], s[j + 1], s[j + 2]]
                else:
                    for q in range(3):
                        u = s[j + q] / a if a != 1.0 else s[j + q]
                        v = (linear_to_srgb(u) if enc else u) + d
                        v = 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)
                        v = srgb_to_linear(v) if enc else v
                        vals.append(v * a if a != 1.0 else v)
                res.append((j, vals))
        o = bufs.write(self.source)
        for y in range(rect[1], rect[3]):
            for x in range(rect[0], rect[2]):
                j = (y * W + x) * c
                for q in range(3, c):
                    o[j + q] = s[j + q]
        for j, vals in res:
            o[j] = vals[0]; o[j + 1] = vals[1]; o[j + 2] = vals[2]


def _gauss(radius):
    sig = radius / 2.0
    w = [math.exp(-0.5 * (k / sig) ** 2) for k in range(-radius, radius + 1)]
    t = sum(w)
    return tuple(v / t for v in w)


class Sharpen(_DisplaySpatial):
    """Нерезкая маска: x + amount·(x − гаусс(x)), гаусс σ = radius/2 в окне (2·radius + 1)² (зажим
    края), зажим [0, a]; альфа — как есть."""

    persist = ("amount", "radius", "source")

    def __init__(self, amount=0.0, radius=1, source="color"):
        self.amount = _num("Sharpen.amount", amount, 0.0, 16.0)
        self.radius = _int("Sharpen.radius", radius, 1, 32)
        self.weights = _gauss(self.radius)
        self.source = source
        self.locality = Halo(self.radius)

    def work(self, rect):
        """Величина работы звена на тайл (её списывает `run`; из неё — честная цена тайла)."""
        return (rect[2] - rect[0]) * (rect[3] - rect[1]) * (2 * self.radius + 1) ** 2 / 256.0

    def run(self, bufs, rect, params, h):
        s = bufs.read(self.source); c = bufs.element(self.source).comps
        W, H = bufs.width, bufs.height
        R = self.radius; wt = self.weights; amt = self.amount
        h.stress()
        h.stress_amount(self.work(rect))
        res = []
        for y in range(rect[1], rect[3]):
            for x in range(rect[0], rect[2]):
                j = (y * W + x) * c
                a = s[j + 3] if c >= 4 else 1.0
                acc = [0.0, 0.0, 0.0]
                for ky in range(-R, R + 1):
                    yy = y + ky
                    yy = 0 if yy < 0 else (H - 1 if yy > H - 1 else yy)
                    wy = wt[ky + R]
                    for kx in range(-R, R + 1):
                        xx = x + kx
                        xx = 0 if xx < 0 else (W - 1 if xx > W - 1 else xx)
                        w = wy * wt[kx + R]
                        q0 = (yy * W + xx) * c
                        acc[0] += w * s[q0]; acc[1] += w * s[q0 + 1]; acc[2] += w * s[q0 + 2]
                vals = []
                for q in range(3):
                    v = s[j + q] + amt * (s[j + q] - acc[q])
                    vals.append(0.0 if v < 0.0 else (a if v > a else v))
                res.append((j, vals))
        o = bufs.write(self.source)
        for y in range(rect[1], rect[3]):
            for x in range(rect[0], rect[2]):
                j = (y * W + x) * c
                for q in range(3, c):
                    o[j + q] = s[j + q]
        for j, vals in res:
            o[j] = vals[0]; o[j + 1] = vals[1]; o[j + 2] = vals[2]
