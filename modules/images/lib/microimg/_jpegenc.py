# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Baseline JPEG encoder (sequential DCT, Huffman). Companion to the decoder in
_jpeg.py; reuses _ZIGZAG and marker constants from there.

Scope: baseline sequential, 8-bit, grayscale + YCbCr 4:2:0, quality 1-100.
NOT progressive, NOT arithmetic, NOT 12-bit. Standard Annex K Huffman tables
(with a hook so per-image optimized tables can be plugged in later).

Pipeline:
  pixels -> (RGB->YCbCr, 4:2:0 subsample) -> level shift -> forward DCT ->
  quantize (quality) -> zigzag -> Huffman (DC DPCM + AC RLE) -> JFIF container.

Implemented: grayscale and YCbCr 4:2:0 colour, a fast separable forward DCT
derived from the definition (even/odd split), a 24-bit YCbCr LUT for colour conversion,
strip-parallel block coding, and the optional native core for the 8-bit path.
16-bit and float inputs are brought to 8 bits first (JPEG is an 8-bit format).
"""
import math as _math
import array as _array

from . import _core
from ._core import (
    Homeostasis, Limits, DEFAULT,
    MalformedError, UnsupportedError, LimitExceededError,
    format_channels, format_bits, format_kind, _convert_raw, le_view,
)
from . import _native
from . import host as _host
from ._jpeg import _ZIGZAG

# --- markers (a few not defined in _jpeg) ----------------------------------
_SOI = 0xD8
_EOI = 0xD9
_SOF0 = 0xC0
_DHT = 0xC4
_DQT = 0xDB
_SOS = 0xDA
_APP0 = 0xE0
_DRI = 0xDD
_RST0 = 0xD0        # RST0..RST7 = 0xD0..0xD7, cycled between restart intervals


# --- standard quantization tables (Annex K.1 / K.2, base for quality 50) ----
_STD_LUMA_Q = (
    16, 11, 10, 16, 24, 40, 51, 61,
    12, 12, 14, 19, 26, 58, 60, 55,
    14, 13, 16, 24, 40, 57, 69, 56,
    14, 17, 22, 29, 51, 87, 80, 62,
    18, 22, 37, 56, 68, 109, 103, 77,
    24, 35, 55, 64, 81, 104, 113, 92,
    49, 64, 78, 87, 103, 121, 120, 101,
    72, 92, 95, 98, 112, 100, 103, 99,
)
_STD_CHROMA_Q = (
    17, 18, 24, 47, 99, 99, 99, 99,
    18, 21, 26, 66, 99, 99, 99, 99,
    24, 26, 56, 99, 99, 99, 99, 99,
    47, 66, 99, 99, 99, 99, 99, 99,
    99, 99, 99, 99, 99, 99, 99, 99,
    99, 99, 99, 99, 99, 99, 99, 99,
    99, 99, 99, 99, 99, 99, 99, 99,
    99, 99, 99, 99, 99, 99, 99, 99,
)


# --- standard Huffman tables (Annex K.3): (bits-per-length[1..16], values) --
# DC luminance
_STD_DC_LUMA_BITS = (0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0)
_STD_DC_LUMA_VALS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11)
# DC chrominance
_STD_DC_CHROMA_BITS = (0, 3, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0)
_STD_DC_CHROMA_VALS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11)
# AC luminance
_STD_AC_LUMA_BITS = (0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7d)
_STD_AC_LUMA_VALS = (
    0x01, 0x02, 0x03, 0x00, 0x04, 0x11, 0x05, 0x12, 0x21, 0x31, 0x41, 0x06,
    0x13, 0x51, 0x61, 0x07, 0x22, 0x71, 0x14, 0x32, 0x81, 0x91, 0xa1, 0x08,
    0x23, 0x42, 0xb1, 0xc1, 0x15, 0x52, 0xd1, 0xf0, 0x24, 0x33, 0x62, 0x72,
    0x82, 0x09, 0x0a, 0x16, 0x17, 0x18, 0x19, 0x1a, 0x25, 0x26, 0x27, 0x28,
    0x29, 0x2a, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39, 0x3a, 0x43, 0x44, 0x45,
    0x46, 0x47, 0x48, 0x49, 0x4a, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59,
    0x5a, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68, 0x69, 0x6a, 0x73, 0x74, 0x75,
    0x76, 0x77, 0x78, 0x79, 0x7a, 0x83, 0x84, 0x85, 0x86, 0x87, 0x88, 0x89,
    0x8a, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97, 0x98, 0x99, 0x9a, 0xa2, 0xa3,
    0xa4, 0xa5, 0xa6, 0xa7, 0xa8, 0xa9, 0xaa, 0xb2, 0xb3, 0xb4, 0xb5, 0xb6,
    0xb7, 0xb8, 0xb9, 0xba, 0xc2, 0xc3, 0xc4, 0xc5, 0xc6, 0xc7, 0xc8, 0xc9,
    0xca, 0xd2, 0xd3, 0xd4, 0xd5, 0xd6, 0xd7, 0xd8, 0xd9, 0xda, 0xe1, 0xe2,
    0xe3, 0xe4, 0xe5, 0xe6, 0xe7, 0xe8, 0xe9, 0xea, 0xf1, 0xf2, 0xf3, 0xf4,
    0xf5, 0xf6, 0xf7, 0xf8, 0xf9, 0xfa,
)
# AC chrominance
_STD_AC_CHROMA_BITS = (0, 2, 1, 2, 4, 4, 3, 4, 7, 5, 4, 4, 0, 1, 2, 0x77)
_STD_AC_CHROMA_VALS = (
    0x00, 0x01, 0x02, 0x03, 0x11, 0x04, 0x05, 0x21, 0x31, 0x06, 0x12, 0x41,
    0x51, 0x07, 0x61, 0x71, 0x13, 0x22, 0x32, 0x81, 0x08, 0x14, 0x42, 0x91,
    0xa1, 0xb1, 0xc1, 0x09, 0x23, 0x33, 0x52, 0xf0, 0x15, 0x62, 0x72, 0xd1,
    0x0a, 0x16, 0x24, 0x34, 0xe1, 0x25, 0xf1, 0x17, 0x18, 0x19, 0x1a, 0x26,
    0x27, 0x28, 0x29, 0x2a, 0x35, 0x36, 0x37, 0x38, 0x39, 0x3a, 0x43, 0x44,
    0x45, 0x46, 0x47, 0x48, 0x49, 0x4a, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58,
    0x59, 0x5a, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68, 0x69, 0x6a, 0x73, 0x74,
    0x75, 0x76, 0x77, 0x78, 0x79, 0x7a, 0x82, 0x83, 0x84, 0x85, 0x86, 0x87,
    0x88, 0x89, 0x8a, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97, 0x98, 0x99, 0x9a,
    0xa2, 0xa3, 0xa4, 0xa5, 0xa6, 0xa7, 0xa8, 0xa9, 0xaa, 0xb2, 0xb3, 0xb4,
    0xb5, 0xb6, 0xb7, 0xb8, 0xb9, 0xba, 0xc2, 0xc3, 0xc4, 0xc5, 0xc6, 0xc7,
    0xc8, 0xc9, 0xca, 0xd2, 0xd3, 0xd4, 0xd5, 0xd6, 0xd7, 0xd8, 0xd9, 0xda,
    0xe2, 0xe3, 0xe4, 0xe5, 0xe6, 0xe7, 0xe8, 0xe9, 0xea, 0xf2, 0xf3, 0xf4,
    0xf5, 0xf6, 0xf7, 0xf8, 0xf9, 0xfa,
)


def _build_huffman_codes(bits, values):
    """Canonical Huffman code assignment from JPEG BITS/HUFFVAL (Annex C.2).
    Returns {symbol: (code, length)}."""
    huffsize = []
    for length_idx in range(16):
        huffsize.extend([length_idx + 1] * bits[length_idx])
    codes = {}
    code = 0
    si = huffsize[0] if huffsize else 0
    k = 0
    while k < len(huffsize):
        while k < len(huffsize) and huffsize[k] == si:
            codes[values[k]] = (code, si)
            code += 1
            k += 1
        code <<= 1
        si += 1
    return codes


# Assembled standard code tables (lazy).
_STD_TABLES = None


def _std_tables():
    global _STD_TABLES
    if _STD_TABLES is None:
        _STD_TABLES = {
            "dc_luma": _build_huffman_codes(_STD_DC_LUMA_BITS, _STD_DC_LUMA_VALS),
            "ac_luma": _build_huffman_codes(_STD_AC_LUMA_BITS, _STD_AC_LUMA_VALS),
            "dc_chroma": _build_huffman_codes(_STD_DC_CHROMA_BITS, _STD_DC_CHROMA_VALS),
            "ac_chroma": _build_huffman_codes(_STD_AC_CHROMA_BITS, _STD_AC_CHROMA_VALS),
        }
    return _STD_TABLES


# --- quality -> scaled quantization table ----------------------------------------
# The standard gives example tables (ISO/IEC 10918-1, K.1) but no quality scale.
# Scale used here: s = 5000 / q below 50, s = 200 - 2 q from 50, step = (base * s
# + 50) // 100 clamped to 1..255 -- the common convention, so that a quality
# number means roughly what it means in other encoders.
def _scale_quant(base, quality):
    q = int(quality)
    if q < 1:
        q = 1
    if q > 100:
        q = 100
    s = 5000 // q if q < 50 else 200 - 2 * q
    out = []
    for v in base:
        t = (v * s + 50) // 100
        if t < 1:
            t = 1
        if t > 255:
            t = 255
        out.append(t)
    return out


# --- magnitude category (number of bits) + amplitude bits -------------------


# --- forward DCT --------------------------------------------------------------
# From the definition (ISO/IEC 10918-1, A.3.3):
#     F(u,v) = 1/4 C(u) C(v) sum_x sum_y f(x,y) cos((2x+1)u pi/16) cos((2y+1)v pi/16)
# with C(0) = 1/sqrt(2), else 1. The transform here computes the bare double sum
# S(u,v) (no C, no 1/4); those factors go into the quantisation step instead
# (_dct_prescale), so the hot loop has no extra multiplications.
#
# One 8-point pass, split by symmetry. With a(n) = f(n) + f(7-n) and
# b(n) = f(n) - f(7-n), n = 0..3:
#   even outputs  S(2k)   = sum_n a(n) cos((2n+1) k pi / 8)      (a 4-point DCT)
#   odd outputs   S(2k+1) = sum_n b(n) cos((2n+1)(2k+1) pi / 16)
# The 4-point DCT splits again: c0 = a0+a3, c1 = a1+a2, d0 = a0-a3, d1 = a1-a2:
#   S(0) = c0 + c1               S(4) = cos(pi/4) (c0 - c1)
#   S(2) = d0 cos(pi/8) + d1 cos(3pi/8)
#   S(6) = d0 cos(3pi/8) - d1 cos(pi/8)
# The odd part is the 4x4 cosine matrix applied to b. 21 multiplications per pass.
_K = [_math.cos(k * _math.pi / 16.0) for k in range(8)]      # cos(k pi / 16)
_E4 = _K[4]                     # cos(pi/4)
_E2, _E6 = _K[2], _K[6]         # cos(pi/8), cos(3pi/8)
# odd part: row u (1,3,5,7) x column n (0..3) = cos((2n+1) u pi / 16)
_OD = tuple(tuple(_math.cos((2 * n + 1) * u * _math.pi / 16.0) for n in range(4))
            for u in (1, 3, 5, 7))


def _fdct_pass(d, o, st):
    """One 8-point pass over d[o], d[o+st], ..., d[o+7st], in place (bare sums)."""
    f0 = d[o]; f1 = d[o + st]; f2 = d[o + 2 * st]; f3 = d[o + 3 * st]
    f4 = d[o + 4 * st]; f5 = d[o + 5 * st]; f6 = d[o + 6 * st]; f7 = d[o + 7 * st]
    a0 = f0 + f7; a1 = f1 + f6; a2 = f2 + f5; a3 = f3 + f4
    b0 = f0 - f7; b1 = f1 - f6; b2 = f2 - f5; b3 = f3 - f4
    c0 = a0 + a3; c1 = a1 + a2; d0 = a0 - a3; d1 = a1 - a2
    d[o] = c0 + c1
    d[o + 4 * st] = _E4 * (c0 - c1)
    d[o + 2 * st] = d0 * _E2 + d1 * _E6
    d[o + 6 * st] = d0 * _E6 - d1 * _E2
    r1, r3, r5, r7 = _OD
    d[o + st] = r1[0] * b0 + r1[1] * b1 + r1[2] * b2 + r1[3] * b3
    d[o + 3 * st] = r3[0] * b0 + r3[1] * b1 + r3[2] * b2 + r3[3] * b3
    d[o + 5 * st] = r5[0] * b0 + r5[1] * b1 + r5[2] * b2 + r5[3] * b3
    d[o + 7 * st] = r7[0] * b0 + r7[1] * b1 + r7[2] * b2 + r7[3] * b3


def _fdct(d):
    """block d: 64 level-shifted samples (natural order), transformed in place into
    the bare sums S(u,v) and returned: 8 row passes, then 8 column passes."""
    for r in range(0, 64, 8):
        _fdct_pass(d, r, 1)
    for c in range(8):
        _fdct_pass(d, c, 8)
    return d


def _dct_prescale(qtable):
    """Quantisation multipliers for the bare sums: F(u,v)/Q(u,v) =
    S(u,v) * C(u) C(v) / (4 Q(u,v)). Returned as reciprocals of the effective
    step so _quantize_zigzag multiplies. Natural order."""
    cf = [_math.sqrt(0.5)] + [1.0] * 7          # 1/sqrt(2), correctly rounded
    recip = [0.0] * 64
    for i in range(64):
        recip[i] = cf[i >> 3] * cf[i & 7] / (4.0 * qtable[i])
    return recip


def _quantize_zigzag(coefs, qrecip, out, p):
    """Multiply by qrecip (=1/step), round, write 64 int16 into out[p:p+64] in
    zigzag order. out is array('h'). Local ZIGZAG ref = LOAD_FAST in the loop."""
    zz = _ZIGZAG
    for k in range(64):
        nat = zz[k]
        c = coefs[nat] * qrecip[nat]
        v = int(c + 0.5) if c >= 0 else -int(0.5 - c)
        out[p + k] = -32768 if v < -32768 else (32767 if v > 32767 else v)



# --- JFIF container assembly -----------------------------------------------
def _seg(marker, payload):
    """A marker segment: 0xFF marker, 2-byte length (incl. length field), payload."""
    n = len(payload) + 2
    return bytes((0xFF, marker, (n >> 8) & 0xFF, n & 0xFF)) + payload


def _app0():
    return _seg(_APP0, b"JFIF\x00" + bytes((1, 1, 0, 0, 1, 0, 1, 0, 0)))


def _dqt(tables):
    """tables: list of (id, qtable[64]) in natural order. 8-bit precision."""
    payload = bytearray()
    for tid, qt in tables:
        payload.append(tid & 0x0F)                 # Pq=0 (8-bit), Tq=id
        for k in range(64):
            payload.append(qt[_ZIGZAG[k]])         # stored in zigzag order
    return _seg(_DQT, bytes(payload))


def _sof0(width, height, comps):
    """comps: list of (id, h_samp, v_samp, quant_table_id)."""
    payload = bytearray()
    payload.append(8)                              # sample precision
    payload += bytes(((height >> 8) & 0xFF, height & 0xFF))
    payload += bytes(((width >> 8) & 0xFF, width & 0xFF))
    payload.append(len(comps))
    for cid, hs, vs, tq in comps:
        payload.append(cid)
        payload.append(((hs & 0x0F) << 4) | (vs & 0x0F))
        payload.append(tq)
    return _seg(_SOF0, bytes(payload))


def _dht(spec):
    """spec: list of (class_id, bits[16], values). class_id: (Tc<<4)|Th."""
    payload = bytearray()
    for cls, bits, vals in spec:
        payload.append(cls)
        payload += bytes(bits)
        payload += bytes(vals)
    return _seg(_DHT, bytes(payload))


def _sos(comps):
    """comps: list of (id, dc_table_id, ac_table_id)."""
    payload = bytearray()
    payload.append(len(comps))
    for cid, td, ta in comps:
        payload.append(cid)
        payload.append(((td & 0x0F) << 4) | (ta & 0x0F))
    payload += bytes((0, 63, 0))                    # Ss, Se, Ah/Al (baseline)
    return _seg(_SOS, bytes(payload))


def _dri(interval):
    """Define Restart Interval: number of MCU between RSTn markers (0 = none)."""
    return _seg(_DRI, bytes(((interval >> 8) & 0xFF, interval & 0xFF)))


# --- grayscale baseline encode (step 2) -------------------------------------
def _luma_samples(img):
    """Per-pixel luma in [0,255] as a flat list, row-major (BGR order in)."""
    w, h, fmt, data = img
    ch = format_channels(fmt)
    n = w * h
    lum = [0] * n
    if ch >= 3:
        for i in range(n):
            o = i * ch
            b = data[o]; g = data[o + 1]; r = data[o + 2]
            lum[i] = (19595 * r + 38470 * g + 7471 * b + 32768) >> 16   # Rec.601
    else:
        for i in range(n):
            lum[i] = data[i * ch]
    return lum


def _encode_gray(img, quality, org):
    w, h, fmt, data = img
    org.stress(1)                                  # layer self-arms too
    with org.scope():                              # release plane on exit
        org.charge(w * h * 8)                      # cortisol: luma plane (rough)
        lum = _luma_samples(img)
        qt = _scale_quant(_STD_LUMA_Q, quality)
        qdiv = _dct_prescale(qt)                    # DCT factors folded into the step
        tabs = _std_tables()
        dc_tab = tabs["dc_luma"]; ac_tab = tabs["ac_luma"]

        mcux = (w + 7) // 8
        mcuy = (h + 7) // 8
        block = [0.0] * 64
        buf = _array.array('h', bytes(2 * 64 * mcux * mcuy))
        p = 0
        for by in range(mcuy):
            for bx in range(mcux):
                _gather_block(lum, w, h, bx * 8, by * 8, block)
                _quantize_zigzag(_fdct(block), qdiv, buf, p); p += 64
        entropy = _huffman_scan_gray(buf, dc_tab, ac_tab, org)

        out = bytearray()
        out += bytes((0xFF, _SOI))
        out += _app0()
        out += _dqt([(0, qt)])
        out += _sof0(w, h, [(1, 1, 1, 0)])
        out += _dht([
            ((0x00), _STD_DC_LUMA_BITS, _STD_DC_LUMA_VALS),
            ((0x10), _STD_AC_LUMA_BITS, _STD_AC_LUMA_VALS),
        ])
        out += _sos([(1, 0, 0)])
        out += entropy
        out += bytes((0xFF, _EOI))
        return bytes(out)


def _rgb_to_ycc(img):
    """Full-resolution Y, Cb, Cr planes (each a flat bytearray, row-major) from a
    BGR(A) frame. Integer Rec.601 full-range JFIF. Grayscale in -> Y=luma, chroma
    flat 128. bytearray (not list[int]) so cross-process pickling is cheap."""
    w, h, fmt, data = img
    ch = format_channels(fmt)
    n = w * h
    Y = bytearray(n)
    Cb = bytearray(b"\x80" * n)
    Cr = bytearray(b"\x80" * n)
    if ch >= 3:
        for i in range(n):
            o = i * ch
            b = data[o]; g = data[o + 1]; r = data[o + 2]
            Y[i] = (19595 * r + 38470 * g + 7471 * b + 32768) >> 16
            cb = (-11059 * r - 21709 * g + 32768 * b + 8421376) >> 16
            cr = (32768 * r - 27439 * g - 5329 * b + 8421376) >> 16
            Cb[i] = 0 if cb < 0 else (255 if cb > 255 else cb)
            Cr[i] = 0 if cr < 0 else (255 if cr > 255 else cr)
    else:
        for i in range(n):
            Y[i] = data[i * ch]
    return Y, Cb, Cr


# --- 24-bit lazy BGR->YCbCr LUT (per-process, reused across encodes) ----------
# Flat 16M-entry array('I') = 64 MB. Index = 24-bit colour (B|G<<8|R<<16).
# Entry 0 = NOT_COMPUTED; computed = Y | Cb<<8 | Cr<<16 | 33<<24 (tag 33 in the top
# byte guarantees a computed value is never 0). Allocated once per process, lives to
# the end, reused across encodes -- and across images while the worker pool is alive
# (the pool is not recreated between tasks). Shared between processes WITHOUT any
# synchronisation is intentional and safe: the mapping is deterministic, so a race
# at worst recomputes a colour or two -- cheaper than any lock. (Shared-memory mode
# is a later flag; this is the per-process buffer.)
_YCC_LUT_BYTES = 4 * (1 << 24)                  # 64 MB
_YCC_LUT = None
# LUT path is ON by default (colour conversion ~4x faster, ~1.15x on a whole 50 Mpix
# encode, byte-identical to the plane path, plus a cross-image cache). Costs 64 MB/process,
# charged as cortisol per encode; if the organism can't afford it, falls back to the
# plane path automatically. Toggle with set_jpeg_lut(False).
_JPEG_USE_LUT = True


def set_jpeg_lut(enabled):
    """Enable/disable the 24-bit YCbCr LUT path (default ON: ~4x faster colour
    conversion, byte-identical output, 64 MB per process charged to cortisol per
    encode -- an organism that cannot afford it falls back to the plane path by
    itself). Returns the previous setting."""
    global _JPEG_USE_LUT
    prev = _JPEG_USE_LUT
    _JPEG_USE_LUT = bool(enabled)
    return prev


def _ycc_convert(img, org):
    """Front-door for colour conversion: LUT path if enabled, else plane path.
    Returns (mode, payload) exactly like _rgb_to_ycc_lut."""
    if _JPEG_USE_LUT:
        # The LUT is one shared, lazily filled 64 MB table: one encoder fills it at a
        # time. Another thread does not wait -- it takes the plane path (same bytes).
        lk = _host.host_lock("ycc_lut")
        if lk.acquire(False):
            try:
                return _rgb_to_ycc_lut(img, org)
            finally:
                lk.release()
    w, h, fmt, data = img
    org.charge(3 * w * h)                            # 3 planes live into phase 1
    return ('plane', _rgb_to_ycc(img))


def _get_ycc_lut():
    """Lazily allocate (once/process) and return the 24-bit YCbCr cache (called only
    while the "ycc_lut" lock is held)."""
    global _YCC_LUT
    if _YCC_LUT is None:
        _YCC_LUT = _array.array('I', bytes(_YCC_LUT_BYTES))
    return _YCC_LUT


def _rgb_to_ycc_lut(img, org):
    """LUT path: BGR(A) -> interleaved YCbCr+ as array('I'), one word per pixel
    (Y | Cb<<8 | Cr<<16 | 33<<24). Reads each pixel as one int32 (no per-pixel index
    math); a LUT hit costs ~3 ops vs ~10 to compute.

    Cortisol: charges the 64 MB LUT as if freshly allocated for THIS op (the
    honest peak, 'just in case'), releases at the end. If the organism
    can't afford 64 MB -> falls back to the plane-based path (light, no LUT).

    Returns (mode, payload): 'lut' -> array('I') interleaved; 'plane' -> (Y,Cb,Cr)."""
    w, h, fmt, data = img
    ch = format_channels(fmt)
    n = w * h
    try:
        org.charge(_YCC_LUT_BYTES)              # fear the 64 MB as our own
    except LimitExceededError:
        return ('plane', _rgb_to_ycc(img))      # tiny fallback: light plane path
    try:
        lut = _get_ycc_lut()
        org.charge(4 * n)                       # interleaved output buffer
        out = _array.array('I', bytes(4 * n))
        if ch == 4:
            px = le_view(data, 'I')             # bgra8: pixel = one int32 (B | G<<8 | R<<16)
        else:
            # bgr8: one-shot pack to bgra (benchmarked ~= direct cast, beats shear)
            packed = bytearray(n * 4)
            packed[0::4] = data[0::3]
            packed[1::4] = data[1::3]
            packed[2::4] = data[2::3]
            px = le_view(packed, 'I')
        for i in range(n):
            color = px[i] & 0x00FFFFFF          # drop alpha (top byte, little-endian)
            v = lut[color]
            if v:
                out[i] = v
            else:
                b = color & 0xFF
                g = (color >> 8) & 0xFF
                r = (color >> 16) & 0xFF
                y = (19595 * r + 38470 * g + 7471 * b + 32768) >> 16
                cb = (-11059 * r - 21709 * g + 32768 * b + 8421376) >> 16
                cr = (32768 * r - 27439 * g - 5329 * b + 8421376) >> 16
                if cb < 0: cb = 0
                elif cb > 255: cb = 255
                if cr < 0: cr = 0
                elif cr > 255: cr = 255
                v = y | (cb << 8) | (cr << 16) | (33 << 24)
                lut[color] = v
                out[i] = v
        return ('lut', out)
    finally:
        org.release(_YCC_LUT_BYTES)             # op conceptually released the LUT


def _subsample_2x2(plane, w, h):
    """Average 2x2 blocks -> half-resolution plane (bytearray). Returns
    (plane2, cw, ch). Edge cells that fall outside replicate the last sample."""
    cw = (w + 1) // 2
    chh = (h + 1) // 2
    out = bytearray(cw * chh)
    for j in range(chh):
        y0 = j * 2
        y1 = y0 + 1 if y0 + 1 < h else y0
        for i in range(cw):
            x0 = i * 2
            x1 = x0 + 1 if x0 + 1 < w else x0
            s = (plane[y0 * w + x0] + plane[y0 * w + x1]
                 + plane[y1 * w + x0] + plane[y1 * w + x1])
            out[j * cw + i] = (s + 2) >> 2
    return out, cw, chh


def _gather_block(plane, pw, ph, ox, oy, block):
    """Fill block[64] from plane at offset (ox,oy), edge-replicated, level-shifted.
    Fast path for interior blocks (the common case) skips all bounds checks -- was
    6M checks/frame; edges are rare and keep the slow replicated path."""
    if ox >= 0 and oy >= 0 and ox + 8 <= pw and oy + 8 <= ph:
        row = oy * pw + ox
        b = 0
        for _yy in range(8):
            block[b] = plane[row] - 128
            block[b + 1] = plane[row + 1] - 128
            block[b + 2] = plane[row + 2] - 128
            block[b + 3] = plane[row + 3] - 128
            block[b + 4] = plane[row + 4] - 128
            block[b + 5] = plane[row + 5] - 128
            block[b + 6] = plane[row + 6] - 128
            block[b + 7] = plane[row + 7] - 128
            b += 8
            row += pw
        return
    for yy in range(8):
        sy = oy + yy
        if sy >= ph:
            sy = ph - 1
        rowoff = sy * pw
        for xx in range(8):
            sx = ox + xx
            if sx >= pw:
                sx = pw - 1
            block[yy * 8 + xx] = plane[rowoff + sx] - 128


def _subsample_interleaved(src, w, h, shift):
    """Extract one chroma channel (shift=8 -> Cb, 16 -> Cr) from interleaved
    YCbCr+ (array('I')) and average 2x2 -> half-res bytearray plane."""
    cw = (w + 1) // 2
    chh = (h + 1) // 2
    out = bytearray(cw * chh)
    for j in range(chh):
        y0 = j * 2
        y1 = y0 + 1 if y0 + 1 < h else y0
        r0 = y0 * w
        r1 = y1 * w
        for i in range(cw):
            x0 = i * 2
            x1 = x0 + 1 if x0 + 1 < w else x0
            s = (((src[r0 + x0] >> shift) & 0xFF) + ((src[r0 + x1] >> shift) & 0xFF)
                 + ((src[r1 + x0] >> shift) & 0xFF) + ((src[r1 + x1] >> shift) & 0xFF))
            out[j * cw + i] = (s + 2) >> 2
    return out


def _gather_block_interleaved(src, pw, ph, ox, oy, block):
    """Gather the Y channel (low byte) of an 8x8 block from interleaved YCbCr+,
    level-shifted -128. Fast-path for interior blocks (no bounds checks)."""
    if ox >= 0 and oy >= 0 and ox + 8 <= pw and oy + 8 <= ph:
        row = oy * pw + ox
        b = 0
        for _yy in range(8):
            block[b] = (src[row] & 0xFF) - 128
            block[b + 1] = (src[row + 1] & 0xFF) - 128
            block[b + 2] = (src[row + 2] & 0xFF) - 128
            block[b + 3] = (src[row + 3] & 0xFF) - 128
            block[b + 4] = (src[row + 4] & 0xFF) - 128
            block[b + 5] = (src[row + 5] & 0xFF) - 128
            block[b + 6] = (src[row + 6] & 0xFF) - 128
            block[b + 7] = (src[row + 7] & 0xFF) - 128
            b += 8
            row += pw
        return
    for yy in range(8):
        sy = oy + yy
        if sy >= ph:
            sy = ph - 1
        rowoff = sy * pw
        for xx in range(8):
            sx = ox + xx
            if sx >= pw:
                sx = pw - 1
            block[yy * 8 + xx] = (src[rowoff + sx] & 0xFF) - 128


def _mcu_blocks_color_interleaved(src, w, h, quality, org):
    """PHASE 1 from interleaved YCbCr+ (the LUT path output): Y read directly from
    interleaved, Cb/Cr subsampled out. Same flat array('h') block layout as
    _mcu_blocks_color (Y0..Y3, Cb, Cr per MCU). Vegetative: org
    threaded; floor-1 + bit-gate + bulk charge upfront; cortisol for the block buffer
    before it's allocated; sensitisation per MCU-row so a rigged loop still burns."""
    mcux = (w + 15) // 16
    mcuy = (h + 15) // 16
    org.stress(1)
    org.stress(max((mcux * mcuy).bit_length() - 24, 0) ** 2)
    org.stress(1 + (mcux * mcuy) // 16)                          # bulk
    Cbs = _subsample_interleaved(src, w, h, 8)
    Crs = _subsample_interleaved(src, w, h, 16)
    cw = (w + 1) // 2
    chh = (h + 1) // 2
    qLrecip = _dct_prescale(_scale_quant(_STD_LUMA_Q, quality))
    qCrecip = _dct_prescale(_scale_quant(_STD_CHROMA_Q, quality))
    blk = [0.0] * 64
    nout = 2 * 64 * 6 * mcux * mcuy
    org.charge(nout)                                             # block buffer
    out = _array.array('h', bytes(nout))
    p = 0
    for my in range(mcuy):
        org.stress(int(pow(1.0001, my + 1)))                    # upkeep per row
        for mx in range(mcux):
            for dy in range(2):
                for dx in range(2):
                    _gather_block_interleaved(src, w, h, mx * 16 + dx * 8, my * 16 + dy * 8, blk)
                    _quantize_zigzag(_fdct(blk), qLrecip, out, p); p += 64
            _gather_block(Cbs, cw, chh, mx * 8, my * 8, blk)
            _quantize_zigzag(_fdct(blk), qCrecip, out, p); p += 64
            _gather_block(Crs, cw, chh, mx * 8, my * 8, blk)
            _quantize_zigzag(_fdct(blk), qCrecip, out, p); p += 64
    return out


def _mcu_blocks_color(Y, Cb, Cr, w, h, quality, org):
    """PHASE 1 (parallelizable): pixels -> quantized zigzag blocks as a FLAT
    array('h') (int16), 64 coeffs per block, MCU scan order (Y0..Y3, Cb, Cr per
    MCU). Component is IMPLICIT in position (no tuples/dicts -> cheap transport).
    Independent of the DC predictor (that lives in the Huffman phase). Vegetative
    armed identically to the interleaved variant."""
    mcux = (w + 15) // 16
    mcuy = (h + 15) // 16
    org.stress(1)
    org.stress(max((mcux * mcuy).bit_length() - 24, 0) ** 2)
    org.stress(1 + (mcux * mcuy) // 16)
    Cbs, cw, chh = _subsample_2x2(Cb, w, h)
    Crs, _cw2, _ch2 = _subsample_2x2(Cr, w, h)
    qLdiv = _dct_prescale(_scale_quant(_STD_LUMA_Q, quality))
    qCdiv = _dct_prescale(_scale_quant(_STD_CHROMA_Q, quality))
    blk = [0.0] * 64
    nout = 2 * 64 * 6 * mcux * mcuy
    org.charge(nout)                                             # block buffer
    out = _array.array('h', bytes(nout))
    p = 0
    for my in range(mcuy):
        org.stress(int(pow(1.0001, my + 1)))                    # upkeep per row
        for mx in range(mcux):
            for dy in range(2):
                for dx in range(2):
                    _gather_block(Y, w, h, mx * 16 + dx * 8, my * 16 + dy * 8, blk)
                    _quantize_zigzag(_fdct(blk), qLdiv, out, p); p += 64
            _gather_block(Cbs, cw, chh, mx * 8, my * 8, blk)
            _quantize_zigzag(_fdct(blk), qCdiv, out, p); p += 64
            _gather_block(Crs, cw, chh, mx * 8, my * 8, blk)
            _quantize_zigzag(_fdct(blk), qCdiv, out, p); p += 64
    return out


def _huffman_scan_color(blocks, tables, org):
    """Entropy-code a flat array('h') of blocks (Y0..Y3,Cb,Cr per MCU) -> bytes.
    Fully INLINED for speed: bit accumulator (acc/nbits are locals = LOAD_FAST),
    _encode_block, _category (bit_length), _amplitude, and put_bits are all inlined;
    code+amplitude are merged into one shift. No per-symbol calls / attribute
    lookups. DC predictor starts at 0 (per stream/interval).

    Vegetative: the organism is threaded HERE too. Upfront: being asked costs
    + bit-gate on nblk + bulk charge. Inside: batch-charge on BLOCK boundaries (not per symbol,
    that would kill the inline speed) with sensitisation by batch number
    and cortisol for the growing output. A runaway/rigged loop that keeps
    appending bytes burns serotonin (batch upkeep) and cortisol (output size) instead
    of spinning forever."""
    dcL, acL, dcC, acC = tables
    out = bytearray()
    append = out.append
    acc = 0
    nbits = 0
    prev0 = 0; prev1 = 0; prev2 = 0
    mv = memoryview(blocks)
    nblk = len(blocks) // 64
    org.stress(1)                                       # being asked costs
    org.stress(max(nblk.bit_length() - 24, 0) ** 2)     # absurd nblk burns by bits
    org.stress(1 + nblk // 64)                           # rough bulk of the work
    _batch_at = 8192
    _last_len = 0
    _batch_no = 0
    for i in range(nblk):
        base = i * 64
        bim = i % 6
        if bim < 4:
            dc_tab = dcL; ac_tab = acL; pdc = prev0
        elif bim == 4:
            dc_tab = dcC; ac_tab = acC; pdc = prev1
        else:
            dc_tab = dcC; ac_tab = acC; pdc = prev2
        # --- DC (DPCM) ---
        dc = mv[base]
        diff = dc - pdc
        a = diff if diff >= 0 else -diff
        size = a.bit_length()                      # _category inlined (0 if diff==0)
        code, length = dc_tab[size]
        if size:
            amp = diff if diff >= 0 else (diff - 1) & ((1 << size) - 1)
            acc = (acc << (length + size)) | (code << size) | amp
            nbits += length + size
        else:
            acc = (acc << length) | code
            nbits += length
        while nbits >= 8:
            nbits -= 8
            b = (acc >> nbits) & 0xFF
            append(b)
            if b == 0xFF:
                append(0)
        acc &= (1 << nbits) - 1
        if bim < 4: prev0 = dc
        elif bim == 4: prev1 = dc
        else: prev2 = dc
        # --- AC (run-length) ---
        run = 0
        for k in range(base + 1, base + 64):
            v = mv[k]
            if v == 0:
                run += 1
                continue
            while run > 15:
                code, length = ac_tab[0xF0]        # ZRL (16 zeros)
                acc = (acc << length) | code
                nbits += length
                while nbits >= 8:
                    nbits -= 8
                    b = (acc >> nbits) & 0xFF
                    append(b)
                    if b == 0xFF:
                        append(0)
                acc &= (1 << nbits) - 1
                run -= 16
            a = v if v >= 0 else -v
            size = a.bit_length()
            code, length = ac_tab[(run << 4) | size]
            amp = v if v >= 0 else (v - 1) & ((1 << size) - 1)
            acc = (acc << (length + size)) | (code << size) | amp
            nbits += length + size
            while nbits >= 8:
                nbits -= 8
                b = (acc >> nbits) & 0xFF
                append(b)
                if b == 0xFF:
                    append(0)
            acc &= (1 << nbits) - 1
            run = 0
        if run > 0:
            code, length = ac_tab[0x00]            # EOB
            acc = (acc << length) | code
            nbits += length
            while nbits >= 8:
                nbits -= 8
                b = (acc >> nbits) & 0xFF
                append(b)
                if b == 0xFF:
                    append(0)
            acc &= (1 << nbits) - 1
        # batch-charge on block boundaries (not per symbol -- keeps speed).
        # Sensitisation by batch number (float pow = O(1)) + cortisol for the
        # bytes grown since last batch. Runaway output can't spin uncharged.
        if i >= _batch_at:
            _batch_no += 1
            org.stress(int(pow(1.0001, _batch_no)))
            _grew = len(out) - _last_len
            if _grew > 0:
                org.charge(_grew)
            _last_len = len(out)
            _batch_at += 8192
    # flush: pad final partial byte with 1s
    if nbits > 0:
        pad = 8 - nbits
        b = ((acc << pad) | ((1 << pad) - 1)) & 0xFF
        append(b)
        if b == 0xFF:
            append(0)
    _grew = len(out) - _last_len                         # final output growth
    if _grew > 0:
        org.charge(_grew)
    return bytes(out)


def _huffman_scan_gray(blocks, dc_tab, ac_tab, org):
    """Inlined single-component (Y) entropy coding of a flat array('h') -> bytes.
    Same inlining as _huffman_scan_color but one component / one DC predictor.
    Vegetative armed identically: org threaded, upfront floor-1 +
    bit-gate on nblk + bulk charge, batch-charge on block boundaries + cortisol for
    grown output."""
    out = bytearray()
    append = out.append
    acc = 0
    nbits = 0
    prev = 0
    mv = memoryview(blocks)
    nblk = len(blocks) // 64
    org.stress(1)
    org.stress(max(nblk.bit_length() - 24, 0) ** 2)
    org.stress(1 + nblk // 64)
    _batch_at = 8192
    _last_len = 0
    _batch_no = 0
    for i in range(nblk):
        base = i * 64
        dc = mv[base]
        diff = dc - prev
        prev = dc
        a = diff if diff >= 0 else -diff
        size = a.bit_length()
        code, length = dc_tab[size]
        if size:
            amp = diff if diff >= 0 else (diff - 1) & ((1 << size) - 1)
            acc = (acc << (length + size)) | (code << size) | amp
            nbits += length + size
        else:
            acc = (acc << length) | code
            nbits += length
        while nbits >= 8:
            nbits -= 8
            b = (acc >> nbits) & 0xFF
            append(b)
            if b == 0xFF:
                append(0)
        acc &= (1 << nbits) - 1
        run = 0
        for k in range(base + 1, base + 64):
            v = mv[k]
            if v == 0:
                run += 1
                continue
            while run > 15:
                code, length = ac_tab[0xF0]
                acc = (acc << length) | code
                nbits += length
                while nbits >= 8:
                    nbits -= 8
                    b = (acc >> nbits) & 0xFF
                    append(b)
                    if b == 0xFF:
                        append(0)
                acc &= (1 << nbits) - 1
                run -= 16
            a = v if v >= 0 else -v
            size = a.bit_length()
            code, length = ac_tab[(run << 4) | size]
            amp = v if v >= 0 else (v - 1) & ((1 << size) - 1)
            acc = (acc << (length + size)) | (code << size) | amp
            nbits += length + size
            while nbits >= 8:
                nbits -= 8
                b = (acc >> nbits) & 0xFF
                append(b)
                if b == 0xFF:
                    append(0)
            acc &= (1 << nbits) - 1
            run = 0
        if run > 0:
            code, length = ac_tab[0x00]
            acc = (acc << length) | code
            nbits += length
            while nbits >= 8:
                nbits -= 8
                b = (acc >> nbits) & 0xFF
                append(b)
                if b == 0xFF:
                    append(0)
            acc &= (1 << nbits) - 1
        if i >= _batch_at:
            _batch_no += 1
            org.stress(int(pow(1.0001, _batch_no)))     # upkeep per batch
            _grew = len(out) - _last_len
            if _grew > 0:
                org.charge(_grew)                        # cortisol for output
            _last_len = len(out)
            _batch_at += 8192
    if nbits > 0:
        pad = 8 - nbits
        b = ((acc << pad) | ((1 << pad) - 1)) & 0xFF
        append(b)
        if b == 0xFF:
            append(0)
    _grew = len(out) - _last_len
    if _grew > 0:
        org.charge(_grew)
    return bytes(out)


def _worker_mcu_interval(args):
    """Worker: RAW BGRA strip -> COMPLETE Huffman entropy bytes for that strip as
    ONE restart interval. Own YCbCr + subsample + DCT (into a flat array) + inlined
    Huffman (DC from 0), byte-aligned. Whole pipeline parallel. Self-arms. Picklable, top-level. Shares _mcu_blocks_color + _huffman_scan_color with
    the serial path (one fast implementation, not a per-block-call duplicate)."""
    bgra, fmt, w, strip_h, my_count, quality, sero, cap = args
    org = Homeostasis(Limits(step_budget=sero, max_output_bytes=cap))
    org.stress(1 + (w * strip_h) // 64)            # self-arm by block count
    mode, payload = _ycc_convert((w, strip_h, fmt, bgra), org)
    if mode == 'lut':
        blocks = _mcu_blocks_color_interleaved(payload, w, strip_h, quality, org)
    else:
        Y, Cb, Cr = payload
        blocks = _mcu_blocks_color(Y, Cb, Cr, w, strip_h, quality, org)
    t = _std_tables()
    tables = (t["dc_luma"], t["ac_luma"], t["dc_chroma"], t["ac_chroma"])
    return _huffman_scan_color(blocks, tables, org)


def _parallel_color_scan(img, quality, org):
    """Full parallel entropy coding: split MCU-ROWS into restart intervals; each
    worker encodes its interval COMPLETELY (DCT + Huffman, DC from 0), main
    concatenates with RSTn markers between intervals. Returns (entropy_bytes,
    restart_interval_mcus) or None to fall back to serial. NOT byte-identical to
    serial (RST markers change the stream) but decodes correctly -- the decoder
    resets the DC predictor on each RST."""
    from ._parallel import strip_count, worker_cap, _run_pool
    w, h, fmt, data = img

    mcuy = (h + 15) // 16
    mcux = (w + 15) // 16
    if mcuy < 2:
        return None
    n = min(strip_count(w, h, None), mcuy)
    if n <= 1 or worker_cap(None) < 1:
        return None

    full_sero = int(org.serotonin) if org.serotonin is not None else int(Limits().step_budget)
    full_cap = int(org._cort_cap) if org._cort_cap is not None else int(Limits().max_output_bytes)
    per = (mcuy + n - 1) // n                       # MCU-rows per interval
    n_strips = (mcuy + per - 1) // per
    if n_strips < 2:
        return None
    # one organism = one shared budget for the WHOLE image. Split it across
    # the parallel intervals so N workers together stay under the whole-image limit,
    # not N x full. Each strip is ~1/N of the work, so ~1/N of the budget fits it.
    sero = max(full_sero // n_strips, 1)
    cap = max(full_cap // n_strips, 1)
    bpp = format_channels(fmt)

    def make_tasks(nn):
        tasks = []
        my = 0
        while my < mcuy:
            my1 = min(my + per, mcuy)
            r0 = my * 16
            r1 = min(my1 * 16, h)
            bgra = data[r0 * w * bpp:r1 * w * bpp]     # raw strip, cheap bytes slice
            tasks.append((bgra, fmt, w, r1 - r0, my1 - my, quality, sero, cap))
            my = my1
        return tasks

    streams = _run_pool(n_strips, make_tasks, _worker_mcu_interval, None)
    entropy = bytearray()
    last = len(streams) - 1
    for i, s in enumerate(streams):
        entropy += s
        if i < last:
            entropy += bytes((0xFF, _RST0 + (i & 7)))  # RSTn cycles 0..7 between intervals
    restart_interval = per * mcux                      # MCU per interval (for DRI)
    return bytes(entropy), restart_interval


def _encode_color_420(img, quality, org):
    w, h, fmt, data = img
    org.stress(1)                                  # layer self-arms too
    org.charge(w * h)                               # coefficient buffer (rough)
    qL = _scale_quant(_STD_LUMA_Q, quality)
    qC = _scale_quant(_STD_CHROMA_Q, quality)
    t = _std_tables()
    tables = (t["dc_luma"], t["ac_luma"], t["dc_chroma"], t["ac_chroma"])

    # Try FULL parallel entropy (each worker DCTs + Huffman-codes its restart
    # interval; main concatenates with RSTn). Falls back to serial (phase 1 blocks
    # + phase 2 Huffman, no RST) on 1 core / few MCU rows.
    scanned = _parallel_color_scan(img, quality, org)
    if scanned is not None:
        entropy, restart_interval = scanned
    else:
        mode, payload = _ycc_convert(img, org)
        if mode == 'lut':
            blocks = _mcu_blocks_color_interleaved(payload, w, h, quality, org)
        else:
            Y, Cb, Cr = payload
            blocks = _mcu_blocks_color(Y, Cb, Cr, w, h, quality, org)
        entropy = _huffman_scan_color(blocks, tables, org)
        restart_interval = 0

    out = bytearray()
    out += bytes((0xFF, _SOI))
    out += _app0()
    out += _dqt([(0, qL), (1, qC)])
    # comp1=Y (2x2 sampling, qt0), comp2=Cb (1x1, qt1), comp3=Cr (1x1, qt1)
    out += _sof0(w, h, [(1, 2, 2, 0), (2, 1, 1, 1), (3, 1, 1, 1)])
    out += _dht([
        (0x00, _STD_DC_LUMA_BITS, _STD_DC_LUMA_VALS),
        (0x10, _STD_AC_LUMA_BITS, _STD_AC_LUMA_VALS),
        (0x01, _STD_DC_CHROMA_BITS, _STD_DC_CHROMA_VALS),
        (0x11, _STD_AC_CHROMA_BITS, _STD_AC_CHROMA_VALS),
    ])
    if restart_interval > 0:
        out += _dri(restart_interval)               # declare interval before SOS
    out += _sos([(1, 0, 0), (2, 1, 1), (3, 1, 1)])   # Y:dc0/ac0, Cb/Cr:dc1/ac1
    out += entropy
    out += bytes((0xFF, _EOI))
    org.release(w * h)                              # coefficient buffer done (cortisol falls)
    return bytes(out)


def encode_jpeg(image, quality=75, subsampling="420", optimize=False,
                limits=DEFAULT, parallel=None, homeostasis=None):
    """Encode a Frame (or (w,h,fmt,data) tuple) as baseline JPEG bytes.
    quality 1-100 (default 75). Colour frames -> YCbCr 4:2:0; grayscale -> Y-only.
    subsampling currently '420' (colour) is the only mode; grayscale ignores it.

    optimize: HOOK for per-image Huffman tables (smaller files). The pipeline is
    already two-pass -- phase 1 (_parallel_mcu_blocks) produces all quantized
    blocks, phase 2 (_scan_huffman_*) entropy-codes them with tables passed AS A
    PARAMETER. The clean insertion point is between the two: gather a symbol
    histogram over the blocks, build optimal DC/AC tables (Annex K procedure), and
    hand them to phase 2 + the DHT segment instead of the standard tables. Not
    implemented yet; optimize=True raises so the flag never silently lies."""
    if optimize:
        raise UnsupportedError(
            "optimize=True (per-image Huffman tables) not implemented yet; "
            "the two-pass structure is in place for it")
    if hasattr(image, "width"):
        img = (image.width, image.height, image.pixel_format, image.data)
    else:
        img = image
    w, h, fmt, data = img
    ch = format_channels(fmt)
    quality = 1 if quality < 1 else (100 if quality > 100 else int(quality))
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    org.stress(1)                                  # being asked costs
    # gate w,h by bit-length BEFORE multiplying them (a caller may pass
    # arbitrary-precision ints; w*h on thousand-bit numbers is itself the bomb).
    # Cube so genuinely huge dimensions burn the budget before the multiply runs.
    org.stress(max(int(w).bit_length() - 32, 0) ** 3)
    org.stress(max(int(h).bit_length() - 32, 0) ** 3)
    # fear the whole sweep by block count (~area/64), charged ahead.
    # Honest panoramas (~1.5M blocks at 100 Mpix) pass; absurd areas burn here.
    org.stress(1 + (w * h) // 64)
    # JPEG is an 8-bit format and the colour/gray encoders read 8-bit samples: a
    # 16-bit or float input is first brought to 8 bits by the ordinary conversion
    # (grey stays grey, alpha is kept -- the encoders skip it), on this organism.
    # (Passing wide samples straight through encoded garbage or crashed.)
    if format_bits(fmt) != 8 or format_kind(fmt) == "float":
        target = "gray8" if ch == 1 else ("bgra8" if ch == 4 else "bgr8")
        w, h, fmt, data = _convert_raw(img, target, org)
        img = (w, h, fmt, data)
    # net-zero: the colour/gray encoders charge their DCT + output
    # buffers into the (possibly shared) organism; release on scope exit so the JPEG
    # bytes are handed back without leaving the ceiling raised. Covers errors too.
    with org.scope():
        nc = _native.native_core()
        if (nc is not None and subsampling == "420" and format_bits(fmt) == 8
                and isinstance(data, (bytes, bytearray)) and 1 <= format_channels(fmt) <= 4):
            # native: serial plane path; bytes differ from Python's parallel/LUT path
            # but decode identically. The core arms itself on the same organism.
            return _native.nat_encode(nc, data, w, h, format_channels(fmt), quality, ch >= 3, org)
        if ch >= 3:
            return _encode_color_420(img, quality, org)
        return _encode_gray(img, quality, org)
