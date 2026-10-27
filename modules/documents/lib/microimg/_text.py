# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Text drawing with the built-in stroke font -- no TTF, no system font engine.

Drawing glyphs with our own line primitive deliberately removes a whole class of
vulnerabilities (font-parser CVEs, hinting, etc.). Each glyph is a set of stroke
segments in normalised cell coordinates (see _glyphs.py); rendering maps them to
screen pixels and draws them with draw_line.

ONE layout routine (`_layout_line`) turns a string into placed glyphs; draw_text,
measure_text and the wrapping layout all consume it, so a measured box matches the
drawn pixels exactly instead of being guessed from len(text)*size.

Two spacing modes:
  mono -- every glyph occupies one fixed cell (advance == size).
  prop -- advance follows each glyph's ink width plus side bearings (a small,
          hand-tunable table); narrow glyphs (i, l, .) take less room. Default.

Size convention: ``size`` is the cap-height in pixels. One sheet unit = size/1000
px, so a glyph is 0.7*size wide, the monospaced cell pitch is size, and the full
ascender-to-descender box is 1.4*size tall.
"""

import math

from ._core import armed, need_organism, bytes_per_pixel
from . import _glyphs as G
from . import _fontreg as FR
from ._fontreg import Font
from ._draw import _check_target, _is_byte_format, _wide_to_bgra8, _layer_onto_wide, draw_line, fill_rect, blend_rect, _DedupState, _wu_line_solid, _gamma_tables, _stroke_outline, fill_polygons_aa, DEFAULT_FLATTEN_TOLERANCE, flatten_path

__all__ = ["draw_text", "draw_text_rect", "measure_text", "measure_wrapped",
           "text_extents", "TextMetrics", "Wobble"]

_SCALE_W = G.GLYPH_W / G.CELL_W          # 0.70  glyph width / cell pitch
_X_PAD = (G.CELL_W - G.GLYPH_W) / 2.0 / G.CELL_W   # 0.15  left padding in mono cell
_CELL_H_UNITS = (G.DESC - G.ASC)         # 1.40  full box height / cap-height
_ASCENT_UNITS = (G.BASE - G.CAP)         # 1.00  cap-height (baseline-to-cap)
_DESCENT_UNITS = (G.DESC - G.BASE)       # 0.25  baseline-to-descender

# --- proportional spacing: side bearings in normalised-x units (1.0 == a full
#     glyph width == 0.7*cap-height). advance = lsb + ink_width + rsb. The
#     DEFAULT covers most glyphs; overrides trim the air around overhang/round
#     shapes and open them up for narrow ones. Hand-tunable on a pangram. ---
SIDE_BEARING_DEFAULT = (0.10, 0.10)
SIDE_BEARING = {
    # overhang caps: pull the right bearing in so the next glyph tucks under
    "T": (0.04, 0.02), "L": (0.10, 0.02), "V": (0.03, 0.03), "Y": (0.03, 0.03),
    "F": (0.10, 0.04), "P": (0.10, 0.05), "W": (0.03, 0.03), "A": (0.03, 0.03),
    "Г": (0.10, 0.02), "Т": (0.04, 0.02), "У": (0.03, 0.03), "Б": (0.10, 0.05),
    # narrow / vertical glyphs: a touch more air so they don't crowd
    "i": (0.12, 0.12), "j": (0.06, 0.12), "l": (0.12, 0.12), "I": (0.12, 0.12),
    "1": (0.12, 0.12), "|": (0.14, 0.14),
    # punctuation hugs tighter
    ".": (0.06, 0.10), ",": (0.06, 0.10), "!": (0.12, 0.12), ":": (0.12, 0.12),
    ";": (0.10, 0.12), "'": (0.12, 0.12), "`": (0.12, 0.12),
    # round glyphs: even, slightly generous
    "O": (0.08, 0.08), "Q": (0.08, 0.10), "0": (0.08, 0.08), "o": (0.08, 0.08),
    "О": (0.08, 0.08), "С": (0.08, 0.08),
}
# space (no ink): advance in normalised-x units, scaled by letter_spacing too.
SPACE_UNITS = 0.55

_INK_CACHE = {}


def _ink_x(ch):
    """(min_nx, max_nx) ink extent of a glyph, or None for space/unknown. Only
    glyphs of the built-in table are cached (a finite set); an unknown character
    -- any of ~1.1M code points a caller may send -- is not remembered, so the
    cache cannot be grown by input. The table lookup is O(1) anyway."""
    if ch in _INK_CACHE:
        return _INK_CACHE[ch]
    segs = G.GLYPHS.get(ch)
    if not segs:
        return None
    xs = []
    for (x1, y1, x2, y2) in segs:
        xs.append(x1); xs.append(x2)
    r = (min(xs), max(xs))
    _INK_CACHE[ch] = r
    return r


def _auto_thickness(size, bold=False):
    t = int(round(size * (0.14 if bold else 0.08)))
    return t if t >= 1 else 1


# fancy synthetic styles: bold -> heavier stroke (via thickness above); italic ->
# oblique shear about the baseline (tops lean right ~11deg). Real sans/serif use
# their designed bold/italic glyphs instead; this is only for the stroke family.
_ITALIC_SHEAR = 0.20


def _fancy_style(font, size, thickness):
    """(effective_thickness, shear) for a stroke-family Font. bold thickens,
    italic shears. For non-fancy fonts returns the inputs unchanged (shear 0)."""
    bold = bool(font and font.family == "fancy" and font.bold)
    italic = bool(font and font.family == "fancy" and font.italic)
    if thickness is None:
        thickness = _auto_thickness(size, bold)
    elif bold:
        thickness = max(thickness + 1, int(round(thickness * 1.7)))
    return thickness, (_ITALIC_SHEAR if italic else 0.0)


# --------------------------------------------------------------------------
# the single source of truth: lay a string out into placed glyphs
# --------------------------------------------------------------------------
def _advance_of(ch, gw, mode, advance, letter_spacing):
    """Pen step (px) one glyph consumes -- the single advance rule shared by
    layout, measuring and wrapping so they never disagree."""
    if mode == "prop":
        ext = _ink_x(ch)
        if ext is None:
            return SPACE_UNITS * gw * letter_spacing
        ix0, ix1 = ext
        lsb, rsb = SIDE_BEARING.get(ch, SIDE_BEARING_DEFAULT)
        return (lsb + (ix1 - ix0) + rsb) * gw * letter_spacing
    return advance * letter_spacing


def _layout_line(line, size, mode, advance, letter_spacing):
    """Return (placements, total_w) for one line (no newlines).

    placements = [(ch, gx0)] where gx0 is the screen-x (relative to the line's
    pen start) at which the glyph's nx=0 maps; total_w is the pen travel. Both
    drawing and measuring consume exactly this so they never disagree.
    """
    gw = _SCALE_W * size
    pen = 0.0
    out = []
    for ch in line:
        if mode == "prop":
            ext = _ink_x(ch)
            if ext is not None:
                ix0, _ix1 = ext
                lsb, _rsb = SIDE_BEARING.get(ch, SIDE_BEARING_DEFAULT)
                out.append((ch, pen + (lsb - ix0) * gw))
            else:
                out.append((ch, pen + _X_PAD * size))
        else:
            out.append((ch, pen + _X_PAD * size))
        pen += _advance_of(ch, gw, mode, advance, letter_spacing)
    return out, pen


def _same_winding(polys):
    """Force every ring to one winding (CCW) so a nonzero fill UNIONS the stroke
    outlines instead of cancelling them. _stroke_outline winds each ring by its
    stroke's direction; strokes running opposite ways then punched holes where they
    cross/join (a round hole at the crossing, not an hourglass gap)."""
    out = []
    for ring in polys:
        n = len(ring)
        area = 0.0
        for i in range(n):
            x1, y1 = ring[i]
            x2, y2 = ring[(i + 1) % n]
            area += x1 * y2 - x2 * y1
        out.append(ring[::-1] if area < 0.0 else ring)
    return out


def _chain_segments(segs):
    """Group a glyph's flat (x1,y1,x2,y2) strokes into connected polylines, so the
    outline stroker round-JOINS the interior vertices instead of round-CAPPING each
    little segment (which leaves gaps/notches at every bend). A new polyline starts
    wherever a segment does not continue from the previous one's end."""
    polys = []
    cur = None
    for (x1, y1, x2, y2) in segs:
        if cur is not None and abs(x1 - cur[-1][0]) < 1e-6 and abs(y1 - cur[-1][1]) < 1e-6:
            cur.append((x2, y2))
        else:
            cur = [(x1, y1), (x2, y2)]
            polys.append(cur)
    return polys


