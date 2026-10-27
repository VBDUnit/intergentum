# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Collage: pack a set of images (still or animated) into one montage.

The PLACEMENT algorithm is a verbatim port of the skyline bottom-left packer from
the caller's bmp_pack.py (after Jukka Jylänki, RectangleBinPack) plus its canvas-
width search for a target aspect ratio. Only the placement math is reused; decode/
encode/draw is microimg's own.
"""
import math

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


from ._paint import Canvas
from ._text import measure_wrapped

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


def _draw_caption(g, canvas, info, cell_x, cell_y, pos, size, font,
                  plate_color, plate_op, text_color):
    cap = info["cap"]
    bw, bh = info["block"]
    iw, ih = info["iw"], info["ih"]
    if pos == "under":
        rx, ry, rw, rh, ha, va = cell_x + _PAD, cell_y + ih + _PAD, iw - 2 * _PAD, bh, "left", "top"
    elif pos == "above":
        rx, ry, rw, rh, ha, va = cell_x + _PAD, cell_y + _PAD, iw - 2 * _PAD, bh, "left", "top"
    else:  # inside a corner of the image
        rw = min(bw, iw - 2 * _PAD)
        rh = min(bh, ih - 2 * _PAD)
        left = "left" in pos
        top = "top" in pos
        rx = cell_x + _PAD if left else cell_x + iw - _PAD - rw
        ry = cell_y + _PAD if top else cell_y + ih - _PAD - rh
        ha = "left" if left else "right"
        va = "top" if top else "bottom"
    if rw < 1 or rh < 1:
        return
    g.text_rect(rx, ry, rw, rh, cap, size, canvas.color(*text_color),
                wrap="word", h_align=ha, v_align=va,
                bg_color="auto", bg_opacity=plate_op, bg_pad=_PAD,
                clip=True, ellipsis=False, font=font)


def _render(infos, order, placements, cw, ch, fmt, bg, current, pos, cap_size,
            font, plate_color, plate_op, text_color, org):
    """Composite ONE collage frame. `current[i]` = the Frame input i shows now."""
    canvas = Canvas(cw, ch, fmt, homeostasis=org)
    g = canvas.graphics(organism=org)   # one organism for the whole collage task
    g.fill(canvas.color(*bg))
    for local_i, orig_i in enumerate(order):
        info = infos[orig_i]
        cell_x, cell_y = placements[local_i]
        spr = _sprite_in_fmt(current[orig_i], fmt, org)
        img_x = cell_x
        img_y = cell_y + info["img_dy"]
        if fmt == "bgra8":
            g.alpha_blit(spr.to_frame(), img_x, img_y, 1.0)
        else:
            g.blit(spr, img_x, img_y)
        if info["cap"] and info["block"]:
            _draw_caption(g, canvas, info, cell_x, cell_y, pos, cap_size, font,
                          plate_color, plate_op, text_color)
    return canvas


def collage(images, *, target_aspect=None, cols=3, rows=4, gap=0, background=None,
            caption=None, caption_pos="bottom-left", caption_size=14,
            caption_font=None, caption_plate_opacity=0.5,
            caption_plate_color=(255, 255, 255), caption_text_color=(0, 0, 0),
            homeostasis=None, limits=DEFAULT):
    """Pack a set of images (still or animated) into one montage.

    images: a sequence of Frame | Animation | Canvas. Rectangles are packed skyline
    bottom-left; the canvas width is chosen for a target aspect (target_aspect, else
    (cols/rows) * average image aspect) with least waste. gap: pixels between images.

    background: (r,g,b[,a]) fill; None -> transparent if any image has alpha, else white.

    caption: callable(image)->str (or None). caption_pos: a corner
    ("bottom-left"/"bottom-right"/"top-left"/"top-right"), "under", or "above".
    Captions word-wrap to the image width (growing height); black text on a 50%
    white plate by default; default sans font. For "under"/"above" the caption band
    is packed into the layout; corners are drawn over the image.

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

    infos = []
    any_alpha = False
    for im in inputs:
        frames, animated, direction, loop = _as_frames(im)
        f0 = frames[0]
        iw, ih = f0.width, f0.height
        if has_alpha(f0.pixel_format):
            any_alpha = True
        cap = caption(im) if caption else None
        block = _caption_block(cap, iw - 2 * _PAD, caption_size, caption_font, org) if cap else None
        band_h = (block[1] + 2 * _PAD) if (block and caption_pos in ("under", "above")) else 0
        info = dict(iw=iw, ih=ih, cell=(iw, ih + band_h),
                    img_dy=(band_h if caption_pos == "above" else 0),
                    cap=cap, block=block, frames=frames, animated=animated,
                    direction=direction, loop=loop)
        info["total"] = _anim_total(info)
        infos.append(info)

    if target_aspect is None:
        avg_w = sum(x["iw"] for x in infos) / len(infos)
        avg_h = sum(x["ih"] for x in infos) / len(infos)
        target_aspect = (cols / rows) * (avg_w / avg_h)

    order, placements, used_w, used_h = choose_layout(
        [x["cell"] for x in infos], gap, target_aspect)
    cw = max(1, used_w - gap if (gap and used_w > gap) else used_w)
    ch = max(1, used_h - gap if (gap and used_h > gap) else used_h)

    fmt = "bgra8" if any_alpha else "bgr8"
    if background is None:
        bg = (0, 0, 0, 0) if fmt == "bgra8" else (255, 255, 255)
    else:
        bg = tuple(background)

    n = len(infos)
    org.stress(1 + n * n)                          # packing search ~ n^2 (coarse)
    total = max((x["total"] for x in infos), default=0)

    if total <= 0:      # all still -> one frame
        with org.scope():
            org.stress(1 + sum(x["iw"] * x["ih"] for x in infos))   # the copy work
            org.charge(output_bytes(cw, ch, fmt))
            canvas = _render(infos, order, placements, cw, ch, fmt, bg,
                             [x["frames"][0] for x in infos], caption_pos,
                             caption_size, caption_font, caption_plate_color,
                             caption_plate_opacity, caption_text_color, org)
            return canvas.to_frame()

    return _collage_animation(infos, order, placements, cw, ch, fmt, bg, total,
                              caption_pos, caption_size, caption_font,
                              caption_plate_color, caption_plate_opacity,
                              caption_text_color, org)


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


def _collage_animation(infos, order, placements, cw, ch, fmt, bg, total, pos,
                       cap_size, font, plate_color, plate_op, text_color, org):
    bps = {0, total}
    for info in infos:
        bps.update(_change_times(info, total))
    bps = sorted(bps)
    nframes = len(bps) - 1
    with org.scope():
        # anti-bomb: fear the WHOLE render (frames x copy area) and hold cortisol for
        # ALL output frames at once (they all live in the returned animation).
        org.stress(1 + nframes * sum(x["iw"] * x["ih"] for x in infos))
        org.charge(output_bytes(cw, ch, fmt) * nframes)
        out_frames = []
        for k in range(nframes):
            t0, t1 = bps[k], bps[k + 1]
            current = [_sample_frame(info, t0) for info in infos]
            canvas = _render(infos, order, placements, cw, ch, fmt, bg, current,
                             pos, cap_size, font, plate_color, plate_op, text_color, org)
            out_frames.append(canvas.to_frame(duration_ms=t1 - t0))
        return build_animation(out_frames, direction=PlayDirection.FORWARD,
                               loop_count=0)
