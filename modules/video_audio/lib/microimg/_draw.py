# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Drawing primitives that paint over an ALREADY-DECODED raw frame.

There is NO threat model here: the buffer has already
passed a decoder, so its size/format/length are known and trusted. This is plain
byte arithmetic in a mutable bytearray. The only checking is coordinate clipping,
for correctness (never write outside the buffer), not for safety.

Core principle: the "dumb" primitives (fill, rect, line, ellipse, blit) do ONE
thing -- replace pixel bytes. They never interpret colour. They need exactly one
number: bytes-per-pixel, and that is free as ``bpp = len(color)``. The colour
arrives as ready bytes in the CANVAS format (e.g. b"\\x00\\x00\\xff" for red in
bgr8). One code path therefore serves bgr8/bgra8/bgr16/bgra16/bgra32f and any
future format. The single place where pixel format matters is the alpha blit,
where channels must be blended arithmetically -- that has one routine per format.
"""

import math
import struct

from ._core import (
    armed, need_organism,
    bytes_per_pixel,
    format_channels,
    format_bits,
    format_kind,
    _require_format,
    MalformedError,
    Homeostasis,
    Limits,
    DEFAULT,
)
from . import _native

__all__ = [
    "fill", "fill_rect", "draw_line", "fill_ellipse",
    "blit", "alpha_blit", "blend_rect", "blend_mask",
]


# --------------------------------------------------------------------------
# fill / fill_rect  (format-agnostic, pure byte replacement)
# --------------------------------------------------------------------------

def _check_target(buf, width, height, bpp, packed_colour=False):
    """Integrity of a raw drawing target (not a limit): the caller's buffer must be
    exactly width*height*bpp bytes. Without this, a width that does not match the
    buffer makes row offsets land past its end, and a bytearray slice assignment
    there silently GROWS the caller's buffer (data corruption + uncounted memory).
    The sides are first compared with len(buf) -- O(1) even for a giant int -- so
    the multiply below only ever runs on operands bounded by real memory."""
    n = len(buf)
    if packed_colour and bpp not in (1, 3, 4):
        # a raw byte-level primitive only knows a packed colour's LENGTH: 1/3/4 are
        # gray8/bgr8/bgra8 (4 is bgra8 here, never gray32f). 16-bit and float targets
        # need the format -- draw them through Canvas/Graphics, which composite
        # samples, not bytes.
        raise ValueError("raw drawing works on 8-bit formats (gray8/bgr8/bgra8); use "
                         "Canvas/Graphics for 16-bit and float targets")
    if not isinstance(width, int) or not isinstance(height, int) or width < 0 or height < 0:
        raise ValueError("raw target: width/height must be non-negative ints")
    if bpp <= 0 or width > n or height > n or width * height * bpp != n:
        # the message must not become a bomb itself: str() of a giant int is
        # quadratic (CPython walls it at 4300 digits) -- report sizes by bit length
        raise ValueError(f"raw target: buffer is {n} bytes, but width*height*bpp does "
                         f"not match (width {width.bit_length()} bits, height "
                         f"{height.bit_length()} bits, bpp {bpp})")

def fill_rect(buf, width, height, x, y, w, h, color, org=None):
    """Replace pixels in [x, x+w) x [y, y+h) with ``color`` (clipped to frame)."""
    _check_target(buf, width, height, len(color))   # integrity first
    for v in (x, y, w, h):
        if not isinstance(v, int):
            raise ValueError("fill_rect: raw pixel coordinates must be integers "
                             "(Graphics.fill_rect rounds fractional ones)")
    org = armed(org)   # never a free public op
    org.fear_coords(x, y, w, h)   # caller's numbers feared before any arithmetic
    bpp = len(color)
    x0 = x if x > 0 else 0
    y0 = y if y > 0 else 0
    x1 = x + w
    y1 = y + h
    if x1 > width:
        x1 = width
    if y1 > height:
        y1 = height
    if x1 <= x0 or y1 <= y0:
        return
    org.stress(y1 - y0)             # coarse: per-row count, charged ahead
    span = x1 - x0
    row = color * span
    rowlen = span * bpp
    base = x0 * bpp
    stride = width * bpp
    off = y0 * stride + base
    for _ in range(y1 - y0):
        buf[off:off + rowlen] = row
        off += stride


def fill(buf, width, height, color, org=None):
    """Fill the whole frame with one colour (degenerate full-frame rectangle)."""
    _check_target(buf, width, height, len(color))   # integrity first
    org = armed(org)   # never a free public op
    fill_rect(buf, width, height, 0, 0, width, height, color, org)


# --------------------------------------------------------------------------
# draw_line  (Bresenham, square stamp for thickness, micro-stroke collapse)
# --------------------------------------------------------------------------
class _DedupState:
    """Carries the last *drawn* short stamp so a cluster of tiny strokes (e.g.
    the 8 segments of a small dot-ring) collapses to a single visible stamp at
    small sizes instead of degenerating into a hole or mush.
    The first stroke of such a cluster always draws (its predecessor is a big or
    distant stroke), so no special hole-guard is needed."""
    __slots__ = ("last_short", "color", "mx", "my")

    def __init__(self):
        self.last_short = False
        self.color = None
        self.mx = 0.0
        self.my = 0.0


def _put_pixel(buf, width, height, x, y, color, bpp, stride, clip=None):
    if clip is not None:
        if x < clip[0] or y < clip[1] or x >= clip[2] or y >= clip[3]:
            return
    if 0 <= x < width and 0 <= y < height:
        off = y * stride + x * bpp
        buf[off:off + bpp] = color


def _clip_segment(x1, y1, x2, y2, xmin, ymin, xmax, ymax):
    """Liang-Barsky clip of segment to box. Returns (cx1,cy1,cx2,cy2) or None if
    fully outside. Used only to bound the Bresenham walk for absurd coordinates --
    in-bounds segments are never passed here."""
    dx = x2 - x1
    dy = y2 - y1
    p = (-dx, dx, -dy, dy)
    q = (x1 - xmin, xmax - x1, y1 - ymin, ymax - y1)
    u1 = 0.0
    u2 = 1.0
    for pi, qi in zip(p, q):
        if pi == 0.0:
            if qi < 0.0:
                return None          # parallel to a side and outside it
        else:
            r = qi / pi
            if pi < 0.0:
                if r > u2:
                    return None
                if r > u1:
                    u1 = r
            else:
                if r < u1:
                    return None
                if r < u2:
                    u2 = r
    if u1 > u2:
        return None
    return (x1 + u1 * dx, y1 + u1 * dy, x1 + u2 * dx, y1 + u2 * dy)


def draw_line(buf, width, height, x1, y1, x2, y2, color, thickness=1,
              _dedup=None, clip=None, org=None, limits=DEFAULT):
    """Draw a line (no anti-alias). ``thickness`` > 1 stamps a t x t square at
    each trace point (square caps -- fine for watermarks). ``_dedup`` enables the
    micro-stroke collapse for clustered tiny strokes. ``clip`` (x0,y0,x1,y1), if
    given, restricts drawing to that half-open box (used to keep text inside a
    layout rect); it never expands beyond the frame."""
    _check_target(buf, width, height, len(color))   # integrity first
    if org is None:
        org = Homeostasis(limits)       # self-arm when called directly
    org.fear_coords(x1, y1, x2, y2, thickness)   # caller's numbers feared before any arithmetic
    org.stress(1)
    # the walk's length is derived from these coordinates. Charge for
    # their magnitude HERE -- do not lean on the clip below to bound the loop, because
    # a future edit can remove it (that is exactly how the Wu line once hung on 1e18).
    _charge_coord_magnitude(org, x1, y1, x2, y2)
    bpp = len(color)
    stride = width * bpp

    # Guard the Bresenham walk against non-finite or absurdly out-of-range
    # endpoints (otherwise the trace length is unbounded -> hang). In-bounds
    # segments skip this entirely, so normal drawing is byte-for-byte unchanged.
    if not (math.isfinite(x1) and math.isfinite(y1)
            and math.isfinite(x2) and math.isfinite(y2)):
        return
    _half = (thickness // 2) if (thickness and thickness > 1) else 0
    if (x1 < -_half or x1 > width + _half or y1 < -_half or y1 > height + _half
            or x2 < -_half or x2 > width + _half or y2 < -_half or y2 > height + _half):
        _cb = _clip_segment(x1, y1, x2, y2, -_half, -_half, width + _half, height + _half)
        if _cb is None:
            return
        x1, y1, x2, y2 = _cb

    if _dedup is not None:
        micro = thickness - 1            # 1px strokes -> 0: only an exact
        length = math.hypot(x2 - x1, y2 - y1)   # zero-length duplicate collapses
        is_short = length <= micro
        if is_short and _dedup.last_short and _dedup.color == color:
            mx = (x1 + x2) * 0.5
            my = (y1 + y2) * 0.5
            if math.hypot(mx - _dedup.mx, my - _dedup.my) <= micro:
                return  # swallow: duplicate stamp inside this stroke's own footprint
    else:
        is_short = False

    ix1 = int(round(x1)); iy1 = int(round(y1))
    ix2 = int(round(x2)); iy2 = int(round(y2))

    if thickness <= 1:
        def stamp(px, py):
            _put_pixel(buf, width, height, px, py, color, bpp, stride, clip)
    else:
        half = thickness // 2
        def stamp(px, py):
            rx, ry = px - half, py - half
            rw = rh = thickness
            if clip is not None:
                cx0 = rx if rx > clip[0] else clip[0]
                cy0 = ry if ry > clip[1] else clip[1]
                cx1 = (rx + rw) if (rx + rw) < clip[2] else clip[2]
                cy1 = (ry + rh) if (ry + rh) < clip[3] else clip[3]
                if cx1 <= cx0 or cy1 <= cy0:
                    return
                fill_rect(buf, width, height, cx0, cy0, cx1 - cx0, cy1 - cy0, color, org=org)
            else:
                fill_rect(buf, width, height, rx, ry, rw, rh, color, org=org)

    dx = abs(ix2 - ix1)
    dy = -abs(iy2 - iy1)
    sx = 1 if ix1 < ix2 else -1
    sy = 1 if iy1 < iy2 else -1
    err = dx + dy
    x, y = ix1, iy1
    steps = dx if dx > -dy else -dy
    org.stress(1 + steps // 64)         # a pixel costs much less than 1
    walked = 0
    next_batch = _RASTER_BATCH
    batch_no = 0
    while True:
        stamp(x, y)
        if x == ix2 and y == iy2:
            break
        walked += 1
        if walked >= next_batch:        # the walk itself stays supervised
            batch_no += 1
            org.stress(int(pow(1.0001, batch_no)))
            next_batch += _RASTER_BATCH
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x += sx
        if e2 <= dx:
            err += dx
            y += sy

    if _dedup is not None:
        if is_short:
            _dedup.last_short = True
            _dedup.color = color
            _dedup.mx = (x1 + x2) * 0.5
            _dedup.my = (y1 + y2) * 0.5
        else:
            _dedup.last_short = False


# --------------------------------------------------------------------------
# fill_ellipse  (scanline stamp, format-agnostic)
# --------------------------------------------------------------------------
def fill_ellipse(buf, width, height, x, y, w, h, color, org=None, limits=DEFAULT):
    """Fill the ellipse inscribed in the box [x, x+w) x [y, y+h). Circle = square
    box. No anti-alias. Degenerate (w<=0 or h<=0) draws nothing."""
    _check_target(buf, width, height, len(color))   # integrity first
    if org is None:
        org = Homeostasis(limits)       # self-arm when called directly
    org.fear_coords(x, y, w, h)   # caller's numbers feared before any arithmetic
    org.stress(1)                       # even a degenerate ellipse costs 1
    _charge_coord_magnitude(org, x, y, w, h)   # before any row arithmetic
    if w <= 0 or h <= 0:
        return
    bpp = len(color)
    stride = width * bpp
    cx = x + w / 2.0
    cy = y + h / 2.0
    a = w / 2.0
    b = h / 2.0
    y0 = y if y > 0 else 0
    y1 = y + h
    if y1 > height:
        y1 = height
    if y1 > y0:
        org.stress(y1 - y0)             # coarse: per-row count, charged ahead
    for yy in range(y0, y1):
        ny = (yy + 0.5 - cy) / b
        if ny < -1.0 or ny > 1.0:
            continue
        dx = a * math.sqrt(1.0 - ny * ny)
        xl = int(round(cx - dx))
        xr = int(round(cx + dx))
        if xl < 0:
            xl = 0
        if xr > width:
            xr = width
        if xr <= xl:
            continue
        row = color * (xr - xl)
        off = yy * stride + xl * bpp
        buf[off:off + (xr - xl) * bpp] = row


# --------------------------------------------------------------------------
# blit  (region copy, no alpha -- format-agnostic byte stamp)
# --------------------------------------------------------------------------
def blit(canvas, cw, ch, sprite, sw, sh, x, y, bpp, org=None):
    """Copy the sprite onto the canvas at (x, y), clipped. Both buffers are the
    same format; ``bpp`` is that format's bytes-per-pixel (caller supplies it)."""
    org = armed(org)   # never a free public op
    org.fear_coords(x, y)   # caller's numbers feared before any arithmetic
    org.stress(sh if sh > 1 else 1)     # coarse: per sprite row
    sx0 = 0 if x >= 0 else -x
    sy0 = 0 if y >= 0 else -y
    dx0 = x if x > 0 else 0
    dy0 = y if y > 0 else 0
    copy_w = min(sw - sx0, cw - dx0)
    copy_h = min(sh - sy0, ch - dy0)
    if copy_w <= 0 or copy_h <= 0:
        return
    c_stride = cw * bpp
    s_stride = sw * bpp
    rowlen = copy_w * bpp
    c_off = dy0 * c_stride + dx0 * bpp
    s_off = sy0 * s_stride + sx0 * bpp
    for _ in range(copy_h):
        canvas[c_off:c_off + rowlen] = sprite[s_off:s_off + rowlen]
        c_off += c_stride
        s_off += s_stride


# --------------------------------------------------------------------------
# alpha_blit  (THE place where pixel format matters -- dispatched per format)
# --------------------------------------------------------------------------
def alpha_blit(canvas, cw, ch, sprite, sw, sh, x, y, opacity, fmt, mask=None, org=None):
    """Composite the sprite over the canvas with ``opacity`` in [0,1].

    Canvas and sprite MUST be the same ``fmt`` (no on-the-fly conversion; the
    Canvas layer converts before calling). Blends straight (non-premultiplied)
    alpha directly in sRGB (no linearisation): ``dst = dst*(1-a) + src*a`` per
    channel, where ``a`` folds in opacity, the sprite's own alpha (if any) and an
    optional ``mask``. ``mask`` is a gray8 coverage buffer (1 byte/pixel) with the
    SPRITE's geometry: coverage = mask/255, so 0 hides and 255 shows the pixel."""
    org = armed(org)   # never a free public op
    org.fear_coords(x, y)   # caller's numbers feared before any arithmetic
    org.stress(sh if sh > 1 else 1)     # coarse: per sprite row
    desc = _require_format(fmt)
    bpp = desc["bytes_per_pixel"]
    channels = desc["channels"]
    bits = desc["bits"]
    kind = desc["kind"]
    if opacity <= 0.0:
        return
    if opacity > 1.0:
        opacity = 1.0
    if mask is not None and len(mask) < sw * sh:
        raise ValueError("alpha_blit: mask smaller than the sprite's geometry")

    sx0 = 0 if x >= 0 else -x
    sy0 = 0 if y >= 0 else -y
    dx0 = x if x > 0 else 0
    dy0 = y if y > 0 else 0
    cols = min(sw - sx0, cw - dx0)
    rows = min(sh - sy0, ch - dy0)
    if cols <= 0 or rows <= 0:
        return

    c_stride = cw * bpp
    s_stride = sw * bpp
    has_a = channels == 4

    if kind == "uint" and bits == 8 and channels >= 3:
        nc = _native.native_core()
        if nc is not None:
            _native.nat_blit(nc, canvas, cw, ch, sprite, sw, sh, x, y, channels, opacity, mask, org)
        else:
            _blend_u8(canvas, sprite, c_stride, s_stride, dx0, dy0, sx0, sy0,
                      cols, rows, channels, has_a, opacity, mask, sw)
        return
    # every other format (gray, 16-bit, float): the sprite is a per-pixel colour
    # layer composited through its mask by the format-aware compositor
    with org.scope():
        if mask is None:
            org.charge(sw * sh)                  # a full-coverage mask, before it exists
            mask = b"\xff" * (sw * sh)
        _composite_coverage(canvas, cw, ch, fmt, mask, org, False,
                            layer=sprite, lbox=(x, y, sw, sh), mbox=(x, y, sw, sh),
                            opacity=opacity)


