# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ASCII pipeline: reusable image filters (3x3 convolution, Sobel, binarize) and
an image->ASCII renderer. Vegetative arming is real but light here -- the input
is an already-decoded, size-known bitmap, so there is no decompression bomb; the
danger is only work volume (pixels x kernel, cells x alphabet), charged by
formula. FIXED small kernels only (no arbitrary NxN -- that is the
feConvolveMatrix bomb we refused in SVG).

All the heavy pixel reduction is done ONCE up front by the integrating
(area-average, gamma-correct) SWAR downscale from _resize, so every filter below
runs on a small working buffer regardless of how large the input was.
"""
import math
import array as _array

from ._core import (
    armed, need_organism,
    Homeostasis, Limits, MalformedError, UnsupportedError, _ensure_format,
    bytes_per_pixel, format_channels, format_bits, format_kind, has_alpha, output_bytes,
)
from ._resize import _downscale_raw
from ._paint import Canvas, Graphics
from ._effects import Effect
from ._parallel import parallel_conv3, parallel_sobel_mag, get_parallel_config

# Density ramp, LEAST ink -> MOST ink. A bright (white) pixel shows the lightest
# glyph (space), a dark (black) pixel the densest (@) -- reads like the image on
# a light background. Override via `ramp=`; flip via `invert=`.
_RAMP_DEFAULT = " .:-=+*#%@"
_CHAR_ASPECT = 2.0                 # a terminal cell is ~1:2 (width:height)
_ASCII_COLS_POINT = 10_000         # honest 80-300 cols, heavy ~1000 -> x10; feared past


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------
def _img_tuple(img):
    """Canvas / Frame / (w,h,fmt,data) -> (w,h,fmt,data)."""
    if isinstance(img, tuple) and len(img) == 4:
        return img
    return (img.width, img.height, img.pixel_format, img.data)


def _org(org):
    return org if org is not None else Homeostasis(Limits())


def _gray_of(img_tuple, org):
    """Convert to a gray8 (w, h, bytes) working buffer."""
    w, h, fmt, data = img_tuple
    if fmt == "gray8":
        return w, h, bytes(data)
    _, _, _, g = _ensure_format((w, h, fmt, data), "gray8", org)
    return w, h, bytes(g)


# --------------------------------------------------------------------------
# 1. fixed 3x3 convolution + Sobel
# --------------------------------------------------------------------------
def _resolve_div(kernel, scale):
    """Divisor for convolution normalisation: scale=None -> the kernel's
    coefficient SUM, but a ZERO sum (edge-detect kernels sum to exactly 0) means
    'no normalisation' -> divide by 1, never by 0. An explicit scale is used
    verbatim (0 rejected)."""
    if scale is None:
        s = 0.0
        for c in kernel:
            s += c
        return s if s != 0 else 1.0
    if scale == 0:
        raise MalformedError("convolve: scale must be non-zero (use None to auto-normalise)")
    return float(scale)


def _conv3_fmt(buf, w, h, fmt, k, div, offset, org):
    """3x3 convolution that PRESERVES FORMAT. Every colour channel is
    convolved independently; an alpha channel is COPIED as-is, never convolved
    (convolving straight-alpha pulls colour out of fully-transparent
    pixels and grows halos of a colour not visually there). Result per sample =
    clamp(sum/div + offset). Fixed 3x3 -> bounded work (anti-bomb).

    Serotonin is charged COLOUR-AWARE (1 + w*h*channels): a bgra8 convolution is 4x
    the work of gray and costs 4x the fear."""
    ch = format_channels(fmt)
    bits = format_bits(fmt)
    kind = format_kind(fmt)
    org.stress(1 + w * h * ch)
    k0, k1, k2, k3, k4, k5, k6, k7, k8 = k
    inv = 1.0 / div
    alpha_idx = (ch - 1) if has_alpha(fmt) else -1
    stride = w * ch

    if bits == 8 and kind == "uint":
        src = buf
        out = bytearray(buf)                     # copy: alpha (and skipped) survive
        for c in range(ch):
            if c == alpha_idx:
                continue
            for y in range(h):
                r0 = (y - 1 if y > 0 else 0) * stride
                r1 = y * stride
                r2 = (y + 1 if y < h - 1 else h - 1) * stride
                for x in range(w):
                    xm = (x - 1 if x > 0 else 0) * ch + c
                    xc = x * ch + c
                    xp = (x + 1 if x < w - 1 else w - 1) * ch + c
                    s = (k0 * src[r0 + xm] + k1 * src[r0 + xc] + k2 * src[r0 + xp]
                         + k3 * src[r1 + xm] + k4 * src[r1 + xc] + k5 * src[r1 + xp]
                         + k6 * src[r2 + xm] + k7 * src[r2 + xc] + k8 * src[r2 + xp])
                    v = int(s * inv + offset)
                    out[r1 + xc] = 0 if v < 0 else (255 if v > 255 else v)
        return bytes(out)

    # 16-bit unsigned and 32-bit float share the structure via array views.
    if kind == "float":
        src = _array.array("f"); src.frombytes(bytes(buf))
        out = _array.array("f", src)
        lo, hi, is_float = 0.0, 1.0, True
    else:
        src = _array.array("H"); src.frombytes(bytes(buf))
        out = _array.array("H", src)
        lo, hi, is_float = 0, 65535, False
    for c in range(ch):
        if c == alpha_idx:
            continue
        for y in range(h):
            r0 = (y - 1 if y > 0 else 0) * stride
            r1 = y * stride
            r2 = (y + 1 if y < h - 1 else h - 1) * stride
            for x in range(w):
                xm = (x - 1 if x > 0 else 0) * ch + c
                xc = x * ch + c
                xp = (x + 1 if x < w - 1 else w - 1) * ch + c
                s = (k0 * src[r0 + xm] + k1 * src[r0 + xc] + k2 * src[r0 + xp]
                     + k3 * src[r1 + xm] + k4 * src[r1 + xc] + k5 * src[r1 + xp]
                     + k6 * src[r2 + xm] + k7 * src[r2 + xc] + k8 * src[r2 + xp])
                v = s * inv + offset
                if not is_float:
                    v = int(v)
                out[r1 + xc] = lo if v < lo else (hi if v > hi else v)
    return out.tobytes()


def _box_blur(buf, w, h, fmt, radius, org):
    """Separable box blur via RUNNING SUMS -- O(w*h*channels) INDEPENDENT of radius
    (each step is one add + one subtract), so a huge radius is not a bomb (that is
    why box, not gaussian: a gaussian kernel does not collapse to a running sum and
    radius stays a work multiplier). Alpha copied, not blurred. Format preserved.

    Radius gate (from MEANING, not a magic number): a radius wider than the image is
    meaningless -- the window already covers everything -- so it is CLAMPED to the
    image size for the actual work, and the meaningless EXCESS is charged as serotonin
    so a probing radius (blur(mark_8x8, 100000)) drains the organism and burns out
    instead of silently collapsing to a flat tile."""
    ch = format_channels(fmt)
    bits = format_bits(fmt)
    kind = format_kind(fmt)
    mx = max(w, h)
    r = radius if (radius and radius > 0) else 0
    # work (running sums, radius-free) + bite for the meaningless excess
    org.stress(1 + w * h * ch + max(0, r - mx))
    r = r if r < mx else mx                       # clamp window to image size
    if r == 0:
        return bytes(buf)
    alpha_idx = (ch - 1) if has_alpha(fmt) else -1

    if bits == 8 and kind == "uint":
        src = buf
        def rnd(acc, cnt):
            return (acc + cnt // 2) // cnt
        pack = bytes
        tmp = bytearray(buf)
    elif kind == "float":
        a = _array.array("f"); a.frombytes(bytes(buf))
        src = a
        def rnd(acc, cnt):
            return acc / cnt
        pack = lambda o: _array.array("f", o).tobytes()
        tmp = _array.array("f", a)
    else:
        a = _array.array("H"); a.frombytes(bytes(buf))
        src = a
        def rnd(acc, cnt):
            return (acc + cnt // 2) // cnt
        pack = lambda o: _array.array("H", o).tobytes()
        tmp = _array.array("H", a)

    row = w * ch
    # horizontal pass: src -> tmp (alpha rows already carried by the copy)
    for c in range(ch):
        if c == alpha_idx:
            continue
        for y in range(h):
            base = y * row + c
            hi = r if r < w - 1 else w - 1
            acc = 0
            for x in range(hi + 1):
                acc += src[base + x * ch]
            cnt = hi + 1
            for x in range(w):
                tmp[base + x * ch] = rnd(acc, cnt)
                add = x + 1 + r
                rem = x - r
                if add < w:
                    acc += src[base + add * ch]; cnt += 1
                if rem >= 0:
                    acc -= src[base + rem * ch]; cnt -= 1
    # vertical pass: tmp -> out
    out = bytearray(tmp) if (bits == 8 and kind == "uint") else _array.array(
        "f" if kind == "float" else "H", tmp)
    for c in range(ch):
        if c == alpha_idx:
            continue
        for x in range(w):
            base = x * ch + c
            hi = r if r < h - 1 else h - 1
            acc = 0
            for y in range(hi + 1):
                acc += tmp[base + y * row]
            cnt = hi + 1
            for y in range(h):
                out[base + y * row] = rnd(acc, cnt)
                add = y + 1 + r
                rem = y - r
                if add < h:
                    acc += tmp[base + add * row]; cnt += 1
                if rem >= 0:
                    acc -= tmp[base + rem * row]; cnt -= 1
    return pack(out)


def _conv3(gray, w, h, k, org):
    """3x3 convolution on a gray8 buffer, clamped edges. `k` is 9 numbers. Result
    is clamped to 0..255. Fixed 3x3 only -> bounded work."""
    org.stress(1 + w * h)                       # per output pixel (kernel is const)
    k0, k1, k2, k3, k4, k5, k6, k7, k8 = k
    out = bytearray(w * h)
    for y in range(h):
        r0 = (y - 1 if y > 0 else 0) * w
        r1 = y * w
        r2 = (y + 1 if y < h - 1 else h - 1) * w
        o = y * w
        for x in range(w):
            xm = x - 1 if x > 0 else 0
            xp = x + 1 if x < w - 1 else w - 1
            s = (k0 * gray[r0 + xm] + k1 * gray[r0 + x] + k2 * gray[r0 + xp]
                 + k3 * gray[r1 + xm] + k4 * gray[r1 + x] + k5 * gray[r1 + xp]
                 + k6 * gray[r2 + xm] + k7 * gray[r2 + x] + k8 * gray[r2 + xp])
            v = int(s)
            out[o + x] = 0 if v < 0 else (255 if v > 255 else v)
    return bytes(out)


_ISQRT = math.isqrt


def _sobel(gray, w, h, org):
    """Sobel on a gray8 buffer -> (magnitude bytes, direction bytes). Direction is
    quantised 0..3 = (-, /, |, \\) where there is an edge, else 255 (flat)."""
    org.stress(1 + w * h)                       # two fixed kernels per pixel
    mag = bytearray(w * h)
    drc = bytearray(w * h)
    for y in range(h):
        r0 = (y - 1 if y > 0 else 0) * w
        r1 = y * w
        r2 = (y + 1 if y < h - 1 else h - 1) * w
        o = y * w
        for x in range(w):
            xm = x - 1 if x > 0 else 0
            xp = x + 1 if x < w - 1 else w - 1
            a = gray[r0 + xm]; b = gray[r0 + x]; c = gray[r0 + xp]
            d = gray[r1 + xm]; f = gray[r1 + xp]
            g = gray[r2 + xm]; hh = gray[r2 + x]; i = gray[r2 + xp]
            gx = (c + 2 * f + i) - (a + 2 * d + g)
            gy = (g + 2 * hh + i) - (a + 2 * b + c)
            m = _ISQRT(gx * gx + gy * gy)
            mag[o + x] = 255 if m > 255 else m
            # quantise orientation of the EDGE (perpendicular to gradient)
            ax = gx if gx >= 0 else -gx
            ay = gy if gy >= 0 else -gy
            if ax * 5 < ay * 2 and ay * 5 < ax * 2:
                drc[o + x] = 255                # too weak / ambiguous
            elif ay <= ax * 2 // 5:
                drc[o + x] = 2                   # gradient horizontal -> edge |
            elif ax <= ay * 2 // 5:
                drc[o + x] = 0                   # gradient vertical -> edge -
            elif (gx > 0) == (gy > 0):
                drc[o + x] = 1                   # gradient same sign -> edge /
            else:
                drc[o + x] = 3                   # gradient opposite sign -> edge \
    return bytes(mag), bytes(drc)


# --------------------------------------------------------------------------
# 2. binarization (Otsu by default) via a bytes.translate LUT
# --------------------------------------------------------------------------
def _otsu_threshold(gray, org):
    """Otsu threshold from the gray8 histogram."""
    hist = [0] * 256
    for v in gray:
        hist[v] += 1
    total = len(gray)
    sum_all = 0
    for i in range(256):
        sum_all += i * hist[i]
    sumB = 0.0
    wB = 0
    maxvar = -1.0
    thr = 128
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
            maxvar = var
            thr = i
    return thr


def _binarize(gray, w, h, threshold, invert, org):
    """gray8 -> gray8 0/255. Otsu when threshold is None. The 0/255 mapping is a
    256-entry LUT applied with bytes.translate (whole buffer at C speed)."""
    org.stress(1 + (w * h) // 8)
    if threshold is None:
        threshold = _otsu_threshold(gray, org)
    lo, hi = (255, 0) if invert else (0, 255)
    table = bytes(hi if i > threshold else lo for i in range(256))
    return gray.translate(table)


# --------------------------------------------------------------------------
# integrating reduce to the working grid (fast SWAR, then exact area-average)
# --------------------------------------------------------------------------
def _grid_dims(w, h, cols, aspect, org):
    org.strangeness(cols, _ASCII_COLS_POINT)   # before int(): NaN/inf/huge die here
    cols = int(cols)
    if cols < 1:
        cols = 1
    ca = _CHAR_ASPECT if aspect else 1.0
    rows = int(round(h * cols / (w * ca))) if w > 0 else 1
    if rows < 1:
        rows = 1
    return cols, rows


def _prepare_gray(img_tuple, tw, th, org):
    """Integrating downscale of the input to a gray8 buffer of exactly tw x th."""
    w, h, fmt, data = img_tuple
    org.stress(1 + (w * h) // 4096)             # we read the whole input
    # fast, gamma-correct pre-reduce so the exact resample runs on a small buffer
    red, _n = _downscale_raw((w, h, fmt, bytes(data)), tw * th * 16,
                             max_width=tw * 3, max_height=th * 3,
                             gamma="full", bleed="on")
    rw, rh, rfmt, rdata = red
    gw, gh, gray = _gray_of((rw, rh, rfmt, rdata), org)
    return _area_avg(gray, gw, gh, tw, th, org)


def _area_avg(gray, w, h, tw, th, org):
    """Area-average gray8 (w,h) -> (tw,th). Spans are clamped per output pixel so
    both down- and up-scaling stay in bounds (>=1 source px per cell)."""
    org.stress(1 + tw * th)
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
            s = 0
            cnt = 0
            for yy in range(y0, y1):
                base = yy * w
                for xx in range(x0, x1):
                    s += gray[base + xx]
                    cnt += 1
            out[di] = (s // cnt) if cnt else gray[y0 * w + x0]
            di += 1
    return bytes(out)


# --------------------------------------------------------------------------
# public filters (Canvas in -> gray8 Canvas out)
# --------------------------------------------------------------------------
class ConvolveEffect(Effect):
    """Fixed 3x3 convolution core on a gray8 buffer. Subclasses supply the run.
    Work is bounded by the output area (the 3x3 window is the anti-bomb: no
    attacker-chosen kernel size, see _ascii convolve docstring)."""

    def _run(self, img_tuple, org, parallel=None):  # (w,h,fmt,data) -> bytes
        raise NotImplementedError

    def _output_format(self, src_fmt):
        """Format of the produced Canvas. Default gray8 (Sobel, gray convolves);
        Convolve overrides to preserve the source format."""
        return "gray8"

    def apply(self, img, org=None, parallel=None):
        org = _org(org)
        w, h, fmt, data = _img_tuple(img)
        out_fmt = self._output_format(fmt)
        # net-zero (shared-organism discipline): charge the produced buffer as cortisol
        # and release on scope exit. NOTE: no serial gray conversion here -- workers
        # process their own strip (a serial pre-pass would cap speedup by Amdahl); the
        # serial path (N<=1) does the whole buffer inside _run.
        with org.scope():
            org.charge(output_bytes(w, h, out_fmt))
            return Canvas(w, h, out_fmt, self._run((w, h, fmt, data), org, parallel), homeostasis=org)


class Convolve(ConvolveEffect):
    """Public face: an arbitrary 3x3 kernel (9 numbers, row-major), format-preserving
    and normalised. scale=None divides by the kernel sum (zero sum -> divide by 1);
    offset is added after; alpha is copied, not convolved."""

    def __init__(self, kernel, scale=None, offset=0):
        if len(kernel) != 9:
            raise MalformedError("convolve: kernel must be exactly 3x3 (9 numbers)")
        self.kernel = tuple(kernel)
        self.div = _resolve_div(self.kernel, scale)
        self.offset = offset

    def _output_format(self, src_fmt):
        return src_fmt                      # colour in -> colour out; gray in -> gray out

    def _run(self, img_tuple, org, parallel=None):
        w, h, fmt, data = img_tuple
        return parallel_conv3(data, w, h, fmt, self.kernel, self.div, self.offset,
                              org, parallel)


class Sobel(ConvolveEffect):
    """Sobel edge magnitude (the direction map is computed too, but the effect
    surfaces only the magnitude; to_ascii uses the raw _sobel for direction)."""

    def _run(self, img_tuple, org, parallel=None):
        w, h, fmt, data = img_tuple
        # gray plane + gradient buffers live beside the output (measured ~5
        # bytes/px at peak, ~2 charged below) -- coarse top-up, released on exit.
        with org.scope():
            org.charge(4 * w * h)
            return parallel_sobel_mag(data, w, h, fmt, org, parallel)


class Binarize(Effect):
    """Threshold to gray8 0/255. Otsu adaptive threshold when threshold is None."""

    def __init__(self, threshold=None, invert=False):
        self.threshold = threshold
        self.invert = invert

    def apply(self, img, org=None):
        org = _org(org)
        iw, ih = _img_tuple(img)[:2]
        # the gray plane, the Otsu histogram pass and the mapped copy live
        # together (measured ~4 bytes/px) -- coarse, released on exit
        with org.scope():
            org.charge(4 * iw * ih)
            w, h, gray = _gray_of(_img_tuple(img), org)
            return Canvas(w, h, "gray8",
                          _binarize(gray, w, h, self.threshold, self.invert, org),
                          homeostasis=org)


def blur(img, radius, org=None, parallel=None):
    """Box blur of the given radius, FORMAT-PRESERVING (alpha copied, not blurred).
    Uses running sums, so cost is O(w*h*channels) INDEPENDENT of radius -- a large
    radius is not a work bomb. A radius wider than the image is clamped (the window
    already covers everything); a nonsensically huge radius burns the organism rather
    than silently flattening the image. `parallel` is accepted for API symmetry (the
    running-sum blur is already linear; strip-parallelism is a future add)."""
    org = armed(org)   # never a free public op
    org = _org(org)
    w, h, fmt, data = _img_tuple(img)
    with org.scope():                                  # net-zero on the shared organism
        org.charge(output_bytes(w, h, fmt))
        return Canvas(w, h, fmt, _box_blur(data, w, h, fmt, radius, org), homeostasis=org)


def convolve(img, kernel, scale=None, offset=0, org=None, parallel=None):
    """Fixed 3x3 convolution, FORMAT-PRESERVING. bgra8 -> bgra8 (each colour channel
    convolved, alpha copied as-is); gray8 -> gray8; 16-bit and float preserved too.
    `kernel` is 9 numbers (row-major). NORMALISATION: scale=None divides by the kernel
    coefficient sum, but a zero-sum kernel (edge detectors) divides by 1, never 0; an
    explicit scale is used verbatim. `offset` is added after the divide; the result is
    clamped to the format range. Only 3x3 is accepted -- work is bounded by the output
    area (the fixed window is the anti-bomb). `parallel` is a per-call override."""
    org = armed(org)   # never a free public op
    return Convolve(kernel, scale, offset).apply(img, org, parallel)


def sobel(img, org=None, parallel=None):
    """Sobel edge magnitude as a gray8 Canvas. `parallel` is an optional per-call
    ParallelConfig override."""
    org = armed(org)   # never a free public op
    return Sobel().apply(img, org, parallel)


def binarize(img, threshold=None, invert=False, org=None):
    """Binarize to gray8 0/255. Otsu adaptive threshold when threshold is None."""
    org = armed(org)   # never a free public op
    return Binarize(threshold, invert).apply(img, org)


# --------------------------------------------------------------------------
# image -> ASCII
# --------------------------------------------------------------------------
# --------------------------------------------------------------------------
# 4. block mode: structural glyph match on edges, brightness ramp on flats
# --------------------------------------------------------------------------
# Curated structural alphabet (no space -- flat cells are handled separately).
# Chosen for distinguishable stroke silhouettes, not a full letter soup.
_CURATED = ".,:;-_+=~<>/\\|()[]{}^*oOcvxzsnu#%@"
_EDGE_MIN = 2                      # >= this many edge pixels in a cell -> structural
_FULL = "".join(chr(c) for c in range(0x21, 0x7F))    # printable ASCII, no space
_LIB_CHARSETS = (_CURATED, _FULL)     # the only charsets whose banks are cached
_DIRCH = "-/|\\"                   # sobel direction code 0..3 -> stroke char
_BANK_CACHE = {}


def _resolve_charset(charset):
    if charset in (None, "curated"):
        return _CURATED
    if charset == "full":
        return _FULL
    return charset


def _glyph_bits(ch, n, aspect, org):
    """Render one glyph, reduce to n x n at the cell's display aspect, binarize the
    ink -> an n*n-bit int (bit j*n+i set where the glyph has ink)."""
    k = 6
    cw = n * k
    chh = int(round(n * k * (_CHAR_ASPECT if aspect else 1.0)))
    cv = Canvas(cw, chh, "bgra8", homeostasis=org)
    gg = Graphics(cv, organism=org)
    size = chh * 0.9
    m = gg.measure_text(ch, size)
    x = (cw - m.advance_w) / 2.0
    y = (chh - (m.ascent + m.descent)) / 2.0
    gg.text(x, y, ch, size, (255, 255, 255, 255), h_align="left", v_align="top")
    _, _, gray = _gray_of((cw, chh, "bgra8", cv.data), org)
    cell = _area_avg(gray, cw, chh, n, n, org)
    bits = 0
    for idx in range(n * n):
        if cell[idx] > 30:
            bits |= (1 << idx)
    return bits


def _get_bank(charset, n, aspect, org):
    """(bits, char) bank for the charset at n x n. Glyphs that render blank are
    dropped (no shape to match).

    Only the LIBRARY's own charsets are cached (n is 3 or 5, aspect a bool: at
    most 8 entries, bounded by construction). A caller-supplied charset is an
    arbitrary string: caching it would let a stream of calls grow process memory
    forever, outside any organism -- so it is built per call and paid for by
    that call's organism."""
    key = (charset, n, aspect)
    bank = _BANK_CACHE.get(key)
    if bank is not None:
        return bank
    bank = []
    for ch in charset:
        b = _glyph_bits(ch, n, aspect, org)
        if b:
            bank.append((b, ch))
    if charset in _LIB_CHARSETS:
        _BANK_CACHE[key] = bank
    return bank


