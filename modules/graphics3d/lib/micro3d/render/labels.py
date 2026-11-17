# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.labels — разметка граней для агента: раскраска, обводка, подписи (АРХ §11.3, §14).

Постпроцессоры частного случая «разметка граней» (§14 — НЕ подсистема, пресет поверх §10–§13):
  * `Colorize` — `face.debug_color` (уже смешанный по долям top-N) → RGBA с альфой покрытия;
  * `Shade` — палитра поверх затенения: цвет палитры × яркость кадра `color`;
  * `Outline` — граница смены грани (и силуэт) — 1 пиксель;
  * `Labels` (GLOBAL) — подпись ВНУТРИ видимых пикселей грани целиком, иначе отказ с причиной;
  * `Over` — альфа-наложение слоя.

Шрифт подписей — Noto Sans Regular из шрифтов СЦЕНЫ (`image/font.py`, `image/text.py`; АРХ §24,
ТЗ_ТЕКСТ_И_ИМЕНА Т4): маски покрытия, сглаживание, ореол 1 px цветом, обратным чернилам. Кегль —
высота прописной в пикселях; минимальный (7) — наименьший, при котором цифры попарно различимы
(замер алфавита коротких имён, И1). Самописный шрифт 3×5 удалён (долг DRY).
"""
import math
import array as _array

from ..core.errors import MalformedError
from ..core.names import LABEL_FONT, MIN_LABEL_CAP
from ..image.font import FontLibrary
from ..image.text import draw_text, size_for_cap, text_bounds
from .display import luminance
from .elements import TOPN
from .ids import material_color
from .post import GLOBAL, Halo, PIXEL, PostProcessor, _out, _rows

_INF = float("inf")


#: шрифт подписей (ТЗ_ТЕКСТ_И_ИМЕНА Т4) — тот, которым измерен алфавит коротких имён (`core.names`)
#: кегли подписей по умолчанию — высота прописной, px; последний — минимальный кегль замера алфавита
LABEL_KEGL = (12, 9, MIN_LABEL_CAP)
#: чернила на светлой грани и на тёмной (ореол — противоположный цвет)
_INK_DARK = (0.02, 0.02, 0.02)
_INK_LIGHT = (0.97, 0.97, 0.97)


class _Typeset:
    """Строка подписи, свёрстанная одним кеглем: габарит чернил + ореол → прямоугольник подписи."""
    __slots__ = ("cap", "size", "box", "w", "h", "font")

    def __init__(self, fonts, text, cap, halo, h, font=LABEL_FONT):
        self.cap = cap
        self.font = font
        self.size = size_for_cap(fonts, font[0], font[1], cap, h)
        self.box = text_bounds(fonts, text, font[0], font[1], self.size, h)
        if self.box is None:
            self.w = self.h = 0
        else:
            self.w = self.box[2] - self.box[0] + 2 * halo
            self.h = self.box[3] - self.box[1] + 2 * halo


def _print_label(layer, W, x0, y0, ts, text, ink, paper, halo, fonts, h):
    """Напечатать подпись в слой: левый-верхний угол прямоугольника ЧЕРНИЛ+ОРЕОЛА — (x0, y0). Текст
    сначала в свой маленький слой (покрытие), ореол — его расширение на `halo` пикселей; в слой
    разметки — ореол цветом бумаги, поверх чернила (прямая альфа, как у `Over`)."""
    w, hh = ts.w, ts.h
    loc = _array.array("f", [0.0]) * (w * hh * 4)
    draw_text(loc, w, hh, halo - ts.box[0], halo - ts.box[1], text, (1.0, 1.0, 1.0), fonts,
              ts.font[0], ts.font[1], ts.size, h)
    h.stress()
    h.stress_amount(w * hh * (2 * halo + 1) ** 2 / 1024.0)
    for y in range(hh):
        for x in range(w):
            cov = loc[(y * w + x) * 4 + 3]
            ring = 0.0
            for yy in range(max(0, y - halo), min(hh, y + halo + 1)):
                for xx in range(max(0, x - halo), min(w, x + halo + 1)):
                    v = loc[(yy * w + xx) * 4 + 3]
                    if v > ring:
                        ring = v
            if ring <= 0.0:
                continue
            j = ((y0 + y) * W + x0 + x) * 4
            # ореол (непрозрачность ring) и поверх чернила (cov): прямая альфа source-over
            a = ring + cov * (1.0 - ring) if cov < 1.0 else 1.0
            for k in range(3):
                layer[j + k] = (ink[k] * cov + paper[k] * ring * (1.0 - cov)) / a
            layer[j + 3] = a


# ─────────────────────────────────────────────────────────────────────────────
# ПОСТПРОЦЕССОРЫ РАЗМЕТКИ
# ─────────────────────────────────────────────────────────────────────────────

class Colorize(PostProcessor):
    """`face.debug_color` (среднее по долям top-N: смешение цветов палитры, id не усредняются)
    → RGBA: цвет = смесь / покрытие, альфа = покрытие."""
    locality = PIXEL

    def __init__(self, source="face.debug_color", coverage="coverage", output="colorize"):
        self.source = source; self.coverage = coverage; self.output = output

    def inputs(self):
        return (self.source, self.coverage)

    def outputs(self):
        return (self.output,)

    def declare(self, els):
        return [_out(self.output, 4, "display")]

    def run(self, bufs, rect, params, h):
        src = bufs.read(self.source); cov = bufs.read(self.coverage); dst = bufs.write(self.output)
        for _y, a, b in _rows(rect, bufs.width):
            for i in range(a, b):
                c = cov[i]; j = i * 4; k = i * 3
                if c > 0.0:
                    inv = 1.0 / c
                    dst[j] = src[k] * inv; dst[j + 1] = src[k + 1] * inv; dst[j + 2] = src[k + 2] * inv
                else:
                    dst[j] = dst[j + 1] = dst[j + 2] = 0.0
                dst[j + 3] = c


class MaterialColor(PostProcessor):
    """Цвет материала пикселя (АРХ §23.6, `material_markup`): Σ долей top-N элемента `material` ×
    цвет палитры материала (по ИМЕНИ: стабилен между рендерами) — как `face.debug_color` у граней,
    дальше та же цепочка (`Colorize`, `Shade`, `Labels`). Имя материала знает только контекст
    главного процесса — локальность GLOBAL."""
    locality = GLOBAL

    def __init__(self, source="material", output="material.color"):
        self.source = source; self.output = output

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return (self.output,)

    def declare(self, els):
        return [_out(self.output, 3, "data")]

    def run(self, bufs, rect, params, h):
        ids = bufs.read(self.source, "#id"); ws = bufs.read(self.source, "#w")
        dst = bufs.write(self.output)
        ctx = bufs.context
        n = bufs.width * bufs.height
        h.stress()
        h.stress_amount(n / 1024.0)
        pal = {}
        for i in range(n):
            r = g = b = 0.0
            for k in range(i * TOPN, i * TOPN + TOPN):
                w = ws[k]
                if w <= 0.0:
                    continue
                mi = ids[k]
                c = pal.get(mi)
                if c is None:
                    info = ctx.material_info(mi) if ctx is not None else None
                    c = pal[mi] = info["color"] if info is not None else material_color("material#%d" % mi)
                r += w * c[0]; g += w * c[1]; b += w * c[2]
            dst[3 * i] = r; dst[3 * i + 1] = g; dst[3 * i + 2] = b


class Shade(PostProcessor):
    """Палитра поверх затенения (решение Дмитрия): цвет слоя × (k0 + k1·яркость кадра), наложенный
    на кадр с альфой слоя. Форма читается, цвет грани — свой."""
    locality = PIXEL

    def __init__(self, layer="colorize", base="color", output="markup", k0=0.35, k1=0.65,
                 norm=0.6, ao=None, ao_strength=0.5):
        self.layer = layer; self.base = base; self.output = output
        self.k0 = k0; self.k1 = k1; self.norm = norm
        if isinstance(ao_strength, bool) or not isinstance(ao_strength, (int, float)) or not 0 <= ao_strength <= 1:
            raise MalformedError("Shade.ao_strength: a finite number in [0, 1]")
        self.ao = ao
        self.ao_strength = float(ao_strength)

    def inputs(self):
        return (self.layer, self.base) + ((self.ao,) if self.ao is not None else ())

    def check(self, els):
        if self.ao is not None and els[self.ao].comps != 1:
            raise MalformedError("Shade.ao: a scalar occlusion buffer")

    def outputs(self):
        return (self.output,)

    def declare(self, els):
        return [_out(self.output, 4, "display", clear=els[self.base].clear)]

    def run(self, bufs, rect, params, h):
        lay = bufs.read(self.layer); col = bufs.read(self.base); dst = bufs.write(self.output)
        ao = bufs.read(self.ao) if self.ao is not None else None
        k0 = self.k0; k1 = self.k1; inv_n = 1.0 / self.norm
        h.stress()
        h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 4096.0)
        for _y, a, b in _rows(rect, bufs.width):
            for i in range(a, b):
                j = i * 4
                al = lay[j + 3]
                cr = col[j]; cg = col[j + 1]; cb = col[j + 2]
                if al > 0.0:
                    s = luminance(cr, cg, cb) * inv_n
                    s = k0 + k1 * (1.0 if s > 1.0 else s)
                    if ao is not None:
                        s *= 1.0 - self.ao_strength * (1.0 - ao[i])
                    u = 1.0 - al
                    dst[j] = cr * u + lay[j] * s * al
                    dst[j + 1] = cg * u + lay[j + 1] * s * al
                    dst[j + 2] = cb * u + lay[j + 2] * s * al
                    dst[j + 3] = max(col[j + 3], al)
                else:
                    dst[j] = cr; dst[j + 1] = cg; dst[j + 2] = cb; dst[j + 3] = col[j + 3]


class Outline(PostProcessor):
    """Обводка: пиксель — граница, если его старшая грань (top-N `face`) отличается от правого или
    нижнего соседа (силуэт — тоже). 1 пиксель; различимость соседей, которую палитра не
    гарантирует (§14.2)."""
    locality = Halo(1)

    def __init__(self, source="face", output="outline"):
        self.source = source; self.output = output

    def inputs(self):
        return (self.source,)

    def outputs(self):
        return (self.output,)

    def declare(self, els):
        return [_out(self.output, 1, "data", blurrable=False)]

    def run(self, bufs, rect, params, h):
        ids = bufs.read(self.source, "#id"); ws = bufs.read(self.source, "#w")
        dst = bufs.write(self.output)
        W = bufs.width; H = bufs.height
        h.stress()
        h.stress_amount((rect[2] - rect[0]) * (rect[3] - rect[1]) / 2048.0)

        def dom(i):
            b = i * 4
            return ids[b] if ws[b] > 0.0 else None

        x0, y0, x1, y1 = rect
        for y in range(y0, y1):
            for x in range(x0, x1):
                i = y * W + x
                d = dom(i)
                e = 0.0
                if x + 1 < W and dom(i + 1) != d:
                    e = 1.0
                elif y + 1 < H and dom(i + W) != d:
                    e = 1.0
                dst[i] = e


class Over(PostProcessor):
    """Альфа-наложение RGBA-слоя на базу (новая версия базы)."""
    locality = PIXEL

    def __init__(self, base="markup", layer="labels"):
        self.base = base; self.layer = layer

    def inputs(self):
        return (self.base, self.layer)

    def outputs(self):
        return (self.base,)

    def declare(self, els):
        e = els[self.base]
        return [_out(self.base, 4, e.referred, clear=e.clear)]

    def run(self, bufs, rect, params, h):
        b0 = bufs.read(self.base); lay = bufs.read(self.layer); dst = bufs.write(self.base)
        for _y, a, b in _rows(rect, bufs.width):
            for i in range(a * 4, b * 4, 4):
                al = lay[i + 3]; u = 1.0 - al
                dst[i] = b0[i] * u + lay[i] * al
                dst[i + 1] = b0[i + 1] * u + lay[i + 1] * al
                dst[i + 2] = b0[i + 2] * u + lay[i + 2] * al
                dst[i + 3] = b0[i + 3] if b0[i + 3] > al else al


class Labels(PostProcessor):
    """
    Подписи граней ВНУТРИ их видимых пикселей (АРХ §11.3): области доминирующего `face.debug_id`,
    карта расстояний до границы (простор), кандидаты по убыванию простора, вписывание
    прямоугольника текста по таблице сумм маски области и маске занятых, кегль от большого к
    минимальному; не влезло — отказ с причиной. Жадно по убыванию простора. `text`: "index" —
    КОРОТКОЕ ИМЯ грани из реестра сцены (АРХ §23.2: одно во всех видах, в манифесте и в дельте
    операций), "name" — имя грани, "id" — debug_id, "material" — короткое имя материала (источник —
    элемент `material`, режим `material_markup`). `kegl` — высоты прописной в пикселях (по убыванию); `pad` — отступ, `halo` —
    ореол вокруг букв, пиксели. Шрифты — сцены (контекст разметки). Отчёт — `report`
    (заполняется в главном процессе: локальность GLOBAL).
    """
    locality = GLOBAL

    def __init__(self, source="face.debug_id", colors="face.debug_color", output="labels",
                 text="index", kegl=LABEL_KEGL, pad=1, candidates=256, halo=1, font=LABEL_FONT):
        if text not in ("index", "name", "id", "material", "node"):
            raise MalformedError("Labels.text: index|name|id|material|node")
        if not (isinstance(font, tuple) and len(font) == 2 and all(isinstance(v, str) for v in font)):
            raise MalformedError("Labels.font: (family, style), for example ('sans', 'r')")
        self.font = font
        self.note = None
        self.source = source; self.colors = colors; self.output = output; self.text = text
        self.kegl = tuple(sorted({int(k) for k in kegl if int(k) >= 1}, reverse=True)) or (LABEL_KEGL[-1],)
        self.pad = int(pad); self.candidates = int(candidates); self.halo = max(0, int(halo))
        self.report = {}

    def inputs(self):
        return (self.source, self.colors)

    def outputs(self):
        return (self.output,)

    def declare(self, els):
        return [_out(self.output, 4, "display")]

    def _short_of(self, did, ctx):
        """Короткое имя (грани или материала) из реестра сцены или None."""
        if ctx is None:
            return None
        if self.text in ("material", "node"):
            info = ctx.material_info(did) if self.text == "material" else ctx.node_info(did)
            return info["short"] if info is not None else None
        return ctx.short_name(did)

    def _text_of(self, did, short, ctx):
        """Текст подписи. Короткое имя и имя знает только контекст сцены; без него (буферы-заглушки)
        или для id не из сцены — сам id."""
        if self.text in ("index", "material", "node") and short is not None:
            return short
        info = ctx.info(did) if ctx is not None and self.text == "name" else None
        if info is not None:
            return info["name"]
        return "%016x" % (did & 0xFFFFFFFFFFFFFFFF)

    def run(self, bufs, rect, params, h):
        W = bufs.width; H = bufs.height
        ids = bufs.read(self.source, "#id"); ws = bufs.read(self.source, "#w")
        cols = bufs.read(self.colors)
        layer = bufs.write(self.output)
        ctx = bufs.context
        fonts = ctx.fonts if ctx is not None else FontLibrary()   # шрифты сцены; заглушки — свои
        # что на самом деле рисует подписи — в отчёт графа (АРХ_ШРИФТЫ §4, АРХ_ПОСТПРОЦЕСС §2.6);
        # неизвестный шрифт — отказ с причиной здесь, до вёрстки
        info = fonts.face(self.font[0], self.font[1], h).info_with(h)
        self.note = {"stage": "Labels", "font": dict(info._asdict())}
        n = W * H
        h.stress()
        h.stress_amount(n / 256.0)                     # проходы по кадру: области, расстояния
        for i in range(4 * n):
            layer[i] = 0.0
        dom = [ids[i * 4] if ws[i * 4] > 0.0 else None for i in range(n)]
        # ── карта расстояний до границы области (шахматная метрика, два прохода) ──
        d = [0] * n
        for i in range(n):
            if dom[i] is not None:
                d[i] = n
        for y in range(H):
            for x in range(W):
                i = y * W + x
                if not d[i]:
                    continue
                v = d[i]; me = dom[i]
                for dx, dy in ((-1, 0), (0, -1), (-1, -1), (1, -1)):
                    xx = x + dx; yy = y + dy
                    if xx < 0 or yy < 0 or xx >= W:
                        nd = 0
                    else:
                        j = yy * W + xx
                        nd = d[j] if dom[j] == me else 0
                    if nd + 1 < v:
                        v = nd + 1
                d[i] = v
        for y in range(H - 1, -1, -1):
            for x in range(W - 1, -1, -1):
                i = y * W + x
                if not d[i]:
                    continue
                v = d[i]; me = dom[i]
                for dx, dy in ((1, 0), (0, 1), (1, 1), (-1, 1)):
                    xx = x + dx; yy = y + dy
                    if xx >= W or yy >= H or xx < 0:
                        nd = 0
                    else:
                        j = yy * W + xx
                        nd = d[j] if dom[j] == me else 0
                    if nd + 1 < v:
                        v = nd + 1
                d[i] = v
        # ── связные области (4-соседство) ──
        reg = [-1] * n
        regions = []
        for s0 in range(n):
            if dom[s0] is None or reg[s0] >= 0:
                continue
            rid = len(regions); me = dom[s0]
            stack = [s0]; reg[s0] = rid; pix = []
            while stack:
                i = stack.pop(); pix.append(i)
                x = i % W; y = i // W
                for j, ok in ((i - 1, x > 0), (i + 1, x + 1 < W), (i - W, y > 0), (i + W, y + 1 < H)):
                    if ok and reg[j] < 0 and dom[j] == me:
                        reg[j] = rid; stack.append(j)
            regions.append((me, pix))
        h.stress()
        h.stress_amount(len(regions) / 16.0)
        # самая просторная область каждой грани; имя — у РЕЕСТРА СЦЕНЫ (АРХ §23.2), не у кадра
        area = {}
        best = {}
        for rid, (did, pix) in enumerate(regions):
            area[did] = area.get(did, 0) + len(pix)
            room = max(d[i] for i in pix)
            if did not in best or room > best[did][0]:
                best[did] = (room, rid)
        short = {did: self._short_of(did, ctx) for did in area}
        occupied = bytearray(n)
        self.report = {}
        for did in sorted(best, key=lambda k: (-best[k][0], k)):
            tries = 0
            room, rid = best[did]
            _me, pix = regions[rid]
            text = self._text_of(did, short[did], ctx)
            rep = {"label": text, "short": short[did], "pixels": area[did]}
            # таблица сумм маски области — по её габариту
            xs = [i % W for i in pix]; ys = [i // W for i in pix]
            bx0, bx1, by0, by1 = min(xs), max(xs) + 1, min(ys), max(ys) + 1
            bw = bx1 - bx0
            sat = [0] * ((bw + 1) * (by1 - by0 + 1))
            for y in range(by0, by1):
                acc = 0
                r0 = (y - by0 + 1) * (bw + 1); rp = (y - by0) * (bw + 1)
                for x in range(bx0, bx1):
                    acc += 1 if reg[y * W + x] == rid else 0
                    sat[r0 + x - bx0 + 1] = sat[rp + x - bx0 + 1] + acc
            cands = sorted(pix, key=lambda i: -d[i])[:self.candidates]
            placed = None
            last = None
            for k in self.kegl:
                # нижняя оценка прямоугольника подписи ДО вёрстки (чернила не ниже половины прописной
                # и не уже пикселя + ореол + поля): область, куда она не влезает, вёрстку не
                # оплачивает — мелкие грани (их тысячи у плотной сетки) отсекаются даром
                rh_lb = k // 2 + 2 * (self.halo + self.pad)
                rw_lb = 1 + 2 * (self.halo + self.pad)
                if rh_lb > by1 - by0 or rw_lb > bw or area[did] < rw_lb * rh_lb:
                    continue
                ts = last = _Typeset(fonts, text, k, self.halo, h, self.font)
                if not ts.w:
                    continue                           # нечего печатать (пробелы)
                p = self.pad
                rw = ts.w + 2 * p; rh = ts.h + 2 * p
                if rw > bw or rh > by1 - by0:
                    continue
                for c in cands:
                    tries += 1
                    rx = c % W - rw // 2; ry = c // W - rh // 2
                    if rx < bx0 or ry < by0 or rx + rw > bx1 or ry + rh > by1:
                        continue
                    ax = rx - bx0; ay = ry - by0
                    s = (sat[(ay + rh) * (bw + 1) + ax + rw] - sat[ay * (bw + 1) + ax + rw]
                         - sat[(ay + rh) * (bw + 1) + ax] + sat[ay * (bw + 1) + ax])
                    if s != rw * rh:
                        continue
                    if any(occupied[(ry + yy) * W + rx + xx] for yy in range(rh) for xx in range(rw)):
                        continue
                    placed = (rx, ry, ts, rw, rh, p)
                    break
                if placed:
                    break
            h.stress_amount(tries / 4096.0)
            if placed is None:
                if last is None:                       # не влезла даже нижняя оценка — без вёрстки
                    k = self.kegl[-1]
                    need = (1 + 2 * (self.halo + self.pad)) * (k // 2 + 2 * (self.halo + self.pad))
                    why = ('%d px on screen, the label "%s" needs at least %d (lower bound, without layout)'
                           % (area[did], text, need))
                else:
                    ts = last
                    need = (ts.w + 2 * self.pad) * (ts.h + 2 * self.pad)
                    if area[did] < need:
                        why = '%d px on screen, the label "%s" needs at least %d' % (area[did], text, need)
                    else:
                        why = 'no room for the text "%s" even at size %d (space %d px)' % (
                            text, ts.cap, room)
                rep.update(status="skipped", reason=why)
            else:
                rx, ry, ts, rw, rh, p = placed
                for yy in range(rh):
                    for xx in range(rw):
                        occupied[(ry + yy) * W + rx + xx] = 1
                cb = (cands[0]) * 3                    # цвет грани в её самом просторном пикселе
                c = (cols[cb], cols[cb + 1], cols[cb + 2])
                ink, paper = (_INK_DARK, _INK_LIGHT) if luminance(*c) > 0.25 else (_INK_LIGHT, _INK_DARK)
                _print_label(layer, W, rx + p, ry + p, ts, text, ink, paper, self.halo, fonts, h)
                rep.update(status="placed", x=rx, y=ry, kegl=ts.cap, w=rw, h=rh)
            self.report[did] = rep
