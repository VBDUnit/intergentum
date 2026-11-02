# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Analysis class hierarchy (internal) -- the read-only sibling of _effects.

An Effect maps an image to a NEW image; an Analysis MEASURES an image and returns
a value (per-channel ranges, a count, a rectangle). Public API stays functional:
the thin wrappers in __init__ build one of these and call measure().

What the base owns (so no measuring function repeats it by hand):
  * Frame / Animation dispatch with ONE organism threaded through every frame;
  * the per-frame charge, up front and coarse: 1 for being asked, then
    one sweep charge with the pixel << 1 -- a measurement reads every sample once;
  * the transient working memory of a frame's measurement as cortisol, charged
    before the sweep and released when the frame is done (the peak, not a sum);
  * folding the frames' answers into one for an animation (_combine).
A subclass supplies _measure_raw (one frame) and, when frames must be merged,
_combine; _finish shapes the folded value into the public result.
"""
import array as _array
import math as _math
from collections import namedtuple as _namedtuple

from ._core import (
    Frame, Animation, need_organism, validate_buffer,
    format_channels, format_bits, format_kind, has_alpha, bytes_per_pixel,
    pixel_formats,
)
from ._resize import _channel_stats_raw, _count_hidden_raw


class Analysis:
    """Base: a read-only measurement of a Frame or an Animation."""

    # Per-op cost knob of the sweep charge (same meaning as charge_transform's): the
    # pixel stays << 1, so an honest large image never burns on a single read.
    px_divisor = 4096

    def measure(self, image, org):
        need_organism(org, "Analysis.measure")   # the wrapper arms, we demand
        org.stress(1)                             # being asked costs
        if isinstance(image, Animation):
            frames = image.frames
        elif isinstance(image, Frame):
            frames = (image,)
        else:
            raise TypeError("expected a Frame or Animation")
        acc = None
        first = True
        for fr in frames:
            w, h, fmt = fr.width, fr.height, fr.pixel_format
            org.stress(1)                                         # per frame
            org.stress(1 + (w * h * format_channels(fmt)) // self.px_divisor)
            with org.scope():                                     # working set
                org.charge(self._scratch_bytes(w, h, fmt))        # BEFORE the sweep
                v = self._measure_raw((w, h, fmt, fr.data), org)
            acc = v if first else self._combine(acc, v)
            first = False
        return self._finish(acc, frames[0].pixel_format)

    # -- subclass hooks ---------------------------------------------------------
    def _measure_raw(self, img, org):     # (w,h,fmt,data) -> per-frame value
        need_organism(org, "Analysis._measure_raw")
        raise NotImplementedError

    def _combine(self, acc, value):       # fold one more frame into the answer
        raise NotImplementedError

    def _finish(self, acc, fmt):          # shape the folded value
        return acc

    def _scratch_bytes(self, w, h, fmt):  # transient memory of ONE frame's sweep
        return 0


# --------------------------------------------------------------------------
# per-channel (min, max)
# --------------------------------------------------------------------------

class ChannelStats(Analysis):
    """Per-channel (min, max); an animation's ranges are unioned across frames."""

    def _scratch_bytes(self, w, h, fmt):
        n = w * h
        if format_kind(fmt) == "float" or format_bits(fmt) == 16:
            s = 4 if format_kind(fmt) == "float" else 2
            return s * n * format_channels(fmt) + s * n   # array view + one stride
        return n                              # one byte plane at a time

    def _measure_raw(self, img, org):
        need_organism(org, "ChannelStats._measure_raw")
        return [list(x) for x in _channel_stats_raw(img)]

    def _combine(self, acc, value):
        for i, (mn, mx) in enumerate(value):
            if mn < acc[i][0]:
                acc[i][0] = mn
            if mx > acc[i][1]:
                acc[i][1] = mx
        return acc

    def _finish(self, acc, fmt):
        keys = _channel_keys(fmt)
        return {keys[i]: (acc[i][0], acc[i][1]) for i in range(len(keys))}


def _order(fmt):
    """Channel order string in buffer order ('bgra', 'bgr', 'gray')."""
    return pixel_formats()[fmt]["order"]