def _seg_screen(ch, gx0, line_top, size, shear=0.0):
    """Map a placed glyph's strokes to absolute screen segments. `shear` slants
    the glyph about its baseline (synthetic italic; 0 = upright)."""
    segs = G.GLYPHS.get(ch)
    if not segs:
        return ()
    gw = _SCALE_W * size
    base_y = line_top + (G.BASE - G.ASC) * size
    out = []
    for (nx1, ny1, nx2, ny2) in segs:
        sy1 = line_top + (ny1 - G.ASC) * size
        sy2 = line_top + (ny2 - G.ASC) * size
        out.append((
            gx0 + nx1 * gw + shear * (base_y - sy1), sy1,
            gx0 + nx2 * gw + shear * (base_y - sy2), sy2,
        ))
    return out


# --------------------------------------------------------------------------
# wobble: a slow per-letter / per-vertex drift on a closed Lissajous path.
# For STILL images leave amplitudes at 0 (this whole path is skipped, output is
# byte-identical). For ANIMATION pass t in [0,1): integer frequencies make the
# path close, so t=0 and t=1 land on the same point and the loop is seamless. The
# motion is a deterministic function of a per-target seed -- never random in
# time, so a frame is reproducible and the watermark's shape itself shifts over
# time (defeats temporal-median / fixed-template removal, not reading).
# --------------------------------------------------------------------------
_TWO_PI = 2.0 * math.pi


def _prng(seed):
    """Tiny integer avalanche hash -> 32-bit. Stable, not time-dependent."""
    x = (seed * 2654435761 + 0x9E3779B9) & 0xFFFFFFFF
    x ^= x >> 16
    x = (x * 0x85EBCA6B) & 0xFFFFFFFF
    x ^= x >> 13
    x = (x * 0xC2B2AE35) & 0xFFFFFFFF
    x ^= x >> 16
    return x


def _wobble_xy(seed, t, amp_px, freq):
    """Closed Lissajous offset (dx, dy) in px for a target with this seed. amp_px
    is the peak excursion; integer kx, ky in [1, freq] keep the path periodic."""
    h = _prng(seed)
    kx = 1 + (h % freq)
    ky = 1 + ((h >> 5) % freq)
    phx = ((h >> 10) & 1023) / 1024.0
    phy = ((h >> 20) & 1023) / 1024.0
    return (amp_px * math.sin(_TWO_PI * (kx * t + phx)),
            amp_px * math.cos(_TWO_PI * (ky * t + phy)))


class Wobble:
    """Animation drift spec. ``letter_amp``/``point_amp`` are fractions of the cap
    height (0 = off): letter_amp drifts each glyph as a whole, point_amp distorts
    its shape by moving each vertex. ``t`` in [0,1) is the loop phase; ``freq``
    caps the integer Lissajous frequencies (higher = busier path)."""
    __slots__ = ("t", "letter_amp", "point_amp", "freq", "seed_base")

    def __init__(self, t=0.0, letter_amp=0.0, point_amp=0.0, freq=3, seed_base=0):
        self.t = t
        self.letter_amp = letter_amp
        self.point_amp = point_amp
        self.freq = max(1, int(freq))
        self.seed_base = seed_base & 0xFFFFFFFF

    def active(self):
        return self.letter_amp > 0.0 or self.point_amp > 0.0


def _seg_screen_wob(ch, gx0, line_top, size, letter_idx, wob, shear=0.0):
    """Like _seg_screen but applies the wobble: a per-letter origin drift plus a
    per-vertex drift. Vertices shared by several strokes (the corner of L, the
    junction of H, the crossing of +) are de-duplicated by their coordinates so
    they get ONE offset and the strokes stay joined -- the glyph deforms without
    coming apart."""
    segs = G.GLYPHS.get(ch)
    if not segs:
        return ()
    gw = _SCALE_W * size
    t = wob.t
    sb = wob.seed_base
    if wob.letter_amp > 0.0:
        odx, ody = _wobble_xy((sb ^ (letter_idx * 0x9E3779B1)) & 0xFFFFFFFF, t,
                              wob.letter_amp * size, wob.freq)
    else:
        odx = ody = 0.0

    voff = None
    if wob.point_amp > 0.0:
        amp = wob.point_amp * size
        voff = {}
        order = []
        for (x1, y1, x2, y2) in segs:
            for k in ((round(x1, 4), round(y1, 4)), (round(x2, 4), round(y2, 4))):
                if k not in voff:
                    voff[k] = len(order)
                    order.append(k)
        for k in order:
            vi = voff[k]
            seed = (sb ^ ((letter_idx & 0xFFFF) << 15) ^ (vi * 0x9E37 & 0x7FFF)
                    ^ 0x5BD1E995)
            voff[k] = _wobble_xy(seed & 0xFFFFFFFF, t, amp, wob.freq)

    out = []
    base_y = line_top + (G.BASE - G.ASC) * size
    for (nx1, ny1, nx2, ny2) in segs:
        if voff is not None:
            d1 = voff[(round(nx1, 4), round(ny1, 4))]
            d2 = voff[(round(nx2, 4), round(ny2, 4))]
        else:
            d1 = d2 = (0.0, 0.0)
        sy1 = line_top + (ny1 - G.ASC) * size + ody + d1[1]
        sy2 = line_top + (ny2 - G.ASC) * size + ody + d2[1]
        out.append((
            gx0 + nx1 * gw + odx + d1[0] + shear * (base_y - sy1), sy1,
            gx0 + nx2 * gw + odx + d2[0] + shear * (base_y - sy2), sy2,
        ))
    return out


def _line_segments(text, size, mode="prop", letter_spacing=1.0, wobble=None):
    """Stroke segments of a single line laid out at local origin (0,0), plus the
    line's advance width. Used by the tiling watermark, which then rotates and
    translates these into each tile. Newlines are treated as spaces (a tile is one
    line)."""
    line = text.replace("\n", " ")
    advance = size
    placements, total_w = _layout_line(line, size, mode, advance, letter_spacing)
    use_wob = wobble is not None and wobble.active()
    out = []
    li = 0
    for ch, gx0 in placements:
        if use_wob:
            out.extend(_seg_screen_wob(ch, gx0, 0.0, size, li, wobble))
        else:
            out.extend(_seg_screen(ch, gx0, 0.0, size))
        li += 1
    return out, total_w


