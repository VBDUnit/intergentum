# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Integrating box downscale by an integer factor N, plus a gamma curve filter.

DOWNSCALE
  * Single uniform integer factor N on both axes (aspect ratio preserved).
  * N is the smallest integer bringing the result within ALL of:
      out_w*out_h <= max_pixels, out_w <= max_width, out_h <= max_height.
  * Crop W,H down to the nearest multiple of N (drop < N edge px), then average
    honest N x N blocks -- true area integration, no ringing, kills moire.
  * Extreme aspect: a dimension that would floor to 0 is clamped to 1.

Two orthogonal, REQUIRED, keyword-only knobs control colour handling:

  gamma : "off" | "full"
      "full" averages colour in linear light (sRGB transfer applied before the
      sum and inverted after) -- fixes the classic darkening of naive averaging.
      "off" averages raw samples (a defensive shrink; the caller is responsible
      for noting that colours on gradients may be slightly off).

  bleed : "off" | "on"   (only meaningful for formats with alpha)
      "off" = premultiplied-alpha averaging: colour is weighted by alpha, so
      fully/partly transparent pixels do not bleed their colour into opaque ones
      (the photographically correct choice; no dark halos at edges).
      "on"  = straight unweighted RGB average: every pixel's colour counts the
      same regardless of alpha, so RGB "bleeds" into transparent regions. Useful
      for sprite/compositing pipelines that sample the texture later and need the
      colour preserved under transparent texels. Alpha itself is always a plain
      mean. For formats without alpha, bleed has no effect.

  alpha_floor : int = 1   (only meaningful when bleed="off")
      Pixels with alpha < alpha_floor are treated as fully transparent (no colour
      and no alpha contribution). The default 1 means only alpha==0 is dropped,
      which is exact (a==0 contributes nothing anyway). Raise it to ignore nearly
      transparent pixels for speed at a tiny accuracy cost; set 0 to force every
      pixel (including alpha==0) through the full premultiplied formula.

There are two implementations with the SAME contract and arithmetic:
  _downscale_reference -- dead-simple per-pixel loops; the oracle. Also the
      fallback for float formats and degenerate (N > dimension) cases.
  _swar_downscale -- vectorised fast path for uint8/uint16 via byte-packed SWAR
      reduction. Byte-for-byte identical to the reference on its supported cases
      (the test-suite asserts this across the whole format x N matrix).

GAMMA FILTER
  gamma_filter(img, g) applies a per-channel power curve  out = (s/max)**g * max
  to the colour channels (alpha passes through untouched). This is a tone curve,
  not compositing, so alpha is never premultiplied here. Any format; uint8 via a
  256-entry translate table, uint16 via a 65536-entry LUT, float via x**g.
