# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ergonomic public layer over the drawing primitives.

The primitives in _draw/_text are deliberately dumb (raw bytearray + bytes
colour). This module is the friendly face: a Canvas that round-trips a frozen
Frame to a mutable buffer and back, a colour packer that turns plain 0..255 RGBA
into the canvas format's bytes, and a one-call watermark() helper.

Colour convention for pack_color: r, g, b, a given as 0..255 regardless of the
target depth. They are scaled to the format (8-bit as-is, 16-bit via v*257, float
via v/255) and laid out in the internal BGRA channel order.
"""

import struct
import math

from ._core import (
    armed, need_organism,
    FrameMeta, Frame, bytes_per_pixel, _require_format, has_alpha,
    format_bits, format_channels, format_kind,
    DEFAULT, frame_to_bitmap, frame_from_bitmap, _ensure_format,
    LimitExceededError, Homeostasis, Limits,
)
from . import _native
from . import _draw
from . import _text
from . import _fontreg
from ._resize import _swar_downscale

__all__ = ["pack_color", "Canvas", "Graphics", "watermark", "add_caption", "tile_watermark"]


def pack_color(pixel_format, r, g, b, a=255):
    """Pack an 0..255 RGBA colour into ``pixel_format``'s pixel bytes (BGRA order,
    scaled to the format's depth). Alpha is dropped for alpha-less formats."""
    desc = _require_format(pixel_format)
    bits = desc["bits"]
    kind = desc["kind"]
    alpha = desc["channels"] == 4
    if desc["channels"] == 1:
        # grayscale: collapse the colour to one luminance sample (Rec.601).
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        if kind == "float":
            return struct.pack("<f", lum / 255.0)
        if bits == 8:
            return bytes((round(lum) & 0xFF,))
        return struct.pack("<H", (round(lum) * 257) & 0xFFFF)   # gray16
    if kind == "float":
        vals = [b / 255.0, g / 255.0, r / 255.0]
        if alpha:
            vals.append(a / 255.0)
        return struct.pack("<%df" % len(vals), *vals)
    if bits == 8:
        out = bytes((b & 0xFF, g & 0xFF, r & 0xFF))
        return out + bytes((a & 0xFF,)) if alpha else out
    if bits == 16:
        chans = [b * 257, g * 257, r * 257]
        if alpha:
            chans.append(a * 257)
        return struct.pack("<%dH" % len(chans), *chans)
    raise ValueError(f"pack_color: unsupported format {pixel_format!r}")


def _as_color(canvas_fmt, color):
    """Accept either ready pixel bytes or an (r,g,b[,a]) tuple."""
    if isinstance(color, (bytes, bytearray)):
        return bytes(color)
    if isinstance(color, (tuple, list)):
        return pack_color(canvas_fmt, *color)
    raise TypeError("color must be bytes or an (r,g,b[,a]) tuple")


def _resolve_plate(canvas_fmt, fill_bytes, bg_color):
    """Backing-plate colour: None -> no plate; "auto" -> black/white contrasting the
    fill (Rec.601); else the given colour."""
    if bg_color is None:
        return None
    if bg_color == "auto":
        return _text._auto_contrast(fill_bytes)
    return _as_color(canvas_fmt, bg_color)


def _resolve_outline(canvas_fmt, fill_bytes, outline_color, outline_width, size):
    """(outline_bytes|None, width). "auto" -> contrasting black/white; width<=0 with a
    colour given -> a sensible default from the text size (max(1, ~6% of size))."""
    if outline_color is None:
        return None, 0
    oc = (_text._auto_contrast(fill_bytes) if outline_color == "auto"
          else _as_color(canvas_fmt, outline_color))
    ow = int(outline_width) if outline_width and outline_width > 0 else max(1, int(round(size * 0.06)))
    return oc, ow


def _coverage_bytes(mask):
    """Turn a gray8 / gray16 mask (Canvas or Frame) into a 1-byte-per-pixel
    coverage buffer. gray16 is quantised by taking the high byte (value >> 8)."""
    fmt = mask.pixel_format
    if fmt == "gray8":
        return mask.data
    if fmt == "gray16":
        return bytes(mask.data[1::2])      # little-endian high byte == sample >> 8
    raise ValueError("alpha_blit: mask must be gray8 or gray16, got %r" % (fmt,))


# each canvas side is bit-gated (a CHARGE on its bit-width, squared) BEFORE
# width*height is ever computed -- a hostile 200-MB-long side dies on the O(1)
# estimate instead of hanging the multiply. No wall: a merely large side passes the
# gate cheaply, and its memory is then charged to cortisol before allocation.


def _check_canvas_dims(width, height, org):
    if not isinstance(width, int) or not isinstance(height, int):
        raise ValueError("canvas dimensions must be int")
    if width < 0 or height < 0:
        raise ValueError("canvas dimensions must be non-negative")
    org.fear_sides(width, height)       # bits, bits, width, height -- BEFORE
                                        # width*height is ever computed


class Canvas:
    """A mutable drawing surface. Wraps a width x height buffer in one pixel
    format; methods mirror the primitives but accept colours as (r,g,b[,a])
    tuples (or ready bytes). Round-trips Frames via from_frame()/to_frame()."""

    __slots__ = ("width", "height", "pixel_format", "bpp", "data")

    def __init__(self, width, height, pixel_format, data=None, homeostasis=None):
        homeostasis = armed(homeostasis)   # never a free public op
        _check_canvas_dims(width, height, homeostasis)   # bit-gate BEFORE width*height
        self.width = width
        self.height = height
        self.pixel_format = pixel_format
        self.bpp = bytes_per_pixel(pixel_format)
        nbytes = width * height * self.bpp
            # cortisol BEFORE we grab the buffer -- the ONLY memory guarantee
            # in-process -- then RELEASED after: the fresh bytes are the object's
            # LIVE memory, which is a FACT-STATE held by the caller/facade, NOT a
            # hormone on the shared organism. So on the way out cortisol returns to
            # baseline (net-zero, like add/to_bitmap/clone_frame); the transient charge
            # still burns a starved organism, and the peak is recorded.
        homeostasis.stress(1)             # being asked costs
        homeostasis.charge(nbytes)        # peak-live memory, pre-allocation
        if data is None:
            self.data = bytearray(nbytes)
        else:
            self.data = bytearray(data)
            if len(self.data) != nbytes:
                raise ValueError("data length does not match width*height*bpp")
        homeostasis.release(nbytes)       # net-zero: buffer is the holder's fact-state

    # ---- frame round-trip ----
    @classmethod
    def from_frame(cls, frame, homeostasis=None):
        homeostasis = armed(homeostasis)   # never a free public op
        return cls(frame.width, frame.height, frame.pixel_format, frame.data,
                   homeostasis=homeostasis)

    def to_frame(self, duration_ms=-1):
        meta = FrameMeta(self.width, self.height, self.pixel_format,
                         duration_ms=duration_ms)
        return Frame(meta, bytes(self.data))

    def color(self, r, g, b, a=255):
        return pack_color(self.pixel_format, r, g, b, a)

    def graphics(self, multiplier=1.0, organism=None, supersample=1,
                 antialias=True, aa_samples=4, aa_gamma=True,
                 wu_lines=True, thin_threshold=1):
        """Open a drawing session over this canvas. The session owns the
        vegetative organism (serotonin + cortisol); the canvas itself is just a
        long-lived buffer. multiplier (0..1000) scales BOTH the serotonin budget
        and the cortisol ceiling: it raises the beast's
        tolerance, not the machine's memory. Pass ``organism`` to share one
        budget across a larger operation (ignores multiplier).

        ``antialias`` (default on) rasterises shape edges with coverage
        anti-aliasing: ``aa_samples`` Y-subrows per pixel row plus analytic X
        coverage, blended onto the canvas; ``aa_gamma`` mixes edge pixels in
        linear light. Pass ``antialias=False`` for the classic hard edges (and for
        byte-exact comparisons against the raw rasteriser).

        ``supersample`` turns on SSAA anti-aliasing: an integer factor N (2, 3,
        4, ...) draws on an N x scratch and integrates it back down on finish, or
        ``"auto"`` to pick N from the canvas size. With N > 1 a session that must
        be committed (finish() or a ``with`` block) is returned. SSAA already
        anti-aliases, so coverage AA is off inside such a session."""
        if supersample == "auto":
            supersample = _auto_supersample(self.width, self.height)
        n = int(supersample)
        if n <= 1:
            return Graphics(self, multiplier, organism, antialias, aa_samples, aa_gamma,
                            wu_lines, thin_threshold)
        return _SupersampledSession(self, n, multiplier, organism)

    def to_bitmap(self, fmt=None):
        """Export this canvas as a plain (w, h, format, stride, bytes) tuple."""
        return frame_to_bitmap(self.to_frame(), fmt, homeostasis=self.h)

    @classmethod
    def from_bitmap(cls, bitmap, limits=DEFAULT, homeostasis=None):
        """Build a Canvas from an untrusted bitmap tuple (validated + copied)."""
        homeostasis = armed(homeostasis, limits)   # never a free public op
        return cls.from_frame(frame_from_bitmap(bitmap, limits, homeostasis=homeostasis), homeostasis=homeostasis)


# ---- caption -------------------------------------------------------------
_CAPTION_TARGET_CHARS = 22          # aim for ~this many chars per line (15-30)
_CAPTION_PROP_AVG = 0.52            # mean advance / size in proportional mode
_CAPTION_MONO_AVG = 1.0             # mono advance == size


# Points (heavy-honest x 10), feared past -- no caps:
_CAPTION_GROWTH_POINT = 30.0       # result/original area: a heavy honest caption ~3x
_TILE_COUNT_POINT = 100_000        # watermark tiles: heavy honest ~10k on a big image

