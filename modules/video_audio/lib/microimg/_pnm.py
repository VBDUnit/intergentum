# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Netpbm (PBM / PGM / PPM) decoder. Pure stdlib.

Magic P1..P6: P1/P4 bitmap (1bpp), P2/P5 grayscale, P3/P6 RGB; the P1-P3 are
ASCII, P4-P6 binary. Output: gray8 (bitmap/gray) or bgr8 (RGB), scaled from maxval.

Vegetative: this has a HOSTILE ASCII surface (P1-P3), so every numeric token is
charged by its length BEFORE int() (parsing a long digit string is itself
quadratic); the token/pixel work is charged per row; binary payloads are a fixed
declared size, feared before allocation.
"""
from ._core import (
    armed, need_organism,
    Homeostasis, MalformedError, UnsupportedError, DEFAULT, Decoder,
    check_geometry, check_output_bytes, output_bytes, bytes_per_pixel, _convert_raw,
)

# Point for declared_fear (pixels in one declared image). PNM: raw scientific/scan dumps ~50 Mpx heavy-honest; x10 -> 5e8.
_PNM_DECLARED_POINT = 500_000_000

_WS = b" \t\r\n\x0b\x0c"


class PnmDecoder(Decoder):
    fmt = "pnm"

    @classmethod
    def sniff(cls, data):
        return len(data) >= 2 and data[0] == 0x50 and 0x31 <= data[1] <= 0x36  # 'P','1'..'6'

    def _read_uint(self, data, p, org, charge=True):
        n = len(data)
        while p < n:                                # skip whitespace and #comments
            c = data[p]
            if c in _WS:
                p += 1
            elif c == 0x23:                         # '#'
                while p < n and data[p] not in b"\r\n":
                    p += 1
            else:
                break
        if charge:
            org.stress(1)
        start = p
        while p < n and 0x30 <= data[p] <= 0x39:
            p += 1
            if not ((p - start) & 63):              # fear WHILE scanning a long token
                org.numeral_tax(p - start, 9, floor=False)
        if p == start:
            raise MalformedError("PNM: expected a number")
        org.numeral_tax(p - start, 9, floor=False)   # before int(); leading zeros are legal
        return int(data[start:p]), p

    def _header(self, data, org):
        if len(data) < 2 or data[0] != 0x50:
            raise MalformedError("PNM: bad magic")
        magic = data[1] - 0x30                       # 1..6
        p = 2
        w, p = self._read_uint(data, p, org)
        h, p = self._read_uint(data, p, org)
        maxval = 1
        if magic in (2, 3, 5, 6):
            maxval, p = self._read_uint(data, p, org)
            if maxval < 1 or maxval > 65535:
                raise MalformedError("PNM: bad maxval")
        if w <= 0 or h <= 0:
            raise MalformedError("PNM: bad dimensions")
        return magic, w, h, maxval, p

    def decode_raw(self, data, limits=DEFAULT, want_format=None, org=None,
                   scale=1, gamma="off"):
        org = org if org is not None else Homeostasis(limits)
        org.stress(1)
        magic, w, h, maxval, p = self._header(data, org)
        # fear the DECLARED size before it is allocated; check_geometry after
        # it only rejects non-positive sides.
        org.declared_fear(w, h, _PNM_DECLARED_POINT)
        check_geometry(w, h, limits)
        out_fmt = "bgr8" if magic in (3, 6) else "gray8"
        check_output_bytes(w, h, out_fmt, limits)
        out_bpp = bytes_per_pixel(out_fmt)
        out = org.alloc_bytes(output_bytes(w, h, out_fmt))
        n = len(data)

        def scaled(v):
            return v if maxval == 255 else min(255, v * 255 // maxval)

        if magic in (1, 2, 3):                      # ---- ASCII ----
            channels = 3 if magic == 3 else 1
            for y in range(h):
                org.stress(1 + w)
                drow = y * w * out_bpp
                for x in range(w):
                    if magic == 1:                  # bitmap: 1 = black
                        v, p = self._read_uint(data, p, org, charge=False)
                        out[drow + x] = 0 if v else 255
                    elif magic == 2:
                        v, p = self._read_uint(data, p, org, charge=False)
                        out[drow + x] = scaled(v)
                    else:                           # RGB -> BGR
                        r, p = self._read_uint(data, p, org, charge=False)
                        g, p = self._read_uint(data, p, org, charge=False)
                        b, p = self._read_uint(data, p, org, charge=False)
                        d = drow + x * 3
                        out[d] = scaled(b); out[d + 1] = scaled(g); out[d + 2] = scaled(r)
            if want_format and want_format != out_fmt:
                _, _, out_fmt, out = _convert_raw((w, h, out_fmt, bytes(out)), want_format, org)
            return w, h, out_fmt, bytes(out)

        # ---- binary (P4/P5/P6): one whitespace byte then packed data ----
        p += 1                                       # single separator after the header
        wide = maxval > 255
        smp = 2 if wide else 1
        if magic == 4:
            row_bytes = (w + 7) // 8
            if p + row_bytes * h > n:
                raise MalformedError("PNM: bitmap data truncated")
            for y in range(h):
                org.stress(1 + w)
                base = p + y * row_bytes
                drow = y * w
                for x in range(w):
                    bit = (data[base + (x >> 3)] >> (7 - (x & 7))) & 1
                    out[drow + x] = 0 if bit else 255
        else:
            channels = 3 if magic == 6 else 1
            need = w * h * channels * smp
            if p + need > n:
                raise MalformedError("PNM: pixel data truncated")

            def sample(o):
                return (data[o] << 8 | data[o + 1]) if wide else data[o]

            for y in range(h):
                org.stress(1 + w)
                srow = p + y * w * channels * smp
                drow = y * w * out_bpp
                if magic == 5:
                    for x in range(w):
                        out[drow + x] = scaled(sample(srow + x * smp))
                else:
                    for x in range(w):
                        o = srow + x * 3 * smp
                        d = drow + x * 3
                        out[d] = scaled(sample(o + 2 * smp))
                        out[d + 1] = scaled(sample(o + smp))
                        out[d + 2] = scaled(sample(o))

        if want_format and want_format != out_fmt:
            _, _, out_fmt, out = _convert_raw((w, h, out_fmt, bytes(out)), want_format, org)
        return w, h, out_fmt, bytes(out)

    def probe(self, data, limits=DEFAULT, org=None):
        org = armed(org, limits)   # the task's organism, born only if none
        org.stress(1)              # being asked costs
        magic, w, h, maxval, p = self._header(data, org)
        native = "bgr8" if magic in (3, 6) else "gray8"
        ch = bytes_per_pixel(native)
        kind = {1: "bitmap", 2: "grayscale", 3: "rgb",
                4: "bitmap", 5: "grayscale", 6: "rgb"}[magic]
        return {
            "format": "pnm", "width": w, "height": h,
            "subtype": kind, "maxval": maxval, "channels": ch,
            "encoding": "ascii" if magic <= 3 else "binary",
            "declared_pixels": w * h, "native_format": native,
            "native_output_bytes": w * h * ch, "trailing_bytes": 0,
        }