def _blend_u8(canvas, sprite, c_stride, s_stride, dx0, dy0, sx0, sy0,
              cols, rows, channels, has_a, opacity, mask, sw):
    for r in range(rows):
        c_off = (dy0 + r) * c_stride + dx0 * channels
        s_off = (sy0 + r) * s_stride + sx0 * channels
        m_off = (sy0 + r) * sw + sx0
        for _ in range(cols):
            cov = (mask[m_off] / 255.0) if mask is not None else 1.0
            sa = (sprite[s_off + 3] / 255.0) if has_a else 1.0
            a = opacity * cov * sa
            if has_a:                            # straight-alpha source-over (any dst alpha)
                da = canvas[c_off + 3] / 255.0
                oa = a + da - a * da
                if oa <= 1e-9:
                    canvas[c_off + 3] = 0
                else:
                    wd = da * (1.0 - a)
                    r = 1.0 / oa
                    for k in range(3):
                        canvas[c_off + k] = int((sprite[s_off + k] * a
                                                 + canvas[c_off + k] * wd) * r + 0.5)
                    canvas[c_off + 3] = int(oa * 255.0 + 0.5)
            else:
                ia = 1.0 - a
                for k in range(3):
                    canvas[c_off + k] = int(canvas[c_off + k] * ia + sprite[s_off + k] * a + 0.5)
            c_off += channels
            s_off += channels
            m_off += 1


def blend_rect(buf, width, height, x, y, w, h, color, opacity, fmt, org=None):
    """Blend ``color`` (packed in ``fmt``) over [x, x+w) x [y, y+h) at ``opacity`` in
    [0,1] -- straight-alpha source-over, the same arithmetic as the fills and
    alpha_blit, on every format. Raw pixel coordinates are INTEGERS (Graphics rounds
    fractional ones); a colour's own alpha folds in on alpha formats."""
    _check_target(buf, width, height, bytes_per_pixel(fmt))   # integrity first
    org = armed(org)   # never a free public op
    org.fear_coords(x, y, w, h)   # caller's numbers feared before any arithmetic
    for v in (x, y, w, h):
        if not isinstance(v, int):
            raise ValueError("blend_rect: raw pixel coordinates must be integers "
                             "(Graphics.blend_rect rounds fractional ones)")
    org.stress(h if h > 1 else 1)       # coarse: per rect row
    desc = _require_format(fmt)
    bpp = desc["bytes_per_pixel"]
    channels = desc["channels"]
    if opacity <= 0.0:
        return
    if opacity > 1.0:
        opacity = 1.0
    x0 = x if x > 0 else 0
    y0 = y if y > 0 else 0
    x1 = min(x + w, width)
    y1 = min(y + h, height)
    if x1 <= x0 or y1 <= y0:
        return
    cols = x1 - x0
    rows = y1 - y0
    if desc["bits"] == 8 and desc["kind"] == "uint" and channels >= 3:
        has_a = channels == 4
        sb, sg, sr = color[0], color[1], color[2]
        a = opacity * (color[3] / 255.0 if has_a else 1.0)
        ia = 1.0 - a
        stride = width * bpp
        for yy in range(y0, y1):
            off = yy * stride + x0 * bpp
            for _ in range(cols):
                if has_a:                        # straight-alpha source-over
                    da = buf[off + 3] / 255.0
                    oa = a + da - a * da
                    if oa <= 1e-9:
                        buf[off + 3] = 0
                    else:
                        wd = da * (1.0 - a)
                        r = 1.0 / oa
                        buf[off] = int((sb * a + buf[off] * wd) * r + 0.5)
                        buf[off + 1] = int((sg * a + buf[off + 1] * wd) * r + 0.5)
                        buf[off + 2] = int((sr * a + buf[off + 2] * wd) * r + 0.5)
                        buf[off + 3] = int(oa * 255.0 + 0.5)
                else:
                    buf[off] = int(buf[off] * ia + sb * a + 0.5)
                    buf[off + 1] = int(buf[off + 1] * ia + sg * a + 0.5)
                    buf[off + 2] = int(buf[off + 2] * ia + sr * a + 0.5)
                off += bpp
        return
    # gray / 16-bit / float: the rectangle is a full-coverage mask for the compositor
    with org.scope():
        org.charge(cols * rows)
        _composite_coverage(buf, width, height, fmt, b"\xff" * (cols * rows), org, False,
                            solid=color, mbox=(x0, y0, cols, rows), opacity=opacity)

def blend_mask(buf, width, height, mask, fmt, levels, org):
    """Blend solid colours into ``buf`` wherever ``mask`` (one byte per pixel) is
    non-zero. ``levels`` maps a mask byte value -> (color_bytes, opacity). Each
    pixel is blended exactly once (by its mask value), so overlapping strokes do
    not double-darken. Used by the tiling watermark: value 2 = glyph core, value
    1 = outline halo. Straight-alpha source-over on every format, via the one
    format-aware compositor (a per-level coverage mask is cut at C speed)."""
    need_organism(org, "blend_mask")   # the caller's organism, never a new one
    for v, (col, op) in levels.items():
        if op <= 0.0:
            continue
        table = bytes(255 if i == v else 0 for i in range(256))
        _composite_coverage(buf, width, height, fmt, bytes(mask).translate(table), org,
                            False, solid=col, opacity=op if op < 1.0 else 1.0)


# --------------------------------------------------------------------------
# Outline / polyline primitives (built on draw_line + fill_rect). No anti-alias,
# matching the rest of the module. Coordinates may be float; they are rounded at
# the point of rasterisation.
# --------------------------------------------------------------------------

MIN_ELLIPSE_SEGMENTS = 3
MAX_ELLIPSE_SEGMENTS = 3600


def draw_polyline(buf, width, height, points, color, thickness=1,
                  closed=False, clip=None, org=None, limits=DEFAULT):
    """Stroke a connected run of points. ``points`` is a sequence of (x, y).
    ``closed`` links the last point back to the first. Inherits draw_line's
    square caps, clip rectangle, and its guards against non-finite / absurd
    coordinates (such segments are skipped or clipped, never hang)."""
    _check_target(buf, width, height, len(color))   # integrity first
    n = len(points)
    if org is None:
        org = Homeostasis(limits)       # self-arm when called directly
    org.fear_coords(thickness)   # caller's numbers feared before any arithmetic
    # A huge polyline burns the budget here, before any drawing (charged ahead).
    # The organism is the wall -- no "if n > X" needed.
    org.stress(n if n > 1 else 1)   # per-point, coarse, charged ahead
    if n == 0:
        return
    if n == 1:
        x, y = points[0]
        draw_line(buf, width, height, x, y, x, y, color, thickness, clip=clip, org=org)
        return
    px, py = points[0]
    for i in range(1, n):
        qx, qy = points[i]
        draw_line(buf, width, height, px, py, qx, qy, color, thickness, clip=clip, org=org)
        px, py = qx, qy
    if closed:
        fx, fy = points[0]
        draw_line(buf, width, height, px, py, fx, fy, color, thickness, clip=clip, org=org)


def draw_rect(buf, width, height, x, y, w, h, color, thickness=1, org=None,
              limits=DEFAULT):
    """Stroke the outline of box [x, x+w) x [y, y+h) with ``thickness`` drawn
    inside the box (four bars; corner overlap is harmless). Degenerate
    (w<=0 or h<=0) draws nothing."""
    _check_target(buf, width, height, len(color))   # integrity first
    if org is None:
        org = Homeostasis(limits)       # self-arm when called directly
    org.fear_coords(x, y, w, h, thickness)   # caller's numbers feared before any arithmetic
    org.stress(1)
    _charge_coord_magnitude(org, x, y, w, h)   # before int() arithmetic
    x, y, w, h = int(x), int(y), int(w), int(h)
    if w <= 0 or h <= 0:
        return
    t = int(thickness) if thickness >= 1 else 1
    if t > w:
        t = w
    if t > h:
        t = h
    fill_rect(buf, width, height, x, y, w, t, color, org=org)              # top
    fill_rect(buf, width, height, x, y + h - t, w, t, color, org=org)      # bottom
    fill_rect(buf, width, height, x, y, t, h, color, org=org)             # left
    fill_rect(buf, width, height, x + w - t, y, t, h, color, org=org)     # right


def choose_ellipse_segments(rx, ry):
    """Pick a segment count adaptive to radius for ~0.25px chord error.
    e ~= r*pi^2/(2 N^2)  ->  N ~= pi*sqrt(r/(2e)), e=0.25  ->  N ~= pi*sqrt(2r).
    Clamped to [16, MAX_ELLIPSE_SEGMENTS]."""
    rmax = rx if rx > ry else ry
    if rmax <= 0:
        return MIN_ELLIPSE_SEGMENTS
    n = int(math.ceil(math.pi * math.sqrt(rmax / 0.5)))
    if n < 16:
        n = 16
    if n > MAX_ELLIPSE_SEGMENTS:
        n = MAX_ELLIPSE_SEGMENTS
    return n


def draw_ellipse(buf, width, height, x, y, w, h, color, thickness=1, clip=None,
                 org=None, limits=DEFAULT):
    """Stroke the outline of the ellipse inscribed in [x, x+w) x [y, y+h) by an
    honest per-pixel scanline ring: pixels inside the outer ellipse but outside an
    inner ellipse whose radii are reduced by ``thickness``. Only ring pixels are
    touched -- two runs per body row, one run in the top/bottom caps -- so no
    bounding-box scan. The outer edge coincides exactly with fill_ellipse;
    thickness >= a radius collapses to a solid fill. Degenerate draws nothing."""
    _check_target(buf, width, height, len(color))   # integrity first
    if org is None:
        org = Homeostasis(limits)       # self-arm when called directly
    org.fear_coords(x, y, w, h, thickness)   # caller's numbers feared before any arithmetic
    org.stress(1)
    # gate the magnitudes BEFORE int() and the row arithmetic below --
    # a 200 MB integer coordinate would make the accounting itself the bomb.
    _charge_coord_magnitude(org, x, y, w, h)
    org.stress(int(h) if h > 1 else 1)   # coarse: ~ ring rows
    x, y, w, h = int(x), int(y), int(w), int(h)
    if w <= 0 or h <= 0:
        return
    bpp = len(color)
    stride = width * bpp
    cx = x + w / 2.0
    cy = y + h / 2.0
    a = w / 2.0
    b = h / 2.0
    t = int(thickness) if thickness >= 1 else 1
    ai = a - t
    bi = b - t
    solid = ai <= 0.0 or bi <= 0.0

    cx0, cy0, cxe, cye = 0, 0, width, height
    if clip is not None:
        cx0, cy0, cxe, cye = clip
        if cx0 < 0:
            cx0 = 0
        if cy0 < 0:
            cy0 = 0
        if cxe > width:
            cxe = width
        if cye > height:
            cye = height
    y0 = y if y > cy0 else cy0
    y1 = y + h
    if y1 > cye:
        y1 = cye

    def emit(yy, xa, xb):
        if xa < cx0:
            xa = cx0
        if xb > cxe:
            xb = cxe
        if xb <= xa:
            return
        off = yy * stride + xa * bpp
        buf[off:off + (xb - xa) * bpp] = color * (xb - xa)

    for yy in range(y0, y1):
        ny = (yy + 0.5 - cy) / b
        if ny < -1.0 or ny > 1.0:
            continue
        dx = a * math.sqrt(1.0 - ny * ny)
        xl = int(round(cx - dx))
        xr = int(round(cx + dx))
        if xl < 0:
            xl = 0
        if xr > width:
            xr = width
        if xr <= xl:
            continue
        if solid:
            emit(yy, xl, xr)
            continue
        nyi = (yy + 0.5 - cy) / bi
        if nyi < -1.0 or nyi > 1.0:
            emit(yy, xl, xr)                 # cap row: whole outer run is ring
            continue
        dxi = ai * math.sqrt(1.0 - nyi * nyi)
        xli = int(round(cx - dxi))
        xri = int(round(cx + dxi))
        emit(yy, xl, xli)                    # left band
        emit(yy, xri, xr)                    # right band


# --------------------------------------------------------------------------
# Vector path flattening (standalone geometry; no buffer touched). A path is a
# list of SVG-style command tuples; flatten_path approximates it as polyline
# subpaths that both the stroker (draw_path) and a future filler can consume.
# Supported: M L H V C S Q T A Z (upper = absolute, lower = relative). Beziers
# are flattened adaptively (de Casteljau) with an explicit stack and hard depth /
# point caps; the elliptical arc (A) is converted from endpoint to centre
# parameterisation and sampled to tolerance with a per-arc segment cap -- no
# native recursion, bounded work, safe on hostile input.
# --------------------------------------------------------------------------

_PATH_ARITY = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}
DEFAULT_FLATTEN_TOLERANCE = 0.25
# Point for the SUBDIVISION DEPTH of one cubic: a 1e6-px curve at a 0.25-px
# tolerance splits ~20 levels deep (heavy-honest); a depth is a threshold, not a
# volume, so the point is 2x -> 40. Past it every further split is feared
# (strangeness), ~80 is dead. This also ends a curve that can NEVER get flat (NaN
# coordinates, zero tolerance) -- by fear, not by a silent depth stop.
_FLATTEN_DEPTH_POINT = 40


