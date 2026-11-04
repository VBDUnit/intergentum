# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""GIF decode (GIF87a / GIF89a), with animation.

A GIF is decoded the same way the model treats every animated format: each
output Frame is a FINISHED, standalone picture the size of the logical screen
(canvas). All the GIF-specific machinery -- LZW, interlacing, sub-rectangle
offsets, transparency and frame disposal (methods 0..3) -- is resolved INSIDE
the decoder by compositing onto a persistent canvas and snapshotting it after
each frame. The consumer never sees deltas or disposal; it just gets a list of
ready-to-show bgra8 canvases plus per-frame timing.

Security: this is a hostile-input boundary. The declared canvas and every declared
frame are feared, and the output RAM (frames * canvas * 4) is cortisol, BEFORE
allocation; every frame pays stress, so a flood of frames burns out. LZW follows
its spec (<=4096 dict entries, output stops at the exact pixel count) and pays
serotonin as it runs; every truncation/structure error raises inside the ImageError
family. Channel order is BGRA, 8-bit; transparent areas have alpha 0.
"""

import struct

from . import _core
from ._core import (
    armed, need_organism,
    MalformedError, UnsupportedError, LimitExceededError, DecodeError,
    make_frame, build_animation, FrameMeta, AnimMeta,
    PlayDirection, le_load,
)

_GIF87a = b"GIF87a"
_GIF89a = b"GIF89a"

# block introducers
_EXT = 0x21
_IMG = 0x2C
_TRAILER = 0x3B
# extension labels
_EXT_GCE = 0xF9
_EXT_COMMENT = 0xFE
_EXT_APP = 0xFF


def sniff_gif(data):
    """True if the buffer starts with a GIF signature. Never raises/parses."""
    return len(data) >= 6 and data[:6] in (_GIF87a, _GIF89a)


# --------------------------------------------------------------------------
# A tiny bounds-checked cursor over the input
# --------------------------------------------------------------------------

class _Reader:
    __slots__ = ("d", "n", "p")

    def __init__(self, data):
        self.d = data
        self.n = len(data)
        self.p = 0

    def u8(self):
        p = self.p
        if p >= self.n:
            raise MalformedError("gif: unexpected end of data")
        self.p = p + 1
        return self.d[p]

    def u16(self):
        p = self.p
        if p + 2 > self.n:
            raise MalformedError("gif: unexpected end of data")
        self.p = p + 2
        return self.d[p] | (self.d[p + 1] << 8)

    def take(self, k):
        p = self.p
        if k < 0 or p + k > self.n:
            raise MalformedError("gif: unexpected end of data")
        self.p = p + k
        return self.d[p:p + k]

    def skip(self, k):
        if k < 0 or self.p + k > self.n:
            raise MalformedError("gif: unexpected end of data")
        self.p += k


def _read_color_table(rd, count):
    """Read `count` RGB triples -> flat list [r,g,b, r,g,b, ...] (length 3*count)."""
    raw = rd.take(count * 3)
    return raw  # bytes; indexed as raw[i*3 + c]


# Points for the block structure of one task. Sub-blocks carry at most 255 bytes,
# so an honest 250 MB GIF has ~1M of them -> x10. Extension blocks: one or two
# per frame (control, comment, application); heavy honest ~10k frames x 3 -> x10
# rounded up.
_GIF_SUBBLOCK_POINT = 10_000_000
_GIF_EXT_POINT = 500_000


def _skip_subblocks(rd, h):
    """Skip a chain of [len][data...] sub-blocks terminated by a zero length. The
    walk pays per batch of sub-blocks and their count over the task is feared, so
    a chain of a million one-byte sub-blocks costs what it is: strange."""
    k = 0
    while True:
        ln = rd.u8()
        if ln == 0:
            break
        rd.skip(ln)
        k += 1
        if not (k & 1023):
            h.stress(1)
            h.fear_total("gif_subblocks", 1024, _GIF_SUBBLOCK_POINT)
    h.fear_total("gif_subblocks", k & 1023, _GIF_SUBBLOCK_POINT)


def _collect_subblocks(rd):
    """Read a sub-block chain into one bytes object. Charges nothing itself: its
    whole weight is feared IN ADVANCE by the caller from the frame's data span,
    which the structure walk already knows (a coarse prediction, not a
    per-byte ledger)."""
    parts = []
    while True:
        ln = rd.u8()
        if ln == 0:
            break
        parts.append(rd.take(ln))
    return b"".join(parts)


# --------------------------------------------------------------------------
# Structure walk (no LZW): metadata + byte offsets of each frame's pixel data.
# Shared by probe (metadata only) and decode (which also reads the LZW ranges).
# --------------------------------------------------------------------------

class _FrameRec:
    __slots__ = ("left", "top", "w", "h", "interlace", "lct", "lct_count",
                 "lzw_min", "data_start", "data_end", "delay_ms", "disposal",
                 "transparent_index")

    def __init__(self):
        self.left = self.top = self.w = self.h = 0
        self.interlace = False
        self.lct = None
        self.lct_count = 0
        self.lzw_min = 0
        self.data_start = self.data_end = 0
        self.delay_ms = -1
        self.disposal = 0
        self.transparent_index = -1


class _GifInfo:
    __slots__ = ("version", "canvas_w", "canvas_h", "gct", "gct_count",
                 "bg_index", "par_byte", "loop_count", "frames", "comment_count")

    def __init__(self):
        self.version = ""
        self.canvas_w = self.canvas_h = 0
        self.gct = None
        self.gct_count = 0
        self.bg_index = 0
        self.par_byte = 0
        self.loop_count = 0          # 0 == loop forever (NETSCAPE default if absent: play once -> we store 1)
        self.frames = []
        self.comment_count = 0


# Point for declared_fear: pixels in ONE declared GIF canvas or frame.
# Typical GIF: well under 1 Mpx. Heavy-honest: a large animated frame ~4096^2
# ~ 17 Mpx; x10 -> 1.6e8. From P the fear bites (strangeness), 2P is dead.
_GIF_DECLARED_POINT = 160_000_000


def _parse_structure(data, limits, h):
    """Walk the whole GIF, collecting canvas + per-frame descriptors and the
    byte ranges of each frame's LZW data. No pixels are produced. The declared
    canvas and frames are feared here, before any allocation."""
    rd = _Reader(data)
    sig = rd.take(6)
    if sig not in (_GIF87a, _GIF89a):
        raise MalformedError("gif: bad signature")

    info = _GifInfo()
    info.version = sig.decode("ascii")

    info.canvas_w = rd.u16()
    info.canvas_h = rd.u16()
    packed = rd.u8()
    info.bg_index = rd.u8()
    info.par_byte = rd.u8()

    gct_flag = (packed & 0x80) != 0
    gct_size = packed & 0x07
    if gct_flag:
        info.gct_count = 1 << (gct_size + 1)
        info.gct = _read_color_table(rd, info.gct_count)

    # fear the DECLARED canvas the moment we hear it (fear while parsing),
    # before it is allocated; require_geometry then charges its buffer as cortisol.
    h.declared_fear(info.canvas_w, info.canvas_h, _GIF_DECLARED_POINT)
    h.require_geometry(info.canvas_w, info.canvas_h, "bgra8")

    # pending graphic-control state (applies to the next image descriptor)
    pend_delay_ms = -1
    pend_disposal = 0
    pend_transparent = -1
    have_loop = False

    while True:
        h.stress(1)
        intro = rd.u8()

        if intro == _TRAILER:
            break

        if intro == _EXT:
            h.fear_total("gif_extensions", 1, _GIF_EXT_POINT)
            label = rd.u8()
            if label == _EXT_GCE:
                size = rd.u8()
                if size != 4:
                    raise MalformedError("gif: bad GCE block size")
                gpacked = rd.u8()
                delay = rd.u16()              # in 1/100 s
                tindex = rd.u8()
                term = rd.u8()
                if term != 0:
                    raise MalformedError("gif: GCE not terminated")
                pend_disposal = (gpacked >> 2) & 0x07
                transparent_flag = gpacked & 0x01
                pend_transparent = tindex if transparent_flag else -1
                pend_delay_ms = delay * 10
            elif label == _EXT_APP:
                size = rd.u8()
                appdata = rd.take(size) if size else b""
                # NETSCAPE2.0 / ANIMEXTS1.0 loop extension
                if appdata[:11] in (b"NETSCAPE2.0", b"ANIMEXTS1.0"):
                    # sub-blocks: 0x03 0x01 loopcount(u16) ... 0x00
                    while True:
                        h.stress(1)
                        ln = rd.u8()
                        if ln == 0:
                            break
                        sub = rd.take(ln)
                        if len(sub) >= 3 and sub[0] == 0x01:
                            info.loop_count = sub[1] | (sub[2] << 8)
                            have_loop = True
                else:
                    _skip_subblocks(rd, h)
            elif label == _EXT_COMMENT:
                info.comment_count += 1
                _skip_subblocks(rd, h)
            else:
                # plain-text or unknown extension: skip its sub-blocks
                _skip_subblocks(rd, h)
            continue

        if intro == _IMG:
            fr = _FrameRec()
            fr.left = rd.u16()
            fr.top = rd.u16()
            fr.w = rd.u16()
            fr.h = rd.u16()
            # fear the DECLARED frame the moment we hear it, before its LZW
            # index buffer (fr.w*fr.h bytes) is ever allocated. A frame-size bomb
            # (tiny canvas, huge declared frame) dies on this advance.
            h.declared_fear(fr.w, fr.h, _GIF_DECLARED_POINT)
            ipacked = rd.u8()
            lct_flag = (ipacked & 0x80) != 0
            fr.interlace = (ipacked & 0x40) != 0
            lct_size = ipacked & 0x07
            if lct_flag:
                fr.lct_count = 1 << (lct_size + 1)
                fr.lct = _read_color_table(rd, fr.lct_count)
            # LZW minimum code size + data sub-blocks
            fr.lzw_min = rd.u8()
            if fr.lzw_min < 2 or fr.lzw_min > 11:
                raise MalformedError("gif: bad LZW min code size")
            fr.data_start = rd.p
            _skip_subblocks(rd, h)
            fr.data_end = rd.p
            # carry pending GCE state
            fr.delay_ms = pend_delay_ms
            fr.disposal = pend_disposal
            fr.transparent_index = pend_transparent
            pend_delay_ms = -1
            pend_disposal = 0
            pend_transparent = -1

            # a frame must have SOME color table (local or global)
            if fr.lct is None and info.gct is None:
                raise MalformedError("gif: frame has no color table")

            h.fear_total("anim_frames", 1, _core.ANIM_FRAME_POINT)
            h.charge(_core.FRAME_OBJECT_BYTES)       # the record lives until hand-off
            info.frames.append(fr)
            continue

        raise MalformedError(f"gif: unknown block introducer 0x{intro:02X}")

    if not info.frames:
        raise MalformedError("gif: no image frames")

    # NETSCAPE absent => the animation plays exactly once; encode that as loop=1.
    if not have_loop:
        info.loop_count = 1

    return info


# --------------------------------------------------------------------------
# LZW decode (GIF variant): variable-width, LSB-first, dict reset on clear.
# --------------------------------------------------------------------------

def _lzw_decode(min_code_size, comp, expected, h):
    """Decode GIF-LZW `comp` into exactly `expected` index bytes (0..255).
    Bounded: dict <= 4096 entries; output is capped at `expected`. The output
    buffer is charged to cortisol BEFORE allocation, so a frame declaring a huge
    expected size (the GIF frame-size bomb) trips the memory budget here."""
    clear = 1 << min_code_size
    end = clear + 1
    out = h.alloc_bytes(expected)
    out_n = 0

    # prefix/suffix dictionary with an emit stack (no recursion, no huge strings)
    MAXC = 4096
    prefix = [0] * MAXC
    suffix = [0] * MAXC
    first = [0] * MAXC          # first byte of each code's expansion
    length = [0] * MAXC
    for i in range(clear):
        suffix[i] = i
        first[i] = i
        length[i] = 1
    stack = bytearray(MAXC)

    code_size = min_code_size + 1
    next_code = end + 1
    code_mask = (1 << code_size) - 1

    bitbuf = 0
    bitcnt = 0
    pos = 0
    nbytes = len(comp)
    prev = -1
    _tick = 0  # batched stress for this data-driven loop (B)

    while True:
        # refill enough bits for one code
        while bitcnt < code_size:
            if pos >= nbytes:
                # data exhausted; tolerate if we already produced everything
                if out_n >= expected:
                    if _tick:
                        h.stress(_tick)
                    return out
                raise MalformedError("gif: truncated LZW stream")
            bitbuf |= comp[pos] << bitcnt
            bitcnt += 8
            pos += 1
        code = bitbuf & code_mask
        bitbuf >>= code_size
        bitcnt -= code_size

        _tick += 1
        if _tick >= 64:
            h.stress(_tick); _tick = 0

        if code == clear:
            code_size = min_code_size + 1
            code_mask = (1 << code_size) - 1
            next_code = end + 1
            prev = -1
            continue
        if code == end:
            # pad any shortfall with zero (lenient on early EOI)
            if _tick:
                h.stress(_tick)
            return out

        if prev == -1:
            # first symbol after a clear must be a literal
            if code >= clear:
                raise MalformedError("gif: bad first LZW code")
            if out_n < expected:
                out[out_n] = code
                out_n += 1
            prev = code
            continue

        # resolve `code` into the stack (reversed expansion)
        sp = 0
        if code < next_code:
            cur = code
        elif code == next_code:
            # special KwKwK case: emit prev's expansion + prev's first byte
            cur = prev
        else:
            raise MalformedError("gif: LZW code out of range")

        # walk down the chain
        c = cur
        # guard chain length (can't exceed dict size)
        guard = 0
        while c >= clear:
            stack[sp] = suffix[c]
            sp += 1
            c = prefix[c]
            guard += 1
            if guard > MAXC:
                raise MalformedError("gif: corrupt LZW dictionary")
        stack[sp] = first[c]
        sp += 1
        fbyte = stack[sp - 1]

        if code == next_code:
            # KwKwK: appended byte is prev's first byte
            extra = fbyte

        # emit reversed
        while sp > 0:
            sp -= 1
            if out_n < expected:
                out[out_n] = stack[sp]
                out_n += 1
            else:
                break

        if code == next_code:
            # append the extra trailing byte of the new entry
            if out_n < expected:
                out[out_n] = extra
                out_n += 1

        # add new dictionary entry: prev + firstbyte(code)
        if next_code < MAXC:
            prefix[next_code] = prev
            suffix[next_code] = fbyte
            first[next_code] = first[prev]
            length[next_code] = length[prev] + 1
            next_code += 1
            if next_code <= MAXC and (next_code & code_mask) == 0 and code_size < 12:
                code_size += 1
                code_mask = (1 << code_size) - 1

        prev = code

        if out_n >= expected:
            if _tick:
                h.stress(_tick)
            return out

    if _tick:
        h.stress(_tick)
    return out


# de-interlace pass starts/steps
_INTERLACE = ((0, 8), (4, 8), (2, 4), (1, 2))


def _row_order(h, interlace):
    """Return the list of destination rows in decode order."""
    if not interlace:
        return range(h)
    order = []
    for start, step in _INTERLACE:
        r = start
        while r < h:
            order.append(r)
            r += step
    return order


def _gif_blit(canvas, cw, ch, fr, indices, palette, pcount, transparent):
    """Composite one decoded frame's indices onto the canvas (bgra8) at its
    offset, honouring transparency and clipping to the canvas."""
    fw, fh = fr.w, fr.h
    left, top = fr.left, fr.top
    rows = _row_order(fh, fr.interlace)
    src = 0
    for ry in rows:
        dy = top + ry
        if dy < 0 or dy >= ch:
            src += fw
            continue
        base = src
        src += fw
        drow = (dy * cw + left) * 4
        for x in range(fw):
            dx = left + x
            if dx < 0 or dx >= cw:
                continue
            idx = indices[base + x]
            if idx == transparent:
                continue
            if idx >= pcount:
                idx = 0
            po = idx * 3
            o = drow + x * 4
            canvas[o] = palette[po + 2]      # B
            canvas[o + 1] = palette[po + 1]  # G
            canvas[o + 2] = palette[po]      # R
            canvas[o + 3] = 255              # A (opaque)


def _gif_fill_rect(canvas, cw, ch, left, top, w, h, bgra):
    """Fill a frame's rect with a constant BGRA pixel (disposal=2 background)."""
    x0 = max(0, left); y0 = max(0, top)
    x1 = min(cw, left + w); y1 = min(ch, top + h)
    if x1 <= x0 or y1 <= y0:
        return
    row = bytes(bgra) * (x1 - x0)
    for y in range(y0, y1):
        o = (y * cw + x0) * 4
        canvas[o:o + (x1 - x0) * 4] = row