def _channel_keys(fmt):
    """One key per channel: 'b','g','r'[,'a'] -- or 'gray' for the single gray
    channel (the order STRING 'gray' is four letters but one channel)."""
    o = _order(fmt)
    return ("gray",) if o == "gray" else tuple(o)


# --------------------------------------------------------------------------
# colour hidden under alpha == 0
# --------------------------------------------------------------------------

class HiddenPixels(Analysis):
    """Pixels with alpha == 0 but a non-zero colour; summed across frames."""

    def _scratch_bytes(self, w, h, fmt):
        if not has_alpha(fmt):
            return 0
        n = w * h
        if format_kind(fmt) == "float":
            return 4 * n * format_channels(fmt)
        return 4 * n if format_bits(fmt) == 8 else 0   # four byte planes (8-bit)

    def _measure_raw(self, img, org):
        need_organism(org, "HiddenPixels._measure_raw")
        return _count_hidden_raw(img)

    def _combine(self, acc, value):
        return acc + value


# --------------------------------------------------------------------------
# content bounds: the rectangle that is NOT background
# --------------------------------------------------------------------------

class Rect(_namedtuple("Rect", "x y width height")):
    """A pixel rectangle: top-left corner (x, y) plus its size. ``empty`` is True
    for a zero-area rect (content_bounds returns Rect(0, 0, 0, 0) when the whole
    image is background)."""
    __slots__ = ()

    @property
    def empty(self):
        return self.width <= 0 or self.height <= 0


CORNERS = ("top_left", "top_right", "bottom_left", "bottom_right")


def _check_tolerance(tolerance):
    if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)):
        raise TypeError("tolerance must be a number in [0, 1], got %r" % (tolerance,))
    t = float(tolerance)
    if not (0.0 <= t <= 1.0):          # also rejects NaN
        raise ValueError("tolerance must be in [0, 1] (a fraction of the channel "
                         "range), got %r" % (tolerance,))
    return t


def _check_background(background):
    if isinstance(background, str):
        s = background.lower()
        if s != "auto" and s not in CORNERS:
            raise ValueError("background must be 'auto', a corner (%s) or a colour "
                             "tuple, got %r" % (", ".join(CORNERS), background))
        return s
    if isinstance(background, (tuple, list)):
        if not 1 <= len(background) <= 4:
            raise ValueError("background colour must have 1..4 channel values, "
                             "got %d" % len(background))
        return tuple(background)
    raise TypeError("background must be 'auto', a corner name or a colour tuple, "
                    "got %r" % (background,))


def _native_colour(fmt, colour):
    """A caller colour (BUFFER order, the format's own units, like fill_channels;
    'max'/'min' allowed) -> a tuple of native samples. For an alpha format the
    alpha may be omitted: it is then fully opaque."""
    ch = format_channels(fmt)
    kind = format_kind(fmt)
    top = 1.0 if kind == "float" else (255 if format_bits(fmt) == 8 else 65535)
    vals = list(colour)
    if has_alpha(fmt) and len(vals) == ch - 1:
        vals.append(top)
    if len(vals) != ch:
        raise ValueError("background colour for %s needs %d values in buffer order "
                         "(%s), got %d" % (fmt, ch, _order(fmt).upper(), len(colour)))
    out = []
    for v in vals:
        if isinstance(v, str):
            s = v.lower()
            if s not in ("max", "min"):
                raise ValueError("channel value must be a number or 'max'/'min'")
            v = top if s == "max" else (0.0 if kind == "float" else 0)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise TypeError("channel value must be a number, got %r" % (v,))
        if kind == "float":
            v = float(v)
            if not _math.isfinite(v):
                raise ValueError("background channel must be finite, got %r" % (v,))
        else:
            if not isinstance(v, int):
                raise TypeError("%s channel values are integers, got %r" % (fmt, v))
            if not 0 <= v <= top:
                raise ValueError("%s channel value must be in 0..%d, got %d"
                                 % (fmt, top, v))
        out.append(v)
    return tuple(out)