def _render_block(gray, tw, th, cols, rows, n, hybrid, charset, ramp, invert,
                  aspect, org, use_glyphs=True):
    """Block render. Cells WITH edges -> a directional stroke (- / | \\) when the
    edge is cleanly one-directional; when use_glyphs, busier cells fall back to
    the nearest structural glyph by Jaccard. FLAT cells -> brightness ramp (or a
    space when not hybrid). block3 sets use_glyphs=False (too few cells for glyph
    matching -> direction + ramp only)."""
    ramp = ramp or _RAMP_DEFAULT
    rl = len(ramp) - 1
    bank = _get_bank(_resolve_charset(charset), n, aspect, org) if use_glyphs else ()
    org.stress(1 + cols * rows * (len(bank) + 1))   # matching cost (cells x bank)
    mag, drc = _sobel(gray, tw, th, org)
    edge = _binarize(mag, tw, th, None, False, org)  # Otsu on the magnitude
    lines = []
    for cy in range(rows):
        row = []
        for cx in range(cols):
            bits = 0
            ink = 0
            ssum = 0
            dcount = [0, 0, 0, 0]
            for j in range(n):
                base = (cy * n + j) * tw + cx * n
                for i in range(n):
                    if edge[base + i] == 255:
                        bits |= (1 << (j * n + i))
                        ink += 1
                        dd = drc[base + i]
                        if dd < 4:
                            dcount[dd] += 1
                    ssum += gray[base + i]
            if ink < _EDGE_MIN:                       # flat cell
                if hybrid:
                    avg = ssum // (n * n)
                    t = avg if invert else 255 - avg
                    row.append(ramp[(t * rl) // 255])
                else:
                    row.append(" ")
                continue
            # structural cell. A thin, single-direction edge -> the directional
            # stroke (-, /, |, \). Anything busier -> nearest glyph by Jaccard.
            nd = dcount[0] + dcount[1] + dcount[2] + dcount[3]
            dom = 0
            for k in (1, 2, 3):
                if dcount[k] > dcount[dom]:
                    dom = k
            if ink <= 2 * n and nd and dcount[dom] * 3 >= nd * 2:
                row.append(_DIRCH[dom])
                continue
            if not use_glyphs:                            # block3: direction or ramp
                if nd:
                    row.append(_DIRCH[dom])
                elif hybrid:
                    avg = ssum // (n * n)
                    t = avg if invert else 255 - avg
                    row.append(ramp[(t * rl) // 255])
                else:
                    row.append(" ")
                continue
            best = "?"
            bestscore = -1.0
            for gbits, gch in bank:
                inter = (bits & gbits).bit_count()
                if inter == 0:
                    continue
                union = (bits | gbits).bit_count()       # Jaccard: overlap / union
                score = inter / union                    # not biased by ink density
                if score > bestscore:
                    bestscore = score
                    best = gch
            if bestscore < 0:                            # no glyph overlapped
                avg = ssum // (n * n)
                t = avg if invert else 255 - avg
                best = ramp[(t * rl) // 255]
            row.append(best)
        lines.append("".join(row))
    return "\n".join(lines)


def to_ascii(img, cols=100, mode="brightness", aspect=True, ramp=None,
             invert=False, hybrid=True, charset="curated", org=None):
    """Render an image as ASCII text.

    mode="brightness": one char per cell chosen from a density ramp by the cell's
    average brightness (the simplest, most model-legible mode). "block" / "block5"
    and "block3" pick each character by its SHAPE (a 5x5 or 3x3 ink grid matched
    against the glyph bank of ``charset``: "curated", "full" or your own string);
    ``hybrid`` mixes shape and brightness, ``invert`` for light-on-dark.
    `cols` is the width in characters; rows follow from the image and the
    ~1:2 character aspect (disable with aspect=False)."""
    org = armed(org)   # never a free public op
    org = _org(org)
    w, h, fmt, data = _img_tuple(img)
    if w <= 0 or h <= 0:
        return ""
    cols_c, rows_c = _grid_dims(w, h, cols, aspect, org)
    # gray planes, the downscale scratch and the grid live together while the
    # picture is turned into text -- measured ~15 bytes/px at peak; coarse, rounded
    # toward danger, charged before the work and released by the scope on any exit.
    with org.scope():
        org.charge(16 * w * h)

        if mode == "brightness":
            gray = _prepare_gray((w, h, fmt, data), cols_c, rows_c, org)
            ramp = ramp or _RAMP_DEFAULT
            rl = len(ramp) - 1
            if rl < 0:
                raise MalformedError("to_ascii: ramp must be non-empty")
            # 256-entry LUT: gray value -> ramp char code. Dark pixel -> densest ink.
            table = bytearray(256)
            for i in range(256):
                t = i if invert else (255 - i)       # invert flips ink direction
                idx = (t * rl) // 255
                table[i] = ord(ramp[idx])
            chars = gray.translate(bytes(table))     # whole grid mapped at C speed
            return "\n".join(chars[r * cols_c:(r + 1) * cols_c].decode("ascii")
                             for r in range(rows_c))

        if mode in ("block5", "block"):
            n = 5
            tw, th = cols_c * n, rows_c * n          # each char gets n x n working px
            gray = _prepare_gray((w, h, fmt, data), tw, th, org)
            return _render_block(gray, tw, th, cols_c, rows_c, n, hybrid,
                                 charset, ramp, invert, aspect, org)

        if mode == "block3":
            n = 3
            tw, th = cols_c * n, rows_c * n
            gray = _prepare_gray((w, h, fmt, data), tw, th, org)
            return _render_block(gray, tw, th, cols_c, rows_c, n, hybrid,
                                 charset, ramp, invert, aspect, org, use_glyphs=False)

        raise MalformedError("to_ascii: unknown mode %r (brightness, block, block5, "
                             "block3)" % (mode,))