def _gif_restore_rect(canvas, saved, cw, ch, left, top, w, h):
    """Restore-to-previous: copy a frame's rect from `saved` back into canvas."""
    x0 = max(0, left); y0 = max(0, top)
    x1 = min(cw, left + w); y1 = min(ch, top + h)
    if x1 <= x0 or y1 <= y0:
        return
    span = (x1 - x0) * 4
    for y in range(y0, y1):
        o = (y * cw + x0) * 4
        canvas[o:o + span] = saved[o:o + span]


# --------------------------------------------------------------------------
# format_details builders (container + per-frame)
# --------------------------------------------------------------------------

def _container_details(info):
    return {
        "subtype": info.version.lower(),         # "gif87a" / "gif89a"
        "canvas_width": info.canvas_w,
        "canvas_height": info.canvas_h,
        "global_palette_size": info.gct_count,
        "background_index": info.bg_index,
        "loop_count": info.loop_count,
        "comment_count": info.comment_count,
        "trailing_bytes": 0,
        "declared_pixels": info.canvas_w * info.canvas_h,
        "native_output_bytes": _core.output_bytes(info.canvas_w, info.canvas_h, "bgra8"),
    }


def _frame_details(info, fr):
    return {
        "subtype": info.version.lower(),
        "color_kind": "palette",
        "has_alpha": True,
        "bit_depth": 8,
        "channels": 4,
        "frame_left": fr.left,
        "frame_top": fr.top,
        "frame_width": fr.w,
        "frame_height": fr.h,
        "interlaced": fr.interlace,
        "local_palette": fr.lct is not None,
        "local_palette_size": fr.lct_count,
        "disposal": fr.disposal,
        "transparent_index": fr.transparent_index,
    }