def _line_polys(text, font, size, letter_spacing=1.0, *, org, letters=None):
    """Outline-font analogue of _line_segments for the rotated tiling watermark:
    the line's glyph contours as filled rings in LOCAL coords (pen from x=0,
    baseline at y=0), plus the advance width. No grid snap -- under rotation the
    pixel grid is meaningless, so the vector is filled directly by the caller.
    ``letters`` (a list) receives the letter index of every ring, for wobble."""
    line = text.replace("\n", " ")
    pen = 0.0
    rings = []
    prev = None
    for li, ch in enumerate(line):
        cp = ord(ch)
        face, gid = FR.resolve_glyph(font, cp, org)
        if prev is not None and prev[0].face_id == face.face_id:   # kerning within one face
            pen += face.kern(prev[1], gid, org) * (size / face.units_per_em)
        prev = (face, gid)
        path, adv, upm, _zones = FR.glyph_vector(font, cp, org)
        s = size / upm                   # the scale of the face that DRAWS this glyph
        dpath = []
        for c in path:
            op = c[0]
            if op == "M" or op == "L":
                dpath.append((op, pen + c[1] * s, -c[2] * s))
            elif op == "C":
                dpath.append((op, pen + c[1] * s, -c[2] * s, pen + c[3] * s,
                              -c[4] * s, pen + c[5] * s, -c[6] * s))
            else:
                dpath.append(c)
        for pts, _closed in flatten_path(dpath, DEFAULT_FLATTEN_TOLERANCE, org=org):
            rings.append(pts)
            if letters is not None:
                letters.append(li)
        pen += adv * s * letter_spacing
    return rings, pen


def _wobble_rings(rings, letters, wob, size, *, org):
    """Wobble for outline contours that are filled as vectors (the tiling
    watermark): letter_amp drifts each letter as a whole (the same per-letter
    formula as everywhere), point_amp bends its shape through a SMOOTH per-letter
    displacement field -- a sine wave over the glyph whose phase runs on the same
    closed Lissajous loop, so the outline breathes without jagging (independent
    jitter on densely flattened points would shred the edge). Periodic in t."""
    need_organism(org, "_wobble_rings")   # internal layer, organism must be threaded
    amp = wob.point_amp * size
    fields = {}
    out = []
    for ring, li in zip(rings, letters):
        org.stress(1 + (len(ring) >> 4))          # a pass over the ring's points
        f = fields.get(li)
        if f is None:
            odx, ody = _letter_wobble_offset(wob, li, size)
            if amp > 0.0:
                h = _prng((wob.seed_base ^ (li * 0x9E3779B1) ^ 0x5BD1E995) & 0xFFFFFFFF)
                kx = 1 + (h % wob.freq)
                ky = 1 + ((h >> 5) % wob.freq)
                ph_x = _TWO_PI * (kx * wob.t + ((h >> 10) & 1023) / 1024.0)
                ph_y = _TWO_PI * (ky * wob.t + ((h >> 20) & 1023) / 1024.0)
                k = _TWO_PI / size                # about one wave per cap height
                ax = k * (0.6 + ((h >> 3) & 7) / 8.0)
                ay = k * (0.6 + ((h >> 13) & 7) / 8.0)
                f = (odx, ody, ph_x, ph_y, ax, ay)
            else:
                f = (odx, ody, None, None, None, None)
            fields[li] = f
        odx, ody, ph_x, ph_y, ax, ay = f
        if ph_x is None:
            out.append([(x + odx, y + ody) for (x, y) in ring])
        else:
            out.append([(x + odx + amp * math.sin(ph_x + ay * y),
                         y + ody + amp * math.cos(ph_y + ax * x)) for (x, y) in ring])
    return out


# --------------------------------------------------------------------------
# outline families (sans / serif): layout + measure + draw via _fontreg stamps.
# Shares the anchor/align/bg/wrap logic with the stroke path; only the per-glyph
# advance (real hmtx) and rendering (coverage stamp) differ.
# --------------------------------------------------------------------------
def _adv_fn(font, size, mode, advance, letter_spacing, *, org):
    """Per-char pen advance (px) callback -- one rule for wrap/ellipsize/measure.
    Outline: real hmtx advance. Stroke: the existing ink/mono rule. A str font is
    coerced; None means the stroke family (internal stroke calls pass None)."""
    if isinstance(font, str):
        font = Font.coerce(font)
    if font is not None and font.is_outline:
        if mode == "mono":     # the same fixed cell _outline_layout_line uses
            cell = (advance if advance is not None else _mono_cell(font, size, org=org)) * letter_spacing
            return lambda ch: cell
        def adv(ch):
            _, a, upm, _ = FR.glyph_vector(font, ord(ch), org)
            return a * (size / upm) * letter_spacing     # the drawing face's scale
        return adv
    gw = _SCALE_W * size
    return lambda ch: _advance_of(ch, gw, mode, advance, letter_spacing)


def _kern_fn(font, size, mode, *, org):
    """Pair-kerning (px) callback matching _outline_layout_line exactly: kerning
    applies only between two consecutive glyphs drawn from the SAME face, in
    proportional mode. None when there is no kerning to account for (stroke
    fonts, mono layout) so wrap/ellipsize sum plain advances as before."""
    if isinstance(font, str):
        font = Font.coerce(font)
    if font is None or not font.is_outline or mode == "mono":
        return None
    def kern(a, b):
        fa, ga = FR.resolve_glyph(font, ord(a), org)
        fb, gb = FR.resolve_glyph(font, ord(b), org)
        if fa.face_id != fb.face_id:   # the same font, even if its face was reopened
            return 0.0
        return fa.kern(ga, gb, org) * (size / fa.units_per_em)
    return kern


def _mono_cell(font, size, *, org):
    """Fixed advance cell (px) for MONOSPACE layout of a proportional vector font:
    the widest advance over a reference set so ordinary glyphs fit one cell. Content-
    independent, so columns line up across lines (the point of mono)."""
    mx = 0.0
    for ch in "0123456789MWmw@%":
        _, adv, upm, _ = FR.glyph_vector(font, ord(ch), org)
        if adv * (size / upm) > mx:
            mx = adv * (size / upm)
    return mx


def _outline_layout_line(line, font, size, letter_spacing, mode="prop", advance=None, *, org):
    """[(codepoint, pen_x)] and total advance width (px) for one line. mode="mono"
    lays every glyph in a fixed cell (advance px, or a font-derived cell), centring
    each glyph's advance box in it; "prop" uses the natural per-glyph advance."""
    pen = 0.0
    out = []
    if mode == "mono":
        cell = (advance if advance is not None else _mono_cell(font, size, org=org)) * letter_spacing
        for ch in line:
            cp = ord(ch)
            _, adv, upm, _ = FR.glyph_vector(font, cp, org)
            out.append((cp, pen + (cell - adv * (size / upm)) / 2.0))   # centre it in the cell
            pen += cell
        return out, pen
    prev = None
    for ch in line:
        cp = ord(ch)
        face, gid = FR.resolve_glyph(font, cp, org)
        if prev is not None and prev[0].face_id == face.face_id:   # kerning within one face
            pen += face.kern(prev[1], gid, org) * (size / face.units_per_em)
        prev = (face, gid)
        out.append((cp, pen))
        _, adv, upm, _ = FR.glyph_vector(font, cp, org)
        pen += adv * (size / upm) * letter_spacing   # the drawing face's scale
    return out, pen


