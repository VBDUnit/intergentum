# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microvideo: YUV 4:2:0 -> RGB / BGR для ImageFrame.

Формула (целочисленная, сдвиг 8): BT.601 / BT.709, limited / full; цветность —
ближайшая (точка x берёт отсчёт цветности x >> 1):
    r = clip((yt[Y] + rv[Cr]) >> 8)
    g = clip((yt[Y] + gu[Cb] + gv[Cr]) >> 8)
    b = clip((yt[Y] + bu[Cb]) >> 8)
Коэффициенты — из матриц Rec. ITU-R BT.601 и BT.709 в шкале 256.

Два пути, байт в байт одинаковые:
  * ядро Rust (дверь хоста, функция h264_yuv_to_rgb);
  * чистый Python — без цикла по точкам: строки кадра идут полосами, и каждая
    полоса считается целиком на больших целых. Каждая точка — «дорожка» в
    3 байта; слагаемые формулы раскладываются по дорожкам таблицами
    (bytes.translate) и складываются одним сложением на полосу. Смещения таблиц
    подобраны так, что каждое слагаемое неотрицательно, сумма не выходит из
    дорожки (меньше 2**24), а сдвиг на 8 даёт floor(s / 256) + 512. Срез в
    [0, 255] — по старшему байту результата, тоже таблицами.