def _mid(a, b):
    return ((a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5)


def _cubic_flat(p0, p1, p2, p3, tol):
    # Roger Willcocks flatness: deviation of control points from the chord,
    # robust even when p0 == p3 (loops). No sqrt.
    ux = 3.0 * p1[0] - 2.0 * p0[0] - p3[0]; ux *= ux
    uy = 3.0 * p1[1] - 2.0 * p0[1] - p3[1]; uy *= uy
    vx = 3.0 * p2[0] - p0[0] - 2.0 * p3[0]; vx *= vx
    vy = 3.0 * p2[1] - p0[1] - 2.0 * p3[1]; vy *= vy
    if ux < vx:
        ux = vx
    if uy < vy:
        uy = vy
    return ux + uy <= 16.0 * tol * tol


def _flatten_cubic(p0, p1, p2, p3, tol, out, org=None):
    """Append the flattened end points of one cubic to ``out`` (p0 assumed already
    present as out[-1]). Left-to-right order via LIFO stack.

    Vegetative (concepts 6/15/20/22): the open-ended point count is feared as it
    grows, on batch boundaries -- each boundary charges the whole exponent of the
    count so far (the overlap is an overcharge, and that is fine: no "fair"
    ledger); each split deeper than the depth point is feared before it happens. No
    wall, no silent depth stop: a pathological tolerance or a never-flat curve dies
    of the charge."""
    need_organism(org, "_flatten_cubic")   # internal layer, organism must be threaded
    stack = [(p0, p1, p2, p3, 0)]
    while stack:
        a, b, c, d, depth = stack.pop()
        if _cubic_flat(a, b, c, d, tol):
            out.append(d)
            n = len(out)
            if (n & 4095) == 0:      # batch boundary
                org.stress(1)
                if n > _VERTEX_SANE:
                    org.stress(int(pow(1.000032, n - _VERTEX_SANE)))
        else:
            if depth >= _FLATTEN_DEPTH_POINT:           # below the point the charge is 0
                org.strangeness(depth + 1, _FLATTEN_DEPTH_POINT)   # fear the NEXT level
            ab = _mid(a, b); bc = _mid(b, c); cd = _mid(c, d)
            abc = _mid(ab, bc); bcd = _mid(bc, cd)
            abcd = _mid(abc, bcd)
            stack.append((abcd, bcd, cd, d, depth + 1))   # right half
            stack.append((a, ab, abc, abcd, depth + 1))   # left half (popped first)


# Point for the chord count of ONE arc: a full circle of radius 1e6 px at a
# 0.25 px tolerance needs ~4.5k chords (heavy-honest ~5k); x10 -> 50k. Past it the
# strangeness charge bites; ~2x is dead. No clamp: an absurd arc is FEARED, not
# silently cheapened.
_ARC_CHORD_POINT = 50_000


def _vec_angle(ux, uy, vx, vy):
    """Signed angle from vector u to vector v, in radians."""
    nu = math.hypot(ux, uy)
    nv = math.hypot(vx, vy)
    if nu == 0.0 or nv == 0.0:
        return 0.0
    c = (ux * vx + uy * vy) / (nu * nv)
    if c < -1.0:
        c = -1.0
    elif c > 1.0:
        c = 1.0
    ang = math.acos(c)
    if ux * vy - uy * vx < 0.0:
        ang = -ang
    return ang


def _arc_points(cx, cy, rx, ry, cphi, sphi, theta1, dtheta, tol, org):
    """Sample a centre-parameterised elliptical arc to within ~tol px chord error.
    Returns n+1 points from angle theta1 through theta1+dtheta (radians); centre
    (cx,cy), radii rx/ry, ellipse rotation supplied as cos/sin(phi). The shared
    geometry root for both the path 'A' command and the standalone draw_arc."""
    r = rx if rx > ry else ry
    if tol >= r:                            # a coarse arc: a quarter per chord is enough
        dt_max = math.pi * 0.5
    else:
        x = tol / r                         # tiny, zero, negative or NaN is possible
        if x > 1e-6:
            dt_max = 2.0 * math.acos(1.0 - x)
        elif x > 0.0:
            dt_max = 2.0 * math.sqrt(2.0 * x)   # acos(1-x) ~ sqrt(2x): no underflow to 0
        else:
            dt_max = 0.0                    # zero/negative/NaN tolerance: infinitely fine
    # NO fallback to a cheap chord count: an absurd precision is FEARED below
    nf = abs(dtheta) / dt_max if dt_max > 0.0 else float("inf")
    org.stress(1)
    org.strangeness(nf, _ARC_CHORD_POINT)   # fear the chord count BEFORE int()/allocation
    n = int(math.ceil(nf))
    if n < 1:
        n = 1
    org.stress(1 + n // 64)                 # coarse bulk of the sampling (a chord << 1)
    out = []
    for i in range(n + 1):
        th = theta1 + dtheta * (i / n)
        ex = rx * math.cos(th)
        ey = ry * math.sin(th)
        out.append((cphi * ex - sphi * ey + cx,
                    sphi * ex + cphi * ey + cy))
    return out


def _flatten_arc(p0, rx, ry, phi_deg, fa, fs, p1, tol, pts, org):
    """Append a flattened SVG elliptical arc (endpoint parameterisation) from p0
    to p1. p0 is assumed already in ``pts``; p1 is appended exactly. fa/fs are the
    large-arc and sweep flags (bools). Sampled so chord error stays within ~tol."""
    x1, y1 = p0
    x2, y2 = p1
    if x1 == x2 and y1 == y2:
        return                       # identical endpoints -> arc omitted (spec)
    rx = abs(rx)
    ry = abs(ry)
    if rx == 0.0 or ry == 0.0:
        pts.append((x2, y2))         # zero radius -> straight line (spec)
        return
    phi = math.radians(phi_deg % 360.0)
    cphi = math.cos(phi)
    sphi = math.sin(phi)
    dx = (x1 - x2) * 0.5
    dy = (y1 - y2) * 0.5
    x1p = cphi * dx + sphi * dy
    y1p = -sphi * dx + cphi * dy
    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1.0:
        s = math.sqrt(lam)
        rx *= s
        ry *= s
    rx2 = rx * rx
    ry2 = ry * ry
    x1p2 = x1p * x1p
    y1p2 = y1p * y1p
    num = rx2 * ry2 - rx2 * y1p2 - ry2 * x1p2
    den = rx2 * y1p2 + ry2 * x1p2
    coef = math.sqrt(num / den) if (den > 0.0 and num > 0.0) else 0.0
    if fa == fs:
        coef = -coef
    cxp = coef * (rx * y1p / ry)
    cyp = coef * (-ry * x1p / rx)
    cx_c = cphi * cxp - sphi * cyp + (x1 + x2) * 0.5
    cy_c = sphi * cxp + cphi * cyp + (y1 + y2) * 0.5
    ux = (x1p - cxp) / rx
    uy = (y1p - cyp) / ry
    vx = (-x1p - cxp) / rx
    vy = (-y1p - cyp) / ry
    theta1 = _vec_angle(1.0, 0.0, ux, uy)
    dtheta = _vec_angle(ux, uy, vx, vy)
    if (not fs) and dtheta > 0.0:
        dtheta -= 2.0 * math.pi
    elif fs and dtheta < 0.0:
        dtheta += 2.0 * math.pi
    arc = _arc_points(cx_c, cy_c, rx, ry, cphi, sphi, theta1, dtheta, tol, org)
    # arc[0] coincides with p0 (already in pts); append the rest, endpoint exact
    pts.extend(arc[1:-1])
    pts.append((x2, y2))


# ---------------------------------------------------------------------------
# SVG path-string parser (isolated layer): a "d" string -> the command tuples
# flatten_path eats. Self-charging under the organism: a pre-emptive flinch by
# the string length (parse work scales with it), and every numeric literal is
# gated by its TEXT length before float() -- a pathological number string is
# refused before it is ever converted. Upper/lower case is preserved; flatten_path
# resolves absolute vs relative.
# ---------------------------------------------------------------------------
_SVG_CMD_LETTERS = frozenset("MmLlHhVvCcSsQqTtAaZz")
_SVG_SEPARATORS = frozenset(" \t\r\n,")

def _svg_read_number(d, i, n):
    """Scan one SVG number starting at i; return (text, next_i)."""
    start = i
    if i < n and d[i] in "+-":
        i += 1
    seen = False
    while i < n and d[i].isdigit():
        i += 1; seen = True
    if i < n and d[i] == ".":
        i += 1
        while i < n and d[i].isdigit():
            i += 1; seen = True
    if not seen:
        raise MalformedError("svg path: expected a number at %d" % start)
    if i < n and d[i] in "eE":                 # exponent, only if well-formed
        j = i + 1
        if j < n and d[j] in "+-":
            j += 1
        if j < n and d[j].isdigit():
            i = j + 1
            while i < n and d[i].isdigit():
                i += 1
    return d[start:i], i


def _svg_read_flag(d, i, n):
    """An arc flag is exactly one character, '0' or '1' (may be packed tight)."""
    while i < n and d[i] in _SVG_SEPARATORS:
        i += 1
    if i >= n or d[i] not in "01":
        raise MalformedError("svg path: arc flag must be 0 or 1")
    return (1 if d[i] == "1" else 0), i + 1


def parse_svg_path(d, org=None):
    """Parse an SVG path ``d`` string into the command-tuple list flatten_path
    accepts. Handles implicit command repetition, the implicit lineto after a
    moveto, tight number packing ("10-5", ".5.5"), scientific notation, and the
    single-character arc flags. Pass ``org`` (a Homeostasis) to charge the parse
    on untrusted text (without one, the call is born with its own organism);
    every number literal pays for its length before float()."""
    org = armed(org)   # never a free public op
    if not isinstance(d, str):
        raise MalformedError("svg path must be a string")
    n = len(d)
    org.stress(n or 1)                         # flinch by input size, charged ahead

    def num(i):
        while i < n and d[i] in _SVG_SEPARATORS:
            i += 1
        s, j = _svg_read_number(d, i, n)
        org.numeral_tax(len(s))                # pay for the TEXT length before float()
        return float(s), j

    out = []
    i = 0
    cmd = None
    while i < n:
        ch = d[i]
        if ch in _SVG_SEPARATORS:
            i += 1
            continue
        if ch in _SVG_CMD_LETTERS:
            cmd = ch
            i += 1
            if cmd in "Zz":
                out.append(("Z",))
                cmd = None
            continue
        if cmd is None:
            raise MalformedError("svg path: number before any command at %d" % i)
        base = cmd.upper()
        if base == "A":
            rx, i = num(i); ry, i = num(i); rot, i = num(i)
            large, i = _svg_read_flag(d, i, n)
            sweep, i = _svg_read_flag(d, i, n)
            x, i = num(i); y, i = num(i)
            out.append((cmd, rx, ry, rot, large, sweep, x, y))
        elif base in ("H", "V"):
            v, i = num(i)
            out.append((cmd, v))
        elif base == "C":
            a, i = num(i); b, i = num(i); c, i = num(i)
            e, i = num(i); g, i = num(i); k, i = num(i)
            out.append((cmd, a, b, c, e, g, k))
        elif base in ("S", "Q"):
            a, i = num(i); b, i = num(i); c, i = num(i); e, i = num(i)
            out.append((cmd, a, b, c, e))
        else:                                   # M, L, T -- a coordinate pair
            x, i = num(i); y, i = num(i)
            out.append((cmd, x, y))
            if base == "M":                     # further pairs are implicit linetos
                cmd = "L" if cmd == "M" else "l"
    return out


def flatten_path(path, tolerance=DEFAULT_FLATTEN_TOLERANCE, org=None, limits=DEFAULT):
    """Approximate a vector path as polyline subpaths.

    ``path`` is a sequence of command tuples: ("M",x,y) ("L",x,y) ("H",x) ("V",y)
    ("C",x1,y1,x2,y2,x,y) ("S",x2,y2,x,y) ("Q",x1,y1,x,y) ("T",x,y)
    ("A",rx,ry,x_axis_rotation_deg,large_arc_flag,sweep_flag,x,y) ("Z",).
    Upper-case = absolute, lower-case = relative to the current point.

    Returns a list of (points, closed) where points is a list of (x,y) floats and
    closed marks subpaths terminated by Z. Curves are flattened to ~tolerance px.

    ``path`` may also be an SVG path ``d`` string -- it is parsed here (under the
    same organism) into the tuple form, so every path consumer accepts both.
    """
    if org is None:
        org = Homeostasis(limits)       # self-arm when called directly
    if isinstance(path, str):
        path = parse_svg_path(path, org)
    # The command-parse work scales with len(path); charge it ahead so a huge path
    # burns the budget here. The organism is the wall (no "if len > X" needed).
    org.stress(len(path) or 1)
    tol = float(tolerance)
    if tol <= 0:
        tol = DEFAULT_FLATTEN_TOLERANCE
    subpaths = []
    pts = []
    cur = (0.0, 0.0)
    start = (0.0, 0.0)
    prev_c = None    # last cubic control point (for S reflection)
    prev_q = None    # last quadratic control point (for T reflection)
    have_sub = False

    def flush(closed):
        if len(pts) >= 2:
            subpaths.append((pts, closed))

    for cmd in path:
        if not cmd:
            raise ValueError("empty path command")
        op = cmd[0]
        if not isinstance(op, str) or len(op) != 1:
            raise ValueError("path command must start with a letter")
        o = op.upper()
        rel = op != o
        arity = _PATH_ARITY.get(o)
        if arity is None:
            raise ValueError("unsupported path command: %r" % (op,))
        if len(cmd) - 1 != arity:
            raise ValueError("command %r expects %d args" % (op, arity))
        cx, cy = cur

        if o == "M":
            x, y = float(cmd[1]), float(cmd[2])
            if rel:
                x += cx; y += cy
            flush(False)
            pts = [(x, y)]
            cur = (x, y); start = (x, y); have_sub = True
            prev_c = prev_q = None
            continue

        if not have_sub:
            pts = [cur]; start = cur; have_sub = True

        if o == "L":
            x, y = float(cmd[1]), float(cmd[2])
            if rel:
                x += cx; y += cy
            pts.append((x, y)); cur = (x, y); prev_c = prev_q = None
        elif o == "H":
            x = float(cmd[1]) + (cx if rel else 0.0)
            pts.append((x, cy)); cur = (x, cy); prev_c = prev_q = None
        elif o == "V":
            y = float(cmd[1]) + (cy if rel else 0.0)
            pts.append((cx, y)); cur = (cx, y); prev_c = prev_q = None
        elif o == "C":
            x1, y1, x2, y2, x, y = (float(v) for v in cmd[1:])
            if rel:
                x1 += cx; y1 += cy; x2 += cx; y2 += cy; x += cx; y += cy
            _flatten_cubic((cx, cy), (x1, y1), (x2, y2), (x, y), tol, pts, org)
            cur = (x, y); prev_c = (x2, y2); prev_q = None
        elif o == "S":
            x2, y2, x, y = (float(v) for v in cmd[1:])
            if rel:
                x2 += cx; y2 += cy; x += cx; y += cy
            if prev_c is not None:
                rx = 2.0 * cx - prev_c[0]; ry = 2.0 * cy - prev_c[1]
            else:
                rx, ry = cx, cy
            _flatten_cubic((cx, cy), (rx, ry), (x2, y2), (x, y), tol, pts, org)
            cur = (x, y); prev_c = (x2, y2); prev_q = None
        elif o == "Q":
            x1, y1, x, y = (float(v) for v in cmd[1:])
            if rel:
                x1 += cx; y1 += cy; x += cx; y += cy
            c1 = (cx + 2.0 / 3.0 * (x1 - cx), cy + 2.0 / 3.0 * (y1 - cy))
            c2 = (x + 2.0 / 3.0 * (x1 - x), y + 2.0 / 3.0 * (y1 - y))
            _flatten_cubic((cx, cy), c1, c2, (x, y), tol, pts, org)
            cur = (x, y); prev_q = (x1, y1); prev_c = None
        elif o == "T":
            x, y = float(cmd[1]), float(cmd[2])
            if rel:
                x += cx; y += cy
            if prev_q is not None:
                qx = 2.0 * cx - prev_q[0]; qy = 2.0 * cy - prev_q[1]
            else:
                qx, qy = cx, cy
            c1 = (cx + 2.0 / 3.0 * (qx - cx), cy + 2.0 / 3.0 * (qy - cy))
            c2 = (x + 2.0 / 3.0 * (qx - x), y + 2.0 / 3.0 * (qy - y))
            _flatten_cubic((cx, cy), c1, c2, (x, y), tol, pts, org)
            cur = (x, y); prev_q = (qx, qy); prev_c = None
        elif o == "A":
            rx, ry, rot, fa, fs, x, y = (float(v) for v in cmd[1:])
            if rel:
                x += cx; y += cy
            _flatten_arc((cx, cy), rx, ry, rot, fa != 0.0, fs != 0.0,
                         (x, y), tol, pts, org)
            cur = (x, y); prev_c = prev_q = None
        elif o == "Z":
            flush(True)
            cur = start
            pts = [start]
            have_sub = True
            prev_c = prev_q = None

    flush(False)
    # the command count was charged ahead, but ONE curve command can
    # unfold into many points (a tiny tolerance subdivides hard). Pay for what we
    # actually produced. Calibration: a
    # path holds 4-100 vertices typically, 5-10k when heavy, so ~50-100k is where it
    # turns strange. Below the threshold points are nearly free (a point costs 1/64);
    # past it a shallow exponent grows until ~500k kills a 2e6 reserve outright --
    # -- the FORMULA kills a pathological tolerance; there is no wall behind it.
    produced = 0
    for _p, _c in subpaths:
        produced += len(_p)
    org.stress(1 + produced // 64)
    if produced > _VERTEX_SANE:
        org.stress(int(pow(1.000032, produced - _VERTEX_SANE)))
    return subpaths


def bounds(points, homeostasis=None):
    """Axis-aligned bounding box of a sequence of (x,y) points as
    (min_x, min_y, max_x, max_y), or None if the sequence is empty."""
    homeostasis = armed(homeostasis)   # never a free public op
    homeostasis.stress(1)              # being asked costs (points already in hand)
    it = iter(points)
    try:
        minx, miny = next(it)
    except StopIteration:
        return None
    maxx, maxy = minx, miny
    n = 1
    for x, y in it:
        n += 1
        if x < minx:
            minx = x
        elif x > maxx:
            maxx = x
        if y < miny:
            miny = y
        elif y > maxy:
            maxy = y
    homeostasis.stress(1 + n // 4096)  # coarse per-point sweep (no allocation)
    return (minx, miny, maxx, maxy)


def path_bounds(path, tolerance=DEFAULT_FLATTEN_TOLERANCE, homeostasis=None):
    """Axis-aligned bounding box of a path after flattening (curves and arcs
    included) as (min_x, min_y, max_x, max_y), or None if it has no points.
    Public geometry helper -- also the basis for object-bounding-box gradients."""
    homeostasis = armed(homeostasis)   # never a free public op
    homeostasis.stress(1)
    box = None
    for pts, _closed in flatten_path(path, tolerance, org=homeostasis):  # curve expansion pays
        b = bounds(pts, homeostasis=homeostasis)
        if b is None:
            continue
        if box is None:
            box = b
        else:
            box = (min(box[0], b[0]), min(box[1], b[1]),
                   max(box[2], b[2]), max(box[3], b[3]))
    return box


def draw_path(buf, width, height, path, color, thickness=1,
              tolerance=DEFAULT_FLATTEN_TOLERANCE, clip=None, org=None,
              limits=DEFAULT):
    """Flatten ``path`` and stroke each subpath (closed ones link back to start).
    Convenience over flatten_path + draw_polyline."""
    _check_target(buf, width, height, len(color))   # integrity first
    if org is None:
        org = Homeostasis(limits)       # ONE organism for the whole path
    org.fear_coords(thickness)   # caller's numbers feared before any arithmetic
    org.stress(1)
    for points, closed in flatten_path(path, tolerance, org=org):
        draw_polyline(buf, width, height, points, color, thickness, closed, clip, org=org)


def draw_arc(buf, width, height, cx, cy, rx, ry, rotation, start_deg, sweep_deg,
             color, thickness=1, tolerance=DEFAULT_FLATTEN_TOLERANCE, clip=None,
             org=None, limits=DEFAULT):
    """Stroke a standalone elliptical arc, centre-parameterised (no path context):
    centre (cx,cy), radii rx/ry, ellipse ``rotation`` in degrees, swept from
    ``start_deg`` by ``sweep_deg`` degrees (sign sets direction). 0 deg is the +x
    axis; +y is downward. Shares the arc sampler with the path 'A' command."""
    _check_target(buf, width, height, len(color))   # integrity first
    if org is None:
        org = Homeostasis(limits)       # self-arm when called directly
    org.fear_coords(cx, cy, rx, ry, thickness)   # caller's numbers feared before any arithmetic
    org.stress(1)
    # the flattened point COUNT is derived from the radii and tolerance,
    # so pay for their magnitude before _arc_points() materialises anything.
    _charge_coord_magnitude(org, cx, cy, rx, ry)
    rx = abs(float(rx))
    ry = abs(float(ry))
    if rx == 0.0 or ry == 0.0:
        return
    tol = float(tolerance)
    if tol <= 0:
        tol = DEFAULT_FLATTEN_TOLERANCE
    phi = math.radians(float(rotation))
    pts = _arc_points(float(cx), float(cy), rx, ry, math.cos(phi), math.sin(phi),
                      math.radians(float(start_deg)), math.radians(float(sweep_deg)), tol, org)
    draw_polyline(buf, width, height, pts, color, thickness, False, clip, org=org)


# --------------------------------------------------------------------------
# Scanline polygon / path fill (even-odd or nonzero winding). Format-agnostic:
# spans are written as raw colour runs, so every pixel format works unchanged.
# Fill is a REPLACE (alpha included), matching fill_rect / fill_ellipse. Edges
# are built once and kept in an active set as the scanline descends -- no
# bounding-box scan. Rings are implicitly closed; horizontal and non-finite
# edges are dropped. Sampling is at pixel centres (scanline yy+0.5).
# --------------------------------------------------------------------------

# Point for the edge count of ONE fill: a detailed map / glyph run is ~1M edges
# (heavy-honest); x10 -> 10M. Past it the edge count is feared (strangeness), ~2x is
# dead. The edge list's memory is charged to cortisol in advance from the vertex
# count and released when the fill ends (the callers' scope).
_FILL_EDGE_POINT = 10_000_000
_EDGE_BYTES = 5 * 32 + 64          # 5 numbers + the list object, conservatively


def _build_fill_edges(subpaths, org):
    """edges: [ymin, ymax, x_at_ymin, dxdy, winddir]; plus global (ymin, ymax).
    The edge count is bounded by the vertex count, known BEFORE building: fear
    it and charge the whole list's memory in advance, rounded toward danger (the
    horizontal edges that get skipped are paid for too). The caller's scope releases
    the cortisol."""
    nv = sum(len(r) for r in subpaths)
    org.strangeness(nv, _FILL_EDGE_POINT)
    org.charge(nv * _EDGE_BYTES)
    edges = []
    gymin = None
    gymax = None
    for ring in subpaths:
        n = len(ring)
        if n < 3:
            continue
        for i in range(n):
            x0, y0 = ring[i]
            x1, y1 = ring[i + 1] if i + 1 < n else ring[0]
            if y0 == y1:
                continue
            if not (math.isfinite(x0) and math.isfinite(y0)
                    and math.isfinite(x1) and math.isfinite(y1)):
                continue
            if y0 < y1:
                ya, xa, yb = y0, x0, y1
                dxdy = (x1 - x0) / (y1 - y0)
                wind = 1
            else:
                ya, xa, yb = y1, x1, y0
                dxdy = (x0 - x1) / (y0 - y1)
                wind = -1
            edges.append([ya, yb, xa, dxdy, wind])
            if gymin is None or ya < gymin:
                gymin = ya
            if gymax is None or yb > gymax:
                gymax = yb
    return edges, gymin, gymax


def _fill_span(buf, row_off, xa, xb, color, bpp, cx0, cxe):
    # pixels whose centre i+0.5 lies in [xa, xb): i in [ceil(xa-0.5), ceil(xb-0.5))
    if not (math.isfinite(xa) and math.isfinite(xb)):
        return                       # pathological inf/nan crossing -> skip span
    x0 = int(math.ceil(xa - 0.5))
    x1 = int(math.ceil(xb - 0.5))
    if x0 < cx0:
        x0 = cx0
    if x1 > cxe:
        x1 = cxe
    if x1 <= x0:
        return
    off = row_off + x0 * bpp
    buf[off:off + (x1 - x0) * bpp] = color * (x1 - x0)


def _fill_polygons(buf, width, height, subpaths, color, rule="nonzero", clip=None, span_fn=None, org=None):
    need_organism(org, "_fill_polygons")   # internal layer, organism must be threaded
    if rule not in ("nonzero", "evenodd"):
        raise ValueError("rule must be 'nonzero' or 'evenodd'")
        # Pre-emptive flinch by crude input size, BEFORE building the edge list:
        # a malicious vertex count burns the budget here; the edge list itself is
        # charged to cortisol as it grows and feared past its point.
    org.stress(sum(len(sp) for sp in subpaths) or 1)
    with org.scope():               # releases the edge-list cortisol on ANY exit
        edges, gymin, gymax = _build_fill_edges(subpaths, org)
        if not edges:
            return
        bpp = len(color)
        stride = width * bpp

        cx0, cy0, cxe, cye = 0, 0, width, height
        if clip is not None:
            cx0, cy0, cxe, cye = clip
            if cx0 < 0:
                cx0 = 0
            if cy0 < 0:
                cy0 = 0
            if cxe > width:
                cxe = width
            if cye > height:
                cye = height

        y_start = int(math.floor(gymin))
        y_end = int(math.ceil(gymax))
        if y_start < cy0:
            y_start = cy0
        if y_start < 0:
            y_start = 0
        if y_end > cye:
            y_end = cye
        if y_end > height:
            y_end = height

        edges.sort(key=lambda e: e[0])
        ne = len(edges)
        ptr = 0
        active = []

        if y_end > y_start:
            org.stress(y_end - y_start)     # area axis: coarse, one per scanline row

        for yy in range(y_start, y_end):
            yc = yy + 0.5
            while ptr < ne and edges[ptr][0] <= yc:
                active.append(edges[ptr])
                ptr += 1
            if active:
                active = [e for e in active if e[1] > yc]
            if not active:
                continue
            xs = [(e[2] + (yc - e[0]) * e[3], e[4]) for e in active]
            xs.sort(key=lambda c: c[0])
            row_off = yy * stride
            m = len(xs)
            if rule == "evenodd":
                k = 0
                while k + 1 < m:
                    if span_fn is None:
                        _fill_span(buf, row_off, xs[k][0], xs[k + 1][0], color, bpp, cx0, cxe)
                    else:
                        span_fn(yy, row_off, xs[k][0], xs[k + 1][0], cx0, cxe)
                    k += 2
            else:
                wind = 0
                for k in range(m - 1):
                    wind += xs[k][1]
                    if wind != 0:
                        if span_fn is None:
                            _fill_span(buf, row_off, xs[k][0], xs[k + 1][0], color, bpp, cx0, cxe)
                        else:
                            span_fn(yy, row_off, xs[k][0], xs[k + 1][0], cx0, cxe)


def _accumulate_span(acc, dif, xa, xb, weight, cx0, cxe):
    """Add analytic horizontal coverage of span [xa,xb) for ONE of K Y-subrows.

    Edge pixels take a fractional share directly in ``acc``; the INTERIOR is not
    touched per pixel -- it is recorded as two deltas in the difference array
    ``dif`` (+weight where it starts, -weight where it ends) and materialised by a
    single prefix pass over the row later. Without this a wide shape would cost
    K x width additions per row, which made full-canvas AA fills ~1000x slower.
    Returns the (first, last+1) pixel range touched, or None."""
    if not (math.isfinite(xa) and math.isfinite(xb)):
        return None
    if xa < cx0:
        xa = cx0
    if xb > cxe:
        xb = cxe
    if xb <= xa:
        return None
    ixa = int(math.floor(xa))
    ixb = int(math.floor(xb))
    if ixa == ixb:
        acc[ixa] += weight * (xb - xa)          # span inside a single pixel
        return (ixa, ixa + 1)
    acc[ixa] += weight * (ixa + 1 - xa)         # left partial pixel
    if ixb > ixa + 1:                            # interior: O(1) via deltas
        dif[ixa + 1] += weight
        dif[ixb] -= weight
    if ixb < cxe:
        acc[ixb] += weight * (xb - ixb)         # right partial pixel
        return (ixa, ixb + 1)
    return (ixa, ixb)


def _gamma_tables():
    """The sRGB<->linear LUTs (built once, lazily) reused from the resize module:
    ``lin[srgb_byte] -> linear 0..65535`` and ``delin[linear] -> srgb_byte``."""
    from . import _resize                       # lazy: _resize imports _draw
    _resize._ensure_tables()                    # builds the tables on first use
    lin, delin = _resize.LIN8_16, _resize.DELIN16_8
    # cheap invariant: a wrong/shadowed table (e.g. a foreign _srgb_to_linear built
    # over the wrong domain) is caught HERE, not by debugging off-colour pictures.
    if lin[0] != 0 or lin[255] != 65535:
        raise RuntimeError(
            "sRGB->linear LUT is corrupt (lin[0]=%d lin[255]=%d, expected 0/65535) "
            "-- a name collision built it wrong" % (lin[0], lin[255]))
    return lin, delin


_COV_EPS = 1e-9                  # coverage below this counts as zero
_COV_FULL = 1.0 - 1e-9           # above this as solid (weight 1/K is exact for K = 2^n)
_SPARSE_FACTOR = 3               # the sparse route pays while there are few breakpoints


def _blend_cov_dense(buf, row_off, acc, dif, x0, x1, color, bpp):
    """Dense face of the rasteriser: many spans on this row (text), so we walk pixels.
    Coverage is materialised INLINE from the difference array -- no separate prefix
    pass, and the caller resets only the breakpoints. Runs of full coverage are found
    by the absence of deltas, so the interior is still one slice assignment."""
    nch = 3 if bpp >= 3 else bpp
    has_a = bpp == 4
    src_a = (color[3] / 255.0) if has_a else 1.0   # source alpha is a COVERAGE factor,
    opaque = src_a >= _COV_FULL                     # not a value to write (source-over)
    run = 0.0
    x = x0
    while x < x1:
        run += dif[x]
        c = acc[x] + run
        if c <= _COV_EPS:
            x += 1
            continue
        if c >= _COV_FULL and opaque:            # fast slice ONLY when fully opaque
            xs = x
            x += 1
            while x < x1 and dif[x] == 0.0 and acc[x] == 0.0:
                x += 1                           # coverage cannot change without a delta
            buf[row_off + xs * bpp:row_off + x * bpp] = color * (x - xs)
            continue
        if c > 1.0:
            c = 1.0
        sa = c * src_a                           # effective source alpha (AA x src alpha)
        off = row_off + x * bpp
        if has_a:                                # straight-alpha source-over (any dst alpha)
            da = buf[off + 3] / 255.0
            oa = sa + da - sa * da
            if oa <= 1e-9:
                buf[off + 3] = 0
                x += 1
                continue
            wd = da * (1.0 - sa)
            r = 1.0 / oa
            for k in range(nch):
                buf[off + k] = int((color[k] * sa + buf[off + k] * wd) * r + 0.5)
            buf[off + 3] = int(oa * 255.0 + 0.5)
        else:
            inv = 1.0 - sa
            for k in range(nch):
                buf[off + k] = int(buf[off + k] * inv + color[k] * sa + 0.5)
            if bpp == 2:
                buf[off + 1] = int(buf[off + 1] * inv + color[1] * sa + 0.5)
        x += 1


def _blend_cov_dense_gamma(buf, row_off, acc, dif, x0, x1, color, bpp, lin, delin):
    """Same, fractional pixels blended in linear light."""
    nch = 3 if bpp >= 3 else 1
    has_a = bpp == 4
    src_a = (color[3] / 255.0) if has_a else 1.0
    opaque = src_a >= _COV_FULL
    run = 0.0
    x = x0
    while x < x1:
        run += dif[x]
        c = acc[x] + run
        if c <= _COV_EPS:
            x += 1
            continue
        if c >= _COV_FULL and opaque:
            xs = x
            x += 1
            while x < x1 and dif[x] == 0.0 and acc[x] == 0.0:
                x += 1
            buf[row_off + xs * bpp:row_off + x * bpp] = color * (x - xs)
            continue
        if c > 1.0:
            c = 1.0
        sa = c * src_a
        off = row_off + x * bpp
        if has_a:                                # straight-alpha source-over, RGB in linear
            da = buf[off + 3] / 255.0
            oa = sa + da - sa * da
            if oa <= 1e-9:
                buf[off + 3] = 0
                x += 1
                continue
            wd = da * (1.0 - sa)
            r = 1.0 / oa
            for k in range(nch):
                buf[off + k] = delin[int((lin[color[k]] * sa + lin[buf[off + k]] * wd) * r)]
            buf[off + 3] = int(oa * 255.0 + 0.5)
        else:
            inv = 1.0 - sa
            for k in range(nch):
                buf[off + k] = delin[int(lin[buf[off + k]] * inv + lin[color[k]] * sa)]
            if bpp == 2:
                buf[off + 1] = int(buf[off + 1] * inv + color[1] * sa + 0.5)
        x += 1


def _blend_cov_dense_src(buf, row_off, acc, dif, x0, x1, src, src_off, bpp, lin, delin):
    """Same, colour AND alpha taken per-pixel from a rendered gradient buffer. A
    gradient can be translucent (stop-opacity), so each pixel is source-over
    composited; only fully opaque source pixels take the fast per-pixel copy."""
    has_a = bpp == 4
    nch = 3 if bpp >= 3 else 1
    run = 0.0
    x = x0
    while x < x1:
        run += dif[x]
        c = acc[x] + run
        if c <= _COV_EPS:
            x += 1
            continue
        if c > 1.0:
            c = 1.0
        off = row_off + x * bpp
        soff = src_off + x * bpp
        sa = c * ((src[soff + 3] / 255.0) if has_a else 1.0)
        if sa >= _COV_FULL:                       # opaque source pixel, full coverage -> copy
            buf[off:off + bpp] = src[soff:soff + bpp]
            x += 1
            continue
        if has_a:                                 # straight-alpha source-over (any dst alpha)
            da = buf[off + 3] / 255.0
            oa = sa + da - sa * da
            if oa <= 1e-9:
                buf[off + 3] = 0
                x += 1
                continue
            wd = da * (1.0 - sa)
            r = 1.0 / oa
            if lin is None:
                for k in range(nch):
                    buf[off + k] = int((src[soff + k] * sa + buf[off + k] * wd) * r + 0.5)
            else:
                for k in range(nch):
                    buf[off + k] = delin[int((lin[src[soff + k]] * sa + lin[buf[off + k]] * wd) * r)]
            buf[off + 3] = int(oa * 255.0 + 0.5)
        else:
            inv = 1.0 - sa
            if lin is None:
                for k in range(nch):
                    buf[off + k] = int(buf[off + k] * inv + src[soff + k] * sa + 0.5)
            else:
                for k in range(nch):
                    buf[off + k] = delin[int(lin[buf[off + k]] * inv + lin[src[soff + k]] * sa)]
        x += 1


def _blend_cov_spans(buf, row_off, spans, color, bpp):
    """Composite one row given as CONSTANT-COVERAGE spans (x0, x1, cov).

    This is the fast face of the coverage rasteriser: the interior of a shape arrives
    as a single span with cov == 1 and is written by ONE slice assignment (C speed),
    instead of being walked pixel by pixel to find where the run ends. Only the few
    fractional spans near the edges do arithmetic. sRGB, no gamma."""
    if bpp < 3:                                  # grayscale
        for x0, x1, c in spans:
            if c >= _COV_FULL:
                buf[row_off + x0 * bpp:row_off + x1 * bpp] = color * (x1 - x0)
                continue
            inv = 1.0 - c
            for x in range(x0, x1):
                off = row_off + x * bpp
                for k in range(bpp):
                    buf[off + k] = int(buf[off + k] * inv + color[k] * c + 0.5)
        return
    cb = color[0]; cg = color[1]; cr = color[2]
    has_a = bpp == 4
    src_a = (color[3] / 255.0) if has_a else 1.0
    opaque = src_a >= _COV_FULL
    for x0, x1, c in spans:
        if c >= _COV_FULL and opaque:
            buf[row_off + x0 * bpp:row_off + x1 * bpp] = color * (x1 - x0)
            continue
        sa = (1.0 if c > 1.0 else c) * src_a         # effective source alpha
        if not has_a:
            inv = 1.0 - sa
            for x in range(x0, x1):
                off = row_off + x * bpp
                buf[off] = int(buf[off] * inv + cb * sa + 0.5)
                buf[off + 1] = int(buf[off + 1] * inv + cg * sa + 0.5)
                buf[off + 2] = int(buf[off + 2] * inv + cr * sa + 0.5)
            continue
        for x in range(x0, x1):                       # straight-alpha source-over (any dst)
            off = row_off + x * bpp
            da = buf[off + 3] / 255.0
            oa = sa + da - sa * da
            if oa <= 1e-9:
                buf[off + 3] = 0
                continue
            wd = da * (1.0 - sa); r = 1.0 / oa
            buf[off] = int((cb * sa + buf[off] * wd) * r + 0.5)
            buf[off + 1] = int((cg * sa + buf[off + 1] * wd) * r + 0.5)
            buf[off + 2] = int((cr * sa + buf[off + 2] * wd) * r + 0.5)
            buf[off + 3] = int(oa * 255.0 + 0.5)


def _blend_cov_spans_gamma(buf, row_off, spans, color, bpp, lin, delin):
    """Same, blending fractional spans in LINEAR light. Full spans are pure colour,
    so they need no conversion -- gamma stays free where it can be."""
    if bpp < 3:
        lc0 = lin[color[0]]
        for x0, x1, c in spans:
            if c >= _COV_FULL:
                buf[row_off + x0 * bpp:row_off + x1 * bpp] = color * (x1 - x0)
                continue
            inv = 1.0 - c
            for x in range(x0, x1):
                off = row_off + x * bpp
                buf[off] = delin[int(lin[buf[off]] * inv + lc0 * c)]
                if bpp == 2:
                    buf[off + 1] = int(buf[off + 1] * inv + color[1] * c + 0.5)
        return
    cb = color[0]; cg = color[1]; cr = color[2]
    has_a = bpp == 4
    src_a = (color[3] / 255.0) if has_a else 1.0
    opaque = src_a >= _COV_FULL
    lcb = lin[cb]; lcg = lin[cg]; lcr = lin[cr]
    for x0, x1, c in spans:
        if c >= _COV_FULL and opaque:
            buf[row_off + x0 * bpp:row_off + x1 * bpp] = color * (x1 - x0)
            continue
        sa = (1.0 if c > 1.0 else c) * src_a
        if not has_a:
            inv = 1.0 - sa
            for x in range(x0, x1):
                off = row_off + x * bpp
                buf[off] = delin[int(lin[buf[off]] * inv + lcb * sa)]
                buf[off + 1] = delin[int(lin[buf[off + 1]] * inv + lcg * sa)]
                buf[off + 2] = delin[int(lin[buf[off + 2]] * inv + lcr * sa)]
            continue
        for x in range(x0, x1):                       # straight-alpha source-over, linear RGB
            off = row_off + x * bpp
            da = buf[off + 3] / 255.0
            oa = sa + da - sa * da
            if oa <= 1e-9:
                buf[off + 3] = 0
                continue
            wd = da * (1.0 - sa); r = 1.0 / oa
            buf[off] = delin[int((lcb * sa + lin[buf[off]] * wd) * r)]
            buf[off + 1] = delin[int((lcg * sa + lin[buf[off + 1]] * wd) * r)]
            buf[off + 2] = delin[int((lcr * sa + lin[buf[off + 2]] * wd) * r)]
            buf[off + 3] = int(oa * 255.0 + 0.5)


def _blend_cov_spans_src(buf, row_off, spans, src, src_off, bpp, lin, delin):
    """Same, colour AND alpha per-pixel from a rendered gradient. A gradient can be
    translucent (stop-opacity), so each pixel is source-over composited; only fully
    opaque source pixels take the fast per-pixel copy."""
    has_a = bpp == 4
    nch = 3 if bpp >= 3 else 1
    for x0, x1, c in spans:
        cc = 1.0 if c > 1.0 else c
        for x in range(x0, x1):
            off = row_off + x * bpp
            soff = src_off + x * bpp
            sa = cc * ((src[soff + 3] / 255.0) if has_a else 1.0)
            if sa >= _COV_FULL:                       # opaque source pixel -> copy
                buf[off:off + bpp] = src[soff:soff + bpp]
                continue
            if has_a:                                 # straight-alpha source-over
                da = buf[off + 3] / 255.0
                oa = sa + da - sa * da
                if oa <= 1e-9:
                    buf[off + 3] = 0
                    continue
                wd = da * (1.0 - sa); r = 1.0 / oa
                if lin is None:
                    for k in range(nch):
                        buf[off + k] = int((src[soff + k] * sa + buf[off + k] * wd) * r + 0.5)
                else:
                    for k in range(nch):
                        buf[off + k] = delin[int((lin[src[soff + k]] * sa + lin[buf[off + k]] * wd) * r)]
                buf[off + 3] = int(oa * 255.0 + 0.5)
            else:
                inv = 1.0 - sa
                if lin is None:
                    for k in range(nch):
                        buf[off + k] = int(buf[off + k] * inv + src[soff + k] * sa + 0.5)
                else:
                    for k in range(nch):
                        buf[off + k] = delin[int(lin[buf[off + k]] * inv + lin[src[soff + k]] * sa)]
                if bpp == 2:
                    buf[off + 1] = int(buf[off + 1] * inv + src[soff + 1] * sa + 0.5)


_AA_SAMPLES_4 = (0.125, 0.375, 0.625, 0.875)     # K=4 subrows inside one pixel
_COV_ROW_BATCH = 64              # pixel rows between serotonin batches


def _aa_y_samples(samples, org=None):
    """Build the K sub-row offsets, charging for K FIRST: ``samples`` is
    a public parameter, and the tuple below is built out of it -- 1e9 subrows would be
    a memory bomb before a single pixel is drawn. K=4 is free; absurd K burns the
    reserve before it materialises."""
    need_organism(org, "_aa_y_samples")   # internal layer, organism must be threaded
    samples = int(samples)
    bits = samples.bit_length() if samples > 0 else 1
    org.stress(int(pow(2.0, min(max(bits - 5, 0), 64))))
    if samples == 4:
        return _AA_SAMPLES_4
    if samples < 1:
        samples = 1
    step = 1.0 / samples
    return tuple((i + 0.5) * step for i in range(samples))


def fill_polygons_aa(buf, width, height, subpaths, color, rule="nonzero", clip=None,
                     samples=4, gamma=True, org=None):
    """Anti-aliased polygon fill (variant B): K Y-subrows + analytic X coverage,
    composited onto ``buf`` by coverage. ``color`` is a bytes of bpp bytes.
    ``samples`` = K subrows per pixel row (4 by default); ``gamma`` blends edge
    pixels in linear light. Shapes with several rings must be filled in ONE call
    (coverage is accumulated across all of them per row) -- otherwise touching
    edges would darken at the seam."""
    need_organism(org, "fill_polygons_aa")   # internal layer, organism must be threaded
    # blends BYTES by coverage: only 8-bit targets (a packed colour of 1/3/4 bytes;
    # 4 = bgra8). Wide formats reach here only as a gray8 coverage mask.
    _check_target(buf, width, height, len(color), True)
    bpp = len(color)
    nc = _native.native_core()
    if nc is not None and isinstance(buf, bytearray) and 1 <= bpp <= 4:
        # native handles both gamma modes (proven byte-identical); Python otherwise
        lin, delin = _gamma_tables() if gamma else (None, None)
        _native.nat_fill(nc, buf, width, height, bpp, subpaths, color, rule, clip,
                         int(samples), lin, delin, org)
        return
    y_samples = _aa_y_samples(samples, org)
    if gamma:
        lin, delin = _gamma_tables()

        def blend_row(yy, acc, dif, x0, x1):
            _blend_cov_dense_gamma(buf, yy * width * bpp, acc, dif, x0, x1,
                                   color, bpp, lin, delin)

        def blend_spans(yy, spans):
            _blend_cov_spans_gamma(buf, yy * width * bpp, spans, color, bpp, lin, delin)
    else:
        def blend_row(yy, acc, dif, x0, x1):
            _blend_cov_dense(buf, yy * width * bpp, acc, dif, x0, x1, color, bpp)

        def blend_spans(yy, spans):
            _blend_cov_spans(buf, yy * width * bpp, spans, color, bpp)

    _fill_polygons_coverage(width, height, subpaths, rule, clip, y_samples,
                            blend_row, org, blend_spans)


def _fill_polygons_coverage(width, height, subpaths, rule, clip, y_samples,
                            blend_row, org=None, blend_spans=None):
    """Variant-B coverage rasteriser: for each pixel row, sample K Y-subrows
    (``y_samples`` = offsets within the pixel, e.g. 0.125/0.375/0.625/0.875),
    accumulate analytic X-coverage of each winding span into a per-row buffer, then
    hand the finished coverage row to ``blend_row(yy, cov, cx0, cxe)`` which composites
    it onto the target. Does NOT touch the sharp _fill_polygons path. Coverage in
    cov[x] is in [0,1] (may exceed slightly on self-overlap; caller clamps)."""
    need_organism(org, "_fill_polygons_coverage")   # internal layer, organism must be threaded
    if rule not in ("nonzero", "evenodd"):
        raise ValueError("rule must be 'nonzero' or 'evenodd'")
    K = len(y_samples)
        # charge in the SAME unit as the hard-edge path (vertices),
        # scaled by K because coverage does K scanline passes over the same edge set.
        # Per-row work stays covered by the log-of-canvas reserve, exactly as for
        # _fill_polygons -- charging rows*K linearly would burn honest small fills
        # (the reserve grows logarithmically, rows linearly): fix the formula, not
        # the hormone. An absurd K still burns out, proportionally.
    org.stress((sum(len(sp) for sp in subpaths) or 1) * K)
    with org.scope():               # releases the edge-list cortisol on ANY exit
        edges, gymin, gymax = _build_fill_edges(subpaths, org)
        if not edges:
            return
        cx0, cy0, cxe, cye = 0, 0, width, height
        if clip is not None:
            cx0, cy0, cxe, cye = clip
            if cx0 < 0:
                cx0 = 0
            if cy0 < 0:
                cy0 = 0
            if cxe > width:
                cxe = width
            if cye > height:
                cye = height
        y_start = int(math.floor(gymin))
        y_end = int(math.ceil(gymax))
        if y_start < cy0:
            y_start = cy0
        if y_start < 0:
            y_start = 0
        if y_end > cye:
            y_end = cye
        if y_end > height:
            y_end = height
        weight = 1.0 / K
        acc = [0.0] * (width + 1)                    # fractional edge contributions
        dif = [0.0] * (width + 2)                    # interior deltas (difference array)
        bps = []                                     # breakpoints of this row's coverage
        bps_append = bps.append
        spans = []                                   # reused: (x0, x1, constant coverage)
        # Active edge table: y grows monotonically over rows and subrows, so edges are
        # admitted once (sorted by ymin) and dropped when they expire. Without it every
        # subrow rescanned ALL edges -- an ellipse (~100 edges, 2 of them active) cost
        # 50x more than it should.
        edges.sort(key=lambda e: e[0])
        nedges = len(edges)
        ei = 0
        active = []
        row_batch = 0
        next_row = y_start + _COV_ROW_BATCH           # the row loop is hot
        for yy in range(y_start, y_end):
            if yy >= next_row:
                row_batch += 1
                org.stress(int(pow(1.0001, row_batch)))
                next_row += _COV_ROW_BATCH
            rx0 = cxe                                # touched range for THIS row
            rx1 = cx0
            for offset in y_samples:
                yc = yy + offset
                while ei < nedges and edges[ei][0] <= yc:
                    active.append(edges[ei])
                    ei += 1
                if active:
                    active = [e for e in active if e[1] > yc]
                if not active:
                    continue
                xs = [(e[2] + (yc - e[0]) * e[3], e[4]) for e in active]
                xs.sort()                            # tuples sort by x first: no lambda call
                m = len(xs)
                # _accumulate_span is INLINED below (it stays above as the readable
                # reference). Text renders thousands of spans per fill and a python call
                # per span dominated the cost -- same lesson as the JPEG Huffman inline.
                if rule == "evenodd":
                    k = 0
                    while k + 1 < m:
                        xa = xs[k][0]
                        xb = xs[k + 1][0]
                        k += 2
                        if xa != xa or xb != xb:     # NaN (inf is handled by the clamps)
                            continue
                        if xa < cx0:
                            xa = cx0
                        if xb > cxe:
                            xb = cxe
                        if xb <= xa:
                            continue
                        ixa = int(xa)
                        ixb = int(xb)
                        if ixa == ixb:
                            acc[ixa] += weight * (xb - xa)
                            bps_append(ixa)
                            hi = ixa + 1
                        else:
                            acc[ixa] += weight * (ixa + 1 - xa)
                            bps_append(ixa)
                            if ixb > ixa + 1:
                                dif[ixa + 1] += weight
                                dif[ixb] -= weight
                                bps_append(ixa + 1)
                            if ixb < cxe:
                                acc[ixb] += weight * (xb - ixb)
                                hi = ixb + 1
                            else:
                                hi = ixb
                            bps_append(ixb)          # once: covers both the delta and the edge
                        if ixa < rx0:
                            rx0 = ixa
                        if hi > rx1:
                            rx1 = hi
                else:
                    wind = 0
                    for k in range(m - 1):
                        wind += xs[k][1]
                        if wind == 0:
                            continue
                        xa = xs[k][0]
                        xb = xs[k + 1][0]
                        if xa != xa or xb != xb:
                            continue
                        if xa < cx0:
                            xa = cx0
                        if xb > cxe:
                            xb = cxe
                        if xb <= xa:
                            continue
                        ixa = int(xa)
                        ixb = int(xb)
                        if ixa == ixb:
                            acc[ixa] += weight * (xb - xa)
                            bps_append(ixa)
                            hi = ixa + 1
                        else:
                            acc[ixa] += weight * (ixa + 1 - xa)
                            bps_append(ixa)
                            if ixb > ixa + 1:
                                dif[ixa + 1] += weight
                                dif[ixb] -= weight
                                bps_append(ixa + 1)
                            if ixb < cxe:
                                acc[ixb] += weight * (xb - ixb)
                                hi = ixb + 1
                            else:
                                hi = ixb
                            bps_append(ixb)          # once: covers both the delta and the edge
                        if ixa < rx0:
                            rx0 = ixa
                        if hi > rx1:
                            rx1 = hi
            if rx1 > rx0:
                nb = len(bps)
                if blend_spans is not None and nb and nb * _SPARSE_FACTOR < (rx1 - rx0):
                    # SPARSE: coverage is piecewise constant and we already know every
                    # break. Walk the breaks, hand the blender constant-coverage spans --
                    # the interior becomes ONE slice assignment instead of a pixel walk.
                    bps.sort()                       # in place: no set(), no new list
                    run = 0.0
                    prev = rx0
                    last = -1
                    del spans[:]
                    for x in bps:
                        if x == last:                # duplicates: ixb of one span = ixa of next
                            continue
                        last = x
                        if x >= cxe:
                            break
                        if x > prev and run > _COV_EPS:
                            spans.append((prev, x, run if run < 1.0 else 1.0))
                        run += dif[x]                # the delta applies FROM x onwards
                        c = acc[x] + run             # ... so it lands on this pixel too
                        if c > _COV_EPS:
                            spans.append((x, x + 1, c if c < 1.0 else 1.0))
                        prev = x + 1
                    if prev < rx1 and run > _COV_EPS:
                        spans.append((prev, rx1, run if run < 1.0 else 1.0))
                    if spans:
                        blend_spans(yy, spans)
                else:
                    # DENSE: many spans on this row (text is the case) -- sorting the
                    # breaks would cost more than walking the pixels. Coverage is
                    # materialised inside the blender, so this is ONE pass too.
                    blend_row(yy, acc, dif, rx0, rx1)
                for x in bps:                        # reset only the breaks we touched
                    acc[x] = 0.0
                    dif[x] = 0.0
                del bps[:]
            elif bps:
                del bps[:]


def fill_polygon(buf, width, height, points, color, rule="nonzero", clip=None,
                 limits=DEFAULT, homeostasis=None):
    """Fill a single polygon (sequence of (x,y), implicitly closed) by scanline."""
    _check_target(buf, width, height, len(color))   # integrity first
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    org.stress(1)                          # being asked already costs
    _fill_polygons(buf, width, height, [points], color, rule, clip, org=org)


def fill_path(buf, width, height, path, color, rule="nonzero",
              tolerance=DEFAULT_FLATTEN_TOLERANCE, clip=None, limits=DEFAULT,
              homeostasis=None):
    """Flatten a vector path and fill it. Every subpath is treated as closed;
    holes / compound shapes resolve via the fill ``rule`` ('nonzero'|'evenodd')."""
    _check_target(buf, width, height, len(color))   # integrity first
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    org.stress(1)
    subpaths = [pts for pts, _closed in flatten_path(path, tolerance, org=org)]
    _fill_polygons(buf, width, height, subpaths, color, rule, clip, org=org)


def _subpaths_bounds(subpaths, org):
    """Union axis-aligned bounding box over a list of point-lists, or None."""
    box = None
    for pts in subpaths:
        b = bounds(pts, homeostasis=org)
        if b is None:
            continue
        box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]),
                                     max(box[2], b[2]), max(box[3], b[3]))
    return box


def _autofit_geom(gtype, bbox):
    """Default gradient geometry fitted to a bbox (used when a GradientBrush has
    no explicit geometry): linear spans left->right, radial is centred, conic
    starts at +x. Returned in the same coordinate space as ``bbox``."""
    minx, miny, maxx, maxy = bbox
    cx = (minx + maxx) * 0.5
    cy = (miny + maxy) * 0.5
    if gtype == "linear":
        return ((minx, cy), (maxx, cy))
    if gtype == "radial":
        bw = maxx - minx
        bh = maxy - miny
        r = 0.5 * (bw if bw > bh else bh)
        return (cx, cy, r if r > 0.0 else 1.0)
    if gtype == "conic":
        return (cx, cy, 0.0)
    return None


def _offset_geom(gtype, geom, dx, dy):
    """Shift userSpace gradient geometry into a scratch buffer whose origin is
    (dx, dy) in canvas coordinates."""
    if gtype == "linear":
        (x0, y0), (x1, y1) = geom
        return ((x0 - dx, y0 - dy), (x1 - dx, y1 - dy))
    if gtype == "radial" or gtype == "conic":
        return (geom[0] - dx, geom[1] - dy, geom[2])
    return geom


_WU_BATCH = 4096                 # pixels walked between serotonin batches
_RASTER_BATCH = 4096             # same, for the hard-edge Bresenham walks
_COORD_SANE_BITS = 20            # a canvas coordinate past ~1e6 px is absurd already
# Vertices in ONE path: 4-100 typical, 5-10k when heavy (a vector map, a logo), so
# 50-100k is where it turns strange. Below this a vertex is
# nearly free; past it the exponent below grows until ~500k exhausts a 2e6 reserve.
_VERTEX_SANE = 50_000


def _charge_coord_magnitude(org, *vals):
    """Pixel walks and buffer arithmetic are DERIVED from coordinates, so
    pay for their MAGNITUDE before anything is computed out of them -- before a range()
    is built, before big-int arithmetic runs. ``bit_length()`` is O(1) even on a
    200 MB integer (the length is stored), so the gate itself can never be the bomb.

    Normal canvas coordinates (< 2^20) cost one unit each; 1e18 burns the whole
    reserve; a non-finite coordinate is absurd on its face. The surcharge rides a
    float exponent -- O(1), and Decimal is forbidden for surcharges.

    This is the layer's OWN armour: it must not lean on the clip that
    happens to bound the walk today -- a future edit can remove that clip."""
    for v in vals:
        if isinstance(v, float):
            if not math.isfinite(v):
                org.stress(1 << 30)              # inf/nan
                return
            a = -v if v < 0 else v
            bits = int(a).bit_length() if a < 1e300 else 1024
        else:
            a = -v if v < 0 else v
            bits = a.bit_length()                # arbitrary precision: O(1), no arithmetic
        org.stress(int(pow(2.0, min(max(bits - _COORD_SANE_BITS, 0), 64))))


def _wu_line_solid(buf, width, height, x0, y0, x1, y1, color, bpp, lin, delin,
                   clip=None, org=None):
    """Wu's anti-aliased 1-pixel line, blended straight onto buf. Each step along
    the major axis lights the two straddling pixels with complementary coverage.
    The gamma choice is hoisted out of the loop; alpha (bpp=4) is coverage, so it
    blends linearly even in the gamma variant. No per-pixel function calls.
    ``clip`` optionally narrows the writable box to (x0, y0, x1, y1).

    Vegetative (concepts 1/13/14/20/22): self-arms. Rule-1 on entry; the coordinate
    magnitude is charged BEFORE the loop bound is computed from it; the clipped pixel
    length is charged as bulk (a pixel costs much less than 1); and the walk itself
    batch-charges with a sensitisation surcharge, so a runaway walk dies even if the
    clip below is ever removed."""
    need_organism(org, "_wu_line_solid")   # internal layer, organism must be threaded
    org.stress(1)                            # being asked costs
    _charge_coord_magnitude(org, x0, y0, x1, y1)   # BEFORE any range()
    if clip is None:
        cx0 = cy0 = 0
        cx1 = width
        cy1 = height
    else:
        cx0, cy0, cx1, cy1 = clip
        if cx0 < 0:
            cx0 = 0
        if cy0 < 0:
            cy0 = 0
        if cx1 > width:
            cx1 = width
        if cy1 > height:
            cy1 = height
    if not (math.isfinite(x0) and math.isfinite(y0)
            and math.isfinite(x1) and math.isfinite(y1)):
        return                                   # NaN/inf endpoints: nothing to draw
    seg = _clip_segment(x0, y0, x1, y1, cx0 - 1.0, cy0 - 1.0, float(cx1), float(cy1))
    if seg is None:
        return
    x0, y0, x1, y1 = seg
    steep = abs(y1 - y0) > abs(x1 - x0)
    if steep:
        x0, y0 = y0, x0
        x1, y1 = y1, x1
    if x0 > x1:
        x0, x1 = x1, x0
        y0, y1 = y1, y0
    dx = x1 - x0
    if dx == 0.0:
        grad = 0.0
    else:
        grad = (y1 - y0) / dx
    nch = 3 if bpp >= 3 else 1
    has_a = bpp == 4
    src_a = (color[3] / 255.0) if has_a else 1.0   # a coverage FACTOR (source-over)
    xs = int(x0 + 0.5)
    xe = int(x1 + 0.5)
    if xe < xs:
        return
    org.stress(1 + (xe - xs) // 64)          # pixels cheap, not free
    next_batch = xs + _WU_BATCH
    batch_no = 0
    for xi in range(xs, xe + 1):
        if xi >= next_batch:                     # batch on the walk itself
            batch_no += 1
            org.stress(int(pow(1.0001, batch_no)))
            next_batch += _WU_BATCH
        yy = y0 + grad * (xi - x0)
        fy = int(math.floor(yy))
        f = yy - fy
        for py, c in ((fy, 1.0 - f), (fy + 1, f)):
            if c <= 0.0:
                continue
            if steep:
                px, pyy = py, xi
            else:
                px, pyy = xi, py
            if px < cx0 or px >= cx1 or pyy < cy0 or pyy >= cy1:
                continue
            off = (pyy * width + px) * bpp
            sa = c * src_a                       # coverage x source alpha
            if has_a:                            # straight-alpha source-over (any dst alpha)
                da = buf[off + 3] / 255.0
                oa = sa + da - sa * da
                if oa <= 1e-9:
                    buf[off + 3] = 0
                    continue
                wd = da * (1.0 - sa)
                r = 1.0 / oa
                if lin is None:
                    for k in range(nch):
                        buf[off + k] = int((color[k] * sa + buf[off + k] * wd) * r + 0.5)
                else:
                    for k in range(nch):
                        buf[off + k] = delin[int((lin[color[k]] * sa
                                                  + lin[buf[off + k]] * wd) * r)]
                buf[off + 3] = int(oa * 255.0 + 0.5)
            else:
                inv = 1.0 - sa
                if lin is None:
                    for k in range(nch):
                        buf[off + k] = int(buf[off + k] * inv + color[k] * sa + 0.5)
                else:
                    for k in range(nch):
                        buf[off + k] = delin[int(lin[buf[off + k]] * inv + lin[color[k]] * sa)]


def _wu_line_mask(mask, width, height, x0, y0, x1, y1, org=None):
    """Wu coverage of a 1-pixel line written into a gray8 mask (MAX-combined, so
    overlapping segments at a join don't darken the seam). The caller then blits a
    brush through that mask -- which already composites by coverage/255.
    Self-arms exactly like _wu_line_solid (floor-1 + magnitude gate + bulk + batches)."""
    need_organism(org, "_wu_line_mask")   # internal layer, organism must be threaded
    org.stress(1)
    _charge_coord_magnitude(org, x0, y0, x1, y1)
    if not (math.isfinite(x0) and math.isfinite(y0)
            and math.isfinite(x1) and math.isfinite(y1)):
        return
    seg = _clip_segment(x0, y0, x1, y1, -1.0, -1.0, float(width), float(height))
    if seg is None:
        return
    x0, y0, x1, y1 = seg
    steep = abs(y1 - y0) > abs(x1 - x0)
    if steep:
        x0, y0 = y0, x0
        x1, y1 = y1, x1
    if x0 > x1:
        x0, x1 = x1, x0
        y0, y1 = y1, y0
    dx = x1 - x0
    grad = 0.0 if dx == 0.0 else (y1 - y0) / dx
    xs = int(x0 + 0.5)
    xe = int(x1 + 0.5)
    if xe < xs:
        return
    org.stress(1 + (xe - xs) // 64)
    next_batch = xs + _WU_BATCH
    batch_no = 0
    for xi in range(xs, xe + 1):
        if xi >= next_batch:
            batch_no += 1
            org.stress(int(pow(1.0001, batch_no)))
            next_batch += _WU_BATCH
        yy = y0 + grad * (xi - x0)
        fy = int(math.floor(yy))
        f = yy - fy
        for py, c in ((fy, 1.0 - f), (fy + 1, f)):
            if c <= 0.0:
                continue
            if steep:
                px, pyy = py, xi
            else:
                px, pyy = xi, py
            if px < 0 or px >= width or pyy < 0 or pyy >= height:
                continue
            i = pyy * width + px
            v = int(c * 255.0 + 0.5)
            if v > mask[i]:
                mask[i] = v


def draw_polyline_wu(buf, width, height, points, color, closed=False, gamma=True, org=None):
    """Anti-aliased 1px polyline (Wu) blended onto buf. ``color`` is bpp bytes."""
    need_organism(org, "draw_polyline_wu")   # internal layer, organism must be threaded
    # blends BYTES by coverage: only 8-bit targets (a packed colour of 1/3/4 bytes;
    # 4 = bgra8). Wide formats reach here only as a gray8 coverage mask.
    _check_target(buf, width, height, len(color), True)
    n = len(points)
    if n < 2:
        return
    org.stress(n)                       # same unit as draw_polyline: per-point
    bpp = len(color)
    if gamma:
        lin, delin = _gamma_tables()
    else:
        lin = delin = None
    for i in range(n - 1):
        x0, y0 = points[i]
        x1, y1 = points[i + 1]
        _wu_line_solid(buf, width, height, x0, y0, x1, y1, color, bpp, lin, delin, None, org)
    if closed:
        x0, y0 = points[-1]
        x1, y1 = points[0]
        _wu_line_solid(buf, width, height, x0, y0, x1, y1, color, bpp, lin, delin, None, org)


def draw_polyline_wu_mask(mask, width, height, points, closed=False, org=None):
    """Anti-aliased 1px polyline (Wu) accumulated as coverage into a gray8 mask."""
    need_organism(org, "draw_polyline_wu_mask")   # internal layer, organism must be threaded
    n = len(points)
    if n < 2:
        return
    org.stress(n)
    for i in range(n - 1):
        x0, y0 = points[i]
        x1, y1 = points[i + 1]
        _wu_line_mask(mask, width, height, x0, y0, x1, y1, org)
    if closed:
        x0, y0 = points[-1]
        x1, y1 = points[0]
        _wu_line_mask(mask, width, height, x0, y0, x1, y1, org)


# ---- wide formats: coverage mask + ONE format-aware compositor ---------------
# The 8-bit rasteriser blends BYTES; on 16-bit and float targets that is wrong (a
# 16-bit sample is two bytes of ONE value, a float sample four; bpp 4 is both
# bgra8 and gray32f). Every drawing op on a wide format therefore renders its
# COVERAGE into a gray8 mask with the proven 8-bit path, and this compositor lays
# the colour onto the real samples: straight-alpha source-over on normalised
# values, colour channels in linear light when gamma is on -- the same maths as the
# 8-bit blenders. API colours are 8-bit, so no precision is lost.

def _is_byte_format(fmt):
    return format_bits(fmt) == 8 and format_kind(fmt) == "uint"


def _s2l(v):
    """sRGB-encoded [0,1] -> linear light (float, any finite value)."""
    if v <= 0.04045:
        return v / 12.92
    return ((v + 0.055) / 1.055) ** 2.4


def _l2s(v):
    if v <= 0.0031308:
        return v * 12.92
    return 1.055 * (v ** (1.0 / 2.4)) - 0.055


def _sample_codec(fmt):
    ch = format_channels(fmt)
    if format_kind(fmt) == "float":
        return struct.Struct("<%df" % ch), 1.0, ch
    if format_bits(fmt) == 8:
        return struct.Struct("<%dB" % ch), 255.0, ch
    return struct.Struct("<%dH" % ch), 65535.0, ch


def _composite_coverage(buf, width, height, fmt, mask, org, gamma,
                        solid=None, layer=None, lbox=None, mbox=None, opacity=1.0,
                        layer_fmt=None):
    """Lay colour onto a WIDE-format buffer through a gray8 coverage ``mask``. The
    mask covers ``mbox`` = (x0, y0, w, h) in canvas pixels (default: the whole
    canvas). The colour is either ``solid`` (packed in ``fmt``) or per pixel from
    ``layer`` (packed in ``fmt``, covering ``lbox``); ``opacity`` scales it. Rows
    without coverage are skipped at C speed; fully covered runs of an opaque solid
    colour are slice-copied; only partial pixels are blended one by one. Charged
    coarsely per touched row."""
    st, scale, ch = _sample_codec(fmt)
    bpp = st.size
    has_a = ch == 4
    ncol = 3 if ch >= 3 else 1
    is_float = scale == 1.0
    # a layer may be in another format (e.g. bgra8 text rendered off-canvas)
    lst, lscale, lch = _sample_codec(layer_fmt or fmt)
    lbpp = lst.size
    org.stress(1)
    sv = sa0 = slin = None
    opaque = False
    if solid is not None:
        sv = [v / scale for v in st.unpack(bytes(solid[:bpp]))]
        sa0 = sv[3] if has_a else 1.0
        opaque = sa0 >= 1.0
        slin = [_s2l(v) for v in sv[:ncol]] if gamma else None
    mx, my, mw, mh = mbox if mbox is not None else (0, 0, width, height)
    opaque = opaque and opacity >= 1.0
    zero_row = bytes(mw)
    for ry in range(mh):
        y = my + ry
        if y < 0 or y >= height:
            continue
        row = bytes(mask[ry * mw:(ry + 1) * mw])
        if row == zero_row:
            continue
        org.stress(1 + mw // 64)                  # a touched row, coarse
        end = len(row.rstrip(b"\0"))
        if mx + end > width:
            end = width - mx
        rx = mw - len(row.lstrip(b"\0"))
        if mx + rx < 0:
            rx = -mx
        while rx < end:
            m = row[rx]
            if m == 0:
                rx = end - len(row[rx:end].lstrip(b"\0"))
                continue
            x = mx + rx
            off = (y * width + x) * bpp
            if m == 255 and opaque:
                run = end - len(row[rx:end].lstrip(b"\xff"))
                buf[off:off + (run - rx) * bpp] = bytes(solid[:bpp]) * (run - rx)
                rx = run
                continue
            if layer is not None:
                lx, ly = x - lbox[0], y - lbox[1]
                if lx < 0 or ly < 0 or lx >= lbox[2] or ly >= lbox[3]:
                    rx += 1
                    continue
                raw = [v / lscale for v in lst.unpack_from(layer, (ly * lbox[2] + lx) * lbpp)]
                if ch == 1:                       # onto a gray target: luma of B,G,R
                    sv = [raw[0]] if lch == 1 else [0.114 * raw[0] + 0.587 * raw[1]
                                                    + 0.299 * raw[2]]
                else:                             # onto a colour target
                    sv = [raw[0]] * 3 if lch == 1 else raw[:3]
                sa0 = raw[3] if lch == 4 else 1.0
                slin = [_s2l(v) for v in sv[:ncol]] if gamma else None
            sa = (m / 255.0) * sa0 * opacity
            dv = [v / scale for v in st.unpack_from(buf, off)]
            out = list(dv)
            if has_a:
                da = dv[3]
                oa = sa + da - sa * da
                if oa <= 1e-9:
                    out[3] = 0.0
                else:
                    wd = da * (1.0 - sa)
                    r = 1.0 / oa
                    for k in range(ncol):
                        if gamma:
                            out[k] = _l2s((slin[k] * sa + _s2l(dv[k]) * wd) * r)
                        else:
                            out[k] = (sv[k] * sa + dv[k] * wd) * r
                    out[3] = oa
            else:
                inv = 1.0 - sa
                for k in range(ncol):
                    if gamma:
                        out[k] = _l2s(_s2l(dv[k]) * inv + slin[k] * sa)
                    else:
                        out[k] = dv[k] * inv + sv[k] * sa
            if is_float:
                st.pack_into(buf, off, *out)
            else:
                top = int(scale)
                st.pack_into(buf, off, *[0 if not (v > 0.0) else top if v >= 1.0
                                         else int(v * scale + 0.5) for v in out])
            rx += 1


def _wide_to_bgra8(packed, fmt):
    """A colour packed in a wide format -> bgra8 bytes (API colours are 8-bit, so
    this is exact up to the 8-bit rounding they started from)."""
    if packed is None:
        return None
    st, scale, ch = _sample_codec(fmt)
    v = [min(max(x / scale, 0.0), 1.0) for x in st.unpack(bytes(packed[:st.size]))]
    if ch == 1:
        b = g = r = v[0]
        a = 1.0
    else:
        b, g, r = v[0], v[1], v[2]
        a = v[3] if ch == 4 else 1.0
    return bytes(int(c * 255.0 + 0.5) for c in (b, g, r, a))


def _layer_onto_wide(buf, width, height, fmt, layer, org, gamma):
    """Composite a bgra8 layer (rendered over TRANSPARENT black, so each pixel holds
    the exact colour and alpha == coverage) onto a wide-format buffer: the alpha
    becomes the coverage mask, colour blends against the REAL background -- in
    linear light when gamma is on, as the 8-bit path does."""
    mask = bytes(layer[3::4])
    layer[3::4] = b"\xff" * (width * height)
    _composite_coverage(buf, width, height, fmt, mask, org, gamma,
                        layer=layer, lbox=(0, 0, width, height), layer_fmt="bgra8")


def _fill_wide(buf, width, height, subpaths, br, fmt, rule, clip, org, aa):
    """A fill on a 16-bit / float target: coverage into a gray8 mask (the proven
    8-bit rasteriser, gamma off so the mask IS coverage), then the compositor."""
    gamma = bool(aa[1]) if aa is not None else False
    with org.scope():
        org.charge(width * height)                 # the mask, before it exists
        mask = bytearray(width * height)
        fill_polygons_brush(mask, width, height, subpaths, SolidBrush((255, 255, 255)),
                            "gray8", rule, clip, org=org,
                            aa=None if aa is None else (aa[0], False))
        if br.is_solid:
            _composite_coverage(buf, width, height, fmt, mask, org, gamma,
                                solid=br.packed(fmt))
            return
        gb = _gradient_bbox_buffer(subpaths, br, fmt, width, height, org)
        if gb is None:
            return
        grad, ix0, iy0, _ix1, _iy1, bw, bh = gb
        _composite_coverage(buf, width, height, fmt, mask, org, gamma,
                            layer=grad, lbox=(ix0, iy0, bw, bh))


def _gradient_bbox_buffer(subpaths, br, pixel_format, width, height, org):
    """The gradient rendered over the shape's clipped bounding box, in the target
    format -- explicit geometry offset into the box, or auto-fitted to it. Shared
    by the 8-bit scanline path and the wide-format coverage compositor so both
    see the very same colours. Returns (grad, ix0, iy0, ix1, iy1, bw, bh) or None."""
    bbox = _subpaths_bounds(subpaths, org)
    if bbox is None:
        return None
    minx, miny, maxx, maxy = bbox
    ix0 = int(math.floor(minx))
    iy0 = int(math.floor(miny))
    ix1 = int(math.ceil(maxx))
    iy1 = int(math.ceil(maxy))
    if ix0 < 0:
        ix0 = 0
    if iy0 < 0:
        iy0 = 0
    if ix1 > width:
        ix1 = width
    if iy1 > height:
        iy1 = height
    bw = ix1 - ix0
    bh = iy1 - iy0
    if bw <= 0 or bh <= 0:
        return None
    bpp = bytes_per_pixel(pixel_format)
    if br.geom is not None:
        geom = _offset_geom(br.gtype, br.geom, ix0, iy0)
    else:
        geom = _autofit_geom(br.gtype, (0.0, 0.0, float(bw - 1), float(bh - 1)))
    org.charge(bw * bh * bpp)       # cortisol: gradient scratch buffer (before alloc)
    org.stress(bh)                  # work: rendering the gradient, coarse per-row
    grad = bytearray(bw * bh * bpp)
    _render_gradient_buffer(grad, bw, bh, pixel_format, br.gtype, br.stops, geom, org)
    return grad, ix0, iy0, ix1, iy1, bw, bh


def fill_polygons_brush(buf, width, height, subpaths, brush, pixel_format,
                        rule="nonzero", clip=None, org=None, aa=None):
    """Fill polygons with a Brush (or a bare colour). Solid brushes take the fast
    constant-colour scanline; gradient brushes render the gradient over the
    shape's bounding box and the scanline copies those pixels (REPLACE), so the
    coverage matches a solid fill exactly. Explicit gradient geometry is in
    canvas coordinates; with none, the gradient is auto-fitted to the bbox.

    ``aa`` = None for hard edges (the classic path), or (samples, gamma) to
    rasterise with coverage anti-aliasing (variant B)."""
    need_organism(org, "fill_polygons_brush")   # internal layer, organism must be threaded
    br = as_brush(brush)
    if not _is_byte_format(pixel_format):      # 16-bit / float: mask + compositor
        _fill_wide(buf, width, height, subpaths, br, pixel_format, rule, clip, org, aa)
        return
    if br.is_solid:
        if aa is not None:
            fill_polygons_aa(buf, width, height, subpaths, br.packed(pixel_format),
                             rule, clip, aa[0], aa[1], org)
        else:
            _fill_polygons(buf, width, height, subpaths, br.packed(pixel_format), rule, clip, org=org)
        return
    gb = _gradient_bbox_buffer(subpaths, br, pixel_format, width, height, org)
    if gb is None:
        return
    grad, ix0, iy0, ix1, iy1, bw, bh = gb
    bpp = bytes_per_pixel(pixel_format)
    gstride = bw * bpp

    def span_fn(yy, row_off, xa, xb, cx0, cxe):
        if not (math.isfinite(xa) and math.isfinite(xb)):
            return
        x0 = int(math.ceil(xa - 0.5))
        x1 = int(math.ceil(xb - 0.5))
        if x0 < cx0:
            x0 = cx0
        if x0 < ix0:
            x0 = ix0
        if x1 > cxe:
            x1 = cxe
        if x1 > ix1:
            x1 = ix1
        if x1 <= x0:
            return
        n = (x1 - x0) * bpp
        ga = (yy - iy0) * gstride + (x0 - ix0) * bpp
        ba = row_off + x0 * bpp
        buf[ba:ba + n] = grad[ga:ga + n]

    if aa is not None:
        samples, gamma = aa
        y_samples = _aa_y_samples(samples, org)
        if gamma:
            lin, delin = _gamma_tables()
        else:
            lin = delin = None

        def blend_row(yy, acc, dif, x0, x1):
            if yy < iy0 or yy >= iy1:
                return
            a0 = x0 if x0 > ix0 else ix0
            a1 = x1 if x1 < ix1 else ix1
            if a1 <= a0:
                return
            src_off = (yy - iy0) * gstride - ix0 * bpp
            _blend_cov_dense_src(buf, yy * width * bpp, acc, dif, a0, a1,
                                 grad, src_off, bpp, lin, delin)

        def blend_spans(yy, spans):
            if yy < iy0 or yy >= iy1:
                return
            src_off = (yy - iy0) * gstride - ix0 * bpp
            clipped = [(a if a > ix0 else ix0, b if b < ix1 else ix1, c)
                       for a, b, c in spans]
            clipped = [s for s in clipped if s[1] > s[0]]
            if clipped:
                _blend_cov_spans_src(buf, yy * width * bpp, clipped,
                                     grad, src_off, bpp, lin, delin)

        _fill_polygons_coverage(width, height, subpaths, rule, clip, y_samples,
                                blend_row, org, blend_spans)
    else:
        _fill_polygons(buf, width, height, subpaths, b"\0" * bpp, rule, clip, span_fn=span_fn, org=org)
    org.release(bw * bh * bpp)      # gradient scratch freed (cortisol falls)


def ellipse_polygon(x, y, w, h, tolerance=DEFAULT_FLATTEN_TOLERANCE, *, org):
    """Boundary of an axis-aligned ellipse (box semantics: x,y top-left, w,h full
    size) as a flattened point list -- used to fill an ellipse with a gradient
    brush via the polygon path, while solid fills keep the fast scanline."""
    org.fear_coords(x, y, w, h)   # caller's numbers feared before any arithmetic
    rx = w * 0.5
    ry = h * 0.5
    if rx <= 0.0 or ry <= 0.0:
        return []
    return _arc_points(x + rx, y + ry, rx, ry, 1.0, 0.0, 0.0, 2.0 * math.pi, tolerance, org)


# --------------------------------------------------------------------------
# Full-frame gradients. Colours are (r,g,b) or (r,g,b,a) in 0..255 and are
# interpolated linearly per channel, then packed for the target format per
# pixel -- so every pixel format works. Linear and radial use a packed-colour
# LUT (fast index per pixel); the 4-corner gradient is bilinear per pixel. Each
# overwrites the whole buffer (a REPLACE fill). Degenerate sizes draw nothing.
# --------------------------------------------------------------------------

_GRAD_LUT_N = 1024


def _norm_rgba(color):
    n = len(color)
    if n == 3:
        return (float(color[0]), float(color[1]), float(color[2]), 255.0)
    if n == 4:
        return (float(color[0]), float(color[1]), float(color[2]), float(color[3]))
    raise ValueError("gradient colour must be (r,g,b) or (r,g,b,a)")


def _clamp8(v):
    if v <= 0.0:
        return 0
    if v >= 255.0:
        return 255
    return int(v + 0.5)


def _clamp16(v):
    if v <= 0.0:
        return 0
    if v >= 255.0:
        return 65535
    return int(v + 0.5) * 257


def _pixel_packer(pixel_format):
    """Return a fast (r,g,b,a in 0..255 float) -> packed-pixel-bytes closure for
    the format. Mirrors pack_color (BGRA order, depth scaling) but precomputes
    the format branch once."""
    ch = format_channels(pixel_format)
    bits = format_bits(pixel_format)
    kind = format_kind(pixel_format)
    alpha = ch == 4
    if ch == 1:
        # grayscale: collapse colour to one luminance sample (Rec.601) on output
        if kind == "float":
            return lambda r, g, b, a: struct.pack("<f", (0.299 * r + 0.587 * g + 0.114 * b) / 255.0)
        if bits == 8:
            return lambda r, g, b, a: bytes((_clamp8(0.299 * r + 0.587 * g + 0.114 * b),))
        return lambda r, g, b, a: struct.pack("<H", _clamp16(0.299 * r + 0.587 * g + 0.114 * b))
    if kind == "float":
        if alpha:
            return lambda r, g, b, a: struct.pack("<4f", b / 255.0, g / 255.0, r / 255.0, a / 255.0)
        return lambda r, g, b, a: struct.pack("<3f", b / 255.0, g / 255.0, r / 255.0)
    if bits == 8:
        if alpha:
            return lambda r, g, b, a: bytes((_clamp8(b), _clamp8(g), _clamp8(r), _clamp8(a)))
        return lambda r, g, b, a: bytes((_clamp8(b), _clamp8(g), _clamp8(r)))
    if bits == 16:
        if alpha:
            return lambda r, g, b, a: struct.pack("<4H", _clamp16(b), _clamp16(g), _clamp16(r), _clamp16(a))
        return lambda r, g, b, a: struct.pack("<3H", _clamp16(b), _clamp16(g), _clamp16(r))
    raise ValueError("gradient: unsupported format %r" % (pixel_format,))


# --------------------------------------------------------------------------
# Multistop gradient engine (new). Stops are (offset, colour) with offset in
# [0,1] and colour (r,g,b[,a]) in 0..255; the engine auto-sorts and clamps
# offsets (browser-tolerant), normalises colour to float, interpolates in float
# and packs to the target format on output -- smooth on gray8 and fp32 too.
# It PAINTS (REPLACE, carrying stop alpha); blending is a separate stage
# (compose / alpha_blit). Types: linear, radial, conic, corner (our 4-corner
# bilinear). Fills the whole buffer here; shape-fill is layered on top later.
# --------------------------------------------------------------------------
# Point for the stop count of ONE gradient: honest gradients carry a handful of
# stops, a heavy one ~30; x10 -> 300. Past it the count is feared, ~2x is dead.
_GRAD_STOP_POINT = 300


def _normalize_stops(stops, org):
    """Sort stops by offset, clamp offsets to [0,1]. Returns a list of
    (offset, (r,g,b,a) in 0..255 float). The stop count is feared past its point
    before anything is built (no wall)."""
    if not stops:
        raise ValueError("gradient needs at least one stop")
    org.stress(1 + len(stops))
    org.strangeness(len(stops), _GRAD_STOP_POINT)
    norm = []
    for off, col in stops:
        o = float(off)
        if o < 0.0:
            o = 0.0
        elif o > 1.0:
            o = 1.0
        norm.append((o, _norm_rgba(col)))
    norm.sort(key=lambda s: s[0])
    return norm


def _grad_lut_multi(norm, packer, n=_GRAD_LUT_N):
    """Build an n-entry packed-pixel LUT interpolating across normalised stops."""
    m = len(norm)
    if m == 1:
        r, g, b, a = norm[0][1]
        return [packer(r, g, b, a)] * n
    n1 = n - 1
    inv = 1.0 / n1
    o_first = norm[0][0]
    o_last = norm[m - 1][0]
    lut = []
    si = 0
    for i in range(n):
        t = i * inv
        if t <= o_first:
            r, g, b, a = norm[0][1]
        elif t >= o_last:
            r, g, b, a = norm[m - 1][1]
        else:
            while si < m - 1 and norm[si + 1][0] < t:
                si += 1
            o0, c0 = norm[si]
            o1, c1 = norm[si + 1]
            span = o1 - o0
            if span <= 0.0:
                r, g, b, a = c1
            else:
                f = (t - o0) / span
                r = c0[0] + (c1[0] - c0[0]) * f
                g = c0[1] + (c1[1] - c0[1]) * f
                b = c0[2] + (c1[2] - c0[2]) * f
                a = c0[3] + (c1[3] - c0[3]) * f
        lut.append(packer(r, g, b, a))
    return lut


def _grad_fill_linear(buf, width, height, pixel_format, norm, p0, p1):
    pk = _pixel_packer(pixel_format)
    stride = width * bytes_per_pixel(pixel_format)
    lut = _grad_lut_multi(norm, pk)
    n1 = len(lut) - 1
    x0, y0 = p0
    x1, y1 = p1
    vx = x1 - x0
    vy = y1 - y0
    d2 = vx * vx + vy * vy
    if d2 <= 0.0:
        row = lut[0] * width
        for y in range(height):
            buf[y * stride:y * stride + stride] = row
        return
    inv = 1.0 / d2
    xstep = vx * inv
    for y in range(height):
        t = ((0 - x0) * vx + (y - y0) * vy) * inv
        parts = []
        ap = parts.append
        for _x in range(width):
            if t <= 0.0:
                ap(lut[0])
            elif t >= 1.0:
                ap(lut[n1])
            else:
                ap(lut[int(t * n1 + 0.5)])
            t += xstep
        buf[y * stride:y * stride + stride] = b"".join(parts)


def _grad_fill_radial(buf, width, height, pixel_format, norm, cx, cy, r):
    pk = _pixel_packer(pixel_format)
    stride = width * bytes_per_pixel(pixel_format)
    lut = _grad_lut_multi(norm, pk)
    n1 = len(lut) - 1
    invr = (1.0 / r) if r > 0.0 else 0.0
    for y in range(height):
        dy = y - cy
        dy2 = dy * dy
        parts = []
        ap = parts.append
        for x in range(width):
            dx = x - cx
            d = math.sqrt(dx * dx + dy2) * invr
            if d >= 1.0:
                ap(lut[n1])
            elif d <= 0.0:
                ap(lut[0])
            else:
                ap(lut[int(d * n1 + 0.5)])
        buf[y * stride:y * stride + stride] = b"".join(parts)


def _grad_fill_conic(buf, width, height, pixel_format, norm, cx, cy, start_angle):
    pk = _pixel_packer(pixel_format)
    stride = width * bytes_per_pixel(pixel_format)
    lut = _grad_lut_multi(norm, pk)
    n1 = len(lut) - 1
    a0 = start_angle
    invtp = 1.0 / (2.0 * math.pi)
    for y in range(height):
        dy = y - cy
        parts = []
        ap = parts.append
        for x in range(width):
            t = ((math.atan2(dy, x - cx) - a0) * invtp) % 1.0
            idx = int(t * n1 + 0.5)
            if idx > n1:
                idx = n1
            ap(lut[idx])
        buf[y * stride:y * stride + stride] = b"".join(parts)


def _grad_fill_corner(buf, width, height, pixel_format, colors):
    # colors: [TL, TR, BR, BL] in (r,g,b[,a]); bilinear across the whole buffer
    pk = _pixel_packer(pixel_format)
    stride = width * bytes_per_pixel(pixel_format)
    tl = _norm_rgba(colors[0])
    tr = _norm_rgba(colors[1])
    br = _norm_rgba(colors[2])
    bl = _norm_rgba(colors[3])
    fyden = (height - 1) if height > 1 else 1
    fxden = (width - 1) if width > 1 else 1
    for y in range(height):
        fy = y / fyden
        lr = tl[0] + (bl[0] - tl[0]) * fy
        lg = tl[1] + (bl[1] - tl[1]) * fy
        lb = tl[2] + (bl[2] - tl[2]) * fy
        la = tl[3] + (bl[3] - tl[3]) * fy
        rr = tr[0] + (br[0] - tr[0]) * fy
        rg = tr[1] + (br[1] - tr[1]) * fy
        rb = tr[2] + (br[2] - tr[2]) * fy
        ra = tr[3] + (br[3] - tr[3]) * fy
        dr = rr - lr; dg = rg - lg; db = rb - lb; da = ra - la
        parts = []
        ap = parts.append
        for x in range(width):
            fx = x / fxden
            ap(pk(lr + dr * fx, lg + dg * fx, lb + db * fx, la + da * fx))
        buf[y * stride:y * stride + stride] = b"".join(parts)


def _render_gradient_buffer(buf, width, height, pixel_format, gtype, stops, geom, org):
    """Paint a multistop gradient over the whole buffer (REPLACE). ``gtype`` is
    linear/radial/conic/corner; ``stops`` is [(offset, colour), ...]; ``geom`` is
    type-specific: linear -> (p0, p1); radial -> (cx, cy, r); conic ->
    (cx, cy, start_angle_rad); corner ignores geom (colours come from the first
    four stops as TL, TR, BR, BL)."""
    if width <= 0 or height <= 0:
        return
    if gtype == "corner":
        if len(stops) < 4:
            raise ValueError("corner gradient needs 4 stops (TL, TR, BR, BL)")
        _grad_fill_corner(buf, width, height, pixel_format,
                          [stops[0][1], stops[1][1], stops[2][1], stops[3][1]])
        return
    norm = _normalize_stops(stops, org)
    if geom is None:
        geom = _autofit_geom(gtype, (0.0, 0.0, float(width - 1), float(height - 1)))
    if gtype == "linear":
        _grad_fill_linear(buf, width, height, pixel_format, norm, geom[0], geom[1])
    elif gtype == "radial":
        _grad_fill_radial(buf, width, height, pixel_format, norm, geom[0], geom[1], geom[2])
    elif gtype == "conic":
        _grad_fill_conic(buf, width, height, pixel_format, norm, geom[0], geom[1], geom[2])
    else:
        raise ValueError("unknown gradient type %r" % (gtype,))


# --------------------------------------------------------------------------
# Brush: what a fill is painted WITH, decoupled from the shape being filled.
# Format-agnostic until paint time. SolidBrush wraps a colour; GradientBrush
# wraps the multistop engine. Drawing methods accept either a Brush or a bare
# colour -- as_brush() coerces a colour into a SolidBrush, so passing a plain
# (r,g,b[,a]) tuple keeps working everywhere.
# --------------------------------------------------------------------------
class Brush:
    """Base class. ``is_solid`` lets callers pick a constant-colour fast path."""
    is_solid = False

    def packed(self, pixel_format):
        raise TypeError("this brush has no single colour")

    def fill_buffer(self, buf, width, height, pixel_format, org):
        raise NotImplementedError


class SolidBrush(Brush):
    """A single flat colour: either an (r,g,b[,a]) tuple in 0..255, or ready
    pre-packed pixel bytes (used as-is, the caller owning format agreement)."""
    is_solid = True

    def __init__(self, color):
        if isinstance(color, (bytes, bytearray)):
            self._packed = bytes(color)
            self.color = None
        else:
            self._packed = None
            self.color = _norm_rgba(color)

    def packed(self, pixel_format):
        if self._packed is not None:
            return self._packed
        r, g, b, a = self.color
        return _pixel_packer(pixel_format)(r, g, b, a)

    def fill_buffer(self, buf, width, height, pixel_format, org):
        if width <= 0 or height <= 0:
            return
        stride = width * bytes_per_pixel(pixel_format)
        row = self.packed(pixel_format) * width
        for y in range(height):
            buf[y * stride:y * stride + stride] = row


class GradientBrush(Brush):
    """A multistop gradient painted by the engine. ``gtype`` is
    linear/radial/conic/corner; ``stops`` is [(offset, colour), ...]; ``geom`` is
    type-specific (see _render_gradient_buffer). Build via linear_brush /
    radial_brush / conic_brush / corner_brush, or construct directly."""
    is_solid = False

    def __init__(self, gtype, stops, geom=None):
        self.gtype = gtype
        self.stops = stops
        self.geom = geom

    def fill_buffer(self, buf, width, height, pixel_format, org):
        _render_gradient_buffer(buf, width, height, pixel_format,
                                self.gtype, self.stops, self.geom, org)


def as_brush(value):
    """Coerce a value to a Brush: a Brush passes through unchanged; anything else
    is taken as a colour and wrapped in a SolidBrush. This is the 'a colour works
    wherever a brush is expected' convenience used by every drawing method."""
    if isinstance(value, Brush):
        return value
    return SolidBrush(value)


def linear_brush(stops, p0=None, p1=None):
    """Linear gradient brush from p0 to p1 (canvas pixel coords). With either
    point omitted, the gradient auto-fits the shape's bbox (left->right)."""
    geom = None if (p0 is None or p1 is None) else (p0, p1)
    return GradientBrush("linear", stops, geom)


def radial_brush(stops, cx=None, cy=None, r=None):
    """Radial gradient brush: centre (cx,cy), radius r (canvas pixel coords).
    With any argument omitted, the gradient auto-fits the shape's bbox."""
    geom = None if (cx is None or cy is None or r is None) else (cx, cy, r)
    return GradientBrush("radial", stops, geom)


def conic_brush(stops, cx=None, cy=None, start_deg=0.0):
    """Conic gradient brush: centre (cx,cy), sweep starting at ``start_deg``
    degrees (0 = +x, +y downward). With a centre omitted, it auto-fits the
    shape's bbox centre."""
    geom = None if (cx is None or cy is None) else (cx, cy, math.radians(start_deg))
    return GradientBrush("conic", stops, geom)


def corner_brush(top_left, top_right, bottom_right, bottom_left):
    """Four-corner bilinear gradient brush (our own mode): one colour per corner,
    clockwise from the top-left."""
    return GradientBrush("corner",
                         [(0.0, top_left), (0.0, top_right),
                          (0.0, bottom_right), (0.0, bottom_left)], None)


# Class forms (System.Drawing style): construct a gradient the way you construct
# a Pen or a SolidBrush, then hand it to any fill -- g.fill(brush),
# g.fill_rect(brush), g.fill_polygon(brush), g.ellipse(brush). A gradient now
# fills ANY shape, not just the whole canvas. Geometry is in canvas pixel
# coords; omit it to auto-fit the filled shape's bounding box.
class LinearGradientBrush(GradientBrush):
    """Linear gradient from p0 to p1; omit either point to auto-fit the shape."""
    def __init__(self, stops, p0=None, p1=None):
        geom = None if (p0 is None or p1 is None) else (p0, p1)
        super().__init__("linear", stops, geom)


class RadialGradientBrush(GradientBrush):
    """Radial gradient: centre (cx,cy), radius r; omit any to auto-fit the shape."""
    def __init__(self, stops, cx=None, cy=None, r=None):
        geom = None if (cx is None or cy is None or r is None) else (cx, cy, r)
        super().__init__("radial", stops, geom)


class ConicGradientBrush(GradientBrush):
    """Conic gradient: centre (cx,cy), sweep from ``start_deg``; omit centre to fit."""
    def __init__(self, stops, cx=None, cy=None, start_deg=0.0):
        geom = None if (cx is None or cy is None) else (cx, cy, math.radians(start_deg))
        super().__init__("conic", stops, geom)


class CornerGradientBrush(GradientBrush):
    """Four-corner bilinear gradient: one colour per corner, clockwise from top-left."""
    def __init__(self, top_left, top_right, bottom_right, bottom_left):
        super().__init__("corner",
                         [(0.0, top_left), (0.0, top_right),
                          (0.0, bottom_right), (0.0, bottom_left)], None)


# --------------------------------------------------------------------------
# Pen: what a stroke is drawn WITH -- a Brush (or colour) + thickness + an
# optional dash pattern. Drawing methods accept a Pen, a bare colour (-> 1px
# solid pen), or a (colour, width) / (width, colour) pair in either order. The
# dash field is stored for the future stroke-to-outline stage; it is not applied
# by the current centre-line strokes yet.
# --------------------------------------------------------------------------
class Pen:
    """A stroke spec: a Brush (or colour, auto-wrapped) + thickness + line style.
    ``cap`` is 'butt' | 'round' | 'square'; ``join`` is 'miter' | 'round' |
    'bevel'; ``miter_limit`` is the miter-length / width ratio past which a miter
    falls back to a bevel; ``dash`` is None or a list of on/off lengths (with
    ``dash_offset`` shifting the start). Defaults match SVG."""

    def __init__(self, brush, thickness=1, dash=None, cap="butt", join="miter",
                 miter_limit=4.0, dash_offset=0.0):
        self.brush = as_brush(brush)
        self.thickness = thickness
        self.dash = dash
        self.cap = cap
        self.join = join
        self.miter_limit = miter_limit
        self.dash_offset = dash_offset


def _pen_is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _pen_is_colorish(v):
    if isinstance(v, (Brush, bytes, bytearray)):
        return True
    return (isinstance(v, (tuple, list)) and len(v) in (3, 4)
            and all(_pen_is_number(c) for c in v))


def as_pen(value):
    """Coerce a value to a Pen: a Pen passes through; a Brush or colour becomes a
    1px pen; a 2-tuple pairing a colour and a width (in either order) becomes a
    pen of that colour and width."""
    if isinstance(value, Pen):
        return value
    if isinstance(value, Brush):
        return Pen(value, 1)
    if isinstance(value, (tuple, list)) and len(value) == 2:
        a, b = value
        if _pen_is_number(a) and _pen_is_colorish(b):
            return Pen(b, a)
        if _pen_is_colorish(a) and _pen_is_number(b):
            return Pen(a, b)
    return Pen(value, 1)


# --------------------------------------------------------------------------
# Stroke-to-outline. A centre-line (list of (points, closed) subpaths) is turned
# into a set of filled polygon pieces -- one quad per segment, a join piece at
# each interior vertex (miter/bevel/round) and a cap at each open end
# (butt/round/square). The pieces are filled together with the nonzero rule, so
# overlaps union cleanly without building a single topological outline. Round
# pieces reuse the arc sampler. hw = width/2; tol drives round smoothness.
# --------------------------------------------------------------------------
def _norm_dir(p0, p1):
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    L = math.hypot(dx, dy)
    if L == 0.0:
        return None
    return (dx / L, dy / L, L)


def _dedup_pts(points):
    out = []
    for p in points:
        x = float(p[0])
        y = float(p[1])
        if not out or out[-1][0] != x or out[-1][1] != y:
            out.append((x, y))
    return out


def _line_intersect(p0, d0x, d0y, p1, d1x, d1y):
    denom = d0x * d1y - d0y * d1x
    if abs(denom) < 1e-9:
        return None
    t = ((p1[0] - p0[0]) * d1y - (p1[1] - p0[1]) * d1x) / denom
    return (p0[0] + t * d0x, p0[1] + t * d0y)


def _join_arc(center, a, b, r, tol, org):
    a0 = math.atan2(a[1] - center[1], a[0] - center[0])
    a1 = math.atan2(b[1] - center[1], b[0] - center[0])
    d = a1 - a0
    while d <= -math.pi:
        d += 2.0 * math.pi
    while d > math.pi:
        d -= 2.0 * math.pi
    return _arc_points(center[0], center[1], r, r, 1.0, 0.0, a0, d, tol, org)


def _stroke_join(polys, v, u0x, u0y, u1x, u1y, hw, join, miter_limit, tol, org):
    cross = u0x * u1y - u0y * u1x
    if abs(cross) < 1e-9:
        return                       # collinear -> no join needed
    n0x = -u0y * hw
    n0y = u0x * hw
    n1x = -u1y * hw
    n1y = u1x * hw
    if cross < 0.0:                  # right turn -> outer is the left (+n) side
        o0 = (v[0] + n0x, v[1] + n0y)
        o1 = (v[0] + n1x, v[1] + n1y)
    else:                            # left turn -> outer is the right (-n) side
        o0 = (v[0] - n0x, v[1] - n0y)
        o1 = (v[0] - n1x, v[1] - n1y)
    if join == "bevel":
        polys.append([v, o0, o1])
    elif join == "round":
        polys.append([v] + _join_arc(v, o0, o1, hw, tol, org))
    else:                            # miter (default), with miter-limit fallback
        m = _line_intersect(o0, u0x, u0y, o1, u1x, u1y)
        if m is None:
            polys.append([v, o0, o1])
        elif math.hypot(m[0] - v[0], m[1] - v[1]) / hw > miter_limit:
            polys.append([v, o0, o1])
        else:
            polys.append([v, o0, m, o1])


def _stroke_cap(polys, p, ux, uy, hw, cap, tol, start, org):
    if cap == "butt":
        return
    if start:
        cdx, cdy = -ux, -uy
    else:
        cdx, cdy = ux, uy
    nx = -uy * hw
    ny = ux * hw
    a = (p[0] + nx, p[1] + ny)
    b = (p[0] - nx, p[1] - ny)
    if cap == "square":
        ex = cdx * hw
        ey = cdy * hw
        polys.append([a, (a[0] + ex, a[1] + ey), (b[0] + ex, b[1] + ey), b])
    elif cap == "round":
        a0 = math.atan2(a[1] - p[1], a[0] - p[0])
        a1 = math.atan2(b[1] - p[1], b[0] - p[0])
        d = a1 - a0
        while d <= -math.pi:
            d += 2.0 * math.pi
        while d > math.pi:
            d -= 2.0 * math.pi
        mid = a0 + d * 0.5
        if math.cos(mid) * cdx + math.sin(mid) * cdy < 0.0:
            d += -2.0 * math.pi if d > 0.0 else 2.0 * math.pi
        polys.append(_arc_points(p[0], p[1], hw, hw, 1.0, 0.0, a0, d, tol, org))


def _stroke_dot(polys, p, hw, cap, tol, org):
    if cap == "round":
        polys.append(_arc_points(p[0], p[1], hw, hw, 1.0, 0.0, 0.0, 2.0 * math.pi, tol, org))
    elif cap == "square":
        polys.append([(p[0] - hw, p[1] - hw), (p[0] + hw, p[1] - hw),
                      (p[0] + hw, p[1] + hw), (p[0] - hw, p[1] + hw)])


def _stroke_outline(subpaths, width, cap="butt", join="miter", miter_limit=4.0,
                    tol=DEFAULT_FLATTEN_TOLERANCE, org=None):
    """Turn centre-line subpaths into a list of filled polygon pieces (fill them
    together with the nonzero rule). ``subpaths`` is [(points, closed), ...]."""
    need_organism(org, "_stroke_outline")   # internal layer, organism must be threaded
    hw = width * 0.5
    if hw <= 0.0:
        return []
    org.stress(sum(len(p) for p, _c in subpaths) or 1)   # outline pieces ~ points
    polys = []
    for points, closed in subpaths:
        pts = _dedup_pts(points)
        if closed and len(pts) >= 2 and pts[0] == pts[-1]:
            pts = pts[:-1]
        n = len(pts)
        if n == 0:
            continue
        if n == 1:
            _stroke_dot(polys, pts[0], hw, cap, tol, org)
            continue
        seg_count = n if closed else n - 1
        dirs = []
        for i in range(seg_count):
            a = pts[i]
            b = pts[(i + 1) % n]
            d = _norm_dir(a, b)
            if d is not None:
                dirs.append((a, b, d[0], d[1]))
        if not dirs:
            _stroke_dot(polys, pts[0], hw, cap, tol, org)
            continue
        for (a, b, ux, uy) in dirs:                     # (1) segment quads
            nx = -uy * hw
            ny = ux * hw
            polys.append([(a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny),
                          (b[0] - nx, b[1] - ny), (a[0] - nx, a[1] - ny)])
        njoin = len(dirs) if closed else len(dirs) - 1   # (2) joins
        for k in range(njoin):
            s0 = dirs[k]
            s1 = dirs[(k + 1) % len(dirs)]
            _stroke_join(polys, s1[0], s0[2], s0[3], s1[2], s1[3], hw, join, miter_limit, tol, org)
        if not closed:                                   # (3) caps
            _stroke_cap(polys, dirs[0][0], dirs[0][2], dirs[0][3], hw, cap, tol, True, org)
            _stroke_cap(polys, dirs[-1][1], dirs[-1][2], dirs[-1][3], hw, cap, tol, False, org)
        # the input points were charged ahead, but round joins and caps
        # GENERATE arcs (a fat stroke fans out many chords). Pay for the vertices we
        # actually emitted -- cheap below the sane threshold, sharply painful past it,
        # on the same curve as flatten_path so the two layers agree.
    made = 0
    for poly in polys:
        made += len(poly)
    org.stress(1 + made // 64)
    if made > _VERTEX_SANE:
        org.stress(int(pow(1.000032, made - _VERTEX_SANE)))
    return polys


# Point for the run count of ONE dashed polyline: a 1e5-px line with 1-px dashes
# is ~1e5 runs (heavy-honest); x10 -> 1M. The run count is estimated from ABOVE
# (length / smallest dash) and feared BEFORE the loop, so the real count cannot pass
# ~2x the point: no wall is needed behind it.
_DASH_RUN_POINT = 1_000_000


def _apply_dash(points, closed, dash, offset=0.0, org=None):
    """Split a polyline into its 'on' runs per a dash pattern, returning
    [(run_points, False), ...] (all runs open, so they get caps). ``dash`` is a
    list of on/off lengths (odd length is doubled, SVG-style); ``offset`` shifts
    the start along the pattern. Vertices crossed inside an 'on' run are kept so
    joins still render. A run reduced to a single point (zero-length dash) is
    emitted as a dot so round/square caps can still mark it.

    Vegetative (concepts 1/5/20/22): self-arms. The run count is implied by the
    polyline length over the SMALLEST dash entry -- a 1e-9 dash on a 100 px line
    means 1e11 runs -- so that estimate is charged AHEAD, before the loop spins.
    It is feared past its point before the loop; there is no wall behind it."""
    need_organism(org, "_apply_dash")   # internal layer, organism must be threaded
    org.stress(1)
    pat = [float(d) for d in dash]
    if not pat or any(d < 0.0 for d in pat):
        return [(points, closed)]
    if len(pat) % 2 == 1:
        pat = pat + pat
    total = sum(pat)
    if total <= 0.0:
        return [(points, closed)]
    pts = _dedup_pts(points)
    if len(pts) < 2:
        return [(points, closed)]
    if closed and pts[0] != pts[-1]:
        pts = pts + [pts[0]]
        # fear ahead, from a cheap estimate of what we are ABOUT to make.
        # runs ~ polyline_length / smallest_dash_entry. Honest dashes (5px on a
        # 1000px path -> 200 runs) cost pennies; a 1e-9 pattern burns the reserve.
    minp = 0.0
    for d in pat:
        if d > 0.0 and (minp == 0.0 or d < minp):
            minp = d
    plen = 0.0
    for i in range(len(pts) - 1):
        plen += math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
    if minp <= 0.0 or not math.isfinite(plen):
        # degenerate pattern: an infinite run count -- absurd on ANY budget
        org.strangeness(float("inf"), _DASH_RUN_POINT)
    else:
        est = plen / minp                     # upper bound on the runs we are about to make
        org.strangeness(est, _DASH_RUN_POINT) # fear it first (inf/NaN included) ...
        org.stress(1 + int(est) // 16)        # ... then the coarse bulk (est is sane here)
    # seed pattern state from the (normalised) offset
    idx = 0
    rem = pat[0]
    on = True
    o = offset % total
    while o > 1e-9:
        if o >= rem:
            o -= rem
            idx = (idx + 1) % len(pat)
            rem = pat[idx]
            on = not on
        else:
            rem -= o
            o = 0.0
    runs = []
    cur = [pts[0]] if on else None
    eps = 1e-9
    for i in range(len(pts) - 1):
        a = pts[i]
        b = pts[i + 1]
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L == 0.0:
            continue
        ux = (b[0] - a[0]) / L
        uy = (b[1] - a[1]) / L
        t = 0.0
        while L - t > eps:
            step = rem if rem < (L - t) else (L - t)
            t += step
            rem -= step
            pe = (a[0] + ux * t, a[1] + uy * t)
            if on:
                cur.append(pe)
            if rem <= eps:
                if on:
                    if cur is not None and len(cur) >= 1:
                        runs.append((cur, False))
                        if (len(runs) & 4095) == 0:
                            org.stress(int(pow(1.0001, len(runs) >> 12)))
                    cur = None
                else:
                    cur = [pe]
                on = not on
                idx = (idx + 1) % len(pat)
                rem = pat[idx]
    if on and cur is not None and (len(cur) >= 2 or rem <= 1e-9):
        runs.append((cur, False))
    return runs