def _outline_measure(text, font, size, letter_spacing, line_spacing, org=None,
                     mode="prop", advance=None):
    need_organism(org, "_outline_measure")   # internal layer, organism must be threaded
    org.stress(len(text) if text else 1)
    asc, desc, gap = FR.vmetrics(font, size, org)
    cell_h = asc + desc + gap
    pitch = cell_h * line_spacing
    lines = text.split("\n")
    widest = 0.0
    ix0 = iy0 = float("inf")
    ix1 = iy1 = float("-inf")
    any_ink = False
    line_top = 0.0
    for line in lines:
        placements, total_w = _outline_layout_line(line, font, size, letter_spacing,
                                                   mode, advance, org=org)
        if total_w > widest:
            widest = total_w
        baseline = line_top + asc
        for cp, penx in placements:
            mask, mw, mh, left, top = FR.glyph_stamp(font, cp, size, org)
            if mw == 0:
                continue
            any_ink = True
            gx0 = penx + left
            gy0 = baseline + top
            if gx0 < ix0: ix0 = gx0
            if gx0 + mw > ix1: ix1 = gx0 + mw
            if gy0 < iy0: iy0 = gy0
            if gy0 + mh > iy1: iy1 = gy0 + mh
        line_top += pitch
    advance_h = (len(lines) - 1) * pitch + cell_h if lines else 0.0
    if not any_ink:
        ix0 = iy0 = ix1 = iy1 = 0.0
    return TextMetrics(
        advance_w=widest, advance_h=advance_h,
        ink_w=ix1 - ix0, ink_h=iy1 - iy0, ink_x0=ix0, ink_y0=iy0,
        ascent=asc, descent=desc, line_pitch=pitch, line_count=len(lines))


def _auto_contrast(color):
    """Black or white bytes (same length/format as `color`) that CONTRAST the fill
    by luminance (Rec.601): a light fill -> black, a dark fill -> white. Used for
    outline_color="auto" / bg_color="auto". Assumes 8-bit B,G,R[,A] (the common
    canvas formats); a plain solid colour (text fill is never a gradient here)."""
    n = len(color)
    if n >= 3:
        lum = 0.114 * color[0] + 0.587 * color[1] + 0.299 * color[2]  # B,G,R order
    else:
        lum = color[0]
    v = 0 if lum >= 128 else 255
    if n >= 4:
        return bytes((v, v, v, 255))
    return bytes((v,) * n)


def _disk_offsets(w):
    """Integer (dx,dy) with dx^2+dy^2 <= w^2, excluding (0,0). Stamping the glyphs
    at all of these is a morphological dilation by radius w -> a clean, even outline
    (better than 8-way offsets, which leave gaps for w>1)."""
    w = int(w)
    if w < 1:
        return []
    out = []
    ww = w * w
    for dy in range(-w, w + 1):
        for dx in range(-w, w + 1):
            if dx == 0 and dy == 0:
                continue
            if dx * dx + dy * dy <= ww:
                out.append((dx, dy))
    return out


def _outline_bg_plate(buf, width, height, bx, by, m, bg_color, bg_opacity,
                      bg_pad, fmt, clip=None, *, org):
    if bg_color is None or m.ink_w <= 0 or m.ink_h <= 0:
        return
    x0 = bx + m.ink_x0 - bg_pad; y0 = by + m.ink_y0 - bg_pad
    x1 = bx + m.ink_x0 + m.ink_w + bg_pad; y1 = by + m.ink_y0 + m.ink_h + bg_pad
    if clip is not None:
        cx0, cy0, cx1, cy1 = clip
        if x0 < cx0: x0 = cx0
        if y0 < cy0: y0 = cy0
        if x1 > cx1: x1 = cx1
        if y1 > cy1: y1 = cy1
    rx = int(round(x0)); ry = int(round(y0))
    rw = int(round(x1 - x0)); rh = int(round(y1 - y0))
    if rw <= 0 or rh <= 0:
        return
    if bg_opacity < 1.0:
        if fmt is None:
            raise ValueError("translucent bg (bg_opacity<1) needs fmt")
        blend_rect(buf, width, height, rx, ry, rw, rh, bg_color, bg_opacity, fmt, org)
    else:
        fill_rect(buf, width, height, rx, ry, rw, rh, bg_color, org=org)


def _letter_wobble_offset(wob, letter_idx, size):
    """Whole-letter drift for outline fonts. In text()/text_rect point_amp is
    ignored (we will not distort a cached stamp; the tiling watermark fills
    vectors and bends them, see _wobble_rings), but letter_amp jitters each glyph's position with the
    SAME per-letter formula the stroke path uses, so both families wobble alike."""
    if wob is None or wob.letter_amp <= 0.0:
        return 0.0, 0.0
    return _wobble_xy((wob.seed_base ^ (letter_idx * 0x9E3779B1)) & 0xFFFFFFFF,
                      wob.t, wob.letter_amp * size, wob.freq)


def _outline_draw_text(buf, width, height, x, y, color, text, font, size,
                       h_align, v_align, bg_color, bg_opacity, bg_pad, fmt,
                       letter_spacing, line_spacing, org, wobble=None,
                       outline_color=None, outline_width=0, mode="prop", advance=None):
    if bg_pad is None:
        bg_pad = size * 0.25
    ow = int(outline_width) if (outline_color is not None and outline_width > 0) else 0
    m = _outline_measure(text, font, size, letter_spacing, line_spacing, org,
                         mode=mode, advance=advance)
    if v_align == "middle":
        by = y - m.advance_h / 2.0
    elif v_align == "bottom":
        by = y - m.advance_h
    else:
        by = float(y)
    asc = m.ascent
    pitch = m.line_pitch
    # pre-lay: each line aligned on the anchor x by ITS OWN width (so a centered
    # block truly centers every line, not just the block), tracking the real ink box.
    laid = []
    ix0 = iy0 = float("inf")
    ix1 = iy1 = float("-inf")
    any_ink = False
    line_top = by
    li = 0
    for line in text.split("\n"):
        placements, total_w = _outline_layout_line(line, font, size, letter_spacing,
                                                   mode, advance, org=org)
        if h_align == "center":
            ox = x - total_w / 2.0
        elif h_align == "right":
            ox = x - total_w
        else:
            ox = float(x)
        baseline = line_top + asc
        laid.append((ox, baseline, placements, li))
        for cp, penx in placements:
            odx, ody = _letter_wobble_offset(wobble, li, size)
            li += 1
            mask, mw, mh, left, top2 = FR.glyph_stamp(font, cp, size, org)
            if mw == 0:
                continue
            any_ink = True
            gx0 = ox + penx + left + odx; gy0 = baseline + top2 + ody
            if gx0 < ix0: ix0 = gx0
            if gx0 + mw > ix1: ix1 = gx0 + mw
            if gy0 < iy0: iy0 = gy0
            if gy0 + mh > iy1: iy1 = gy0 + mh
        line_top += pitch
    if bg_color is not None and any_ink:
        plate = TextMetrics(0, 0, ix1 - ix0, iy1 - iy0, ix0, iy0, asc, m.descent,
                            pitch, m.line_count)
        _outline_bg_plate(buf, width, height, 0.0, 0.0, plate, bg_color,
                          bg_opacity, bg_pad + ow, fmt, org=org)   # grow plate to cover halo

    def _blit_all(col, ddx, ddy):
        for ox, baseline, placements, li0 in laid:
            iox = int(round(ox)) + ddx
            iby = int(round(baseline)) + ddy
            li = li0
            for cp, penx in placements:
                odx, ody = _letter_wobble_offset(wobble, li, size)
                li += 1
                org.stress(1)
                stamp = FR.glyph_stamp(font, cp, size, org)
                FR.blit_stamp(buf, width, height, stamp,
                              iox + int(round(penx + odx)), iby + int(round(ody)),
                              col, org)

    if outline_color is not None and ow > 0:
        for dx, dy in _disk_offsets(ow):        # halo: stamps offset in outline colour
            _blit_all(outline_color, dx, dy)
    _blit_all(color, 0, 0)                       # fill on top


