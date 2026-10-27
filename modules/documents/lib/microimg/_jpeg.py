# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""JPEG: signature, bounded marker scan, header-only probe and the decoder.

Decodes baseline and progressive JPEG (8-bit, 1 or 3 components, any common
chroma subsampling) with Huffman entropy coding, IDCT and colour conversion, plus
reduced-resolution decoding (scale 2/4/8; scale 8 takes the DC-only fast path).
Lossless, arithmetic, hierarchical, 12-bit and CMYK/YCCK raise UnsupportedError.

probe deliberately reports metadata for EVERY frame type whose SOF header it can
read -- baseline, extended, progressive, lossless, arithmetic, hierarchical --
because a security gate benefits from knowing "this is a 8000x6000 progressive
JPEG" even before we can decode that variant. Whether a variant can actually be
decoded is decode_jpeg's call (it raises UnsupportedError); probe only raises on
a genuinely broken header or a vegetative refusal (the declared SOF dimensions
are feared here, before anything is allocated).
"""

import struct
import array as _array
import re as _re

from . import _core
from . import host as _host
from ._core import (
    armed, need_organism,
    MalformedError,
    UnsupportedError,
    LimitExceededError,
    DecodeError,
)

# Standalone markers carry no length/payload.
_RST0, _RST7 = 0xD0, 0xD7
_SOI, _EOI, _TEM = 0xD8, 0xD9, 0x01

# Start-of-frame markers: marker -> (subtype, decodable-family). 0xC4 (DHT),
# 0xC8 (JPG), 0xCC (DAC) are NOT frame headers and are excluded below.
_SOF = {
    0xC0: ("baseline", "huffman-dct"),
    0xC1: ("extended-sequential", "huffman-dct"),
    0xC2: ("progressive", "huffman-dct"),
    0xC3: ("lossless", "huffman-lossless"),
    0xC5: ("differential-sequential", "huffman-dct"),
    0xC6: ("differential-progressive", "huffman-dct"),
    0xC7: ("differential-lossless", "huffman-lossless"),
    0xC9: ("extended-sequential", "arithmetic-dct"),
    0xCA: ("progressive", "arithmetic-dct"),
    0xCB: ("lossless", "arithmetic-lossless"),
    0xCD: ("differential-sequential", "arithmetic-dct"),
    0xCE: ("differential-progressive", "arithmetic-dct"),
    0xCF: ("differential-lossless", "arithmetic-lossless"),
}

_SOS = 0xDA
_APP0, _APP1, _APP14 = 0xE0, 0xE1, 0xEE
_DRI = 0xDD


def sniff_jpeg(data):
    """True if the buffer starts with the JPEG SOI marker. Never raises."""
    try:
        return len(data) >= 2 and data[0] == 0xFF and data[1] == _SOI
    except TypeError:                  # not a buffer at all
        return False


# Points for the marker structure of one task. Markers: a typical file has 10-30
# segments; a heavy honest one (an ICC profile and XMP split into many APP
# segments, multi-picture thumbnails, a long progressive scan script) ~5k -> x10.
# Fill bytes (0xFF padding before a marker, legal but rare): a few per marker
# at most; heavy honest ~100k over a file -> x10.
_JPEG_MARKER_POINT = 50_000
_JPEG_FILL_POINT = 1_000_000
_FILL_RUN = _re.compile(rb"\xff+")


def _skip_fill(data, i, n, steps):
    """Skip the 0xFF fill bytes at i; the run is paid for (coarse, after the fact:
    the scan is one C-speed regex match, linear in the input) and its total over the task is feared, so
    a file that is nothing but padding burns out."""
    m = _FILL_RUN.match(data, i)
    j = m.end() if m is not None else i
    run = j - i
    if run > 1:
        steps.stress(1 + run // 256)
        steps.fear_total("jpeg_fill", run, _JPEG_FILL_POINT)
    return j


def _iter_markers(data, limits, steps):
    """Yield (marker_byte, payload_start, payload_len, next_pos) for each marker
    segment, stopping at SOS (entropy data begins there). Standalone markers
    (RSTn/TEM) are skipped. Every segment length is validated against the buffer;
    every marker pays a step and the marker count of the task is feared."""
    n = len(data)
    i = 2  # past SOI
    count = 0
    while i < n:
        steps.spend(1)
        steps.fear_total("jpeg_markers", 1, _JPEG_MARKER_POINT)
        if data[i] != 0xFF:
            raise MalformedError(f"expected marker prefix 0xFF at byte {i}")
        # skip fill bytes (0xFF padding between segments is legal)
        i = _skip_fill(data, i, n, steps)
        if i >= n:
            raise MalformedError("truncated marker (no marker byte after 0xFF)")
        marker = data[i]
        i += 1
        if marker == _TEM or (_RST0 <= marker <= _RST7):
            continue  # standalone, no payload
        if marker == _EOI:
            return
        if marker == 0x00:
            raise MalformedError("stray 0xFF00 outside entropy data")
        count += 1
        if i + 2 > n:
            raise MalformedError("truncated segment length")
        seg_len = (data[i] << 8) | data[i + 1]
        if seg_len < 2:
            raise MalformedError(f"bad segment length {seg_len}")
        payload_start = i + 2
        payload_len = seg_len - 2
        if payload_start + payload_len > n:
            raise MalformedError("segment length runs past end of buffer")
        yield marker, payload_start, payload_len, payload_start + payload_len
        if marker == _SOS:
            return  # entropy-coded data follows; structural scan ends
        i = payload_start + payload_len


def _parse_sof(data, start, length, marker):
    """Parse a start-of-frame header: precision, dims, component sampling."""
    if length < 6:
        raise MalformedError("SOF too short")
    precision = data[start]
    height = (data[start + 1] << 8) | data[start + 2]
    width = (data[start + 3] << 8) | data[start + 4]
    ncomp = data[start + 5]
    if ncomp == 0:
        raise MalformedError("SOF declares zero components")
    if length < 6 + ncomp * 3:
        raise MalformedError("SOF component list truncated")
    comps = []
    o = start + 6
    for _ in range(ncomp):
        cid = data[o]
        h_samp = data[o + 1] >> 4
        v_samp = data[o + 1] & 0x0F
        qsel = data[o + 2]
        if not (1 <= h_samp <= 4) or not (1 <= v_samp <= 4):
            raise MalformedError(f"illegal sampling factor {h_samp}x{v_samp}")
        comps.append({"id": cid, "h": h_samp, "v": v_samp, "q": qsel})
        o += 3
    subtype, family = _SOF[marker]
    return {
        "precision": precision, "width": width, "height": height,
        "ncomp": ncomp, "components": comps, "subtype": subtype,
        "family": family, "marker": marker,
    }


def _exif_orientation(data, start, length):
    """Best-effort EXIF orientation (tag 0x0112) from an APP1 payload. Never
    raises; returns an int 1..8 or None."""
    try:
        if length < 14 or bytes(data[start:start + 6]) != b"Exif\x00\x00":
            return None
        tiff = start + 6
        bo = bytes(data[tiff:tiff + 2])
        if bo == b"II":
            e = "<"
        elif bo == b"MM":
            e = ">"
        else:
            return None
        (magic,) = struct.unpack(e + "H", data[tiff + 2:tiff + 4])
        if magic != 42:
            return None
        (ifd_off,) = struct.unpack(e + "I", data[tiff + 4:tiff + 8])
        p = tiff + ifd_off
        if p + 2 > start + length:
            return None
        (count,) = struct.unpack(e + "H", data[p:p + 2])
        p += 2
        for _ in range(count):
            if p + 12 > start + length:
                return None
            (tag, typ, cnt) = struct.unpack(e + "HHI", data[p:p + 8])
            if tag == 0x0112:
                (val,) = struct.unpack(e + "H", data[p + 8:p + 10])
                return val if 1 <= val <= 8 else None
            p += 12
    except (struct.error, IndexError, ValueError):   # a truncated / bent EXIF block
        return None
    return None


def _colorspace(ncomp, adobe_transform, comp_ids):
    """Map (component count, Adobe APP14 transform, component IDs) to a colour
    space label and whether a YCbCr/YCCK transform is in effect."""
    if ncomp == 1:
        return "grayscale"
    if ncomp == 3:
        if adobe_transform == 1:
            return "ycbcr"
        if adobe_transform == 0:
            # explicit "no transform": RGB if IDs are R/G/B, else treat as ycbcr
            if comp_ids == [ord("R"), ord("G"), ord("B")]:
                return "rgb"
            return "rgb"
        return "ycbcr"  # JFIF default / unspecified
    if ncomp == 4:
        if adobe_transform == 2:
            return "ycck"
        return "cmyk"
    return "unknown"


def probe_jpeg(data, limits=_core.DEFAULT, h=None):
    if not sniff_jpeg(data):
        raise MalformedError("not a JPEG (bad SOI)")
    h = _core.armed(h, limits)          # the task's organism, born only if none
    h.stress(1)                          # being asked costs

    sof = None
    adobe_transform = None
    has_jfif = False
    exif_orientation = None
    restart_interval = 0
    saw_sos = False

    for marker, start, length, after in _iter_markers(data, limits, h):
        if marker in _SOF:
            if sof is None:                       # first frame header wins
                sof = _parse_sof(data, start, length, marker)
        elif marker == _APP0:
            if length >= 5 and bytes(data[start:start + 5]) == b"JFIF\x00":
                has_jfif = True
        elif marker == _APP14:
            if length >= 12 and bytes(data[start:start + 5]) == b"Adobe":
                adobe_transform = data[start + 11]
        elif marker == _APP1:
            o = _exif_orientation(data, start, length)
            if o is not None:
                exif_orientation = o
        elif marker == _DRI:
            if length >= 2:
                restart_interval = (data[start] << 8) | data[start + 1]
        elif marker == _SOS:
            saw_sos = True
            break

    if sof is None:
        raise MalformedError("no SOF (frame header) before SOS/EOI")

    width, height = sof["width"], sof["height"]
    if width == 0:
        # height 0 == DNL (defined later in the bitstream); we don't support it.
        raise UnsupportedError("JPEG with deferred dimensions (DNL) not supported")
    if height == 0:
        raise UnsupportedError("JPEG with deferred height (DNL) not supported")

    precision = sof["precision"]
    if precision not in (8, 12):
        raise MalformedError(f"illegal JPEG precision {precision}")

    comp_ids = [c["id"] for c in sof["components"]]
    color_space = _colorspace(sof["ncomp"], adobe_transform, comp_ids)

    # native decode target: always opaque BGR; 12-bit widens to 16-bit.
    native = "bgr16" if precision == 12 else "bgr8"

    # the declared buffer against the cortisol ceiling, BEFORE any allocation.
    h.require_geometry(width, height, native)
    native_bytes = _core.output_bytes(width, height, native)

    h_max = max(c["h"] for c in sof["components"])
    v_max = max(c["v"] for c in sof["components"])
    subsampling = f"{h_max}x{v_max}"
    interlaced = sof["subtype"].endswith("progressive") or sof["subtype"] == "progressive"

    trailing = 0
    if saw_sos:
        # entropy data + EOI follow SOS; locate trailing bytes after EOI if any.
        eoi = data.rfind(b"\xff\xd9")
        if eoi != -1:
            trailing = len(data) - (eoi + 2)

    return {
        "format": "jpeg",
        "width": width,
        "height": height,
        "bit_depth": precision,
        "channels": sof["ncomp"],
        "has_alpha": False,
        "color_kind": color_space,
        "interlaced": interlaced,
        "subtype": sof["subtype"],
        "declared_pixels": width * height,
        "native_format": native,
        "native_output_bytes": native_bytes,
        "trailing_bytes": trailing,
        # JPEG-specific extras (ignored by callers that don't want them):
        "components": sof["components"],
        "subsampling": subsampling,
        "adobe_transform": adobe_transform,
        "jfif": has_jfif,
        "restart_interval": restart_interval,
        "exif_orientation": exif_orientation,
        "entropy_family": sof["family"],
    }


import math as _math

# zigzag[k] = natural-order index of the k-th coefficient in zigzag scan order.
_ZIGZAG = (
    0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5,
    12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63,
)

# Separable float IDCT matrix M[x][u] = 0.5 * c(u) * cos((2x+1) u pi / 16),
# c(0)=1/sqrt2 else 1. out = M @ F (per 1D pass); 2D = rows then columns.
def _build_idct_matrix():
    M = []
    for x in range(8):
        row = []
        for u in range(8):
            cu = (1.0 / _math.sqrt(2.0)) if u == 0 else 1.0
            row.append(0.5 * cu * _math.cos((2 * x + 1) * u * _math.pi / 16.0))
        M.append(row)
    return M

_IDCT_M = None
_IDCT_M4 = None
_IDCT_M2 = None
_SRGB2LIN = None
_CRR = None
_CBB = None
_CBG_FX = None
_CRG_FX = None
_YCC_CLAMP = None


def _jpeg_dec_srgb_to_linear(c):  # c in [0,1] -> linear [0,1]
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def _build_scaled_idct_matrix(M):
    # M[x][u] = 0.5 * c(u) * cos((2x+1) u pi / (2M)); preserves DC = block mean.
    out = []
    for x in range(M):
        row = []
        for u in range(M):
            cu = (1.0 / _math.sqrt(2.0)) if u == 0 else 1.0
            row.append(0.5 * cu * _math.cos((2 * x + 1) * u * _math.pi / (2.0 * M)))
        out.append(row)
    return out


def _ensure_jpeg_tables():
    if _IDCT_M is not None:
        return
    with _host.host_lock("tables"):          # built once; _IDCT_M is set LAST (the gate)
        if _IDCT_M is None:
            _build_jpeg_tables()


def _build_jpeg_tables():
    global _IDCT_M, _IDCT_M4, _IDCT_M2, _CRR, _CBB, _CBG_FX, _CRG_FX, _SRGB2LIN, _YCC_CLAMP
    idct = _build_idct_matrix()
    _IDCT_M4 = _build_scaled_idct_matrix(4)   # 1/2 scale (4x4 per block)
    _IDCT_M2 = _build_scaled_idct_matrix(2)   # 1/4 scale (2x2 per block)
    _SRGB2LIN = [_jpeg_dec_srgb_to_linear(i / 255.0) for i in range(256)]
    # YCbCr->RGB (JFIF/BT.601 full range). R and B each depend on one chroma
    # channel -> pre-rounded integer delta tables. G mixes both Cb and Cr, so its
    # two contributions are kept in 16-bit fixed point and summed per pixel before
    # one shift (keeps the rounding tight). A 1024-wide clamp LUT (offset 256)
    # replaces per-pixel float round + branch clamping in the hot assembly loop.
    import math as _math
    _CRR = [int(_math.floor(1.402 * (i - 128) + 0.5)) for i in range(256)]
    _CBB = [int(_math.floor(1.772 * (i - 128) + 0.5)) for i in range(256)]
    _CBG_FX = [int(_math.floor(-0.344136 * (i - 128) * 65536 + 0.5)) for i in range(256)]
    _CRG_FX = [int(_math.floor(-0.714136 * (i - 128) * 65536 + 0.5)) for i in range(256)]
    _YCC_CLAMP = bytes((0 if v < 0 else (255 if v > 255 else v))
                       for v in range(-256, 768))  # index = value + 256
    _IDCT_M = idct                                 # the gate, published last


def _idct_block(coef):
    """coef: list of 64 dequantized coefficients in NATURAL order. Returns list
    of 64 spatial samples (level-shifted +128, clamped 0..255) in row-major."""
    M = _IDCT_M
    # DC-only shortcut: flat block = DC/8 + 128.
    nonzero_ac = False
    for k in range(1, 64):
        if coef[k]:
            nonzero_ac = True
            break
    if not nonzero_ac:
        v = int(coef[0] * 0.125 + 128.5)
        v = 0 if v < 0 else (255 if v > 255 else v)
        return [v] * 64
    # rows: tmp[y][x] = sum_u M[x][u]*coef[y*8+u]; track highest nonzero row.
    tmp = [0.0] * 64
    last_row = 0
    for y in range(8):
        base = y * 8
        c0 = coef[base]; c1 = coef[base+1]; c2 = coef[base+2]; c3 = coef[base+3]
        c4 = coef[base+4]; c5 = coef[base+5]; c6 = coef[base+6]; c7 = coef[base+7]
        if not (c1 or c2 or c3 or c4 or c5 or c6 or c7):
            if c0:
                val = M[0][0] * c0  # row is constant (only DC of this row)
                for x in range(8):
                    tmp[base + x] = val
                last_row = y
            continue
        last_row = y
        for x in range(8):
            mx = M[x]
            tmp[base + x] = (mx[0]*c0 + mx[1]*c1 + mx[2]*c2 + mx[3]*c3
                             + mx[4]*c4 + mx[5]*c5 + mx[6]*c6 + mx[7]*c7)
    # columns: out[y][x] = sum_v M[y][v]*tmp[v*8+x], then +128, clamp. Energy is
    # usually concentrated in the top rows, so sum only rows 0..last_row.
    out = [0] * 64
    if last_row == 0:
        # only DC row populated -> every column is constant (M[y][0] is the same
        # for all y), so each column collapses to one clamped value.
        m00 = M[0][0]
        for x in range(8):
            s = m00 * tmp[x] + 128.0
            v = int(s + 0.5)
            v = 0 if v < 0 else (255 if v > 255 else v)
            for y in range(8):
                out[y * 8 + x] = v
    elif last_row <= 3:
        for x in range(8):
            t0 = tmp[x]; t1 = tmp[8+x]; t2 = tmp[16+x]; t3 = tmp[24+x]
            for y in range(8):
                my = M[y]
                s = my[0]*t0 + my[1]*t1 + my[2]*t2 + my[3]*t3 + 128.0
                v = int(s + 0.5)
                out[y * 8 + x] = 0 if v < 0 else (255 if v > 255 else v)
    else:
        for x in range(8):
            t0 = tmp[x]; t1 = tmp[8+x]; t2 = tmp[16+x]; t3 = tmp[24+x]
            t4 = tmp[32+x]; t5 = tmp[40+x]; t6 = tmp[48+x]; t7 = tmp[56+x]
            for y in range(8):
                my = M[y]
                s = (my[0]*t0 + my[1]*t1 + my[2]*t2 + my[3]*t3
                     + my[4]*t4 + my[5]*t5 + my[6]*t6 + my[7]*t7) + 128.0
                v = int(s + 0.5)
                out[y * 8 + x] = 0 if v < 0 else (255 if v > 255 else v)
    return out


def _idct_block_scaled(coef, M, Mmat):
    """Partial IDCT: reconstruct an MxM (M=2 or 4) reduced block from the top-left
    MxM dequantized coefficients of the 8x8 natural-order `coef`. Level-shifted
    +128, clamped. This is the gamma="off" reduced decode (sample-space)."""
    # DC-only shortcut
    ac = False
    for r in range(M):
        for c in range(M):
            if (r or c) and coef[r * 8 + c]:
                ac = True
                break
        if ac:
            break
    if not ac:
        v = int(coef[0] * 0.125 + 128.5)
        v = 0 if v < 0 else (255 if v > 255 else v)
        return [v] * (M * M)
    # rows
    tmp = [0.0] * (M * M)
    for r in range(M):
        for x in range(M):
            s = 0.0
            mx = Mmat[x]
            for u in range(M):
                s += mx[u] * coef[r * 8 + u]
            tmp[r * M + x] = s
    # cols + level shift + clamp
    out = [0] * (M * M)
    for x in range(M):
        for y in range(M):
            my = Mmat[y]
            s = 128.0
            for v in range(M):
                s += my[v] * tmp[v * M + x]
            iv = int(s + 0.5)
            out[y * M + x] = 0 if iv < 0 else (255 if iv > 255 else iv)
    return out


def _lin2srgb_byte(l):
    if l <= 0.0:
        return 0
    if l >= 1.0:
        return 255
    s = (l * 12.92) if l <= 0.0031308 else (1.055 * (l ** (1.0 / 2.4)) - 0.055)
    v = int(s * 255.0 + 0.5)
    return 0 if v < 0 else (255 if v > 255 else v)


def _linbox_bgr(buf, w, h, scale):
    """Gamma-correct integer-factor box on a BGR8 buffer: average in linear light.
    Output is ceil(w/scale) x ceil(h/scale); edge groups cover available pixels."""
    ow = (w + scale - 1) // scale
    oh = (h + scale - 1) // scale
    out = bytearray(ow * oh * 3)
    L = _SRGB2LIN
    for oy in range(oh):
        y0 = oy * scale
        y1 = min(y0 + scale, h)
        for ox in range(ow):
            x0 = ox * scale
            x1 = min(x0 + scale, w)
            cnt = (x1 - x0) * (y1 - y0)
            aB = aG = aR = 0.0
            for yy in range(y0, y1):
                base = (yy * w + x0) * 3
                for dx in range(x1 - x0):
                    i = base + dx * 3
                    aB += L[buf[i]]; aG += L[buf[i + 1]]; aR += L[buf[i + 2]]
            inv = 1.0 / cnt
            o = (oy * ow + ox) * 3
            out[o] = _lin2srgb_byte(aB * inv)
            out[o + 1] = _lin2srgb_byte(aG * inv)
            out[o + 2] = _lin2srgb_byte(aR * inv)
    return ow, oh, out


_MASK = [(1 << i) - 1 for i in range(33)]
_ZERO64 = [0] * 64


class _BitReader:
    """MSB-first bit reader over de-stuffed entropy bytes. Pads with 1-bits past
    the end (JPEG convention), so a slightly short tail does not crash."""
    __slots__ = ("data", "pos", "n", "bits", "nbits")

    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.n = len(data)
        self.bits = 0
        self.nbits = 0

    def _fill(self):
        while self.nbits <= 24 and self.pos < self.n:
            self.bits = (self.bits << 8) | self.data[self.pos]
            self.pos += 1
            self.nbits += 8

    def receive(self, count):
        if count == 0:
            return 0
        nbits = self.nbits
        if nbits < count:
            self._fill()
            nbits = self.nbits
            if nbits < count:
                # pad missing low bits with 1s
                pad = count - nbits
                v = (self.bits << pad) | _MASK[pad]
                self.bits = 0
                self.nbits = 0
                return v & _MASK[count]
        nbits -= count
        self.nbits = nbits
        bits = self.bits
        v = (bits >> nbits) & _MASK[count]
        self.bits = bits & _MASK[nbits]
        return v

    def decode_huff(self, tbl):
        # fast 8-bit lookahead
        if self.nbits < 16:
            self._fill()
        if self.nbits >= 8:
            look = (self.bits >> (self.nbits - 8)) & 0xFF
        elif self.nbits > 0:
            look = (self.bits << (8 - self.nbits)) & 0xFF
        else:
            look = 0
        sym = tbl.fast_sym[look]
        ln = tbl.fast_len[look]
        if ln and ln <= self.nbits:
            self.nbits -= ln
            self.bits &= _MASK[self.nbits]
            return sym
        # slow path (codes 9..16 bits, or near end-of-data where the padded
        # lookahead would otherwise over-consume). receive() pads past EOF with 1s.
        code = 0
        for length in range(1, 17):
            code = (code << 1) | self.receive(1)
            mx = tbl.maxcode[length]
            if mx >= 0 and code <= mx:
                return tbl.huffval[tbl.valptr[length] + code - tbl.mincode[length]]
        raise MalformedError("invalid Huffman code")


class _HuffTable:
    __slots__ = ("huffval", "mincode", "maxcode", "valptr", "fast_sym", "fast_len")

    def __init__(self, counts, huffval):
        if len(counts) != 16:
            raise MalformedError("Huffman table: counts must be 16 entries")
        total = sum(counts)
        if total != len(huffval):
            raise MalformedError("Huffman table: counts sum != huffval length")
        if total > 256:
            raise MalformedError("Huffman table: too many codes")
        # prefix-code validity: codes must not over-subscribe their bit length,
        # otherwise canonical code values overflow and the fast table would index
        # out of range. This is the standard libjpeg validity check.
        acc = 0
        for length in range(1, 17):
            acc = (acc << 1) + counts[length - 1]
            if acc > (1 << length):
                raise MalformedError("Huffman table: over-subscribed (invalid)")
        self.huffval = huffval
        # canonical code generation
        mincode = [0] * 17
        maxcode = [-1] * 17
        valptr = [0] * 17
        code = 0
        k = 0
        sizes = []
        for length in range(1, 17):
            for _ in range(counts[length - 1]):
                sizes.append(length)
        # build huffsize/huffcode
        huffcode = [0] * len(sizes)
        si = sizes[0] if sizes else 0
        ci = 0
        code = 0
        p = 0
        while p < len(sizes):
            while p < len(sizes) and sizes[p] == si:
                huffcode[p] = code
                code += 1
                p += 1
            code <<= 1
            si += 1
        # mincode/maxcode/valptr per length
        p = 0
        for length in range(1, 17):
            if counts[length - 1]:
                valptr[length] = p
                mincode[length] = huffcode[p]
                p += counts[length - 1]
                maxcode[length] = huffcode[p - 1]
            else:
                maxcode[length] = -1
        self.mincode = mincode
        self.maxcode = maxcode
        self.valptr = valptr
        # fast 8-bit table
        fast_sym = [0] * 256
        fast_len = [0] * 256
        p = 0
        for length in range(1, 9):
            for _ in range(counts[length - 1]):
                c = huffcode[p]
                sym = huffval[p]
                left = c << (8 - length)
                for fill in range(1 << (8 - length)):
                    fast_sym[left + fill] = sym
                    fast_len[left + fill] = length
                p += 1
            # advance p past longer codes too for huffcode indexing
        # (codes longer than 8 bits are left as fast_len 0 -> slow path)
        self.fast_sym = fast_sym
        self.fast_len = fast_len


def _extend(v, s):
    return v if v >= (1 << (s - 1)) else v - (1 << s) + 1


_I32_MIN = -2147483648
_I32_MAX = 2147483647


def _w32(v):
    """Clamp a coefficient to the signed-32-bit range used by array('i').
    On valid streams coefficients are tiny; this only bites on corrupt data,
    where producing clamped garbage is fine as long as we never crash."""
    if v > _I32_MAX:
        return _I32_MAX
    if v < _I32_MIN:
        return _I32_MIN
    return v


def _parse_dqt(data, start, length, qtables):
    o = start
    end = start + length
    while o < end:
        pq = data[o] >> 4      # precision: 0=8-bit, 1=16-bit
        tq = data[o] & 0x0F
        o += 1
        if tq > 3:
            raise MalformedError("bad DQT table id")
        if pq not in (0, 1):
            raise MalformedError("bad DQT precision")
        need = 64 if pq == 0 else 128
        if o + need > end:
            raise MalformedError("DQT table runs past segment")
        tbl = [0] * 64
        if pq == 0:
            for k in range(64):
                tbl[_ZIGZAG[k]] = data[o + k]
            o += 64
        else:
            for k in range(64):
                tbl[_ZIGZAG[k]] = (data[o + 2*k] << 8) | data[o + 2*k + 1]
            o += 128
        qtables[tq] = tbl


def _parse_sos_header(data, pstart, plen):
    """Parse + validate a scan header. Returns (comps[(cs,td,ta)], Ss, Se, Ah, Al)."""
    if plen < 1:
        raise MalformedError("SOS header too short")
    ns = data[pstart]
    if ns < 1 or ns > 4:
        raise MalformedError(f"SOS bad component count {ns}")
    if plen < 1 + ns * 2 + 3:
        raise MalformedError("SOS header runs past segment")
    o = pstart + 1
    comps = []
    for _ in range(ns):
        if (data[o + 1] >> 4) > 3 or (data[o + 1] & 0x0F) > 3:
            raise MalformedError("SOS bad table selector")
        comps.append((data[o], data[o + 1] >> 4, data[o + 1] & 0x0F))
        o += 2
    Ss = data[o]; Se = data[o + 1]; Ah = data[o + 2] >> 4; Al = data[o + 2] & 0x0F
    if Ss > 63 or Se > 63 or Ss > Se:
        raise MalformedError("SOS bad spectral selection")
    return comps, Ss, Se, Ah, Al


def _parse_dht(data, start, length, dc_tables, ac_tables):
    o = start
    end = start + length
    while o < end:
        tc = data[o] >> 4      # class: 0=DC, 1=AC
        th = data[o] & 0x0F
        o += 1
        if tc > 1 or th > 3:
            raise MalformedError("bad DHT class/id")
        if o + 16 > end:
            raise MalformedError("DHT counts run past segment")
        counts = list(data[o:o + 16])
        o += 16
        total = sum(counts)
        if o + total > end:
            raise MalformedError("DHT huffval runs past segment")
        huffval = list(data[o:o + total])
        o += total
        tbl = _HuffTable(counts, huffval)
        if tc == 0:
            dc_tables[th] = tbl
        else:
            ac_tables[th] = tbl


def _extract_entropy(data, sos_end, n, h):
    """Return (list of de-stuffed restart intervals, end_pos). Intervals are split
    at RSTn markers; byte stuffing (FF00) is removed in bulk."""
    pos = sos_end
    end = n
    k = 0
    while True:
        k += 1
        if not (k & 1023):                  # a batch of stuffed / restart bytes
            h.stress(1 + (pos - sos_end) // 65536)
        ff = data.find(b"\xff", pos)
        if ff == -1 or ff + 1 >= n:
            end = n
            break
        b = data[ff + 1]
        if b == 0x00 or (0xD0 <= b <= 0xD7):
            pos = ff + 2
            continue
        if b == 0xFF:
            pos = ff + 1
            continue
        end = ff
        break
    region = bytes(data[sos_end:end])
    parts = _re.split(rb"\xff[\xd0-\xd7]", region)
    # Amplification guard: a region saturated with RSTn markers yields
    # an enormous LIST of tiny byte-objects (tens of bytes of overhead each), far
    # exceeding the region's own size. Charge that list overhead and spend ticks
    # in proportion to the split count, so a hostile restart-marker flood trips
    # the budget instead of ballooning memory.
    h.stress(len(parts))
    h.charge(len(parts) * _core.INT_COST)
    intervals = [p.replace(b"\xff\x00", b"\xff") for p in parts]
    return intervals, end


# Point for declared_fear: pixels in ONE declared frame. Heavy-honest JPEG is
# a stitched panorama / large-format scan, ~200 Mpx; x10 -> 2e9.
_JPEG_DECLARED_POINT = 2_000_000_000


def decode_jpeg(data, limits=_core.DEFAULT, want_format=None, scale=1, gamma="off", h=None):
    """Baseline (SOF0) Huffman JPEG decode -> opaque BGR. Colour spaces: YCbCr,
    grayscale, RGB. Subsampled chroma is nearest-upsampled.

    scale and gamma are DECODER options selecting a reduced-resolution decode:

      scale=1  : full-resolution decode. gamma must be "off" (nothing is averaged).
      scale=8  : 1/8 DC fast path -- each 8x8 block becomes one pixel equal to its
                 mean (the DCT DC term IS that mean). No IDCT, ~1/64 memory, also a
                 bomb defence. gamma MUST be "off": the DC value is a naive average
                 in the gamma-encoded sample domain and cannot be made linear-light
                 (the per-sample values needed for that are never reconstructed).
      scale=2  : 1/2 reduced decode (4x4 per block).
      scale=4  : 1/4 reduced decode (2x2 per block).
        For scale 2/4, gamma is a real choice:
          gamma="off"  -> fast partial IDCT (top-left MxM coefficients only),
                          averaging in the sample domain. Cheap.
          gamma="full" -> full IDCT, colour-convert to RGB, then average in LINEAR
                          light and re-encode. Correct gamma, but no IDCT shortcut
                          (gamma correction is defined in display-RGB, not YCbCr).

    Reduced output is ceil(W/scale) x ceil(H/scale). Progressive, arithmetic,
    lossless, hierarchical, 12-bit and CMYK/YCCK raise UnsupportedError. The
    cortisol check runs on the actual buffer that will be allocated
    (the reduced one for scale>1) before allocation."""
    if scale not in (1, 2, 4, 8):
        raise UnsupportedError("JPEG scale must be 1, 2, 4 or 8")
    if gamma not in ("off", "full"):
        raise DecodeError("JPEG decode: gamma must be 'off' or 'full'")
    if gamma == "full" and scale in (1, 8):
        raise DecodeError("gamma='full' is only meaningful for scale 2 or 4")
    if not sniff_jpeg(data):
        raise MalformedError("not a JPEG (bad SOI)")
    _ensure_jpeg_tables()
    if h is None:
        h = _core.Homeostasis(limits)

    qtables = {}
    dc_tables = {}
    ac_tables = {}
    sof = None
    adobe_transform = None
    restart_interval = 0
    scan = None
    sos_end = None

    for marker, start, length, after in _iter_markers(data, limits, h):
        if marker in _SOF:
            if sof is None:
                sof = _parse_sof(data, start, length, marker)
                # fear the DECLARED frame the moment the SOF is heard --
                # before any later marker is walked and before anything it declares
                # is allocated (baseline and progressive both pass through here).
                h.declared_fear(sof["width"], sof["height"], _JPEG_DECLARED_POINT)
        elif marker == 0xDB:
            _parse_dqt(data, start, length, qtables)
        elif marker == 0xC4:
            _parse_dht(data, start, length, dc_tables, ac_tables)
        elif marker == _DRI:
            if length >= 2:
                restart_interval = (data[start] << 8) | data[start + 1]
        elif marker == _APP14:
            if length >= 12 and bytes(data[start:start + 5]) == b"Adobe":
                adobe_transform = data[start + 11]
        elif marker == _SOS:
            comps, _Ss, _Se, _Ah, _Al = _parse_sos_header(data, start, length)
            scan = comps
            sos_end = after
            break

    if sof is None:
        raise MalformedError("no SOF before SOS")
    if scan is None:
        raise MalformedError("no SOS scan header")
    if sof["family"] != "huffman-dct":
        raise UnsupportedError(f"JPEG {sof['subtype']} not supported yet")
    if sof["precision"] != 8:
        raise UnsupportedError("12-bit JPEG not supported yet")
    ncomp = sof["ncomp"]
    if ncomp not in (1, 3, 4):
        raise UnsupportedError(f"JPEG with {ncomp} components not supported")
    if sof["subtype"] == "progressive":
        return _decode_progressive(data, limits, want_format, scale, gamma, sof, h)
    if sof["subtype"] != "baseline":
        raise UnsupportedError(f"JPEG {sof['subtype']} not supported yet")

    W, H = sof["width"], sof["height"]
    if W == 0 or H == 0:
        raise UnsupportedError("deferred dimensions (DNL) not supported")
    native = "bgr8"

    # decode geometry / gating
    gamma_full_reduce = scale in (2, 4) and gamma == "full"
    store_full = scale == 1 or gamma_full_reduce          # build full 8x8 planes
    blk = 8 // scale if not store_full else 8              # samples per block axis
    if scale == 1:
        out_w, out_h = W, H
    else:
        out_w, out_h = (W + scale - 1) // scale, (H + scale - 1) // scale
    # the buffer that actually gets built: full-res for store_full, else reduced.
    if store_full:
        h.require_geometry(W, H, native)
    else:
        h.require_geometry(out_w, out_h, native)

    comp_ids = [c["id"] for c in sof["components"]]
    color_space = _colorspace(ncomp, adobe_transform, comp_ids)

    Hmax = max(c["h"] for c in sof["components"])
    Vmax = max(c["v"] for c in sof["components"])
    mcu_w = (W + 8 * Hmax - 1) // (8 * Hmax)
    mcu_h = (H + 8 * Vmax - 1) // (8 * Vmax)
    total_mcus = mcu_w * mcu_h
    blocks_per_mcu = sum(c["h"] * c["v"] for c in sof["components"])
    # charge the whole block-decode + IDCT workload up front (A): each block is a
    # bounded unit (<=64 coefficients, fixed IDCT). A huge MCU count trips here.
    h.stress(total_mcus * blocks_per_mcu)

    # component planes hold `blk` samples per block per axis (charged buffers)
    plane_w = [mcu_w * c["h"] * blk for c in sof["components"]]
    planes = [h.alloc_bytes((mcu_w * c["h"] * blk) * (mcu_h * c["v"] * blk))
              for c in sof["components"]]

    scan_plan = []
    for (cs, td, ta) in scan:
        ci = next((j for j, c in enumerate(sof["components"]) if c["id"] == cs), None)
        if ci is None:
            raise MalformedError("scan references unknown component")
        if td not in dc_tables or ta not in ac_tables:
            raise MalformedError("scan references missing Huffman table")
        scan_plan.append((ci, dc_tables[td], ac_tables[ta]))

    intervals, _ = _extract_entropy(data, sos_end, len(data), h)
    if not intervals:
        raise MalformedError("no entropy data")

    dc_only = scale == 8
    partial = scale in (2, 4) and not store_full          # gamma='off' partial IDCT
    Mmat = _IDCT_M4 if scale == 2 else (_IDCT_M2 if scale == 4 else None)

    ri = restart_interval if restart_interval > 0 else total_mcus
    interval_idx = 0
    br = _BitReader(intervals[0])
    dc_pred = [0] * ncomp
    coef = [0] * 64

    for mcu in range(total_mcus):
        if restart_interval > 0 and mcu > 0 and mcu % ri == 0:
            interval_idx += 1
            if interval_idx >= len(intervals):
                if limits.strict:
                    raise MalformedError("missing restart interval")
                break
            br = _BitReader(intervals[interval_idx])
            dc_pred = [0] * ncomp
        mx = mcu % mcu_w
        my = mcu // mcu_w
        for (ci, dctab, actab) in scan_plan:
            comp = sof["components"][ci]
            qt = qtables.get(comp["q"])
            if qt is None:
                raise MalformedError("scan uses missing quant table")
            hc, vc = comp["h"], comp["v"]
            pw = plane_w[ci]
            plane = planes[ci]
            q0 = qt[0]
            for by in range(vc):
                for bx in range(hc):
                    t = br.decode_huff(dctab)
                    if t > 15:
                        raise MalformedError("DC magnitude category out of range")
                    diff = _extend(br.receive(t), t) if t else 0
                    dc_pred[ci] += diff
                    bx0 = (mx * hc + bx) * blk
                    by0 = (my * vc + by) * blk
                    if dc_only:
                        v = int(dc_pred[ci] * q0 * 0.125 + 128.5)
                        v = 0 if v < 0 else (255 if v > 255 else v)
                        k = 1
                        while k < 64:
                            rs = br.decode_huff(actab)
                            r = rs >> 4; s = rs & 0x0F
                            if s == 0:
                                if r == 15:
                                    k += 16
                                    continue
                                break
                            k += r + 1
                            if k > 64:
                                break
                            br.receive(s)
                        plane[by0 * pw + bx0] = v
                    elif partial:
                        # only dequant/store top-left blk x blk coefficients
                        for r in range(blk):
                            for c in range(blk):
                                coef[r * 8 + c] = 0
                        coef[0] = dc_pred[ci] * q0
                        k = 1
                        while k < 64:
                            rs = br.decode_huff(actab)
                            r = rs >> 4; s = rs & 0x0F
                            if s == 0:
                                if r == 15:
                                    k += 16
                                    continue
                                break
                            k += r
                            if k >= 64:
                                break
                            pos = _ZIGZAG[k]
                            val = _extend(br.receive(s), s)
                            if (pos & 7) < blk and (pos >> 3) < blk:
                                coef[pos] = val * qt[pos]
                            k += 1
                        rblk = _idct_block_scaled(coef, blk, Mmat)
                        for yy in range(blk):
                            dst = (by0 + yy) * pw + bx0
                            src = yy * blk
                            plane[dst:dst + blk] = bytes(rblk[src:src + blk])
                    else:  # store_full: full IDCT into full plane
                        coef[:] = _ZERO64
                        coef[0] = dc_pred[ci] * q0
                        k = 1
                        while k < 64:
                            rs = br.decode_huff(actab)
                            r = rs >> 4; s = rs & 0x0F
                            if s == 0:
                                if r == 15:
                                    k += 16
                                    continue
                                break
                            k += r
                            if k >= 64:
                                break
                            pos = _ZIGZAG[k]
                            coef[pos] = _extend(br.receive(s), s) * qt[pos]
                            k += 1
                        block = _idct_block(coef)
                        for yy in range(8):
                            dst = (by0 + yy) * pw + bx0
                            src = yy * 8
                            plane[dst:dst + 8] = bytes(block[src:src + 8])

    return _assemble_output(planes, plane_w, sof, color_space, store_full,
                            out_w, out_h, W, H, Hmax, Vmax, gamma_full_reduce,
                            scale, native, want_format, h)


def _tri_row(c, n):
    """One row of samples doubled by the triangle filter, x4 scale: each output
    sample is 3 parts of its own source sample and 1 part of the neighbour on its
    side (edges repeat). `c` is a list of ints; returns 2*n ints."""
    left = [c[0]] + c[:n - 1]
    right = c[1:n] + [c[n - 1]]
    out = [0] * (2 * n)
    out[0::2] = [3 * a + b for a, b in zip(c, left)]
    out[1::2] = [3 * a + b for a, b in zip(c, right)]
    return out


def _upsample_plane(plane, pw, rh, rv, cw, ch, aw, ah, h):
    """A subsampled plane (cw x ch real samples, row stride pw) brought to aw x ah
    with the triangle filter: JFIF sites a chroma sample at the CENTRE of the
    luma samples it covers, so a full-resolution sample lies 1/4 of a chroma
    step from its own chroma sample and 3/4 from the neighbour -- weights 3:1 per
    doubled axis (bilinear interpolation between the sample centres). rh / rv
    are 1 or 2 (the doubling per axis). Returns a bytearray of aw*ah."""
    out = h.alloc_bytes(aw * ah)
    h.stress(1 + (aw * ah) // 256)                 # the whole pass, coarse
    rows = [list(plane[r * pw:r * pw + cw]) for r in range(ch)]
    if rh == 2:                                    # horizontal first, once per source row
        rows = [_tri_row(r, cw)[:aw] for r in rows]
    else:
        rows = [r[:aw] for r in rows]
    shift = (2 if rh == 2 else 0) + (2 if rv == 2 else 0)
    bias = (1 << shift) >> 1
    for y in range(ah):
        if rv == 2:
            near = y >> 1
            far = near - 1 if not (y & 1) else near + 1
            if near >= ch:
                near = ch - 1
            if far < 0:
                far = 0
            elif far >= ch:
                far = ch - 1
            vals = [(3 * u + v + bias) >> shift for u, v in zip(rows[near], rows[far])]
        else:
            vals = [(v + bias) >> shift for v in rows[y if y < ch else ch - 1]]
        o = y * aw
        out[o:o + aw] = bytes(vals)
    return out


def _assemble_output(planes, plane_w, sof, color_space, store_full, out_w, out_h,
                     W, H, Hmax, Vmax, gamma_full_reduce, scale, native, want_format, h):
    """Chroma upsample + colour convert of decoded sample planes -> BGR8. A plane
    subsampled 2:1 in either axis is upsampled with the triangle filter (centred
    chroma siting, as JFIF defines it); other ratios, and planes at most two
    samples wide, take the nearest sample.
    For store_full we convert at full resolution; gamma_full_reduce then averages
    that in linear light down to ceil(W/scale). Shared by baseline + progressive."""
    aw = W if store_full else out_w
    ah = H if store_full else out_h
    out = h.alloc_bytes(aw * ah * 3)
    if color_space == "grayscale":
        p0 = planes[0]; pw0 = plane_w[0]
        for y in range(ah):
            row = y * pw0; o = y * aw * 3
            for x in range(aw):
                v = p0[row + x]
                out[o] = v; out[o + 1] = v; out[o + 2] = v
                o += 3
    elif color_space in ("cmyk", "ycck"):
        # Adobe CMYK is stored inverted (stored value = 255*(1-ink)); YCCK applies
        # the YCbCr transform to the C,M,Y channels. Recover BGR approximately
        # (exact CMYK->sRGB needs an ICC profile we do not carry).
        hc = [c["h"] for c in sof["components"]]
        vc = [c["v"] for c in sof["components"]]
        pw = plane_w; p = planes
        is_ycck = color_space == "ycck"
        CRR, CBB, CBG, CRG = _CRR, _CBB, _CBG_FX, _CRG_FX
        CL = _YCC_CLAMP
        for y in range(ah):
            o = y * aw * 3
            ys = [(y * vc[i]) // Vmax for i in range(4)]
            r0 = [ys[i] * pw[i] for i in range(4)]
            for x in range(aw):
                c0 = p[0][r0[0] + (x * hc[0]) // Hmax]
                c1 = p[1][r0[1] + (x * hc[1]) // Hmax]
                c2 = p[2][r0[2] + (x * hc[2]) // Hmax]
                K = p[3][r0[3] + (x * hc[3]) // Hmax]
                if is_ycck:
                    Y = c0 + 256
                    C = CL[Y + CRR[c2]]
                    M = CL[Y + ((CBG[c1] + CRG[c2] + 32768) >> 16)]
                    Yc = CL[Y + CBB[c1]]
                else:
                    C = c0; M = c1; Yc = c2
                # inverted-CMYK -> RGB: channel = stored_colour * stored_K / 255
                out[o] = Yc * K // 255; out[o + 1] = M * K // 255; out[o + 2] = C * K // 255
                o += 3
    else:
        hc = [c["h"] for c in sof["components"]]
        vc = [c["v"] for c in sof["components"]]
        pw = plane_w; p = planes
        is_rgb = color_space == "rgb"
        p0, p1, p2 = p[0], p[1], p[2]
        pw0, pw1, pw2 = pw[0], pw[1], pw[2]
        no_sub = (hc[0] == Hmax and hc[1] == Hmax and hc[2] == Hmax and
                  vc[0] == Vmax and vc[1] == Vmax and vc[2] == Vmax)
        if not no_sub and all(Hmax in (c, 2 * c) and Vmax in (v, 2 * v)
                              for c, v in zip(hc, vc)) and \
                all(-(-aw * c // Hmax) > 2 for c in hc):
            # 2:1 subsampling (4:2:0, 4:2:2, 4:4:0): triangle-filter every
            # subsampled plane to full size, then convert as if not subsampled.
            # A plane only 1-2 samples wide has no neighbour to weigh and keeps
            # the nearest sample (as libjpeg does: the same pixels as Pillow).
            p = list(p); pw = list(pw)
            for i in range(3):
                rh, rv = Hmax // hc[i], Vmax // vc[i]
                if rh == 1 and rv == 1:
                    continue
                cw = min(-(-aw // rh), pw[i])
                ch = min(-(-ah // rv), len(p[i]) // pw[i])
                p[i] = _upsample_plane(p[i], pw[i], rh, rv, cw, ch, aw, ah, h)
                pw[i] = aw
            p0, p1, p2 = p[0], p[1], p[2]
            pw0, pw1, pw2 = pw[0], pw[1], pw[2]
            no_sub = True
        if not no_sub:
            # precompute per-component column index (avoids a // per pixel)
            cx0 = [(x * hc[0]) // Hmax for x in range(aw)]
            cx1 = [(x * hc[1]) // Hmax for x in range(aw)]
            cx2 = [(x * hc[2]) // Hmax for x in range(aw)]
        if is_rgb:
            for y in range(ah):
                o = y * aw * 3
                if no_sub:
                    b0 = y * pw0; b1 = y * pw1; b2 = y * pw2
                    for x in range(aw):
                        out[o] = p2[b2 + x]; out[o + 1] = p1[b1 + x]; out[o + 2] = p0[b0 + x]
                        o += 3
                else:
                    b0 = ((y * vc[0]) // Vmax) * pw0
                    b1 = ((y * vc[1]) // Vmax) * pw1
                    b2 = ((y * vc[2]) // Vmax) * pw2
                    for x in range(aw):
                        out[o] = p2[b2 + cx2[x]]; out[o + 1] = p1[b1 + cx1[x]]
                        out[o + 2] = p0[b0 + cx0[x]]; o += 3
        else:
            CRR, CBB, CBG, CRG = _CRR, _CBB, _CBG_FX, _CRG_FX
            CL = _YCC_CLAMP
            for y in range(ah):
                o = y * aw * 3
                if no_sub:
                    b0 = y * pw0; b1 = y * pw1; b2 = y * pw2
                    for x in range(aw):
                        Y = p0[b0 + x] + 256
                        cb = p1[b1 + x]; cr = p2[b2 + x]
                        out[o] = CL[Y + CBB[cb]]
                        out[o + 1] = CL[Y + ((CBG[cb] + CRG[cr] + 32768) >> 16)]
                        out[o + 2] = CL[Y + CRR[cr]]
                        o += 3
                else:
                    b0 = ((y * vc[0]) // Vmax) * pw0
                    b1 = ((y * vc[1]) // Vmax) * pw1
                    b2 = ((y * vc[2]) // Vmax) * pw2
                    for x in range(aw):
                        Y = p0[b0 + cx0[x]] + 256
                        cb = p1[b1 + cx1[x]]; cr = p2[b2 + cx2[x]]
                        out[o] = CL[Y + CBB[cb]]
                        out[o + 1] = CL[Y + ((CBG[cb] + CRG[cr] + 32768) >> 16)]
                        out[o + 2] = CL[Y + CRR[cr]]
                        o += 3

    if gamma_full_reduce:
        ow, oh, out = _linbox_bgr(out, W, H, scale)
        img = (ow, oh, native, out)
    else:
        img = (aw, ah, native, out)

    if want_format is not None and want_format != native:
        return _core._convert_raw(img, want_format, h)
    return img


# --------------------------------------------------------------------------
# progressive (SOF2) decode
# --------------------------------------------------------------------------

def _ac_first(br, cf, off, Ss, Se, Al, actab, eobrun):
    """Progressive AC first scan for one block. Returns updated eobrun."""
    if eobrun > 0:
        return eobrun - 1
    k = Ss
    while k <= Se:
        rs = br.decode_huff(actab)
        r = rs >> 4
        s = rs & 0x0F
        if s == 0:
            if r != 15:
                eobrun = (1 << r) - 1
                if r:
                    eobrun += br.receive(r)
                return eobrun
            k += 16
        else:
            k += r
            if k > Se:
                break
            cf[off + k] = _extend(br.receive(s), s) << Al
            k += 1
    return 0


def _ac_refine(br, cf, off, Ss, Se, Al, actab, eobrun):
    """Progressive AC refinement scan for one block. Returns updated eobrun."""
    p1 = 1 << Al
    m1 = (-1) << Al
    k = Ss
    if eobrun == 0:
        while k <= Se:
            rs = br.decode_huff(actab)
            r = rs >> 4
            s = rs & 0x0F
            if s == 0:
                if r != 15:
                    eobrun = (1 << r)
                    if r:
                        eobrun += br.receive(r)
                    break
                # r == 15: ZRL -> skip 16 zero coefficients (handled below)
            else:
                s = p1 if br.receive(1) else m1
            # advance over coefficients: refine nonzeros, count r zeros
            while k <= Se:
                idx = off + k
                c = cf[idx]
                if c != 0:
                    if br.receive(1) and (c & p1) == 0:
                        cf[idx] = _w32(c + (p1 if c > 0 else m1))
                else:
                    if r == 0:
                        break
                    r -= 1
                k += 1
            if s:
                cf[off + k] = s
            k += 1
    if eobrun > 0:
        while k <= Se:
            idx = off + k
            c = cf[idx]
            if c != 0:
                if br.receive(1) and (c & p1) == 0:
                    cf[idx] = _w32(c + (p1 if c > 0 else m1))
            k += 1
        eobrun -= 1
    return eobrun


def _decode_scan(intervals, scomps, Ss, Se, Ah, Al, coefs, sof, bw_mcu,
                 cw_blocks, ch_blocks, mcu_w, mcu_h, ri_val, dc_tables,
                 ac_tables, ncomp, steps, limits):
    interleaved = len(scomps) > 1
    for (ci, td, ta) in scomps:
        if Ss == 0 and td not in dc_tables:
            raise MalformedError("progressive: scan references missing DC table")
        if Ss > 0 and ta not in ac_tables:
            raise MalformedError("progressive: scan references missing AC table")
    if interleaved:
        nunits = mcu_w * mcu_h
    else:
        ci0 = scomps[0][0]
        nunits = cw_blocks[ci0] * ch_blocks[ci0]
    steps.spend(nunits)
    ri = ri_val if ri_val > 0 else nunits
    interval_idx = 0
    if not intervals:
        return
    br = _BitReader(intervals[0])
    pred = [0] * ncomp
    eobrun = 0
    for unit in range(nunits):
        if ri_val > 0 and unit > 0 and unit % ri == 0:
            interval_idx += 1
            if interval_idx >= len(intervals):
                if limits.strict:
                    raise MalformedError("progressive: missing restart interval")
                return
            br = _BitReader(intervals[interval_idx])
            pred = [0] * ncomp
            eobrun = 0
        if interleaved:
            mx = unit % mcu_w
            my = unit // mcu_w
            for (ci, td, ta) in scomps:
                comp = sof["components"][ci]
                hc = comp["h"]; vc = comp["v"]; pw = bw_mcu[ci]
                cf = coefs[ci]
                for by in range(vc):
                    for bx in range(hc):
                        off = (((my * vc + by) * pw) + (mx * hc + bx)) * 64
                        if Ah == 0:
                            t = br.decode_huff(dc_tables[td])
                            if t > 15:
                                raise MalformedError("DC category out of range")
                            diff = _extend(br.receive(t), t) if t else 0
                            pred[ci] = _w32(pred[ci] + diff)
                            cf[off] = _w32(pred[ci] << Al)
                        else:
                            if br.receive(1):
                                cf[off] |= (1 << Al)
        else:
            ci, td, ta = scomps[0]
            bw = cw_blocks[ci]
            pw = bw_mcu[ci]
            off = (((unit // bw) * pw) + (unit % bw)) * 64
            cf = coefs[ci]
            if Ss == 0:
                if Ah == 0:
                    t = br.decode_huff(dc_tables[td])
                    if t > 15:
                        raise MalformedError("DC category out of range")
                    diff = _extend(br.receive(t), t) if t else 0
                    pred[ci] = _w32(pred[ci] + diff)
                    cf[off] = _w32(pred[ci] << Al)
                else:
                    if br.receive(1):
                        cf[off] |= (1 << Al)
            else:
                actab = ac_tables[ta]
                if Ah == 0:
                    eobrun = _ac_first(br, cf, off, Ss, Se, Al, actab, eobrun)
                else:
                    eobrun = _ac_refine(br, cf, off, Ss, Se, Al, actab, eobrun)


def _decode_progressive(data, limits, want_format, scale, gamma, sof, h=None):
    _ensure_jpeg_tables()
    if h is None:
        h = _core.Homeostasis(limits)
    ncomp = sof["ncomp"]
    W, H = sof["width"], sof["height"]
    if W == 0 or H == 0:
        raise UnsupportedError("deferred dimensions (DNL) not supported")
    native = "bgr8"
    gamma_full_reduce = scale in (2, 4) and gamma == "full"
    store_full = scale == 1 or gamma_full_reduce
    blk = 8 // scale if not store_full else 8
    if scale == 1:
        out_w, out_h = W, H
    else:
        out_w, out_h = (W + scale - 1) // scale, (H + scale - 1) // scale
    if store_full:
        h.require_geometry(W, H, native)
    else:
        h.require_geometry(out_w, out_h, native)

    Hmax = max(c["h"] for c in sof["components"])
    Vmax = max(c["v"] for c in sof["components"])
    mcu_w = (W + 8 * Hmax - 1) // (8 * Hmax)
    mcu_h = (H + 8 * Vmax - 1) // (8 * Vmax)
    bw_mcu = [mcu_w * c["h"] for c in sof["components"]]      # padded (interleaved)
    bh_mcu = [mcu_h * c["v"] for c in sof["components"]]
    cw_blocks = [(W * c["h"] + 8 * Hmax - 1) // (8 * Hmax) for c in sof["components"]]
    ch_blocks = [(H * c["v"] + 8 * Vmax - 1) // (8 * Vmax) for c in sof["components"]]

    total_coef = sum(bw_mcu[i] * bh_mcu[i] * 64 for i in range(ncomp))
    # the coefficient buffers live for the whole (multi-scan) decode; charge them
    # once via the charged int32 allocator.
    coefs = [h.alloc_ints32(bw_mcu[i] * bh_mcu[i] * 64) for i in range(ncomp)]

    qtables = {}
    dc_tables = {}
    ac_tables = {}
    restart_interval = 0
    adobe_transform = None
    n = len(data)
    i = 2
    count = 0
    while i < n:
        h.stress(1)
        h.fear_total("jpeg_markers", 1, _JPEG_MARKER_POINT)
        if data[i] != 0xFF:
            raise MalformedError("progressive: expected marker prefix")
        i = _skip_fill(data, i, n, h)
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker == _EOI:
            break
        if marker == _TEM or (_RST0 <= marker <= _RST7):
            continue
        if marker == 0x00:
            raise MalformedError("progressive: stray 0xFF00")
        if i + 2 > n:
            raise MalformedError("progressive: truncated segment length")
        seg = (data[i] << 8) | data[i + 1]
        if seg < 2:
            raise MalformedError("progressive: bad segment length")
        pstart = i + 2
        plen = seg - 2
        if pstart + plen > n:
            raise MalformedError("progressive: segment past end")
        count += 1
        if marker == 0xDB:
            _parse_dqt(data, pstart, plen, qtables)
        elif marker == 0xC4:
            _parse_dht(data, pstart, plen, dc_tables, ac_tables)
        elif marker == _DRI:
            if plen >= 2:
                restart_interval = (data[pstart] << 8) | data[pstart + 1]
        elif marker == _APP14:
            if plen >= 12 and bytes(data[pstart:pstart + 5]) == b"Adobe":
                adobe_transform = data[pstart + 11]
        elif marker == _SOS:
            raw, Ss, Se, Ah, Al = _parse_sos_header(data, pstart, plen)
            scomps = []
            for (cs, td, ta) in raw:
                ci = next((j for j, c in enumerate(sof["components"])
                           if c["id"] == cs), None)
                if ci is None:
                    raise MalformedError("progressive: scan unknown component")
                scomps.append((ci, td, ta))
            sos_end = pstart + plen
            # each scan's entropy region + interval list is transient: scope it so
            # the memory is released before the next scan (the coefficient buffers,
            # allocated once above, persist across scans and are NOT in this scope).
            with h.scope():
                intervals, entropy_end = _extract_entropy(data, sos_end, n, h)
                _decode_scan(intervals, scomps, Ss, Se, Ah, Al, coefs, sof, bw_mcu,
                             cw_blocks, ch_blocks, mcu_w, mcu_h, restart_interval,
                             dc_tables, ac_tables, ncomp, h, limits)
            i = entropy_end
            continue
        i = pstart + plen

    comp_ids = [c["id"] for c in sof["components"]]
    color_space = _colorspace(ncomp, adobe_transform, comp_ids)

    dc_only = scale == 8
    partial = scale in (2, 4) and not store_full
    Mmat = _IDCT_M4 if scale == 2 else (_IDCT_M2 if scale == 4 else None)

    plane_w = [bw_mcu[i2] * blk for i2 in range(ncomp)]
    planes = [h.alloc_bytes((bw_mcu[i2] * blk) * (bh_mcu[i2] * blk)) for i2 in range(ncomp)]
    coef = [0] * 64
    for ci in range(ncomp):
        comp = sof["components"][ci]
        qt = qtables.get(comp["q"])
        if qt is None:
            raise MalformedError("progressive: missing quant table")
        bw = bw_mcu[ci]; bh = bh_mcu[ci]
        cf = coefs[ci]; pw = plane_w[ci]; plane = planes[ci]
        q0 = qt[0]
        for byb in range(bh):
            for bxb in range(bw):
                boff = (byb * bw + bxb) * 64
                bx0 = bxb * blk; by0 = byb * blk
                if dc_only:
                    v = int(cf[boff] * q0 * 0.125 + 128.5)
                    plane[by0 * pw + bx0] = 0 if v < 0 else (255 if v > 255 else v)
                elif partial:
                    for r in range(blk):
                        for c in range(blk):
                            coef[r * 8 + c] = 0
                    coef[0] = cf[boff] * q0
                    for k in range(1, 64):
                        pos = _ZIGZAG[k]
                        if (pos & 7) < blk and (pos >> 3) < blk:
                            coef[pos] = cf[boff + k] * qt[pos]
                    rblk = _idct_block_scaled(coef, blk, Mmat)
                    for yy in range(blk):
                        dst = (by0 + yy) * pw + bx0
                        src = yy * blk
                        plane[dst:dst + blk] = bytes(rblk[src:src + blk])
                else:
                    coef[:] = _ZERO64
                    coef[0] = cf[boff] * q0
                    for k in range(1, 64):
                        pos = _ZIGZAG[k]
                        coef[pos] = cf[boff + k] * qt[pos]
                    block = _idct_block(coef)
                    for yy in range(8):
                        dst = (by0 + yy) * pw + bx0
                        src = yy * 8
                        plane[dst:dst + 8] = bytes(block[src:src + 8])

    return _assemble_output(planes, plane_w, sof, color_space, store_full,
                            out_w, out_h, W, H, Hmax, Vmax, gamma_full_reduce,
                            scale, native, want_format, h)


class JpegDecoder(_core.Decoder):
    fmt = "jpeg"
    supports_scale_gamma = True                # scale (1|2|4|8) + gamma are JPEG-only

    @classmethod
    def sniff(cls, data):
        return sniff_jpeg(data)

    def probe(self, data, limits, org=None):
        org = armed(org, limits)   # the task's organism, born only if none
        org.stress(1)              # being asked costs
        return probe_jpeg(data, limits, org)

    def decode_raw(self, data, limits, want_format, org, scale=1, gamma="off"):
        return decode_jpeg(data, limits, want_format, scale, gamma, h=org)
