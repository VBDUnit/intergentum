# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""PNG decode/encode/probe/sniff. stdlib only (zlib for DEFLATE).

Security posture:
  * Never trust meta: compute expected raw bytes from IHDR, then count BYTES
    (not pixels) during streaming inflate. Exceed expected+slack => bomb/corruption
    => raise. Short => truncated => MalformedError.
  * Allocate only after limit checks; all limits in BYTES via the registry.
  * Iterative parsing only (no recursion over file structure). Adam7 iterative.
  * Any struct.error/IndexError/zlib.error is wrapped into the ImageError family.
"""

import struct
import zlib

from . import _core
from ._core import (
    armed, need_organism,
    MalformedError,
    UnsupportedError,
    LimitExceededError,
    DecodeError,
    Limits,
    find_format,
)

PNG_SIG = b"\x89PNG\r\n\x1a\n"

# channels carried in the raw PNG scanline, by color_type
_CT_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_CT_KIND = {0: "gray", 2: "rgb", 3: "palette", 4: "gray_alpha", 6: "rgba"}
# allowed bit depths per color_type
_CT_DEPTHS = {
    0: (1, 2, 4, 8, 16),
    2: (8, 16),
    3: (1, 2, 4, 8),
    4: (8, 16),
    6: (8, 16),
}


# --------------------------------------------------------------------------
# sniff
# --------------------------------------------------------------------------

def sniff_png(data):
    return len(data) >= 8 and bytes(data[:8]) == PNG_SIG


# --------------------------------------------------------------------------
# chunk iteration (iterative; bounds-checked; no decompression)
# --------------------------------------------------------------------------

# Point for the number of chunks in one task: typical files have ~5-20; a heavy
# honest one is a 200-Mpx RGBA scan written in the usual 8 KB IDAT pieces, ~100k
# chunks -> x10.
_PNG_CHUNK_POINT = 1_000_000


def _iter_chunks(data, limits, steps):
    """Yield (ctype, start, length) for each chunk. Bounds-checked.

    Does NOT copy chunk data; caller slices data[start:start+length] as needed.
    Raises MalformedError on truncation/overflow. Every chunk costs a step, and
    the chunk count of the task is feared past its point: a flood of tiny chunks
    burns out (Burnout), while an honest file -- even a huge image split into
    the usual 8 KB IDATs -- stays far below it.
    """
    n = len(data)
    pos = 8  # after signature
    count = 0
    while True:
        steps.spend(1)
        if pos == n:
            # ran out exactly at a chunk boundary without IEND
            if limits.strict:
                raise MalformedError("unexpected end of PNG (no IEND)")
            steps.note_repair("png: no IEND (truncated)")
            return
        if pos + 8 > n:
            if limits.strict:
                raise MalformedError("truncated chunk header")
            steps.note_repair("png: truncated chunk header")
            return
        (length,) = struct.unpack_from(">I", data, pos)
        ctype = bytes(data[pos + 4:pos + 8])
        data_start = pos + 8
        crc_start = data_start + length  # Python bigint: no overflow possible
        # body + 4-byte CRC must fit in the remaining input
        if crc_start + 4 > n:
            if limits.strict:
                raise MalformedError(
                    f"chunk {ctype!r} length {length} exceeds input")
            # truncated final chunk: hand over the partial IDAT bytes we DO have
            # (so the image data survives to the tolerance gate), then stop.
            avail = n - data_start
            if ctype == b"IDAT" and avail > 0:
                steps.note_repair(
                    "png: truncated IDAT (%d of %d bytes)" % (avail, length))
                yield ctype, data_start, avail, n
            else:
                steps.note_repair(
                    "png: dropped truncated chunk %r" % ctype.decode("latin1"))
            return
        count += 1
        steps.fear_total("png_chunks", 1, _PNG_CHUNK_POINT)
        if limits.verify_crc:
            (stored_crc,) = struct.unpack_from(">I", data, crc_start)
            actual = zlib.crc32(data[pos + 4:crc_start]) & 0xFFFFFFFF
            if actual != stored_crc:
                if limits.strict:
                    raise MalformedError(f"bad CRC in chunk {ctype!r}")
                steps.note_repair(f"png: bad CRC in chunk "
                                  f"{ctype.decode('latin1')!r} (accepted)")
        yield ctype, data_start, length, crc_start + 4
        pos = crc_start + 4
        if ctype == b"IEND":
            # caller decides about trailing bytes
            return


# --------------------------------------------------------------------------
# IHDR parse
# --------------------------------------------------------------------------

def _parse_ihdr(data, start, length):
    if length != 13:
        raise MalformedError(f"IHDR length {length} != 13")
    (width, height, bit_depth, color_type, comp, filt, interlace) = struct.unpack_from(
        ">IIBBBBB", data, start
    )
    if color_type not in _CT_CHANNELS:
        raise MalformedError(f"invalid color_type {color_type}")
    if bit_depth not in _CT_DEPTHS[color_type]:
        raise MalformedError(
            f"invalid bit_depth {bit_depth} for color_type {color_type}"
        )
    if comp != 0:
        raise MalformedError(f"unknown compression method {comp}")
    if filt != 0:
        raise MalformedError(f"unknown filter method {filt}")
    if interlace not in (0, 1):
        raise MalformedError(f"unknown interlace method {interlace}")
    if width <= 0 or height <= 0:
        raise MalformedError(f"non-positive dimensions {width}x{height}")
    return {
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "color_type": color_type,
        "interlace": interlace,
    }


def _png_native_format(color_type, bit_depth, has_trns):
    bits = 16 if bit_depth == 16 else 8
    if color_type == 0 and not has_trns:
        return find_format(1, bits, "uint")          # pure grey -> gray8/gray16
    alpha = color_type in (4, 6) or has_trns
    return find_format(4 if alpha else 3, bits, "uint")


# --------------------------------------------------------------------------
# probe (header-only metadata; cheap bomb gate)
# --------------------------------------------------------------------------

def probe_png(data, limits=_core.DEFAULT, h=None):
    if not sniff_png(data):
        raise MalformedError("not a PNG (bad signature)")
    h = _core.armed(h, limits)          # the task's organism, born only if none
    h.stress(1)                          # being asked costs

    ihdr = None
    has_plte = False
    has_trns = False
    trailing = 0
    chunk_types = []
    end_pos = None
    for ctype, start, length, after in _iter_chunks(data, limits, h):
        if ihdr is None and ctype != b"IHDR":
            raise MalformedError("IHDR is not the first chunk")
        if ctype == b"IHDR":
            ihdr = _parse_ihdr(data, start, length)
        elif ctype == b"PLTE":
            has_plte = True
        elif ctype == b"tRNS":
            has_trns = True
        elif ctype == b"IEND":
            end_pos = after
        chunk_types.append(ctype.decode("latin-1"))
    if ihdr is None:
        raise MalformedError("no IHDR")
    if end_pos is not None:
        trailing = len(data) - end_pos

    width, height = ihdr["width"], ihdr["height"]
    color_type, bit_depth = ihdr["color_type"], ihdr["bit_depth"]
    interlaced = ihdr["interlace"] == 1

    native = _png_native_format(color_type, bit_depth, has_trns)
    # ABSOLUTE geometry + output gate BEFORE anything heavy
    h.require_geometry(width, height, native)
    native_bytes = _core.output_bytes(width, height, native)

    return {
        "format": "png",
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "channels": _CT_CHANNELS[color_type],
        "has_alpha": color_type in (4, 6) or has_trns,
        "color_kind": _CT_KIND[color_type],
        "interlaced": interlaced,
        "subtype": "png",
        "declared_pixels": width * height,
        "native_format": native,
        "native_output_bytes": native_bytes,
        "trailing_bytes": trailing,
    }


# --------------------------------------------------------------------------
# inflate with hard byte cap (streaming; bomb dies early)
# --------------------------------------------------------------------------

def _inflate_limited(idat, cap, h, limits):
    """Streaming inflate. Stops the moment output would exceed `cap` bytes.

    Never lets zlib expand the whole bomb into RAM: feeds input in chunks and
    bounds each decompress() call with max_length. Each produced chunk is charged
    to cortisol (the inflated buffer is live until decode finishes). On a
    truncated/incomplete stream it returns whatever decompressed so far (unless
    ``strict``); the caller's truncation-tolerance gate then decides repair vs
    reject by how much is missing -- so a real cut-off download survives."""
    d = zlib.decompressobj()
    out = bytearray()
    pos = 0
    n = len(idat)
    IN_CHUNK = 1 << 16
    OUT_CHUNK = 1 << 16
    try:
        while True:
            h.stress(1)
            tail = d.unconsumed_tail
            if tail:
                feed = tail
            else:
                if pos >= n:
                    break
                feed = bytes(idat[pos:pos + IN_CHUNK])
                pos += IN_CHUNK
            chunk = d.decompress(feed, OUT_CHUNK)
            if chunk:
                if len(out) + len(chunk) > cap:
                    # fact contradicts the header: this is junk, not "too much"
                    raise MalformedError(
                        "inflated data exceeds the declared image size (bomb/corruption)")
                h.charge(len(chunk))
                out += chunk
            if d.eof:
                break
        # flush any buffered output
        rest = d.flush()
        if rest:
            if len(out) + len(rest) > cap:
                raise MalformedError(
                    "inflated data exceeds the declared image size (bomb/corruption)")
            h.charge(len(rest))
            out += rest
    except zlib.error as e:
        if limits.strict:
            raise MalformedError(f"zlib error: {e}") from e
        # lenient: hand back what we managed to decompress; the truncation gate
        # decides whether the shortfall is small enough to repair.
        return out
    return out


# --------------------------------------------------------------------------
# scanline geometry
# --------------------------------------------------------------------------

def _stride(width, channels, bit_depth):
    return (width * channels * bit_depth + 7) // 8


def _filter_bpp(channels, bit_depth):
    # bytes per complete pixel, rounded up to at least 1 (PNG spec)
    return max(1, (channels * bit_depth) // 8)


def _expected_raw_noninterlaced(width, height, channels, bit_depth):
    return height * (1 + _stride(width, channels, bit_depth))


# Adam7 pass geometry: (x_start, y_start, x_step, y_step)
_ADAM7 = (
    (0, 0, 8, 8),
    (4, 0, 8, 8),
    (0, 4, 4, 8),
    (2, 0, 4, 4),
    (0, 2, 2, 4),
    (1, 0, 2, 2),
    (0, 1, 1, 2),
)


def _adam7_pass_dims(width, height):
    dims = []
    for (xs, ys, xstep, ystep) in _ADAM7:
        pw = 0 if width <= xs else (width - xs + xstep - 1) // xstep
        ph = 0 if height <= ys else (height - ys + ystep - 1) // ystep
        dims.append((xs, ys, xstep, ystep, pw, ph))
    return dims


def _expected_raw_interlaced(width, height, channels, bit_depth):
    total = 0
    for (_xs, _ys, _xa, _ya, pw, ph) in _adam7_pass_dims(width, height):
        if pw == 0 or ph == 0:
            continue
        total += ph * (1 + _stride(pw, channels, bit_depth))
    return total


# --------------------------------------------------------------------------
# unfilter (per scanline; iterative)
# --------------------------------------------------------------------------

def _paeth(a, b, c):
    p = a + b - c
    pa = p - a if p >= a else a - p
    pb = p - b if p >= b else b - p
    pc = p - c if p >= c else c - p
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _unfilter(raw, width, height, channels, bit_depth, h):
    """Return unfiltered scanlines as a single bytearray (height*stride)."""
    stride = _stride(width, channels, bit_depth)
    bpp = _filter_bpp(channels, bit_depth)
    out = h.alloc_bytes(height * stride)
    prev = bytearray(stride)  # previous reconstructed scanline (starts as zeros)
    pos = 0
    rlen = len(raw)
    for y in range(height):
        h.stress(1 + stride // 64)  # the scanline, coarse and up front: a byte << 1
        if pos >= rlen:
            raise MalformedError("truncated raw stream (missing scanline)")
        ftype = raw[pos]
        pos += 1
        if pos + stride > rlen:
            raise MalformedError("truncated scanline data")
        cur = bytearray(raw[pos:pos + stride])
        pos += stride
        if ftype == 0:
            pass
        elif ftype == 1:  # Sub
            for i in range(bpp, stride):
                cur[i] = (cur[i] + cur[i - bpp]) & 0xFF
        elif ftype == 2:  # Up
            for i in range(stride):
                cur[i] = (cur[i] + prev[i]) & 0xFF
        elif ftype == 3:  # Average
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                cur[i] = (cur[i] + ((a + b) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + _paeth(a, b, c)) & 0xFF
        else:
            raise MalformedError(f"unknown filter type {ftype}")
        out[y * stride:(y + 1) * stride] = cur
        prev = cur
    return out, stride


# --------------------------------------------------------------------------
# expand raw scanlines -> native BGR(A) buffer
# --------------------------------------------------------------------------

def _unpack_samples_row(row, width, channels, bit_depth):
    """Yield per-sample integer values for one scanline (sub-8 aware)."""
    if bit_depth == 8:
        # fast path: row is already byte-per-sample
        return row[: width * channels]
    if bit_depth == 16:
        # big-endian 16-bit samples
        vals = []
        for i in range(width * channels):
            vals.append((row[2 * i] << 8) | row[2 * i + 1])
        return vals
    # sub-8 (1,2,4): unpack MSB-first
    vals = []
    mask = (1 << bit_depth) - 1
    needed = width * channels
    bitpos = 0
    bytepos = 0
    per_byte = 8 // bit_depth
    for _ in range(needed):
        shift = 8 - bit_depth - (bitpos % 8)
        vals.append((row[bytepos] >> shift) & mask)
        bitpos += bit_depth
        if bitpos % 8 == 0:
            bytepos += 1
    return vals


def _expand_to_native(
    unfiltered, stride, width, height, color_type, bit_depth,
    palette, trns, native_fmt, h,
):
    """Turn unfiltered scanlines into the native BGR(A) byte buffer."""
    nfd = _core.pixel_formats()[native_fmt]
    out_bpp = nfd["bytes_per_pixel"]
    out = h.alloc_bytes(width * height * out_bpp)
    out_bits = nfd["bits"]
    out_alpha = nfd["channels"] == 4
    out_gray = nfd["channels"] == 1
    channels = _CT_CHANNELS[color_type]

    # palette / trns lookup tables
    if color_type == 3:
        # palette entries are (r,g,b); trns is alpha list (default 255)
        pal = palette  # list of (r,g,b)
        plen = len(pal)

    # per-row sample list cost (only built for 16-bit / sub-8 paths)
    list_cost = 0 if bit_depth == 8 else width * channels * _core.INT_COST

    di = 0
    for y in range(height):
        h.stress(1 + width // 64)          # the row, coarse: a pixel << 1
        if list_cost:
            h.charge(list_cost)
        row = unfiltered[y * stride:(y + 1) * stride]
        samples = _unpack_samples_row(row, width, channels, bit_depth)
        _emit_row_to_native(
            samples, width, color_type, bit_depth, out, di, out_bpp,
            out_bits, out_alpha, palette, trns, out_gray,
        )
        if list_cost:
            h.release(list_cost)
        di += width * out_bpp
    return out


def _scale_sub8_to_8(v, bit_depth):
    # full-range expansion of sub-8-bit gray to 8-bit
    if bit_depth == 1:
        return 255 if v else 0
    if bit_depth == 2:
        return v * 85       # 0,85,170,255
    if bit_depth == 4:
        return v * 17       # 0..255 step 17
    return v


def _emit_row_to_native(
    samples, width, color_type, bit_depth, out, di, out_bpp,
    out_bits, out_alpha, palette, trns, out_gray=False,
):
    # Writes one row of `width` pixels into `out` starting at byte offset `di`.
    # Internal order BGR(A); 16-bit native is little-endian. A 1-channel gray
    # target (only reached for color_type 0 without tRNS) is written straight.
    if out_gray:
        _emit_row_gray(samples, width, bit_depth, out, di, out_bits)
    elif out_bits == 8:
        _emit_row_8(samples, width, color_type, bit_depth, out, di,
                    out_alpha, palette, trns)
    else:
        _emit_row_16(samples, width, color_type, out, di, out_alpha, trns)


def _emit_row_gray(samples, width, bit_depth, out, di, out_bits):
    if out_bits == 8:
        if bit_depth < 8:
            for x in range(width):
                out[di + x] = _scale_sub8_to_8(samples[x], bit_depth)
        else:
            out[di:di + width] = bytes(samples[:width])
    else:   # gray16; samples already 0..65535
        j = di
        for x in range(width):
            v = samples[x]
            out[j] = v & 0xFF
            out[j + 1] = (v >> 8) & 0xFF
            j += 2


def _emit_row_8(samples, width, color_type, bit_depth, out, di,
                out_alpha, palette, trns):
    j = di
    if color_type == 0:  # gray
        key = trns  # single gray value (already scaled to sample range) or None
        for x in range(width):
            g = samples[x]
            gv = _scale_sub8_to_8(g, bit_depth) if bit_depth < 8 else g
            out[j] = gv; out[j + 1] = gv; out[j + 2] = gv
            if out_alpha:
                out[j + 3] = 0 if (key is not None and g == key) else 255
                j += 4
            else:
                j += 3
    elif color_type == 2:  # rgb
        key = trns  # (r,g,b) or None
        for x in range(width):
            r = samples[3 * x]; g = samples[3 * x + 1]; b = samples[3 * x + 2]
            out[j] = b; out[j + 1] = g; out[j + 2] = r
            if out_alpha:
                transparent = key is not None and (r, g, b) == key
                out[j + 3] = 0 if transparent else 255
                j += 4
            else:
                j += 3
    elif color_type == 3:  # palette
        plen = len(palette)
        tlen = len(trns) if trns else 0
        for x in range(width):
            idx = samples[x]
            if idx >= plen:
                raise MalformedError(f"palette index {idx} out of range ({plen})")
            r, g, b = palette[idx]
            out[j] = b; out[j + 1] = g; out[j + 2] = r
            if out_alpha:
                out[j + 3] = trns[idx] if idx < tlen else 255
                j += 4
            else:
                j += 3
    elif color_type == 4:  # gray+alpha
        for x in range(width):
            g = samples[2 * x]; a = samples[2 * x + 1]
            out[j] = g; out[j + 1] = g; out[j + 2] = g; out[j + 3] = a
            j += 4
    elif color_type == 6:  # rgba
        for x in range(width):
            r = samples[4 * x]; g = samples[4 * x + 1]
            b = samples[4 * x + 2]; a = samples[4 * x + 3]
            out[j] = b; out[j + 1] = g; out[j + 2] = r; out[j + 3] = a
            j += 4


def _emit_row_16(samples, width, color_type, out, di, out_alpha, trns):
    # native 16-bit little-endian
    j = di
    if color_type == 0:  # gray16
        key = trns
        for x in range(width):
            g = samples[x]
            lo = g & 0xFF; hi = (g >> 8) & 0xFF
            out[j] = lo; out[j + 1] = hi
            out[j + 2] = lo; out[j + 3] = hi
            out[j + 4] = lo; out[j + 5] = hi
            if out_alpha:
                a = 0 if (key is not None and g == key) else 0xFFFF
                out[j + 6] = a & 0xFF; out[j + 7] = (a >> 8) & 0xFF
                j += 8
            else:
                j += 6
    elif color_type == 2:  # rgb16
        key = trns
        for x in range(width):
            r = samples[3 * x]; g = samples[3 * x + 1]; b = samples[3 * x + 2]
            out[j] = b & 0xFF; out[j + 1] = (b >> 8) & 0xFF
            out[j + 2] = g & 0xFF; out[j + 3] = (g >> 8) & 0xFF
            out[j + 4] = r & 0xFF; out[j + 5] = (r >> 8) & 0xFF
            if out_alpha:
                a = 0 if (key is not None and (r, g, b) == key) else 0xFFFF
                out[j + 6] = a & 0xFF; out[j + 7] = (a >> 8) & 0xFF
                j += 8
            else:
                j += 6
    elif color_type == 4:  # gray+alpha 16
        for x in range(width):
            g = samples[2 * x]; a = samples[2 * x + 1]
            lo = g & 0xFF; hi = (g >> 8) & 0xFF
            out[j] = lo; out[j + 1] = hi
            out[j + 2] = lo; out[j + 3] = hi
            out[j + 4] = lo; out[j + 5] = hi
            out[j + 6] = a & 0xFF; out[j + 7] = (a >> 8) & 0xFF
            j += 8
    elif color_type == 6:  # rgba16
        for x in range(width):
            r = samples[4 * x]; g = samples[4 * x + 1]
            b = samples[4 * x + 2]; a = samples[4 * x + 3]
            out[j] = b & 0xFF; out[j + 1] = (b >> 8) & 0xFF
            out[j + 2] = g & 0xFF; out[j + 3] = (g >> 8) & 0xFF
            out[j + 4] = r & 0xFF; out[j + 5] = (r >> 8) & 0xFF
            out[j + 6] = a & 0xFF; out[j + 7] = (a >> 8) & 0xFF
            j += 8


# --------------------------------------------------------------------------
# Adam7 deinterlace (iterative): expand each pass then scatter into full image
# --------------------------------------------------------------------------

def _decode_adam7(
    unfiltered_passes, width, height, color_type, bit_depth,
    palette, trns, native_fmt, h,
):
    nfd = _core.pixel_formats()[native_fmt]
    out_bpp = nfd["bytes_per_pixel"]
    out = h.alloc_bytes(width * height * out_bpp)
    channels = _CT_CHANNELS[color_type]
    full_row_bytes = width * out_bpp

    for pidx, (xs, ys, xstep, ystep, pw, ph) in enumerate(_adam7_pass_dims(width, height)):
        if pw == 0 or ph == 0:
            continue
        with h.scope():  # the per-pass native buffer is released before the next pass
            pass_native = _expand_pass_to_native(
                unfiltered_passes[pidx], pw, ph, color_type, bit_depth,
                palette, trns, native_fmt, h,
            )
            # scatter: pass pixel (col,row) -> full (xs+col*xstep, ys+row*ystep)
            for row in range(ph):
                h.stress(1 + pw // 64)         # the pass row, coarse
                fy = ys + row * ystep
                src_off = row * pw * out_bpp
                base = fy * full_row_bytes
                for col in range(pw):
                    fx = xs + col * xstep
                    so = src_off + col * out_bpp
                    do = base + fx * out_bpp
                    out[do:do + out_bpp] = pass_native[so:so + out_bpp]
    return out


def _expand_pass_to_native(unfiltered, pw, ph, color_type, bit_depth,
                           palette, trns, native_fmt, h):
    stride = _stride(pw, _CT_CHANNELS[color_type], bit_depth)
    return _expand_to_native(
        unfiltered, stride, pw, ph, color_type, bit_depth,
        palette, trns, native_fmt, h,
    )


# --------------------------------------------------------------------------
# decode
# --------------------------------------------------------------------------

def _decode_png_raw(data, limits=_core.DEFAULT, want_format=None, h=None):
    need_organism(h, "_decode_png_raw")   # internal layer, organism must be threaded
    try:
        return _decode_png_inner(data, limits, want_format, h)
    except (struct.error, IndexError) as e:
        # never let a low-level parsing error escape the ImageError family
        raise MalformedError(f"malformed PNG ({type(e).__name__}: {e})") from e


# Point for declared_fear: pixels in ONE declared image. Heavy-honest PNG
# is a large scan / stitched panorama, ~200 Mpx; x10 -> 2e9. Past that, fear grows
# steeply (strangeness: bites from P, 2P dead); cortisol for the output bites earlier.
_PNG_DECLARED_POINT = 2_000_000_000


def _decode_png_inner(data, limits, want_format, h=None):
    if not sniff_png(data):
        raise MalformedError("not a PNG (bad signature)")
    if h is None:
        h = _core.Homeostasis(limits)

    ihdr = None
    palette = None
    trns_raw = None
    idat_parts = []
    idat_total = 0
    end_pos = None
    saw_idat = False

    for ctype, start, length, after in _iter_chunks(data, limits, h):
        if ihdr is None and ctype != b"IHDR":
            raise MalformedError("IHDR is not the first chunk")
        if ctype == b"IHDR":
            ihdr = _parse_ihdr(data, start, length)
        elif ctype == b"PLTE":
            if length % 3 != 0:
                raise MalformedError("PLTE length not multiple of 3")
            palette = [
                (data[start + i], data[start + i + 1], data[start + i + 2])
                for i in range(0, length, 3)
            ]
        elif ctype == b"tRNS":
            trns_raw = bytes(data[start:start + length])
        elif ctype == b"IDAT":
            saw_idat = True
            idat_total += length
            idat_parts.append(bytes(data[start:start + length]))
        elif ctype == b"IEND":
            end_pos = after

    if ihdr is None:
        raise MalformedError("no IHDR")
    if not saw_idat:
        raise MalformedError("no IDAT")

    width = ihdr["width"]
    height = ihdr["height"]
    bit_depth = ihdr["bit_depth"]
    color_type = ihdr["color_type"]
    interlace = ihdr["interlace"]
    channels = _CT_CHANNELS[color_type]

    if color_type == 3 and palette is None:
        raise MalformedError("palette image without PLTE")

    # trailing-bytes policy
    if end_pos is not None:
        trailing = len(data) - end_pos
        if trailing > 0 and limits.strict:
            raise MalformedError(f"{trailing} trailing bytes after IEND (strict)")

    # interpret tRNS by color type
    trns = _interpret_trns(trns_raw, color_type, bit_depth)

    has_trns = trns is not None
    native = _png_native_format(color_type, bit_depth, has_trns)

    # fear the DECLARED frame before anything it declares is allocated --
    # a lying IHDR dies on this advance; require_geometry then checks its buffer
    # against the cortisol ceiling.
    h.declared_fear(width, height, _PNG_DECLARED_POINT)
    h.require_geometry(width, height, native)

    # expected raw inflate size (the byte gate against bombs)
    if interlace == 1:
        expected = _expected_raw_interlaced(width, height, channels, bit_depth)
    else:
        expected = _expected_raw_noninterlaced(width, height, channels, bit_depth)
    cap = expected + max(0, limits.inflate_slack)        # fact must not exceed the header

    # the working set the header promises -- the inflated stream, the native image
    # and, when asked for, its conversion -- is feared in advance as ONE cortisol
    # peak: a bomb whose buffers each fit the ceiling but together do not dies
    # here, before the first byte is inflated (charged and released at once; the
    # real buffers are charged again as they are made).
    plan = expected + _core.output_bytes(width, height, native)
    if want_format is not None and want_format != native:
        plan += _core.output_bytes(width, height, want_format)
    with h.scope():
        h.charge(plan)

    idat = b"".join(idat_parts)
    raw = _inflate_limited(idat, cap, h, limits)

    # fact vs meta
    if len(raw) > expected + max(0, limits.inflate_slack):
        raise DecodeError("inflated data larger than declared (bomb/corruption)")
    if len(raw) < expected:
        shortfall = expected - len(raw)
        tol = 0.0 if limits.strict else limits.repair_tolerance
        if interlace == 0 and shortfall <= tol * expected:
            # tolerate a small truncation: keep whole scanlines, drop any partial
            # trailing one, and pad the rest with zero bytes. A zero scanline is a
            # filter-0 (None) row of zero samples -> neutral black / transparent
            # alpha, so the lost region reads as visibly blank, never faked.
            srow = _stride(width, channels, bit_depth)
            keep = (len(raw) // srow) * srow
            raw = raw[:keep] + b"\x00" * (expected - keep)
            h.note_repair("png: truncated, %d of %d scanlines filled with neutral"
                          % ((expected - keep) // srow, height))
        else:
            raise MalformedError("inflated data shorter than declared (truncated)")

    # ---- unfilter + expand ----
    if interlace == 0:
        unfiltered, stride = _unfilter(raw, width, height, channels, bit_depth, h)
        native_buf = _expand_to_native(
            unfiltered, stride, width, height, color_type, bit_depth,
            palette, trns, native, h,
        )
    else:
        passes = _unfilter_adam7(raw, width, height, channels, bit_depth, h)
        native_buf = _decode_adam7(
            passes, width, height, color_type, bit_depth,
            palette, trns, native, h,
        )

    img = (width, height, native, native_buf)
    if want_format is not None and want_format != native:
        img = _core._convert_raw(img, want_format, h)
    return img


def _unfilter_adam7(raw, width, height, channels, bit_depth, h):
    """Split the interlaced raw stream into 7 unfiltered passes."""
    passes = []
    pos = 0
    rlen = len(raw)
    for (_xs, _ys, _xa, _ya, pw, ph) in _adam7_pass_dims(width, height):
        if pw == 0 or ph == 0:
            passes.append(bytearray())
            continue
        stride = _stride(pw, channels, bit_depth)
        seg_len = ph * (1 + stride)
        if pos + seg_len > rlen:
            raise MalformedError("truncated Adam7 pass")
        seg = raw[pos:pos + seg_len]
        pos += seg_len
        unf, _ = _unfilter(seg, pw, ph, channels, bit_depth, h)
        passes.append(unf)
    return passes


def _interpret_trns(trns_raw, color_type, bit_depth):
    if trns_raw is None:
        return None
    if color_type == 3:
        # list of alpha bytes per palette index
        return list(trns_raw)
    if color_type == 0:
        # single 2-byte gray value (color key). Compared against raw sample value.
        if len(trns_raw) < 2:
            raise MalformedError("tRNS too short for grayscale")
        return (trns_raw[0] << 8) | trns_raw[1]
    if color_type == 2:
        # three 2-byte values r,g,b color key
        if len(trns_raw) < 6:
            raise MalformedError("tRNS too short for rgb")
        r = (trns_raw[0] << 8) | trns_raw[1]
        g = (trns_raw[2] << 8) | trns_raw[3]
        b = (trns_raw[4] << 8) | trns_raw[5]
        return (r, g, b)
    # ct 4/6 already have alpha; tRNS is invalid there but ignore safely
    return None


# --------------------------------------------------------------------------
# encode
# --------------------------------------------------------------------------

def _encode_png_raw(width, height, pixel_format, data, limits=_core.DEFAULT, level=6,
                    homeostasis=None):
    need_organism(homeostasis, "_encode_png_raw")   # internal layer, organism must be threaded
    try:
        return _encode_png_inner(width, height, pixel_format, data, limits, level,
                                 homeostasis=homeostasis)
    except (struct.error, IndexError) as e:
        raise DecodeError(f"encode failed ({type(e).__name__}: {e})") from e


def _compress_frame(width, height, pixel_format, data, limits, level, homeostasis=None):
    """Validate + filter + zlib-compress one frame's pixels into IDAT/fdAT-ready
    bytes. Returns (color_type, bit_depth, compressed). Shared by the still-PNG
    encoder and the APNG encoder so both filter and compress identically."""
    nfd = _core.pixel_formats().get(pixel_format)
    if nfd is None:
        raise UnsupportedError(f"unknown pixel format {pixel_format!r}")
    if nfd["kind"] == "float":
        raise UnsupportedError(
            f"PNG cannot carry float formats ({pixel_format}); convert to gray16/bgra16 first")
    if width <= 0 or height <= 0:
        raise DecodeError(f"non-positive dimensions {width}x{height}")
    _core.check_geometry(width, height, limits)
    _core.validate_buffer(width, height, pixel_format, data)

    channels = nfd["channels"]
    bits = nfd["bits"]
    alpha = channels == 4
    color_type = 0 if channels == 1 else (6 if alpha else 2)   # 0=grey 2=rgb 6=rgba
    bit_depth = 16 if bits == 16 else 8

    stride = width * channels * (bit_depth // 8)
    # A second, independent layer behind check_geometry above: an organism that
    # flinches at the whole job by crude size BEFORE doing it (the encode size is
    # known up front, unlike a decode stream), and holds the filter buffer as
    # cortisol. If the dimension wall is ever weakened elsewhere, the budget still
    # burns out here -- defence in depth, charged ahead.
    h = homeostasis if homeostasis is not None else _core.Homeostasis(limits)
    # net-zero: the filter buffer is transient scratch, freed after
    # zlib.compress; release its cortisol on scope exit so a shared organism does not
    # accumulate one filter buffer per encoded frame. Covers the error path.
    with h.scope():
        h.stress(1 + (height * stride) // 64)   # the whole filter pass, coarse
        raw = h.alloc_bytes(height * (1 + stride))
        mv = memoryview(data)
        if bit_depth == 8:
            _encode_rows_8(mv, width, height, channels, alpha, raw, stride)
        else:
            _encode_rows_16(mv, width, height, channels, alpha, raw, stride)
        h.charge(len(raw))              # bytes(raw) below is a second full copy
        compressed = zlib.compress(bytes(raw), level)
    return color_type, bit_depth, compressed


def _encode_png_inner(width, height, pixel_format, data, limits, level, homeostasis=None):
    need_organism(homeostasis, "_encode_png_inner")   # internal layer, organism must be threaded
    color_type, bit_depth, compressed = _compress_frame(
        width, height, pixel_format, data, limits, level, homeostasis=homeostasis)

    parts = [PNG_SIG]
    ihdr = struct.pack(">IIBBBBB", width, height, bit_depth, color_type, 0, 0, 0)
    parts.append(_chunk(b"IHDR", ihdr))
    parts.append(_chunk(b"IDAT", compressed))
    parts.append(_chunk(b"IEND", b""))
    return b"".join(parts)


def _encode_rows_8(mv, width, height, channels, alpha, raw, stride):
    # internal BGR(A) -> PNG RGB(A); filter 0 (None) per row
    o = 0
    if channels == 1:                       # grayscale: straight copy
        for y in range(height):
            raw[o] = 0
            o += 1
            base = y * width
            raw[o:o + width] = bytes(mv[base:base + width])
            o += width
        return
    for y in range(height):
        raw[o] = 0
        o += 1
        base = y * width * channels
        if alpha:
            for x in range(width):
                p = base + x * 4
                raw[o] = mv[p + 2]      # R
                raw[o + 1] = mv[p + 1]  # G
                raw[o + 2] = mv[p]      # B
                raw[o + 3] = mv[p + 3]  # A
                o += 4
        else:
            for x in range(width):
                p = base + x * 3
                raw[o] = mv[p + 2]
                raw[o + 1] = mv[p + 1]
                raw[o + 2] = mv[p]
                o += 3


def _encode_rows_16(mv, width, height, channels, alpha, raw, stride):
    # internal little-endian 16-bit BGR(A) -> PNG big-endian RGB(A)
    o = 0
    if channels == 1:                       # gray16: LE -> BE, one channel
        for y in range(height):
            raw[o] = 0
            o += 1
            base = y * width * 2
            for x in range(width):
                p = base + x * 2
                raw[o] = mv[p + 1]          # high byte first (big-endian)
                raw[o + 1] = mv[p]
                o += 2
        return
    for y in range(height):
        raw[o] = 0
        o += 1
        base = y * width * channels * 2
        if alpha:
            for x in range(width):
                p = base + x * 8
                # R (samples 2), G (1), B (0), A (3); each LE -> BE
                raw[o] = mv[p + 5]; raw[o + 1] = mv[p + 4]      # R
                raw[o + 2] = mv[p + 3]; raw[o + 3] = mv[p + 2]  # G
                raw[o + 4] = mv[p + 1]; raw[o + 5] = mv[p]      # B
                raw[o + 6] = mv[p + 7]; raw[o + 7] = mv[p + 6]  # A
                o += 8
        else:
            for x in range(width):
                p = base + x * 6
                raw[o] = mv[p + 5]; raw[o + 1] = mv[p + 4]      # R
                raw[o + 2] = mv[p + 3]; raw[o + 3] = mv[p + 2]  # G
                raw[o + 4] = mv[p + 1]; raw[o + 5] = mv[p]      # B
                o += 6


def _chunk(ctype, payload):
    body = ctype + payload
    crc = zlib.crc32(body) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + body + struct.pack(">I", crc)


class PngDecoder(_core.Decoder):
    """Still PNG. (Animated PNGs are claimed first by ApngDecoder in the registry.)"""
    fmt = "png"

    @classmethod
    def sniff(cls, data):
        return sniff_png(data)

    def probe(self, data, limits, org=None):
        org = armed(org, limits)   # the task's organism, born only if none
        org.stress(1)              # being asked costs
        return probe_png(data, limits, org)

    def decode_raw(self, data, limits, want_format, org, scale=1, gamma="off"):
        return _decode_png_raw(data, limits, want_format, org)


class PngEncoder(_core.Encoder):
    """Still PNG. (A multi-frame Animation is encoded by ApngEncoder.)"""
    fmt = "png"

    def encode(self, image, limits=_core.DEFAULT, level=6, homeostasis=None):
        need_organism(homeostasis, "PngEncoder.encode")   # internal layer, organism must be threaded
        fr = image.frames[0] if hasattr(image, "frames") else image
        return _encode_png_raw(fr.width, fr.height, fr.pixel_format, fr.data,
                               limits, level, homeostasis=homeostasis)
