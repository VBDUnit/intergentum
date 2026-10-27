# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""BMP / DIB decoder (Windows + OS/2). Pure stdlib.

BMP stores pixels bottom-up (unless the height is negative -> top-down) in BGR(A)
byte order, which matches our bgr8/bgra8 exactly, so decoding is mostly de-padding
rows and expanding palettes -- almost no channel swizzle.

Organised as classes: a class is a namespace, so every
internal helper is a method and can never collide with another format's helper in
the flat single-file build. BmpDecoder handles the 'BM' file-header form;
DibDecoder is the same body with NO 14-byte file header (packed DIB, e.g. clipboard
CF_DIB). Thin module-level delegators (sniff_bmp/sniff_dib/probe_bmp/_decode_bmp_raw)
keep the existing dispatch in __init__ working until the registry lands.

Vegetative notes:
 * dimension bomb -> the declared size is feared (declared_fear) before anything
   is allocated;
 * the pixel buffer is cortisol (check_output_bytes) BEFORE it exists; it is a
   FIXED w*h*bpp size, so a short RLE stream cannot expand past it;
 * RLE work is charged as pixels are emitted (serotonin);
 * palette indices and every stream offset are bounds-checked -- nothing trusted.
"""
from ._core import (
    armed, need_organism,
    Homeostasis, MalformedError, UnsupportedError, DEFAULT, Decoder,
    check_geometry, check_output_bytes, output_bytes, bytes_per_pixel,
    _convert_raw,
)

# Point for declared_fear (pixels in one declared image). BMP/DIB: large scans/exports ~50 Mpx heavy-honest; x10 -> 5e8.
_BMP_DECLARED_POINT = 500_000_000


class BmpDecoder(Decoder):
    fmt = "bmp"
    _HAS_FILE_HEADER = True
    _HEADER_SIZES = (12, 40, 52, 56, 64, 108, 124)   # OS/2 core .. BITMAPV5HEADER
    _VALID_BPP = (1, 4, 8, 16, 24, 32)

    # ---- signature ------------------------------------------------------
    @classmethod
    def sniff(cls, data):
        return len(data) >= 2 and data[0] == 0x42 and data[1] == 0x4D   # 'BM'

    # ---- little-endian readers -----------------------------------------
    @staticmethod
    def _u16(d, o):
        return d[o] | (d[o + 1] << 8)

    @staticmethod
    def _u32(d, o):
        return d[o] | (d[o + 1] << 8) | (d[o + 2] << 16) | (d[o + 3] << 24)

    @staticmethod
    def _s32(d, o):
        v = BmpDecoder._u32(d, o)
        return v - (1 << 32) if v >= (1 << 31) else v

    @staticmethod
    def _need(data, upto, what):
        if upto > len(data):
            raise MalformedError("BMP truncated (%s needs %d bytes, have %d)"
                                 % (what, upto, len(data)))

    @staticmethod
    def _mask_shift_scale(mask):
        """Channel bitmask -> (shift, max) so (value >> shift) spans [0,max]."""
        if mask == 0:
            return 0, 0
        shift = 0
        m = mask
        while m & 1 == 0:
            shift += 1
            m >>= 1
        return shift, (1 << m.bit_length()) - 1

    @staticmethod
    def _row_stride(w, bpp):
        return ((w * bpp + 31) // 32) * 4                # padded to 4 bytes

    # ---- header ---------------------------------------------------------
    def _parse_header(self, data):
        """Dict describing the DIB header + where pixels/palette live."""
        base = 14 if self._HAS_FILE_HEADER else 0
        self._need(data, base + 4, "header size")
        hsize = self._u32(data, base)
        if hsize not in self._HEADER_SIZES:
            raise MalformedError("BMP: unknown DIB header size %d" % hsize)
        self._need(data, base + hsize, "DIB header")

        if hsize == 12:                                  # BITMAPCOREHEADER (OS/2)
            w = self._u16(data, base + 4)
            h_raw = self._u16(data, base + 6)
            planes = self._u16(data, base + 8)
            bpp = self._u16(data, base + 10)
            compression = 0
            clr_used = 0
            top_down = False
            pal_entry = 3
        else:                                            # BITMAPINFOHEADER and up
            w = self._s32(data, base + 4)
            h_raw = self._s32(data, base + 8)
            planes = self._u16(data, base + 12)
            bpp = self._u16(data, base + 14)
            compression = self._u32(data, base + 16)
            clr_used = self._u32(data, base + 32)
            top_down = h_raw < 0
            pal_entry = 4

        if planes != 1:
            raise MalformedError("BMP: planes must be 1, got %d" % planes)
        if bpp not in self._VALID_BPP:
            raise UnsupportedError("BMP: unsupported bit depth %d" % bpp)
        height = -h_raw if top_down else h_raw

        # BI_BITFIELDS (3): 40-byte header keeps masks right after it; V4/V5 keep
        # them inside the header -- both start at base+40.
        masks = None
        extra_after_40 = 0
        if compression == 3:
            self._need(data, base + 40 + 12, "bitfield masks")
            rm = self._u32(data, base + 40)
            gm = self._u32(data, base + 44)
            bm = self._u32(data, base + 48)
            am = 0
            if hsize >= 56:
                self._need(data, base + 56, "alpha mask")
                am = self._u32(data, base + 52)
            masks = (rm, gm, bm, am)
            if hsize == 40:
                extra_after_40 = 16 if hsize >= 56 else 12   # V3 masks precede palette
        elif compression == 6:
            raise UnsupportedError("BMP: BI_ALPHABITFIELDS not supported")
        elif compression in (4, 5):
            raise UnsupportedError("BMP: embedded JPEG/PNG (BI_JPEG/BI_PNG)")
        elif compression not in (0, 1, 2):
            raise UnsupportedError("BMP: unknown compression %d" % compression)

        n_pal = 0
        pal_off = base + hsize + extra_after_40
        if bpp <= 8:
            n_pal = clr_used if clr_used else (1 << bpp)
            if n_pal > (1 << bpp):
                n_pal = 1 << bpp

        if self._HAS_FILE_HEADER:
            pix_off = self._u32(data, 10)                # bfOffBits, checked below
        else:
            pix_off = pal_off + n_pal * pal_entry

        return {
            "hsize": hsize, "w": w, "height": height, "bpp": bpp,
            "compression": compression, "top_down": top_down, "masks": masks,
            "n_pal": n_pal, "pal_off": pal_off, "pal_entry": pal_entry,
            "pix_off": pix_off,
        }

    def _read_palette(self, data, hd, org):
        n = hd["n_pal"]
        if n == 0:
            return None
        off = hd["pal_off"]
        ent = hd["pal_entry"]
        self._need(data, off + n * ent, "palette")
        org.stress(1 + n)
        return [(data[off + i * ent], data[off + i * ent + 1], data[off + i * ent + 2])
                for i in range(n)]                       # (B, G, R)

    # ---- pixel decode ---------------------------------------------------
    def _decode_uncompressed(self, data, hd, out, out_bpp, org):
        w = hd["w"]; height = hd["height"]; bpp = hd["bpp"]
        stride = self._row_stride(w, bpp)
        pix = hd["pix_off"]
        self._need(data, pix + stride * height, "pixel data")
        pal = self._read_palette(data, hd, org) if bpp <= 8 else None
        masks = hd["masks"]
        if masks:
            rs, rmax = self._mask_shift_scale(masks[0])
            gs, gmax = self._mask_shift_scale(masks[1])
            bs, bmax = self._mask_shift_scale(masks[2])
            as_, amax = self._mask_shift_scale(masks[3])

        for y in range(height):
            org.stress(1 + w)                            # per-row work
            src_y = y if hd["top_down"] else height - 1 - y
            base = pix + src_y * stride
            dst = y * w * out_bpp
            if bpp == 24:
                for x in range(w):
                    s = base + x * 3
                    d = dst + x * out_bpp
                    out[d] = data[s]; out[d + 1] = data[s + 1]; out[d + 2] = data[s + 2]
            elif bpp == 32:
                for x in range(w):
                    s = base + x * 4
                    d = dst + x * 4
                    if masks:
                        v = self._u32(data, s)
                        out[d] = ((v >> bs) & bmax) * 255 // bmax if bmax else 0
                        out[d + 1] = ((v >> gs) & gmax) * 255 // gmax if gmax else 0
                        out[d + 2] = ((v >> rs) & rmax) * 255 // rmax if rmax else 0
                        out[d + 3] = (((v >> as_) & amax) * 255 // amax) if amax else 255
                    else:
                        out[d] = data[s]; out[d + 1] = data[s + 1]
                        out[d + 2] = data[s + 2]; out[d + 3] = 255
            elif bpp == 16:
                rs2, rmax2, gs2, gmax2, bs2, bmax2, as2, amax2 = (
                    (rs, rmax, gs, gmax, bs, bmax, as_, amax) if masks
                    else (10, 31, 5, 31, 0, 31, 0, 0))   # default X1R5G5B5
                for x in range(w):
                    v = self._u16(data, base + x * 2)
                    d = dst + x * out_bpp
                    out[d] = ((v >> bs2) & bmax2) * 255 // bmax2 if bmax2 else 0
                    out[d + 1] = ((v >> gs2) & gmax2) * 255 // gmax2 if gmax2 else 0
                    out[d + 2] = ((v >> rs2) & rmax2) * 255 // rmax2 if rmax2 else 0
                    if out_bpp == 4:
                        out[d + 3] = (((v >> as2) & amax2) * 255 // amax2) if amax2 else 255
            else:                                         # 1 / 4 / 8 bit palette
                self._emit_indexed_row(data, base, w, bpp, pal, out, dst, out_bpp)

    @staticmethod
    def _emit_indexed_row(data, base, w, bpp, pal, out, dst, out_bpp):
        n_pal = len(pal)
        if bpp == 8:
            for x in range(w):
                idx = data[base + x]
                b, g, r = pal[idx] if idx < n_pal else (0, 0, 0)
                d = dst + x * out_bpp
                out[d] = b; out[d + 1] = g; out[d + 2] = r
        elif bpp == 4:
            for x in range(w):
                byte = data[base + (x >> 1)]
                idx = (byte >> 4) if (x & 1) == 0 else (byte & 0x0F)
                b, g, r = pal[idx] if idx < n_pal else (0, 0, 0)
                d = dst + x * out_bpp
                out[d] = b; out[d + 1] = g; out[d + 2] = r
        else:                                             # bpp == 1
            for x in range(w):
                byte = data[base + (x >> 3)]
                idx = (byte >> (7 - (x & 7))) & 1
                b, g, r = pal[idx] if idx < n_pal else (0, 0, 0)
                d = dst + x * out_bpp
                out[d] = b; out[d + 1] = g; out[d + 2] = r

    @staticmethod
    def _put_pixel(out, out_bpp, x, y, w, height, top_down, bgr):
        """Write one palette colour to the output row (RLE decodes bottom-up)."""
        if x < 0 or x >= w or y < 0 or y >= height:
            return
        dst_y = y if top_down else height - 1 - y
        d = (dst_y * w + x) * out_bpp
        out[d] = bgr[0]; out[d + 1] = bgr[1]; out[d + 2] = bgr[2]

    def _decode_rle(self, data, hd, out, out_bpp, org):
        """BI_RLE8 / BI_RLE4. Pixels are emitted into the pre-sized output buffer;
        work is charged per emitted run so a short stream that tries to paint
        forever burns serotonin, and the fixed buffer caps how much it can write."""
        w = hd["w"]; height = hd["height"]; bpp = hd["bpp"]; top_down = hd["top_down"]
        pal = self._read_palette(data, hd, org)
        n_pal = len(pal)
        p = hd["pix_off"]
        n = len(data)
        x = 0
        y = 0

        def colour(idx):
            return pal[idx] if idx < n_pal else (0, 0, 0)

        while True:
            if p + 1 >= n:
                raise MalformedError("BMP RLE: stream ended without EOB")
            count = data[p]; val = data[p + 1]; p += 2
            if count > 0:                                 # run of `count` pixels
                org.stress(1 + count)
                if bpp == 8:
                    c = colour(val)
                    for _ in range(count):
                        self._put_pixel(out, out_bpp, x, y, w, height, top_down, c)
                        x += 1
                else:                                     # RLE4: two alternating idx
                    hi = colour(val >> 4); lo = colour(val & 0x0F)
                    for k in range(count):
                        self._put_pixel(out, out_bpp, x, y, w, height, top_down,
                                        hi if (k & 1) == 0 else lo)
                        x += 1
            else:                                         # escape
                if val == 0:                              # end of line
                    x = 0; y += 1
                elif val == 1:                            # end of bitmap
                    return
                elif val == 2:                            # delta
                    if p + 1 >= n:
                        raise MalformedError("BMP RLE: truncated delta")
                    x += data[p]; y += data[p + 1]; p += 2
                else:                                     # absolute run of `val` px
                    org.stress(1 + val)
                    if bpp == 8:
                        self._need(data, p + val, "RLE8 absolute run")
                        for k in range(val):
                            self._put_pixel(out, out_bpp, x, y, w, height, top_down,
                                            colour(data[p + k]))
                            x += 1
                        p += val + (val & 1)              # padded to word boundary
                    else:
                        nbytes = (val + 1) // 2
                        self._need(data, p + nbytes, "RLE4 absolute run")
                        for k in range(val):
                            byte = data[p + (k >> 1)]
                            idx = (byte >> 4) if (k & 1) == 0 else (byte & 0x0F)
                            self._put_pixel(out, out_bpp, x, y, w, height, top_down,
                                            colour(idx))
                            x += 1
                        p += nbytes + (nbytes & 1)

    # ---- public contract ------------------------------------------------
    def _out_format(self, hd):
        return "bgra8" if (hd["bpp"] == 32 or
                           (hd["bpp"] == 16 and hd["masks"] and hd["masks"][3])
                           ) else "bgr8"

    def decode_raw(self, data, limits=DEFAULT, want_format=None, org=None,
                   scale=1, gamma="off"):
        org = org if org is not None else Homeostasis(limits)
        org.stress(1)
        if self._HAS_FILE_HEADER:
            self._need(data, 14 + 4, "file header")
        hd = self._parse_header(data)
        w = hd["w"]; height = hd["height"]
        # fear the DECLARED size before it is allocated; check_geometry after
        # it only rejects non-positive sides.
        org.declared_fear(w, height, _BMP_DECLARED_POINT)
        check_geometry(w, height, limits)                # positive sides

        out_fmt = self._out_format(hd)
        check_output_bytes(w, height, out_fmt, limits)   # cortisol BEFORE alloc
        out_bpp = bytes_per_pixel(out_fmt)
        out = org.alloc_bytes(output_bytes(w, height, out_fmt))   # cortisol charge

        if hd["pix_off"] < 0 or hd["pix_off"] > len(data):
            raise MalformedError("BMP: pixel offset out of range")

        comp = hd["compression"]
        if comp in (1, 2):
            if hd["bpp"] not in (4, 8):
                raise MalformedError("BMP: RLE only valid for 4/8-bit")
            self._decode_rle(data, hd, out, out_bpp, org)
        else:
            self._decode_uncompressed(data, hd, out, out_bpp, org)

        if want_format and want_format != out_fmt:
            _, _, out_fmt, out = _convert_raw((w, height, out_fmt, bytes(out)), want_format, org)
        return w, height, out_fmt, bytes(out)

    def probe(self, data, limits=DEFAULT, org=None):
        org = armed(org, limits)   # the task's organism, born only if none
        org.stress(1)              # being asked costs
        hd = self._parse_header(data)
        w = hd["w"]; height = hd["height"]
        native = "bgra8" if hd["bpp"] == 32 else "bgr8"
        return {
            "format": "bmp",
            "width": w,
            "height": height,
            "bit_depth": hd["bpp"],
            "channels": 4 if native == "bgra8" else 3,
            "has_alpha": native == "bgra8",
            "compression": hd["compression"],
            "top_down": hd["top_down"],
            "subtype": self.fmt,
            "declared_pixels": w * height,
            "native_format": native,
            "native_output_bytes": w * height * (4 if native == "bgra8" else 3),
            "trailing_bytes": 0,
        }


class DibDecoder(BmpDecoder):
    """Packed DIB: a BMP body with NO 14-byte file header (clipboard CF_DIB,
    embedded in documents). Same decode, different offset base + signature."""
    fmt = "dib"
    _HAS_FILE_HEADER = False

    @classmethod
    def sniff(cls, data):
        """Conservative headerless signature: a known header size, planes==1 and
        a valid bit count (a packed DIB has no magic bytes)."""
        if len(data) < 16:
            return False
        if cls._u32(data, 0) not in cls._HEADER_SIZES:
            return False
        if cls._u32(data, 0) == 12:
            return cls._u16(data, 8) == 1 and cls._u16(data, 10) in cls._VALID_BPP
        return cls._u16(data, 12) == 1 and cls._u16(data, 14) in cls._VALID_BPP


# ---- thin module-level delegators (keep __init__ dispatch working) --------
def sniff_bmp(data):
    return BmpDecoder.sniff(data)


def sniff_dib(data):
    return DibDecoder.sniff(data)


def probe_bmp(data, limits=DEFAULT, h=None):
    h = armed(h, limits)   # never a free public op
    dec = BmpDecoder() if BmpDecoder.sniff(data) else DibDecoder()
    return dec.probe(data, limits, h)


def _decode_bmp_raw(data, limits=DEFAULT, want_format=None, h=None):
    need_organism(h, "_decode_bmp_raw")   # internal layer, organism must be threaded
    dec = BmpDecoder() if BmpDecoder.sniff(data) else DibDecoder()
    return dec.decode_raw(data, limits, want_format, h)