def _outline_draw_text_rect(buf, width, height, rx, ry, rw, rh, color, text, font,
                            size, wrap, h_align, v_align, letter_spacing,
                            line_spacing, bg_color, bg_opacity, bg_pad, fmt,
                            clip, ellipsis, org, wobble=None,
                            outline_color=None, outline_width=0, mode="prop",
                            advance=None):
    if bg_pad is None:
        bg_pad = size * 0.25
    ow = int(outline_width) if (outline_color is not None and outline_width > 0) else 0
    asc, desc, gap = FR.vmetrics(font, size, org)
    cell_h = asc + desc + gap
    pitch = cell_h * line_spacing
    lines = _wrap_text(text, rw, size, mode, (advance if advance is not None else size),
                       letter_spacing, wrap, font=font, org=org)
    visible, truncated = _fit_lines_vertical(lines, rh, pitch, cell_h)
    if truncated and ellipsis and visible:
        visible = visible[:-1] + [
            _ellipsize(visible[-1], rw, size, mode, advance, letter_spacing, font=font, org=org)]
    block_h = (len(visible) - 1) * pitch + cell_h if visible else 0.0
    if v_align == "middle":
        top = ry + (rh - block_h) / 2.0
    elif v_align == "bottom":
        top = ry + (rh - block_h)
    else:
        top = float(ry)
    clipbox = (int(rx), int(ry), int(rx + rw), int(ry + rh)) if clip else None
    # pre-lay lines, track ink box for the bg plate
    laid = []
    ix0 = iy0 = float("inf")
    ix1 = iy1 = float("-inf")
    any_ink = False
    line_top = top
    li = 0
    for line in visible:
        placements, total_w = _outline_layout_line(line, font, size, letter_spacing,
                                                   mode, advance, org=org)
        if h_align == "center":
            ox = rx + (rw - total_w) / 2.0
        elif h_align == "right":
            ox = rx + (rw - total_w)
        else:
            ox = float(rx)
        baseline = line_top + asc
        laid.append((ox, baseline, placements, li))
        for cp, penx in placements:
            odx, ody = _letter_wobble_offset(wobble, li, size)
            li += 1
            mask, mw, mh, left, top2 = FR.glyph_stamp(font, cp, size, org)
            if mw == 0:
                continue
            any_ink = True
            gx0 = ox + penx + left + odx; gy0 = baseline + top2 + ody
            if gx0 < ix0: ix0 = gx0
            if gx0 + mw > ix1: ix1 = gx0 + mw
            if gy0 < iy0: iy0 = gy0
            if gy0 + mh > iy1: iy1 = gy0 + mh
        line_top += pitch
    if bg_color is not None and any_ink:
        m = TextMetrics(0, 0, ix1 - ix0, iy1 - iy0, ix0, iy0, asc, desc, pitch, len(visible))
        _outline_bg_plate(buf, width, height, 0.0, 0.0, m, bg_color, bg_opacity,
                          bg_pad + ow, fmt, clip=clipbox, org=org)   # grow plate to cover halo

    def _blit_all(col, ddx, ddy):
        for ox, baseline, placements, li0 in laid:
            iox = int(round(ox)) + ddx
            iby = int(round(baseline)) + ddy
            li = li0
            for cp, penx in placements:
                odx, ody = _letter_wobble_offset(wobble, li, size)
                li += 1
                org.stress(1)
                stamp = FR.glyph_stamp(font, cp, size, org)
                FR.blit_stamp(buf, width, height, stamp,
                              iox + int(round(penx + odx)), iby + int(round(ody)),
                              col, org, clip=clipbox)

    if outline_color is not None and ow > 0:
        for dx, dy in _disk_offsets(ow):
            _blit_all(outline_color, dx, dy)
    _blit_all(color, 0, 0)
    return not truncated


# --------------------------------------------------------------------------
# metrics
# --------------------------------------------------------------------------
class TextMetrics:
    """Pixel metrics for a text block.

    advance_w/advance_h -- layout box: pen travel (widest line) x line pitches.
    ink_w/ink_h, ink_x0/ink_y0 -- tight box of actually-drawn pixels (thickness
        included), relative to the block top-left (ASC guideline of line 0).
    ascent/descent -- font cap-height and descender depth in px.
    line_pitch -- baseline-to-baseline px; line_count -- number of lines.
    """
    __slots__ = ("advance_w", "advance_h", "ink_w", "ink_h", "ink_x0", "ink_y0",
                 "ascent", "descent", "line_pitch", "line_count")

    def __init__(self, advance_w, advance_h, ink_w, ink_h, ink_x0, ink_y0,
                 ascent, descent, line_pitch, line_count):
        self.advance_w = advance_w; self.advance_h = advance_h
        self.ink_w = ink_w; self.ink_h = ink_h
        self.ink_x0 = ink_x0; self.ink_y0 = ink_y0
        self.ascent = ascent; self.descent = descent
        self.line_pitch = line_pitch; self.line_count = line_count

    def __repr__(self):
        return ("TextMetrics(advance=%gx%g ink=%gx%g @(%g,%g) ascent=%g "
                "descent=%g pitch=%g lines=%d)" % (
                    self.advance_w, self.advance_h, self.ink_w, self.ink_h,
                    self.ink_x0, self.ink_y0, self.ascent, self.descent,
                    self.line_pitch, self.line_count))


