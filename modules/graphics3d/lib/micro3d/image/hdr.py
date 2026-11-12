# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""image.hdr — Radiance HDR (RGBE, АРХ_IO §6): декод в линейную float-картинку (окружение-HDRI) и
энкод float-кадра. Формат по открытому описанию Radiance: заголовок строками до пустой, строка
размера (`-Y H +X W` и прочие ориентации), строки пикселей — плоские RGBE или RLE по каналам
(«новый» RLE: 2, 2, ширина). Значение: c = (m + 0.5)/256 · 2^(e − 128), e = 0 — ноль; EXPOSURE
заголовка делит. Старый RLE (повтор предыдущего пикселя) не поддержан — отказ с причиной."""
import array as _array
import math

from ..core.errors import MalformedError, UnsupportedError
from .model import Image

_P_SIDE = 1 << 16             # сторона: тяжело 16K (HDRI 16384×8192) → ×4 — разрядность
_P_AREA = 1 << 28             # площадь: тяжело 1.3·10⁸ → ×2


def sniff_hdr(data):
    return bytes(data[:2]) == b"#?"


def _header(data, h):
    """→ (ширина, высота, flip_y, flip_x, swap, exposure, смещение тела)."""
    pos = 0
    n = len(data)
    exposure = 1.0
    fmt = None
    lines = 0
    while True:
        nl = data.find(b"\n", pos)
        if nl < 0:
            raise MalformedError("HDR: header without an end")
        line = bytes(data[pos:nl]).strip()
        pos = nl + 1
        lines += 1
        h.stress()
        if lines > 4096:
            raise MalformedError("HDR: header longer than 4096 lines")
        if not line:
            break
        if line.startswith(b"FORMAT="):
            fmt = line[7:].decode("ascii", "replace")
        elif line.startswith(b"EXPOSURE="):
            try:
                e = float(line[9:])
            except ValueError:
                raise MalformedError("HDR: EXPOSURE is not a number") from None
            if not (e > 0 and math.isfinite(e)):
                raise MalformedError("HDR: EXPOSURE ≤ 0")
            exposure *= e
    if fmt is not None and fmt != "32-bit_rle_rgbe":
        raise UnsupportedError("HDR: FORMAT=%s (32-bit_rle_rgbe is read)" % fmt)
    nl = data.find(b"\n", pos)
    if nl < 0 or nl - pos > 64:
        raise MalformedError("HDR: no size line")
    t = bytes(data[pos:nl]).decode("ascii", "replace").split()
    pos = nl + 1
    if len(t) != 4 or t[0] not in ("-Y", "+Y", "-X", "+X") or t[2] not in ("-Y", "+Y", "-X", "+X"):
        raise MalformedError("HDR: size line %r" % " ".join(t))
    for v in (t[1], t[3]):
        h.charge_str_to_int(v)
    try:
        a, b = int(t[1]), int(t[3])
    except ValueError:
        raise MalformedError("HDR: size is not an integer") from None
    if a <= 0 or b <= 0:
        raise MalformedError("HDR: zero size")
    swap = t[0][1] == "X"                         # строки — столбцы картинки
    if swap:
        raise UnsupportedError("HDR: orientation %s %s (lines along X) is not supported" % (t[0], t[2]))
    height, width = a, b
    return width, height, t[0] == "+Y", t[2] == "-X", exposure, pos


def decode_hdr(data, h):
    """Байты .hdr → `Image` (RGB, float, линейный)."""
    if not sniff_hdr(data):
        raise MalformedError("not HDR (signature #?)")
    data = bytes(data)
    h.stress()
    h.stress_amount(len(data) / 4096.0)
    w, ht, flip_y, flip_x, exposure, pos = _header(data, h)
    h.bits_cost(w, 17)
    h.bits_cost(ht, 17)
    h.strangeness(w, _P_SIDE)
    h.strangeness(ht, _P_SIDE)
    h.strangeness(w * ht, _P_AREA)                # заявленной площади не верим — страх ДО тела
    h.stress_amount(w * ht / 1024.0)
    h.charge(w * ht * 3 * 4 + w * 4 * 2)
    out = _array.array("f", bytes(w * ht * 3 * 4))
    scan = bytearray(w * 4)
    n = len(data)
    inv = 1.0 / exposure
    for y in range(ht):
        h.stress()
        if pos + 4 > n:
            raise MalformedError("HDR: body shorter than declared (line %d)" % y)
        b0, b1, b2, b3 = data[pos], data[pos + 1], data[pos + 2], data[pos + 3]
        if 8 <= w < 32768 and b0 == 2 and b1 == 2 and not (b2 & 0x80):
            if (b2 << 8 | b3) != w:
                raise MalformedError("HDR: RLE line width %d ≠ %d" % (b2 << 8 | b3, w))
            pos += 4
            for c in range(4):                    # канал за каналом
                x = 0
                while x < w:
                    if pos >= n:
                        raise MalformedError("HDR: RLE past the end of the file")
                    cnt = data[pos]
                    pos += 1
                    if cnt > 128:
                        cnt -= 128
                        if x + cnt > w or pos >= n:
                            raise MalformedError("HDR: RLE repeat past the line")
                        v = data[pos]
                        pos += 1
                        for k in range(cnt):
                            scan[(x + k) * 4 + c] = v
                    else:
                        if cnt == 0 or x + cnt > w or pos + cnt > n:
                            raise MalformedError("HDR: RLE run past the line")
                        for k in range(cnt):
                            scan[(x + k) * 4 + c] = data[pos + k]
                        pos += cnt
                    x += cnt
        else:
            if pos + 4 * w > n:
                raise MalformedError("HDR: flat line past the end of the file")
            row = data[pos:pos + 4 * w]
            for k in range(w):
                if row[4 * k] == 1 and row[4 * k + 1] == 1 and row[4 * k + 2] == 1:
                    raise UnsupportedError("HDR: old RLE (pixel repeat) is not supported")
            scan[:] = row
            pos += 4 * w
        yy = (ht - 1 - y) if flip_y else y
        base = yy * w * 3
        for x in range(w):
            r, g, b, e = scan[4 * x], scan[4 * x + 1], scan[4 * x + 2], scan[4 * x + 3]
            xx = (w - 1 - x) if flip_x else x
            o = base + xx * 3
            if e:
                f = math.ldexp(1.0, e - 136) * inv          # (m + 0.5)/256 · 2^(e−128)
                out[o] = (r + 0.5) * f
                out[o + 1] = (g + 0.5) * f
                out[o + 2] = (b + 0.5) * f
    return Image(w, ht, 3, out, "linear")


def _rgbe(r, g, b):
    """Линейный RGB → (R, G, B, E): общая экспонента по максимуму (за пределами 2^127 — зажим)."""
    v = max(r, g, b)
    if not (v > 1e-38):
        return 0, 0, 0, 0
    if not math.isfinite(v):
        return 255, 255, 255, 255
    m, e = math.frexp(v)                          # v = m·2^e, m ∈ [0.5, 1)
    if e + 128 > 255:
        k = 255.0 / v
        return int(r * k), int(g * k), int(b * k), 255
    if e + 128 < 1:
        return 0, 0, 0, 0
    s = m * 256.0 / v
    return min(255, int(r * s)), min(255, int(g * s)), min(255, int(b * s)), e + 128


def encode_hdr(width, height, channels, data, h):
    """Float-картинка (строки сверху вниз, 1/3/4 канала; альфа отбрасывается, серый — в RGB) →
    байты .hdr (RLE по каналам при ширине 8…32767, иначе плоско)."""
    if channels not in (1, 3, 4):
        raise MalformedError("encode_hdr: 1, 3 or 4 channels")
    if len(data) != width * height * channels:
        raise MalformedError("encode_hdr: size does not match width*height*%d" % channels)
    h.stress()
    h.stress_amount(width * height / 512.0)
    h.charge(width * height * 5 + 256)
    out = bytearray(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\nSOFTWARE=micro3d\n\n-Y %d +X %d\n" % (height, width))
    rle = 8 <= width < 32768
    for y in range(height):
        h.stress()
        px = bytearray(4 * width)
        for x in range(width):
            i = (y * width + x) * channels
            if channels == 1:
                r = g = b = float(data[i])
            else:
                r, g, b = float(data[i]), float(data[i + 1]), float(data[i + 2])
            px[4 * x:4 * x + 4] = bytes(_rgbe(max(r, 0.0), max(g, 0.0), max(b, 0.0)))
        if not rle:
            out += px
            continue
        out += bytes((2, 2, width >> 8, width & 0xFF))
        for c in range(4):
            ch = px[c::4]
            x = 0
            while x < width:
                run = 1                           # повтор
                while x + run < width and run < 127 and ch[x + run] == ch[x]:
                    run += 1
                if run >= 3:
                    out += bytes((128 + run, ch[x]))
                    x += run
                    continue
                k = x                             # отрезок до следующего повтора ≥ 3
                while k < width and k - x < 128:
                    if k + 2 < width and ch[k] == ch[k + 1] == ch[k + 2]:
                        break
                    k += 1
                out.append(k - x)
                out += ch[x:k]
                x = k
    return bytes(out)
