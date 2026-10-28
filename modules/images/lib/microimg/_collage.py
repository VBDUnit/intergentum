# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Collage: pack a set of images (still or animated) into one montage.

The PLACEMENT algorithm is a verbatim port of the skyline bottom-left packer from
the caller's bmp_pack.py (after Jukka Jylänki, RectangleBinPack) plus its canvas-
width search for a target aspect ratio. Only the placement math is reused; decode/
encode/draw is microimg's own.
"""
import math
from collections import namedtuple

from ._core import (
    Homeostasis, Limits, DEFAULT, UnsupportedError,
    Frame, Animation, PlayDirection, build_animation, make_frame,
    format_channels, has_alpha, output_bytes,
)


# ---------------------------------------------------------------------------
# Skyline bottom-left packer  (verbatim port; proven, do not "improve")
# ---------------------------------------------------------------------------
def _fit(skyline, i, width, cont_w):
    """y at which a rectangle of `width` lands if its left edge sits on node i,
    or None if it runs past the canvas width."""
    x = skyline[i][0]
    if x + width > cont_w:
        return None
    left = width
    y = 0
    j = i
    n = len(skyline)
    while left > 0:
        if j >= n:
            return None
        if skyline[j][1] > y:
            y = skyline[j][1]
        left -= skyline[j][2]
        j += 1
    return y


def _add_level(skyline, i, x, y, rw, rh):
    """Insert the new level after placing a rectangle, trim overlapped nodes to the
    right, then merge equal-height neighbours."""
    skyline.insert(i, [x, y + rh, rw])
    k = i + 1
    while k < len(skyline):
        prev = skyline[k - 1]
        cur = skyline[k]
        if cur[0] < prev[0] + prev[2]:
            shrink = prev[0] + prev[2] - cur[0]
            cur[0] += shrink
            cur[2] -= shrink
            if cur[2] <= 0:
                skyline.pop(k)
                continue
            else:
                break
        else:
            break
    k = 0
    while k < len(skyline) - 1:
        if skyline[k][1] == skyline[k + 1][1]:
            skyline[k][2] += skyline[k + 1][2]
            skyline.pop(k + 1)
        else:
            k += 1


def skyline_pack(rects, cont_w):
    """rects: [(w,h), ...] in placement order. Returns (placements, used_w, used_h)
    or None if a rectangle does not fit the canvas width."""
    skyline = [[0, 0, cont_w]]
    placements = [None] * len(rects)
    used_w = used_h = 0
    for idx, (rw, rh) in enumerate(rects):
        best = None
        for i in range(len(skyline)):
            y = _fit(skyline, i, rw, cont_w)
            if y is None:
                continue
            key = (y + rh, skyline[i][2])
            if best is None or key < best[0]:
                best = (key, i, skyline[i][0], y)
        if best is None:
            return None
        _, i, x, y = best
        placements[idx] = (x, y)
        _add_level(skyline, i, x, y, rw, rh)
        if x + rw > used_w:
            used_w = x + rw
        if y + rh > used_h:
            used_h = y + rh
    return placements, used_w, used_h


def choose_layout(sizes, gap, target_aspect, steps=64):
    """sizes: [(w,h), ...] cell sizes (already including any caption band). Returns
    (order, placements, used_w, used_h). Packs densest by trying a spread of canvas
    widths and scoring by closeness to target_aspect plus a little wasted area.

    `order` is a permutation of the input indices (sorted by height desc for tighter
    packing); `placements[local_i]` is the (x,y) of order[local_i], both INCLUDING
    the per-cell gap (the caller trims the trailing edge)."""
    n = len(sizes)
    order = sorted(range(n), key=lambda k: (sizes[k][1], sizes[k][0]), reverse=True)
    prects = [(sizes[k][0] + gap, sizes[k][1] + gap) for k in order]

    total_area = sum(rw * rh for rw, rh in prects)
    w_min = max(rw for rw, rh in prects)
    w_sum = sum(rw for rw, rh in prects)

    if w_sum <= w_min or n == 1:
        candidates = [w_min]
    else:
        ratio = w_sum / w_min
        seen = set()
        candidates = []
        for k in range(steps):
            cw = int(round(w_min * (ratio ** (k / (steps - 1)))))
            if cw not in seen:
                seen.add(cw)
                candidates.append(cw)

    best = None
    for cw in candidates:
        res = skyline_pack(prects, cw)
        if res is None:
            continue
        placements, used_w, used_h = res
        if used_w == 0 or used_h == 0:
            continue
        aspect = used_w / used_h
        waste = 1.0 - total_area / (used_w * used_h)
        score = abs(math.log(aspect / target_aspect)) + 0.25 * waste
        if best is None or score < best[0]:
            best = (score, order, placements, used_w, used_h)

    if best is None:
        raise UnsupportedError("collage: could not pack the given images")
    _, order, placements, used_w, used_h = best
    return order, placements, used_w, used_h


from ._paint import Canvas, _resample_area
from ._text import measure_wrapped
from ._core import _ensure_format

_CAPTION_POSITIONS = {"bottom-left", "bottom-right", "top-left", "top-right",
                      "under", "above"}
_PAD = 4  # padding between caption text and its plate edge / image edge


def _as_frames(img):
    """Normalize an input to (frames_list, animated, direction, loop_count)."""
    if isinstance(img, Animation):
        return (list(img.frames), img.meta.frame_count > 1,
                img.meta.direction, img.meta.loop_count)
    if isinstance(img, Frame):
        return [img], False, PlayDirection.FORWARD, 0
    if hasattr(img, "to_frame"):
        return [img.to_frame()], False, PlayDirection.FORWARD, 0
    raise UnsupportedError("collage: each input must be a Frame, Animation, or Canvas")


def _caption_block(cap, avail_w, size, font, org):
    """Wrapped (w, h) of the caption at avail_w, or None."""
    if not cap:
        return None
    m = measure_wrapped(cap, max(1, avail_w), size, wrap="word", font=font, homeostasis=org)
    return int(math.ceil(m.advance_w)), int(math.ceil(m.advance_h))


# ---------------------------------------------------------------------------
# The plan: where every picture and every caption goes, computed without drawing
# ---------------------------------------------------------------------------
CollageCell = namedtuple("CollageCell", "image caption text")
CollageCell.__doc__ = """One input's place in a collage plan. image: (x, y, w, h) of the picture
(already scaled); caption: (x, y, w, h) of the caption TEXT box, or None; text: the
caption string, or None."""

CollagePlan = namedtuple("CollagePlan", "width height scale cells caption_pos")
CollagePlan.__doc__ = """A collage laid out but not drawn. width x height: the canvas; scale: the
one factor every picture was scaled by (1.0 = original size); cells: a CollageCell
per input, in input order; caption_pos: where captions sit (as asked)."""


def _caption_rect(pos, x, y, iw, ih, block):
    """The text box of a caption for a picture at (x, y, iw, ih) -- the box
    _draw_caption fills, so a plan reader draws the text exactly there."""
    bw, bh = block
    if pos == "under":
        return (x + _PAD, y + ih + _PAD, iw - 2 * _PAD, bh)
    if pos == "above":
        return (x + _PAD, y + _PAD, iw - 2 * _PAD, bh)
    rw = min(bw, iw - 2 * _PAD)
    rh = min(bh, ih - 2 * _PAD)
    rx = x + _PAD if "left" in pos else x + iw - _PAD - rw
    ry = y + _PAD if "top" in pos else y + ih - _PAD - rh
    return (rx, ry, rw, rh)


def _layout_at(sizes, caps, s, gap, aspect, pos, size, font, blocks, org):
    """Lay the pictures out at scale s. Captions are NOT scaled (they stay
    readable): each is wrapped to its picture's scaled width, so its band height
    depends on s. Returns (cells, width, height)."""
    org.stress(1 + len(sizes) * len(sizes))        # one packing search ~ n^2 (coarse)
    cells_wh, scaled = [], []
    for (w, h), cap in zip(sizes, caps):
        iw = max(1, int(w * s + 1e-9))
        ih = max(1, int(h * s + 1e-9))
        block = None
        if cap:
            key = (cap, iw - 2 * _PAD)
            block = blocks.get(key)
            if block is None:
                block = _caption_block(cap, iw - 2 * _PAD, size, font, org)
                blocks[key] = block
        band = (block[1] + 2 * _PAD) if (block and pos in ("under", "above")) else 0
        cells_wh.append((iw, ih + band))
        scaled.append((iw, ih, band, block))
    order, placements, used_w, used_h = choose_layout(cells_wh, gap, aspect)
    cw = max(1, used_w - gap if (gap and used_w > gap) else used_w)
    ch = max(1, used_h - gap if (gap and used_h > gap) else used_h)
    cells = [None] * len(sizes)
    for local_i, k in enumerate(order):
        x, y = placements[local_i]
        iw, ih, band, block = scaled[k]
        iy = y + (band if pos == "above" else 0)
        crect = None
        if caps[k] and block:
            crect = _caption_rect(pos, x, y if pos == "above" else iy, iw, ih, block)
            if crect[2] < 1 or crect[3] < 1:
                crect = None
        cells[k] = CollageCell((x, iy, iw, ih), crect, caps[k] or None)
    return cells, cw, ch


def _plan(sizes, caps, max_pixels, canvas, shrink, target_aspect, cols, rows, gap,
          pos, size, font, org):
    n = len(sizes)
    if canvas is not None:
        W, H = canvas
        aspect = target_aspect if target_aspect is not None else W / float(H)
        def fits(cw, ch):
            return cw <= W and ch <= H
    elif max_pixels is not None:
        aspect = target_aspect
        def fits(cw, ch):
            return cw * ch <= max_pixels
    else:
        aspect = target_aspect
        fits = None
    if aspect is None:
        avg_w = sum(w for w, _h in sizes) / n
        avg_h = sum(h for _w, h in sizes) / n
        aspect = (cols / rows) * (avg_w / avg_h)
    hi = 1.0 if shrink is None else min(1.0, 1.0 / shrink)   # never enlarged
    blocks = {}
    cells, cw, ch = _layout_at(sizes, caps, hi, gap, aspect, pos, size, font, blocks, org)
    if fits is None or fits(cw, ch):
        return CollagePlan(cw, ch, hi, tuple(cells), pos)
    # The pictures at full size do not fit. Their layout scales with them, so the
    # factor that fits it is the first guess; captions (unscaled, rewrapped to
    # the narrower pictures) and gaps make it inexact, so the guess is walked down
    # until a layout fits, and the largest fitting factor is then found by halving.
    if canvas is not None:
        guess = hi * min(W / float(cw), H / float(ch))
    else:
        guess = hi * math.sqrt(max_pixels / float(cw * ch))
    floor_s = 1.0 / max(max(w, h) for w, h in sizes)        # every picture ~1 px
    lo, lo_plan = None, None
    s = min(guess, hi)
    while s >= floor_s * 0.5:
        cells, cw, ch = _layout_at(sizes, caps, s, gap, aspect, pos, size, font, blocks, org)
        if fits(cw, ch):
            lo, lo_plan = s, (cells, cw, ch)
            break
        s *= 0.8
    if lo is None:
        raise UnsupportedError("collage: the pictures do not fit %s even at one pixel each "
                               "(the captions and gaps alone are larger)"
                               % ("%dx%d" % (W, H) if canvas is not None
                                  else "%d pixels" % max_pixels))
    up = hi
    for _ in range(16):                     # 2^-16 of the factor: well under a pixel
        if up - lo <= lo * 1e-4:
            break
        mid = (lo + up) / 2.0
        cells, cw, ch = _layout_at(sizes, caps, mid, gap, aspect, pos, size, font, blocks, org)
        if fits(cw, ch):
            lo, lo_plan = mid, (cells, cw, ch)
        else:
            up = mid
    # the packer picks its layout per scale, so fitting is not strictly monotonic in
    # the scale: a few steps just above the found factor may still fit
    for k in range(1, 6):
        s = lo * (1.0 + 0.01 * k)
        if s > hi:
            break
        cells, cw, ch = _layout_at(sizes, caps, s, gap, aspect, pos, size, font, blocks, org)
        if fits(cw, ch):
            lo_plan = (cells, cw, ch)
            best = s
        else:
            best = None
        if best is not None:
            lo = best
    cells, cw, ch = lo_plan
    return CollagePlan(cw, ch, lo, tuple(cells), pos)


def _check_bounds(org, max_pixels, canvas, shrink):
    if max_pixels is not None and canvas is not None:
        raise ValueError("collage: give max_pixels or canvas, not both")
    if max_pixels is not None:
        if isinstance(max_pixels, bool) or not isinstance(max_pixels, int):
            raise TypeError("collage: max_pixels must be an int")
        org.bit_gate(max_pixels)
        if max_pixels < 1:
            raise ValueError("collage: max_pixels must be >= 1")
    if canvas is not None:
        W, H = canvas
        org.fear_sides(W, H)
        if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 1 for v in (W, H)):
            raise ValueError("collage: canvas must be two positive ints (width, height)")
    if shrink is not None:
        org.fear_coords(shrink)
        if not (shrink >= 1.0):
            raise ValueError("collage: shrink must be >= 1")


def plan_collage(sizes, captions=None, *, max_pixels=None, canvas=None, shrink=None,
                 target_aspect=None, cols=3, rows=4, gap=0, caption_pos="bottom-left",
                 caption_size=14, caption_font=None, homeostasis=None, limits=DEFAULT):
    """Lay out a collage WITHOUT drawing it: where each picture goes, how big, and
    where its caption text goes.

    sizes: [(w, h), ...] of the pictures; captions: a list of str/None (one per
    picture) or None. One common scale (never above 1) fits the layout into the
    bound: max_pixels (canvas area) or canvas=(W, H) (both sides; the packing then
    aims at W/H). shrink: the scale is also at most 1/shrink (a collage of a single
    picture still shrinks it). No bound: scale 1, the pictures as they are.
    Captions keep caption_size (they are not scaled) and wrap to the scaled
    picture width -- their height is part of the fit. gap, target_aspect, cols,
    rows, caption_pos, caption_font: as in collage(). Returns a CollagePlan;
    collage(..., plan=plan) draws exactly it."""
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    org.stress(1)
    if caption_pos not in _CAPTION_POSITIONS:
        raise UnsupportedError("collage: caption_pos must be one of %s"
                               % sorted(_CAPTION_POSITIONS))
    org.fear_grid(cols, rows)   # caller's numbers feared before any arithmetic
    org.fear_coords(gap)
    org.fear_text_size(caption_size)
    sizes = [tuple(sz) for sz in sizes]
    if not sizes:
        raise UnsupportedError("collage: no images given")
    for w, h in sizes:
        org.fear_sides(w, h)
        if not (isinstance(w, int) and isinstance(h, int) and w >= 1 and h >= 1):
            raise ValueError("plan_collage: every size must be two positive ints")
    caps = [None] * len(sizes) if captions is None else [c or None for c in captions]
    if len(caps) != len(sizes):
        raise ValueError("plan_collage: one caption (or None) per size")
    _check_bounds(org, max_pixels, canvas, shrink)
    return _plan(sizes, caps, max_pixels, canvas, shrink, target_aspect, cols, rows, gap,
                 caption_pos, caption_size, caption_font, org)


def _anim_total(info):
    """One-cycle duration (ms) of an input, or 0 if static / eternal."""
    if not info["animated"]:
        return 0
    total = 0
    for f in info["frames"]:
        d = f.duration_ms
        if d < 0:
            return 0            # eternal frame -> treat the whole input as static
        total += d
    return total


def _sprite_in_fmt(f, fmt, org):
    """A Canvas holding frame f converted to fmt."""
    if f.pixel_format == fmt:
        return Canvas.from_frame(f, homeostasis=org)
    w, h, pf, d = _ensure_format((f.width, f.height, f.pixel_format, f.data), fmt, org)
    return Canvas(w, h, pf, d, homeostasis=org)


def _draw_caption(g, canvas, cell, pos, size, font, plate_op, text_color):
    rx, ry, rw, rh = cell.caption
    if pos in ("under", "above"):
        ha, va = "left", "top"
    else:
        ha = "left" if "left" in pos else "right"
        va = "top" if "top" in pos else "bottom"
    g.text_rect(rx, ry, rw, rh, cell.text, size, canvas.color(*text_color),
                wrap="word", h_align=ha, v_align=va,
                bg_color="auto", bg_opacity=plate_op, bg_pad=_PAD,
                clip=True, ellipsis=False, font=font)


def _render(plan, fmt, bg, current, cap_size, font, plate_op, text_color, org):
    """Composite ONE collage frame. `current[i]` = the Frame input i shows now."""
    canvas = Canvas(plan.width, plan.height, fmt, homeostasis=org)
    g = canvas.graphics(organism=org)   # one organism for the whole collage task
    g.fill(canvas.color(*bg))
    for i, cell in enumerate(plan.cells):
        spr = _sprite_in_fmt(current[i], fmt, org)
        x, y = cell.image[0], cell.image[1]
        if fmt == "bgra8":
            g.alpha_blit(spr.to_frame(), x, y, 1.0)
        else:
            g.blit(spr, x, y)
        if cell.caption is not None:
            _draw_caption(g, canvas, cell, plan.caption_pos, cap_size, font,
                          plate_op, text_color)
    return canvas


def _fit_frames(frames, w, h, org):
    """The frames of one input at its cell's size (area-averaged when shrunk)."""
    if frames[0].width == w and frames[0].height == h:
        return frames
    return [_resize_frame(f, w, h, org) for f in frames]