def measure_text(text, size, thickness=None, mode="prop", advance=None,
                 letter_spacing=1.0, line_spacing=1.0, org=None, font=None):
    """Measure ``text`` -> TextMetrics, using the same layout as draw_text so the
    ink box lines up with rendered pixels. Multi-line on ``\\n``."""
    org = armed(org)   # never a free public op
    org.fear_text_size(size)   # caller's numbers feared before any arithmetic
    org.fear_coords(thickness)   # caller's numbers feared before any arithmetic
    fnt = Font.coerce(font)
    if fnt.is_outline:
        return _outline_measure(text, fnt, size, letter_spacing, line_spacing,
                                org, mode=mode, advance=advance)
    org.stress(len(text) if text else 1)   # work ~ characters laid out
    thickness, shear = _fancy_style(fnt, size, thickness)
    if advance is None:
        advance = size
    pitch = _CELL_H_UNITS * size * line_spacing
    half = thickness / 2.0

    lines = text.split("\n")
    widest = 0.0
    ix0 = iy0 = float("inf")
    ix1 = iy1 = float("-inf")
    any_ink = False
    line_top = 0.0
    for line in lines:
        placements, total_w = _layout_line(line, size, mode, advance, letter_spacing)
        if total_w > widest:
            widest = total_w
        for ch, gx0 in placements:
            for (x1, y1, x2, y2) in _seg_screen(ch, gx0, line_top, size, shear):
                any_ink = True
                lo_x = (x1 if x1 < x2 else x2) - half
                hi_x = (x1 if x1 > x2 else x2) + half
                lo_y = (y1 if y1 < y2 else y2) - half
                hi_y = (y1 if y1 > y2 else y2) + half
                if lo_x < ix0: ix0 = lo_x
                if hi_x > ix1: ix1 = hi_x
                if lo_y < iy0: iy0 = lo_y
                if hi_y > iy1: iy1 = hi_y
        line_top += pitch

    advance_h = (len(lines) - 1) * pitch + _CELL_H_UNITS * size if lines else 0.0
    if not any_ink:
        ix0 = iy0 = ix1 = iy1 = 0.0

    return TextMetrics(
        advance_w=widest, advance_h=advance_h,
        ink_w=ix1 - ix0, ink_h=iy1 - iy0, ink_x0=ix0, ink_y0=iy0,
        ascent=_ASCENT_UNITS * size, descent=_DESCENT_UNITS * size,
        line_pitch=pitch, line_count=len(lines),
    )


def text_extents(text, size, mode="prop", advance=None,
                 letter_spacing=1.0, line_spacing=1.0, font=None, homeostasis=None):
    """Back-compat shim: (advance_w, advance_h) as plain floats."""
    homeostasis = armed(homeostasis)   # never a free public op
    homeostasis.fear_text_size(size)   # caller's numbers feared before any arithmetic
    homeostasis.stress(1)
    m = measure_text(text, size, mode=mode, advance=advance,
                     letter_spacing=letter_spacing, line_spacing=line_spacing,
                     org=homeostasis, font=font)
    return m.advance_w, m.advance_h


def measure_wrapped(text, max_w, size, thickness=None, mode="prop", wrap="word",
                    letter_spacing=1.0, line_spacing=1.0, font=None, homeostasis=None):
    """Measure ``text`` AFTER wrapping it to ``max_w`` -> TextMetrics. advance_h is
    the height the wrapped block needs; advance_w the widest resulting line. Pure
    geometry, no buffer is allocated -- used to size a caption band before drawing."""
    homeostasis = armed(homeostasis)   # never a free public op
    homeostasis.fear_text_size(size)   # caller's numbers feared before any arithmetic
    homeostasis.fear_coords(thickness)   # caller's numbers feared before any arithmetic
    homeostasis.stress(1)                       # being asked costs
    lines = _wrap_text(text, max_w, size, mode, size, letter_spacing, wrap, font=font, org=homeostasis)
    return measure_text("\n".join(lines), size, thickness=thickness, mode=mode,
                        letter_spacing=letter_spacing, line_spacing=line_spacing,
                        org=homeostasis, font=font)   # per-glyph sweep pays via measure_text


# --------------------------------------------------------------------------
# drawing
# --------------------------------------------------------------------------
def draw_text(buf, width, height, x, y, color, text, size,
              thickness=None, h_align="left", v_align="top",
              bg_color=None, bg_opacity=1.0, bg_pad=None, fmt=None,
              mode="prop", advance=None, letter_spacing=1.0, line_spacing=1.0,
              wobble=None, org=None, aa=False, aa_gamma=True, aa_samples=4,
              font=None, outline_color=None, outline_width=0):
    """Render ``text`` over the frame.

    (x, y) is the anchor; h_align/v_align place the block via the advance box.
    ``mode`` "mono"|"prop"; ``letter_spacing``/``line_spacing`` multiply the
    natural advance / line pitch (1.0 = normal). Backing plate: ``bg_color``
    under the INK box grown by ``bg_pad`` (default ~0.25*size); ``bg_opacity``<1
    blends and then REQUIRES ``fmt``. Unknown chars (incl. space) advance only.
    ``font`` selects the family (default sans); the stroke "fancy" family uses
    the wobble path, the outline sans/serif families use coverage stamps.
    """
    _check_target(buf, width, height, bytes_per_pixel(fmt) if fmt is not None else len(color))   # integrity first
    if fmt is not None and not _is_byte_format(fmt):
        # 16-bit / float: render in a transparent bgra8 layer with the proven 8-bit
        # text path, then composite it onto the real samples (_layer_onto_wide)
        org = armed(org)
        args = dict(locals())
        with org.scope():
            org.charge(width * height * 4)          # the layer, before it exists
            layer = bytearray(width * height * 4)
            for k in ("color", "bg_color", "outline_color"):
                if k in args:
                    args[k] = _wide_to_bgra8(args[k], fmt)
            args.update(buf=layer, fmt="bgra8", org=org)
            draw_text(**args)
            # outline fonts bake gamma into their coverage stamps (blit_stamp then
            # blends in sRGB): composite WITHOUT gamma or it is applied twice; the
            # stroke font blends in linear light itself -> composite with aa_gamma
            gamma = False if Font.coerce(font).is_outline else bool(aa_gamma)
            _layer_onto_wide(buf, width, height, fmt, layer, org, gamma)
        return
    org = armed(org)   # never a free public op
    org.fear_coords(x, y, thickness)   # caller's numbers feared before any arithmetic
    org.fear_text_size(size)   # caller's numbers feared before any arithmetic
    fnt = Font.coerce(font)
    if fnt.is_outline:
        _outline_draw_text(buf, width, height, x, y, color, text, fnt, size,
                           h_align, v_align, bg_color, bg_opacity, bg_pad, fmt,
                           letter_spacing, line_spacing, org, wobble,
                           outline_color=outline_color, outline_width=outline_width,
                           mode=mode, advance=advance)
        return
    thickness, shear = _fancy_style(fnt, size, thickness)
    if advance is None:
        advance = size
    if bg_pad is None:
        bg_pad = size * 0.25

    m = measure_text(text, size, thickness=thickness, mode=mode, advance=advance,
                     letter_spacing=letter_spacing, line_spacing=line_spacing,
                     font=fnt, org=org)

    if h_align == "center":
        bx = x - m.advance_w / 2.0
    elif h_align == "right":
        bx = x - m.advance_w
    else:
        bx = float(x)
    if v_align == "middle":
        by = y - m.advance_h / 2.0
    elif v_align == "bottom":
        by = y - m.advance_h
    else:
        by = float(y)

    if bg_color is not None and m.ink_w > 0 and m.ink_h > 0:
        rx = int(round(bx + m.ink_x0 - bg_pad))
        ry = int(round(by + m.ink_y0 - bg_pad))
        rw = int(round(m.ink_w + 2 * bg_pad))
        rh = int(round(m.ink_h + 2 * bg_pad))
        if bg_opacity < 1.0:
            if fmt is None:
                raise ValueError("translucent bg (bg_opacity<1) needs fmt")
            blend_rect(buf, width, height, rx, ry, rw, rh, bg_color, bg_opacity, fmt, org)
        else:
            fill_rect(buf, width, height, rx, ry, rw, rh, bg_color, org=org)

    dedup = _DedupState()
    # Anti-aliased text. Thin strokes (small sizes) go through Wu. THICK strokes --
    # _auto_thickness gives 2 at size 19+, so most real text -- become outline polygons
    # and are filled ONCE through the coverage rasteriser: overlapping glyph segments
    # then union instead of darkening, and the fill costs a single scan.
    _wu = bool(aa) and thickness <= 1
    _aa_poly = bool(aa) and thickness > 1
    _segs_acc = [] if _aa_poly else None
    _bpp = len(color)
    if _wu and aa_gamma:
        _lin, _delin = _gamma_tables()
    else:
        _lin = _delin = None
    pitch = m.line_pitch
    line_top = by
    use_wob = wobble is not None and wobble.active()
    letter_idx = 0
    for line in text.split("\n"):
        placements, total_w = _layout_line(line, size, mode, advance, letter_spacing)
        if h_align == "center":
            ox = bx + (m.advance_w - total_w) / 2.0
        elif h_align == "right":
            ox = bx + (m.advance_w - total_w)
        else:
            ox = bx
        for ch, gx0 in placements:
            if use_wob:
                segs = _seg_screen_wob(ch, ox + gx0, line_top, size, letter_idx, wobble, shear)
            else:
                segs = _seg_screen(ch, ox + gx0, line_top, size, shear)
            if _aa_poly:
                for poly in _chain_segments(segs):
                    _segs_acc.append((poly, False))
            else:
                for (sx1, sy1, sx2, sy2) in segs:
                    if _wu:
                        org.stress(1)          # same unit as draw_line
                        _wu_line_solid(buf, width, height, sx1, sy1, sx2, sy2,
                                       color, _bpp, _lin, _delin, None, org)
                    else:
                        draw_line(buf, width, height, sx1, sy1, sx2, sy2,
                                  color, thickness, _dedup=dedup, org=org)
            letter_idx += 1
        line_top += pitch
    if _aa_poly and _segs_acc:
        # ONE outline + ONE coverage fill for the whole text: nonzero unions the
        # overlapping glyph strokes, so joins and crossings don't darken.
        polys = _stroke_outline(_segs_acc, thickness, "round", "round", 4.0,
                                DEFAULT_FLATTEN_TOLERANCE, org)
        if polys:
            fill_polygons_aa(buf, width, height, _same_winding(polys), color,
                             "nonzero", None, aa_samples, aa_gamma, org)