def add_caption(frame, text, *, position="auto", bg_color=(0, 0, 0),
                text_color=(255, 255, 255), rel_size=1.0, mode="prop",
                wrap="word", h_align="left", v_align="top", pad=None,
                min_size=16, side_threshold=3.0, side_col_min=500,
                font=None, homeostasis=None):
    """Grow the canvas and render ``text`` as a caption/disclaimer band, returning
    a NEW frame. The original pixels are copied in untouched (top-left); the added
    strip is filled with ``bg_color`` and the text drawn in ``text_color``.

    Layout. position "auto" puts the band BELOW the image, unless it is tall and
    narrow (height >= side_threshold*width) -> a column on the RIGHT of width
    max(image_width, side_col_min). "bottom"/"top" force the band below/above the
    image; "side" forces the right column. The wrap width is fixed (image width for
    top/bottom, or the column width on the side), so the needed text height is a
    single measure, not a search. ``rel_size`` multiplies the auto cap-height (chosen
    so a line holds ~15-30 chars); the result never drops below ``min_size``. ``mode``
    "prop"|"mono", ``wrap`` "none"|"word"|"char".

    Memory. Before ANY allocation the growth is FEARED, not capped: the
    result/original area ratio past its point (a heavy honest caption grows the image
    ~3x, x10 -> 30) is charged steeply, and the result buffer is charged to cortisol
    before it exists. A tiny image plus a novella dies of the charge instead of
    trying to allocate half the universe.
    """
    homeostasis = armed(homeostasis)   # never a free public op
    fmt = frame.pixel_format
    bpp = bytes_per_pixel(fmt)
    w, h = frame.width, frame.height
    homeostasis.stress(1)                       # being asked costs

    if position == "auto":
        position = "side" if h >= side_threshold * w else "bottom"

    col_w = max(w, side_col_min) if position == "side" else w
    if pad is None:
        pad = int(max(8, min(64, 0.04 * col_w)))
    inner_w = col_w - 2 * pad
    if inner_w < 1:
        inner_w = 1

    # pick a cap-height that lands ~TARGET_CHARS per line. Rather than guess an
    # average glyph width (it differs Latin vs Cyrillic), measure THIS text once
    # at a reference size and derive its real mean advance/char -- self-calibrating.
    flat = text.replace("\n", " ")
    n_chars = len(flat)
    if n_chars > 0:
        ref = 100
        ref_w = _text.measure_text(flat, ref, mode=mode, font=font, org=homeostasis).advance_w
        per_char = ref_w / (ref * n_chars)          # mean advance / size
        if per_char <= 0:
            per_char = _CAPTION_PROP_AVG if mode == "prop" else _CAPTION_MONO_AVG
    else:
        per_char = _CAPTION_PROP_AVG if mode == "prop" else _CAPTION_MONO_AVG
    size = int(round(inner_w / (_CAPTION_TARGET_CHARS * per_char) * rel_size))
    if size < min_size:
        size = min_size

    # measure the wrapped block (no allocation -- pure geometry)
    m = _text.measure_wrapped(text, inner_w, size, mode=mode, wrap=wrap, font=font,
                              homeostasis=homeostasis)
    # ceil (+1px) so the band is never a hair too short: a fractional block_h
    # rounded DOWN would make draw_text_rect's vertical fit drop the last line,
    # silently truncating the barrier. It must contain every line.
    band_h = int(math.ceil(m.advance_h)) + 1

    if position == "side":
        new_w = w + col_w
        new_h = max(h, band_h + 2 * pad)
    else:                                   # "top" or "bottom"
        new_w = w
        new_h = h + band_h + 2 * pad

    # ---- fear the growth BEFORE allocating anything (no caps) ----
    homeostasis.fear_sides(new_w, new_h)         # sides before the multiply
    orig_area = w * h
    new_area = new_w * new_h
    homeostasis.strangeness(new_area / (orig_area or 1), _CAPTION_GROWTH_POINT)

    # ---- allocate and draw (the buffer is charged to cortisol first) ----
    homeostasis.charge(new_area * bpp)           # released after hand-off -> net-zero
    out = Canvas(new_w, new_h, fmt, homeostasis=homeostasis).graphics(organism=homeostasis)
    if bg_color is not None:
        out.fill(bg_color)
    img_y = band_h + 2 * pad if position == "top" else 0
    out.blit(Canvas.from_frame(frame, homeostasis=homeostasis), 0, img_y)    # original pixels, untouched

    if position == "side":
        rx, ry, rw = w + pad, pad, inner_w
        rh = new_h - 2 * pad
    elif position == "top":
        rx, ry, rw = pad, pad, inner_w
        rh = band_h
    else:                                   # bottom
        rx, ry, rw = pad, h + pad, inner_w
        rh = new_h - h - 2 * pad

    out.text_rect(rx, ry, rw, rh, text, size, text_color, mode=mode, wrap=wrap,
                  h_align=h_align, v_align=v_align, ellipsis=False, clip=True,
                  font=font)
    result = out.to_frame(duration_ms=frame.duration_ms)
    homeostasis.release(new_area * bpp)          # net-zero: the new frame is handed off
    return result


# ---- diagonal tiling watermark -------------------------------------------
def tile_watermark(frame, text, *, size=None, angle_deg=30.0,
                   color=(255, 255, 255), opacity=0.22,
                   outline_color=None, outline_width=0, thickness=None,
                   gap_x=None, gap_y=None, phase=0.0, mode="prop", wobble=None,
                   font=None, homeostasis=None):
    """Stamp ``text`` repeated as a rotated diagonal lattice across the WHOLE
    frame, translucently, and return a NEW frame (input untouched).

    The classic stock/confidential overlay: hard to crop out (it is everywhere).
    ``angle_deg`` rotates the lattice; ``opacity`` is the blend strength;
    ``outline_color``/``outline_width`` add a contrasting halo so the text stays
    legible over any background. ``gap_x``/``gap_y`` are the spacing between
    repeats (px; default ~1.5/1.2*size). ``phase`` in [0,1) slides the lattice
    along the text axis by one tile -- step it per frame for a seamless crawling
    animation (it is periodic, so phase 0 and 1 match). ``wobble`` (a Wobble)
    makes every tile drift/deform, each tile on its OWN seed so the grid does not
    pulse in lockstep -- combine with phase for a watermark whose shape and
    position both move in time (breaks temporal-median / fixed-template removal).

    All strokes go into a one-byte-per-pixel coverage mask first, then one blend
    pass composites it, so crossings never double-darken.
    """
    homeostasis = armed(homeostasis)   # never a free public op
    homeostasis.fear_text_size(size)   # caller's numbers feared before any arithmetic
    homeostasis.fear_coords(thickness)   # caller's numbers feared before any arithmetic
    fmt = frame.pixel_format
    bpp = bytes_per_pixel(fmt)
    W, H = frame.width, frame.height
    if size is None:
        size = max(16, int(min(W, H) * 0.05))
    if thickness is None:
        thickness = max(1, int(round(size * 0.08)))
    if gap_x is None:
        gap_x = size * 1.5
    if gap_y is None:
        gap_y = size * 1.2

    fnt = _text.Font.coerce(font)
    is_outline = fnt.is_outline
    if is_outline:
        ring_letters = []
        base_rings, text_w = _text._line_polys(text, fnt, size, org=homeostasis,
                                               letters=ring_letters)
        cell_h = sum(_fontreg.vmetrics(fnt, size, org=homeostasis)[:2])   # ascent + descent
    else:
        _, text_w = _text._line_segments(text, size, mode=mode)
        cell_h = _text._CELL_H_UNITS * size
    step_u = text_w + gap_x
    step_v = cell_h + gap_y
    if step_u <= 0 or step_v <= 0:
        raise ValueError(
            "tile_watermark: non-positive spacing (step_u=%.1f step_v=%.1f) -- "
            "gap too negative for this text/size" % (step_u, step_v))

    th = math.radians(angle_deg)
    c = math.cos(th)
    s = math.sin(th)

    # project the frame corners into the rotated (u,v) basis to know how many
    # tiles cover it; +/-1 ring of overscan so rotation and phase leave no gap.
    us = []
    vs = []
    for (px, py) in ((0, 0), (W, 0), (0, H), (W, H)):
        us.append(c * px + s * py)
        vs.append(-s * px + c * py)
    phase_off = (phase % 1.0) * step_u
    # fear the tile count on FLOATS, before any int(): a minuscule step, a NaN angle
    # or an infinite phase dies here instead of raising OverflowError/ValueError.
    est = ((max(us) - min(us)) / step_u + 3.0) * ((max(vs) - min(vs)) / step_v + 3.0)
    homeostasis.strangeness(est, _TILE_COUNT_POINT)
    i0 = int(math.floor((min(us) - phase_off) / step_u)) - 1
    i1 = int(math.ceil((max(us) - phase_off) / step_u)) + 1
    j0 = int(math.floor(min(vs) / step_v)) - 1
    j1 = int(math.ceil(max(vs) / step_v)) + 1

    tile_count = (i1 - i0 + 1) * (j1 - j0 + 1)
    homeostasis.stress(1)
    homeostasis.stress(1 + tile_count)           # predictable loop weight
    homeostasis.charge(2 * W * H * bpp)          # mask + out peak, pre-alloc

    has_outline = outline_color is not None and outline_width > 0
    mask = bytearray(W * H)

    wob_on = wobble is not None and wobble.active()
    base_segs = None
    if not is_outline and not wob_on:
        base_segs, _ = _text._line_segments(text, size, mode=mode)

    for j in range(j0, j1 + 1):
        for i in range(i0, i1 + 1):
            u = i * step_u + phase_off
            v = j * step_v
            ox = c * u - s * v
            oy = s * u + c * v
            if wob_on:
                seed = _text._prng((i * 73856093) ^ (j * 19349663))
                tw = _text.Wobble(t=wobble.t, letter_amp=wobble.letter_amp,
                                  point_amp=wobble.point_amp, freq=wobble.freq,
                                  seed_base=seed)
            if is_outline:
                # rotate each contour's points and fill the vector directly (the
                # axis-aligned stamp cannot be rotated); nonzero keeps counters.
                # Wobble bends the LOCAL contours first, each tile on its own seed.
                rings = (_text._wobble_rings(base_rings, ring_letters, tw, size, org=homeostasis)
                         if wob_on else base_rings)
                rrings = [[(ox + c * x - s * y, oy + s * x + c * y) for (x, y) in ring]
                          for ring in rings]
                if has_outline:
                    hw = max(1, 2 * outline_width)
                    for ring in rrings:
                        n = len(ring)
                        for k in range(n):
                            x1, y1 = ring[k]
                            x2, y2 = ring[(k + 1) % n]
                            _draw.draw_line(mask, W, H, x1, y1, x2, y2, b"\x01", hw, org=homeostasis)
                _draw._fill_polygons(mask, W, H, rrings, b"\x02", "nonzero", org=homeostasis)
                continue
            if wob_on:
                segs, _ = _text._line_segments(text, size, mode=mode, wobble=tw)
            else:
                segs = base_segs
            # rotate each local segment by theta and translate to the tile origin
            rseg = []
            for (x1, y1, x2, y2) in segs:
                rseg.append((
                    ox + c * x1 - s * y1, oy + s * x1 + c * y1,
                    ox + c * x2 - s * y2, oy + s * x2 + c * y2,
                ))
            if has_outline:
                for (a1, b1, a2, b2) in rseg:
                    _draw.draw_line(mask, W, H, a1, b1, a2, b2, b"\x01",
                                    thickness + 2 * outline_width, org=homeostasis)
            for (a1, b1, a2, b2) in rseg:
                _draw.draw_line(mask, W, H, a1, b1, a2, b2, b"\x02", thickness, org=homeostasis)

    out = Canvas.from_frame(frame, homeostasis=homeostasis)
    levels = {2: (_as_color(fmt, color), opacity)}
    if has_outline:
        levels[1] = (_as_color(fmt, outline_color), opacity)
    _draw.blend_mask(out.data, W, H, mask, fmt, levels, homeostasis)
    result = out.to_frame(duration_ms=frame.duration_ms)
    homeostasis.release(2 * W * H * bpp)         # net-zero: the new frame is handed off
    return result