def _pixel_at(img, x, y):
    w, h, fmt, data = img
    ch = format_channels(fmt)
    bpp = bytes_per_pixel(fmt)
    o = (y * w + x) * bpp
    px = data[o:o + bpp]
    if format_kind(fmt) == "float":
        a = _array.array("f")
        a.frombytes(px)
        return tuple(a)
    if format_bits(fmt) == 16:
        return tuple(px[2 * c] | (px[2 * c + 1] << 8) for c in range(ch))
    return tuple(px)


def _transparent(fmt, colour):
    """A fully transparent background: only alpha is compared (the colour under
    alpha == 0 is invisible -- and is exactly where hidden data lives)."""
    return has_alpha(fmt) and colour[3] == 0


def _same(fmt, p, bg, t):
    if _transparent(fmt, bg):
        return abs(p[3] - bg[3]) <= t
    return all(abs(p[c] - bg[c]) <= t for c in range(len(bg)))


class ContentBounds(Analysis):
    """The smallest rectangle holding every pixel that differs from the
    background. The background is a colour, one corner's pixel, or 'auto' -- the
    majority of the four corners (no majority -> undecided). ``tolerance`` is the
    largest per-channel difference that still counts as background, as a fraction
    of the channel range (0 = exact). For an animation the frames' rectangles
    are unioned (one rect crops every frame); an undecided frame makes the whole
    answer undecided.

    Per frame: Rect (content found), Rect(0,0,0,0) (all background) or None
    (undecided)."""

    def __init__(self, background="auto", tolerance=0.0):
        self.background = _check_background(background)
        self.tolerance = _check_tolerance(tolerance)

    def _scratch_bytes(self, w, h, fmt):
        # one row copy, its per-channel planes and 0/1 masks (several per channel
        # at 16 bit), and the bit-masks built from them -- O(row), never O(image)
        return 16 * w * bytes_per_pixel(fmt) + 4096

    # -- background ---------------------------------------------------------------
    def _units(self, fmt):
        if format_kind(fmt) == "float":
            return self.tolerance
        top = 255 if format_bits(fmt) == 8 else 65535
        return int(self.tolerance * top + 1e-9)

    def _resolve_bg(self, img, t):
        w, h, fmt, _ = img
        b = self.background
        if isinstance(b, tuple):
            return _native_colour(fmt, b)
        pts = {"top_left": (0, 0), "top_right": (w - 1, 0),
               "bottom_left": (0, h - 1), "bottom_right": (w - 1, h - 1)}
        if b != "auto":
            return _pixel_at(img, *pts[b])
        groups = []                    # [representative, count]
        for name in CORNERS:
            p = _pixel_at(img, *pts[name])
            for g in groups:
                if _same(fmt, p, g[0], t):
                    g[1] += 1
                    break
            else:
                groups.append([p, 1])
        groups.sort(key=lambda g: -g[1])
        best = groups[0][1]
        if best < 2 or (len(groups) > 1 and groups[1][1] == best):
            return None                # all four differ, or a 2 + 2 tie
        return groups[0][0]

    # -- the sweep ------------------------------------------------------------------
    def _measure_raw(self, img, org):
        need_organism(org, "ContentBounds._measure_raw")
        w, h, fmt, data = img
        validate_buffer(w, h, fmt, data)
        if w == 0 or h == 0:
            return Rect(0, 0, 0, 0)
        t = self._units(fmt)
        bg = self._resolve_bg(img, t)
        if bg is None:
            return None
        ch = format_channels(fmt)
        chans = (3,) if _transparent(fmt, bg) else tuple(range(ch))
        if format_kind(fmt) == "float":
            rows = _rows_float(w, h, ch, data, bg, t, chans)
        elif format_bits(fmt) == 16:
            rows = _rows_uint16(w, h, ch, data, bg, t, chans)
        else:
            rows = _rows_uint8(w, h, ch, data, bg, t, chans)
        top = bottom = left = right = None
        for y, lo, hi in rows:
            if top is None:
                top = y
            bottom = y
            if left is None or lo < left:
                left = lo
            if right is None or hi > right:
                right = hi
        if top is None:
            return Rect(0, 0, 0, 0)
        return Rect(left, top, right - left + 1, bottom - top + 1)

    def _combine(self, acc, value):
        if acc is None or value is None:
            return None
        if acc.empty:
            return value
        if value.empty:
            return acc
        x0 = min(acc.x, value.x)
        y0 = min(acc.y, value.y)
        x1 = max(acc.x + acc.width, value.x + value.width)
        y1 = max(acc.y + acc.height, value.y + value.height)
        return Rect(x0, y0, x1 - x0, y1 - y0)


