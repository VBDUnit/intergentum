# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""PCX (ZSoft Paintbrush) decoder. Pure stdlib.

128-byte header, then RLE-compressed scanlines. Supported: 8bpp x1 (256-colour
palette at end / grayscale), 8bpp x3 (24-bit RGB, planar RGB scanlines), 4bpp x1
(16-colour EGA), 1bpp x1 (monochrome). Multi-plane EGA (1x4) and other exotic
combos -> UnsupportedError.

Vegetative: RLE decodes into a FIXED row_bytes*height buffer, the size the header
declared (a run past the end has nowhere to go, so a short stream cannot expand);
charged per run; the declared size is feared and the buffer is cortisol before
allocation.
"""
from ._core import (
    armed, need_organism,
    Homeostasis, MalformedError, UnsupportedError, DEFAULT, Decoder,
    check_geometry, check_output_bytes, output_bytes, bytes_per_pixel, _convert_raw,
)

# Point for declared_fear (pixels in one declared image). PCX: legacy scans ~50 Mpx heavy-honest; x10 -> 5e8.
_PCX_DECLARED_POINT = 500_000_000


class PcxDecoder(Decoder):
    fmt = "pcx"

    @classmethod
    def sniff(cls, data):
        return (len(data) >= 128 and data[0] == 0x0A and data[1] in (0, 2, 3, 4, 5)
                and data[2] in (0, 1) and data[3] in (1, 2, 4, 8))

    @staticmethod
    def _u16(d, o):
        return d[o] | (d[o + 1] << 8)

    def _header(self, data):
        if len(data) < 128:
            raise MalformedError("PCX: header truncated")
        bpp = data[3]
        xmin = self._u16(data, 4); ymin = self._u16(data, 6)
        xmax = self._u16(data, 8); ymax = self._u16(data, 10)
        nplanes = data[65]
        bytes_per_line = self._u16(data, 66)
        w = xmax - xmin + 1
        h = ymax - ymin + 1
        if w <= 0 or h <= 0:
            raise MalformedError("PCX: bad dimensions")
        return bpp, nplanes, bytes_per_line, w, h

    def _decode_rle(self, data, start, total, org):
        out = org.alloc_bytes(total)
        p = start
        n = len(data)
        o = 0
        while o < total:
            if p >= n:
                raise MalformedError("PCX: RLE data ended early")
            b = data[p]; p += 1
            if (b & 0xC0) == 0xC0:
                cnt = b & 0x3F
                if p >= n:
                    raise MalformedError("PCX: RLE run without value")
                val = data[p]; p += 1
                if o + cnt > total:
                    cnt = total - o
                org.stress(1 + cnt)
                for _ in range(cnt):
                    out[o] = val; o += 1
            else:
                out[o] = b; o += 1
        return out

    def decode_raw(self, data, limits=DEFAULT, want_format=None, org=None,
                   scale=1, gamma="off"):
        org = org if org is not None else Homeostasis(limits)
        org.stress(1)
        bpp, nplanes, bpl, w, h = self._header(data)
        # fear the DECLARED size before it is allocated; check_geometry after
        # it only rejects non-positive sides.
        org.declared_fear(w, h, _PCX_DECLARED_POINT)
        check_geometry(w, h, limits)

        if bpp == 8 and nplanes == 3:
            out_fmt = "bgr8"
        elif nplanes == 1 and bpp in (1, 4, 8):
            out_fmt = "bgr8" if bpp in (4, 8) else "gray8"
        else:
            raise UnsupportedError("PCX: unsupported bpp=%d planes=%d" % (bpp, nplanes))

        check_output_bytes(w, h, out_fmt, limits)
        out_bpp = bytes_per_pixel(out_fmt)
        out = org.alloc_bytes(output_bytes(w, h, out_fmt))

        row_bytes = bpl * nplanes
        raw = self._decode_rle(data, 128, row_bytes * h, org)

        pal256 = None
        if bpp == 8 and nplanes == 1 and len(data) >= 769 and data[-769] == 0x0C:
            pal256 = data[-768:]
        ega = data[16:64]                       # 16-colour EGA palette (RGB triples)

        for y in range(h):
            org.stress(1 + w)
            base = y * row_bytes
            drow = y * w * out_bpp
            if bpp == 8 and nplanes == 3:
                rp = base; gp = base + bpl; bp = base + 2 * bpl
                for x in range(w):
                    d = drow + x * 3
                    out[d] = raw[bp + x]; out[d + 1] = raw[gp + x]; out[d + 2] = raw[rp + x]
            elif bpp == 8:                      # palette or grayscale
                for x in range(w):
                    idx = raw[base + x]
                    if pal256 is not None:
                        c = idx * 3
                        d = drow + x * 3
                        out[d] = pal256[c + 2]; out[d + 1] = pal256[c + 1]; out[d + 2] = pal256[c]
                    else:
                        out[drow + x] = idx     # gray8
            elif bpp == 4:                      # 16-colour EGA, 2 px per byte
                for x in range(w):
                    byte = raw[base + (x >> 1)]
                    idx = (byte >> 4) if (x & 1) == 0 else (byte & 0xF)
                    c = idx * 3
                    d = drow + x * 3
                    out[d] = ega[c + 2]; out[d + 1] = ega[c + 1]; out[d + 2] = ega[c]
            else:                               # 1bpp monochrome -> gray8
                for x in range(w):
                    bit = (raw[base + (x >> 3)] >> (7 - (x & 7))) & 1
                    out[drow + x] = 255 if bit else 0

        if want_format and want_format != out_fmt:
            _, _, out_fmt, out = _convert_raw((w, h, out_fmt, bytes(out)), want_format, org)
        return w, h, out_fmt, bytes(out)

    def probe(self, data, limits=DEFAULT, org=None):
        org = armed(org, limits)   # the task's organism, born only if none
        org.stress(1)              # being asked costs
        bpp, nplanes, bpl, w, h = self._header(data)
        if bpp == 8 and nplanes == 3:
            native = "bgr8"
        elif nplanes == 1 and bpp in (4, 8):
            native = "bgr8"
        else:
            native = "gray8"
        ch = bytes_per_pixel(native)
        return {
            "format": "pcx", "width": w, "height": h,
            "bit_depth": bpp, "planes": nplanes, "channels": ch,
            "compression": "rle" if data[2] == 1 else "none",
            "declared_pixels": w * h, "native_format": native,
            "native_output_bytes": w * h * ch, "trailing_bytes": 0,
        }
