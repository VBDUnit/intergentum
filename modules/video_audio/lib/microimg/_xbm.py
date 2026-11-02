# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""XBM (X BitMap) and XPM (X PixMap) decoders. Pure stdlib.

Both are C-source text. XBM: `#define name_width/height`, then a `name_bits[]` array
of bytes, 1bpp LSB-first (1=black) -> gray8. XPM: `static char *name[] = { "W H NC
CPP", <NC colour defs>, <H pixel rows> }`; each CPP-char key maps to a colour
(#hex / None / a few X11 names) -> bgr8 or bgra8 (when a colour is None/transparent).

Vegetative: text is a HOSTILE surface. Every number is length-gated before int();
parsing is manual (no regex -> no catastrophic backtracking); the byte
array / string count / pixel rows are bounded by the declared, geometry-gated size and
charged per row; the palette dict is bounded by the declared colour count.
"""
from ._core import (
    armed, need_organism,
    Homeostasis, MalformedError, UnsupportedError, DEFAULT, Decoder,
    check_geometry, check_output_bytes, output_bytes, _convert_raw,
)

# Point for declared_fear (pixels in one declared image). XBM/XPM: icons/cursors ~1 Mpx heavy-honest; x10 -> 1e7.
_XBM_DECLARED_POINT = 10_000_000
_XPM_COLOURS_POINT = 640_000       # heavy honest palette ~64k colours, x10
_XPM_CPP_POINT = 16                # chars per pixel: honest 1-2, heavy 4 (a factor)

_X11 = {
    b"black": (0, 0, 0), b"white": (255, 255, 255), b"red": (255, 0, 0),
    b"green": (0, 128, 0), b"blue": (0, 0, 255), b"yellow": (255, 255, 0),
    b"cyan": (0, 255, 255), b"magenta": (255, 0, 255), b"gray": (190, 190, 190),
    b"grey": (190, 190, 190), b"lightgray": (211, 211, 211),
    b"lightgrey": (211, 211, 211), b"darkgray": (169, 169, 169),
    b"darkgrey": (169, 169, 169), b"navy": (0, 0, 128), b"orange": (255, 165, 0),
    b"purple": (160, 32, 240), b"brown": (165, 42, 42), b"pink": (255, 192, 203),
}


def _digit(b):
    return 0x30 <= b <= 0x39


class XbmDecoder(Decoder):
    fmt = "xbm"

    @classmethod
    def sniff(cls, data):
        head = bytes(data[:256])
        return b"#define" in head and b"_width" in head

    def _int_after(self, data, marker, org):
        i = data.find(marker)
        if i < 0:
            raise MalformedError("XBM: missing " + marker.decode())
        p = i + len(marker)
        n = len(data)
        while p < n and data[p] in b" \t":
            p += 1
        start = p
        while p < n and _digit(data[p]):
            p += 1
            if not ((p - start) & 63):              # fear WHILE scanning
                org.numeral_tax(p - start, 9, floor=False)
        if p == start:
            raise MalformedError("XBM: expected a number")
        org.numeral_tax(p - start, 9)                # before int(); leading zeros legal
        return int(data[start:p])

    def _read_array(self, data, org, expected):
        i = data.find(b"{")
        if i < 0:
            raise MalformedError("XBM: missing bitmap array")
        p = i + 1
        n = len(data)
        out = bytearray()
        while p < n:
            c = data[p]
            if c == 0x7D:                           # }
                break
            if c in b" \t\r\n,":
                p += 1
                continue
            if data[p:p + 2] in (b"0x", b"0X"):
                p += 2
                start = p
                while p < n and (_digit(data[p]) or 0x61 <= (data[p] | 0x20) <= 0x66):
                    p += 1
                    if not ((p - start) & 63):      # fear WHILE scanning
                        org.numeral_tax(p - start, 4, floor=False)
                org.numeral_tax(p - start, 4, floor=False)   # a byte: ~2 hex digits
                if p == start:
                    raise MalformedError("XBM: empty hex byte")
                out.append(int(data[start:p], 16) & 0xFF)
            elif _digit(c):
                start = p
                while p < n and _digit(data[p]):
                    p += 1
                    if not ((p - start) & 63):      # fear WHILE scanning
                        org.numeral_tax(p - start, 3, floor=False)
                org.numeral_tax(p - start, 3, floor=False)   # a byte: <= 3 digits
                out.append(int(data[start:p]) & 0xFF)
            else:
                p += 1
                continue
            if len(out) > expected:
                raise MalformedError("XBM: more bytes than the bitmap needs")
            if len(out) % 64 == 0:
                org.stress(1)
        return out

    def decode_raw(self, data, limits=DEFAULT, want_format=None, org=None,
                   scale=1, gamma="off"):
        org = org if org is not None else Homeostasis(limits)
        org.stress(1)
        data = bytes(data)
        w = self._int_after(data, b"_width", org)
        h = self._int_after(data, b"_height", org)
        if w <= 0 or h <= 0:
            raise MalformedError("XBM: bad dimensions")
        # fear the DECLARED size before it is allocated; check_geometry after
        # it only rejects non-positive sides.
        org.declared_fear(w, h, _XBM_DECLARED_POINT)
        check_geometry(w, h, limits)
        row_bytes = (w + 7) // 8
        expected = row_bytes * h
        raw = self._read_array(data, org, expected)
        if len(raw) < expected:
            raise MalformedError("XBM: not enough bitmap data")
        out = org.alloc_bytes(w * h)                # gray8
        for y in range(h):
            org.stress(1 + w)
            base = y * row_bytes
            drow = y * w
            for x in range(w):
                bit = (raw[base + (x >> 3)] >> (x & 7)) & 1   # LSB-first
                out[drow + x] = 0 if bit else 255
        out_fmt = "gray8"
        if want_format and want_format != out_fmt:
            _, _, out_fmt, out = _convert_raw((w, h, out_fmt, bytes(out)), want_format, org)
        return w, h, out_fmt, bytes(out)

    def probe(self, data, limits=DEFAULT, org=None):
        org = armed(org, limits)   # the task's organism, born only if none
        org.stress(1)              # being asked costs
        data = bytes(data)
        w = self._int_after(data, b"_width", org)
        h = self._int_after(data, b"_height", org)
        return {
            "format": "xbm", "width": w, "height": h, "channels": 1,
            "bit_depth": 1, "declared_pixels": w * h, "native_format": "gray8",
            "native_output_bytes": w * h, "trailing_bytes": 0,
        }


class XpmDecoder(Decoder):
    fmt = "xpm"

    @classmethod
    def sniff(cls, data):
        return b"/* XPM */" in bytes(data[:64])

    @staticmethod
    def _uint(tok, org):
        if not tok or not tok.isdigit():
            raise MalformedError("XPM: bad header number")
        org.numeral_tax(len(tok), 9)                 # before int(), no wall
        return int(tok)

    def _next_string(self, data, p):
        n = len(data)
        while p < n and data[p] != 0x22:            # find opening quote
            p += 1
        if p >= n:
            raise MalformedError("XPM: expected another string")
        p += 1
        buf = bytearray()
        while p < n and data[p] != 0x22:
            if data[p] == 0x5C and p + 1 < n:       # backslash escape
                buf.append(data[p + 1]); p += 2
            else:
                buf.append(data[p]); p += 1
        if p >= n:
            raise MalformedError("XPM: unterminated string")
        return bytes(buf), p + 1

    def _parse_color(self, spec):
        low = spec.lower()
        if low in (b"none",):
            return None                             # transparent
        if spec[:1] == b"#":
            hexs = spec[1:]
            try:
                if len(hexs) == 6:
                    return (int(hexs[0:2], 16), int(hexs[2:4], 16), int(hexs[4:6], 16))
                if len(hexs) == 12:
                    return (int(hexs[0:2], 16), int(hexs[4:6], 16), int(hexs[8:10], 16))
                if len(hexs) == 3:
                    return (int(hexs[0:1], 16) * 17, int(hexs[1:2], 16) * 17,
                            int(hexs[2:3], 16) * 17)
            except ValueError:
                raise MalformedError("XPM: bad hex colour")
        return _X11.get(low.replace(b" ", b""), (0, 0, 0))   # named, else black

    def _color_of_def(self, s, cpp):
        if len(s) < cpp:
            raise MalformedError("XPM: colour def shorter than a key")
        key = s[:cpp]
        toks = s[cpp:].split()
        col = (0, 0, 0)
        i = 0
        while i < len(toks):
            if toks[i] in (b"c", b"m", b"g", b"g4", b"s") and i + 1 < len(toks):
                if toks[i] == b"c":                 # colour visual: what we want
                    return key, self._parse_color(toks[i + 1])
                i += 2
            else:
                i += 1
        return key, col

    def decode_raw(self, data, limits=DEFAULT, want_format=None, org=None,
                   scale=1, gamma="off"):
        org = org if org is not None else Homeostasis(limits)
        org.stress(1)
        data = bytes(data)
        header, p = self._next_string(data, 0)
        toks = header.split()
        if len(toks) < 4:
            raise MalformedError("XPM: bad header")
        w = self._uint(toks[0], org); h = self._uint(toks[1], org)
        ncolors = self._uint(toks[2], org); cpp = self._uint(toks[3], org)
        if w <= 0 or h <= 0 or ncolors < 1 or cpp < 1:
            raise MalformedError("XPM: unreasonable header")    # junk, not a limit
        # feared, not capped: palette size and chars-per-pixel past their
        # Points (heavy honest: ~64k colours, cpp 4); the palette loop is predictable,
        # its weight is charged up front.
        org.strangeness(ncolors, _XPM_COLOURS_POINT)
        org.strangeness(cpp, _XPM_CPP_POINT)
        org.stress(1 + ncolors)
        # fear the DECLARED size before it is allocated; check_geometry after
        # it only rejects non-positive sides.
        org.declared_fear(w, h, _XBM_DECLARED_POINT)
        check_geometry(w, h, limits)

        palette = {}
        has_alpha = False
        for _ in range(ncolors):
            org.stress(1)
            s, p = self._next_string(data, p)
            key, col = self._color_of_def(s, cpp)
            if col is None:
                has_alpha = True
            palette[key] = col

        out_fmt = "bgra8" if has_alpha else "bgr8"
        bpp = 4 if has_alpha else 3
        check_output_bytes(w, h, out_fmt, limits)
        out = org.alloc_bytes(output_bytes(w, h, out_fmt))

        for y in range(h):
            org.stress(1 + w)
            s, p = self._next_string(data, p)
            drow = y * w * bpp
            for x in range(w):
                key = s[x * cpp:(x + 1) * cpp]
                col = palette.get(key, (0, 0, 0))
                d = drow + x * bpp
                if col is None:                     # transparent
                    out[d] = 0; out[d + 1] = 0; out[d + 2] = 0; out[d + 3] = 0
                else:
                    r, g, b = col
                    out[d] = b; out[d + 1] = g; out[d + 2] = r
                    if bpp == 4:
                        out[d + 3] = 255
        if want_format and want_format != out_fmt:
            _, _, out_fmt, out = _convert_raw((w, h, out_fmt, bytes(out)), want_format, org)
        return w, h, out_fmt, bytes(out)

    def probe(self, data, limits=DEFAULT, org=None):
        org = armed(org, limits)   # the task's organism, born only if none
        org.stress(1)              # being asked costs
        data = bytes(data)
        header, _ = self._next_string(data, 0)
        toks = header.split()
        if len(toks) < 4:
            raise MalformedError("XPM: bad header")
        w = self._uint(toks[0], org); h = self._uint(toks[1], org)
        ncolors = self._uint(toks[2], org); cpp = self._uint(toks[3], org)
        return {
            "format": "xpm", "width": w, "height": h, "colors": ncolors,
            "chars_per_pixel": cpp, "channels": 4,
            "declared_pixels": w * h, "native_format": "bgra8",
            "native_output_bytes": w * h * 4, "trailing_bytes": 0,
        }
