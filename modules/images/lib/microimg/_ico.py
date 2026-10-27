# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ICO / CUR (Windows icon / cursor) decoder. Pure stdlib.

A container: a 6-byte ICONDIR, then N 16-byte directory entries, each pointing at an
image that is EITHER a PNG (Vista+ icons) or a DIB. We pick the largest image and
decode it with the existing PngDecoder / DibDecoder under the SAME organism.

The DIB-in-ICO quirk: its BITMAPINFOHEADER stores DOUBLE the real height (colour
XOR bitmap + 1-bit AND transparency mask). We patch the height, decode the colour
part, then apply the trailing AND mask as alpha (result is bgra8).

Vegetative: entry count + every offset/size are bounds-checked; the embedded image
decode runs under this task's organism so a bomb inside the icon is
charged here; a malformed sub-image is a MalformedError, an organism panic propagates.
"""
from ._core import (
    armed, need_organism,
    Homeostasis, MalformedError, UnsupportedError, DEFAULT, Decoder,
    check_geometry, _convert_raw,
)
from . import _png
from . import _bmp

# Point for declared_fear (pixels in one declared image). ICO: one icon entry is at most 1024^2 ~ 1 Mpx heavy-honest; x10 -> 1e7.
_ICO_DECLARED_POINT = 10_000_000

_PNG_SIG = b"\x89PNG\r\n\x1a\n"


class IcoDecoder(Decoder):
    fmt = "ico"

    @classmethod
    def sniff(cls, data):
        return (len(data) >= 6 and data[0] == 0 and data[1] == 0
                and data[2] in (1, 2) and data[3] == 0
                and (data[4] | (data[5] << 8)) >= 1)

    @staticmethod
    def _u16(d, o):
        return d[o] | (d[o + 1] << 8)

    @staticmethod
    def _u32(d, o):
        return d[o] | (d[o + 1] << 8) | (d[o + 2] << 16) | (d[o + 3] << 24)

    @staticmethod
    def _i32(d, o):
        v = d[o] | (d[o + 1] << 8) | (d[o + 2] << 16) | (d[o + 3] << 24)
        return v - 0x100000000 if v & 0x80000000 else v

    def _entries(self, data, org):
        count = self._u16(data, 4)
        if count < 1:
            raise MalformedError("ICO: no images")
        if 6 + count * 16 > len(data):
            raise MalformedError("ICO: directory past end")
        org.stress(1 + count)
        out = []
        for i in range(count):
            eo = 6 + i * 16
            w = data[eo] or 256
            h = data[eo + 1] or 256
            size = self._u32(data, eo + 8)
            off = self._u32(data, eo + 12)
            out.append((w, h, size, off))
        return out

    def decode_raw(self, data, limits=DEFAULT, want_format=None, org=None,
                   scale=1, gamma="off"):
        org = org if org is not None else Homeostasis(limits)
        org.stress(1)
        if not self.sniff(data):
            raise MalformedError("not an ICO/CUR")
        entries = self._entries(data, org)
        w, h, size, off = max(entries, key=lambda e: e[0] * e[1])
        if off < 6 or size < 1 or off + size > len(data):
            raise MalformedError("ICO: image offset/size out of range")
        blob = bytes(data[off:off + size])
        if blob[:8] == _PNG_SIG:
            return _png.PngDecoder().decode_raw(blob, limits, want_format, org)
        w, h, pf, buf = self._decode_dib_icon(blob, limits, org)
        if want_format and want_format != pf:
            _, _, pf, buf = _convert_raw((w, h, pf, buf), want_format, org)
        return w, h, pf, buf

    def _decode_dib_icon(self, blob, limits, org):
        if len(blob) < 40:
            raise MalformedError("ICO: DIB header truncated")
        width = self._i32(blob, 4)
        h2 = self._i32(blob, 8)
        top_down = h2 < 0
        real_h = abs(h2) // 2
        if width <= 0 or real_h <= 0:
            raise MalformedError("ICO: bad DIB dimensions")
        # fear the DECLARED size before it is allocated; check_geometry after
        # it only rejects non-positive sides.
        org.declared_fear(width, real_h, _ICO_DECLARED_POINT)
        check_geometry(width, real_h, limits)
        # patch biHeight to the real (single) height, then decode the colour part
        patched = bytearray(blob)
        patched[8:12] = (real_h if not top_down else -real_h).to_bytes(4, "little", signed=True)
        cw, ch, pf, cbuf = _bmp.DibDecoder().decode_raw(bytes(patched), limits, "bgra8", org)

        out = bytearray(cbuf)
        # apply the trailing 1-bit AND mask (bottom-up rows) as alpha
        mask_rowbytes = ((width + 31) // 32) * 4
        mask_size = mask_rowbytes * real_h
        mask_off = len(blob) - mask_size
        if mask_off >= 40 and mask_size > 0:
            for y in range(ch):
                org.stress(1 + cw)
                frow = (real_h - 1 - y) if not top_down else y
                mrow = mask_off + frow * mask_rowbytes
                for x in range(cw):
                    if mrow + (x >> 3) < len(blob):
                        bit = (blob[mrow + (x >> 3)] >> (7 - (x & 7))) & 1
                        if bit:
                            out[(y * cw + x) * 4 + 3] = 0
        return cw, ch, "bgra8", bytes(out)

    def probe(self, data, limits=DEFAULT, org=None):
        org = armed(org, limits)   # the task's organism, born only if none
        org.stress(1)              # being asked costs
        entries = self._entries(data, org)
        w, h, size, off = max(entries, key=lambda e: e[0] * e[1])
        kind = "cur" if data[2] == 2 else "ico"
        return {
            "format": kind, "width": w, "height": h,
            "channels": 4, "has_alpha": True, "image_count": len(entries),
            "declared_pixels": w * h, "native_format": "bgra8",
            "native_output_bytes": w * h * 4, "trailing_bytes": 0,
        }
