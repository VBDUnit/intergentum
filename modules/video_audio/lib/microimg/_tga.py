# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""TGA (Truevision Targa) decoder. Pure stdlib.

A close relative of BMP: an 18-byte header, then optional colour map, then pixels
in BGR(A) byte order (matching our bgr8/bgra8). Rows are bottom-to-top unless the
image-descriptor top-down bit is set. Compression is packet RLE (a pixel-based
PackBits cousin). TGA has no leading magic bytes -- v2 files carry a trailing
"TRUEVISION-XFILE." footer; v1 files are recognised by a strict header heuristic,
so TgaDecoder is registered LAST (after all magic-based formats).

Vegetative: the declared size is feared and the buffer is cortisol before
allocation; the
output buffer is a FIXED w*h*bpp, so a short RLE stream cannot expand past it; RLE
work is charged per emitted pixel; colour-map indices and offsets are bounds-checked.
"""
from ._core import (
    armed, need_organism,
    Homeostasis, MalformedError, UnsupportedError, DEFAULT, Decoder,
    check_geometry, check_output_bytes, output_bytes, bytes_per_pixel,
    _convert_raw,
)

# Point for declared_fear (pixels in one declared image). TGA: large textures/renders ~50 Mpx heavy-honest; x10 -> 5e8.
_TGA_DECLARED_POINT = 500_000_000

_FOOTER = b"TRUEVISION-XFILE."
_IMG_TYPES = (0, 1, 2, 3, 9, 10, 11)
_DEPTHS = (8, 15, 16, 24, 32)


class TgaDecoder(Decoder):
    fmt = "tga"

    @classmethod
    def sniff(cls, data):
        # v2 footer is a real signature; otherwise a strict header heuristic.
        if len(data) >= 18 and data[-18:] == _FOOTER + b"\x00":
            return True
        if len(data) < 18:
            return False
        cmap_type = data[1]
        img_type = data[2]
        depth = data[16]
        if cmap_type not in (0, 1):
            return False
        if img_type not in _IMG_TYPES or img_type == 0:
            return False
        if depth not in _DEPTHS:
            return False
        if cls._u16(data, 12) == 0 or cls._u16(data, 14) == 0:      # w,h
            return False
        if cmap_type == 0 and (cls._u16(data, 3) or cls._u16(data, 5)):
            return False                                            # no map -> map fields 0
        return True

    @staticmethod
    def _u16(d, o):
        return d[o] | (d[o + 1] << 8)

    @staticmethod
    def _need(data, upto, what):
        if upto > len(data):
            raise MalformedError("TGA truncated (%s needs %d, have %d)"
                                 % (what, upto, len(data)))

    def _parse_header(self, data):
        self._need(data, 18, "header")
        id_len = data[0]
        cmap_type = data[1]
        img_type = data[2]
        cmap_first = self._u16(data, 3)
        cmap_len = self._u16(data, 5)
        cmap_entry_bits = data[7]
        w = self._u16(data, 12)
        h = self._u16(data, 14)
        depth = data[16]
        descriptor = data[17]

        if img_type not in _IMG_TYPES or img_type == 0:
            raise UnsupportedError("TGA: unsupported image type %d" % img_type)
        if depth not in _DEPTHS:
            raise UnsupportedError("TGA: unsupported pixel depth %d" % depth)
        rle = img_type in (9, 10, 11)
        base_type = {1: 1, 9: 1, 2: 2, 10: 2, 3: 3, 11: 3}[img_type]  # cmap/true/gray
        top_down = bool(descriptor & 0x20)
        alpha_bits = descriptor & 0x0F

        cmap_off = 18 + id_len
        cmap_bytes = 0
        if cmap_type == 1:
            if cmap_entry_bits not in (15, 16, 24, 32):
                raise UnsupportedError("TGA: bad colour-map entry size %d" % cmap_entry_bits)
            cmap_bytes = cmap_len * ((cmap_entry_bits + 7) // 8)
        pix_off = cmap_off + cmap_bytes

        return {
            "id_len": id_len, "cmap_type": cmap_type, "base_type": base_type,
            "rle": rle, "cmap_first": cmap_first, "cmap_len": cmap_len,
            "cmap_entry_bits": cmap_entry_bits, "w": w, "h": h, "depth": depth,
            "top_down": top_down, "alpha_bits": alpha_bits,
            "cmap_off": cmap_off, "pix_off": pix_off,
        }

    @staticmethod
    def _unpack16(v):
        # ARRRRRGGGGGBBBBB (little-endian already read) -> (B,G,R,A)
        b = (v & 0x1F) * 255 // 31
        g = ((v >> 5) & 0x1F) * 255 // 31
        r = ((v >> 10) & 0x1F) * 255 // 31
        a = 255 if (v & 0x8000) else 255            # single alpha bit -> treat opaque
        return b, g, r, a

    def _read_color_map(self, data, hd, org):
        if hd["cmap_type"] != 1:
            return None
        n = hd["cmap_len"]
        ebytes = (hd["cmap_entry_bits"] + 7) // 8
        off = hd["cmap_off"]
        self._need(data, off + n * ebytes, "colour map")
        org.stress(1 + n)
        pal = []
        for i in range(n):
            o = off + i * ebytes
            if ebytes == 2:
                pal.append(self._unpack16(self._u16(data, o)))
            elif ebytes == 3:
                pal.append((data[o], data[o + 1], data[o + 2], 255))
            else:                                    # 4
                pal.append((data[o], data[o + 1], data[o + 2], data[o + 3]))
        return pal

    def _out_format(self, hd):
        if hd["base_type"] == 3:
            return "gray8"
        if hd["base_type"] == 1:                     # colour-mapped -> depends on map
            return "bgra8" if hd["cmap_entry_bits"] == 32 else "bgr8"
        # truecolour
        if hd["depth"] == 32:
            return "bgra8"
        return "bgr8"                                # 24 / 16 / 15

    def _decode_pixel(self, data, p, hd, pal):
        """Return (B,G,R,A) for one source pixel starting at p, and its byte size."""
        bt = hd["base_type"]
        depth = hd["depth"]
        if bt == 3:                                  # grayscale
            v = data[p]
            return (v, v, v, 255), 1
        if bt == 1:                                  # colour-mapped (8-bit index)
            idx = data[p] - hd["cmap_first"]
            if pal is not None and 0 <= idx < len(pal):
                return pal[idx], 1
            return (0, 0, 0, 255), 1
        # truecolour
        if depth in (15, 16):
            return self._unpack16(self._u16(data, p)), 2
        if depth == 24:
            return (data[p], data[p + 1], data[p + 2], 255), 3
        return (data[p], data[p + 1], data[p + 2], data[p + 3]), 4  # 32

    def _place(self, out, out_bpp, idx, px, w, h, top_down, gray):
        x = idx % w
        yf = idx // w
        yo = yf if top_down else (h - 1 - yf)
        d = (yo * w + x) * out_bpp
        if gray:
            out[d] = px[0]
        else:
            out[d] = px[0]; out[d + 1] = px[1]; out[d + 2] = px[2]
            if out_bpp == 4:
                out[d + 3] = px[3]

    def decode_raw(self, data, limits=DEFAULT, want_format=None, org=None,
                   scale=1, gamma="off"):
        org = org if org is not None else Homeostasis(limits)
        org.stress(1)
        hd = self._parse_header(data)
        w = hd["w"]; h = hd["h"]
        # fear the DECLARED size before it is allocated; check_geometry after
        # it only rejects non-positive sides.
        org.declared_fear(w, h, _TGA_DECLARED_POINT)
        check_geometry(w, h, limits)

        out_fmt = self._out_format(hd)
        check_output_bytes(w, h, out_fmt, limits)
        out_bpp = bytes_per_pixel(out_fmt)
        gray = out_fmt == "gray8"
        out = org.alloc_bytes(output_bytes(w, h, out_fmt))

        pal = self._read_color_map(data, hd, org)
        psize = 1 if hd["base_type"] != 2 else (
            2 if hd["depth"] in (15, 16) else (3 if hd["depth"] == 24 else 4))
        total = w * h
        p = hd["pix_off"]

        if not hd["rle"]:
            self._need(data, p + total * psize, "pixel data")
            for idx in range(total):
                if idx % w == 0:
                    org.stress(1 + w)
                px, _sz = self._decode_pixel(data, p, hd, pal)
                self._place(out, out_bpp, idx, px, w, h, hd["top_down"], gray)
                p += psize
        else:
            n = len(data)
            idx = 0
            while idx < total:
                if p >= n:
                    raise MalformedError("TGA RLE: stream ended early")
                packet = data[p]; p += 1
                count = (packet & 0x7F) + 1
                if idx + count > total:
                    count = total - idx                  # clamp to the fixed buffer
                org.stress(1 + count)
                if packet & 0x80:                        # RLE packet: one pixel xN
                    self._need(data, p + psize, "RLE run pixel")
                    px, _sz = self._decode_pixel(data, p, hd, pal)
                    p += psize
                    for _ in range(count):
                        self._place(out, out_bpp, idx, px, w, h, hd["top_down"], gray)
                        idx += 1
                else:                                    # raw packet: N literal pixels
                    self._need(data, p + count * psize, "RLE raw run")
                    for _ in range(count):
                        px, _sz = self._decode_pixel(data, p, hd, pal)
                        self._place(out, out_bpp, idx, px, w, h, hd["top_down"], gray)
                        p += psize
                        idx += 1

        if want_format and want_format != out_fmt:
            _, _, out_fmt, out = _convert_raw((w, h, out_fmt, bytes(out)), want_format, org)
        return w, h, out_fmt, bytes(out)

    def probe(self, data, limits=DEFAULT, org=None):
        org = armed(org, limits)   # the task's organism, born only if none
        org.stress(1)              # being asked costs
        hd = self._parse_header(data)
        native = self._out_format(hd)
        ch = {"gray8": 1, "bgr8": 3, "bgra8": 4}[native]
        return {
            "format": "tga",
            "width": hd["w"],
            "height": hd["h"],
            "bit_depth": hd["depth"],
            "channels": ch,
            "has_alpha": native == "bgra8",
            "compression": "rle" if hd["rle"] else "none",
            "top_down": hd["top_down"],
            "subtype": {1: "colormapped", 2: "truecolor", 3: "grayscale"}[hd["base_type"]],
            "declared_pixels": hd["w"] * hd["h"],
            "native_format": native,
            "native_output_bytes": hd["w"] * hd["h"] * ch,
            "trailing_bytes": 0,
        }