def _resize_frame(f, w, h, org):
    """One frame shrunk to w x h by area averaging (as resize(..., "area")); the
    result buffer is charged before it exists and released with the collage."""
    nch = format_channels(f.pixel_format)
    org.stress(1 + ((f.width * f.height + w * h) * nch) // 16)
    org.charge(output_bytes(w, h, f.pixel_format))
    out = _resample_area(f, f.pixel_format, w, h, org)
    return make_frame(w, h, f.pixel_format, out, duration_ms=f.duration_ms,
                      pixel_aspect=f.pixel_aspect, dpi_x=f.dpi_x, dpi_y=f.dpi_y,
                      format_details=f.format_details)


def collage(images, *, target_aspect=None, cols=3, rows=4, gap=0, background=None,
            caption=None, caption_pos="bottom-left", caption_size=14,
            caption_font=None, caption_plate_opacity=0.5,
            caption_plate_color=(255, 255, 255), caption_text_color=(0, 0, 0),
            max_pixels=None, canvas=None, shrink=None, plan=None,
            homeostasis=None, limits=DEFAULT):
    """Pack a set of images (still or animated) into one montage.

    images: a sequence of Frame | Animation | Canvas. Rectangles are packed skyline
    bottom-left; the canvas width is chosen for a target aspect (target_aspect, else
    (cols/rows) * average image aspect) with least waste. gap: pixels between images.

    Fitting into a canvas: max_pixels (area) or canvas=(W, H), and/or shrink, scale
    every picture by one common factor (see plan_collage) BEFORE it is drawn --
    each is resized once, straight to its cell ("area" averaging), the big
    montage is never built. plan: a CollagePlan from plan_collage() for these
    images, drawn as it is (its sizes must match the inputs).

    background: (r,g,b[,a]) fill; None -> transparent if any image has alpha, else white.

    caption: callable(image)->str, or a list of str/None (one per image), or None.
    caption_pos: a corner ("bottom-left"/"bottom-right"/"top-left"/"top-right"),
    "under", or "above". Captions word-wrap to the image width (growing height);
    black text on a 50% white plate by default; default sans font. For
    "under"/"above" the caption band is packed into the layout; corners are drawn
    over the image. Captions are never scaled.

    Returns a Frame if all inputs are still; an Animation (time-synchronised) if any
    input is animated (see the module for the timing model). org param: homeostasis."""
    if caption_pos not in _CAPTION_POSITIONS:
        raise UnsupportedError("collage: caption_pos must be one of %s"
                               % sorted(_CAPTION_POSITIONS))
    inputs = list(images)
    if not inputs:
        raise UnsupportedError("collage: no images given")
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    org.fear_grid(cols, rows)   # caller's numbers feared before any arithmetic

    if caption is None:
        caps = [None] * len(inputs)
    elif callable(caption):
        caps = [caption(im) or None for im in inputs]
    else:
        caps = [c or None for c in caption]
        if len(caps) != len(inputs):
            raise ValueError("collage: one caption (or None) per image")

    infos = []
    any_alpha = False
    for im in inputs:
        frames, animated, direction, loop = _as_frames(im)
        if has_alpha(frames[0].pixel_format):
            any_alpha = True
        info = dict(frames=frames, animated=animated, direction=direction, loop=loop)
        info["total"] = _anim_total(info)
        infos.append(info)
    sizes = [(x["frames"][0].width, x["frames"][0].height) for x in infos]

    if plan is None:
        _check_bounds(org, max_pixels, canvas, shrink)
        plan = _plan(sizes, caps, max_pixels, canvas, shrink, target_aspect, cols, rows,
                     gap, caption_pos, caption_size, caption_font, org)
    elif len(plan.cells) != len(inputs):
        raise ValueError("collage: the plan has %d cells for %d images"
                         % (len(plan.cells), len(inputs)))
    caption_pos = plan.caption_pos
    for info, cell in zip(infos, plan.cells):
        iw, ih = cell.image[2], cell.image[3]
        info["frames"] = _fit_frames(info["frames"], iw, ih, org)
    cw, ch = plan.width, plan.height

    fmt = "bgra8" if any_alpha else "bgr8"
    if background is None:
        bg = (0, 0, 0, 0) if fmt == "bgra8" else (255, 255, 255)
    else:
        bg = tuple(background)

    total = max((x["total"] for x in infos), default=0)

    if total <= 0:      # all still -> one frame
        with org.scope():
            org.stress(1 + sum(c.image[2] * c.image[3] for c in plan.cells))  # the copy work
            org.charge(output_bytes(cw, ch, fmt))
            out = _render(plan, fmt, bg, [x["frames"][0] for x in infos], caption_size,
                          caption_font, caption_plate_opacity, caption_text_color, org)
            return out.to_frame()

    return _collage_animation(infos, plan, fmt, bg, total, caption_size, caption_font,
                              caption_plate_opacity, caption_text_color, org)


# ---------------------------------------------------------------------------
# Animation timing: sample each input by TIME (not frame index), sync to the
# longest input's one-cycle duration; shorter ones loop/ping-pong, statics hold.
# ---------------------------------------------------------------------------
def _cycle_sequence(info):
    """One playback cycle as [(frame, dur_ms), ...] honouring direction.
    FORWARD: 0..n-1. BACKWARD: n-1..0. PINGPONG: 0..n-1 then n-2..1 (endpoints
    not doubled)."""
    frames = info["frames"]
    durs = [f.duration_ms for f in frames]
    d = info["direction"]
    fwd = list(zip(frames, durs))
    if d == PlayDirection.BACKWARD:
        return list(reversed(fwd))
    if d == PlayDirection.PINGPONG and len(frames) > 2:
        return fwd + list(zip(frames[-2:0:-1], durs[-2:0:-1]))
    return fwd


def _sample_frame(info, t):
    """The frame input shows at output time t (ms)."""
    frames = info["frames"]
    if not info["animated"] or info["total"] <= 0:
        return frames[0]
    seq = _cycle_sequence(info)
    cycle_len = sum(dd for _, dd in seq)
    if cycle_len <= 0:
        return frames[0]
    loop = info["loop"]
    if loop and loop > 0 and (t // cycle_len) >= loop:
        return seq[-1][0]                       # finite loop exhausted -> hold last
    local = t % cycle_len
    acc = 0
    for f, dd in seq:
        acc += dd
        if local < acc:
            return f
    return seq[-1][0]


def _change_times(info, total):
    """Times in (0, total) where this input switches frame."""
    if not info["animated"] or info["total"] <= 0:
        return []
    seq = _cycle_sequence(info)
    cycle_len = sum(dd for _, dd in seq)
    if cycle_len <= 0:
        return []
    loop = info["loop"]
    times = []
    t = 0
    cycles = 0
    while t < total:
        if loop and loop > 0 and cycles >= loop:
            break                                # exhausted -> holds, no more changes
        for _, dd in seq:
            t += dd
            if t >= total:
                break
            times.append(t)
        cycles += 1
    return times


def _collage_animation(infos, plan, fmt, bg, total, cap_size, font, plate_op,
                       text_color, org):
    bps = {0, total}
    for info in infos:
        bps.update(_change_times(info, total))
    bps = sorted(bps)
    nframes = len(bps) - 1
    with org.scope():
        # anti-bomb: fear the WHOLE render (frames x copy area) and hold cortisol for
        # ALL output frames at once (they all live in the returned animation).
        org.stress(1 + nframes * sum(c.image[2] * c.image[3] for c in plan.cells))
        org.charge(output_bytes(plan.width, plan.height, fmt) * nframes)
        out_frames = []
        for k in range(nframes):
            t0, t1 = bps[k], bps[k + 1]
            current = [_sample_frame(info, t0) for info in infos]
            canvas = _render(plan, fmt, bg, current, cap_size, font, plate_op,
                             text_color, org)
            out_frames.append(canvas.to_frame(duration_ms=t1 - t0))
        return build_animation(out_frames, direction=PlayDirection.FORWARD,
                               loop_count=0)
