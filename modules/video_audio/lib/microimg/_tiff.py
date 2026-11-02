# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""TIFF (baseline) decoder. Pure stdlib.

Scope: both byte orders (II/MM); compression none(1) / LZW(5) / PackBits(32773);
photometric WhiteIsZero(0)/BlackIsZero(1) grayscale, RGB(2), palette(3); bits 1 or
8; SamplesPerPixel 1/3/4; chunky (planar=1); strip-based (not tiled). Anything
outside that -> UnsupportedError (recognised but declined), never a crash.

Vegetative:
 * only the first IFD is read (the chain is never walked, so it cannot loop); its
   entry count is charged as stress before the entries are read;
 * every offset (IFD, strip, colour map) is bounds-checked -- nothing trusted;
 * the declared size is feared and the output buffer is cortisol before it is
   allocated; the output buffer is FIXED, and
   LZW/PackBits decode into a per-strip expected size, so a short compressed strip
   cannot expand past the buffer;
 * decode work is charged per emitted row / output byte (serotonin).
"""
from ._core import (
    armed, need_organism,
    Homeostasis, MalformedError, UnsupportedError, DEFAULT, Decoder,
    check_geometry, check_output_bytes, output_bytes, bytes_per_pixel,
    _convert_raw,
)

# Point for declared_fear (pixels in one declared image). TIFF: large-format scans / maps ~200 Mpx heavy-honest; x10 -> 2e9.
_TIFF_DECLARED_POINT = 2_000_000_000

_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
# points, feared past -- no walls (the data behind both counts is checked to be
# physically present in the file, `_need`, so they are already bounded by the input):
_IFD_ENTRIES_POINT = 5_000         # IFD entries: honest tens, heavy ~500 -> x10
_TAG_VALUES_POINT = 10_000_000     # values in one tag: a huge strip table ~1M -> x10
_VALUE_BYTES = 32                  # one Python int in the values list (cortisol)


class TiffDecoder(Decoder):
    fmt = "tiff"

    @classmethod
    def sniff(cls, data):
        if len(data) < 8:
            return False
        if data[:2] == b"II":
            magic = data[2] | (data[3] << 8)
        elif data[:2] == b"MM":
            magic = (data[2] << 8) | data[3]
        else:
            return False
        return magic == 42

    # ---- byte-order-aware readers (le set during parse) -----------------
    @staticmethod
    def _u16(d, o, le):
        return (d[o] | (d[o + 1] << 8)) if le else ((d[o] << 8) | d[o + 1])

    @staticmethod
    def _u32(d, o, le):
        if le:
            return d[o] | (d[o + 1] << 8) | (d[o + 2] << 16) | (d[o + 3] << 24)
        return (d[o] << 24) | (d[o + 1] << 16) | (d[o + 2] << 8) | d[o + 3]

    @staticmethod
    def _need(data, upto, what):
        if upto > len(data) or upto < 0:
            raise MalformedError("TIFF truncated/bad offset (%s needs %d, have %d)"
                                 % (what, upto, len(data)))

    # ---- IFD parsing ----------------------------------------------------
    def _entry_values(self, data, eoff, le, org):
        typ = self._u16(data, eoff + 2, le)
        count = self._u32(data, eoff + 4, le)
        tsize = _TYPE_SIZE.get(typ, 0)
        if tsize == 0 or count == 0:
            return []
        total = tsize * count
        voff = eoff + 8 if total <= 4 else self._u32(data, eoff + 8, le)
        self._need(data, voff + total, "tag values")  # fact: the values are really there
        # the values become a Python list of ints -- up to 32x the bytes they came
        # from: fear the count and charge the list's memory BEFORE building it
        org.strangeness(count, _TAG_VALUES_POINT)
        org.stress(1 + count // 64)
        org.charge(count * _VALUE_BYTES)
        org.stress(1 + count)
        vals = []
        for i in range(count):
            o = voff + i * tsize
            if typ in (1, 6, 7, 2):
                vals.append(data[o])
            elif typ in (3, 8):
                vals.append(self._u16(data, o, le))
            elif typ in (4, 9, 11):
                vals.append(self._u32(data, o, le))
            elif typ in (5, 10):
                vals.append((self._u32(data, o, le), self._u32(data, o + 4, le)))
            else:
                vals.append(0)
        return vals

    def _read_ifd(self, data, off, le, org):
        self._need(data, off + 2, "IFD count")
        n = self._u16(data, off, le)
        self._need(data, off + 2 + n * 12 + 4, "IFD entries")   # fact first
        org.strangeness(n, _IFD_ENTRIES_POINT)
        org.stress(1 + n)
        tags = {}
        for i in range(n):
            eoff = off + 2 + i * 12
            tag = self._u16(data, eoff, le)
            tags[tag] = self._entry_values(data, eoff, le, org)
        next_off = self._u32(data, off + 2 + n * 12, le)
        return tags, next_off

    def _first_ifd(self, data, org):
        le = data[:2] == b"II"
        self._need(data, 8, "TIFF header")
        off = self._u32(data, 4, le)
        # only the first image is decoded; the rest of the IFD chain is never walked
        if not off:
            raise MalformedError("TIFF: no valid IFD")
        tags, _nxt = self._read_ifd(data, off, le, org)
        return le, tags

    # ---- decompression --------------------------------------------------
    @staticmethod
    def _packbits(src, expected, org):
        out = bytearray()
        i = 0
        n = len(src)
        while len(out) < expected and i < n:
            h = src[i]; i += 1
            if h < 128:                                # copy h+1 literal bytes
                cnt = h + 1
                if i + cnt > n:
                    cnt = n - i
                out += src[i:i + cnt]; i += cnt
                org.stress(1 + cnt)
            elif h > 128:                              # repeat next byte 257-h times
                cnt = 257 - h
                if i >= n:
                    break
                out += bytes([src[i]]) * cnt; i += 1
                org.stress(1 + cnt)
            # h == 128: no-op
        return out[:expected]

    @staticmethod
    def _lzw(src, expected, org):
        """TIFF LZW: MSB-first, clear=256, eoi=257, 9..12-bit codes, early change."""
        out = bytearray()
        n = len(src)
        bitpos = 0
        CLEAR, EOI = 256, 257

        def read_code(width):
            nonlocal bitpos
            code = 0
            for _ in range(width):
                byte_i = bitpos >> 3
                if byte_i >= n:
                    return EOI
                bit = (src[byte_i] >> (7 - (bitpos & 7))) & 1
                code = (code << 1) | bit
                bitpos += 1
            return code

        table = None
        width = 9
        prev = None
        while len(out) < expected:
            code = read_code(width)
            if code == EOI:
                break
            if code == CLEAR:
                table = [bytes([i]) for i in range(256)] + [b"", b""]
                width = 9
                prev = None
                continue
            if table is None:                          # data must start with CLEAR
                table = [bytes([i]) for i in range(256)] + [b"", b""]
            if code < len(table):
                entry = table[code]
            elif code == len(table) and prev is not None:
                entry = prev + prev[:1]
            else:
                raise MalformedError("TIFF LZW: bad code")
            out += entry
            org.stress(1 + len(entry))
            if prev is not None:
                table.append(prev + entry[:1])
            prev = entry
            # early change: widen one code before the table fills
            if len(table) + 1 >= (1 << width) and width < 12:
                width += 1
        return out[:expected]

    def _decompress_strip(self, data, off, bytecount, compression, expected, org):
        self._need(data, off + bytecount, "strip data")
        raw = data[off:off + bytecount]
        if compression == 1:
            return raw[:expected]
        if compression == 32773:
            return self._packbits(raw, expected, org)
        if compression == 5:
            return self._lzw(raw, expected, org)
        raise UnsupportedError("TIFF: unsupported compression %d" % compression)

    @staticmethod
    def _apply_predictor(buf, rowbytes, rows, spp, bits):
        if bits != 8:
            raise UnsupportedError("TIFF: horizontal predictor needs 8-bit samples")
        for r in range(rows):
            base = r * rowbytes
            for x in range(spp, rowbytes):
                buf[base + x] = (buf[base + x] + buf[base + x - spp]) & 0xFF

    # ---- public contract ------------------------------------------------
    def _fields(self, tags):
        def one(tag, default=None):
            v = tags.get(tag)
            if v is None:
                return default
            return v[0] if len(v) == 1 else v
        w = one(256); h = one(257)
        bits = tags.get(258, [1])
        bits = bits if isinstance(bits, list) else [bits]
        compression = one(259, 1)
        photometric = one(262, None)
        spp = one(277, 1)
        rps = one(278, h if h else 0)
        strip_offsets = tags.get(273)
        strip_counts = tags.get(279)
        colormap = tags.get(320)
        predictor = one(317, 1)
        planar = one(284, 1)
        tiled = 322 in tags or 323 in tags
        return dict(w=w, h=h, bits=bits, compression=compression,
                    photometric=photometric, spp=spp, rps=rps,
                    strip_offsets=strip_offsets, strip_counts=strip_counts,
                    colormap=colormap, predictor=predictor, planar=planar,
                    tiled=tiled)

    def _out_format(self, f):
        pm = f["photometric"]; spp = f["spp"]
        if pm in (0, 1) and spp == 1:
            return "gray8"
        if pm == 3 and spp == 1:                       # palette
            return "bgr8"
        if pm == 2 and spp == 3:
            return "bgr8"
        if pm == 2 and spp == 4:
            return "bgra8"
        raise UnsupportedError("TIFF: unsupported photometric=%r spp=%d" % (pm, spp))

    def decode_raw(self, data, limits=DEFAULT, want_format=None, org=None,
                   scale=1, gamma="off"):
        org = org if org is not None else Homeostasis(limits)
        org.stress(1)
        le, tags = self._first_ifd(data, org)
        f = self._fields(tags)
        w, h = f["w"], f["h"]
        if not (isinstance(w, int) and isinstance(h, int)):
            raise MalformedError("TIFF: missing width/height")
        if f["tiled"]:
            raise UnsupportedError("TIFF: tiled images not supported")
        if f["planar"] != 1:
            raise UnsupportedError("TIFF: planar configuration not supported")
        bits = f["bits"]
        b0 = bits[0] if bits else 8
        if any(b != b0 for b in bits):
            raise UnsupportedError("TIFF: mixed bits-per-sample not supported")
        if b0 not in (1, 8):
            raise UnsupportedError("TIFF: only 1- or 8-bit samples supported")
        if f["strip_offsets"] is None or f["strip_counts"] is None:
            raise UnsupportedError("TIFF: missing strip offsets/counts")

        # fear the DECLARED size before it is allocated; check_geometry after
        # it only rejects non-positive sides.
        org.declared_fear(w, h, _TIFF_DECLARED_POINT)
        check_geometry(w, h, limits)
        out_fmt = self._out_format(f)
        check_output_bytes(w, h, out_fmt, limits)
        out_bpp = bytes_per_pixel(out_fmt)
        out = org.alloc_bytes(output_bytes(w, h, out_fmt))

        offsets = f["strip_offsets"]
        counts = f["strip_counts"]
        offsets = offsets if isinstance(offsets, list) else [offsets]
        counts = counts if isinstance(counts, list) else [counts]
        if len(offsets) != len(counts):
            raise MalformedError("TIFF: strip offset/count mismatch")
        rps = f["rps"] or h
        rowbytes = (w * f["spp"] * b0 + 7) // 8
        pal = self._palette(f["colormap"]) if f["photometric"] == 3 else None
        white_zero = f["photometric"] == 0

        row = 0
        for si in range(len(offsets)):
            if row >= h:
                break
            rows_in = min(rps, h - row)
            expected = rowbytes * rows_in
            buf = self._decompress_strip(data, offsets[si], counts[si],
                                         f["compression"], expected, org)
            if len(buf) < expected:
                buf = buf + bytes(expected - len(buf))
            buf = bytearray(buf)
            if f["predictor"] == 2:
                self._apply_predictor(buf, rowbytes, rows_in, f["spp"], b0)
            for rr in range(rows_in):
                org.stress(1 + w)
                self._emit_row(buf, rr * rowbytes, out, (row + rr) * w * out_bpp,
                               w, b0, f["spp"], f["photometric"], pal,
                               white_zero, out_bpp)
            row += rows_in

        if want_format and want_format != out_fmt:
            _, _, out_fmt, out = _convert_raw((w, h, out_fmt, bytes(out)), want_format, org)
        return w, h, out_fmt, bytes(out)

    @staticmethod
    def _palette(cmap):
        if not cmap or not isinstance(cmap, list):
            raise MalformedError("TIFF: palette image without ColorMap")
        n = len(cmap) // 3                             # R[n] G[n] B[n], 16-bit each
        pal = []
        for i in range(n):
            r = cmap[i] >> 8
            g = cmap[n + i] >> 8
            b = cmap[2 * n + i] >> 8
            pal.append((b, g, r))
        return pal

    def _emit_row(self, buf, src, out, dst, w, bits, spp, pm, pal, white_zero, out_bpp):
        if bits == 1:                                  # bilevel grayscale
            for x in range(w):
                byte = buf[src + (x >> 3)]
                bit = (byte >> (7 - (x & 7))) & 1
                v = (0 if bit else 255) if white_zero else (255 if bit else 0)
                out[dst + x] = v
            return
        if pm in (0, 1) and spp == 1:                  # 8-bit grayscale
            if white_zero:
                for x in range(w):
                    out[dst + x] = 255 - buf[src + x]
            else:
                out[dst:dst + w] = buf[src:src + w]
            return
        if pm == 3:                                    # palette -> bgr8
            npal = len(pal)
            for x in range(w):
                idx = buf[src + x]
                bb, gg, rr = pal[idx] if idx < npal else (0, 0, 0)
                d = dst + x * out_bpp
                out[d] = bb; out[d + 1] = gg; out[d + 2] = rr
            return
        if pm == 2 and spp == 3:                       # RGB -> BGR
            for x in range(w):
                s = src + x * 3
                d = dst + x * out_bpp
                out[d] = buf[s + 2]; out[d + 1] = buf[s + 1]; out[d + 2] = buf[s]
            return
        # RGBA -> BGRA
        for x in range(w):
            s = src + x * 4
            d = dst + x * 4
            out[d] = buf[s + 2]; out[d + 1] = buf[s + 1]
            out[d + 2] = buf[s]; out[d + 3] = buf[s + 3]

    def probe(self, data, limits=DEFAULT, org=None):
        org = armed(org, limits)   # the task's organism, born only if none
        org.stress(1)              # being asked costs
        with org.scope():          # the tag value lists live only for this probe
            le, tags = self._first_ifd(data, org)
            f = self._fields(tags)
        native = self._out_format(f)
        ch = {"gray8": 1, "bgr8": 3, "bgra8": 4}[native]
        w = f["w"] if isinstance(f["w"], int) else 0
        h = f["h"] if isinstance(f["h"], int) else 0
        comp = {1: "none", 5: "lzw", 32773: "packbits"}.get(f["compression"], "other")
        return {
            "format": "tiff",
            "width": w,
            "height": h,
            "bit_depth": f["bits"][0] if f["bits"] else 8,
            "channels": ch,
            "has_alpha": native == "bgra8",
            "compression": comp,
            "photometric": f["photometric"],
            "byte_order": "little" if le else "big",
            "declared_pixels": w * h,
            "native_format": native,
            "native_output_bytes": w * h * ch,
            "trailing_bytes": 0,
        }
