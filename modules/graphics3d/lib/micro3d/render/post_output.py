# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.post_output — вывод кадра: ресэмпл как СТУПЕНЬ графа постпроцесса (АРХ_ПОСТПРОЦЕСС §1.1, §3.1).

Ядра (свой код по определениям): ближайший (центр исходного пикселя), билинейный (2×2), бикубический
(свёртка Кейса, a = −0.5, 4×4), Ланцош-3 (6×6, нормированные веса), площадь (среднее по покрытой
площади — понижение). Центры пикселей — x + 0.5, края — зажим. Цвет RGBA отображения — в
премультиплицированной альфе (без ореолов фона) и с зажимом в [0, 1]; сценовые — как есть (звон ядер
не обрезается — инвариант §2.1); данные (id, глубина, нормаль, NEAREST/MIN/top-N) — только ближайшим.
"""
import math

from ..core.colorspace import linear_to_srgb8
from ..core.errors import MalformedError
from ..core.limits import _builder_h
from ..image.ascii import gray_to_ascii
from .display import display_rgb
from .post import GLOBAL, PostProcessor

METHODS = ("nearest", "bilinear", "bicubic", "lanczos", "area")
_TOPN = 4


def _keys(t):
    """Кубическое ядро Кейса (a = −0.5): интерполирует, воспроизводит линейные функции."""
    t = abs(t)
    if t < 1.0:
        return (1.5 * t - 2.5) * t * t + 1.0
    if t < 2.0:
        return ((-0.5 * t + 2.5) * t - 4.0) * t + 2.0
    return 0.0


def _lanczos3(t):
    if t == 0.0:
        return 1.0
    if abs(t) >= 3.0:
        return 0.0
    pt = math.pi * t
    return 3.0 * math.sin(pt) * math.sin(pt / 3.0) / (pt * pt)


def axis_weights(n_src, n_dst, method):
    """Веса оси: для каждого выходного индекса — [(исходный индекс, вес)] (нормированы)."""
    out = []
    k = n_src / float(n_dst)
    last = n_src - 1
    for x in range(n_dst):
        if method == "nearest":
            out.append(((min(last, int((x + 0.5) * k)), 1.0),))
            continue
        if method == "area":
            a = x * k; b = (x + 1) * k
            ws = []
            i = int(a)
            while i < b and i <= last:
                ov = min(b, i + 1.0) - max(a, float(i))
                if ov > 0.0:
                    ws.append((i, ov))
                i += 1
            s = sum(w for _i, w in ws) or 1.0
            out.append(tuple((i, w / s) for i, w in ws))
            continue
        u = (x + 0.5) * k - 0.5
        f = math.floor(u)
        if method == "bilinear":
            t = u - f
            taps = ((f, 1.0 - t), (f + 1, t))
        elif method == "bicubic":
            taps = tuple((f + j, _keys(u - (f + j))) for j in (-1, 0, 1, 2))
        else:
            taps = tuple((f + j, _lanczos3(u - (f + j))) for j in (-2, -1, 0, 1, 2, 3))
        acc = {}
        for i, w in taps:
            ii = 0 if i < 0 else (last if i > last else int(i))
            acc[ii] = acc.get(ii, 0.0) + w
        s = sum(acc.values()) or 1.0
        out.append(tuple((i, w / s) for i, w in sorted(acc.items())))
    return out


def resample_rect(src, sw, sh, c, out, dw, dh, rect, method, premult, clamp, h, wx=None, wy=None):
    """Пиксели `rect` выходной сетки dw×dh из исходной sw×sh (c компонент на пиксель). `premult`
    (c = 4) — интерполяция в премультиплицированной альфе; `clamp` — зажим в [0, 1]."""
    if wx is None:
        wx = axis_weights(sw, dw, method)
    if wy is None:
        wy = axis_weights(sh, dh, method)
    x0, y0, x1, y1 = rect
    pm = premult and c == 4
    for y in range(y0, y1):
        h.stress()
        h.stress_amount((x1 - x0) * len(wy[y]) * 2 / 256.0)
        wyy = wy[y]
        for x in range(x0, x1):
            acc = [0.0] * c
            for j, wj in wyy:
                row = j * sw
                for i, wi in wx[x]:
                    w = wj * wi
                    b = (row + i) * c
                    if pm:
                        a = src[b + 3]
                        acc[0] += w * src[b] * a; acc[1] += w * src[b + 1] * a
                        acc[2] += w * src[b + 2] * a; acc[3] += w * a
                    else:
                        for q in range(c):
                            acc[q] += w * src[b + q]
            if pm:
                a = acc[3]
                if a > 1e-12:
                    acc[0] /= a; acc[1] /= a; acc[2] /= a
                else:
                    acc[0] = acc[1] = acc[2] = 0.0
            if clamp:
                for q in range(c):
                    v = acc[q]
                    acc[q] = 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)
            o = (y * dw + x) * c
            for q in range(c):
                out[o + q] = acc[q]


def nearest_topn(src_id, src_w, sw, sh, out_id, out_w, dw, dh, rect, h):
    """Top-N (id, доля) — ближайшим: слоты пикселя копируются целиком (id не смешиваются)."""
    x0, y0, x1, y1 = rect
    kx = sw / float(dw); ky = sh / float(dh)
    for y in range(y0, y1):
        h.stress()
        h.stress_amount((x1 - x0) / 256.0)
        sy = min(sh - 1, int((y + 0.5) * ky))
        for x in range(x0, x1):
            sx = min(sw - 1, int((x + 0.5) * kx))
            s = (sy * sw + sx) * _TOPN; o = (y * dw + x) * _TOPN
            for q in range(_TOPN):
                out_id[o + q] = src_id[s + q]; out_w[o + q] = src_w[s + q]


def rule_of(el, method):
    """Правило пересчёта буфера на ступени (АРХ §1.1, §2): (метод, premult, clamp)."""
    if el.filter.name != "mean":
        return "nearest", False, False
    disp = el.referred == "display"
    return method, disp and el.comps == 4, disp


class Resample(PostProcessor):
    """Ступень графа (АРХ_ПОСТПРОЦЕСС §1.1): все буферы, доступные на ней, пересчитываются на сетку
    `scale`× (или `size=(w, h)`) — каждый своим правилом (`rule_of`); звенья после неё — на новой
    сетке. `method` — ядро цвета и сцены: nearest | bilinear | bicubic | lanczos | area."""
    locality = GLOBAL
    resamples = True

    def __init__(self, scale=None, method="bilinear", size=None):
        if method not in METHODS:
            raise MalformedError("Resample.method: %s" % " | ".join(METHODS))
        if (scale is None) == (size is None):
            raise MalformedError("Resample: scale= OR size=(w, h)")
        if scale is not None:
            try:
                scale = float(scale)
            except (TypeError, ValueError, OverflowError):
                raise MalformedError("Resample.scale: a positive number")
            if not (scale > 0.0) or scale == float("inf"):
                raise MalformedError("Resample.scale: a positive number")
        else:
            try:
                size = (int(size[0]), int(size[1]))
            except (TypeError, ValueError, IndexError, OverflowError):
                raise MalformedError("Resample.size: (width, height)")
            if size[0] < 1 or size[1] < 1:
                raise MalformedError("Resample.size: sides ≥ 1")
        self.scale = scale; self.size = size; self.method = method

    def size_for(self, w, h):
        if self.size is not None:
            return self.size
        return max(1, int(round(w * self.scale))), max(1, int(round(h * self.scale)))

    def inputs(self):
        return ()

    def outputs(self):
        return ()

    def declare(self, els):
        return []

    def run(self, bufs, rect, params, h):
        raise MalformedError("Resample is a graph step: executed by the pipeline (render.post_output.run_stage)")


# ─────────────────────────────────────────────────────────────────────────────
# ИСПОЛНЕНИЕ СТУПЕНИ — тайлами НОВОЙ сетки (раннер тайлов, общая память)
# ─────────────────────────────────────────────────────────────────────────────

class _ResampleJob:
    """Задание ступени: что пересчитать — [(выход, вход, компоненты, метод, premult, clamp, topn)],
    размеры исходной и новой сеток. Веса осей — лениво в процессе тайла."""
    __slots__ = ("items", "sw", "sh", "dw", "dh", "_w")

    def tile_cost(self, rect):
        px = (rect[2] - rect[0]) * (rect[3] - rect[1])
        return len(self.items) * (8.0 + px * 36.0 / 256.0)

    def __getstate__(self):
        return (self.items, self.sw, self.sh, self.dw, self.dh)

    def __setstate__(self, st):
        self.items, self.sw, self.sh, self.dw, self.dh = st
        self._w = None


def _resample_tile(job, fb, phase, rect, h):
    """Функция тайла ступени (уровень модуля — воркеру по ссылке)."""
    if getattr(job, "_w", None) is None:
        job._w = {}
    for dst, srcn, c, meth, pm, cl, topn in job.items:
        if topn:
            nearest_topn(fb.planes[srcn + "#id"], fb.planes[srcn + "#w"], job.sw, job.sh,
                         fb.planes[dst + "#id"], fb.planes[dst + "#w"], job.dw, job.dh, rect, h)
            continue
        w = job._w.get(meth)
        if w is None:
            w = job._w[meth] = (axis_weights(job.sw, job.dw, meth), axis_weights(job.sh, job.dh, meth))
        resample_rect(fb.planes[srcn], job.sw, job.sh, c, fb.planes[dst], job.dw, job.dh, rect, meth, pm, cl, h,
                      w[0], w[1])
    return None


# ─────────────────────────────────────────────────────────────────────────────
# ASCII ЛЮБОГО КАДРА (АРХ_ПОСТПРОЦЕСС §3.2)
# ─────────────────────────────────────────────────────────────────────────────

def gray8_of(data, w, ht, comps, referred, invert=False, exposure=1.0, tonemap="neutral", h=None):
    """Цветовой буфер кадра → серая 8 бит для ASCII: сцена — через отображение (`exposure`,
    `tonemap`), отображение — как есть; sRGB-кодирование, яркость Rec.601 (целочисленно, как
    microimg), альфа — наложение на белое (на чёрное при `invert`): незакрашенное — пробел."""
    if referred == "data" or comps < 3:
        raise MalformedError("ASCII: a data buffer (%s, %d components) is not a picture; a color one is needed (color, beauty, "
                             "layer…)" % (referred, comps))
    hh = _builder_h(h)
    hh.stress()
    hh.stress_amount(w * ht / 512.0)
    bgv = 0 if invert else 255
    out = bytearray(w * ht)
    for i in range(w * ht):
        j = i * comps
        r = data[j]; g = data[j + 1]; b = data[j + 2]
        if referred == "scene":
            r, g, b = display_rgb(r, g, b, exposure, tonemap)
        v = (linear_to_srgb8(r) * 9798 + linear_to_srgb8(g) * 19235 + linear_to_srgb8(b) * 3735 + 16384) >> 15
        a = data[j + 3] if comps >= 4 else 1.0
        if a < 1.0:
            a = 0.0 if a < 0.0 else a
            v = int(v * a + bgv * (1.0 - a) + 0.5)
        out[i] = v
    return bytes(out)


def to_ascii(src, cols=100, mode="brightness", aspect=True, ramp=None, invert=False, hybrid=True,
             charset="curated", exposure=1.0, tonemap="neutral", h=None):
    """ASCII любого кадра: `src` — `RenderResult` (берётся `color`), `ElementBuffer` цветового элемента
    или `Framebuffer`. Режимы microimg (`image.ascii.MODES`)."""
    hh = _builder_h(h)
    el = None
    if hasattr(src, "element") and hasattr(src, "data"):             # ElementBuffer
        el = src.element; data = src.data; w = src.width; ht = src.height
        comps, ref = el.comps, el.referred
    elif isinstance(src, dict):                                       # RenderResult
        if "color" not in src:
            raise MalformedError("ASCII: the result has no color — pass the buffer explicitly")
        return to_ascii(src["color"], cols, mode, aspect, ramp, invert, hybrid, charset, exposure, tonemap, h=hh)
    elif hasattr(src, "color") and hasattr(src, "width"):            # Framebuffer
        data = src.color; w = src.width; ht = src.height; comps, ref = 4, "display"
    else:
        raise MalformedError("ASCII: input — RenderResult, ElementBuffer or Framebuffer")
    g = gray8_of(data, w, ht, comps, ref, invert, exposure, tonemap, h=hh)
    return gray_to_ascii(g, w, ht, cols, mode, aspect, ramp, invert, hybrid, charset, h=hh)


class Ascii(PostProcessor):
    """Звено графа: текст кадра (АРХ_ПОСТПРОЦЕСС §3.2) — в результат рендера (`RenderResult.ascii`).
    GLOBAL (главный, над готовым буфером); буферов не пишет."""
    locality = GLOBAL

    def __init__(self, source="color", cols=100, mode="brightness", aspect=True, ramp=None, invert=False,
                 hybrid=True, charset="curated"):
        self.source = source
        self.opts = dict(cols=cols, mode=mode, aspect=aspect, ramp=ramp, invert=invert, hybrid=hybrid,
                         charset=charset)
        self.text = None

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return ()

    def check(self, els):
        e = els[self.source]
        if e.referred == "data" or e.comps < 3:
            raise MalformedError("Ascii: %r is a data buffer, not a picture" % self.source)

    def declare(self, els):
        return []

    def run(self, bufs, rect, params, h):
        el = bufs.element(self.source)
        g = gray8_of(bufs.read(self.source), bufs.width, bufs.height, el.comps, el.referred,
                     self.opts["invert"], h=h)
        o = self.opts
        self.text = gray_to_ascii(g, bufs.width, bufs.height, o["cols"], o["mode"], o["aspect"], o["ramp"],
                                  o["invert"], o["hybrid"], o["charset"], h=h)
