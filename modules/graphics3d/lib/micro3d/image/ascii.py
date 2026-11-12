# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""image.ascii — картинка (серая 8 бит) → ASCII-текст (АРХ_ПОСТПРОЦЕСС §3.2).

Порт режимов microimg (`imgcodec/_ascii.py`, код Дмитрия — алгоритмы брать разрешено, решение
2026-10-26): `brightness` — символ по средней яркости ячейки из шкалы плотности; `block`/`block5` и
`block3` — символ по ФОРМЕ: контуры Собеля (порог Оцу по модулю) в сетке n×n ячейки — тонкий
однонаправленный контур → штрих `- / | \\`, сложнее — ближайший глиф набора по Жаккару (block5),
ровная ячейка — шкала яркости (`hybrid`) или пробел. Понижение до рабочей сетки — как в microimg:
целым множителем в ЛИНЕЙНОМ свете (таблицы 16 бит), затем среднее по площади.
Глифы набора — растром шрифта библиотеки (`image.text.glyph_mask`), тем же построением ячейки.
"""
import math

from ..core.errors import MalformedError
from ..core.limits import _builder_h

from . import font as _font
from . import text as _tx

RAMP_DEFAULT = " .:-=+*#%@"
_CHAR_ASPECT = 2.0
CURATED = ".,:;-_+=~<>/\\|()[]{}^*oOcvxzsnu#%@"
FULL = "".join(chr(c) for c in range(0x21, 0x7F))
_EDGE_MIN = 2
_DIRCH = "-/|\\"
_BANK_CACHE = {}
MODES = ("brightness", "block", "block5", "block3")


# ─── линейный свет 8 → 16 бит и обратно (как microimg: те же таблицы и округления) ───
def _srgb_to_linear(c):
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(v):
    if v <= 0.0031308:
        return v * 12.92
    return 1.055 * (v ** (1.0 / 2.4)) - 0.055


_LIN8_16 = None
_DELIN = {}


def _lin_table():
    global _LIN8_16
    if _LIN8_16 is None:
        _LIN8_16 = [min(65535, round(_srgb_to_linear(s / 255) * 65535)) for s in range(256)]
    return _LIN8_16


def _delin(i):
    v = _DELIN.get(i)
    if v is None:
        v = _DELIN[i] = max(0, min(255, round(_linear_to_srgb(i / 65535) * 255)))
    return v


def choose_factor(width, height, max_pixels, max_width=None, max_height=None):
    """Наименьший целый множитель N ≥ 1 под ограничения (монотонно — бинпоиском)."""
    def ok(n):
        ow = width // n or 1
        oh = height // n or 1
        if max_pixels is not None and ow * oh > max_pixels:
            return False
        if max_width is not None and ow > max_width:
            return False
        if max_height is not None and oh > max_height:
            return False
        return True
    if ok(1):
        return 1
    lo, hi = 1, max(2, width, height)
    while not ok(hi):
        hi *= 2
    while lo < hi:
        mid = (lo + hi) // 2
        if ok(mid):
            hi = mid
        else:
            lo = mid + 1
    return lo


def _downscale_gray(gray, w, h, n, hh):
    """Целое понижение серой 8 бит в линейном свете: среднее блока n×n (хвосты отбрасываются)."""
    if n == 1:
        return w, h, bytes(gray)
    tab = _lin_table()
    ow = w // n or 1
    oh = h // n or 1
    out = bytearray(ow * oh)
    hh.stress()
    hh.stress_amount(w * h / 1024.0)
    for oy in range(oh):
        y0 = oy * n; y1 = min(y0 + n, h)
        for ox in range(ow):
            x0 = ox * n; x1 = min(x0 + n, w)
            cnt = (x1 - x0) * (y1 - y0)
            acc = 0
            for iy in range(y0, y1):
                b = iy * w
                for ix in range(x0, x1):
                    acc += tab[gray[b + ix]]
            out[oy * ow + ox] = _delin((acc + cnt // 2) // cnt)
    return ow, oh, bytes(out)


def _area_avg(gray, w, h, tw, th, hh):
    """Среднее по площади серой (w, h) → (tw, th); пролёты зажаты (≥ 1 исходного на ячейку)."""
    hh.stress()
    hh.stress_amount(tw * th / 1024.0)
    out = bytearray(tw * th)
    di = 0
    for oy in range(th):
        y0 = (oy * h) // th
        if y0 >= h:
            y0 = h - 1
        y1 = ((oy + 1) * h) // th
        if y1 <= y0:
            y1 = y0 + 1
        if y1 > h:
            y1 = h
        for ox in range(tw):
            x0 = (ox * w) // tw
            if x0 >= w:
                x0 = w - 1
            x1 = ((ox + 1) * w) // tw
            if x1 <= x0:
                x1 = x0 + 1
            if x1 > w:
                x1 = w
            s = 0; cnt = 0
            for yy in range(y0, y1):
                base = yy * w
                for xx in range(x0, x1):
                    s += gray[base + xx]
                    cnt += 1
            out[di] = (s // cnt) if cnt else gray[y0 * w + x0]
            di += 1
    return bytes(out)


def _prepare(gray, w, h, tw, th, hh):
    n = choose_factor(w, h, tw * th * 16, tw * 3, th * 3)
    rw, rh, red = _downscale_gray(gray, w, h, n, hh)
    return _area_avg(red, rw, rh, tw, th, hh)


def _sobel(gray, w, h, hh):
    """Собель серой 8 бит → (модуль, направление КОНТУРА 0..3 = - / | \\, 255 — неясно)."""
    hh.stress()
    hh.stress_amount(w * h / 256.0)
    mag = bytearray(w * h)
    drc = bytearray(w * h)
    isqrt = math.isqrt
    for y in range(h):
        r0 = (y - 1 if y > 0 else 0) * w
        r1 = y * w
        r2 = (y + 1 if y < h - 1 else h - 1) * w
        for x in range(w):
            xm = x - 1 if x > 0 else 0
            xp = x + 1 if x < w - 1 else w - 1
            a = gray[r0 + xm]; b = gray[r0 + x]; c = gray[r0 + xp]
            d = gray[r1 + xm]; f = gray[r1 + xp]
            g = gray[r2 + xm]; k = gray[r2 + x]; i = gray[r2 + xp]
            gx = (c + 2 * f + i) - (a + 2 * d + g)
            gy = (g + 2 * k + i) - (a + 2 * b + c)
            m = isqrt(gx * gx + gy * gy)
            mag[r1 + x] = 255 if m > 255 else m
            ax = gx if gx >= 0 else -gx
            ay = gy if gy >= 0 else -gy
            if ax * 5 < ay * 2 and ay * 5 < ax * 2:
                drc[r1 + x] = 255
            elif ay <= ax * 2 // 5:
                drc[r1 + x] = 2
            elif ax <= ay * 2 // 5:
                drc[r1 + x] = 0
            elif (gx > 0) == (gy > 0):
                drc[r1 + x] = 1
            else:
                drc[r1 + x] = 3
    return bytes(mag), bytes(drc)


def _otsu(gray):
    hist = [0] * 256
    for v in gray:
        hist[v] += 1
    total = len(gray)
    sum_all = sum(i * hist[i] for i in range(256))
    sum_b = 0.0; w_b = 0; best = -1.0; thr = 128
    for i in range(256):
        w_b += hist[i]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += i * hist[i]
        m_b = sum_b / w_b
        m_f = (sum_all - sum_b) / w_f
        var = w_b * w_f * (m_b - m_f) ** 2
        if var > best:
            best = var
            thr = i
    return thr


def _binarize(gray):
    t = _otsu(gray)
    return gray.translate(bytes(255 if i > t else 0 for i in range(256)))


def _charset(cs):
    if cs in (None, "curated"):
        return CURATED
    if cs == "full":
        return FULL
    if not isinstance(cs, str) or not cs:
        raise MalformedError("to_ascii: charset — 'curated' | 'full' | a non-empty string")
    return cs


def _glyph_bits(ch, n, aspect, hh):
    """Глиф белым в ячейке n·6 × n·6·(2 при aspect), кегль 0.9 высоты, по центру по ширине (ход) и
    высоте (выносные) — покрытие → серая → среднее до n×n → бит там, где серая > 30."""
    lib = _lib()
    k = 6
    cw = n * k
    chh = int(round(n * k * (_CHAR_ASPECT if aspect else 1.0)))
    size = chh * 0.9
    met = _tx.measure(lib, ch, "sans", "r", size, h=hh)
    x = (cw - met.width) / 2.0
    y = (chh - (met.ascent + met.descent)) / 2.0
    g = _tx.glyph_mask(lib, "sans", "r", ord(ch), size, h=hh)
    cell = bytearray(cw * chh)
    if g.width:
        x0 = int(round(x)) + g.left
        y0 = int(round(y + met.ascent)) + g.top
        for my in range(g.height):
            yy = y0 + my
            if yy < 0 or yy >= chh:
                continue
            for mx in range(g.width):
                xx = x0 + mx
                if 0 <= xx < cw:
                    v = int(g.mask[my * g.width + mx] * 255 + 0.5)
                    cell[yy * cw + xx] = 255 if v > 255 else v
    red = _area_avg(bytes(cell), cw, chh, n, n, hh)
    bits = 0
    for i in range(n * n):
        if red[i] > 30:
            bits |= 1 << i
    return bits


_LIB = []


def _lib():
    """Шрифты для банка глифов — свои у модуля (банки ограничены: 2 набора × 2 сетки × 2 пропорции)."""
    if not _LIB:
        _LIB.append(_font.FontLibrary())
    return _LIB[0]


def _bank(cs, n, aspect, hh):
    """(биты, знак) набора при n×n; пустые глифы отброшены. Кэш — только наборы библиотеки
    (curated, full: ≤ 8 записей); свой набор — заново и за счёт вызова (кэш не растёт без меры)."""
    key = (cs, n, aspect)
    b = _BANK_CACHE.get(key)
    if b is not None:
        return b
    hh.stress()
    hh.stress_amount(len(cs) * n * n * 16.0)
    b = []
    for ch in cs:
        bits = _glyph_bits(ch, n, aspect, hh)
        if bits:
            b.append((bits, ch))
    if cs in (CURATED, FULL):
        _BANK_CACHE[key] = b
    return b


def _ramp_char(ramp, avg, invert):
    rl = len(ramp) - 1
    t = avg if invert else 255 - avg
    return ramp[(t * rl) // 255]


def _block(gray, tw, th, cols, rows, n, hybrid, cs, ramp, invert, aspect, hh, use_glyphs=True):
    bank = _bank(_charset(cs), n, aspect, hh) if use_glyphs else ()
    hh.stress()
    hh.stress_amount(cols * rows * (len(bank) + 1) / 64.0)
    mag, drc = _sobel(gray, tw, th, hh)
    edge = _binarize(mag)
    lines = []
    nn = n * n
    for cy in range(rows):
        row = []
        for cx in range(cols):
            bits = 0; ink = 0; ssum = 0
            dc = [0, 0, 0, 0]
            for j in range(n):
                base = (cy * n + j) * tw + cx * n
                for i in range(n):
                    if edge[base + i] == 255:
                        bits |= 1 << (j * n + i)
                        ink += 1
                        d = drc[base + i]
                        if d < 4:
                            dc[d] += 1
                    ssum += gray[base + i]
            if ink < _EDGE_MIN:
                row.append(_ramp_char(ramp, ssum // nn, invert) if hybrid else " ")
                continue
            nd = dc[0] + dc[1] + dc[2] + dc[3]
            dom = 0
            for k in (1, 2, 3):
                if dc[k] > dc[dom]:
                    dom = k
            if ink <= 2 * n and nd and dc[dom] * 3 >= nd * 2:
                row.append(_DIRCH[dom])
                continue
            if not use_glyphs:
                if nd:
                    row.append(_DIRCH[dom])
                elif hybrid:
                    row.append(_ramp_char(ramp, ssum // nn, invert))
                else:
                    row.append(" ")
                continue
            best = "?"; score = -1.0
            for gb, gch in bank:
                inter = (bits & gb).bit_count()
                if inter == 0:
                    continue
                sc = inter / (bits | gb).bit_count()
                if sc > score:
                    score = sc; best = gch
            if score < 0:
                best = _ramp_char(ramp, ssum // nn, invert)
            row.append(best)
        lines.append("".join(row))
    return "\n".join(lines)


def gray_to_ascii(gray, w, ht, cols=100, mode="brightness", aspect=True, ramp=None, invert=False, hybrid=True,
                  charset="curated", h=None):
    """Серая 8 бит (w × ht, байты) → ASCII-текст. Существо — `h=` (вход читается целиком: заряд и
    транзитная память — до работы). Режимы — `MODES`; `cols` — ширина в знаках, строки — из картинки
    и пропорции знака ~1:2 (`aspect=False` — 1:1)."""
    hh = _builder_h(h)
    hh.stress()
    if w > 0 and ht > 0:
        hh.bits_cost(w * ht, 30)
        hh.stress_amount(w * ht / 1024.0)
    if mode not in MODES:
        raise MalformedError("to_ascii: mode %r (there are: %s)" % (mode, ", ".join(MODES)))
    ramp = RAMP_DEFAULT if ramp is None else ramp
    if not isinstance(ramp, str) or not ramp:
        raise MalformedError("to_ascii: ramp — a non-empty string")
    if w <= 0 or ht <= 0:
        return ""
    try:
        c = int(cols)
    except (TypeError, ValueError, OverflowError):
        raise MalformedError("to_ascii: cols — an integer ≥ 1")
    hh.bits_cost(max(1, c), 16)
    cols = max(1, c)
    ca = _CHAR_ASPECT if aspect else 1.0
    rows = max(1, int(round(ht * cols / (w * ca))))
    hh.stress()
    hh.stress_amount(cols * rows / 64.0)
    if mode == "brightness":
        g = _prepare(gray, w, ht, cols, rows, hh)
        rl = len(ramp) - 1
        table = [ramp[((i if invert else 255 - i) * rl) // 255] for i in range(256)]
        return "\n".join("".join(table[v] for v in g[r * cols:(r + 1) * cols]) for r in range(rows))
    n = 3 if mode == "block3" else 5
    tw, th = cols * n, rows * n
    g = _prepare(gray, w, ht, tw, th, hh)
    return _block(g, tw, th, cols, rows, n, hybrid, charset, ramp, invert, aspect, hh, use_glyphs=(n == 5))