# Row scanners: yield (y, first, last) for every row that holds non-background
# pixels. Each row becomes per-pixel 0/1 bytes through bytes.translate (C speed),
# the 0/1 bytes become one big int per row, channels merge with | and &, and the
# first/last set bits give the row's extent -- no Python loop over pixels for the
# integer formats. (float32 has no byte trick and walks the row.)

def _ext(m):
    return ((m & -m).bit_length() - 1) >> 3, (m.bit_length() - 1) >> 3


def _rows_uint8(w, h, ch, data, bg, t, chans):
    tabs = [(c, bytes(0 if abs(v - bg[c]) <= t else 1 for v in range(256)))
            for c in chans]
    stride = w * ch
    whole = bytes(bg) * w if (t == 0 and len(chans) == ch) else None
    fb = int.from_bytes
    for y in range(h):
        row = data[y * stride:(y + 1) * stride]
        if row == whole:
            continue
        m = 0
        for c, tab in tabs:
            m |= fb(row[c::ch].translate(tab), "little")
        if m:
            lo, hi = _ext(m)
            yield y, lo, hi


def _rows_uint16(w, h, ch, data, bg, t, chans):
    # interval test lo <= v <= hi on a little-endian 16-bit sample, from its high
    # byte H and low byte L:  out = H outside [loH, hiH]
    #                              | (H == loH and L < loL) | (H == hiH and L > hiL)
    tabs = []
    for c in chans:
        lo = bg[c] - t if bg[c] > t else 0          # interval floor at 0, no cap
        hi = bg[c] + t if bg[c] + t < 65535 else 65535
        loH, loL, hiH, hiL = lo >> 8, lo & 255, hi >> 8, hi & 255
        tabs.append((c,
                     bytes(1 if (v < loH or v > hiH) else 0 for v in range(256)),
                     bytes(1 if v == loH else 0 for v in range(256)),
                     bytes(1 if v == hiH else 0 for v in range(256)),
                     bytes(1 if v < loL else 0 for v in range(256)),
                     bytes(1 if v > hiL else 0 for v in range(256))))
    stride = w * ch * 2
    whole = None
    if t == 0 and len(chans) == ch:
        whole = b"".join(bytes((v & 255, v >> 8)) for v in bg) * w
    step = 2 * ch
    fb = int.from_bytes
    for y in range(h):
        row = data[y * stride:(y + 1) * stride]
        if row == whole:
            continue
        m = 0
        for c, out_t, eqlo_t, eqhi_t, below_t, above_t in tabs:
            L = row[2 * c::step]
            H = row[2 * c + 1::step]
            m |= fb(H.translate(out_t), "little")
            m |= (fb(H.translate(eqlo_t), "little") & fb(L.translate(below_t), "little"))
            m |= (fb(H.translate(eqhi_t), "little") & fb(L.translate(above_t), "little"))
        if m:
            lo, hi = _ext(m)
            yield y, lo, hi


def _rows_float(w, h, ch, data, bg, t, chans):
    stride = w * ch * 4
    whole = _array.array("f", bg).tobytes() * w if (t == 0 and len(chans) == ch) else None
    for y in range(h):
        row = data[y * stride:(y + 1) * stride]
        if row == whole:
            continue
        a = _array.array("f")
        a.frombytes(row)
        first = last = None
        for x in range(w):
            o = x * ch
            for c in chans:
                if not abs(a[o + c] - bg[c]) <= t:     # NaN counts as content
                    if first is None:
                        first = x
                    last = x
                    break
        if first is not None:
            yield y, first, last