# --------------------------------------------------------------------------
# Public-ish entry points (return model objects; __init__ dispatches to these)
# --------------------------------------------------------------------------

def probe_gif(data, limits, h=None):
    """Header/structure-only metadata as an AnimMeta. No LZW, no pixels: the
    whole frame layout (sizes, offsets, timing, disposal) is visible up front."""
    h = _core.armed(h, limits)          # the task's organism, born only if none
    h.stress(1)                          # being asked costs
    info = _parse_structure(data, limits, h)
    cw, ch = info.canvas_w, info.canvas_h
    cont = _container_details(info)
    metas = []
    total = 0
    for fr in info.frames:
        fm = FrameMeta(cw, ch, "bgra8", duration_ms=fr.delay_ms,
                       format_details=_frame_details(info, fr))
        metas.append(fm)
        if total != -1:
            if fr.delay_ms < 0:
                total = -1
            else:
                total += fr.delay_ms
    return AnimMeta(len(metas), PlayDirection.FORWARD, info.loop_count, total,
                    tuple(metas), "gif", cont)


def decode_gif(data, limits, want_format=None, h=None):
    """Fully decode + composite a GIF into an Animation of finished bgra8
    canvases (one per frame). want_format, if given, converts every frame."""
    if h is None:
        h = _core.Homeostasis(limits)
    info = _parse_structure(data, limits, h)
    # every output frame is a full-canvas snapshot that lives until the
    # animation is handed off. Their memory is DECLARED by the header (frames x
    # canvas) -- charged to cortisol in advance, before the first frame; the decode
    # scope releases it on hand-off (net-zero). Too many -> CortisolOverflow.
    h.charge((_core.output_bytes(info.canvas_w, info.canvas_h, "bgra8")
              + _core.FRAME_OBJECT_BYTES) * len(info.frames))
    cw, ch = info.canvas_w, info.canvas_h

    canvas = h.alloc_bytes(cw * ch * 4)        # transparent; persists across frames
    frames = []
    cont = _container_details(info)

    for fidx, fr in enumerate(info.frames):
        palette = fr.lct if fr.lct is not None else info.gct
        pcount = fr.lct_count if fr.lct is not None else info.gct_count

        # decode LZW -> indices for this frame's own rectangle. The index buffer
        # is charged inside the scope and released at scope exit, so the live peak
        # is bounded by ONE frame's indices, not the sum over all frames.
        with h.scope():
            if fr.w == 0 or fr.h == 0:
                indices = b""
            else:
                comp = _Reader(data)
                comp.p = fr.data_start
                # fear the sub-block walk in advance from the known span:
                # serotonin for the loop, cortisol x2 for the pieces + the joined
                # copy (rounded toward danger); released by this frame's scope.
                span = fr.data_end - fr.data_start
                h.stress(1 + span // 256)
                h.charge(2 * span)
                raw = _collect_subblocks(comp)
                expected = fr.w * fr.h
                indices = _lzw_decode(fr.lzw_min, raw, expected, h)

            # disposal==3 (restore to previous): snapshot the canvas state ENTERING
            # this frame, so its rect can be reverted afterwards (no-op on frame 0:
            # there is no previous state, so the frame simply persists).
            saved = bytes(canvas) if (fr.disposal == 3 and fidx > 0) else None

            if indices:
                _gif_blit(canvas, cw, ch, fr, indices, palette, pcount, fr.transparent_index)

        # snapshot the finished, full-canvas picture
        snap = bytes(canvas)
        if want_format is not None and want_format != "bgra8":
            _w, _h, _f, snap = _core._convert_raw((cw, ch, "bgra8", snap), want_format, h)
            out_fmt = want_format
        else:
            out_fmt = "bgra8"
        frames.append(make_frame(cw, ch, out_fmt, snap, duration_ms=fr.delay_ms,
                                 format_details=_frame_details(info, fr)))

        # prepare canvas for the NEXT frame per this frame's disposal
        if fr.disposal == 2:
            # restore to background: the logical-screen background colour (from
            # the GLOBAL table), rendered opaque -- unless that index is this
            # frame's transparent index, in which case the area becomes clear.
            if (info.gct is not None and fr.transparent_index != info.bg_index
                    and info.bg_index < info.gct_count):
                po = info.bg_index * 3
                bgra = (info.gct[po + 2], info.gct[po + 1], info.gct[po], 255)
            else:
                bgra = (0, 0, 0, 0)
            _gif_fill_rect(canvas, cw, ch, fr.left, fr.top, fr.w, fr.h, bgra)
        elif fr.disposal == 3 and saved is not None:
            _gif_restore_rect(canvas, saved, cw, ch, fr.left, fr.top, fr.w, fr.h)
        # 0/1 (none / do-not-dispose): leave the canvas as drawn

    return build_animation(frames, direction=PlayDirection.FORWARD,
                           loop_count=info.loop_count, source_format="gif",
                           format_details=cont)


class GifDecoder(_core.Decoder):
    """Multi-frame: overrides decode() to return the Animation directly."""
    fmt = "gif"

    @classmethod
    def sniff(cls, data):
        return sniff_gif(data)

    def probe(self, data, limits, org=None):
        org = armed(org, limits)   # the task's organism, born only if none
        org.stress(1)              # being asked costs
        return probe_gif(data, limits, org)

    def probe_dict(self, data, limits, org=None):
        org = armed(org, limits)   # the task's organism, born only if none
        org.stress(1)              # being asked costs
        return self._flatten_anim_meta(probe_gif(data, limits, org), "gif")

    def decode(self, data, limits, want_format, org, scale=1, gamma="off"):
        if scale != 1 or gamma != "off":
            raise _core.UnsupportedError("scale/gamma are only supported for JPEG")
        return decode_gif(data, limits, want_format, h=org)


# ==========================================================================
# GIF ENCODER
# ==========================================================================
# Symmetric to the APNG encoder: full-size frames, one call per image, the task's
# organism threaded through. GIF holds at most 256 colours per frame, so the only
# genuinely new machinery is the palette: EXACT when the image has <= 256 colours
# (the usual case for charts, diagrams, UI), otherwise a deterministic median cut,
# optionally with Floyd-Steinberg dithering. Transparency is 1-bit in GIF: alpha
# below a threshold becomes the transparent index, or ``matte`` flattens
# translucency onto a background colour instead.
#
# Format limits (u16 fields) -- integrity, not caps: a side > 65535 or a delay
# > 655.35 s cannot be written at all.
_GIF_MAX_SIDE = 65535
_GIF_MAX_DELAY_CS = 65535
_ALPHA_CUT = 128                       # alpha < 128 -> transparent (default)
_KEY_BYTES = 64                        # cortisol per unique colour (set/dict entry)


def _lzw_encode(indices, min_code_size, h):
    """GIF LZW: variable code width from min_code_size+1 up to 12 bits, CLEAR at
    start and whenever the 4096-entry table fills, END at the finish; codes packed
    LSB-first. The loop is predictable -- charged up front by the caller."""
    clear = 1 << min_code_size
    end = clear + 1
    out = bytearray()
    acc = 0
    nbits = 0
    size = min_code_size + 1

    def emit(code):
        nonlocal acc, nbits
        acc |= code << nbits
        nbits += size
        while nbits >= 8:
            out.append(acc & 0xFF)
            acc >>= 8
            nbits -= 8

    table = {}
    nxt = end + 1
    emit(clear)
    if not indices:
        emit(end)
        if nbits:
            out.append(acc & 0xFF)
        return bytes(out)
    prefix = indices[0]
    for k in indices[1:]:
        key = (prefix << 8) | k
        code = table.get(key)
        if code is not None:
            prefix = code
            continue
        emit(prefix)
        if nxt < 4096:
            table[key] = nxt
            nxt += 1
            if nxt == (1 << size) + 1 and size < 12:
                size += 1
        else:                               # table full: reset (a CLEAR at 12 bits)
            emit(clear)
            table = {}
            nxt = end + 1
            size = min_code_size + 1
        prefix = k
    emit(prefix)
    emit(end)
    if nbits:
        out.append(acc & 0xFF)
    return bytes(out)


def _subblocks(payload):
    """Split into <= 255-byte data sub-blocks + the 0 terminator."""
    parts = []
    for i in range(0, len(payload), 255):
        chunk = payload[i:i + 255]
        parts.append(bytes((len(chunk),)))
        parts.append(chunk)
    parts.append(b"\x00")
    return b"".join(parts)


def _frame_keys(w, h, bgra, matte, h_org):
    """One 32-bit key per pixel (little-endian BGRA as an int): opaque pixels keep
    alpha 0xFF, transparent pixels become the single key 0. Done at C speed: the
    alpha plane is thresholded by translate(), spread to a 4-byte mask and ANDed
    in as one big integer. With ``matte`` every pixel is flattened onto that colour
    first (then nothing is transparent)."""
    from array import array
    n = w * h
    h_org.charge(3 * 4 * n)                 # flattened copy + mask + masked copy
    if matte is not None:
        mr, mg, mb = (int(c) & 0xFF for c in matte[:3])
        flat = bytearray(4 * n)
        a = bgra[3::4]
        for ch, mc in ((0, mb), (1, mg), (2, mr)):
            src = bgra[ch::4]
            flat[ch::4] = bytes((s * al + mc * (255 - al) + 127) // 255
                                for s, al in zip(src, a))
        flat[3::4] = b"\xff" * n
        data = bytes(flat)
    else:
        table = bytes(0 if i < _ALPHA_CUT else 255 for i in range(256))
        am = bytes(bgra[3::4]).translate(table)
        mask = bytearray(4 * n)
        for ch in range(4):
            mask[ch::4] = am
        masked = bytearray((int.from_bytes(bytes(bgra), "little")
                            & int.from_bytes(bytes(mask), "little")).to_bytes(4 * n, "little"))
        masked[3::4] = am                   # alpha is now 0 or 0xFF, never partial
        data = bytes(masked)
    code = "I" if array("I").itemsize == 4 else "L"   # a platform where 'I' is not 32-bit
    return le_load(code, data)          # a key reads B | G<<8 | R<<16 | A<<24 everywhere


def _median_cut(counts, slots, h_org):
    """Deterministic median cut over {rgb_key: count} -> (palette, key->index).
    Always splits the box with the widest channel range at its WEIGHTED median;
    ties broken by key order, so the same image always yields the same palette."""
    items = sorted(counts.items())
    h_org.stress(1 + len(items) // 16)
    boxes = [items]
    while len(boxes) < slots:
        best = None
        for bi, box in enumerate(boxes):
            if len(box) < 2:
                continue
            rng = []
            for sh in (16, 8, 0):
                vals = [(k >> sh) & 0xFF for k, _ in box]
                rng.append((max(vals) - min(vals), sh))
            r, sh = max(rng)
            if best is None or r > best[0]:
                best = (r, sh, bi)
        if best is None or best[0] == 0:
            break
        _r, sh, bi = best
        box = sorted(boxes[bi], key=lambda kc: ((kc[0] >> sh) & 0xFF, kc[0]))
        h_org.stress(1 + len(box) // 64)
        total = sum(c for _, c in box)
        acc = 0
        cut = 1
        for i, (_, c) in enumerate(box):
            acc += c
            if acc * 2 >= total:
                cut = i + 1
                break
        if cut >= len(box):
            cut = len(box) - 1
        boxes[bi:bi + 1] = [box[:cut], box[cut:]]
    palette = []
    lut = {}
    for box in boxes:
        tot = sum(c for _, c in box)
        r = sum(((k >> 16) & 0xFF) * c for k, c in box)
        g = sum(((k >> 8) & 0xFF) * c for k, c in box)
        b = sum((k & 0xFF) * c for k, c in box)
        idx = len(palette)
        palette.append(((r + tot // 2) // tot, (g + tot // 2) // tot, (b + tot // 2) // tot))
        for k, _ in box:
            lut[k] = idx
    return palette, lut


def _build_palette(key_arrays, h_org, force_t=False):
    """Palette for a set of frames (all of an animation, or one frame). Returns
    (palette [(r,g,b)...], lut {key: index}, transparent_index or None). Key 0 is
    the transparent pixel; opaque keys carry alpha 0xFF in their top byte.
    ``force_t`` reserves a transparent index even if these frames have none (an
    animation with transparency anywhere: every frame's disposal must be able to
    restore to transparent)."""
    import collections
    counts = collections.Counter()
    for keys in key_arrays:
        h_org.stress(1 + len(keys) // 64)
        counts.update(keys)
    h_org.charge(_KEY_BYTES * len(counts))   # the histogram, before it is used
    has_t = force_t or 0 in counts
    counts.pop(0, None)
    opaque = {k & 0xFFFFFF: c for k, c in counts.items()}
    slots = 256 - (1 if has_t else 0)
    if len(opaque) <= slots:
        palette = [((k >> 16) & 0xFF, (k >> 8) & 0xFF, k & 0xFF) for k in sorted(opaque)]
        lut24 = {k: i for i, k in enumerate(sorted(opaque))}
    else:
        palette, lut24 = _median_cut(opaque, slots, h_org)
    lut = {k | 0xFF000000: i for k, i in lut24.items()}
    t_index = None
    if has_t:
        t_index = len(palette)
        palette.append((0, 0, 0))
        lut[0] = t_index
    if not palette:
        palette.append((0, 0, 0))
    return palette, lut, t_index


def _nearest(palette, r, g, b, t_index):
    best = 0
    bd = None
    for i, (pr, pg, pb) in enumerate(palette):
        if i == t_index:
            continue
        d = (pr - r) * (pr - r) + (pg - g) * (pg - g) + (pb - b) * (pb - b)
        if bd is None or d < bd:
            bd = d
            best = i
    return best


def _dither_indices(w, h, keys, palette, t_index, h_org):
    """Floyd-Steinberg error diffusion onto ``palette``. Transparent pixels stay
    transparent and take no error. Nearest colours are cached per 5-bit cube cell,
    so the per-pixel cost is a dict hit, not a 256-entry search."""
    h_org.charge(2 * 3 * (w + 2) * 8)        # two rows of float errors
    out = bytearray(w * h)
    cache = {}
    cur = [[0.0, 0.0, 0.0] for _ in range(w + 2)]
    nxt = [[0.0, 0.0, 0.0] for _ in range(w + 2)]
    for y in range(h):
        h_org.stress(1 + w // 64)
        for x in range(w):
            k = keys[y * w + x]
            if k == 0 and t_index is not None:
                out[y * w + x] = t_index
                continue
            e = cur[x + 1]
            r = ((k >> 16) & 0xFF) + e[0]
            g = ((k >> 8) & 0xFF) + e[1]
            b = (k & 0xFF) + e[2]
            r = 0.0 if r < 0.0 else 255.0 if r > 255.0 else r
            g = 0.0 if g < 0.0 else 255.0 if g > 255.0 else g
            b = 0.0 if b < 0.0 else 255.0 if b > 255.0 else b
            cell = (int(r) >> 3, int(g) >> 3, int(b) >> 3)
            i = cache.get(cell)
            if i is None:
                i = _nearest(palette, int(r), int(g), int(b), t_index)
                cache[cell] = i
            out[y * w + x] = i
            pr, pg, pb = palette[i]
            er, eg, eb = r - pr, g - pg, b - pb
            for (dx, row, wt) in ((1, cur, 7 / 16), (-1, nxt, 3 / 16), (0, nxt, 5 / 16),
                                  (1, nxt, 1 / 16)):
                t = row[x + 1 + dx]
                t[0] += er * wt
                t[1] += eg * wt
                t[2] += eb * wt
        cur, nxt = nxt, [[0.0, 0.0, 0.0] for _ in range(w + 2)]
    return bytes(out)


def _color_table(palette):
    """Palette -> (packed size field, table bytes padded to a power of two >= 2)."""
    n = 2
    bits = 1
    while n < len(palette):
        n <<= 1
        bits += 1
    tbl = bytearray(3 * n)
    for i, (r, g, b) in enumerate(palette):
        tbl[3 * i:3 * i + 3] = bytes((r, g, b))
    return bits - 1, bytes(tbl), bits


def _encode_gif_raw(frames, loop_count, dither, matte, palette_mode, homeostasis):
    """Encode a GIF from ``frames`` -- a list of (width, height, pixel_format, data,
    duration_ms). All frames share width and height (pixel formats may differ:
    each is brought to bgra8). One frame -> a still GIF89a; several -> an animation
    with a NETSCAPE2.0 loop extension (``loop_count`` 0 = forever)."""
    h_org = homeostasis
    need_organism(h_org, "_encode_gif_raw")   # internal layer, organism must be threaded
    if not frames:
        raise UnsupportedError("GIF needs at least one frame")
    if palette_mode not in ("global", "local"):
        raise ValueError("palette must be 'global' or 'local'")
    w0, h0 = frames[0][0], frames[0][1]
    h_org.fear_sides(w0, h0)                 # sides before any product
    for fr in frames:
        if (fr[0], fr[1]) != (w0, h0):
            raise UnsupportedError("GIF frames must share width and height")
    if w0 > _GIF_MAX_SIDE or h0 > _GIF_MAX_SIDE or w0 <= 0 or h0 <= 0:
        raise UnsupportedError("GIF sides are 1..65535 (u16 fields)")
    n = w0 * h0
    h_org.stress(1 + (n * len(frames)) // 64)          # the whole encode, coarse
    with h_org.scope():
        keyed = []
        for (w, hh, pf, data, dur) in frames:
            cs = (int(dur) + 5) // 10 if dur else 0
            if cs > _GIF_MAX_DELAY_CS:
                raise UnsupportedError("GIF frame delay is at most 655.35 s (u16 cs)")
            if pf != "bgra8":
                _w, _h, _f, data = _core._convert_raw((w, hh, pf, data), "bgra8", h_org)
            h_org.charge(4 * n)              # the key array
            keyed.append((_frame_keys(w, hh, data, matte, h_org), cs))
        any_t = matte is None and any(0 in k for k, _ in keyed)   # C-speed scan, no sets
        if palette_mode == "global":
            gpal, glut, gt = _build_palette([k for k, _ in keyed], h_org)
        # Disposal 2 ("restore to background") lets a frame with transparent pixels
        # replace the canvas instead of showing the previous frame through. Decoders
        # disagree on what "background" is (the header's background colour, or the
        # transparent index), so the file is made unambiguous: the header points at
        # the transparent index, and with local palettes every frame carries one.
        disposal = 2 if (any_t and len(frames) > 1) else 1
        parts = [_GIF89a]
        if palette_mode == "global":
            gsize, gtable, gbits = _color_table(gpal)
            parts.append(struct.pack("<HHBBB", w0, h0, 0x80 | 0x70 | gsize,
                                     gt if gt is not None else 0, 0))
            parts.append(gtable)
        else:
            parts.append(struct.pack("<HHBBB", w0, h0, 0x70, 0, 0))
        if len(frames) > 1:
            parts.append(b"\x21\xff\x0bNETSCAPE2.0\x03\x01"
                         + struct.pack("<H", int(loop_count) & 0xFFFF) + b"\x00")
        for keys, cs in keyed:
            if palette_mode == "global":
                pal, lut, t_index = gpal, glut, gt
            else:
                pal, lut, t_index = _build_palette([keys], h_org, force_t=any_t)
            h_org.charge(n)                  # the index plane
            if dither and len(lut) > len(pal) - (1 if t_index is not None else 0):
                indices = _dither_indices(w0, h0, keys, pal, t_index, h_org)
            else:
                indices = bytes(map(lut.__getitem__, keys))
            flags = (disposal << 2) | (1 if t_index is not None else 0)
            parts.append(struct.pack("<BBBBHBB", 0x21, 0xF9, 4, flags, cs,
                                     t_index if t_index is not None else 0, 0))
            if palette_mode == "global":
                parts.append(struct.pack("<BHHHHB", 0x2C, 0, 0, w0, h0, 0))
                bits = gbits
            else:
                lsize, ltable, bits = _color_table(pal)
                parts.append(struct.pack("<BHHHHB", 0x2C, 0, 0, w0, h0, 0x80 | lsize))
                parts.append(ltable)
            mcs = bits if bits >= 2 else 2
            h_org.stress(1 + n // 16)        # the LZW sweep, predictable
            h_org.charge(2 * n)              # the code stream (bounded ~1.5x indices)
            parts.append(bytes((mcs,)))
            parts.append(_subblocks(_lzw_encode(indices, mcs, h_org)))
        parts.append(b"\x3b")
        return b"".join(parts)


def encode_gif_frames(frames, loop_count=0, dither=False, matte=None,
                      palette="global", homeostasis=None):
    """Public wrapper: keep struct/index errors inside the ImageError family."""
    need_organism(homeostasis, "encode_gif_frames")   # internal layer, organism must be threaded
    try:
        return _encode_gif_raw(frames, loop_count, dither, matte, palette, homeostasis)
    except (struct.error, IndexError, KeyError) as e:
        raise DecodeError(f"GIF encode failed ({type(e).__name__}: {e})") from e


class GifEncoder(_core.Encoder):
    """A Frame or an Animation -> GIF bytes (one frame -> still, several -> animated)."""
    fmt = "gif"

    def encode(self, image, limits=_core.DEFAULT, dither=False, matte=None,
               palette="global", homeostasis=None):
        need_organism(homeostasis, "GifEncoder.encode")   # internal layer, organism must be threaded
        if hasattr(image, "frames"):
            frames = [(f.width, f.height, f.pixel_format, f.data, f.meta.duration_ms)
                      for f in image.frames]
            loop = getattr(image.meta, "loop_count", 0) or 0
        else:
            frames = [(image.width, image.height, image.pixel_format, image.data, 0)]
            loop = 0
        return encode_gif_frames(frames, loop, dither, matte, palette, homeostasis)
