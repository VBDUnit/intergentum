# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.post — экранные постпроцессоры и их цепочка (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §11, §11.1а).

Постпроцессор работает с буферами по ИМЕНАМ (элементы рендера и выходы предыдущих звеньев) и не
знает, какой рендерер их дал. Объявляет: входы, выходы (с типами — `declare`), ЛОКАЛЬНОСТЬ
(`PIXEL` / `Halo(r)` / `GLOBAL`), размывает ли (`blurs`), нужна ли свёртка по кадру (`gather` в
тайлах + `merge` в главном). Из объявлений конвейер сам строит фазы (`plan_chain`): исполнение —
тем же раннером тайлов, что и рендер (пул на общей памяти или один процесс, АРХ §21).

Выход — всегда новая плоскость; «на месте» — новая версия буфера (`color~1`): ни один тайл не пишет
в то, что читают соседи.
"""
import math

from ..core.errors import MalformedError, UnsupportedError, AbstractMethodError, MissingKeyError
from ..core.limits import armed
from .display import REC709, display_rgb, luminance
from .elements import Element, MEAN, NEAREST, TOP

_INF = float("inf")


# ─────────────────────────────────────────────────────────────────────────────
# ЛОКАЛЬНОСТЬ
# ─────────────────────────────────────────────────────────────────────────────

class Locality:
    """Насколько далеко пиксель выхода смотрит во входы."""
    __slots__ = ()
    new_phase = False      # нужен ли готовый кадр (все тайлы) до начала
    tiled = True           # исполняется по тайлам (иначе — в главном целиком)


class _Pixel(Locality):
    __slots__ = ()

    def __repr__(self):
        return "PIXEL"


class Halo(Locality):
    """Окрестность радиуса r пикселей: новая фаза — соседние тайлы должны быть готовы."""
    __slots__ = ("r",)
    new_phase = True

    def __init__(self, r):
        self.r = int(r)

    def __repr__(self):
        return "Halo(%d)" % self.r


class _Global(Locality):
    __slots__ = ()
    new_phase = True
    tiled = False

    def __repr__(self):
        return "GLOBAL"


PIXEL = _Pixel()
GLOBAL = _Global()


# ─────────────────────────────────────────────────────────────────────────────
# БАЗОВЫЙ КЛАСС
# ─────────────────────────────────────────────────────────────────────────────

class PostProcessor:
    """
    Экранный постпроцессор (АРХ §11.1). Наследник объявляет `locality` (атрибут класса —
    иначе ошибка при объявлении класса), `inputs()`, `outputs()`, `declare(входы) → [Element]`
    выходов, `run(bufs, rect, params, h)`; по нужде — `blurs`, `needs_gather` + `gather`/`merge`.
    Буферы — через `bufs.read(имя)` / `bufs.write(имя)` (журнал доступа проверяет гейт).
    """
    locality = None
    blurs = False
    needs_gather = False

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        if not isinstance(getattr(cls, "locality", None), Locality):
            raise MalformedError("postprocessor %s: locality not declared (PIXEL | Halo(r) | GLOBAL) — the pipeline cannot split it "
                                 "into phases" % cls.__name__)

    def inputs(self):
        raise AbstractMethodError()

    def outputs(self):
        raise AbstractMethodError()

    def declare(self, els):
        """Объявления выходов по объявлениям входов {имя: Element}."""
        raise AbstractMethodError()

    def check(self, els):
        """Проверка применимости ДО рендера (сверх наличия входов)."""
        if self.blurs:
            for n in self.inputs():
                el = els[n]
                if not (el.filter.blurrable and el.referred == "display"):
                    raise MalformedError(
                        "%s: a blurring postprocessor does not apply to %r (filter %s, %s): ids, depth and normals are not "
                        "blurred"
                        % (type(self).__name__, n, el.filter.name, el.referred))

    def gather(self, bufs, rect):
        return None

    def merge(self, partials):
        return None

    def run(self, bufs, rect, params, h):
        raise AbstractMethodError()

    def work(self, rect):
        """Величина работы звена на тайл `rect` — то, что `run` списывает `stress_amount` (по
        умолчанию — проход по пикселям; тяжёлое звено переопределяет своей мерой и списывает её же)."""
        return (rect[2] - rect[0]) * (rect[3] - rect[1]) / 256.0

    def tile_cost(self, rect):
        """ЧЕСТНАЯ ЦЕНА звена на тайл (стенд Windows 05.11, `test_narrow_tiles`): пол тайла + пол
        строчного батча (`stress` на строку, §22) + величина `work`. Из неё — аванс главного и
        предохранитель воркера (×10): цена не ниже списания звена при любой форме тайла, в том
        числе узкого крайнего."""
        return 2.0 + 3.0 * (rect[3] - rect[1]) + self.work(rect)

    def __repr__(self):
        return "%s(%s → %s)" % (type(self).__name__, ", ".join(self.inputs()),
                                ", ".join(self.outputs()))


def _out(name, comps, referred, blurrable=True, clear=None):
    """Объявление выхода постпроцессора (источника нет — значение даёт сам постпроцессор)."""
    return Element(name, "f", comps, MEAN if blurrable else NEAREST,
                   clear if clear is not None else (0.0,) * comps, referred, None)


def _rows(rect, W):
    x0, y0, x1, y1 = rect
    for y in range(y0, y1):
        yield y, y * W + x0, y * W + x1


def _depth_range_partial(dep, rect, W):
    lo = _INF; hi = -_INF
    for _y, a, b in _rows(rect, W):
        for i in range(a, b):
            v = dep[i]
            if v != _INF:
                if v < lo:
                    lo = v
                if v > hi:
                    hi = v
    return (lo, hi)


def _depth_range_merge(partials):
    lo = min((p[0] for p in partials), default=_INF)
    hi = max((p[1] for p in partials), default=-_INF)
    return None if lo == _INF else (lo, hi)


# ─────────────────────────────────────────────────────────────────────────────
# ВСТРОЕННЫЕ
# ─────────────────────────────────────────────────────────────────────────────

class Display(PostProcessor):
    """Экспозиция и тонмап сценового буфера (beauty, diffuse.direct, …) → `<имя>.display`.
    `output="color"` — ПЕРЕСВОД кадра (АРХ_ПОСТПРОЦЕСС §1.2): `color.rgb = backdrop.rgb +
    f·D(source/f)`, f — `coverage.surface`, D — отображение КАДРА (из объявления `color`), альфа —
    входного `color`; источник — сцена ТОЛЬКО попаданий (`beauty.surface` и его обработки)."""
    locality = PIXEL

    def __init__(self, source="beauty", exposure=1.0, tonemap="neutral", output=None):
        self.source = source; self.exposure = float(exposure); self.tonemap = tonemap
        if output not in (None, "color"):
            raise MalformedError("Display.output: None (→ <name>.display) | 'color' (re-encode the frame)")
        self.output = output

    def inputs(self):
        if self.output == "color":
            return (self.source, "backdrop", "coverage.surface", "color")
        return (self.source,)

    def outputs(self):
        if self.output == "color":
            return ("color",)
        return (self.source + ".display",)

    def check(self, els):
        e = els[self.source]
        if e.referred != "scene" or e.comps < 3:
            raise MalformedError("Display: %r is not a scene color buffer (%s, %d components)"
                                 % (self.source, e.referred, e.comps))

    def declare(self, els):
        if self.output == "color":
            c = els["color"]
            return [Element("color", "f", 4, MEAN, c.clear, "display", None)]
        return [_out(self.outputs()[0], els[self.source].comps, "display")]

    def _recompose(self, bufs, rect, h, gain=1.0, display=None):
        src = bufs.read(self.source); bd = bufs.read("backdrop"); fc = bufs.read("coverage.surface")
        col = bufs.read("color"); dst = bufs.write("color")
        c = bufs.element(self.source).comps
        disp = display or getattr(bufs.element("color").source, "display", None) or (1.0, "neutral", False)
        ex, mode, luma = disp
        ex *= gain
        h.stress()
        h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 1024.0)
        for _y, a, b in _rows(rect, bufs.width):
            for i in range(a, b):
                j = 4 * i
                f = fc[i]
                r = bd[j]; g = bd[j + 1]; bl = bd[j + 2]
                if f > 0.0:
                    k = i * c
                    inv = 1.0 / f
                    sr = src[k] * inv; sg = src[k + 1] * inv; sb = src[k + 2] * inv
                    if luma:
                        sr = sg = sb = luminance(sr, sg, sb)
                    dr, dg, db = display_rgb(sr, sg, sb, ex, mode)
                    r += f * dr; g += f * dg; bl += f * db
                dst[j] = r; dst[j + 1] = g; dst[j + 2] = bl; dst[j + 3] = col[j + 3]

    def run(self, bufs, rect, params, h):
        if self.output == "color":
            return self._recompose(bufs, rect, h)
        src = bufs.read(self.source); dst = bufs.write(self.outputs()[0])
        c = bufs.element(self.source).comps
        ex = self.exposure; mode = self.tonemap
        h.stress()
        h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 2048.0)
        for _y, a, b in _rows(rect, bufs.width):
            for i in range(a, b):
                j = i * c
                dst[j], dst[j + 1], dst[j + 2] = display_rgb(src[j], src[j + 1], src[j + 2], ex, mode)
                for q in range(3, c):
                    dst[j + q] = src[j + q]


class FXAA(PostProcessor):
    """FXAA (console FXAA3, §10⅘) над RGBA-буфером `display`: новая версия того же имени."""
    blurs = True
    span_max = 8.0
    locality = Halo(int(math.ceil(span_max * 0.5)) + 1)

    def __init__(self, source="color", edge_threshold=0.125, edge_threshold_min=0.0312,
                 reduce_mul=1.0 / 8.0, reduce_min=1.0 / 128.0):
        self.source = source
        self.params = (edge_threshold, edge_threshold_min, reduce_mul, reduce_min, self.span_max)

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return (self.source,)

    def check(self, els):
        PostProcessor.check(self, els)
        if els[self.source].comps != 4:
            raise MalformedError("FXAA: %r is not RGBA (%d components)" % (self.source, els[self.source].comps))

    def declare(self, els):
        e = els[self.source]
        return [_out(self.source, 4, e.referred, clear=e.clear)]

    def run(self, bufs, rect, params, h):
        fxaa_rect(bufs.read(self.source), bufs.write(self.source), bufs.width, bufs.height,
                  rect, h, *self.params)


class ImageEdges(PostProcessor):
    """Рёбра по разрывам G-буфера (§10¾-bis): маска `edges` (1 — ребро). mode 'depth' — лапласиан
    глубины (силуэты, перекрытия), 'depth+normal' — ещё и складки по нормалям. Порог — доля
    диапазона глубины КАДРА (свёртка отчётами тайлов)."""
    locality = Halo(1)
    needs_gather = True

    def __init__(self, mode="depth", depth_rel=0.02, normal_cos=0.6, output="edges"):
        if mode not in ("depth", "depth+normal"):
            raise MalformedError("ImageEdges: mode depth|depth+normal")
        self.mode = mode; self.depth_rel = depth_rel; self.normal_cos = normal_cos
        self.output = output

    def inputs(self):
        return ("depth", "normal") if "normal" in self.mode else ("depth",)

    def outputs(self):
        return (self.output,)

    def declare(self, els):
        return [_out(self.output, 1, "data", blurrable=False)]

    def gather(self, bufs, rect):
        return _depth_range_partial(bufs.read("depth"), rect, bufs.width)

    def merge(self, partials):
        return _depth_range_merge(partials)

    def run(self, bufs, rect, params, h):
        dep = bufs.read("depth")
        nrm = bufs.read("normal") if "normal" in self.mode else None
        mask = bufs.write(self.output)
        image_edges_rect(dep, nrm, mask, bufs.width, bufs.height, rect, params, self.depth_rel,
                         self.normal_cos, h)


class Composite(PostProcessor):
    """Наложение цвета по маске: где маска > 0 — `color` (RGB), альфа не меньше 1. Новая версия
    базового буфера (RGBA)."""
    locality = PIXEL

    def __init__(self, base="color", mask="edges", color=(0.0, 0.0, 0.0)):
        self.base = base; self.mask = mask; self.color = tuple(float(c) for c in color[:3])

    def inputs(self):
        return (self.base, self.mask)

    def outputs(self):
        return (self.base,)

    def check(self, els):
        if els[self.base].comps != 4:
            raise MalformedError("Composite: base %r is not RGBA" % self.base)

    def declare(self, els):
        e = els[self.base]
        return [_out(self.base, 4, e.referred, clear=e.clear)]

    def run(self, bufs, rect, params, h):
        src = bufs.read(self.base); m = bufs.read(self.mask); dst = bufs.write(self.base)
        mc = bufs.element(self.mask).comps
        er, eg, eb = self.color
        h.stress()
        h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 4096.0)
        for _y, a, b in _rows(rect, bufs.width):
            for i in range(a, b):
                j = i * 4
                if m[i * mc] > 0.0:
                    dst[j] = er; dst[j + 1] = eg; dst[j + 2] = eb
                    al = src[j + 3]
                    dst[j + 3] = al if al >= 1.0 else 1.0
                else:
                    dst[j] = src[j]; dst[j + 1] = src[j + 1]; dst[j + 2] = src[j + 2]
                    dst[j + 3] = src[j + 3]


class NormalsToColor(PostProcessor):
    """Нормали → видимый цвет (n·½ + ½): карта для человека и агента."""
    locality = PIXEL

    def __init__(self, source="normal", output="normal.color"):
        self.source = source; self.output = output

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return (self.output,)

    def declare(self, els):
        return [_out(self.output, 3, "display")]

    def run(self, bufs, rect, params, h):
        src = bufs.read(self.source); dst = bufs.write(self.output)
        for _y, a, b in _rows(rect, bufs.width):
            for i in range(a * 3, b * 3):
                dst[i] = src[i] * 0.5 + 0.5


class DepthToGray(PostProcessor):
    """Глубина → яркость: ближнее светлее, диапазон — конечная глубина КАДРА (свёртка отчётами
    тайлов); фон — 0."""
    locality = PIXEL
    needs_gather = True

    def __init__(self, source="depth", output="depth.gray"):
        self.source = source; self.output = output

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return (self.output,)

    def declare(self, els):
        return [_out(self.output, 1, "display")]

    def gather(self, bufs, rect):
        return _depth_range_partial(bufs.read(self.source), rect, bufs.width)

    def merge(self, partials):
        return _depth_range_merge(partials)

    def run(self, bufs, rect, params, h):
        src = bufs.read(self.source); dst = bufs.write(self.output)
        lo, hi = params if params is not None else (0.0, 0.0)
        k = 1.0 / (hi - lo) if hi > lo else 0.0
        for _y, a, b in _rows(rect, bufs.width):
            for i in range(a, b):
                d = src[i]
                dst[i] = 0.0 if d == _INF else (1.0 - (d - lo) * k if k else 1.0)


class ToColor(PostProcessor):
    """Буфер (1, 3 или 4 компоненты) → новая версия кадра `color` (RGBA): серый размножается на
    три канала, альфа — от прежнего `color` (фон и покрытие сохраняются). Так режим отдаёт свой
    главный выход через прежний кадр `Framebuffer` (АРХ §13, сахар `render_*`)."""
    locality = PIXEL

    def __init__(self, source):
        self.source = source

    def inputs(self):
        return (self.source, "color")

    def outputs(self):
        return ("color",)

    def check(self, els):
        if els[self.source].comps not in (1, 3, 4):
            raise MalformedError("ToColor: %r — %d components (1, 3 or 4 needed)"
                                 % (self.source, els[self.source].comps))

    def declare(self, els):
        e = els["color"]
        return [_out("color", 4, "display", clear=e.clear)]

    def run(self, bufs, rect, params, h):
        src = bufs.read(self.source); col = bufs.read("color"); dst = bufs.write("color")
        c = bufs.element(self.source).comps
        for _y, a, b in _rows(rect, bufs.width):
            for i in range(a, b):
                j = i * 4; k = i * c
                if c == 1:
                    dst[j] = dst[j + 1] = dst[j + 2] = src[k]
                else:
                    dst[j] = src[k]; dst[j + 1] = src[k + 1]; dst[j + 2] = src[k + 2]
                dst[j + 3] = col[j + 3]


class VisibleComposite(PostProcessor):
    """Наложение слоя оверлея на кадр только у ВИДИМЫХ границ (§10¾-bis, режим A рёбер): пиксель
    слоя переносится, если в окрестности `radius` есть разрыв глубины (фон-сосед или скачок
    больше доли диапазона глубины кадра). Object-space даёт точное положение линии, image-space
    подтверждает видимость — гасит скрытые силуэтные рёбра."""
    needs_gather = True
    radius = 2
    locality = Halo(radius)

    def __init__(self, layer, base="color", depth_rel=0.02):
        self.layer = layer; self.base = base; self.depth_rel = depth_rel

    def inputs(self):
        return (self.layer, self.base, "depth")

    def outputs(self):
        return (self.base,)

    def declare(self, els):
        e = els[self.base]
        return [_out(self.base, 4, e.referred, clear=e.clear)]

    def gather(self, bufs, rect):
        return _depth_range_partial(bufs.read("depth"), rect, bufs.width)

    def merge(self, partials):
        return _depth_range_merge(partials)

    def run(self, bufs, rect, params, h):
        lay = bufs.read(self.layer); src = bufs.read(self.base); dep = bufs.read("depth")
        dst = bufs.write(self.base)
        W = bufs.width; H = bufs.height
        rad = self.radius
        x0, y0, x1, y1 = rect
        h.stress()
        h.stress_amount((x1 - x0) * (y1 - y0) / 1024.0)
        for _y, a, b in _rows(rect, W):
            for i in range(a * 4, b * 4):
                dst[i] = src[i]
        if params is None:
            return
        lo, hi = params
        thr = (hi - lo) * self.depth_rel + 1e-9
        INF = _INF
        for y in range(y0, y1):
            base = y * W
            for x in range(x0, x1):
                i = base + x
                ta = lay[i * 4 + 3]
                if ta <= 0.0:
                    continue                        # линия тут не рисовалась
                near = False
                dcen = dep[i]
                for dy in range(-rad, rad + 1):
                    yy = y + dy
                    if yy < 0 or yy >= H:
                        near = True; break
                    for dx in range(-rad, rad + 1):
                        xx = x + dx
                        if xx < 0 or xx >= W:
                            near = True; break
                        dc = dep[yy * W + xx]
                        if dc == INF:
                            near = True; break      # рядом фон → видимая граница
                        if dcen != INF and abs(dc - dcen) > thr:
                            near = True; break
                    if near:
                        break
                if near:
                    j = i * 4
                    al = lay[j + 3]; inv = 1.0 - al
                    dst[j] = src[j] * inv + lay[j] * al
                    dst[j + 1] = src[j + 1] * inv + lay[j + 1] * al
                    dst[j + 2] = src[j + 2] * inv + lay[j + 2] * al
                    if al > src[j + 3]:
                        dst[j + 3] = al


# ─────────────────────────────────────────────────────────────────────────────
# ЯДРА (общие с прежними функциями apply_fxaa / _apply_image_edges — одно определение)
# ─────────────────────────────────────────────────────────────────────────────

def fxaa_rect(src, out, w, ht, rect, h, edge_threshold=0.125, edge_threshold_min=0.0312,
              reduce_mul=1.0 / 8.0, reduce_min=1.0 / 128.0, span_max=8.0):
    """FXAA прямоугольника: читает RGBA `src` (весь кадр), пишет `out` в пикселях rect."""
    wm1 = w - 1; hm1 = ht - 1
    kr, kg, kb = REC709                        # инлайн яркости в горячем цикле (веса — одни)

    def luma_at(xx, yy):
        p = (yy * w + xx) * 4
        return kr * src[p] + kg * src[p + 1] + kb * src[p + 2]

    def sample(px, py):
        """Билинейный сэмпл цвета по дробным координатам (центр пикселя = x+0.5)."""
        px -= 0.5; py -= 0.5
        if px < 0.0: px = 0.0
        elif px > wm1: px = float(wm1)
        if py < 0.0: py = 0.0
        elif py > hm1: py = float(hm1)
        x0 = int(px); y0 = int(py)
        x1 = x0 + 1 if x0 < wm1 else x0
        y1 = y0 + 1 if y0 < hm1 else y0
        fx = px - x0; fy = py - y0
        w00 = (1.0 - fx) * (1.0 - fy); w10 = fx * (1.0 - fy)
        w01 = (1.0 - fx) * fy; w11 = fx * fy
        p00 = (y0 * w + x0) * 4; p10 = (y0 * w + x1) * 4
        p01 = (y1 * w + x0) * 4; p11 = (y1 * w + x1) * 4
        r = src[p00] * w00 + src[p10] * w10 + src[p01] * w01 + src[p11] * w11
        g = src[p00 + 1] * w00 + src[p10 + 1] * w10 + src[p01 + 1] * w01 + src[p11 + 1] * w11
        b = src[p00 + 2] * w00 + src[p10 + 2] * w10 + src[p01 + 2] * w01 + src[p11 + 2] * w11
        return r, g, b

    rx0, ry0, rx1, ry1 = rect
    for y in range(ry0, ry1):
        h.stress()
        h.stress_amount((rx1 - rx0) / 256.0)   # батч по строке (§22)
        ym = y - 1 if y > 0 else 0
        yp = y + 1 if y < hm1 else hm1
        for x in range(rx0, rx1):
            idx = y * w + x; j = idx * 4
            xm = x - 1 if x > 0 else 0
            xp = x + 1 if x < wm1 else wm1
            lM = kr * src[j] + kg * src[j + 1] + kb * src[j + 2]
            lNW = luma_at(xm, ym); lNE = luma_at(xp, ym)
            lSW = luma_at(xm, yp); lSE = luma_at(xp, yp)
            lmin = lM
            if lNW < lmin: lmin = lNW
            if lNE < lmin: lmin = lNE
            if lSW < lmin: lmin = lSW
            if lSE < lmin: lmin = lSE
            lmax = lM
            if lNW > lmax: lmax = lNW
            if lNE > lmax: lmax = lNE
            if lSW > lmax: lmax = lSW
            if lSE > lmax: lmax = lSE
            rng = lmax - lmin
            thr = edge_threshold_min
            t2 = lmax * edge_threshold
            if t2 > thr:
                thr = t2
            if rng < thr:                             # не край — пиксель как есть
                out[j] = src[j]; out[j + 1] = src[j + 1]
                out[j + 2] = src[j + 2]; out[j + 3] = src[j + 3]
                continue
            # направление ВДОЛЬ края (перпендикуляр к градиенту по углам)
            dirx = -((lNW + lNE) - (lSW + lSE))
            diry = ((lNW + lSW) - (lNE + lSE))
            dr = (lNW + lNE + lSW + lSE) * 0.25 * reduce_mul
            if dr < reduce_min:
                dr = reduce_min
            adx = dirx if dirx >= 0 else -dirx
            ady = diry if diry >= 0 else -diry
            mn = adx if adx < ady else ady
            rcp = 1.0 / (mn + dr)
            dirx *= rcp; diry *= rcp
            if dirx > span_max: dirx = span_max
            elif dirx < -span_max: dirx = -span_max
            if diry > span_max: diry = span_max
            elif diry < -span_max: diry = -span_max
            cx = x + 0.5; cy = y + 0.5
            # rgbA — узкая пара сэмплов (±1/6 вдоль dir)
            a1 = sample(cx + dirx * (-1.0 / 6.0), cy + diry * (-1.0 / 6.0))
            a2 = sample(cx + dirx * (1.0 / 6.0), cy + diry * (1.0 / 6.0))
            ar = 0.5 * (a1[0] + a2[0]); ag = 0.5 * (a1[1] + a2[1]); ab = 0.5 * (a1[2] + a2[2])
            # rgbB — добавляем широкую пару (±1/2 вдоль dir)
            b1 = sample(cx + dirx * (-0.5), cy + diry * (-0.5))
            b2 = sample(cx + dirx * (0.5), cy + diry * (0.5))
            br = ar * 0.5 + 0.25 * (b1[0] + b2[0])
            bg = ag * 0.5 + 0.25 * (b1[1] + b2[1])
            bb = ab * 0.5 + 0.25 * (b1[2] + b2[2])
            lb = kr * br + kg * bg + kb * bb
            if lb < lmin or lb > lmax:            # широкая пара «перелетела» → берём узкую
                out[j] = ar; out[j + 1] = ag; out[j + 2] = ab
            else:
                out[j] = br; out[j + 1] = bg; out[j + 2] = bb
            out[j + 3] = src[j + 3]


def image_edges_rect(dep, nrm, mask, W, H, rect, depth_range, depth_rel, normal_cos, h):
    """
    Маска рёбер прямоугольника по разрывам G-буфера (§10¾-bis):
      • depth-разрыв (сосед — фон inf ИЛИ |лапласиан ndc_z| велик) → силуэт/контур/перекрытие;
      • normal-разрыв (dot нормалей < normal_cos) → складка (если `nrm` дан).
    `depth_range` — (lo, hi) конечной глубины КАДРА (None — пустой кадр, рёбер нет).
    """
    x0, y0, x1, y1 = rect
    h.stress()
    h.stress_amount((x1 - x0) * (y1 - y0) / 1024.0)
    for _y, a, b in _rows(rect, W):
        for i in range(a, b):
            mask[i] = 0.0
    if depth_range is None:
        return
    lo, hi = depth_range
    INF = _INF
    lap_thr = (hi - lo) * depth_rel + 1e-9     # порог лапласиана глубины (масштаб-независим)
    for y in range(y0, y1):
        base = y * W
        for x in range(x0, x1):
            i = base + x
            dc = dep[i]
            if dc == INF:
                continue                       # рёбра «висят» на пикселях объекта
            is_edge = False
            xl = x - 1; xr = x + 1; yu = y - 1; yd = y + 1
            if xl < 0 or xr >= W or yu < 0 or yd >= H:
                is_edge = True
            else:
                il = i - 1; ir = i + 1; iu = i - W; idn = i + W
                dl = dep[il]; dr = dep[ir]; du = dep[iu]; dd = dep[idn]
                if dl == INF or dr == INF or du == INF or dd == INF:
                    is_edge = True             # сосед — фон → силуэт
                else:
                    # ЛАПЛАСИАН глубины: на плоскости (даже наклонной) ≈0, на разрыве велик
                    lap = 4.0 * dc - (dl + dr + du + dd)
                    if lap < 0.0: lap = -lap
                    if lap > lap_thr:
                        is_edge = True
                    elif nrm is not None:
                        bn0 = i * 3
                        # нулевая нормаль (канал не записан) — не даёт ложную складку
                        if nrm[bn0] != 0.0 or nrm[bn0 + 1] != 0.0 or nrm[bn0 + 2] != 0.0:
                            for bn in (il * 3, ir * 3, iu * 3, idn * 3):
                                if (nrm[bn0] * nrm[bn] + nrm[bn0 + 1] * nrm[bn + 1]
                                        + nrm[bn0 + 2] * nrm[bn + 2]) < normal_cos:
                                    is_edge = True
                                    break
            if is_edge:
                mask[i] = 1.0


# ─────────────────────────────────────────────────────────────────────────────
# БУФЕРЫ ЦЕПОЧКИ
# ─────────────────────────────────────────────────────────────────────────────

class Buffers:
    """Буферы кадра для постпроцессора: имя → плоскость (с учётом версий), объявление элемента.
    Чтение и запись разделены (`read`/`write`) — гейт сверяет их с объявлениями. У top-N буфера
    две плоскости: `read(имя, "#id")`, `read(имя, "#w")`. `context` — контекст главного процесса
    (грани пакета, для GLOBAL-звеньев; в воркере — None)."""
    __slots__ = ("fb", "width", "height", "context", "_read", "_write", "_els")

    def __init__(self, fb, read_map, write_map, els):
        self.fb = fb; self.width = fb.width; self.height = fb.height
        self.context = getattr(fb, "context", None)
        self._read = read_map; self._write = write_map; self._els = els

    def read(self, name, part=""):
        return self.fb.planes[self._read[name] + part]

    def write(self, name):
        return self.fb.planes[self._write[name]]

    def element(self, name):
        return self._els[name]


class StubBuffers:
    """Заглушка для гейтов: плоскости W×H×4 float, заполнены `fill` (None — `clear` элемента:
    «пустой кадр»); журнал: `reads` — прочитанные имена, `writes` — записанные."""

    def __init__(self, width, height, els, fill=None):
        import array as _array
        self.width = width; self.height = height
        self._els = dict(els)
        self.reads = set(); self.writes = set()
        n = width * height
        self._n = n
        self._planes = {}
        for name, el in self._els.items():
            v = el.clear[0] if fill is None else fill
            if el.filter.name == "topn":
                self._planes[name + "#id"] = _array.array("q", [-1 if fill is None else 7]) * (n * 4)
                self._planes[name + "#w"] = _array.array("f", [0.0 if fill is None else 1.0]) * (n * 4)
            else:
                self._planes[name] = _array.array("f", [v]) * (n * 4)
        self._arr = _array.array
        self.context = None

    def read(self, name, part=""):
        self.reads.add(name)
        if name + part not in self._planes:
            raise MissingKeyError("reading an undeclared buffer %r" % name)
        return self._planes[name + part]

    def write(self, name):
        self.writes.add(name)
        if name not in self._planes:
            self._planes[name] = self._arr("f", [0.0]) * (self._n * 4)
        return self._planes[name]

    def element(self, name):
        if name not in self._els:
            self._els[name] = _out(name, 4, "data")
        return self._els[name]


# ─────────────────────────────────────────────────────────────────────────────
# ПЛАН ЦЕПОЧКИ: фазы, версии, плоскости
# ─────────────────────────────────────────────────────────────────────────────

class Step:
    """Звено цепочки, привязанное к плоскостям: имя входа → плоскость чтения, выхода → записи."""
    __slots__ = ("id", "pp", "read_map", "write_map", "els")

    def buffers(self, fb):
        return Buffers(fb, self.read_map, self.write_map, self.els)


class Phase:
    """Фаза исполнения: звенья по тайлам (или одно GLOBAL в главном) + свёртки для следующей."""
    __slots__ = ("steps", "gathers", "tiled")

    def __init__(self, tiled=True):
        self.steps = []; self.gathers = []; self.tiled = tiled


class ChainPlan:
    """Результат `plan_chain`: фазы, новые плоскости кадра, итоговые имена → плоскости, объявления."""
    __slots__ = ("phases", "planes", "final", "elements", "versions", "kept", "rest", "texts", "notes")


class PostMacro:
    """Сборка звеньев графа под одним именем (АРХ_ПОСТПРОЦЕСС §4, §6): `expand()` → звенья; конвейер
    раскрывает её до планирования. `inputs()` — элементы рендера, нужные звеньям сборки."""

    def expand(self):
        raise AbstractMethodError()

    def inputs(self):
        return chain_inputs(self.expand())

    def outputs(self):
        out = []
        for pp in self.expand():
            out.extend(o for o in pp.outputs() if o not in out)
        return tuple(out)


def expand_chain(pps):
    """Сборки звеньев (объекты с `expand()`, не `PostProcessor`) — раскрыть в звенья по порядку."""
    out = []
    for pp in pps:
        if not isinstance(pp, PostProcessor) and hasattr(pp, "expand"):
            out.extend(expand_chain(pp.expand()))
        else:
            out.append(pp)
    return out


@armed(size_of=len, bytes_per=256)
def chain_inputs(steps):
    """External inputs of a chain; intermediate planes are produced at composition time."""
    required = {}
    produced = set()
    for step in expand_chain(steps):
        for name in step.inputs():
            if name not in produced:
                required[name] = None
        produced.update(step.outputs())
    return tuple(required)


@armed(size_of=lambda pps, *a, **k: len(pps), bytes_per=256)
def plan_chain(pps, els, npx):
    """
    Разложить цепочку по фазам (АРХ §11.1а) и выделить плоскости выходов. `els` — элементы рендера
    {имя: Element}. Недостающий вход, неприменимый размывающий — MalformedError ДО рендера.
    """
    pps = expand_chain(pps)                            # сборки (Denoise …) — в звенья (АРХ_ПОСТПРОЦЕСС §4)
    avail = dict(els)                                  # имя → объявление
    current = {n: n for n in els}                      # имя → плоскость последней версии
    versions = {}
    vels = {}                                          # плоскость версии → объявление (keep=)
    planes = []
    phases = []
    prev = None
    rest = []
    for k, pp in enumerate(pps):
        if not isinstance(pp, PostProcessor):
            raise MalformedError("post: stage %d is not a PostProcessor (%r)" % (k, pp))
        if getattr(pp, "resamples", False):
            # ступень (АРХ_ПОСТПРОЦЕСС §1.1): дальше — своя сетка; планирует `_post_pass` ступенью
            rest = list(pps[k:])
            break
        missing = [n for n in pp.inputs() if n not in avail]
        if missing:
            raise MalformedError("post: %r has no input %s (there are: %s)"
                                 % (pp, ", ".join(repr(n) for n in missing), ", ".join(sorted(avail))))
        pp.check({n: avail[n] for n in pp.inputs()})
        st = Step()
        st.id = k; st.pp = pp
        st.read_map = {n: current[n] for n in pp.inputs()}
        st.els = {n: avail[n] for n in pp.inputs()}
        st.write_map = {}
        for oel in pp.declare(st.els):
            v = versions.get(oel.name, 0) + (1 if oel.name in current else 0)
            versions[oel.name] = v
            pname = oel.name if v == 0 else "%s~%d" % (oel.name, v)
            fill = oel.clear if len(oel.clear) == oel.comps else (oel.clear[0],)
            planes.append((pname, oel.typecode, oel.comps * npx, fill))
            st.write_map[oel.name] = pname
            vels[pname] = oel
            current[oel.name] = pname
            avail[oel.name] = oel
            st.els[oel.name] = oel
        loc = pp.locality
        if prev is None or loc.new_phase or pp.needs_gather or not loc.tiled or not prev.tiled:
            ph = Phase(tiled=loc.tiled)
            phases.append(ph)
            prev = ph
        prev.steps.append(st)
        if pp.needs_gather:
            # свёртку считает фаза ДО этой: её тайлы уже видят готовые входы
            if len(phases) == 1 or not phases[-2].tiled:
                g = Phase(tiled=True)                  # фаза только для свёртки
                phases.insert(len(phases) - 1, g)
            phases[-2].gathers.append(st)
    plan = ChainPlan()
    plan.phases = phases; plan.planes = planes
    plan.final = {n: p for n, p in current.items() if p != n or n not in els}
    plan.elements = avail
    plan.versions = vels
    plan.rest = rest
    return plan


# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: post-chain {
# ⛔ «НЕ ЛЕЗЬ СЮДА СВОИМИ ПОТНЫМИ РУЧОНКАМИ — НЕ ЛОМАЙ РАСПАРАЛЛЕЛИВАНИЕ, ЗДЕСЬ ВСЁ
# ⛔ СДЕЛАНО ПО УМУ.» Почему так и почему нельзя иначе — ПАРАЛЛЕЛЬ_НЕ_ЛОМАТЬ.md §5 `post-chain`.
# ⛔ Любая правка ниже валит стенд (tools/check_parallel_guard.py), пока не принята явно:
# ⛔ --accept post-chain --why "почему параллель цела".
# ⛔━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
class PostJob:
    """Задание фазы цепочки для раннера тайлов: звенья фазы, свёртки, параметры свёрток."""
    __slots__ = ("steps", "gathers", "params")

    def tile_cost(self, rect):
        """Честная цена фазы на тайл: сумма честных цен звеньев (`PostProcessor.tile_cost` — то, что
        звено списывает) + свёртки — пол и проход по пикселям тайла."""
        px = (rect[2] - rect[0]) * (rect[3] - rect[1])
        return (sum(st.pp.tile_cost(rect) for st in self.steps)
                + len(self.gathers) * (8.0 + px / 256.0))


def post_tile(job, fb, phase, rect, h):
    """Функция тайла фазы цепочки: звенья по порядку, затем частичные свёртки для следующей."""
    for st in job.steps:
        st.pp.run(st.buffers(fb), rect, job.params.get(st.id), h)
    if job.gathers:
        reports = {}
        for st in job.gathers:
            h.stress()
            h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 256.0)
            reports[st.id] = st.pp.gather(st.buffers(fb), rect)
        return reports
    return None


def run_chain(runner, h, fb, plan, tiles):
    """Исполнить план цепочки: тайловые фазы — раннером (пул или главный), GLOBAL — в главном;
    свёртки сливаются в главном между фазами. Возвращает кадр (раннер мог откатить его в память
    процесса) с итоговыми именами выходов."""
    partial_bytes = max((sum(getattr(st.pp, "partial_bytes", 0) for st in ph.gathers)
                         * (len(tiles) if ph.tiled else 1) for ph in plan.phases), default=0)
    h.charge(partial_bytes)
    try:
        return _run_phases(runner, h, fb, plan, tiles)
    finally:
        h.release(partial_bytes)


def _run_phases(runner, h, fb, plan, tiles):
    params = {}
    for ph in plan.phases:
        job = PostJob()
        job.steps = ph.steps; job.gathers = ph.gathers; job.params = params
        if ph.tiled:
            fb, reports = runner.run(h, post_tile, job, tiles, fb)
        else:
            reports = [post_tile(job, fb, 0, (0, 0, fb.width, fb.height), h)]
        parts = {}
        for rep in reports:
            if rep:
                for sid, p in rep.items():
                    parts.setdefault(sid, []).append(p)
        params = dict(params)
        for st in ph.gathers:
            params[st.id] = st.pp.merge(parts.get(st.id, []))
        del reports, parts
    return fb
# ⛔ ПАРАЛЛЕЛЬ-СТРАЖ: post-chain }


def legacy_chain(image_edges=None, image_edge_color=(0.0, 0.0, 0.0), image_depth_rel=0.02,
                 image_normal_cos=0.6, aa=None):
    """Прежние параметры рендеров (`image_edges=`, `aa=`) — сахар над цепочкой (АРХ §19):
    рёбра по G-буферу закрашивают color, затем FXAA."""
    if aa is not None and aa != "fxaa":
        if isinstance(aa, str) and aa.startswith("ssaa"):
            raise UnsupportedError("SSAA will come with the MP frame; for now aa=None|'fxaa'")
        raise MalformedError("aa: None | 'fxaa'")
    chain = []
    if image_edges is not None:
        chain.append(ImageEdges(image_edges, image_depth_rel, image_normal_cos))
        chain.append(Composite("color", "edges", image_edge_color))
    if aa == "fxaa":
        chain.append(FXAA("color"))
    return chain