# --------------------------------------------------------------------------
# wrapping + rect layout
# --------------------------------------------------------------------------
def _run_w(s, adv, kern):
    """Pen width of a run (str or list of chars) exactly as layout lays it:
    advances + inner kerns."""
    w = 0.0
    prev = None
    for ch in s:
        if kern is not None and prev is not None:
            w += kern(prev, ch)
        w += adv(ch)
        prev = ch
    return w


# closing punctuation that must not START a line (CJK kinsoku + Latin): when a
# break would land right before one, the previous char moves down with it
_NO_LINE_START = frozenset("。、，．：；？！）」』】〕〉》〙〗｝］ー々ゝゞヽヾ…‥・.,:;!?)]}%")


def _char_wrap(s, max_w, adv, kern=None):
    lines = []
    cur = []
    curw = 0.0
    for ch in s:
        w = adv(ch)
        if cur and kern is not None:
            w += kern(cur[-1], ch)
        if cur and curw + w > max_w:
            carry = []
            if ch in _NO_LINE_START and len(cur) > 1:
                carry = [cur.pop()]          # don't start a line with '。' etc.
            lines.append("".join(cur))
            cur = carry
            curw = _run_w(cur + [ch], adv, kern)
        else:
            curw += w
        cur.append(ch)
    lines.append("".join(cur))
    return lines


def _word_wrap(s, max_w, adv, kern=None):
    """Greedy word wrap; a word wider than max_w falls back to char breaking.
    Widths are the ones layout will produce (kerning included), so a line that
    measures <= max_w is never broken and measure_wrapped agrees with drawing."""
    space_w = adv(" ")
    lines = []
    cur = ""
    curw = 0.0
    for word in s.split(" "):
        ww = _run_w(word, adv, kern)
        if ww > max_w:                       # unbreakable as a whole -> char-break
            if cur:
                lines.append(cur); cur = ""; curw = 0.0
            parts = _char_wrap(word, max_w, adv, kern)
            lines.extend(parts[:-1])
            cur = parts[-1]
            curw = _run_w(cur, adv, kern)
            continue
        if cur:
            add = space_w + ww
            if kern is not None:
                add += kern(cur[-1], " ") if cur else 0.0
                add += kern(" ", word[0]) if word else 0.0
        else:
            add = ww
        if cur and curw + add > max_w:
            lines.append(cur); cur = word; curw = ww
        else:
            cur = (cur + " " + word) if cur else word
            curw += add
    lines.append(cur)
    return lines


def _wrap_text(text, max_w, size, mode, advance, letter_spacing, wrap, font=None, *, org):
    """Split ``text`` into display lines that fit ``max_w`` (px). Honours hard
    newlines first, then wrap="none"|"word"|"char" per paragraph."""
    adv = _adv_fn(font, size, mode, advance, letter_spacing, org=org)
    kern = _kern_fn(font, size, mode, org=org)

    out = []
    for para in text.split("\n"):
        if wrap == "none" or max_w <= 0:
            out.append(para)
        elif wrap == "char":
            out.extend(_char_wrap(para, max_w, adv, kern))
        else:
            out.extend(_word_wrap(para, max_w, adv, kern))
    return out


