# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""QOI (Quite OK Image) decoder. Pure stdlib.

Tiny format: a 14-byte header then a stream of 8 one/multi-byte chunk types
(RGB, RGBA, INDEX into a 64-entry running array, small DIFF, LUMA, and RUN).
Output is bgr8 (3-channel source) or bgra8 (4-channel).

Vegetative: the output buffer is a FIXED w*h*bpp, so no chunk
can grow it past the image; a RUN is clamped to the pixels left; work is charged per
output row (coarse); the declared size is feared before allocation.
"""
from ._core import (
    armed, need_organism,
    Homeostasis, MalformedError, UnsupportedError, DEFAULT, Decoder,
    check_geometry, check_output_bytes, output_bytes, bytes_per_pixel, _convert_raw,
)

# Point for declared_fear (pixels in one declared image). QOI: large lossless frames/renders ~50 Mpx heavy-honest; x10 -> 5e8.
_QOI_DECLARED_POINT = 500_000_000


class QoiDecoder(Decoder):
    fmt = "qoi"

    @classmethod
    def sniff(cls, data):
        return len(data) >= 14 and data[:4] == b"qoif"

    def _header(self, data):
        if len(data) < 14:
            raise MalformedError("QOI: header truncated")
        w = int.from_bytes(data[4:8], "big")
        h = int.from_bytes(data[8:12], "big")
        channels = data[12]
        if channels not in (3, 4):
            raise UnsupportedError("QOI: channels must be 3 or 4")
        return w, h, channels

    @staticmethod
    def _put(out, bpp, i, r, g, b, a):
        d = i * bpp
        out[d] = b; out[d + 1] = g; out[d + 2] = r
        if bpp == 4:
            out[d + 3] = a

    def decode_raw(self, data, limits=DEFAULT, want_format=None, org=None,
                   scale=1, gamma="off"):
        org = org if org is not None else Homeostasis(limits)
        org.stress(1)
        w, h, channels = self._header(data)
        # fear the DECLARED size before it is allocated; check_geometry after
        # it only rejects non-positive sides.
        org.declared_fear(w, h, _QOI_DECLARED_POINT)
        check_geometry(w, h, limits)
        out_fmt = "bgra8" if channels == 4 else "bgr8"
        check_output_bytes(w, h, out_fmt, limits)
        bpp = bytes_per_pixel(out_fmt)
        out = org.alloc_bytes(output_bytes(w, h, out_fmt))

        total = w * h
        index = [(0, 0, 0, 0)] * 64
        r, g, b, a = 0, 0, 0, 255
        p = 14
        n = len(data)
        i = 0
        next_charge = 0
        while i < total:
            if i >= next_charge:
                org.stress(1 + w)                       # coarse per-row charge
                next_charge += w if w > 0 else 1
            if p >= n:
                raise MalformedError("QOI: chunk stream ended early")
            byte = data[p]; p += 1
            if byte == 0xFE:                            # QOI_OP_RGB
                if p + 3 > n:
                    raise MalformedError("QOI: truncated RGB")
                r, g, b = data[p], data[p + 1], data[p + 2]; p += 3
            elif byte == 0xFF:                          # QOI_OP_RGBA
                if p + 4 > n:
                    raise MalformedError("QOI: truncated RGBA")
                r, g, b, a = data[p], data[p + 1], data[p + 2], data[p + 3]; p += 4
            else:
                tag = byte & 0xC0
                if tag == 0x00:                         # QOI_OP_INDEX
                    r, g, b, a = index[byte & 0x3F]
                elif tag == 0x40:                       # QOI_OP_DIFF
                    r = (r + ((byte >> 4) & 3) - 2) & 0xFF
                    g = (g + ((byte >> 2) & 3) - 2) & 0xFF
                    b = (b + (byte & 3) - 2) & 0xFF
                elif tag == 0x80:                       # QOI_OP_LUMA
                    if p >= n:
                        raise MalformedError("QOI: truncated LUMA")
                    b2 = data[p]; p += 1
                    dg = (byte & 0x3F) - 32
                    r = (r + dg + ((b2 >> 4) & 0xF) - 8) & 0xFF
                    g = (g + dg) & 0xFF
                    b = (b + dg + (b2 & 0xF) - 8) & 0xFF
                else:                                   # QOI_OP_RUN
                    run = (byte & 0x3F) + 1
                    if i + run > total:
                        run = total - i
                    for _ in range(run):
                        self._put(out, bpp, i, r, g, b, a); i += 1
                    continue
            index[(r * 3 + g * 5 + b * 7 + a * 11) % 64] = (r, g, b, a)
            self._put(out, bpp, i, r, g, b, a); i += 1

        if want_format and want_format != out_fmt:
            _, _, out_fmt, out = _convert_raw((w, h, out_fmt, bytes(out)), want_format, org)
        return w, h, out_fmt, bytes(out)

    def probe(self, data, limits=DEFAULT, org=None):
        org = armed(org, limits)   # the task's organism, born only if none
        org.stress(1)              # being asked costs
        w, h, channels = self._header(data)
        native = "bgra8" if channels == 4 else "bgr8"
        return {
            "format": "qoi", "width": w, "height": h,
            "channels": channels, "has_alpha": channels == 4,
            "bit_depth": 8, "colorspace": data[13] if len(data) > 13 else 0,
            "declared_pixels": w * h, "native_format": native,
            "native_output_bytes": w * h * channels, "trailing_bytes": 0,
        }