def watermark(frame, text, *, size=None, color=(255, 255, 255),
              bg_color=(0, 0, 0), opacity=0.45, position="bottom",
              pad=None, thickness=None, font=None, homeostasis=None):
    """Stamp a translucent warning banner with ``text`` onto a decoded frame and
    return a NEW frame (the input is untouched -- frames are frozen).

    The banner is rendered on its own scratch canvas in the frame's format, then
    alpha-composited over the frame so both text and backing plate share one
    opacity. position is 'top' or 'bottom'; size defaults to ~6% of frame height.
    """
    homeostasis = armed(homeostasis)   # never a free public op
    homeostasis.fear_text_size(size)   # caller's numbers feared before any arithmetic
    homeostasis.fear_coords(thickness)   # caller's numbers feared before any arithmetic
    fmt = frame.pixel_format
    bpp = bytes_per_pixel(fmt)
    homeostasis.stress(1)
    homeostasis.charge(frame.width * frame.height * bpp)   # base copy
    base = Canvas.from_frame(frame, homeostasis=homeostasis).graphics(organism=homeostasis)
    if size is None:
        size = max(10, frame.height // 16)
    if pad is None:
        pad = max(4, size // 3)
    if thickness is None:
        thickness = max(1, int(round(size * 0.08)))

    tw, th = _text.text_extents(text, size, font=font, homeostasis=homeostasis)
    band_h = int(round(th)) + 2 * pad

    # scratch banner canvas, frame-wide
    band_bytes = frame.width * band_h * bpp
    homeostasis.charge(band_bytes)              # scratch band
    band = Canvas(frame.width, band_h, fmt, homeostasis=homeostasis).graphics(organism=homeostasis)
    if bg_color is not None:
        band.fill_rect(0, 0, frame.width, band_h, bg_color)
    band.text(frame.width // 2, pad, text, size, color,
              thickness=thickness, h_align="center", v_align="top", font=font)

    y = 0 if position == "top" else max(0, frame.height - band_h)
    base.alpha_blit(band, 0, y, opacity)
    result = base.to_frame(duration_ms=frame.duration_ms)
    homeostasis.release(band_bytes)
    homeostasis.release(frame.width * frame.height * bpp)
    return result


# ---------------------------------------------------------------------------
# Graphics: a short-lived drawing SESSION over a long-lived Canvas buffer.
# The organism (serotonin + cortisol) lives HERE, not on the canvas: a buffer
# can outlive and be shared across many sessions, so a budget on it would be
# meaningless. Everything that touches pixels lives on Graphics and self-charges
# Obtain via canvas.graphics(multiplier).
# ---------------------------------------------------------------------------

# Initial serotonin: logarithmic in canvas area -- a bigger
# canvas barely buys more budget, so it never buys tolerance to a flood; the
# teeth are in op-count and persistence, not in pixels. Floor keeps a tiny
# canvas usable. EXAMPLES, tunable by methodology, not law.
_GFX_SERO_SCALE = 10_000_000          # 1e7 * ln(area / 1e6)
_GFX_SERO_FLOOR = 2_000_000           # a tiny canvas still affords a normal session
_GFX_CORT_CAP = 1024 ** 3             # cortisol ceiling (1 GiB): tolerance, not physical RAM
_DASH_ACCEL_KNEE = 50000              # dash runs past this start an accelerating surcharge


def _initial_serotonin(width, height, multiplier):
    area = width * height             # width/height already gated at Canvas creation
    base = _GFX_SERO_FLOOR + int(_GFX_SERO_SCALE * math.log(max(area, 1_000_000) / 1_000_000))
    return int(base * multiplier)


# --------------------------------------------------------------------------
# Affine image blit (draw_image): resample a source raster onto the target
# through a 2x3 affine (device <- source), by INVERSE mapping so rotation/skew
# leave no holes. Nearest is format-agnostic (a byte copy); bilinear is 8-bit and
# interpolates in PREMULTIPLIED alpha (correct edges) unless the source has no
# alpha channel (straight, faster). Arming lives in Graphics.draw_image.
# --------------------------------------------------------------------------
_DRAW_IMAGE_DET_EPS = 1e-12
# 'auto' sampling: bilinear up to this many output pixels, else nearest. The
# threshold is LOWER for a rotated/skewed transform (its per-pixel path is
# heavier, so the bilinear surcharge bites sooner). Example form.
_DRAW_IMAGE_AUTO_PX = 1_000_000
_DRAW_IMAGE_AUTO_PX_ROT = 250_000


def _affine_inverse(a, b, c, d, e, f):
    """Inverse of the 2x3 affine [X;Y] = A[lx;ly]+t. Returns inverse coeffs
    (ia,ib,ic,id,ie,if) with lx=ia*X+ic*Y+ie, ly=ib*X+id*Y+if, or None if the
    matrix is degenerate (maps the image to a line/point -> nothing to draw)."""
    det = a * d - b * c
    if -_DRAW_IMAGE_DET_EPS < det < _DRAW_IMAGE_DET_EPS:
        return None
    inv = 1.0 / det
    ia = d * inv
    ic = -c * inv
    ib = -b * inv
    id_ = a * inv
    ie = -(ia * e + ic * f)
    if_ = -(ib * e + id_ * f)
    return (ia, ib, ic, id_, ie, if_)


def _affine_device_bbox(a, b, c, d, e, f, sw, sh, cw, ch):
    """Device-space bounding box of the sub-rect's four corners under the affine,
    clipped to the canvas [0,cw)x[0,ch). Returns (x0,y0,x1,y1) ints or None."""
    xs = (e, a * sw + e, c * sh + e, a * sw + c * sh + e)
    ys = (f, b * sw + f, d * sh + f, b * sw + d * sh + f)
    x0 = int(math.floor(min(xs)))
    y0 = int(math.floor(min(ys)))
    x1 = int(math.ceil(max(xs)))
    y1 = int(math.ceil(max(ys)))
    if x0 < 0:
        x0 = 0
    if y0 < 0:
        y0 = 0
    if x1 > cw:
        x1 = cw
    if y1 > ch:
        y1 = ch
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def _resample_nearest(src, sx0, sy0, sw, sh, inv, bpp, ox, oy, ow, oh, edge):
    """Nearest-neighbour resample into a fresh sprite bytearray (ow*oh*bpp).
    Format-agnostic: copies bpp raw bytes per pixel."""
    ia, ib, ic, id_, ie, if_ = inv
    sdata = src.data
    swidth = src.width
    out = bytearray(ow * oh * bpp)
    clamp = (edge == "clamp")
    sx1 = sx0 + sw
    sy1 = sy0 + sh
    di = 0
    for py in range(oh):
        yc = oy + py + 0.5
        base_lx = ic * yc + ie
        base_ly = id_ * yc + if_
        for px in range(ow):
            xc = ox + px + 0.5
            u = sx0 + ia * xc + base_lx
            v = sy0 + ib * xc + base_ly
            ix = int(u) if u >= 0 else int(u) - 1
            iy = int(v) if v >= 0 else int(v) - 1
            if ix < sx0 or ix >= sx1 or iy < sy0 or iy >= sy1:
                if not clamp:
                    di += bpp
                    continue
                ix = sx0 if ix < sx0 else (sx1 - 1 if ix >= sx1 else ix)
                iy = sy0 if iy < sy0 else (sy1 - 1 if iy >= sy1 else iy)
            si = (iy * swidth + ix) * bpp
            out[di:di + bpp] = sdata[si:si + bpp]
            di += bpp
    return out


def _resample_bilinear(src, sx0, sy0, sw, sh, inv, bpp, achan, premult,
                       ox, oy, ow, oh, edge):
    """Bilinear resample into a fresh sprite (ow*oh*bpp), 8-bit channels. When
    ``premult`` the colour channels are interpolated in premultiplied alpha so
    transparent edges do not darken; otherwise straight (opaque source)."""
    ia, ib, ic, id_, ie, if_ = inv
    sdata = src.data
    swidth = src.width
    out = bytearray(ow * oh * bpp)
    clamp = (edge == "clamp")
    sx1 = sx0 + sw
    sy1 = sy0 + sh
    nc = bpp
    di = 0

    def texel(ix, iy):
        # returns list of bpp channel ints, or None if outside (transparent edge)
        if ix < sx0 or ix >= sx1 or iy < sy0 or iy >= sy1:
            if not clamp:
                return None
            ix = sx0 if ix < sx0 else (sx1 - 1 if ix >= sx1 else ix)
            iy = sy0 if iy < sy0 else (sy1 - 1 if iy >= sy1 else iy)
        si = (iy * swidth + ix) * bpp
        return sdata[si:si + bpp]

    for py in range(oh):
        yc = oy + py + 0.5
        base_lx = ic * yc + ie
        base_ly = id_ * yc + if_
        for px in range(ow):
            xc = ox + px + 0.5
            u = sx0 + ia * xc + base_lx - 0.5
            v = sy0 + ib * xc + base_ly - 0.5
            iu = int(u) if u >= 0 else int(u) - 1
            iv = int(v) if v >= 0 else int(v) - 1
            wu = u - iu
            wv = v - iv
            t00 = texel(iu, iv)
            t10 = texel(iu + 1, iv)
            t01 = texel(iu, iv + 1)
            t11 = texel(iu + 1, iv + 1)
            if t00 is None and t10 is None and t01 is None and t11 is None:
                di += bpp
                continue
            w00 = (1 - wu) * (1 - wv)
            w10 = wu * (1 - wv)
            w01 = (1 - wu) * wv
            w11 = wu * wv
            if premult:
                a0 = t00[achan] if t00 else 0
                a1 = t10[achan] if t10 else 0
                a2 = t01[achan] if t01 else 0
                a3 = t11[achan] if t11 else 0
                aout = w00 * a0 + w10 * a1 + w01 * a2 + w11 * a3
                for ch in range(nc):
                    if ch == achan:
                        val = aout
                    else:
                        pm = (w00 * ((t00[ch] * a0) if t00 else 0)
                              + w10 * ((t10[ch] * a1) if t10 else 0)
                              + w01 * ((t01[ch] * a2) if t01 else 0)
                              + w11 * ((t11[ch] * a3) if t11 else 0))
                        val = pm / aout if aout > 0 else 0.0
                    iv2 = int(val + 0.5)
                    out[di + ch] = 0 if iv2 < 0 else (255 if iv2 > 255 else iv2)
            else:
                for ch in range(nc):
                    val = (w00 * (t00[ch] if t00 else 0)
                           + w10 * (t10[ch] if t10 else 0)
                           + w01 * (t01[ch] if t01 else 0)
                           + w11 * (t11[ch] if t11 else 0))
                    iv2 = int(val + 0.5)
                    out[di + ch] = 0 if iv2 < 0 else (255 if iv2 > 255 else iv2)
            di += bpp
    return out


def _resample_bilinear_samples(src, sx0, sy0, sw, sh, inv, fmt, premult,
                               ox, oy, ow, oh, edge):
    """Bilinear resample for 16-bit / float formats: the same geometry (pixel
    centres, edge modes) and the same premultiplied-alpha interpolation as the
    8-bit ``_resample_bilinear``, on real samples instead of bytes."""
    st, scale, ch = _draw._sample_codec(fmt)
    bpp = st.size
    is_float = scale == 1.0
    ia, ib, ic, id_, ie, if_ = inv
    sdata = src.data
    swidth = src.width
    out = bytearray(ow * oh * bpp)
    clamp = (edge == "clamp")
    sx1 = sx0 + sw
    sy1 = sy0 + sh
    achan = ch - 1
    top = int(scale)

    def texel(ix, iy):
        if ix < sx0 or ix >= sx1 or iy < sy0 or iy >= sy1:
            if not clamp:
                return None
            ix = sx0 if ix < sx0 else (sx1 - 1 if ix >= sx1 else ix)
            iy = sy0 if iy < sy0 else (sy1 - 1 if iy >= sy1 else iy)
        return st.unpack_from(sdata, (iy * swidth + ix) * bpp)

    di = 0
    for py in range(oh):
        yc = oy + py + 0.5
        base_lx = ic * yc + ie
        base_ly = id_ * yc + if_
        for px in range(ow):
            xc = ox + px + 0.5
            u = sx0 + ia * xc + base_lx - 0.5
            v = sy0 + ib * xc + base_ly - 0.5
            iu = int(u) if u >= 0 else int(u) - 1
            iv = int(v) if v >= 0 else int(v) - 1
            wu = u - iu
            wv = v - iv
            ts = (texel(iu, iv), texel(iu + 1, iv), texel(iu, iv + 1), texel(iu + 1, iv + 1))
            if ts[0] is None and ts[1] is None and ts[2] is None and ts[3] is None:
                di += bpp
                continue
            ws = ((1 - wu) * (1 - wv), wu * (1 - wv), (1 - wu) * wv, wu * wv)
            vals = [0.0] * ch
            if premult:
                al = [(t[achan] if t else 0) for t in ts]
                aout = sum(w * a for w, a in zip(ws, al))
                for c in range(ch):
                    if c == achan:
                        vals[c] = aout
                    else:
                        pm = sum(w * t[c] * a for w, t, a in zip(ws, ts, al) if t)
                        vals[c] = pm / aout if aout > 0 else 0.0
            else:
                for c in range(ch):
                    vals[c] = sum(w * t[c] for w, t in zip(ws, ts) if t)
            if is_float:
                st.pack_into(out, di, *vals)
            else:
                st.pack_into(out, di, *[0 if v2 < 0.5 else top if v2 >= top else int(v2 + 0.5)
                                        for v2 in vals])
            di += bpp
    return out


def _area_taps(n_in, n_out):
    """For each output index: the input indices it covers and their weights --
    the exact overlap of [o*r, (o+1)*r) with each input cell, divided by r (so
    the weights of one output sum to 1). Works for shrinking and enlarging."""
    r = n_in / n_out
    taps = []
    for o in range(n_out):
        a = o * r
        b = a + r
        i0 = int(a)
        i1 = int(math.ceil(b))
        if i1 > n_in:
            i1 = n_in
        row = []
        for i in range(i0, i1):
            lo = a if a > i else i
            hi = b if b < i + 1 else i + 1
            if hi > lo:
                row.append((i, (hi - lo) / r))
        taps.append(row)
    return taps


def _resample_area(src, fmt, ow, oh, h):
    """Area-average resample ("INTER_AREA"): every output pixel is the mean of the
    source area it covers, with FRACTIONAL weights at the borders -- any scale, not
    only integer factors. Separable (rows, then columns) and streamed: only the
    source rows one output row needs are held. Alpha formats average in
    premultiplied alpha, so transparent pixels do not bleed their colour. All
    formats, on real samples. Returns the packed output buffer."""
    st, scale, ch = _draw._sample_codec(fmt)
    bpp = st.size
    sw, sh = src.width, src.height
    is_float = scale == 1.0
    top = int(scale)
    premult = has_alpha(fmt)
    achan = ch - 1
    tx = _area_taps(sw, ow)
    ty = _area_taps(sh, oh)
    most = max(len(t) for t in ty)
    h.charge((most + 2) * ow * ch * 32)            # the few horizontal rows kept
    try:
        data = src.data
        stride = sw * bpp
        cache = {}

        def hrow(y):
            r = cache.get(y)
            if r is not None:
                return r
            px = list(st.iter_unpack(bytes(data[y * stride:(y + 1) * stride])))
            out = [0.0] * (ow * ch)
            for ox, taps in enumerate(tx):
                base = ox * ch
                for (ix, w) in taps:
                    p = px[ix]
                    if premult:
                        a = p[achan] / scale
                        for c in range(ch):
                            out[base + c] += w * (p[c] if c == achan else p[c] * a)
                    else:
                        for c in range(ch):
                            out[base + c] += w * p[c]
            cache[y] = out
            return out

        res = bytearray(ow * oh * bpp)
        di = 0
        for oy, taps in enumerate(ty):
            h.stress(1 + (ow * ch) // 64)          # an output row, coarse
            first = taps[0][0]
            for old in [k for k in cache if k < first]:
                del cache[old]                     # rows no later output needs
            acc = [0.0] * (ow * ch)
            for (iy, w) in taps:
                row = hrow(iy)
                for k in range(ow * ch):
                    acc[k] += w * row[k]
            for ox in range(ow):
                base = ox * ch
                vals = acc[base:base + ch]
                if premult:
                    a = vals[achan] / scale
                    for c in range(ch):
                        if c != achan:
                            vals[c] = vals[c] / a if a > 0 else 0.0
                if is_float:
                    st.pack_into(res, di, *vals)
                else:
                    st.pack_into(res, di, *[0 if v < 0.5 else top if v >= top else int(v + 0.5)
                                            for v in vals])
                di += bpp
        return res
    finally:
        h.release((most + 2) * ow * ch * 32)


def _resample_sprite(h, src, sx0, sy0, sw, sh, inv, fmt, sampling, edge,
                     x0, y0, ow, oh, axis_aligned):
    """The one place that picks a resampler: 'nearest' copies whole pixels (any
    format); 'bilinear' interpolates -- the fast 8-bit paths (native core, axis
    fast path, general affine) or the sample-exact path for 16-bit / float (a
    bilinear request is never silently served by nearest). Returns a straight-
    alpha sprite of ow x oh; the scratch is charged to cortisol while built."""
    bpp = bytes_per_pixel(fmt)
    scratch = ow * oh * bpp
    h.charge(scratch)                              # cortisol: the sprite
    try:
        if sampling == "bilinear":
            premult = has_alpha(fmt)
            if format_bits(fmt) != 8 or format_kind(fmt) == "float":
                return _resample_bilinear_samples(src, sx0, sy0, sw, sh, inv, fmt, premult,
                                                  x0, y0, ow, oh, edge)
            nc = _native.native_core()
            if nc is not None:
                return _native.nat_resample(nc, src.data, src.width, src.height, bpp, sx0, sy0,
                                            sw, sh, inv, bpp - 1, premult, edge, x0, y0, ow, oh, h)
            if axis_aligned:
                return _resample_axis_bilinear(src, sx0, sy0, sw, sh, inv, bpp, bpp - 1,
                                               premult, x0, y0, ow, oh, edge)
            return _resample_bilinear(src, sx0, sy0, sw, sh, inv, bpp, bpp - 1, premult,
                                      x0, y0, ow, oh, edge)
        if axis_aligned:
            return _resample_axis_nearest(src, sx0, sy0, sw, sh, inv, bpp, x0, y0, ow, oh, edge)
        return _resample_nearest(src, sx0, sy0, sw, sh, inv, bpp, x0, y0, ow, oh, edge)
    finally:
        h.release(scratch)


def _image_at_matrix(sw, sh, x, y, scale, angle):
    """Affine that centres a sw x sh image at (x,y), scaled and rotated ``angle``
    degrees about that centre."""
    ang = math.radians(angle)
    ca = math.cos(ang) * scale
    sa = math.sin(ang) * scale
    cx, cy = sw / 2.0, sh / 2.0
    a, b, c, d = ca, sa, -sa, ca
    return (a, b, c, d, x - (a * cx + c * cy), y - (b * cx + d * cy))


def _image_rect_matrix(sw, sh, dx, dy, dw, dh):
    """Affine that fits a sw x sh image axis-aligned into (dx,dy,dw,dh)."""
    return (dw / float(sw), 0.0, 0.0, dh / float(sh), dx, dy)


# -- axis-aligned fast paths (b==0, c==0): the source X mapping is identical for
# -- every output row, so precompute it ONCE and reuse. Byte-identical to the
# -- general resamplers (same pixel-centre math, same edge/premult), just without
# -- the per-pixel inverse-matrix work. This is the common <image> case.
def _resample_axis_nearest(src, sx0, sy0, sw, sh, inv, bpp, ox, oy, ow, oh, edge):
    ia, ib, ic, id_, ie, if_ = inv          # ib==ic==0 for axis-aligned
    sdata = src.data
    swidth = src.width
    out = bytearray(ow * oh * bpp)
    clamp = (edge == "clamp")
    sx1 = sx0 + sw
    sy1 = sy0 + sh
    cols = [0] * ow                          # source column per output px (-1 = transparent)
    for px in range(ow):
        u = sx0 + ia * (ox + px + 0.5) + ie
        ix = int(u) if u >= 0 else int(u) - 1
        if ix < sx0 or ix >= sx1:
            ix = (sx0 if ix < sx0 else sx1 - 1) if clamp else -1
        cols[px] = ix
    di = 0
    for py in range(oh):
        v = sy0 + id_ * (oy + py + 0.5) + if_
        iy = int(v) if v >= 0 else int(v) - 1
        if iy < sy0 or iy >= sy1:
            if not clamp:
                di += ow * bpp               # whole row outside -> transparent
                continue
            iy = sy0 if iy < sy0 else sy1 - 1
        rb = iy * swidth
        for ix in cols:
            if ix < 0:
                di += bpp
                continue
            si = (rb + ix) * bpp
            out[di:di + bpp] = sdata[si:si + bpp]
            di += bpp
    return out


def _resample_axis_bilinear(src, sx0, sy0, sw, sh, inv, bpp, achan, premult,
                            ox, oy, ow, oh, edge):
    ia, ib, ic, id_, ie, if_ = inv          # ib==ic==0 for axis-aligned
    sdata = src.data
    swidth = src.width
    out = bytearray(ow * oh * bpp)
    clamp = (edge == "clamp")
    sx1 = sx0 + sw
    sy1 = sy0 + sh
    nc = bpp

    def cx(ix):
        if ix < sx0:
            return sx0 if clamp else -1
        if ix >= sx1:
            return sx1 - 1 if clamp else -1
        return ix

    def cy(iy):
        if iy < sy0:
            return sy0 if clamp else -1
        if iy >= sy1:
            return sy1 - 1 if clamp else -1
        return iy

    colinfo = []                             # (ix0, ix1, wu) per output px
    for px in range(ow):
        u = sx0 + ia * (ox + px + 0.5) + ie - 0.5
        iu = int(u) if u >= 0 else int(u) - 1
        colinfo.append((cx(iu), cx(iu + 1), u - iu))
    di = 0
    for py in range(oh):
        v = sy0 + id_ * (oy + py + 0.5) + if_ - 0.5
        iv = int(v) if v >= 0 else int(v) - 1
        wv = v - iv
        iy0 = cy(iv)
        iy1 = cy(iv + 1)
        r0 = iy0 * swidth if iy0 >= 0 else -1
        r1 = iy1 * swidth if iy1 >= 0 else -1
        for (ix0, ix1, wu) in colinfo:
            t00 = sdata[(r0 + ix0) * bpp:(r0 + ix0) * bpp + bpp] if (r0 >= 0 and ix0 >= 0) else None
            t10 = sdata[(r0 + ix1) * bpp:(r0 + ix1) * bpp + bpp] if (r0 >= 0 and ix1 >= 0) else None
            t01 = sdata[(r1 + ix0) * bpp:(r1 + ix0) * bpp + bpp] if (r1 >= 0 and ix0 >= 0) else None
            t11 = sdata[(r1 + ix1) * bpp:(r1 + ix1) * bpp + bpp] if (r1 >= 0 and ix1 >= 0) else None
            if t00 is None and t10 is None and t01 is None and t11 is None:
                di += bpp
                continue
            w00 = (1 - wu) * (1 - wv)
            w10 = wu * (1 - wv)
            w01 = (1 - wu) * wv
            w11 = wu * wv
            if premult:
                a0 = t00[achan] if t00 else 0
                a1 = t10[achan] if t10 else 0
                a2 = t01[achan] if t01 else 0
                a3 = t11[achan] if t11 else 0
                aout = w00 * a0 + w10 * a1 + w01 * a2 + w11 * a3
                for ch in range(nc):
                    if ch == achan:
                        val = aout
                    else:
                        pm = (w00 * ((t00[ch] * a0) if t00 else 0)
                              + w10 * ((t10[ch] * a1) if t10 else 0)
                              + w01 * ((t01[ch] * a2) if t01 else 0)
                              + w11 * ((t11[ch] * a3) if t11 else 0))
                        val = pm / aout if aout > 0 else 0.0
                    iv2 = int(val + 0.5)
                    out[di + ch] = 0 if iv2 < 0 else (255 if iv2 > 255 else iv2)
            else:
                for ch in range(nc):
                    val = (w00 * (t00[ch] if t00 else 0)
                           + w10 * (t10[ch] if t10 else 0)
                           + w01 * (t01[ch] if t01 else 0)
                           + w11 * (t11[ch] if t11 else 0))
                    iv2 = int(val + 0.5)
                    out[di + ch] = 0 if iv2 < 0 else (255 if iv2 > 255 else iv2)
            di += bpp
    return out


def _snap_rect(x, y, w, h):
    """A rectangle given in fractional coordinates snaps to whole pixels: the edges
    round to the nearest pixel boundary (the same rule as text background plates).
    Raw fill_rect / blend_rect take integers only."""
    x0 = int(round(x))
    y0 = int(round(y))
    return x0, y0, int(round(x + w)) - x0, int(round(y + h)) - y0


def _wide_mask_blend(g, mask, brush):
    """Lay a pen/brush onto a WIDE-format canvas (16-bit / float) through a gray8
    coverage mask with the format-aware compositor -- the 8-bit byte blenders must
    never touch 2/4-byte samples. A module function: Graphics' method set is
    watchdog-enforced."""
    cv = g.canvas
    b = _draw.as_brush(brush)
    if b.is_solid:
        _draw._composite_coverage(cv.data, cv.width, cv.height, cv.pixel_format, mask,
                                  g.h, g.antialias and g.aa_gamma,
                                  solid=b.packed(cv.pixel_format))
        return
    g.h.charge(len(cv.data))                       # the colour layer, before it exists
    layer = bytearray(len(cv.data))
    b.fill_buffer(layer, cv.width, cv.height, cv.pixel_format, g.h)
    _draw._composite_coverage(cv.data, cv.width, cv.height, cv.pixel_format, mask,
                              g.h, g.antialias and g.aa_gamma,
                              layer=layer, lbox=(0, 0, cv.width, cv.height))
    g.h.release(len(cv.data))


def _aa_cfg(g):
    """The AA configuration a Graphics session hands to the rasteriser:
    (samples, gamma) for coverage anti-aliasing, or None for hard edges.
    A module function, not a method -- Graphics' method set is watchdog-enforced."""
    return (g.aa_samples, g.aa_gamma) if g.antialias else None


class Graphics:
    """A drawing session over a Canvas. Owns the vegetative organism. Every
    pixel-touching operation -- raw primitives and amplifying drawing alike --
    lives here and charges serotonin (work) and/or cortisol (peak memory)."""

    __slots__ = ("canvas", "h", "antialias", "aa_samples", "aa_gamma",
                 "wu_lines", "thin_threshold")

    def __init__(self, canvas, multiplier=1.0, organism=None,
                 antialias=True, aa_samples=4, aa_gamma=True,
                 wu_lines=True, thin_threshold=1):
        if multiplier < 0:
            multiplier = 0.0
        elif multiplier > 1000:
            multiplier = 1000.0
        self.canvas = canvas
        # Edge anti-aliasing (variant B): K Y-subrows + analytic X coverage, blended
        # onto the target. Default ON; aa_gamma blends edges in linear light.
        self.antialias = bool(antialias)
        self.aa_samples = int(aa_samples) if aa_samples and aa_samples > 0 else 1
        self.aa_gamma = bool(aa_gamma)
        # Thin strokes (thickness <= thin_threshold) are drawn with Wu's algorithm --
        # a 1-pixel anti-aliased line. Thicker ones become outline polygons and go
        # through the coverage rasteriser (proper caps/joins).
        self.wu_lines = bool(wu_lines)
        self.thin_threshold = thin_threshold
        if organism is not None:
            # Share one budget across a larger operation (e.g. the SVG layer:
            # one organism for parse + render). multiplier is then ignored.
            self.h = organism
            return
        self.h = _session_organism(canvas.width, canvas.height, multiplier)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False                       # a plain session has nothing to commit

    # ---- the session's view of its target buffer (read-only convenience) ----
    # A drawing session naturally exposes its target's geometry and lets you grab
    # the result; these just forward to the underlying Canvas (no organism).
    @property
    def width(self):
        return self.canvas.width

    @property
    def height(self):
        return self.canvas.height

    @property
    def pixel_format(self):
        return self.canvas.pixel_format

    @property
    def bpp(self):
        return self.canvas.bpp

    @property
    def data(self):
        return self.canvas.data

    def color(self, r, g, b, a=255):
        return self.canvas.color(r, g, b, a)

    def to_frame(self, duration_ms=-1):
        return self.canvas.to_frame(duration_ms)

    def to_bitmap(self, want_format=None):
        return self.canvas.to_bitmap(want_format)

    # ---- raw buffer primitives (bounded, but still self-charge: nothing free) -
    def set_pixel(self, x, y, color):
        self.h.fear_coords(x, y)   # caller's numbers feared before any arithmetic
        self.h.stress(1)
        cv = self.canvas
        if not (0 <= x < cv.width and 0 <= y < cv.height):
            raise ValueError("set_pixel out of bounds")
        packed = color if isinstance(color, (bytes, bytearray)) \
            else pack_color(cv.pixel_format, *color)
        off = (y * cv.width + x) * cv.bpp
        cv.data[off:off + cv.bpp] = packed

    def get_pixel(self, x, y):
        self.h.fear_coords(x, y)   # caller's numbers feared before any arithmetic
        self.h.stress(1)
        cv = self.canvas
        if not (0 <= x < cv.width and 0 <= y < cv.height):
            raise ValueError("get_pixel out of bounds")
        off = (y * cv.width + x) * cv.bpp
        return bytes(cv.data[off:off + cv.bpp])

    def reset(self):
        """Zero-fill the whole buffer. Coarse charge ~ one per row (charge per span, never per pixel in a hot loop)."""
        cv = self.canvas
        self.h.stress(cv.height if cv.height > 1 else 1)
        cv.data[:] = bytes(len(cv.data))

    def copy_from(self, other):
        """Bulk-copy from another buffer of IDENTICAL format and size."""
        cv = self.canvas
        if (other.width, other.height, other.pixel_format) != \
                (cv.width, cv.height, cv.pixel_format):
            raise ValueError("copy_from requires identical format and size")
        self.h.stress(cv.height if cv.height > 1 else 1)
        cv.data[:] = other.data

    def copy_to(self, other):
        """Bulk-copy into another buffer of IDENTICAL format and size."""
        cv = self.canvas
        if (other.width, other.height, other.pixel_format) != \
                (cv.width, cv.height, cv.pixel_format):
            raise ValueError("copy_to requires identical format and size")
        self.h.stress(cv.height if cv.height > 1 else 1)
        other.data[:] = cv.data

    def pset(self, x, y, color, size=1):
        """Plot a point (VB6-style). size<=1 -> a single pixel; larger -> a
        filled disc of that diameter. Coarse charge ~ diameter (a huge size
        burns out on the charge before the loop runs)."""
        self.h.fear_coords(x, y)   # caller's numbers feared before any arithmetic
        self.h.fear_text_size(size)   # caller's numbers feared before any arithmetic
        cv = self.canvas
        if size is None or size <= 1:
            self.set_pixel(x, y, color)
            return
        self.h.stress(int(size))
        packed = color if isinstance(color, (bytes, bytearray)) \
            else pack_color(cv.pixel_format, *color)
        r = size / 2.0
        rr = r * r
        x0 = max(0, int(x - r)); x1 = min(cv.width - 1, int(x + r))
        y0 = max(0, int(y - r)); y1 = min(cv.height - 1, int(y + r))
        bpp = cv.bpp; W = cv.width; data = cv.data
        for yy in range(y0, y1 + 1):
            dy = yy - y
            for xx in range(x0, x1 + 1):
                dx = xx - x
                if dx * dx + dy * dy <= rr:
                    off = (yy * W + xx) * bpp
                    data[off:off + bpp] = packed

    # ---- fills (amplifying; self-charge via the _draw workers) ----
    def fill(self, brush):
        cv = self.canvas
        b = _draw.as_brush(brush)
        if b.is_solid:
            _draw.fill(cv.data, cv.width, cv.height, b.packed(cv.pixel_format), org=self.h)
        else:
            _draw.fill_polygons_brush(
                cv.data, cv.width, cv.height,
                [[(0, 0), (cv.width, 0), (cv.width, cv.height), (0, cv.height)]],
                b, cv.pixel_format, org=self.h)

    def fill_rect(self, x, y, w, h, brush):
        self.h.fear_coords(x, y, w, h)   # caller's numbers feared before any arithmetic
        cv = self.canvas
        b = _draw.as_brush(brush)
        if b.is_solid:
            x, y, w, h = _snap_rect(x, y, w, h)   # a rectangle snaps to pixels
            _draw.fill_rect(cv.data, cv.width, cv.height, x, y, w, h,
                            b.packed(cv.pixel_format), org=self.h)
        else:
            rect = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
            _draw.fill_polygons_brush(cv.data, cv.width, cv.height, [rect],
                                      b, cv.pixel_format, org=self.h)

    def fill_polygon(self, points, brush, rule="nonzero"):
        cv = self.canvas
        _draw.fill_polygons_brush(cv.data, cv.width, cv.height, [points],
                                  brush, cv.pixel_format, rule, org=self.h,
                                  aa=_aa_cfg(self))

    def fill_polygons(self, subpaths, brush, rule="nonzero"):
        """Fill several device-space contours as one figure (holes / fill-rule).
        ``subpaths`` is a list of point lists. Used by the SVG renderer, which
        flattens and transforms geometry itself before handing it over."""
        cv = self.canvas
        _draw.fill_polygons_brush(cv.data, cv.width, cv.height, list(subpaths),
                                  brush, cv.pixel_format, rule, org=self.h,
                                  aa=_aa_cfg(self))

    def fill_path(self, path, brush, rule="nonzero", tolerance=0.25):
        cv = self.canvas
        subpaths = [pts for pts, _c in _draw.flatten_path(path, tolerance, org=self.h)]
        _draw.fill_polygons_brush(cv.data, cv.width, cv.height, subpaths,
                                  brush, cv.pixel_format, rule, org=self.h,
                                  aa=_aa_cfg(self))

    def ellipse(self, x, y, w, h, brush):
        self.h.fear_coords(x, y, w, h)   # caller's numbers feared before any arithmetic
        cv = self.canvas
        b = _draw.as_brush(brush)
        aa = _aa_cfg(self)
        if b.is_solid and aa is None:
            _draw.fill_ellipse(cv.data, cv.width, cv.height, x, y, w, h,
                               b.packed(cv.pixel_format), org=self.h)
        else:
            # AA (or a gradient) goes through the polygon path: the flattened
            # outline is what the coverage rasteriser can anti-alias.
            pts = _draw.ellipse_polygon(x, y, w, h, org=self.h)
            if pts:
                _draw.fill_polygons_brush(cv.data, cv.width, cv.height, [pts],
                                          b, cv.pixel_format, org=self.h, aa=aa)

    # ---- strokes (amplifying; self-charge through the stroke engine) ----
    def _stroke(self, stroke_fn, centerline_fn, pen, thickness_override=None):
        """Mirror of Canvas._stroke but threaded through the organism: the 1px
        rasterisers self-charge (stroke_fn passes org), the thick path charges
        centre-line points (flatten/arc work), dash runs with an accelerating
        surcharge (the 'backtracking' analogue), the outline pieces, and the
        fill. Transient mask/gradient buffers are charged to cortisol."""
        cv = self.canvas
        h = self.h
        p = _draw.as_pen(pen)
        th = p.thickness if thickness_override is None else thickness_override
        dashed = bool(p.dash)
        # Thin strokes: with AA we want Wu, which works off the CENTRELINE points --
        # so skip the raw 1px rasteriser and fall through to the polyline path below.
        # That single decision anti-aliases line/polyline/rect/ellipse/path/arc alike.
        wu = self.antialias and self.wu_lines and th <= self.thin_threshold
        if th <= 1 and not dashed and not wu:
            if p.brush.is_solid:
                stroke_fn(cv.data, p.brush.packed(cv.pixel_format), th)
            else:
                scratch = cv.width * cv.height + len(cv.data)
                h.charge(scratch)
                mask = bytearray(cv.width * cv.height)
                stroke_fn(mask, b"\xff", th)
                if not _draw._is_byte_format(cv.pixel_format):
                    _wide_mask_blend(self, mask, p.brush)
                else:
                    grad = bytearray(len(cv.data))
                    p.brush.fill_buffer(grad, cv.width, cv.height, cv.pixel_format, h)
                    _draw.alpha_blit(cv.data, cv.width, cv.height, grad,
                                     cv.width, cv.height, 0, 0, 1.0, cv.pixel_format,
                                     mask=mask, org=self.h)
                h.release(scratch)
            return
        subpaths = centerline_fn()
        h.stress(sum(len(pts) for pts, _c in subpaths) or 1)   # centre-line (flatten/arc) work
        if dashed:
            out = []
            for pts, closed in subpaths:
                out.extend(_draw._apply_dash(pts, closed, p.dash, p.dash_offset, h))
            subpaths = out
            nr = len(subpaths)
            h.stress(nr + int((nr / _DASH_ACCEL_KNEE) ** 3))   # runs + accelerating surcharge
        if th > self.thin_threshold:
            polys = _draw._stroke_outline(subpaths, th, p.cap, p.join, p.miter_limit, org=h)
            _draw.fill_polygons_brush(cv.data, cv.width, cv.height, polys,
                                      p.brush, cv.pixel_format, "nonzero", org=h,
                                      aa=_aa_cfg(self))
        elif p.brush.is_solid and not _draw._is_byte_format(cv.pixel_format):
            scratch = cv.width * cv.height
            h.charge(scratch)                          # the coverage mask
            mask = bytearray(scratch)
            for pts, closed in subpaths:
                if wu:
                    _draw.draw_polyline_wu_mask(mask, cv.width, cv.height, pts, closed, org=h)
                else:
                    _draw.draw_polyline(mask, cv.width, cv.height, pts, b"\xff", 1, closed, org=h)
            _wide_mask_blend(self, mask, p.brush)
            h.release(scratch)
        elif p.brush.is_solid:
            col = p.brush.packed(cv.pixel_format)
            for pts, closed in subpaths:
                if wu:
                    _draw.draw_polyline_wu(cv.data, cv.width, cv.height, pts, col,
                                           closed, self.aa_gamma, org=h)
                else:
                    _draw.draw_polyline(cv.data, cv.width, cv.height, pts, col, 1, closed, org=h)
        else:
            scratch = cv.width * cv.height + len(cv.data)
            h.charge(scratch)
            mask = bytearray(cv.width * cv.height)
            for pts, closed in subpaths:
                if wu:
                    # Wu coverage into the mask; alpha_blit already composites by mask/255
                    _draw.draw_polyline_wu_mask(mask, cv.width, cv.height, pts, closed, org=h)
                else:
                    _draw.draw_polyline(mask, cv.width, cv.height, pts, b"\xff", 1, closed, org=h)
            if not _draw._is_byte_format(cv.pixel_format):
                _wide_mask_blend(self, mask, p.brush)
            else:
                grad = bytearray(len(cv.data))
                p.brush.fill_buffer(grad, cv.width, cv.height, cv.pixel_format, h)
                _draw.alpha_blit(cv.data, cv.width, cv.height, grad,
                                 cv.width, cv.height, 0, 0, 1.0, cv.pixel_format,
                                 mask=mask, org=self.h)
            h.release(scratch)

    def line(self, x1, y1, x2, y2, pen, thickness=None):
        self.h.fear_coords(x1, y1, x2, y2, thickness)   # caller's numbers feared before any arithmetic
        cv = self.canvas
        self._stroke(lambda buf, col, th: _draw.draw_line(
            buf, cv.width, cv.height, x1, y1, x2, y2, col, th, org=self.h),
            lambda: [([(x1, y1), (x2, y2)], False)], pen, thickness)

    def polyline(self, points, pen, thickness=None, closed=False):
        self.h.fear_coords(thickness)   # caller's numbers feared before any arithmetic
        cv = self.canvas
        self._stroke(lambda buf, col, th: _draw.draw_polyline(
            buf, cv.width, cv.height, points, col, th, closed, org=self.h),
            lambda: [(points, closed)], pen, thickness)

    def rect(self, x, y, w, h, pen, thickness=None):
        self.h.fear_coords(x, y, w, h, thickness)   # caller's numbers feared before any arithmetic
        cv = self.canvas
        self._stroke(lambda buf, col, th: _draw.draw_rect(
            buf, cv.width, cv.height, x, y, w, h, col, th, org=self.h),
            lambda: [([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True)], pen, thickness)

    def ellipse_outline(self, x, y, w, h, pen, thickness=None):
        self.h.fear_coords(x, y, w, h, thickness)   # caller's numbers feared before any arithmetic
        cv = self.canvas
        self._stroke(lambda buf, col, th: _draw.draw_ellipse(
            buf, cv.width, cv.height, x, y, w, h, col, th, org=self.h),
            lambda: [(_draw.ellipse_polygon(x, y, w, h, org=self.h), True)], pen, thickness)

    def path(self, path, pen, thickness=None, tolerance=0.25):
        self.h.fear_coords(thickness)   # caller's numbers feared before any arithmetic
        cv = self.canvas
        self._stroke(lambda buf, col, th: _draw.draw_path(
            buf, cv.width, cv.height, path, col, th, tolerance, org=self.h),
            lambda: _draw.flatten_path(path, tolerance, org=self.h), pen, thickness)

    def arc(self, cx, cy, rx, ry, start_deg, sweep_deg, pen,
            rotation=0, thickness=None, tolerance=0.25):
        self.h.fear_coords(cx, cy, rx, ry, thickness)   # caller's numbers feared before any arithmetic
        cv = self.canvas

        def _arc_center():
            phi = math.radians(rotation)
            return [(_draw._arc_points(cx, cy, abs(rx), abs(ry), math.cos(phi), math.sin(phi),
                                       math.radians(start_deg), math.radians(sweep_deg), tolerance,
                                       self.h), False)]

        self._stroke(lambda buf, col, th: _draw.draw_arc(
            buf, cv.width, cv.height, cx, cy, rx, ry, rotation,
            start_deg, sweep_deg, col, th, tolerance, org=self.h), _arc_center, pen, thickness)

    # ---- compositing (per-row charge; transient conversion buffer -> cortisol) -
    def blit(self, sprite_canvas, x, y):
        self.h.fear_coords(x, y)   # caller's numbers feared before any arithmetic
        cv = self.canvas
        if sprite_canvas.pixel_format != cv.pixel_format:
            raise ValueError("blit: sprite and canvas formats differ")
        _draw.blit(cv.data, cv.width, cv.height,
                   sprite_canvas.data, sprite_canvas.width, sprite_canvas.height,
                   x, y, cv.bpp, org=self.h)

    def alpha_blit(self, sprite, x=0, y=0, opacity=1.0, mask=None):
        self.h.fear_coords(x, y)   # caller's numbers feared before any arithmetic
        cv = self.canvas
        sw, sh = sprite.width, sprite.height
        scratch = sw * sh * cv.bpp
        self.h.charge(scratch)              # converted-sprite scratch (cortisol)
        src = _ensure_format((sw, sh, sprite.pixel_format, sprite.data), cv.pixel_format, self.h)
        cov = None
        if mask is not None:
            if mask.width != sw or mask.height != sh:
                raise ValueError("alpha_blit: mask geometry must match the sprite")
            cov = _coverage_bytes(mask)
        _draw.alpha_blit(cv.data, cv.width, cv.height,
                         src[3], sw, sh, x, y, opacity, cv.pixel_format, cov, org=self.h)
        self.h.release(scratch)

    def blend_rect(self, x, y, w, h, color, opacity):
        self.h.fear_coords(x, y, w, h)   # caller's numbers feared before any arithmetic
        cv = self.canvas
        x, y, w, h = _snap_rect(x, y, w, h)   # a rectangle snaps to pixels (like text plates)
        _draw.blend_rect(cv.data, cv.width, cv.height, x, y, w, h,
                         _as_color(cv.pixel_format, color), opacity,
                         cv.pixel_format, org=self.h)

    # ---- affine image blit (resample under a 2x3 affine, then composite) ----
    def draw_image(self, src, transform, src_rect=None, sampling="bilinear",
                   edge="transparent", opacity=1.0):
        """Draw source raster ``src`` (a Canvas in THIS canvas's pixel format)
        onto the target through the 2x3 affine ``transform`` = (a,b,c,d,e,f),
        device <- source. ``src_rect`` = (sx,sy,sw,sh) draws only that sub-rect,
        whose local space the transform maps (canvas2d convention). ``sampling``
        is 'nearest' | 'bilinear' | 'auto'; ``edge`` is 'transparent' | 'clamp'.

        Armed: min-1 plus a pre-emptive flinch by the CLIPPED device-bbox area
        (a huge affine paints a huge area -> burnout), and the temp sprite is
        cortisol-charged. The size gate is emergent from the area flinch, no cap."""
        cv = self.canvas
        h = self.h
        h.stress(1)
        if src.pixel_format != cv.pixel_format:
            raise ValueError("draw_image: source and target formats differ")
        fmt = cv.pixel_format
        bpp = cv.bpp
        if src_rect is None:
            sx0, sy0, sw, sh = 0, 0, src.width, src.height
        else:
            sx0, sy0, sw, sh = src_rect
        if sw <= 0 or sh <= 0:
            return
        a, b, c, d, e, f = transform
        inv = _affine_inverse(a, b, c, d, e, f)
        if inv is None:
            return                                        # degenerate -> nothing
        bbox = _affine_device_bbox(a, b, c, d, e, f, sw, sh, cv.width, cv.height)
        if bbox is None:
            return
        x0, y0, x1, y1 = bbox
        ow = x1 - x0
        oh = y1 - y0
        h.stress(ow * oh or 1)                            # flinch by painted area

        axis_aligned = (b == 0.0 and c == 0.0)
        if sampling == "auto":
            budget = _DRAW_IMAGE_AUTO_PX if axis_aligned else _DRAW_IMAGE_AUTO_PX_ROT
            sampling = "bilinear" if ow * oh <= budget else "nearest"

        sprite_bytes = _resample_sprite(h, src, sx0, sy0, sw, sh, inv, fmt, sampling,
                                        edge, x0, y0, ow, oh, axis_aligned)

        sprite = Canvas(ow, oh, fmt, homeostasis=self.h)
        sprite.data[:] = sprite_bytes
        self.alpha_blit(sprite, x0, y0, opacity)          # armed, format-aware

    def draw_image_at(self, src, x, y, scale=1.0, angle=0.0, src_rect=None,
                      sampling="auto", edge="transparent", opacity=1.0):
        """Place ``src`` (or its ``src_rect``) with its CENTRE at (x, y), scaled
        and rotated ``angle`` degrees about that centre. Convenience over the
        matrix form."""
        self.h.fear_coords(x, y)   # caller's numbers feared before any arithmetic
        if src_rect is None:
            sw, sh = src.width, src.height
        else:
            sw, sh = src_rect[2], src_rect[3]
        self.draw_image(src, _image_at_matrix(sw, sh, x, y, scale, angle),
                        src_rect, sampling, edge, opacity)

    def draw_image_rect(self, src, dx, dy, dw, dh, src_rect=None,
                        sampling="auto", edge="transparent", opacity=1.0):
        """Fit ``src`` (or its ``src_rect``) axis-aligned into the device
        rectangle (dx, dy, dw, dh). The common <image> case (hits the fast
        path)."""
        if src_rect is None:
            sw, sh = src.width, src.height
        else:
            sw, sh = src_rect[2], src_rect[3]
        if sw <= 0 or sh <= 0 or dw <= 0 or dh <= 0:
            return
        self.draw_image(src, _image_rect_matrix(sw, sh, dx, dy, dw, dh),
                        src_rect, sampling, edge, opacity)

    # ---- text (per-glyph stroke charge via the threaded draw_line) ----
    def text(self, x, y, text, size, color, thickness=None,
             h_align="left", v_align="top", bg_color=None,
             bg_opacity=0.5, bg_pad=None, mode="prop",
             letter_spacing=1.0, line_spacing=1.0, wobble=None, font=None,
             outline_color=None, outline_width=0):
        self.h.fear_coords(x, y, thickness)   # caller's numbers feared before any arithmetic
        self.h.fear_text_size(size)   # caller's numbers feared before any arithmetic
        cv = self.canvas
        fill = _as_color(cv.pixel_format, color)
        oc, ow = _resolve_outline(cv.pixel_format, fill, outline_color, outline_width, size)
        _text.draw_text(
            cv.data, cv.width, cv.height, x, y,
            fill, text, size,
            thickness=thickness, h_align=h_align, v_align=v_align,
            bg_color=_resolve_plate(cv.pixel_format, fill, bg_color),
            bg_opacity=bg_opacity, bg_pad=bg_pad, fmt=cv.pixel_format,
            mode=mode, letter_spacing=letter_spacing, line_spacing=line_spacing,
            wobble=wobble, org=self.h,
            aa=self.antialias and self.wu_lines, aa_gamma=self.aa_gamma,
            aa_samples=self.aa_samples, font=font,
            outline_color=oc, outline_width=ow,
        )

    def text_rect(self, rx, ry, rw, rh, text, size, color, thickness=None,
                  mode="prop", wrap="word", h_align="left", v_align="top",
                  letter_spacing=1.0, line_spacing=1.0, bg_color=None,
                  bg_opacity=0.5, bg_pad=None, clip=True, ellipsis=True,
                  wobble=None, font=None, outline_color=None, outline_width=0):
        self.h.fear_coords(rx, ry, rw, rh, thickness)   # caller's numbers feared before any arithmetic
        self.h.fear_text_size(size)   # caller's numbers feared before any arithmetic
        cv = self.canvas
        fill = _as_color(cv.pixel_format, color)
        oc, ow = _resolve_outline(cv.pixel_format, fill, outline_color, outline_width, size)
        return _text.draw_text_rect(
            cv.data, cv.width, cv.height, rx, ry, rw, rh,
            fill, text, size,
            thickness=thickness, mode=mode, wrap=wrap,
            h_align=h_align, v_align=v_align,
            letter_spacing=letter_spacing, line_spacing=line_spacing,
            bg_color=_resolve_plate(cv.pixel_format, fill, bg_color),
            bg_opacity=bg_opacity, bg_pad=bg_pad, fmt=cv.pixel_format,
            clip=clip, ellipsis=ellipsis, wobble=wobble, org=self.h,
            aa=self.antialias and self.wu_lines, aa_gamma=self.aa_gamma,
            aa_samples=self.aa_samples, font=font,
            outline_color=oc, outline_width=ow,
        )

    def measure_text(self, text, size, mode="prop", letter_spacing=1.0,
                     line_spacing=1.0):
        self.h.fear_text_size(size)   # caller's numbers feared before any arithmetic
        return _text.measure_text(text, size, mode=mode,
                                  letter_spacing=letter_spacing,
                                  line_spacing=line_spacing, org=self.h)


# ==========================================================================
# Supersampling (SSAA): draw on an N x nearest-upscaled scratch, then collapse
# it back with the integrating (area-average) reducer. A blunt, uniform
# anti-aliaser -- every coordinate / size / thickness / dash / gradient geometry
# is scaled by N going in; the whole scratch is integrated down by N on finish,
# so the edges of everything (fills, strokes, text) come out smooth. Untouched
# pixels round-trip (nearest-up then box-down by the same N is identity).
#
# It is a wrapper around a normal Graphics over the scratch, NOT a change to
# Graphics: the armed, watchdog-classified drawing surface is reused verbatim.
# ==========================================================================
_SS_AREA_BUDGET = 4_000_000        # target scratch pixels: keeps N^2 work bounded


def _auto_supersample(w, h):
    """Pick the SSAA factor by pixel count: tiny canvases get 8x, and the factor
    slides smoothly 8->7->6->...->2->1 as the canvas grows, so the supersampled
    scratch stays ~_SS_AREA_BUDGET pixels regardless of source size."""
    area = w * h
    if area <= 0:
        return 1
    n = int((_SS_AREA_BUDGET / area) ** 0.5 + 0.5)
    return 1 if n < 1 else (8 if n > 8 else n)


def _session_organism(width, height, multiplier):
    """The organism a drawing session is born with when none is handed in: its
    serotonin grows ~log with the surface it draws on, its cortisol ceiling is the
    graphics tolerance -- both scaled by ``multiplier``. One place, so
    a plain session and a supersampled one are born the same way."""
    sero = _initial_serotonin(width, height, multiplier)
    cap = int(_GFX_CORT_CAP * multiplier)
    return Homeostasis(Limits(step_budget=sero, max_output_bytes=cap))


def _nearest_upscale(cv, n, org):
    """A new Canvas n x larger; each source pixel becomes a solid n x n block."""
    bpp = cv.bpp
    sw, sh = cv.width, cv.height
    dw = sw * n
    big = Canvas(dw, sh * n, cv.pixel_format, homeostasis=org)
    src = cv.data
    dst = big.data
    row_bytes = dw * bpp
    for y in range(sh):
        srow = src[y * sw * bpp:(y + 1) * sw * bpp]
        orow = b"".join(bytes(srow[x * bpp:(x + 1) * bpp]) * n for x in range(sw))
        base = y * n * row_bytes
        for k in range(n):
            dst[base + k * row_bytes:base + (k + 1) * row_bytes] = orow
    return big


def _scale_points(points, n):
    return [(x * n, y * n) for (x, y) in points]


def _scale_path(path, n, org):
    if isinstance(path, str):
        path = _draw.parse_svg_path(path, org=org)
    out = []
    for cmd in path:
        c = cmd[0]
        base = c.upper()
        if base in ("H", "V"):
            out.append((c, cmd[1] * n))
        elif base == "A":
            out.append((c, cmd[1] * n, cmd[2] * n, cmd[3], cmd[4], cmd[5],
                        cmd[6] * n, cmd[7] * n))
        elif base == "Z":
            out.append((c,))
        else:
            out.append((c,) + tuple(v * n for v in cmd[1:]))
    return out


def _scale_brush(brush, n):
    b = _draw.as_brush(brush)
    if b.is_solid or getattr(b, "geom", None) is None:
        return brush
    g = b.geom
    if b.gtype == "linear":
        (p0, p1) = g
        ng = ((p0[0] * n, p0[1] * n), (p1[0] * n, p1[1] * n))
    elif b.gtype == "radial":
        cx, cy, r = g
        ng = (cx * n, cy * n, r * n)
    elif b.gtype == "conic":
        cx, cy, ang = g
        ng = (cx * n, cy * n, ang)
    else:
        return brush
    return _draw.GradientBrush(b.gtype, b.stops, ng)


def _scale_pen(pen, n):
    p = _draw.as_pen(pen)
    dash = [d * n for d in p.dash] if p.dash else None
    return _draw.Pen(_scale_brush(p.brush, n), p.thickness * n, dash=dash,
                     cap=p.cap, join=p.join, miter_limit=p.miter_limit,
                     dash_offset=p.dash_offset * n)


class _SupersampledSession:
    """A drawing session that supersamples by an integer factor for anti-alias.
    Quacks like Graphics for vector drawing; commit with finish() or a ``with``
    block. Raster blits are not supported here -- use a 1x session for those."""

    def __init__(self, canvas, n, multiplier=1.0, organism=None,
                 gamma="full", bleed="on"):
        self._src = canvas
        self._n = int(n)
        self._gamma = gamma
        self._bleed = bleed
        # The session's organism exists BEFORE the n x scratch is built, so the
        # scratch is charged to it -- born for the surface actually drawn on.
        if organism is None:
            if multiplier < 0:
                multiplier = 0.0
            elif multiplier > 1000:
                multiplier = 1000.0
            organism = _session_organism(canvas.width * self._n, canvas.height * self._n,
                                         multiplier)
        self._scratch = _nearest_upscale(canvas, self._n, organism)
        # Coverage AA is OFF inside a supersampled session: the NxN downscale is
        # already the anti-aliasing. Doing both would smooth twice and cost K extra
        # scanline passes. They stay orthogonal -- enable it explicitly if wanted.
        self._g = Graphics(self._scratch, multiplier, organism, antialias=False)
        # N^2 pixel work is charged to serotonin: a large N burns out.
        self._g.h.stress(self._scratch.width * self._scratch.height or 1)
        self._committed = False

    # ---- session view (logical geometry / organism) ----
    @property
    def h(self):
        return self._g.h

    @property
    def width(self):
        return self._src.width

    @property
    def height(self):
        return self._src.height

    @property
    def pixel_format(self):
        return self._src.pixel_format

    def color(self, r, g, b, a=255):
        return self._src.color(r, g, b, a)

    def measure_text(self, *a, **k):
        return self._g.measure_text(*a, **k)

    # ---- scaled vector drawing (delegates to the armed inner Graphics) ----
    def fill(self, brush):
        self._g.fill(_scale_brush(brush, self._n))

    def fill_rect(self, x, y, w, h, brush):
        n = self._n
        self._g.fill_rect(x * n, y * n, w * n, h * n, _scale_brush(brush, n))

    def fill_polygon(self, points, brush, rule="nonzero"):
        n = self._n
        self._g.fill_polygon(_scale_points(points, n), _scale_brush(brush, n), rule)

    def fill_polygons(self, subpaths, brush, rule="nonzero"):
        n = self._n
        self._g.fill_polygons([_scale_points(s, n) for s in subpaths],
                              _scale_brush(brush, n), rule)

    def fill_path(self, path, brush, rule="nonzero", tolerance=0.25):
        self._g.fill_path(_scale_path(path, self._n, self._g.h),
                          _scale_brush(brush, self._n), rule, tolerance)

    def ellipse(self, x, y, w, h, brush):
        n = self._n
        self._g.ellipse(x * n, y * n, w * n, h * n, _scale_brush(brush, n))

    def line(self, x1, y1, x2, y2, pen, thickness=None):
        n = self._n
        th = None if thickness is None else thickness * n
        self._g.line(x1 * n, y1 * n, x2 * n, y2 * n, _scale_pen(pen, n), th)

    def polyline(self, points, pen, thickness=None, closed=False):
        n = self._n
        th = None if thickness is None else thickness * n
        self._g.polyline(_scale_points(points, n), _scale_pen(pen, n), th, closed)

    def rect(self, x, y, w, h, pen, thickness=None):
        n = self._n
        th = None if thickness is None else thickness * n
        self._g.rect(x * n, y * n, w * n, h * n, _scale_pen(pen, n), th)

    def ellipse_outline(self, x, y, w, h, pen, thickness=None):
        n = self._n
        th = None if thickness is None else thickness * n
        self._g.ellipse_outline(x * n, y * n, w * n, h * n, _scale_pen(pen, n), th)

    def path(self, path, pen, thickness=None, tolerance=0.25):
        n = self._n
        th = None if thickness is None else thickness * n
        self._g.path(_scale_path(path, n, self._g.h), _scale_pen(pen, n), th, tolerance)

    def arc(self, cx, cy, rx, ry, start_deg, sweep_deg, pen,
            rotation=0, thickness=None, tolerance=0.25):
        n = self._n
        th = None if thickness is None else thickness * n
        self._g.arc(cx * n, cy * n, rx * n, ry * n, start_deg, sweep_deg,
                    _scale_pen(pen, n), rotation, th, tolerance)

    def text(self, x, y, text, size, color, thickness=None, **k):
        n = self._n
        th = None if thickness is None else thickness * n
        self._g.text(x * n, y * n, text, size * n, color, thickness=th, **k)

    def pset(self, x, y, color, size=1):
        n = self._n
        self._g.pset(x * n, y * n, color, size * n)

    # affine image blit IS supported under supersample: composing scale(N) with
    # the transform samples the source at N x device density -> sharper on commit.
    def draw_image(self, src, transform, src_rect=None, sampling="bilinear",
                   edge="transparent", opacity=1.0):
        n = self._n
        m = tuple(v * n for v in transform)               # scale(N) . transform
        self._g.draw_image(src, m, src_rect, sampling, edge, opacity)

    def draw_image_at(self, src, x, y, scale=1.0, angle=0.0, src_rect=None,
                      sampling="auto", edge="transparent", opacity=1.0):
        if src_rect is None:
            sw, sh = src.width, src.height
        else:
            sw, sh = src_rect[2], src_rect[3]
        self.draw_image(src, _image_at_matrix(sw, sh, x, y, scale, angle),
                        src_rect, sampling, edge, opacity)

    def draw_image_rect(self, src, dx, dy, dw, dh, src_rect=None,
                        sampling="auto", edge="transparent", opacity=1.0):
        if src_rect is None:
            sw, sh = src.width, src.height
        else:
            sw, sh = src_rect[2], src_rect[3]
        if sw <= 0 or sh <= 0 or dw <= 0 or dh <= 0:
            return
        self.draw_image(src, _image_rect_matrix(sw, sh, dx, dy, dw, dh),
                        src_rect, sampling, edge, opacity)

    # remaining raster ops still need the sprite upscaled -> use a 1x session
    def blit(self, *a, **k):
        raise NotImplementedError("blit: use a 1x session (no supersample)")

    def alpha_blit(self, *a, **k):
        raise NotImplementedError("alpha_blit: use a 1x session (no supersample)")

    def blend_rect(self, *a, **k):
        raise NotImplementedError("blend_rect: use a 1x session (no supersample)")

    # ---- commit: integrate the scratch down by N into the real buffer ----
    def finish(self):
        if self._committed:
            return self._src
        s = self._scratch
        out = _swar_downscale(s.width, s.height, s.pixel_format, s.data,
                              self._n, self._gamma, self._bleed, 1)
        self._src.data[:] = out
        self._committed = True
        return self._src

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.finish()
        return False