def _fit_lines_vertical(lines, max_h, pitch, cell_h):
    """How many leading lines fit in ``max_h``. Returns (visible, truncated)."""
    if max_h <= 0 or not lines:
        return [], bool(lines)
    if cell_h > max_h:
        k = 1                                # force at least one (clipped) line
    else:
        k = 1 + int((max_h - cell_h) // pitch)
    if k >= len(lines):
        return lines, False
    return lines[:k], True


def _ellipsize(line, max_w, size, mode, advance, letter_spacing, font=None, *, org):
    """Trim trailing chars so ``line`` + '…' fits in ``max_w``."""
    adv = _adv_fn(font, size, mode, advance, letter_spacing, org=org)
    kern = _kern_fn(font, size, mode, org=org)

    ell = "\u2026"
    ell_w = adv(ell)
    s = line.rstrip()
    # prefix pen widths, one pass: pre[i] = laid width of s[:i] (kerning included)
    pre = [0.0]
    for i, ch in enumerate(s):
        w = adv(ch)
        if kern is not None and i:
            w += kern(s[i - 1], ch)
        pre.append(pre[-1] + w)
    # longest prefix (trailing spaces stripped, as before) that still fits with '…'
    i = len(s)
    while i:
        if s[i - 1] != " ":
            tail = ell_w + (kern(s[i - 1], ell) if kern is not None else 0.0)
            if pre[i] + tail <= max_w:
                break
        i -= 1
    return s[:i] + ell


def draw_text_rect(buf, width, height, rx, ry, rw, rh, color, text, size,
                   thickness=None, mode="prop", wrap="word",
                   h_align="left", v_align="top",
                   letter_spacing=1.0, line_spacing=1.0,
                   bg_color=None, bg_opacity=1.0, bg_pad=None, fmt=None,
                   clip=True, ellipsis=True, wobble=None, org=None,
                   aa=False, aa_gamma=True, aa_samples=4, font=None,
                   outline_color=None, outline_width=0):
    """Lay ``text`` out inside the rect (rx, ry, rw, rh).

    wrap "none"|"word"|"char" -- "word" wraps on spaces and char-breaks any word
    too wide to fit (the default). Lines that overflow the rect height are
    dropped; if ``ellipsis`` the last visible line ends with '…'. h_align/v_align
    place the wrapped block within the rect. Backing plate (bg_color/bg_opacity/
    bg_pad) hugs the laid-out ink box. With ``clip`` nothing draws outside the
    rect. Colour/bg are ready bytes in the canvas format; translucent bg needs fmt.
    ``font`` selects the family (default sans).
    """
    _check_target(buf, width, height, bytes_per_pixel(fmt) if fmt is not None else len(color))   # integrity first
    if fmt is not None and not _is_byte_format(fmt):
        # 16-bit / float: render in a transparent bgra8 layer with the proven 8-bit
        # text path, then composite it onto the real samples (_layer_onto_wide)
        org = armed(org)
        args = dict(locals())
        with org.scope():
            org.charge(width * height * 4)          # the layer, before it exists
            layer = bytearray(width * height * 4)
            for k in ("color", "bg_color", "outline_color"):
                if k in args:
                    args[k] = _wide_to_bgra8(args[k], fmt)
            args.update(buf=layer, fmt="bgra8", org=org)
            draw_text_rect(**args)
            # outline fonts bake gamma into their coverage stamps (blit_stamp then
            # blends in sRGB): composite WITHOUT gamma or it is applied twice; the
            # stroke font blends in linear light itself -> composite with aa_gamma
            gamma = False if Font.coerce(font).is_outline else bool(aa_gamma)
            _layer_onto_wide(buf, width, height, fmt, layer, org, gamma)
        return
    org = armed(org)   # never a free public op
    org.fear_coords(rx, ry, rw, rh, thickness)   # caller's numbers feared before any arithmetic
    org.fear_text_size(size)   # caller's numbers feared before any arithmetic
    fnt = Font.coerce(font)
    if fnt.is_outline:
        return _outline_draw_text_rect(
            buf, width, height, rx, ry, rw, rh, color, text, fnt, size, wrap,
            h_align, v_align, letter_spacing, line_spacing, bg_color, bg_opacity,
            bg_pad, fmt, clip, ellipsis, org, wobble,
            outline_color=outline_color, outline_width=outline_width, mode=mode)
    thickness, shear = _fancy_style(fnt, size, thickness)
    advance = size
    if bg_pad is None:
        bg_pad = size * 0.25
    pitch = _CELL_H_UNITS * size * line_spacing
    cell_h = _CELL_H_UNITS * size

    lines = _wrap_text(text, rw, size, mode, advance, letter_spacing, wrap, org=org)
    visible, truncated = _fit_lines_vertical(lines, rh, pitch, cell_h)
    if truncated and ellipsis and visible:
        visible = visible[:-1] + [
            _ellipsize(visible[-1], rw, size, mode, advance, letter_spacing, org=org)]

    block_h = (len(visible) - 1) * pitch + cell_h if visible else 0.0
    if v_align == "middle":
        top = ry + (rh - block_h) / 2.0
    elif v_align == "bottom":
        top = ry + (rh - block_h)
    else:
        top = float(ry)

    # pre-lay every visible line: remember origin + placements, track ink box
    half = thickness / 2.0
    laid = []
    ix0 = iy0 = float("inf")
    ix1 = iy1 = float("-inf")
    any_ink = False
    line_top = top
    for line in visible:
        placements, total_w = _layout_line(line, size, mode, advance, letter_spacing)
        if h_align == "center":
            ox = rx + (rw - total_w) / 2.0
        elif h_align == "right":
            ox = rx + (rw - total_w)
        else:
            ox = float(rx)
        laid.append((ox, line_top, placements))
        for ch, gx0 in placements:
            for (x1, y1, x2, y2) in _seg_screen(ch, ox + gx0, line_top, size, shear):
                any_ink = True
                lo_x = (x1 if x1 < x2 else x2) - half
                hi_x = (x1 if x1 > x2 else x2) + half
                lo_y = (y1 if y1 < y2 else y2) - half
                hi_y = (y1 if y1 > y2 else y2) + half
                if lo_x < ix0: ix0 = lo_x
                if hi_x > ix1: ix1 = hi_x
                if lo_y < iy0: iy0 = lo_y
                if hi_y > iy1: iy1 = hi_y
        line_top += pitch

    clipbox = (int(rx), int(ry), int(rx + rw), int(ry + rh)) if clip else None

    if bg_color is not None and any_ink:
        bx0 = ix0 - bg_pad; by0 = iy0 - bg_pad
        bx1 = ix1 + bg_pad; by1 = iy1 + bg_pad
        if clip:                              # keep the plate inside the rect too
            if bx0 < rx: bx0 = rx
            if by0 < ry: by0 = ry
            if bx1 > rx + rw: bx1 = rx + rw
            if by1 > ry + rh: by1 = ry + rh
        rbx = int(round(bx0)); rby = int(round(by0))
        rbw = int(round(bx1 - bx0)); rbh = int(round(by1 - by0))
        if rbw > 0 and rbh > 0:
            if bg_opacity < 1.0:
                if fmt is None:
                    raise ValueError("translucent bg (bg_opacity<1) needs fmt")
                blend_rect(buf, width, height, rbx, rby, rbw, rbh,
                           bg_color, bg_opacity, fmt, org)
            else:
                fill_rect(buf, width, height, rbx, rby, rbw, rbh, bg_color, org=org)

    dedup = _DedupState()
    _wu = bool(aa) and thickness <= 1
    _aa_poly = bool(aa) and thickness > 1
    _segs_acc = [] if _aa_poly else None
    _bpp = len(color)
    if _wu and aa_gamma:
        _lin, _delin = _gamma_tables()
    else:
        _lin = _delin = None
    use_wob = wobble is not None and wobble.active()
    letter_idx = 0
    for ox, line_top, placements in laid:
        for ch, gx0 in placements:
            if use_wob:
                segs = _seg_screen_wob(ch, ox + gx0, line_top, size, letter_idx, wobble, shear)
            else:
                segs = _seg_screen(ch, ox + gx0, line_top, size, shear)
            if _aa_poly:
                for poly in _chain_segments(segs):
                    _segs_acc.append((poly, False))
            else:
                for (sx1, sy1, sx2, sy2) in segs:
                    if _wu:
                        org.stress(1)          # same unit as draw_line
                        _wu_line_solid(buf, width, height, sx1, sy1, sx2, sy2,
                                       color, _bpp, _lin, _delin, clipbox, org)
                    else:
                        draw_line(buf, width, height, sx1, sy1, sx2, sy2,
                                  color, thickness, _dedup=dedup, clip=clipbox, org=org)
            letter_idx += 1
    if _aa_poly and _segs_acc:
        polys = _stroke_outline(_segs_acc, thickness, "round", "round", 4.0,
                                DEFAULT_FLATTEN_TOLERANCE, org)
        if polys:
            fill_polygons_aa(buf, width, height, _same_winding(polys), color,
                             "nonzero", clipbox, aa_samples, aa_gamma, org)
    return not truncated      # True if everything fit