"""

import array as _array
from itertools import compress as _compress

from . import host as _host
from ._core import (
    armed, need_organism,
    DecodeError,
    UnsupportedError,
    format_channels,
    format_bits,
    format_kind,
    has_alpha,
    bytes_per_pixel,
    validate_buffer,
    charge_layer,
    _array_view,
)

_BE = _array.array("H", b"\x00\x01")[0] == 1   # native big-endian? (array.frombytes is native)


# --------------------------------------------------------------------------
# sRGB transfer function
# --------------------------------------------------------------------------

def _srgb_to_linear(c):  # c in [0,1] -> linear [0,1]
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(l):  # linear [0,1] -> sRGB [0,1]
    if l <= 0.0031308:
        return l * 12.92
    return 1.055 * (l ** (1.0 / 2.4)) - 0.055


# --------------------------------------------------------------------------
# Lookup tables (built once, lazily -- keeps import cheap for decode-only users)
# --------------------------------------------------------------------------
#
# Work space is 16-bit "linear-ish": a transfer LUT maps each colour sample to
# 0..65535, the block is summed there, and a delin table maps the averaged work
# value back to an output sample. The (transfer, delin) pair is chosen by
# (gamma, bits); for gamma="off" both are the identity scaled to the depth.

_TABLES_READY = False


def _ensure_tables():
    if _TABLES_READY:
        return
    with _host.host_lock("tables"):          # built once; _TABLES_READY is set LAST
        if not _TABLES_READY:
            _build_resize_tables()


def _build_resize_tables():
    global _TABLES_READY
    global LIN8_16, LO8, HI8, DELIN16_8, DELIN_RAW8
    global LUT16_LIN, DELIN16_16
    global PM8, PM8_RAW, PM8_LO, PM8_HI, PM8R_LO, PM8R_HI, _T_NOT255
    # 8-bit colour -> linear scaled to 16-bit
    LIN8_16 = [min(65535, round(_srgb_to_linear(s / 255) * 65535)) for s in range(256)]
    LO8 = bytes(v & 0xFF for v in LIN8_16)
    HI8 = bytes(v >> 8 for v in LIN8_16)
    # work(16-bit) -> 8-bit sample
    DELIN16_8 = bytes(max(0, min(255, round(_linear_to_srgb(i / 65535) * 255)))
                      for i in range(65536))
    DELIN_RAW8 = bytes(max(0, min(255, round(i * 255 / 65535))) for i in range(65536))
    # 16-bit colour -> linear (16-bit); work(16-bit) -> srgb(16-bit)
    # a compact uint16 array, like DELIN16_16 (a list of 65536 Python ints held
    # ~2.5 MB for the whole process; indexing is identical)
    LUT16_LIN = _array.array(
        "H", (min(65535, round(_srgb_to_linear(v / 65535) * 65535)) for v in range(65536)))
    DELIN16_16 = _array.array(
        "H", (max(0, min(65535, round(_linear_to_srgb(i / 65535) * 65535)))
              for i in range(65536)))
    # premult tables: PM[colour*256+alpha] = round(transfer(colour)*alpha_n*65535)
    PM8 = _array.array("H")        # gamma full (linear)
    PM8_RAW = _array.array("H")    # gamma off  (raw)
    for color in range(256):
        lc = _srgb_to_linear(color / 255)
        rc = color / 255.0
        for a in range(256):
            an = a / 255.0
            PM8.append(min(65535, round(lc * an * 65535)))
            PM8_RAW.append(min(65535, round(rc * an * 65535)))
    PM8_LO = bytes(PM8[i] & 0xFF for i in range(65536))
    PM8_HI = bytes(PM8[i] >> 8 for i in range(65536))
    PM8R_LO = bytes(PM8_RAW[i] & 0xFF for i in range(65536))
    PM8R_HI = bytes(PM8_RAW[i] >> 8 for i in range(65536))
    # byte -> 1 unless byte==255 (detects 16-bit alpha==65535: both bytes 255)
    _T_NOT255 = bytes(0 if i == 255 else 1 for i in range(256))
    _TABLES_READY = True


# --------------------------------------------------------------------------
# factor selection
# --------------------------------------------------------------------------

def choose_factor(width, height, max_pixels, max_width=None, max_height=None):
    """Smallest integer N>=1 meeting all constraints (monotonic => binary search)."""
    if max_pixels is not None and max_pixels < 1:
        raise DecodeError("max_pixels must be >= 1")
    if max_width is not None and max_width < 1:
        raise DecodeError("max_width must be >= 1")
    if max_height is not None and max_height < 1:
        raise DecodeError("max_height must be >= 1")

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


# --------------------------------------------------------------------------
# transfer/delin selection
# --------------------------------------------------------------------------

def _transfer_delin(gamma, bits):
    """Return (transfer_list_or_None, delin_table_or_None) for (gamma,bits).

    transfer maps a colour sample -> 0..65535 work value (None == identity, i.e.
    16-bit raw passes through). delin maps work value -> output sample (None ==
    identity for 16-bit raw)."""
    if gamma == "full":
        if bits == 8:
            return LIN8_16, DELIN16_8
        return LUT16_LIN, DELIN16_16
    # gamma off (raw)
    if bits == 8:
        return None, DELIN_RAW8       # transfer s -> s*257 handled inline
    return None, None                 # 16-bit raw: identity both ways


# --------------------------------------------------------------------------
# reference downscale (oracle): integer arithmetic identical to the fast path,
# but computed with dead-simple per-pixel loops. Also the float / degenerate
# fallback. Defines truth; the fast path is asserted byte-equal to this.
# --------------------------------------------------------------------------

def _downscale_reference(w, h, fmt, data, n, gamma, bleed, alpha_floor):
    """Dead-simple per-pixel oracle. For uint it mirrors the SWAR fast path's
    exact integer arithmetic (same LUTs, same rounding) so the fast path can be
    asserted byte-equal. For float it is the actual implementation."""
    _ensure_tables()
    channels = format_channels(fmt)
    bits = format_bits(fmt)
    kind = format_kind(fmt)
    alpha = has_alpha(fmt)
    bpp = bytes_per_pixel(fmt)
    ow = w // n or 1
    oh = h // n or 1
    color_idx = [0, 1, 2] if channels >= 3 else list(range(channels))
    aidx = 3 if alpha else None
    cnt_full = n * n
    use_g = gamma == "full"
    premult = alpha and bleed == "off"

    # ---- float path (also the degenerate fallback for float) ----
    if kind == "float":
        mv = memoryview(data).cast("f")
        out_arr = _array.array("f", bytes(ow * oh * channels * 4))
        def fget(y, x, c):
            return mv[(y * w + x) * channels + c]
        for oy in range(oh):
            y0 = oy * n; y1 = min(y0 + n, h)
            for ox in range(ow):
                x0 = ox * n; x1 = min(x0 + n, w)
                count = (x1 - x0) * (y1 - y0)
                off0 = (oy * ow + ox) * channels
                if premult:
                    asum = 0.0; pre = [0.0, 0.0, 0.0]
                    for iy in range(y0, y1):
                        for ix in range(x0, x1):
                            a = fget(iy, ix, aidx); asum += a
                            for k, ci in enumerate(color_idx):
                                s = fget(iy, ix, ci)
                                lin = _srgb_to_linear(s) if use_g else s
                                pre[k] += lin * a
                    aavg = asum / count
                    for k, ci in enumerate(color_idx):
                        linc = (pre[k] / asum) if asum > 0 else 0.0
                        out_arr[off0 + ci] = _linear_to_srgb(linc) if use_g else linc
                    out_arr[off0 + aidx] = aavg
                else:
                    allc = color_idx + ([aidx] if alpha else [])
                    for ci in allc:
                        acc = 0.0; isA = ci == aidx
                        for iy in range(y0, y1):
                            for ix in range(x0, x1):
                                s = fget(iy, ix, ci)
                                acc += s if (isA or not use_g) else _srgb_to_linear(s)
                        avg = acc / count
                        out_arr[off0 + ci] = avg if (isA or not use_g) else _linear_to_srgb(avg)
        return bytearray(out_arr.tobytes())

    # ---- uint path: integer arithmetic identical to the SWAR fast path ----
    if bits == 8:
        def get(y, x, c):
            return data[(y * w + x) * channels + c]
        amax = 255
    else:
        def get(y, x, c):
            o = ((y * w + x) * channels + c) * 2
            return data[o] | (data[o + 1] << 8)
        amax = 65535
    out_buf = bytearray(ow * oh * bpp)

    def put(off, v):
        if bits == 8:
            out_buf[off] = v
        else:
            out_buf[off * 2] = v & 0xFF
            out_buf[off * 2 + 1] = (v >> 8) & 0xFF

    transfer, delin = _transfer_delin(gamma, bits)  # for gamma-full colour
    if premult:
        if bits == 8:
            pm = PM8 if use_g else PM8_RAW
        lut16 = LUT16_LIN if use_g else None
        delin_p = DELIN16_8 if (bits == 8 and use_g) else (
            DELIN_RAW8 if bits == 8 else (DELIN16_16 if use_g else None))

    for oy in range(oh):
        y0 = oy * n; y1 = min(y0 + n, h)
        for ox in range(ow):
            x0 = ox * n; x1 = min(x0 + n, w)
            count = (x1 - x0) * (y1 - y0)
            half = count // 2
            off0 = (oy * ow + ox) * channels
            if premult:
                asum = 0; csum = [0, 0, 0]
                for iy in range(y0, y1):
                    for ix in range(x0, x1):
                        a = get(iy, ix, aidx)
                        if a < alpha_floor:
                            continue
                        asum += a
                        for k, ci in enumerate(color_idx):
                            s = get(iy, ix, ci)
                            if bits == 8:
                                csum[k] += pm[(s << 8) | a]
                            elif use_g:
                                csum[k] += (lut16[s] * a + 32767) // 65535
                            else:
                                csum[k] += (s * a + 32767) // 65535
                for k, ci in enumerate(color_idx):
                    if asum > 0:
                        work = csum[k] * amax / asum
                        if work > 65535.0:
                            work = 65535.0
                        iv = int(work + 0.5)
                        oc = iv if delin_p is None else delin_p[iv]
                    else:
                        oc = 0
                    put(off0 + ci, oc)
                put(off0 + aidx, (asum + half) // cnt_full)
            else:
                allc = color_idx + ([aidx] if alpha else [])
                for ci in allc:
                    isA = ci == aidx
                    acc = 0
                    if isA or not use_g:
                        for iy in range(y0, y1):
                            for ix in range(x0, x1):
                                acc += get(iy, ix, ci)
                        put(off0 + ci, (acc + half) // count)
                    else:
                        for iy in range(y0, y1):
                            for ix in range(x0, x1):
                                acc += transfer[get(iy, ix, ci)]
                        put(off0 + ci, delin[(acc + half) // count])
    return out_buf


# --------------------------------------------------------------------------
# SWAR fast path (uint8 / uint16)
# --------------------------------------------------------------------------

def lane_bytes_for(max_sum):
    return max(4, (max_sum.bit_length() + 7) // 8)


def swar_block_sums(buf, w, h, n, lb):
    """buf holds w*h lanes (lb bytes LE). Return (ow, oh, flat list of block sums)."""
    ow = w // n
    oh = h // n
    L = lb * 8
    step = n * lb
    rowbytes = w * lb
    nbytes = lb * w
    sums = []
    for oy in range(oh):
        base = oy * n * rowbytes
        acc = int.from_bytes(buf[base:base + rowbytes], "little")
        for k in range(1, n):
            b2 = base + k * rowbytes
            acc += int.from_bytes(buf[b2:b2 + rowbytes], "little")
        y = acc
        for s in range(1, n):
            y = y + (acc >> (s * L))
        yb = y.to_bytes(nbytes, "little")
        ob = bytearray(lb * ow)
        for bo in range(lb):
            ob[bo::lb] = yb[bo::step][:ow]
        if lb == 4:
            va = _array.array("I")
            va.frombytes(bytes(ob))
            if _BE:
                va.byteswap()
            sums.extend(va)
        else:
            for i in range(ow):
                sums.append(int.from_bytes(ob[i * lb:(i + 1) * lb], "little"))
    return ow, oh, sums


def _pack_lohi(lo, hi, lb):
    buf = bytearray(lb * len(lo))
    buf[0::lb] = lo
    if hi is not None:
        buf[1::lb] = hi
    return buf


def _swar_downscale(w, h, fmt, data, n, gamma, bleed, alpha_floor):
    _ensure_tables()
    ch = format_channels(fmt)
    bits = format_bits(fmt)
    alpha = has_alpha(fmt)
    obpp = bytes_per_pixel(fmt)
    ow = w // n
    oh = h // n
    out = bytearray(ow * oh * obpp)
    cnt = n * n
    half = cnt // 2
    color_idx = [0, 1, 2] if ch >= 3 else list(range(ch))
    use_g = gamma == "full"
    premult = alpha and bleed == "off"

    if premult:
        lb = lane_bytes_for(cnt * 65535)
        floor = alpha_floor
        if bits == 8:
            pm_lo = PM8_LO if use_g else PM8R_LO
            pm_hi = PM8_HI if use_g else PM8R_HI
            pm = PM8 if use_g else PM8_RAW
            if floor > 1:
                ftab = bytes(0 if i < floor else i for i in range(256))
                aplane = data[3::ch].translate(ftab)
            else:
                aplane = data[3::ch]
            abuf = _pack_lohi(aplane, None, lb)

            def premult_buf(c):
                cp = data[c::ch]
                ap = aplane
                if lb == 4:
                    idx = bytearray(2 * len(cp))
                    idx[0::2] = ap
                    idx[1::2] = cp
                    ia = _array.array("H")
                    ia.frombytes(bytes(idx))
                    if _BE:
                        ia.byteswap()
                    buf = bytearray(4 * len(cp))
                    buf[0::4] = bytes([pm_lo[v] for v in ia])
                    buf[1::4] = bytes([pm_hi[v] for v in ia])
                    return buf
                pv = [pm[(cp[i] << 8) | ap[i]] for i in range(len(cp))]
                return _pack_lohi(bytes(v & 0xFF for v in pv),
                                  bytes(v >> 8 for v in pv), lb)
            delin = DELIN16_8 if use_g else DELIN_RAW8
        else:
            lut = LUT16_LIN if use_g else None
            alo = data[6::ch * 2]
            ahi = data[7::ch * 2]
            np_ = len(alo)
            abuf16 = bytearray(2 * np_)
            abuf16[0::2] = alo
            abuf16[1::2] = ahi
            av = _array.array("H")
            av.frombytes(bytes(abuf16))
            if _BE:
                av.byteswap()
            if floor > 1:
                av = [0 if x < floor else x for x in av]
            abuf = _pack_lohi(bytes(x & 0xFF for x in av),
                              bytes(x >> 8 for x in av), lb)

            def premult_buf(c):
                clo = data[c * 2::ch * 2]
                chi = data[c * 2 + 1::ch * 2]
                cb = bytearray(2 * np_)
                cb[0::2] = clo
                cb[1::2] = chi
                col = _array.array("H")
                col.frombytes(bytes(cb))
                if _BE:
                    col.byteswap()
                if lut is not None:
                    pv = [lut[x] for x in col]
                else:
                    pv = list(col)
                m = (int.from_bytes(ahi.translate(_T_NOT255), "big")
                     | int.from_bytes(alo.translate(_T_NOT255), "big")
                     ).to_bytes(np_, "big")
                if lut is not None:
                    for i in _compress(range(np_), m):
                        a = av[i]
                        pv[i] = 0 if a < floor else (lut[col[i]] * a + 32767) // 65535
                else:
                    for i in _compress(range(np_), m):
                        a = av[i]
                        pv[i] = 0 if a < floor else (col[i] * a + 32767) // 65535
                return _pack_lohi(bytes(v & 0xFF for v in pv),
                                  bytes(v >> 8 for v in pv), lb)
            delin = DELIN16_16  # work16 -> srgb16 (full); identity handled below

        _, _, asums = swar_block_sums(abuf, w, h, n, lb)
        color_sums = [swar_block_sums(premult_buf(c), w, h, n, lb)[2]
                      for c in color_idx]
        raw16_identity = (bits == 16 and not use_g)
        amax = 255 if bits == 8 else 65535
        for i in range(ow * oh):
            asum = asums[i]
            oa = (asum + half) // cnt
            base = i * ch
            for k, c in enumerate(color_idx):
                if asum > 0:
                    work = color_sums[k][i] * amax / asum  # 0..65535 work value
                    if work > 65535.0:
                        work = 65535.0
                    iv = int(work + 0.5)
                    oc = iv if raw16_identity else delin[iv]
                else:
                    oc = 0
                if bits == 8:
                    out[base + c] = oc
                else:
                    out[(base + c) * 2] = oc & 0xFF
                    out[(base + c) * 2 + 1] = oc >> 8
            if bits == 8:
                out[base + 3] = oa
            else:
                out[(base + 3) * 2] = oa & 0xFF
                out[(base + 3) * 2 + 1] = oa >> 8
        return out

    # non-premult: straight per-channel mean (colour in work space if gamma full)
    if bits == 8:
        lb = lane_bytes_for(cnt * (65535 if use_g else 255))
        allc = color_idx + ([3] if alpha else [])
        for c in allc:
            plane = data[c::ch]
            if use_g and c != 3:
                buf = _pack_lohi(plane.translate(LO8), plane.translate(HI8), lb)
                _, _, sums = swar_block_sums(buf, w, h, n, lb)
                out[c::ch] = bytes([DELIN16_8[(s + half) // cnt] for s in sums])
            else:
                buf = _pack_lohi(plane, None, lb)
                _, _, sums = swar_block_sums(buf, w, h, n, lb)
                out[c::ch] = bytes([(s + half) // cnt for s in sums])
        return out
    else:  # 16-bit
        lb = lane_bytes_for(cnt * 65535)
        allc = color_idx + ([3] if alpha else [])
        for c in allc:
            lo_in = data[c * 2::ch * 2]
            hi_in = data[c * 2 + 1::ch * 2]
            if use_g and c != 3:
                lut = LUT16_LIN
                vals16 = [lut[lo_in[i] | (hi_in[i] << 8)] for i in range(len(lo_in))]
                buf = _pack_lohi(bytes(v & 0xFF for v in vals16),
                                 bytes(v >> 8 for v in vals16), lb)
                _, _, sums = swar_block_sums(buf, w, h, n, lb)
                res = [DELIN16_16[(s + half) // cnt] for s in sums]
            else:
                buf = _pack_lohi(lo_in, hi_in, lb)
                _, _, sums = swar_block_sums(buf, w, h, n, lb)
                res = [(s + half) // cnt for s in sums]
            out[c * 2::ch * 2] = bytes(v & 0xFF for v in res)
            out[c * 2 + 1::ch * 2] = bytes(v >> 8 for v in res)
        return out


# --------------------------------------------------------------------------
# public downscale
# --------------------------------------------------------------------------

def _downscale_raw(img, max_pixels, max_width=None, max_height=None, *,
              gamma, bleed, alpha_floor=1):
    """Integrating box downscale. Returns ((w, h, fmt, data), n_applied).

    gamma ("off"|"full") and bleed ("off"|"on") are REQUIRED keyword-only knobs;
    see the module docstring for their meaning. alpha_floor defaults to 1.
    """
    if gamma not in ("off", "full"):
        raise DecodeError("downscale: gamma must be 'off' or 'full'")
    if bleed not in ("off", "on"):
        raise DecodeError("downscale: bleed must be 'off' or 'on'")
    if not isinstance(alpha_floor, int) or alpha_floor < 0:
        raise DecodeError("downscale: alpha_floor must be a non-negative int")
    if not (isinstance(img, tuple) and len(img) == 4):
        raise DecodeError("downscale: img must be a 4-tuple (w,h,fmt,data)")
    w, h, fmt, data = img
    validate_buffer(w, h, fmt, data)

    n = choose_factor(w, h, max_pixels, max_width, max_height)
    if n == 1:
        return ((w, h, fmt, bytearray(data)), 1)

    out_w = w // n or 1
    out_h = h // n or 1
    if format_kind(fmt) == "float" or w // n < 1 or h // n < 1:
        out = _downscale_reference(w, h, fmt, data, n, gamma, bleed, alpha_floor)
    else:
        out = _swar_downscale(w, h, fmt, data, n, gamma, bleed, alpha_floor)
    return ((out_w, out_h, fmt, out), n)


# --------------------------------------------------------------------------
# gamma curve filter
# --------------------------------------------------------------------------

def _gamma_filter_raw(img, g):
    """Apply colour curve out = (s/max)**g * max per colour channel; alpha passes
    through. Returns (w, h, fmt, data). g must be > 0."""
    if not (isinstance(img, tuple) and len(img) == 4):
        raise DecodeError("gamma_filter: img must be a 4-tuple (w,h,fmt,data)")
    if not (isinstance(g, (int, float)) and g > 0):
        raise DecodeError("gamma_filter: g must be a positive number")
    w, h, fmt, data = img
    validate_buffer(w, h, fmt, data)
    ch = format_channels(fmt)
    bits = format_bits(fmt)
    kind = format_kind(fmt)
    alpha = has_alpha(fmt)
    color_idx = [0, 1, 2] if ch >= 3 else list(range(ch))
    g = float(g)

    if kind == "float":
        src = _array.array("f")
        src.frombytes(bytes(data))
        out = _array.array("f", src)
        npix = len(src) // ch
        for c in color_idx:
            for i in range(npix):
                x = src[i * ch + c]
                if x <= 0.0:
                    out[i * ch + c] = 0.0
                else:
                    out[i * ch + c] = x ** g
        return (w, h, fmt, bytearray(out.tobytes()))

    if bits == 8:
        lut = bytes(max(0, min(255, round((i / 255.0) ** g * 255))) for i in range(256))
        out = bytearray(data)
        for c in color_idx:
            out[c::ch] = data[c::ch].translate(lut)
        return (w, h, fmt, out)

    # 16-bit
    lut = [max(0, min(65535, round((i / 65535.0) ** g * 65535))) for i in range(65536)]
    out = bytearray(data)
    for c in color_idx:
        lo_in = data[c * 2::ch * 2]
        hi_in = data[c * 2 + 1::ch * 2]
        vals = [lut[lo_in[i] | (hi_in[i] << 8)] for i in range(len(lo_in))]
        out[c * 2::ch * 2] = bytes(v & 0xFF for v in vals)
        out[c * 2 + 1::ch * 2] = bytes(v >> 8 for v in vals)
    return (w, h, fmt, out)


# ==========================================================================
# Effects (filter layer). Each *_raw takes/returns the (w,h,fmt,data) 4-tuple;
# public Frame|Animation wrappers live in __init__ and map these per frame.
# Colour channels are BGR(A): indices 0,1,2 colour, 3 alpha. Alpha is left
# untouched unless an op is explicitly about it.
# ==========================================================================

def _color_idx(fmt):
    ch = format_channels(fmt)
    return [0, 1, 2] if ch >= 3 else list(range(ch))


def _build_lut8(curve):
    return bytes(max(0, min(255, round(curve(i / 255.0) * 255))) for i in range(256))


def _apply_color_curve(img, curve, org=None):
    """Apply a colour curve. `curve` is EITHER a single callable [0,1]->[0,1]
    (applied to every colour channel; alpha passes through -- what every tone filter
    uses) OR a mapping {channel_index: callable} for per-channel curves (untouched
    channels pass through). 8-bit: smart path -- if all colour channels share one
    LUT, translate the WHOLE buffer once and handle non-colour channels separately
    (no stride scatter/gather); otherwise fall back to per-channel strides. 16-bit ->
    65536 LUT (LE), per channel; float -> curve evaluated directly, per channel."""
    need_organism(org, "_apply_color_curve")   # internal layer, organism must be threaded
    w, h, fmt, data = img
    validate_buffer(w, h, fmt, data)
    charge_layer(org, w, h, fmt)                   # layer self-charges
    ch = format_channels(fmt)
    bits = format_bits(fmt)
    kind = format_kind(fmt)
    cidx = _color_idx(fmt)

    # Normalise to a {channel: callable} map. A bare callable => all colour channels.
    if callable(curve):
        curves = {c: curve for c in cidx}
    else:
        curves = {int(k): v for k, v in dict(curve).items() if v is not None}

    if kind == "float":
        src = _array.array("f"); src.frombytes(bytes(data))
        out = _array.array("f", src)
        npix = len(src) // ch
        for c, fn in curves.items():
            for i in range(npix):
                y = fn(src[i * ch + c])
                out[i * ch + c] = 0.0 if y < 0.0 else (1.0 if y > 1.0 else y)
        return (w, h, fmt, bytearray(out.tobytes()))

    if bits == 8:
        luts = {c: _build_lut8(fn) for c, fn in curves.items()}
        # Fast path: EVERY colour channel is touched AND they all share one LUT.
        # Then translate the whole buffer with that LUT in a single C pass, and fix
        # the non-colour channels (alpha) by a stride each -- either their own curve
        # or, if untouched, restore the original bytes.
        colour_all_same = (all(c in luts for c in cidx) and cidx
                           and all(luts[c] == luts[cidx[0]] for c in cidx))
        if colour_all_same:
            out = bytearray(data.translate(luts[cidx[0]]))
            for a in range(ch):
                if a in cidx:
                    continue
                if a in luts:
                    out[a::ch] = data[a::ch].translate(luts[a])   # non-colour own curve
                else:
                    out[a::ch] = data[a::ch]                       # untouched -> restore
            return (w, h, fmt, out)
        # Slow path: per-channel strides (different curves per colour channel).
        out = bytearray(data)
        for c, lut in luts.items():
            out[c::ch] = data[c::ch].translate(lut)
        return (w, h, fmt, out)

    # 16-bit little-endian, per channel
    out = bytearray(data)
    for c, fn in curves.items():
        lut = [max(0, min(65535, round(fn(i / 65535.0) * 65535))) for i in range(65536)]
        lo = data[c * 2::ch * 2]
        hi = data[c * 2 + 1::ch * 2]
        vals = [lut[lo[i] | (hi[i] << 8)] for i in range(len(lo))]
        out[c * 2::ch * 2] = bytes(v & 0xFF for v in vals)
        out[c * 2 + 1::ch * 2] = bytes(v >> 8 for v in vals)
    return (w, h, fmt, out)


def _curve_from_points(points):
    pts = sorted((max(0.0, min(1.0, float(x))), max(0.0, min(1.0, float(y))))
                 for x, y in points)
    if not pts:
        return lambda x: x
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]

    def c(x):
        if x <= xs[0]:
            return ys[0]
        if x >= xs[-1]:
            return ys[-1]
        for i in range(1, len(xs)):
            if x <= xs[i]:
                x0, x1 = xs[i - 1], xs[i]
                if x1 == x0:
                    return ys[i]
                t = (x - x0) / (x1 - x0)
                return ys[i - 1] + (ys[i] - ys[i - 1]) * t
        return ys[-1]
    return c


def _brightness_curve(amount):
    a = float(amount)
    return lambda x: x + a


def _contrast_curve(amount):
    import math
    k = float(amount) * 8.0
    if abs(k) < 1e-9:
        return lambda x: x
    lo = 1.0 / (1.0 + math.exp(k * 0.5))      # s(0)
    hi = 1.0 / (1.0 + math.exp(-k * 0.5))     # s(1)
    span = hi - lo

    def c(x):
        s = 1.0 / (1.0 + math.exp(-k * (x - 0.5)))
        return (s - lo) / span
    return c


def _levels_curve(in_black, in_white, out_black, out_white, gamma):
    ib, iw = float(in_black), float(in_white)
    ob, ow = float(out_black), float(out_white)
    g = float(gamma)
    rng = iw - ib

    def c(x):
        if rng <= 0:
            t = 0.0
        else:
            t = (x - ib) / rng
            t = 0.0 if t < 0 else (1.0 if t > 1 else t)
        if g != 1.0 and t > 0:
            t = t ** (1.0 / g)
        return ob + t * (ow - ob)
    return c


# ---- rotate / flip (index remap, lossless, all formats) ------------------

def _rot_flip_raw(img, mode, org=None, parallel=None):
    need_organism(org, "_rot_flip_raw")   # internal layer, organism must be threaded
    w, h, fmt, data = img
    validate_buffer(w, h, fmt, data)
    charge_layer(org, w, h, fmt)                   # layer self-charges
    bpp = format_channels(fmt) * (format_bits(fmt) // 8)
    rowb = w * bpp

    if mode == "flipv":
        out = bytearray(len(data))
        for y in range(h):
            out[(h - 1 - y) * rowb:(h - 1 - y) * rowb + rowb] = \
                data[y * rowb:y * rowb + rowb]
        return (w, h, fmt, out)

    if mode == "fliph":
        out = bytearray(len(data))
        for y in range(h):
            base = y * rowb
            for x in range(w):
                d = base + (w - 1 - x) * bpp
                s = base + x * bpp
                out[d:d + bpp] = data[s:s + bpp]
        return (w, h, fmt, out)

    if mode == "180":
        out = bytearray(len(data))
        npx = w * h
        for i in range(npx):
            d = (npx - 1 - i) * bpp
            out[d:d + bpp] = data[i * bpp:i * bpp + bpp]
        return (w, h, fmt, out)

    # 90 (CW) / 270 (CCW): swap dims
    nw, nh = h, w
    out = bytearray(len(data))
    if mode == "90":
        for j in range(nh):            # new height (= w)
            for i in range(nw):        # new width  (= h)
                so = ((h - 1 - i) * w + j) * bpp
                do = (j * nw + i) * bpp
                out[do:do + bpp] = data[so:so + bpp]
    else:  # 270 (CW) == 90 CCW
        for j in range(nh):
            for i in range(nw):
                so = (i * w + (w - 1 - j)) * bpp
                do = (j * nw + i) * bpp
                out[do:do + bpp] = data[so:so + bpp]
    return (nw, nh, fmt, out)


# ---- channel ops ---------------------------------------------------------

def _fill_channels_raw(img, values, org=None):
    """values: list length == channels; each entry None (skip) or a number."""
    need_organism(org, "_fill_channels_raw")   # internal layer, organism must be threaded
    w, h, fmt, data = img
    validate_buffer(w, h, fmt, data)
    charge_layer(org, w, h, fmt)                   # layer self-charges
    ch = format_channels(fmt)
    bits = format_bits(fmt)
    kind = format_kind(fmt)
    npix = w * h
    out = bytearray(data)
    if kind == "float":
        arr = _array.array("f"); arr.frombytes(bytes(out))
        for c, v in enumerate(values):
            if v is None:
                continue
            fv = float(v)
            for i in range(npix):
                arr[i * ch + c] = fv
        return (w, h, fmt, bytearray(arr.tobytes()))
    if bits == 8:
        for c, v in enumerate(values):
            if v is None:
                continue
            out[c::ch] = bytes([int(v) & 0xFF]) * npix
        return (w, h, fmt, out)
    for c, v in enumerate(values):
        if v is None:
            continue
        iv = int(v) & 0xFFFF
        out[c * 2::ch * 2] = bytes([iv & 0xFF]) * npix
        out[c * 2 + 1::ch * 2] = bytes([iv >> 8]) * npix
    return (w, h, fmt, out)


def _scrub_transparent_raw(img, org=None, parallel=None):
    need_organism(org, "_scrub_transparent_raw")   # internal layer, organism must be threaded
    w, h, fmt, data = img
    validate_buffer(w, h, fmt, data)
    charge_layer(org, w, h, fmt)                   # layer self-charges
    if not has_alpha(fmt):
        return (w, h, fmt, bytearray(data))
    ch = format_channels(fmt)
    bits = format_bits(fmt)
    kind = format_kind(fmt)
    npix = w * h
    out = bytearray(data)
    if kind == "float":
        arr = _array.array("f"); arr.frombytes(bytes(out))
        for i in range(npix):
            o = i * ch
            if arr[o + 3] == 0.0:
                arr[o] = arr[o + 1] = arr[o + 2] = 0.0
        return (w, h, fmt, bytearray(arr.tobytes()))
    if bits == 8:
        a = out[3::ch]
        for i in range(npix):
            if a[i] == 0:
                o = i * ch
                out[o] = out[o + 1] = out[o + 2] = 0
        return (w, h, fmt, out)
    for i in range(npix):
        o = i * ch * 2
        if (out[o + 6] | (out[o + 7] << 8)) == 0:
            for cc in range(3):
                out[o + cc * 2] = 0
                out[o + cc * 2 + 1] = 0
    return (w, h, fmt, out)


def _channel_stats_raw(img):
    w, h, fmt, data = img
    validate_buffer(w, h, fmt, data)
    ch = format_channels(fmt)
    bits = format_bits(fmt)
    kind = format_kind(fmt)
    npix = w * h
    res = []
    if npix == 0:
        return [(0, 0)] * ch
    if bits == 8 and kind != "float":
        for c in range(ch):
            sl = data[c::ch]
            res.append((min(sl), max(sl)))
        return res
    # 16-bit / float: one host-endian array view, then a C-level min/max per
    # channel stride (a list of Python ints per channel would cost ~80 bytes a
    # sample and a Python loop)
    arr = _array_view(data, kind, bits)
    for c in range(ch):
        sl = arr[c::ch]
        res.append((min(sl), max(sl)))
    return res


def _count_hidden_raw(img):
    w, h, fmt, data = img
    validate_buffer(w, h, fmt, data)
    if not has_alpha(fmt):
        return 0
    ch = format_channels(fmt)
    bits = format_bits(fmt)
    kind = format_kind(fmt)
    npix = w * h
    cnt = 0
    if kind == "float":
        arr = _array.array("f"); arr.frombytes(bytes(data))
        for i in range(npix):
            o = i * ch
            if arr[o + 3] == 0.0 and (arr[o] or arr[o + 1] or arr[o + 2]):
                cnt += 1
    elif bits == 8:
        a = data[3::ch]; b = data[0::ch]; g = data[1::ch]; r = data[2::ch]
        for i in range(npix):
            if a[i] == 0 and (b[i] or g[i] or r[i]):
                cnt += 1
    else:
        for i in range(npix):
            o = i * ch * 2
            if (data[o + 6] | (data[o + 7] << 8)) == 0:
                if any(data[o + cc * 2] or data[o + cc * 2 + 1] for cc in range(3)):
                    cnt += 1
    return cnt


# ---- thresholding --------------------------------------------------------

def _pixel_luma_norm(img):
    """Per-pixel Rec.601 luma normalised to [0,1] (BGR order)."""
    w, h, fmt, data = img
    ch = format_channels(fmt)
    bits = format_bits(fmt)
    kind = format_kind(fmt)
    npix = w * h
    lum = [0.0] * npix
    if kind == "float":
        arr = _array.array("f"); arr.frombytes(bytes(data))
        for i in range(npix):
            o = i * ch
            if ch >= 3:
                b, g, r = arr[o], arr[o + 1], arr[o + 2]
            else:
                b = g = r = arr[o]
            lum[i] = 0.114 * b + 0.587 * g + 0.299 * r
    elif bits == 8:
        for i in range(npix):
            o = i * ch
            if ch >= 3:
                b, g, r = data[o], data[o + 1], data[o + 2]
            else:
                b = g = r = data[o]
            lum[i] = (0.114 * b + 0.587 * g + 0.299 * r) / 255.0
    else:
        for i in range(npix):
            o = i * ch * 2
            if ch >= 3:
                b = data[o] | (data[o + 1] << 8)
                g = data[o + 2] | (data[o + 3] << 8)
                r = data[o + 4] | (data[o + 5] << 8)
            else:
                b = g = r = data[o] | (data[o + 1] << 8)
            lum[i] = (0.114 * b + 0.587 * g + 0.299 * r) / 65535.0
    return lum, npix


def _otsu(lum, npix):
    hist = [0] * 256
    for v in lum:
        bi = int(v * 255.0 + 0.5)
        hist[0 if bi < 0 else (255 if bi > 255 else bi)] += 1
    total = npix
    sum_all = sum(i * hist[i] for i in range(256))
    sumB = 0.0; wB = 0; maxvar = -1.0; thr = 128
    for i in range(256):
        wB += hist[i]
        if wB == 0:
            continue
        wF = total - wB
        if wF == 0:
            break
        sumB += i * hist[i]
        mB = sumB / wB
        mF = (sum_all - sumB) / wF
        var = wB * wF * (mB - mF) ** 2
        if var > maxvar:
            maxvar = var; thr = i
    return thr / 255.0


def _write_binary(img, mask):
    w, h, fmt, data = img
    ch = format_channels(fmt)
    bits = format_bits(fmt)
    kind = format_kind(fmt)
    cn = min(3, ch)
    npix = w * h
    out = bytearray(data)
    if kind == "float":
        arr = _array.array("f"); arr.frombytes(bytes(out))
        for i in range(npix):
            v = 1.0 if mask[i] else 0.0
            o = i * ch
            for c in range(cn):
                arr[o + c] = v
        return (w, h, fmt, bytearray(arr.tobytes()))
    if bits == 8:
        for i in range(npix):
            v = 255 if mask[i] else 0
            o = i * ch
            for c in range(cn):
                out[o + c] = v
        return (w, h, fmt, out)
    for i in range(npix):
        v = 65535 if mask[i] else 0
        o = i * ch * 2
        for c in range(cn):
            out[o + c * 2] = v & 0xFF
            out[o + c * 2 + 1] = v >> 8
    return (w, h, fmt, out)


def _threshold_raw(img, level, org=None, parallel=None):
    need_organism(org, "_threshold_raw")   # internal layer, organism must be threaded
    w, h, fmt, data = img
    validate_buffer(w, h, fmt, data)
    charge_layer(org, w, h, fmt, px_divisor=1024)  # reads whole input
    lum, npix = _pixel_luma_norm(img)
    thr = _otsu(lum, npix) if level is None else float(level)
    return _write_binary(img, [lum[i] >= thr for i in range(npix)])


def _threshold_adaptive_core(img, radius, c, org=None):
    """Pure serial adaptive threshold (no vegetative charge -- the wrapper and the
    workers charge). Integral image + a local window per pixel."""
    need_organism(org, "_threshold_adaptive_core")   # internal layer, organism must be threaded
    w, h, fmt, data = img
    lum, npix = _pixel_luma_norm(img)
    iw = w + 1
    integ = [0.0] * (iw * (h + 1))
    for y in range(h):
        rowsum = 0.0
        base = (y + 1) * iw
        prow = y * iw
        for x in range(w):
            rowsum += lum[y * w + x]
            integ[base + x + 1] = integ[prow + x + 1] + rowsum
    r = max(0, int(radius))
    cc = float(c)
    mask = [False] * npix
    for y in range(h):
        y0 = 0 if y - r < 0 else y - r
        y1 = h - 1 if y + r > h - 1 else y + r
        for x in range(w):
            x0 = 0 if x - r < 0 else x - r
            x1 = w - 1 if x + r > w - 1 else x + r
            area = (x1 - x0 + 1) * (y1 - y0 + 1)
            s = (integ[(y1 + 1) * iw + (x1 + 1)] - integ[y0 * iw + (x1 + 1)]
                 - integ[(y1 + 1) * iw + x0] + integ[y0 * iw + x0])
            mask[y * w + x] = lum[y * w + x] >= (s / area - cc)
    return _write_binary(img, mask)


def _threshold_adaptive_raw(img, radius, c, org=None, parallel=None):
    need_organism(org, "_threshold_adaptive_raw")   # internal layer, organism must be threaded
    w, h, fmt, data = img
    validate_buffer(w, h, fmt, data)
    charge_layer(org, w, h, fmt, px_divisor=256)   # integral image, heavier
    # Heavy per-pixel compute -> parallelizes like a convolution (halo = radius).
    from ._parallel import parallel_threshold_adaptive as ptr   # lazy: _parallel imports _resize
    # the integral image is a table of Python ints (~72 bytes/px measured),
    # far above the output buffer -- coarse, rounded toward danger, released on exit
    with org.scope():
        org.charge(80 * w * h)
        out = ptr((w, h, fmt, data), radius, c, org, parallel)
    return (w, h, fmt, out)


# ---- channel split / merge (raw byte copies; caller charges the organism) -----
def _extract_channel_bytes(fmt, data, c, w, h):
    """Copy colour channel c (buffer order B,G,R[,A]) out to a dense single-channel
    buffer of the same bit depth. Raw sample copy -- NOT luminance. Uses strided
    slices so it stays O(w*h) at C speed, not a Python per-pixel loop."""
    sb = format_bits(fmt) // 8            # sample bytes: 1 / 2 / 4
    ch = format_channels(fmt)
    out = bytearray(w * h * sb)
    for b in range(sb):                         # interleave the sample's bytes
        out[b::sb] = data[c * sb + b::ch * sb]
    return out


def _insert_channel_bytes(fmt, data, c, gray, w, h):
    """Return a copy of the colour buffer with channel c overwritten by the dense
    single-channel `gray` buffer (same bit depth). Strided slices, O(w*h)."""
    sb = format_bits(fmt) // 8
    ch = format_channels(fmt)
    if len(gray) != w * h * sb:
        raise ValueError("insert_channel: gray buffer is %d bytes, expected %d"
                         % (len(gray), w * h * sb))
    out = bytearray(data)
    for b in range(sb):
        out[(c * sb + b)::(ch * sb)] = gray[b::sb]
    return out
