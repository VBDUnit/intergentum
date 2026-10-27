# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""APNG decode (animated PNG): acTL / fcTL / fdAT on top of a normal PNG.

Like the GIF decoder, every output Frame is a FINISHED, standalone canvas-sized
picture. All APNG machinery -- per-frame sub-regions (x/y offset), frame disposal
(NONE / BACKGROUND / PREVIOUS) and blending (SOURCE / OVER alpha-compositing) --
is resolved INSIDE the decoder by compositing onto a persistent canvas and
snapshotting it after each frame.

The heavy lifting (zlib inflate, unfilter, every colour-type/bit-depth, Adam7,
palette/tRNS, the declared-size fear) is delegated to the existing PNG decoder:
each APNG frame's data stream is wrapped into a tiny synthetic single-frame PNG
(IHDR + shared PLTE/tRNS + IDAT + IEND) and run through _png._decode_png_raw, so
frame decoding is exactly as hardened as still-PNG decoding. The APNG layer adds
only the frame bookkeeping and the canvas composite.

Output is bgra8 (or bgra16 for 16-bit source PNGs); transparent areas have
alpha 0. delay_num/delay_den give per-frame timing; num_plays gives the loop
count (0 == forever).
"""

import struct
import zlib

from . import _core
from . import _png
from ._core import (
    armed, need_organism,
    MalformedError, UnsupportedError, LimitExceededError, DecodeError,
    make_frame, build_animation, FrameMeta, AnimMeta,
    PlayDirection,
)

_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def is_animated_png(data, org=None):
    """Header walk: True iff an acTL chunk appears before IDAT. Used to route PNG vs
    APNG; never raises on junk (acTL after IDAT is invalid APNG and is treated as a
    plain PNG). It walks EVERY chunk up to IDAT -- O(n) in the input, not O(1) --
    so it is armed: the walk is feared in advance from the input length (each step
    moves >= 12 bytes, so the input bounds it; no iteration wall)."""
    org = armed(org)   # never a free public op
    org.stress(1)
    org.stress(1 + len(data) // 4096)
    if not _png.sniff_png(data):
        return False
    n = len(data)
    pos = 8
    while pos + 8 <= n:
        length = int.from_bytes(data[pos:pos + 4], "big")
        ctype = data[pos + 4:pos + 8]
        if ctype == b"acTL":
            return True
        if ctype in (b"IDAT", b"IEND"):
            return False
        pos = pos + 8 + length + 4
    return False


# --------------------------------------------------------------------------
# chunk-stream parse into frame records
# --------------------------------------------------------------------------

class _Fctl:
    __slots__ = ("seq", "w", "h", "x", "y", "delay_num", "delay_den",
                 "dispose_op", "blend_op")

    def __init__(self, data, start, length):
        if length != 26:
            raise MalformedError(f"fcTL length {length} != 26")
        (self.seq, self.w, self.h, self.x, self.y) = struct.unpack_from(
            ">IIIII", data, start)
        (self.delay_num, self.delay_den) = struct.unpack_from(">HH", data, start + 20)
        self.dispose_op = data[start + 24]
        self.blend_op = data[start + 25]
        if self.dispose_op > 2:
            raise MalformedError(f"invalid dispose_op {self.dispose_op}")
        if self.blend_op > 1:
            raise MalformedError(f"invalid blend_op {self.blend_op}")

    def duration_ms(self):
        den = self.delay_den if self.delay_den != 0 else 100
        return (self.delay_num * 1000 + den // 2) // den


class _ApngInfo:
    __slots__ = ("canvas_w", "canvas_h", "bit_depth", "color_type", "interlace",
                 "plte_raw", "trns_raw", "num_frames_declared", "num_plays",
                 "frames")

    def __init__(self):
        self.canvas_w = self.canvas_h = 0
        self.bit_depth = self.color_type = self.interlace = 0
        self.plte_raw = None
        self.trns_raw = None
        self.num_frames_declared = 0
        self.num_plays = 0
        self.frames = []      # list of (_Fctl, frame_data_bytes)


# Point for declared_fear: pixels in the declared APNG canvas. Same reasoning
# as GIF (animated content): heavy-honest ~4096^2 ~ 17 Mpx; x10 -> 1.6e8.
_APNG_DECLARED_POINT = 160_000_000


def _parse_apng(data, limits, h):
    """Walk the PNG chunk stream and split it into APNG frames. Reuses the PNG
    chunk iterator (bounds + CRC). The declared canvas is feared and its buffer is
    cortisol here, before any frame is decoded/allocated."""
    if not _png.sniff_png(data):
        raise MalformedError("not a PNG (bad signature)")

    info = _ApngInfo()
    ihdr = None
    seen_actl = False
    seen_idat = False

    cur_fctl = None
    cur_parts = []
    fctl_before_idat = False
    last_seq = -1

    def finalize_current():
        if cur_fctl is not None:
            info.frames.append((cur_fctl, b"".join(cur_parts)))

    for ctype, start, length, after in _png._iter_chunks(data, limits, h):
        if ihdr is None and ctype != b"IHDR":
            raise MalformedError("IHDR is not the first chunk")

        if ctype == b"IHDR":
            ihdr = _png._parse_ihdr(data, start, length)
            info.canvas_w = ihdr["width"]
            info.canvas_h = ihdr["height"]
            info.bit_depth = ihdr["bit_depth"]
            info.color_type = ihdr["color_type"]
            info.interlace = ihdr["interlace"]

        elif ctype == b"PLTE":
            if length % 3 != 0:
                raise MalformedError("PLTE length not multiple of 3")
            info.plte_raw = bytes(data[start:start + length])

        elif ctype == b"tRNS":
            info.trns_raw = bytes(data[start:start + length])

        elif ctype == b"acTL":
            if length != 8:
                raise MalformedError(f"acTL length {length} != 8")
            (info.num_frames_declared, info.num_plays) = struct.unpack_from(
                ">II", data, start)
            # believe the worst the file declares: the frame count, in advance
            h.strangeness(info.num_frames_declared, _core.ANIM_FRAME_POINT)
            seen_actl = True

        elif ctype == b"fcTL":
            fctl = _Fctl(data, start, length)
            if fctl.seq <= last_seq:
                raise MalformedError("APNG sequence numbers out of order")
            last_seq = fctl.seq
            h.fear_total("anim_frames", 1, _core.ANIM_FRAME_POINT)
            h.charge(_core.FRAME_OBJECT_BYTES)       # the record lives until hand-off
            # finalize the previous frame (if any) before starting a new one
            if cur_fctl is not None:
                info.frames.append((cur_fctl, b"".join(cur_parts)))
                cur_parts = []
            cur_fctl = fctl
            if not seen_idat:
                fctl_before_idat = True

        elif ctype == b"IDAT":
            seen_idat = True
            # IDAT is part of the animation only if a fcTL preceded it
            if cur_fctl is not None and fctl_before_idat:
                cur_parts.append(bytes(data[start:start + length]))

        elif ctype == b"fdAT":
            if length < 4:
                raise MalformedError("fdAT shorter than its sequence number")
            (seq,) = struct.unpack_from(">I", data, start)
            if seq <= last_seq:
                raise MalformedError("APNG sequence numbers out of order")
            last_seq = seq
            if cur_fctl is None:
                raise MalformedError("fdAT before any fcTL")
            cur_parts.append(bytes(data[start + 4:start + length]))

        # other ancillary chunks are ignored

    if ihdr is None:
        raise MalformedError("no IHDR")
    finalize_current()

    if info.color_type == 3 and info.plte_raw is None:
        raise MalformedError("palette image without PLTE")

    # If acTL was present but no fcTL frames were found, fall back to treating
    # the default IDAT image as a single still frame.
    if not info.frames:
        if not seen_actl:
            raise MalformedError("not an APNG (no acTL)")
        # caller should have routed to still-PNG; signal by raising so __init__
        # can fall back cleanly.
        raise MalformedError("APNG with no frames")

    # ---- the declared canvas (feared before decoding/allocating any pixels) ----
    cw, ch = info.canvas_w, info.canvas_h
    canvas_fmt = "bgra16" if info.bit_depth == 16 else "bgra8"
    # fear the DECLARED canvas before it is allocated (frames are validated
    # <= canvas below and each is decoded by the PNG path, which fears it again).
    h.declared_fear(cw, ch, _APNG_DECLARED_POINT)
    h.require_geometry(cw, ch, canvas_fmt)

    # validate each frame's region fits the canvas
    for fctl, _d in info.frames:
        if fctl.w == 0 or fctl.h == 0:
            raise MalformedError("APNG frame has zero dimension")
        if (fctl.x + fctl.w > cw) or (fctl.y + fctl.h > ch):
            raise MalformedError("APNG frame region exceeds canvas")

    return info, canvas_fmt


# --------------------------------------------------------------------------
# synthetic per-frame PNG -> reuse the hardened PNG decoder
# --------------------------------------------------------------------------

def _apng_chunk(ctype, payload):
    return (struct.pack(">I", len(payload)) + ctype + payload
            + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF))


def _decode_frame(info, fctl, frame_data, canvas_fmt, limits, h):
    """Wrap one APNG frame's data stream into a minimal single-frame PNG and run
    it through the existing PNG decoder, returning bgra8/bgra16 pixels. The shared
    Homeostasis `h` is threaded in so the whole animation decodes under ONE budget
    (per-frame budgets would reset the CPU/memory guard on every frame)."""
    ihdr = struct.pack(">IIBBBBB", fctl.w, fctl.h, info.bit_depth,
                       info.color_type, 0, 0, info.interlace)
    out = [_PNG_SIG, _apng_chunk(b"IHDR", ihdr)]
    if info.plte_raw is not None:
        out.append(_apng_chunk(b"PLTE", info.plte_raw))
    if info.trns_raw is not None:
        out.append(_apng_chunk(b"tRNS", info.trns_raw))
    out.append(_apng_chunk(b"IDAT", frame_data))
    out.append(_apng_chunk(b"IEND", b""))
    synthetic = b"".join(out)
    w, h_, pf, buf = _png._decode_png_raw(synthetic, limits, canvas_fmt, h)
    return buf


# --------------------------------------------------------------------------
# canvas composite (SOURCE / OVER) + disposal (NONE / BACKGROUND / PREVIOUS)
# --------------------------------------------------------------------------

def _copy_region(canvas, cw, sub, fw, fh, fx, fy, bpp):
    """blend_op SOURCE: overwrite the region with the frame (alpha included)."""
    rowbytes = fw * bpp
    for ry in range(fh):
        so = ry * rowbytes
        do = ((fy + ry) * cw + fx) * bpp
        canvas[do:do + rowbytes] = sub[so:so + rowbytes]


def _over_region_8(canvas, cw, sub, fw, fh, fx, fy):
    """blend_op OVER for bgra8: standard non-premultiplied source-over."""
    for ry in range(fh):
        so = ry * fw * 4
        do = ((fy + ry) * cw + fx) * 4
        for _x in range(fw):
            sa = sub[so + 3]
            if sa == 255:
                canvas[do:do + 4] = sub[so:so + 4]
            elif sa != 0:
                da = canvas[do + 3]
                if da == 0:
                    canvas[do:do + 4] = sub[so:so + 4]
                else:
                    ia = 255 - sa
                    dac = (da * ia + 127) // 255
                    oa = sa + dac
                    h = oa // 2
                    canvas[do] = (sub[so] * sa + canvas[do] * dac + h) // oa
                    canvas[do + 1] = (sub[so + 1] * sa + canvas[do + 1] * dac + h) // oa
                    canvas[do + 2] = (sub[so + 2] * sa + canvas[do + 2] * dac + h) // oa
                    canvas[do + 3] = oa
            so += 4
            do += 4


def _rd16(buf, o):
    return buf[o] | (buf[o + 1] << 8)


def _wr16(buf, o, v):
    buf[o] = v & 0xFF
    buf[o + 1] = (v >> 8) & 0xFF


def _over_region_16(canvas, cw, sub, fw, fh, fx, fy):
    """blend_op OVER for bgra16 (little-endian samples)."""
    M = 65535
    for ry in range(fh):
        so = ry * fw * 8
        do = ((fy + ry) * cw + fx) * 8
        for _x in range(fw):
            sa = _rd16(sub, so + 6)
            if sa == M:
                canvas[do:do + 8] = sub[so:so + 8]
            elif sa != 0:
                da = _rd16(canvas, do + 6)
                if da == 0:
                    canvas[do:do + 8] = sub[so:so + 8]
                else:
                    ia = M - sa
                    dac = (da * ia + M // 2) // M
                    oa = sa + dac
                    h = oa // 2
                    _wr16(canvas, do, (_rd16(sub, so) * sa + _rd16(canvas, do) * dac + h) // oa)
                    _wr16(canvas, do + 2, (_rd16(sub, so + 2) * sa + _rd16(canvas, do + 2) * dac + h) // oa)
                    _wr16(canvas, do + 4, (_rd16(sub, so + 4) * sa + _rd16(canvas, do + 4) * dac + h) // oa)
                    _wr16(canvas, do + 6, oa)
            so += 8
            do += 8


def _clear_region(canvas, cw, fx, fy, fw, fh, bpp):
    """dispose_op BACKGROUND: clear the region to fully transparent."""
    rowbytes = fw * bpp
    zero = bytes(rowbytes)
    for ry in range(fh):
        do = ((fy + ry) * cw + fx) * bpp
        canvas[do:do + rowbytes] = zero


def _save_region(canvas, cw, fx, fy, fw, fh, bpp):
    rowbytes = fw * bpp
    rows = []
    for ry in range(fh):
        do = ((fy + ry) * cw + fx) * bpp
        rows.append(bytes(canvas[do:do + rowbytes]))
    return rows


def _restore_region(canvas, cw, saved, fx, fy, fw, fh, bpp):
    rowbytes = fw * bpp
    for ry in range(fh):
        do = ((fy + ry) * cw + fx) * bpp
        canvas[do:do + rowbytes] = saved[ry]


# --------------------------------------------------------------------------
# format_details
# --------------------------------------------------------------------------

def _apng_container_details(info, canvas_fmt):
    return {
        "subtype": "apng",
        "canvas_width": info.canvas_w,
        "canvas_height": info.canvas_h,
        "bit_depth": info.bit_depth,
        "color_type": info.color_type,
        "interlaced": info.interlace == 1,
        "num_frames_declared": info.num_frames_declared,
        "num_plays": info.num_plays,
        "trailing_bytes": 0,
        "declared_pixels": info.canvas_w * info.canvas_h,
        "native_output_bytes": _core.output_bytes(info.canvas_w, info.canvas_h, canvas_fmt),
    }


def _apng_frame_details(info, fctl):
    return {
        "subtype": "apng",
        "color_kind": "rgba",
        "has_alpha": True,
        "bit_depth": info.bit_depth,
        "channels": 4,
        "frame_left": fctl.x,
        "frame_top": fctl.y,
        "frame_width": fctl.w,
        "frame_height": fctl.h,
        "interlaced": info.interlace == 1,
        "dispose_op": fctl.dispose_op,
        "blend_op": fctl.blend_op,
        "delay_num": fctl.delay_num,
        "delay_den": fctl.delay_den,
    }


# --------------------------------------------------------------------------
# public-ish entry points
# --------------------------------------------------------------------------

def probe_apng(data, limits, h=None):
    """Header/structure metadata as an AnimMeta -- the whole frame layout
    (regions, timing, disposal/blend) without decoding any pixels."""
    h = _core.armed(h, limits)          # the task's organism, born only if none
    h.stress(1)                          # being asked costs
    info, canvas_fmt = _parse_apng(data, limits, h)
    cw, ch = info.canvas_w, info.canvas_h
    cont = _apng_container_details(info, canvas_fmt)
    metas = []
    total = 0
    for fctl, _d in info.frames:
        dms = fctl.duration_ms()
        metas.append(FrameMeta(cw, ch, canvas_fmt, duration_ms=dms,
                               format_details=_apng_frame_details(info, fctl)))
        if total != -1:
            total = total + dms if dms >= 0 else -1
    loop = info.num_plays
    return AnimMeta(len(metas), PlayDirection.FORWARD, loop, total,
                    tuple(metas), "png", cont)


def decode_apng(data, limits, want_format=None, h=None):
    """Fully decode + composite an APNG into an Animation of finished canvases."""
    if h is None:
        h = _core.Homeostasis(limits)
    info, canvas_fmt = _parse_apng(data, limits, h)
    # the full-canvas snapshots (one per frame) live until hand-off --
    # declared by the header, charged to cortisol in advance, released by the
    # decode scope.
    h.charge((_core.output_bytes(info.canvas_w, info.canvas_h, canvas_fmt)
              + _core.FRAME_OBJECT_BYTES) * len(info.frames))
    cw, ch = info.canvas_w, info.canvas_h
    bpp = _core.bytes_per_pixel(canvas_fmt)

    canvas = h.alloc_bytes(cw * ch * bpp)     # transparent; persists across frames
    frames = []
    cont = _apng_container_details(info, canvas_fmt)

    for fidx, (fctl, fdata) in enumerate(info.frames):
        # decode + composite one frame under a scope so the frame's decode buffers
        # (and the synthetic PNG decoder's internals) are released before the next.
        with h.scope():
            sub = _decode_frame(info, fctl, fdata, canvas_fmt, limits, h)

            # dispose_op PREVIOUS: snapshot this frame's region beforehand. (On the
            # first frame there is no previous content; the canvas is transparent
            # there, so saving+restoring is equivalent to BACKGROUND -- per spec.)
            saved = None
            if fctl.dispose_op == 2:
                saved = _save_region(canvas, cw, fctl.x, fctl.y, fctl.w, fctl.h, bpp)

            # composite the frame onto the canvas
            if fctl.blend_op == 0:                 # SOURCE
                _copy_region(canvas, cw, sub, fctl.w, fctl.h, fctl.x, fctl.y, bpp)
            else:                                  # OVER
                if bpp == 4:
                    _over_region_8(canvas, cw, sub, fctl.w, fctl.h, fctl.x, fctl.y)
                else:
                    _over_region_16(canvas, cw, sub, fctl.w, fctl.h, fctl.x, fctl.y)

        # snapshot the finished, full-canvas picture
        snap = bytes(canvas)
        if want_format is not None and want_format != canvas_fmt:
            _w, _h, _f, snap = _core._convert_raw((cw, ch, canvas_fmt, snap), want_format, h)
            out_fmt = want_format
        else:
            out_fmt = canvas_fmt
        frames.append(make_frame(cw, ch, out_fmt, snap,
                                 duration_ms=fctl.duration_ms(),
                                 format_details=_apng_frame_details(info, fctl)))

        # apply disposal to prepare the canvas for the next frame
        if fctl.dispose_op == 1:               # BACKGROUND
            _clear_region(canvas, cw, fctl.x, fctl.y, fctl.w, fctl.h, bpp)
        elif fctl.dispose_op == 2:             # PREVIOUS
            _restore_region(canvas, cw, saved, fctl.x, fctl.y, fctl.w, fctl.h, bpp)
        # 0 NONE: leave the canvas as drawn

    return build_animation(frames, direction=PlayDirection.FORWARD,
                           loop_count=info.num_plays, source_format="png",
                           format_details=cont)


# --------------------------------------------------------------------------
# encode
# --------------------------------------------------------------------------
def _apng_delay(ms):
    """Map a frame duration in ms to (delay_num, delay_den). den=1000 so num is
    just the millisecond count; clamp to uint16 (~65 s/frame max)."""
    if ms is None or ms <= 0:
        ms = 100
    num = ms if ms <= 65535 else 65535
    return num, 1000


def _encode_apng_raw(frames, loop_count=0, limits=_core.DEFAULT, level=6, homeostasis=None):
    """Encode an animated PNG from ``frames`` -- a list of
    (width, height, pixel_format, data, duration_ms).

    All frames must share width, height and pixel format (one IHDR for the whole
    stream). Frame 0 is the default image (its pixels go in IDAT); every later
    frame goes in an fdAT. Each frame is full-size with blend_op=SOURCE and
    dispose_op=NONE, so it simply replaces the canvas -- correct for the
    full-frame animations we produce. ``loop_count`` 0 means play forever.
    """
    need_organism(homeostasis, "_encode_apng_raw")   # internal layer, organism must be threaded
    if not frames:
        raise UnsupportedError("APNG needs at least one frame")
    w0, h0, pf0 = frames[0][0], frames[0][1], frames[0][2]
    for (w, h, pf, data, dur) in frames:
        if (w, h, pf) != (w0, h0, pf0):
            raise UnsupportedError(
                "APNG frames must share width, height and pixel format")

    parts = [_PNG_SIG]
    seq = 0
    ihdr_done = False
    for idx, (w, h, pf, data, dur) in enumerate(frames):
        color_type, bit_depth, compressed = _png._compress_frame(
            w, h, pf, data, limits, level, homeostasis=homeostasis)
        if not ihdr_done:
            ihdr = struct.pack(">IIBBBBB", w, h, bit_depth, color_type, 0, 0, 0)
            parts.append(_png._chunk(b"IHDR", ihdr))
            parts.append(_png._chunk(
                b"acTL", struct.pack(">II", len(frames), loop_count)))
            ihdr_done = True
        dn, dd = _apng_delay(dur)
        # fcTL: seq, w, h, x, y, delay_num, delay_den, dispose_op, blend_op
        fctl = struct.pack(">IIIIIHHBB", seq, w, h, 0, 0, dn, dd, 0, 0)
        parts.append(_png._chunk(b"fcTL", fctl))
        seq += 1
        if idx == 0:
            parts.append(_png._chunk(b"IDAT", compressed))
        else:
            parts.append(_png._chunk(
                b"fdAT", struct.pack(">I", seq) + compressed))
            seq += 1
    parts.append(_png._chunk(b"IEND", b""))
    return b"".join(parts)


def encode_apng(frames, loop_count=0, limits=_core.DEFAULT, level=6, homeostasis=None):
    """Public wrapper: keep struct/index errors inside the ImageError family."""
    need_organism(homeostasis, "encode_apng")   # internal layer, organism must be threaded
    try:
        return _encode_apng_raw(frames, loop_count, limits, level, homeostasis=homeostasis)
    except (struct.error, IndexError) as e:
        raise DecodeError(f"APNG encode failed ({type(e).__name__}: {e})") from e


class ApngDecoder(_png.PngDecoder):
    """Animated PNG. Inherits PngDecoder; claims only animated PNGs (registry puts
    it before PngDecoder so stills fall through)."""
    fmt = "png"

    @classmethod
    def sniff(cls, data):
        # a caller with no task organism: this entry is born with its own;
        # the registry itself routes through sniff_with() on the task's organism
        return cls.sniff_with(data, armed(None))

    @classmethod
    def sniff_with(cls, data, org):
        # the only registry sniff that walks the whole input: it rides the task's
        # organism instead of being born with its own
        return _png.sniff_png(data) and is_animated_png(data, org)

    def probe_dict(self, data, limits, org=None):
        org = armed(org, limits)   # the task's organism, born only if none
        org.stress(1)              # being asked costs
        return self._flatten_anim_meta(probe_apng(data, limits, org), "png")

    def decode(self, data, limits, want_format, org, scale=1, gamma="off"):
        if scale != 1 or gamma != "off":
            raise _core.UnsupportedError("scale/gamma are only supported for JPEG")
        return decode_apng(data, limits, want_format, h=org)


class ApngEncoder(_png.PngEncoder):
    """Animated PNG: a multi-frame Animation -> APNG bytes."""
    fmt = "png"

    def encode(self, image, limits=_core.DEFAULT, level=6, homeostasis=None):
        need_organism(homeostasis, "ApngEncoder.encode")   # internal layer, organism must be threaded
        frames = [(f.width, f.height, f.pixel_format, f.data, f.meta.duration_ms)
                  for f in image.frames]
        loop = getattr(image.meta, "loop_count", 0) or 0
        return encode_apng(frames, loop_count=loop, limits=limits, level=level,
                           homeostasis=homeostasis)