Буфер: любой изменяемый (bytearray, memoryview) размером не меньше
width*height*3. С готовым буфером — ни одного выделения под результат.
"""
from . import h264dec as _H
from .mv_types import ArgumentError, UnsupportedError, panic_from


def _coeff_tables(bt709, full_range):
    """Таблицы (yt, rv, gu, gv, bu) по 256 значений."""
    if full_range:
        ky, yo = 256, 0
        kr, kgu, kgv, kb = (403, 48, 120, 475) if bt709 else (359, 88, 183, 454)
    else:
        ky, yo = 298, 16
        kr, kgu, kgv, kb = (459, 55, 136, 541) if bt709 else (409, 100, 208, 516)
    yt = tuple(ky * (y - yo) + 128 for y in range(256))       # +128 — округление
    rv = tuple(kr * (c - 128) for c in range(256))
    gu = tuple(-kgu * (c - 128) for c in range(256))
    gv = tuple(-kgv * (c - 128) for c in range(256))
    bu = tuple(kb * (c - 128) for c in range(256))
    return yt, rv, gu, gv, bu


# Смещения слагаемых: у каждой суммы общее смещение 512 * 256, так что
# (сумма + смещение) >> 8 == floor(сумма / 256) + 512.
_BIAS_Y = 8192
_BIAS_RB = 512 * 256 - _BIAS_Y            # rv и bu
_BIAS_GU = 32768
_BIAS_GV = 512 * 256 - _BIAS_Y - _BIAS_GU


def _lane_tables(values, bias):
    """Три таблицы translate: младший, средний, старший байт (value + bias)."""
    v = [x + bias for x in values]
    if min(v) < 0 or max(v) >= 1 << 22:
        raise ArgumentError("colour table out of lane range")
    return (bytes(x & 255 for x in v), bytes((x >> 8) & 255 for x in v),
            bytes(x >> 16 for x in v))


def _build():
    out = {}
    for bt709 in (False, True):
        for full in (False, True):
            yt, rv, gu, gv, bu = _coeff_tables(bt709, full)
            out[(bt709, full)] = (_lane_tables(yt, _BIAS_Y), _lane_tables(rv, _BIAS_RB),
                                  _lane_tables(gu, _BIAS_GU), _lane_tables(gv, _BIAS_GV),
                                  _lane_tables(bu, _BIAS_RB))
    return out


_LANES = _build()                         # неизменяемо после импорта
# Срез: результат + 512 лежит в 11 битах; старший байт 2 — в диапазоне,
# меньше — 0, больше — 255.
_KEEP = bytes(255 if h == 2 else 0 for h in range(256))
_SAT = bytes(255 if h >= 3 else 0 for h in range(256))
_STRIP_PX = 1 << 14                       # точек в полосе (замер: быстрее всего ~16 тыс.)


def rgb_buffer(width, height):
    """Буфер ровно под кадр RGB/BGR: 3 байта на точку, строки подряд."""
    return bytearray(width * height * 3)


def convert(frame, buf, being, order, backend="auto"):
    """Перевод видимой части кадра в RGB ("rgb") или BGR ("bgr")."""
    if frame.pixel_format != "yuv420p":
        if frame.pixel_format == "rgb24" and order == "rgb":
            n = frame.width * frame.height * 3
            if buf is None:
                buf = bytearray(n)
            memoryview(buf).cast("B")[:n] = frame.planes[0][:n]
            return buf
        raise UnsupportedError("conversion %s -> %s is not supported"
                               % (frame.pixel_format, order))
    need = frame.rgb_size()
    # Существо: переданное или своё свежее — преобразование готового кадра есть
    # отдельный процесс над объектом.
    h = being if being is not None else _H.Homeostasis(_H.DEFAULT)
    try:
        h.touch("to-" + order)
        h.tax(frame.width * frame.height, h.limits.px_tax, order + "-px")   # пиксели — пачкой
        if buf is None:
            h.charge(need, order + "-buffer")  # кортизол ДО выделения
        # полоса Python-пути: ~12 байт на точку полосы живут одновременно
        h.charge(12 * _STRIP_PX, order + "-strip")
    except (_H.SerotoninBurnout, _H.CortisolBurnout) as e:
        raise panic_from(e) from e
    try:
        if buf is None:
            buf = bytearray(need)
        mv = memoryview(buf).cast("B")
        if len(mv) < need:
            raise ArgumentError("buffer of %d bytes is smaller than %d (%dx%dx3)"
                                % (len(mv), need, frame.width, frame.height))
        if mv.readonly:
            raise ArgumentError("buffer is read-only")
        try:
            core = _H.native_core(backend)
        except _H.NativeCoreError as e:
            raise UnsupportedError(str(e)) from e
        if core is not None:
            _native_path(core, frame, mv, order)
        else:
            _python_path(frame, mv, order)
    finally:
        h.release(12 * _STRIP_PX)
    return buf


def _native_path(core, frame, mv, order):
    Y, Cb, Cr = frame.planes
    rc = core.h264_yuv_to_rgb(
        Y, len(Y), Cb, len(Cb), Cr, len(Cr),
        frame.stride_y, frame.stride_c, frame.crop_x, frame.crop_y,
        frame.width, frame.height,
        1 if frame.matrix == "bt709" else 0, 1 if frame.full_range else 0,
        0 if order == "rgb" else 1, mv, len(mv))
    if rc != 0:
        raise _H.NativeCoreError("yuv-to-rgb: native core returned code %d" % rc, rc)


def _python_path(frame, mv, order):
    t_y, t_rv, t_gu, t_gv, t_bu = _LANES[(frame.matrix == "bt709", bool(frame.full_range))]
    Y, Cb, Cr = frame.planes
    sy, sc = frame.stride_y, frame.stride_c
    x0, y0, w, hgt = frame.crop_x, frame.crop_y, frame.width, frame.height
    if w <= 0 or hgt <= 0:
        return
    ri, bi = (0, 2) if order == "rgb" else (2, 0)
    odd = x0 & 1
    c0 = x0 >> 1
    cn = ((x0 + w - 1) >> 1) - c0 + 1          # отсчётов цветности в строке
    rows = max(1, _STRIP_PX // w)
    mask_cache = {}
    o = 0
    y = y0
    end = y0 + hgt
    while y < end:
        k = min(rows, end - y)
        n = k * w
        ys = bytearray(n)
        cbs = bytearray(n)
        crs = bytearray(n)
        last = -1
        for r in range(k):
            yy = y + r
            a = r * w
            ys[a:a + w] = Y[yy * sy + x0:yy * sy + x0 + w]
            crow = yy >> 1
            if crow != last:
                last = crow
                base = crow * sc + c0
                ub = _upsample(Cb[base:base + cn], cn, odd, w)
                ur = _upsample(Cr[base:base + cn], cn, odd, w)
            cbs[a:a + w] = ub
            crs[a:a + w] = ur
        mask = mask_cache.get(n)
        if mask is None:
            mask = int.from_bytes(b"\xff\xff\x00" * n, "little")
            mask_cache[n] = mask
        ly = _lanes(ys, t_y, n)
        r_ = _clip(((ly + _lanes(crs, t_rv, n)) >> 8) & mask, n)
        g_ = _clip(((ly + _lanes(cbs, t_gu, n) + _lanes(crs, t_gv, n)) >> 8) & mask, n)
        b_ = _clip(((ly + _lanes(cbs, t_bu, n)) >> 8) & mask, n)
        seg = mv[o:o + 3 * n]
        seg[ri::3] = r_
        seg[1::3] = g_
        seg[bi::3] = b_
        seg.release()
        o += 3 * n
        y += k


def _upsample(c, cn, odd, w):
    """Строка цветности -> по отсчёту на точку (ближайший)."""
    d = bytearray(2 * cn)
    d[0::2] = c
    d[1::2] = c
    return d[odd:odd + w]


def _lanes(src, tabs, n):
    """Байты -> большое целое из дорожек по 3 байта (значения таблиц)."""
    out = bytearray(3 * n)
    out[0::3] = src.translate(tabs[0])
    out[1::3] = src.translate(tabs[1])
    out[2::3] = src.translate(tabs[2])
    return int.from_bytes(out, "little")


def _clip(v, n):
    """Дорожки (результат + 512) -> байты результата со срезом в [0, 255]."""
    b = v.to_bytes(3 * n, "little")
    lo = b[0::3]
    hi = b[1::3]
    keep = int.from_bytes(hi.translate(_KEEP), "little")
    sat = int.from_bytes(hi.translate(_SAT), "little")
    return ((int.from_bytes(lo, "little") & keep) | sat).to_bytes(n, "little")
