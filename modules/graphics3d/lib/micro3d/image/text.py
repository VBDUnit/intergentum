# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""image.text — текст в 2D: маски глифов, раскладка строки, печать в RGBA-слой (АРХ §24, ТЗ Т3).

Порт из microimg `_fontreg.py` (код Дмитрия): глиф → масштаб и переворот Y (база на y = 0) →
привязка НИЖНИХ зон выравнивания к сетке (перехлёст базы и выносных меньше пикселя стягивается на
линию — без бахромы снизу; верхние зоны не трогаются: точечная привязка сплющила бы круглую шапку)
→ спрямление и заливка покрытием (`image/raster.py`, K = 4) → МАСКА покрытия. Маска не зависит от
цвета: печать — композиция маски цветом.

Кэш масок «(семейство, начертание, символ, кегль на сетке ½ px) → маска» — на объекте
`FontLibrary` (не модульный глобал, ARCHITECTURE п.9), под байтовым потолком: вытесняется давно не
использованное. Раскладка — по настоящим ширинам (hmtx) при ТОЧНОМ кегле; маска — при кегле на
сетке ½ px (как у источника: иначе кэш размножился бы на каждый дробный кегль). Перо — в целом
пикселе на глиф (вертикальный текст без субпиксельного сдвига, как у источника).
"""
import math as _math
import array as _array

from ..core.errors import MalformedError
from ..core.limits import _builder_h
from .raster import DEFAULT_TOLERANCE, fill_coverage, flatten_path

#: потолок памяти кэша масок одной библиотеки (как L2 у источника)
MASK_CACHE_BYTES = 8 << 20
#: служебный вес записи кэша (объекты маски и ключа), в опасную сторону
_MASK_OVERHEAD = 256
#: сетка кеглей маски (½ px) — ограничивает число различных ключей
_SIZE_Q = 2.0
#: зона стягивается, пока её перехлёст меньше пикселя; на крупном кегле перехлёст — настоящая форма
_SNAP_MAX_OVERSHOOT_PX = 0.9
#: заряд раскладки на знак (§5: пугаемся строки ДО обхода): строка подписи — десятки знаков,
#: длинная надпись — тысячи; миллион знаков выжигает запас по умолчанию
_CHAR_COST = 64.0


class GlyphMask:
    """Маска покрытия глифа: `mask` (`array('f')` width×height), смещение левого-верхнего угла
    маски от пера на базовой линии (`left`, `top`; y вниз)."""
    __slots__ = ("mask", "width", "height", "left", "top")

    def __init__(self, mask, width, height, left, top):
        self.mask = mask; self.width = width; self.height = height; self.left = left; self.top = top


class TextMetrics:
    """Размеры строки в пикселях: ширина (сумма ширин), высота прописной, выносные вверх и вниз
    (из hhea; `descent` — положительная глубина)."""
    __slots__ = ("width", "cap", "ascent", "descent")

    def __init__(self, width, cap, ascent, descent):
        self.width = width; self.cap = cap; self.ascent = ascent; self.descent = descent

    def __repr__(self):
        return "TextMetrics(width=%.2f, cap=%.2f, ascent=%.2f, descent=%.2f)" % (
            self.width, self.cap, self.ascent, self.descent)


def _size(size):
    try:
        v = float(size)
    except (TypeError, ValueError, OverflowError):
        raise MalformedError("text: size — a positive finite number of pixels") from None
    if not (v > 0.0) or v == float("inf"):
        raise MalformedError("text: size — a positive finite number of pixels")
    return v


def _quantize(size):
    q = round(size * _SIZE_Q) / _SIZE_Q
    return q if q > 0.0 else 1.0 / _SIZE_Q


def _snap_dev_y(yf, s, zones):
    """y шрифта → y устройства (вниз). Привязка — только где глиф СТОИТ на линии (база, выносные)."""
    for (lo, hi, ref, is_bottom) in zones:
        if is_bottom and lo <= yf <= hi and (hi - lo) * s <= _SNAP_MAX_OVERSHOOT_PX:
            return float(round(-ref * s))
    return -yf * s


def _scale_flip(path, s, zones):
    out = []
    for c in path:
        op = c[0]
        if op == "M" or op == "L":
            out.append((op, c[1] * s, _snap_dev_y(c[2], s, zones)))
        elif op == "C":
            out.append((op, c[1] * s, _snap_dev_y(c[2], s, zones),
                        c[3] * s, _snap_dev_y(c[4], s, zones),
                        c[5] * s, _snap_dev_y(c[6], s, zones)))
        else:
            out.append(c)
    return out


def _device_subpaths(lib, family, variant, cp, size, h=None):
    """Спрямлённый глиф в координатах устройства (база y = 0, перо x = 0) при кегле на сетке."""
    h = _builder_h(h)
    sq = _quantize(_size(size))
    face = lib.face(family, variant, h)
    gid = face.gid(cp)
    dpath = _scale_flip(face.glyph_path(gid, h), sq / face.upem, face.blue_zones(gid))
    return flatten_path(dpath, DEFAULT_TOLERANCE, h=h)


def glyph_mask(lib, family, variant, cp, size, h=None):
    """Маска покрытия глифа символа `cp` (код Unicode) кеглем `size` (px на em) — из кэша библиотеки
    или растром (один раз на кегль сетки ½ px)."""
    h = _builder_h(h)
    h.stress()
    sq = _quantize(_size(size))
    masks = lib._masks
    key = (family, variant, cp, sq)
    g = masks.pop(key, None)
    if g is not None:
        masks[key] = g                                 # давно не использованные — первыми
        return g
    subs = _device_subpaths(lib, family, variant, cp, sq, h)
    rings = [p for p, _c in subs]
    if not rings:
        g = GlyphMask(_array.array("f"), 0, 0, 0, 0)
    else:
        xmin = ymin = _math.inf
        xmax = ymax = -_math.inf
        for pts in rings:
            for (x, y) in pts:
                if x < xmin: xmin = x
                if x > xmax: xmax = x
                if y < ymin: ymin = y
                if y > ymax: ymax = y
        left = int(_math.floor(xmin)) - 1
        top = int(_math.floor(ymin)) - 1
        mw = int(_math.ceil(xmax)) - left + 1
        mh = int(_math.ceil(ymax)) - top + 1
        local = [[(x - left, y - top) for (x, y) in pts] for pts in rings]
        g = GlyphMask(fill_coverage(local, mw, mh, "nonzero", 4, h), mw, mh, left, top)
    lib.masks_built += 1
    masks[key] = g
    lib.mask_bytes += 4 * len(g.mask) + _MASK_OVERHEAD
    while lib.mask_bytes > MASK_CACHE_BYTES and len(masks) > 1:
        old = next(iter(masks))
        lib.mask_bytes -= 4 * len(masks.pop(old).mask) + _MASK_OVERHEAD
    return g


def size_for_cap(lib, family, variant, cap_px, h=None):
    """Кегль (px на em), при котором высота прописной — `cap_px` пикселей."""
    face = lib.face(family, variant, h)
    return _size(cap_px) * face.upem / face.cap_height


def measure(lib, text, family, variant, size, h=None):
    """Размеры строки (`TextMetrics`) кеглем `size` по настоящим ширинам глифов."""
    h = _builder_h(h)
    h.stress()
    h.stress_amount(len(text) * _CHAR_COST)            # §5: строка оплачена ДО обхода
    size = _size(size)
    face = lib.face(family, variant, h)
    s = size / face.upem
    w = 0.0
    for ch in text:
        w += face.advance(face.gid(ord(ch))) * s
    return TextMetrics(w, face.cap_height * s, face.ascender * s, -face.descender * s)


def text_bounds(lib, text, family, variant, size, h=None):
    """Габарит ЧЕРНИЛ строки `(x0, y0, x1, y1)` (полуоткрытый, пиксели) относительно пера (0, база 0)
    при печати `draw_text` из целой точки; None — чернил нет (пробелы). Точный: по ненулевым
    пикселям масок, а не по метрикам шрифта — по нему подпись вписывается в область грани."""
    h = _builder_h(h)
    h.stress()
    h.stress_amount(len(text) * _CHAR_COST)
    size = _size(size)
    face = lib.face(family, variant, h)
    s = size / face.upem
    penx = 0.0
    box = None
    for ch in text:
        cp = ord(ch)
        g = glyph_mask(lib, family, variant, cp, size, h)
        if g.width:
            h.stress_amount(g.width * g.height / 1024.0)
            mw = g.width
            rows = [r for r in range(g.height) if any(g.mask[r * mw:(r + 1) * mw])]
            if rows:
                cols = [c for c in range(mw) if any(g.mask[r * mw + c] for r in rows)]
                ox = int(round(penx)) + g.left
                b = (ox + cols[0], g.top + rows[0], ox + cols[-1] + 1, g.top + rows[-1] + 1)
                box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]),
                                             max(box[2], b[2]), max(box[3], b[3]))
        penx += face.advance(face.gid(cp)) * s
    return box


def draw_text(layer, width, height, x, baseline, text, rgb, lib, family, variant, size, h=None,
              opacity=1.0):
    """Напечатать строку в RGBA-слой (float, ПРЯМАЯ альфа — как слой `Over`): source-over цветом `rgb`
    с альфой «покрытие × opacity». Перо — (x, baseline), y вниз. → ширина строки (px)."""
    h = _builder_h(h)
    h.stress()
    h.stress_amount(len(text) * _CHAR_COST)
    size = _size(size)
    face = lib.face(family, variant, h)
    s = size / face.upem
    r, gg, b = float(rgb[0]), float(rgb[1]), float(rgb[2])
    op = float(opacity)
    oy = int(round(baseline))
    penx = float(x)
    for ch in text:
        cp = ord(ch)
        g = glyph_mask(lib, family, variant, cp, size, h)
        if g.width:
            h.stress()
            h.stress_amount(g.width * g.height / 1024.0)
            x0 = int(round(penx)) + g.left
            y0 = oy + g.top
            mw = g.width
            mask = g.mask
            for my in range(max(0, -y0), min(g.height, height - y0)):
                row = (y0 + my) * width
                mrow = my * mw
                for mx in range(max(0, -x0), min(mw, width - x0)):
                    sa = mask[mrow + mx] * op
                    if sa <= 0.0:
                        continue
                    j = (row + x0 + mx) * 4
                    da = layer[j + 3]
                    if da == 0.0:
                        layer[j] = r; layer[j + 1] = gg; layer[j + 2] = b; layer[j + 3] = sa
                    elif da == 1.0:
                        u = 1.0 - sa
                        layer[j] = r * sa + layer[j] * u
                        layer[j + 1] = gg * sa + layer[j + 1] * u
                        layer[j + 2] = b * sa + layer[j + 2] * u
                    else:
                        wd = da * (1.0 - sa)
                        oa = sa + wd
                        inv = 1.0 / oa
                        layer[j] = (r * sa + layer[j] * wd) * inv
                        layer[j + 1] = (gg * sa + layer[j + 1] * wd) * inv
                        layer[j + 2] = (b * sa + layer[j + 2] * wd) * inv
                        layer[j + 3] = oa
        penx += face.advance(face.gid(cp)) * s
    return penx - float(x)


# ─────────────────────────────────────────────────────────────────────────────
# Различимость знаков (алфавит коротких имён, АРХ §23.3, ТЗ_ТЕКСТ_И_ИМЕНА И1)
# ─────────────────────────────────────────────────────────────────────────────

def _ink(g, dx):
    """Ненулевые пиксели маски → {(x, y): покрытие} в координатах пера, со сдвигом dx."""
    out = {}
    mw = g.width
    for r in range(g.height):
        for c in range(mw):
            v = g.mask[r * mw + c]
            if v:
                out[(g.left + c + dx, g.top + r)] = v
    return out


def glyph_distance(lib, family, variant, a, b, size, h=None):
    """Расстояние двух знаков кеглем `size`: доля различающегося покрытия Σ|a − b| / max(Σa, Σb) после
    выравнивания центров масок по X (база — общая), лучшая из сдвигов ±1 px. 0 — одинаковы, 1 —
    не пересекаются. Симметрично (знаки упорядочиваются до счёта)."""
    h = _builder_h(h)
    h.stress()
    if b < a:
        a, b = b, a
    ga = glyph_mask(lib, family, variant, ord(a), size, h)
    gb = glyph_mask(lib, family, variant, ord(b), size, h)
    h.stress_amount((ga.width * ga.height + gb.width * gb.height) * 3 / 256.0)
    dx = int(round((ga.left + ga.width / 2.0) - (gb.left + gb.width / 2.0)))
    pa = _ink(ga, 0)
    sa = sum(pa[k] for k in sorted(pa))
    best = None
    for sx in (-1, 0, 1):
        pb = _ink(gb, dx + sx)
        sb = sum(pb[k] for k in sorted(pb))
        diff = 0.0
        for k in sorted(set(pa) | set(pb)):
            diff += abs(pa.get(k, 0.0) - pb.get(k, 0.0))
        norm = max(sa, sb)
        d = diff / norm if norm > 0.0 else 0.0
        if best is None or d < best:
            best = d
    return best


def distinguishable(lib, family, variant, candidates, size, threshold, keep="", h=None):
    """Отобрать из `candidates` знаки, попарно не ближе `threshold` кеглем `size`.

    Пары — по возрастанию расстояния; пара ближе порога, где ни один ещё не убран, теряет знак: не из
    `keep` (цифры приоритетнее), иначе — более поздний в `candidates`. Два знака из `keep` ближе
    порога — `MalformedError` (кегль мал: отбор не имеет права их выбросить).
    → (оставшиеся знаки строкой, [(убранный, его близнец, расстояние)])."""
    h = _builder_h(h)
    h.stress()
    n = len(candidates)
    h.bits_cost(n, 10)
    h.stress_amount(n * n / 4.0)
    pairs = []
    for i in range(n):
        for j in range(i + 1, n):
            pairs.append((glyph_distance(lib, family, variant, candidates[i], candidates[j], size, h), i, j))
    pairs.sort()
    gone = set()
    removed = []
    for d, i, j in pairs:
        if d >= threshold:
            break
        a, b = candidates[i], candidates[j]
        if a in gone or b in gone:
            continue
        if a in keep and b in keep:
            raise MalformedError('characters "%s" and "%s" are closer than the threshold (%.3f < %.3f) — the size is too small' % (a, b, d, threshold))
        victim, twin = (b, a) if b not in keep else (a, b)
        gone.add(victim)
        removed.append((victim, twin, d))
    return "".join(c for c in candidates if c not in gone), removed
