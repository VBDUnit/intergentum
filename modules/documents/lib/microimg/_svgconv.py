# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Converters: "anything -> SVG text", armed by the vegetative organism.

This is a NEW branch, separate from the raster Decoder registry: the output is an
SVG *document string*, not pixels. (Pipe the result into the SVG engine if you want
a raster.) Hierarchy:

    ConverterToSvg          any bytes -> SVG text; document scaffold + emission,
      |                     all charged by the organism
      +-- GdiToSvg          common GDI-metafile machinery: object table, pen/brush
            |               state, current point, shape -> SVG translation
            +-- EmfToSvg     EMF: ENHMETAHEADER, 32-bit EMR records
            +-- WmfToSvg     WMF: placeable header, 16-bit records

Security (this is a HOSTILE PARSER surface -- small input can
declare a huge output):
 * one organism per task, threaded through the whole parse;
 * every record charges at least 1 + the persistence surcharge on
   the record counter -- a runaway record loop burns out;
 * point-array records charge IN ADVANCE by the DECLARED count before reading a
   single point (believe the worst the input declares), then the count
   is bounds-checked against the real record size (declared>real -> MalformedError);
 * a record size < 8, mis-aligned, or past the buffer is a structural wall
   -> MalformedError -- this also kills a zero-size record loop;
 * the growing SVG output is a live buffer -> cortisol charged as it grows, so a
   tiny metafile that emits gigabytes of SVG trips the memory gate;
 * the depth machinery sleeps here (metafiles are a flat record stream)
   except the DC save/restore stack, which is charged by depth.
Panics are distinguishable: MalformedError / UnsupportedError / Burnout
(serotonin) / LimitExceededError (cortisol).
"""
from ._core import (
    armed, need_organism,
    Homeostasis, DEFAULT, MalformedError, UnsupportedError,
)
from . import _bmp
from . import _png
import math
import struct

# Records in one metafile task: typical drawings have hundreds to tens of
# thousands; a heavy honest one (a CAD plot, a detailed map) ~1M -> x10. Past it
# the record count is feared: a flood of empty records burns out.
_RECORDS_POINT = 10_000_000
import base64

_IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

_XML_ESCAPES = (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ('"', "&quot;"))


class ConverterToSvg:
    """Base: turn arbitrary bytes into an SVG document string, under the organism."""

    fmt = None

    def __init__(self, limits=DEFAULT, org=None):
        self.h = org if org is not None else Homeostasis(limits)
        self._limits = limits
        self._body = []                 # SVG fragments (the live output buffer)
        self._vb = None                 # (min_x, min_y, width, height)
        self._out_bytes = 0             # cortisol accounting for the output buffer
        self._ctm = None                # current world transform (None == identity)

    @staticmethod
    def _esc(s):
        for a, b in _XML_ESCAPES:
            s = s.replace(a, b)
        return s

    def _active_transform(self):
        """The transform in effect for the next emitted shape (None == identity).
        The base has only the world transform; GdiToSvg composes page mapping too."""
        return self._ctm

    def _emit(self, fragment):
        """Append one SVG fragment; charge the growing output as live memory. When
        a transform is active, wrap THIS fragment in its own group -- stateless
        (no group stack to reconcile with SaveDC/RestoreDC), always correct."""
        m = self._active_transform()
        if m is not None:
            fragment = ('<g transform="matrix(%g %g %g %g %g %g)">%s</g>'
                        % (m + (fragment,)))
        self.h.stress(1)                       # the emission itself is an operation
        self.h.charge(len(fragment))           # output buffer grows and is NOT freed
        self._out_bytes += len(fragment)
        self._body.append(fragment)

    def _set_viewbox(self, min_x, min_y, width, height):
        w = width if width > 0 else 1
        hgt = height if height > 0 else 1
        self._vb = (min_x, min_y, w, hgt)

    def _svg_document(self):
        if self._vb is None:
            self._vb = (0, 0, 1, 1)
        mx, my, w, hgt = self._vb
        head = ('<svg xmlns="http://www.w3.org/2000/svg" '
                'viewBox="%d %d %d %d" width="%d" height="%d">' % (mx, my, w, hgt, w, hgt))
        return head + "".join(self._body) + "</svg>"

    def convert(self, data):
        raise NotImplementedError


# --------------------------------------------------------------------------
# GDI metafile common machinery
# --------------------------------------------------------------------------
# Stock object handles (high bit set): a few we translate.
_STOCK_WHITE_BRUSH = 0
_STOCK_LTGRAY_BRUSH = 1
_STOCK_GRAY_BRUSH = 2
_STOCK_DKGRAY_BRUSH = 3
_STOCK_BLACK_BRUSH = 4
_STOCK_NULL_BRUSH = 5
_STOCK_WHITE_PEN = 6
_STOCK_BLACK_PEN = 7
_STOCK_NULL_PEN = 8

_PS_NULL = 5


class GdiToSvg(ConverterToSvg):
    """Shared GDI state + record-to-SVG translation, independent of WMF/EMF framing."""

    _OBJECTS_POINT = 100_000            # live GDI objects: heavy honest ~10k -> x10

    def __init__(self, limits=DEFAULT, org=None):
        need_organism(org, "GdiToSvg.__init__")   # internal layer, organism must be threaded
        super().__init__(limits, org)
        self._objects = {}             # handle -> ("pen"|"brush", attrs dict)
        self._pen = {"stroke": "#000000", "width": 1, "null": False}
        self._brush = {"fill": "none", "null": True}
        self._cur = (0, 0)             # current point for MoveTo/LineTo
        self._dc_stack = []            # SaveDC/RestoreDC graphics-state stack
        self._text_color = "#000000"   # current text colour (SetTextColor)
        # window->viewport page mapping (composed UNDER the world transform)
        self._page = None              # cached page affine (None == identity)
        self._wo = (0, 0); self._we = None      # window origin / extent
        self._vo = (0, 0); self._ve = None      # viewport origin / extent

    def _active_transform(self):
        p, w = self._page, self._ctm
        if p is None:
            return w
        if w is None:
            return p
        return self._mat_mul(p, w)     # device = page(world(x))

    def _recompute_page(self):
        we, ve = self._we, self._ve
        if we is None or ve is None or we[0] == 0 or we[1] == 0:
            self._page = None
            return
        a = ve[0] / we[0]
        d = ve[1] / we[1]
        e = self._vo[0] - self._wo[0] * a
        f = self._vo[1] - self._wo[1] * d
        if (abs(a - 1) < 1e-9 and abs(d - 1) < 1e-9
                and abs(e) < 1e-9 and abs(f) < 1e-9):
            self._page = None
        else:
            self._page = (a, 0.0, 0.0, d, e, f)

    def _dc_snapshot(self):
        return (self._pen, self._brush, self._cur, self._ctm, self._page,
                self._wo, self._we, self._vo, self._ve)

    def _dc_restore(self, s):
        (self._pen, self._brush, self._cur, self._ctm, self._page,
         self._wo, self._we, self._vo, self._ve) = s

    # ---- colours --------------------------------------------------------
    @staticmethod
    def _colorref(v):
        # COLORREF is 0x00BBGGRR
        r = v & 0xFF
        g = (v >> 8) & 0xFF
        b = (v >> 16) & 0xFF
        return "#%02x%02x%02x" % (r, g, b)

    # ---- object table ---------------------------------------------------
    def _store_object(self, handle, kind, attrs):
        self.h.stress(1)
        self.h.strangeness(len(self._objects) + 1, self._OBJECTS_POINT)   # feared, no wall
        self.h.charge(64)              # a live table entry
        self._objects[handle] = (kind, attrs)

    def _delete_object(self, handle):
        self.h.stress(1)
        obj = self._objects.pop(handle, None)
        if obj is not None:
            self.h.release(64)

    def _select_object(self, handle):
        self.h.stress(1)
        if handle & 0x80000000:
            self._select_stock(handle & 0x7FFFFFFF)
            return
        obj = self._objects.get(handle)
        if obj is None:
            return                     # selecting an unknown handle: ignore, don't crash
        kind, attrs = obj
        if kind == "pen":
            self._pen = attrs
        elif kind == "brush":
            self._brush = attrs

    def _select_stock(self, idx):
        if idx == _STOCK_NULL_PEN:
            self._pen = {"stroke": "none", "width": 0, "null": True}
        elif idx == _STOCK_BLACK_PEN:
            self._pen = {"stroke": "#000000", "width": 1, "null": False}
        elif idx == _STOCK_WHITE_PEN:
            self._pen = {"stroke": "#ffffff", "width": 1, "null": False}
        elif idx == _STOCK_NULL_BRUSH:
            self._brush = {"fill": "none", "null": True}
        elif idx == _STOCK_WHITE_BRUSH:
            self._brush = {"fill": "#ffffff", "null": False}
        elif idx == _STOCK_BLACK_BRUSH:
            self._brush = {"fill": "#000000", "null": False}
        elif idx in (_STOCK_LTGRAY_BRUSH, _STOCK_GRAY_BRUSH, _STOCK_DKGRAY_BRUSH):
            shade = {_STOCK_LTGRAY_BRUSH: "#c0c0c0", _STOCK_GRAY_BRUSH: "#808080",
                     _STOCK_DKGRAY_BRUSH: "#404040"}[idx]
            self._brush = {"fill": shade, "null": False}

    def _make_pen(self, style, width, color):
        return {"stroke": ("none" if (style & 0xFF) == _PS_NULL else self._colorref(color)),
                "width": width if width > 0 else 1,
                "null": (style & 0xFF) == _PS_NULL}

    def _make_brush(self, style, color):
        # BS_SOLID=0, BS_NULL/BS_HOLLOW=1, BS_HATCHED=2 (hatch -> flat colour for now)
        if style == 1:
            return {"fill": "none", "null": True}
        return {"fill": self._colorref(color), "null": False}

    # ---- style + shape emission ----------------------------------------
    def _style(self):
        p, b = self._pen, self._brush
        return 'fill="%s" stroke="%s" stroke-width="%d"' % (
            b["fill"], p["stroke"], p["width"])

    def _polyline(self, pts, closed):
        # advance-charge already done by caller (declared count); here charge the
        # actual emission coarsely.
        if not pts:
            return
        self.h.stress(1 + len(pts) // 32)
        d = "M%d %d" % pts[0] + "".join(" L%d %d" % q for q in pts[1:])
        if closed:
            d += " Z"
        self._emit('<path d="%s" %s/>' % (d, self._style()))

    def _rect(self, l, t, r, b):
        self.h.stress(1)
        self._emit('<rect x="%d" y="%d" width="%d" height="%d" %s/>' % (
            l, t, abs(r - l), abs(b - t), self._style()))

    def _ellipse(self, l, t, r, b):
        self.h.stress(1)
        cx = (l + r) // 2
        cy = (t + b) // 2
        rx = abs(r - l) // 2
        ry = abs(b - t) // 2
        self._emit('<ellipse cx="%d" cy="%d" rx="%d" ry="%d" %s/>' % (
            cx, cy, rx, ry, self._style()))

    def _text(self, x, y, s):
        self.h.stress(1 + len(s) // 32)
        self._emit('<text x="%d" y="%d" fill="%s">%s</text>' % (
            x, y, self._text_color, self._esc(s)))

    def _roundrect(self, l, t, r, b, rx, ry):
        self.h.stress(1)
        self._emit('<rect x="%d" y="%d" width="%d" height="%d" rx="%d" ry="%d" %s/>' % (
            min(l, r), min(t, b), abs(r - l), abs(b - t),
            abs(rx) // 2, abs(ry) // 2, self._style()))

    def _arc(self, l, t, r, b, sx, sy, ex, ey, mode):
        """Arc / Pie / Chord on the ellipse inscribed in (l,t,r,b). The start/end
        points give radials from the centre; we sweep counterclockwise (the GDI
        default). Only the sweep DIRECTION is a convention -- the geometry (centre,
        radii, endpoints) is exact."""
        self.h.stress(2)
        cx = (l + r) / 2.0
        cy = (t + b) / 2.0
        rx = abs(r - l) / 2.0
        ry = abs(b - t) / 2.0
        if rx < 0.5 or ry < 0.5:
            return
        ts = math.atan2((sy - cy) / ry, (sx - cx) / rx)
        te = math.atan2((ey - cy) / ry, (ex - cx) / rx)
        p0x = cx + rx * math.cos(ts); p0y = cy + ry * math.sin(ts)
        p1x = cx + rx * math.cos(te); p1y = cy + ry * math.sin(te)
        span = ts - te                         # CCW from start: angle decreases
        while span < 0:
            span += 2 * math.pi
        large = 1 if span > math.pi else 0
        sweep = 0                              # 0 = counterclockwise in SVG y-down
        d = "M%.2f %.2f A%.2f %.2f 0 %d %d %.2f %.2f" % (
            p0x, p0y, rx, ry, large, sweep, p1x, p1y)
        if mode == "pie":
            d += " L%.2f %.2f Z" % (cx, cy)
        elif mode == "chord":
            d += " Z"
        if mode == "arc":                      # open curve: stroke only
            style = 'fill="none" stroke="%s" stroke-width="%d"' % (
                self._pen["stroke"], self._pen["width"])
        else:
            style = self._style()
        self._emit('<path d="%s" %s/>' % (d, style))

    def _emit_dib(self, xd, yd, cxd, cyd, data, off, end,
                  off_bmi, cb_bmi, off_bits, cb_bits):
        """Embed a device-independent bitmap from a metafile blit record as a
        base64 PNG <image>. Pure integration of existing parts: reassemble a packed
        DIB (BMI + bits), decode it with DibDecoder UNDER THE SAME ORGANISM (section
        8 -- a huge embedded image is a bomb and must be charged against this task's
        budget), re-encode as PNG, base64, emit. Offsets are untrusted -> every slice
        is bounds-checked; a malformed/unsupported embed is skipped (conversion goes
        on), but an organism panic (Burnout / LimitExceeded) propagates."""
        self.h.stress(1)
        b0 = off + off_bmi
        b1 = b0 + cb_bmi
        p0 = off + off_bits
        p1 = p0 + cb_bits
        if (off_bmi < 0 or off_bits < 0 or cb_bmi < 12 or cb_bits < 0
                or b0 < off or b1 > end or p0 < off or p1 > end):
            return                              # malformed embed -> skip, keep going
        self.h.stress(1 + (cb_bmi + cb_bits) // 64)   # advance-charge declared sizes
        packed = bytes(data[b0:b1]) + bytes(data[p0:p1])
        try:
            w, h, pf, buf = _bmp.DibDecoder().decode_raw(
                packed, self._limits, None, self.h)     # shared organism threaded in
            png = _png._encode_png_raw(w, h, pf, bytes(buf), self._limits, homeostasis=self.h)
        except (MalformedError, UnsupportedError):
            return                              # broken/unsupported picture -> skip
        b64 = base64.b64encode(png).decode("ascii")
        self._emit('<image x="%d" y="%d" width="%d" height="%d" '
                   'preserveAspectRatio="none" '
                   'href="data:image/png;base64,%s"/>'
                   % (xd, yd, abs(cxd) or 1, abs(cyd) or 1, b64))

    # ---- little-endian readers (shared: both metafile formats are LE) ----
    @staticmethod
    def _u16(d, o):
        return d[o] | (d[o + 1] << 8)

    @staticmethod
    def _i16(d, o):
        v = d[o] | (d[o + 1] << 8)
        return v - 0x10000 if v & 0x8000 else v

    @staticmethod
    def _u32(d, o):
        return d[o] | (d[o + 1] << 8) | (d[o + 2] << 16) | (d[o + 3] << 24)

    @staticmethod
    def _i32(d, o):
        v = d[o] | (d[o + 1] << 8) | (d[o + 2] << 16) | (d[o + 3] << 24)
        return v - 0x100000000 if v & 0x80000000 else v

    @staticmethod
    def _f32(d, o):
        return struct.unpack_from("<f", bytes(d[o:o + 4]))[0]

    # ---- world transform (GDI XFORM maps 1:1 to SVG matrix) --------------
    # GDI:  x' = m11*x + m21*y + dx ,  y' = m12*x + m22*y + dy
    # SVG matrix(a b c d e f): x' = a*x + c*y + e ,  y' = b*x + d*y + f
    #   => matrix(m11 m12 m21 m22 dx dy) -- same six fields, in order.
    @staticmethod
    def _mat_mul(p, q):
        """Compose 2x3 affines: returns p . q (q applied first)."""
        a1, b1, c1, d1, e1, f1 = p
        a2, b2, c2, d2, e2, f2 = q
        return (a1 * a2 + c1 * b2, b1 * a2 + d1 * b2,
                a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
                a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1)

    def _read_xform(self, data, o):
        return tuple(self._f32(data, o + 4 * i) for i in range(6))

    def _set_ctm(self, m):
        a, b, c, d, e, f = m
        if (abs(a - 1) < 1e-9 and abs(d - 1) < 1e-9 and abs(b) < 1e-9
                and abs(c) < 1e-9 and abs(e) < 1e-9 and abs(f) < 1e-9):
            self._ctm = None                    # identity -> no wrapping
        else:
            self._ctm = m

    def _set_world(self, m, mode):
        """mode None = SetWorldTransform (replace); 1/2/3 = ModifyWorldTransform
        (identity / left-multiply / right-multiply)."""
        self.h.stress(1)
        if not all(math.isfinite(x) for x in m):
            return                              # non-finite matrix: ignore, keep current
        if mode is None:
            self._set_ctm(m)
        elif mode == 1:                         # MWT_IDENTITY
            self._ctm = None
        elif mode == 2:                         # MWT_LEFTMULTIPLY: m . current
            self._set_ctm(self._mat_mul(m, self._ctm or _IDENTITY))
        elif mode == 3:                         # MWT_RIGHTMULTIPLY: current . m
            self._set_ctm(self._mat_mul(self._ctm or _IDENTITY, m))
        # unknown mode: ignore

    # ---- implicit-slot object creation (WMF: no explicit handle) ---------
    def _add_object(self, kind, attrs):
        slot = 0
        while slot in self._objects:
            slot += 1
        self._store_object(slot, kind, attrs)

    # ---- shared record driver -------------------------------------------
    # Subclass sets _REC_HDR / _REC_MIN / _REC_ALIGN and implements
    # _next_record(data, off) -> (func, rsize_bytes, body_off),
    # _is_eof(func) -> bool, _dispatch(func, data, off, body, end).
    _REC_HDR = 8
    _REC_MIN = 8
    _REC_ALIGN = 3

    def _run(self, data, off):
        n = len(data)
        while off + self._REC_HDR <= n:
            self.h.stress(1)                        # min-1 + persistence per record
            self.h.fear_total("metafile_records", 1, _RECORDS_POINT)
            func, rsize, body = self._next_record(data, off)
            # structural wall: size sane, aligned, in-bounds. This also
            # kills a zero/undersized record loop (offset can't fail to advance).
            if rsize < self._REC_MIN or (rsize & self._REC_ALIGN) or off + rsize > n:
                raise MalformedError("%s: bad record size at offset %d"
                                     % (self.fmt, off))
            if self._is_eof(func):
                break
            self._dispatch(func, data, off, body, off + rsize)
            off += rsize
        return self._svg_document()


# --------------------------------------------------------------------------
# EMF
# --------------------------------------------------------------------------
_EMR_POLYGON = 3
_EMR_POLYLINE = 4
_EMR_SETWINDOWEXTEX = 9
_EMR_SETWINDOWORGEX = 10
_EMR_SETVIEWPORTEXTEX = 11
_EMR_SETVIEWPORTORGEX = 12
_EMR_EOF = 14
_EMR_SETTEXTCOLOR = 24
_EMR_MOVETOEX = 27
_EMR_SAVEDC = 33
_EMR_RESTOREDC = 34
_EMR_SETWORLDTRANSFORM = 35
_EMR_MODIFYWORLDTRANSFORM = 36
_EMR_SELECTOBJECT = 37
_EMR_CREATEPEN = 38
_EMR_CREATEBRUSHINDIRECT = 39
_EMR_DELETEOBJECT = 40
_EMR_ELLIPSE = 42
_EMR_RECTANGLE = 43
_EMR_ROUNDRECT = 44
_EMR_ARC = 45
_EMR_CHORD = 46
_EMR_PIE = 47
_EMR_LINETO = 54
_EMR_BITBLT = 76
_EMR_STRETCHBLT = 77
_EMR_SETDIBITSTODEVICE = 79
_EMR_STRETCHDIBITS = 81
_EMR_EXTTEXTOUTA = 83
_EMR_EXTTEXTOUTW = 84
_EMR_POLYGON16 = 86
_EMR_POLYLINE16 = 87
_EMR_EXTCREATEPEN = 95

_EMF_SIGNATURE = b" EMF"                # dSignature 0x464D4520 at header offset 40


class EmfToSvg(GdiToSvg):
    fmt = "emf"
    _REC_HDR = 8
    _REC_MIN = 8
    _REC_ALIGN = 3                       # EMR records are DWORD-aligned

    @classmethod
    def sniff(cls, data):
        return (len(data) >= 44
                and data[0:4] == b"\x01\x00\x00\x00"      # iType == EMR_HEADER
                and data[40:44] == _EMF_SIGNATURE)

    def convert(self, data):
        self.h.stress(1)
        n = len(data)
        if not self.sniff(data):
            raise MalformedError("not an EMF")
        if n < 88:
            raise MalformedError("EMF: header truncated")
        hsize = self._u32(data, 4)
        if hsize < 88 or hsize > n or (hsize & 3):
            raise MalformedError("EMF: bad header size")
        l = self._i32(data, 8); t = self._i32(data, 12)
        r = self._i32(data, 16); b = self._i32(data, 20)
        # rclBounds is INCLUSIVE-inclusive (MS-EMF 2.2.9): (0,0)-(3,2) is 4x3
        self._set_viewbox(l, t, r - l + 1, b - t + 1)
        return self._run(data, hsize)

    def _next_record(self, data, off):
        return self._u32(data, off), self._u32(data, off + 4), off + 8

    @staticmethod
    def _is_eof(func):
        return func == _EMR_EOF

    def _dispatch(self, itype, data, off, body, end):
        def i32(o):
            if o + 4 > end:
                raise MalformedError("EMF: field past record end")
            return self._i32(data, o)

        def u32(o):
            if o + 4 > end:
                raise MalformedError("EMF: field past record end")
            return self._u32(data, o)

        if itype == _EMR_MOVETOEX:
            self._cur = (i32(off + 8), i32(off + 12))
        elif itype == _EMR_SETWINDOWEXTEX:
            self._we = (i32(off + 8), i32(off + 12)); self._recompute_page()
        elif itype == _EMR_SETWINDOWORGEX:
            self._wo = (i32(off + 8), i32(off + 12)); self._recompute_page()
        elif itype == _EMR_SETVIEWPORTEXTEX:
            self._ve = (i32(off + 8), i32(off + 12)); self._recompute_page()
        elif itype == _EMR_SETVIEWPORTORGEX:
            self._vo = (i32(off + 8), i32(off + 12)); self._recompute_page()
        elif itype == _EMR_LINETO:
            p = (i32(off + 8), i32(off + 12))
            self._polyline([self._cur, p], closed=False)
            self._cur = p
        elif itype in (_EMR_POLYGON, _EMR_POLYLINE, _EMR_POLYGON16, _EMR_POLYLINE16):
            bits16 = itype in (_EMR_POLYGON16, _EMR_POLYLINE16)
            closed = itype in (_EMR_POLYGON, _EMR_POLYGON16)
            self._poly(data, off, end, bits16, closed)
        elif itype == _EMR_RECTANGLE:
            self._rect(i32(off + 8), i32(off + 12), i32(off + 16), i32(off + 20))
        elif itype == _EMR_ELLIPSE:
            self._ellipse(i32(off + 8), i32(off + 12), i32(off + 16), i32(off + 20))
        elif itype == _EMR_ROUNDRECT:
            # rclBox(16) + szlCorner (cx,cy)
            self._roundrect(i32(off + 8), i32(off + 12), i32(off + 16), i32(off + 20),
                            u32(off + 24), u32(off + 28))
        elif itype in (_EMR_ARC, _EMR_CHORD, _EMR_PIE):
            # rclBox(16) + ptlStart(8) + ptlEnd(8)
            mode = "arc" if itype == _EMR_ARC else ("pie" if itype == _EMR_PIE else "chord")
            self._arc(i32(off + 8), i32(off + 12), i32(off + 16), i32(off + 20),
                      i32(off + 24), i32(off + 28), i32(off + 32), i32(off + 36), mode)
        elif itype == _EMR_SETTEXTCOLOR:
            self._text_color = self._colorref(u32(off + 8))
        elif itype == _EMR_STRETCHDIBITS:
            # dest (xDest,yDest)@24/28  (cxDest,cyDest)@72/76 ; DIB offsets @48..63
            if off + 80 > end:
                raise MalformedError("EMF: STRETCHDIBITS header past record")
            self._emit_dib(i32(off + 24), i32(off + 28), i32(off + 72), i32(off + 76),
                           data, off, end,
                           u32(off + 48), u32(off + 52), u32(off + 56), u32(off + 60))
        elif itype in (_EMR_BITBLT, _EMR_STRETCHBLT):
            # BitBlt and StretchBlt share dest@24..39 and DIB offsets @84..99
            if off + 100 > end:
                raise MalformedError("EMF: BITBLT/STRETCHBLT header past record")
            self._emit_dib(i32(off + 24), i32(off + 28), i32(off + 32), i32(off + 36),
                           data, off, end,
                           u32(off + 84), u32(off + 88), u32(off + 92), u32(off + 96))
        elif itype == _EMR_SETDIBITSTODEVICE:
            # like STRETCHDIBITS but no dest extent: place 1:1 at (xDest,yDest),
            # size = (cxSrc,cySrc). DIB offsets @48..63 (same as STRETCHDIBITS).
            if off + 76 > end:
                raise MalformedError("EMF: SETDIBITSTODEVICE header past record")
            self._emit_dib(i32(off + 24), i32(off + 28), i32(off + 40), i32(off + 44),
                           data, off, end,
                           u32(off + 48), u32(off + 52), u32(off + 56), u32(off + 60))
        elif itype in (_EMR_EXTTEXTOUTA, _EMR_EXTTEXTOUTW):
            self._ext_text_out(data, off, end, wide=(itype == _EMR_EXTTEXTOUTW))
        elif itype == _EMR_CREATEPEN:
            handle = u32(off + 8)
            style = u32(off + 12)
            width = i32(off + 16)                   # lopnWidth.x
            color = u32(off + 24)
            self._store_object(handle, "pen", self._make_pen(style, width, color))
        elif itype == _EMR_EXTCREATEPEN:
            # ihPen(8) offBmi/cbBmi/offBits/cbBits(12..27) EXTLOGPEN@28:
            # style(28) width(32) brushStyle(36) color(40) hatch(44)
            handle = u32(off + 8)
            style = u32(off + 28)
            width = u32(off + 32)
            color = u32(off + 40)
            self._store_object(handle, "pen", self._make_pen(style, width, color))
        elif itype == _EMR_CREATEBRUSHINDIRECT:
            handle = u32(off + 8)
            style = u32(off + 12)
            color = u32(off + 16)
            self._store_object(handle, "brush", self._make_brush(style, color))
        elif itype == _EMR_SELECTOBJECT:
            self._select_object(u32(off + 8))
        elif itype == _EMR_DELETEOBJECT:
            self._delete_object(u32(off + 8))
        elif itype == _EMR_SAVEDC:
            with self.h.descend():                  # depth-charged
                self._dc_stack.append(self._dc_snapshot())
        elif itype == _EMR_RESTOREDC:
            if self._dc_stack:
                self._dc_restore(self._dc_stack.pop())
        elif itype == _EMR_SETWORLDTRANSFORM:
            if off + 8 + 24 > end:
                raise MalformedError("EMF: world transform past record end")
            self._set_world(self._read_xform(data, off + 8), mode=None)
        elif itype == _EMR_MODIFYWORLDTRANSFORM:
            if off + 8 + 24 + 4 > end:
                raise MalformedError("EMF: modify transform past record end")
            m = self._read_xform(data, off + 8)
            self._set_world(m, mode=self._u32(data, off + 32))
        # any other record: already charged min-1+persistence above; skip its body.

    def _poly(self, data, off, end, bits16, closed):
        # layout: iType(4) nSize(4) rclBounds(16) count(4) points[]
        base = off + 8 + 16
        if base + 4 > end:
            raise MalformedError("EMF poly: header past record end")
        count = self._u32(data, base)
        self.h.bit_gate(count)                      # cheap gate before trusting it
        self.h.stress(count)                        # advance-charge DECLARED
        ptsize = 4 if bits16 else 8
        p = base + 4
        if p + count * ptsize > end:                # declared more than the record holds
            raise MalformedError("EMF poly: point count exceeds record")
        pts = []
        for _ in range(count):
            if bits16:
                pts.append((self._i16(data, p), self._i16(data, p + 2)))
            else:
                pts.append((self._i32(data, p), self._i32(data, p + 4)))
            p += ptsize
        self._polyline(pts, closed)

    def _ext_text_out(self, data, off, end, wide):
        # EMRTEXT @ off+36: ptlReference(8) nChars(4) offString(4) ...
        if off + 52 > end:
            raise MalformedError("EMF text: header past record end")
        refx = self._i32(data, off + 36)
        refy = self._i32(data, off + 40)
        nchars = self._u32(data, off + 44)
        offstr = self._u32(data, off + 48)          # relative to record start
        self.h.bit_gate(nchars)
        self.h.stress(nchars)                       # advance-charge declared
        nbytes = nchars * (2 if wide else 1)
        s_start = off + offstr
        if offstr < 8 or s_start < off or s_start + nbytes > end:
            raise MalformedError("EMF text: string past record end")
        raw = bytes(data[s_start:s_start + nbytes])
        text = raw.decode("utf-16-le", "replace") if wide else raw.decode("latin-1")
        self._text(refx, refy, text)


# --------------------------------------------------------------------------
# WMF
# --------------------------------------------------------------------------
# WMF quirks vs EMF (handled here, not in the shared base):
#  * records are framed as rdSize(4, in WORDS) + rdFunction(2) + params;
#  * coordinates are 16-bit and several records store them REVERSED -- MoveTo/
#    LineTo/SetWindowOrg are (Y, X); Rectangle/Ellipse are (bottom,right,top,left);
#  * objects have NO explicit handle: each Create* takes the next free slot, so
#    EVERY create (incl. fonts we don't render) must consume a slot or SelectObject
#    indices drift -- we allocate a slot for each.
_META_EOF = 0x0000
_META_SETTEXTCOLOR = 0x0209
_META_SETWINDOWORG = 0x020B
_META_SETWINDOWEXT = 0x020C
_META_LINETO = 0x0213
_META_MOVETO = 0x0214
_META_POLYGON = 0x0324
_META_POLYLINE = 0x0325
_META_POLYPOLYGON = 0x0538
_META_ELLIPSE = 0x0418
_META_RECTANGLE = 0x041B
_META_ROUNDRECT = 0x061C
_META_TEXTOUT = 0x0521
_META_SELECTOBJECT = 0x012D
_META_DELETEOBJECT = 0x01F0
_META_CREATEPENINDIRECT = 0x02FA
_META_CREATEFONTINDIRECT = 0x02FB
_META_CREATEBRUSHINDIRECT = 0x02FC

_WMF_PLACEABLE = b"\xd7\xcd\xc6\x9a"    # key 0x9AC6CDD7, little-endian


class WmfToSvg(GdiToSvg):
    fmt = "wmf"
    _REC_HDR = 6
    _REC_MIN = 6                         # 3 words: rdSize(2w) + rdFunction(1w)
    _REC_ALIGN = 1                       # word units -> byte size always even

    @classmethod
    def sniff(cls, data):
        if len(data) >= 22 and data[0:4] == _WMF_PLACEABLE:
            return True
        if len(data) >= 18:
            mt_type = data[0] | (data[1] << 8)
            hdr_words = data[2] | (data[3] << 8)
            version = data[4] | (data[5] << 8)
            return mt_type in (1, 2) and hdr_words == 9 and version in (0x100, 0x300)
        return False

    def __init__(self, limits=DEFAULT, org=None):
        need_organism(org, "WmfToSvg.__init__")   # internal layer, organism must be threaded
        super().__init__(limits, org)
        self._pl_bounds = None
        self._win_org = None
        self._win_ext = None

    def convert(self, data):
        self.h.stress(1)
        n = len(data)
        if not self.sniff(data):
            raise MalformedError("not a WMF")
        off = 0
        if n >= 22 and data[0:4] == _WMF_PLACEABLE:
            l = self._i16(data, 6); t = self._i16(data, 8)
            r = self._i16(data, 10); b = self._i16(data, 12)
            self._pl_bounds = (l, t, r, b)
            self._set_viewbox(l, t, r - l, b - t)
            off = 22
        if off + 18 > n:
            raise MalformedError("WMF: header truncated")
        mt_type = self._u16(data, off)
        hdr_words = self._u16(data, off + 2)
        if mt_type not in (1, 2) or hdr_words != 9:
            raise MalformedError("WMF: bad header")
        return self._run(data, off + hdr_words * 2)

    def _next_record(self, data, off):
        return self._u16(data, off + 4), self._u32(data, off) * 2, off + 6

    @staticmethod
    def _is_eof(func):
        return func == _META_EOF

    def _refresh_viewbox(self):
        if self._win_org and self._win_ext:
            ox, oy = self._win_org
            w, hgt = self._win_ext
            self._set_viewbox(ox, oy, abs(w), abs(hgt))

    def _dispatch(self, func, data, off, body, end):
        def s16(o):
            if o + 2 > end:
                raise MalformedError("WMF: field past record end")
            return self._i16(data, o)

        def u16(o):
            if o + 2 > end:
                raise MalformedError("WMF: field past record end")
            return self._u16(data, o)

        def u32(o):
            if o + 4 > end:
                raise MalformedError("WMF: field past record end")
            return self._u32(data, o)

        if func == _META_SETWINDOWORG:                  # (Y, X)
            self._win_org = (s16(body + 2), s16(body))
            self._refresh_viewbox()
        elif func == _META_SETWINDOWEXT:                # (height, width)
            self._win_ext = (s16(body + 2), s16(body))
            self._refresh_viewbox()
        elif func == _META_MOVETO:                      # (Y, X)
            self._cur = (s16(body + 2), s16(body))
        elif func == _META_LINETO:                      # (Y, X)
            p = (s16(body + 2), s16(body))
            self._polyline([self._cur, p], closed=False)
            self._cur = p
        elif func in (_META_POLYLINE, _META_POLYGON):
            self._wmf_poly(data, body, end, closed=(func == _META_POLYGON))
        elif func == _META_POLYPOLYGON:
            self._wmf_polypolygon(data, body, end)
        elif func == _META_RECTANGLE:                   # (bottom, right, top, left)
            self._rect(s16(body + 6), s16(body + 4), s16(body + 2), s16(body))
        elif func == _META_ELLIPSE:
            self._ellipse(s16(body + 6), s16(body + 4), s16(body + 2), s16(body))
        elif func == _META_ROUNDRECT:                   # (h, w, bottom, right, top, left)
            self._rect(s16(body + 10), s16(body + 8), s16(body + 6), s16(body + 4))
        elif func == _META_CREATEPENINDIRECT:           # style, width.x, width.y, color
            self._add_object("pen", self._make_pen(u16(body), s16(body + 2), u32(body + 6)))
        elif func == _META_CREATEBRUSHINDIRECT:         # style, color, hatch
            self._add_object("brush", self._make_brush(u16(body), u32(body + 2)))
        elif func == _META_CREATEFONTINDIRECT:
            self._add_object("font", None)              # keep slot indices aligned
        elif func == _META_SELECTOBJECT:
            self._select_object(u16(body))
        elif func == _META_DELETEOBJECT:
            self._delete_object(u16(body))
        elif func == _META_SETTEXTCOLOR:
            self._text_color = self._colorref(u32(body))
        elif func == _META_TEXTOUT:                     # count, string, Y, X
            self._wmf_textout(data, body, end)
        # any other record: charged min-1+persistence in _run; body skipped.

    def _wmf_poly(self, data, body, end, closed):
        count = self._i16(data, body) if body + 2 <= end else 0
        if count < 0:
            raise MalformedError("WMF poly: negative count")
        self.h.stress(count)                            # advance by DECLARED
        p = body + 2
        if p + count * 4 > end:
            raise MalformedError("WMF poly: points exceed record")
        pts = []
        for _ in range(count):
            pts.append((self._i16(data, p), self._i16(data, p + 2)))
            p += 4
        self._polyline(pts, closed)

    def _wmf_polypolygon(self, data, body, end):
        n_polys = self._i16(data, body) if body + 2 <= end else 0
        if n_polys < 0:
            raise MalformedError("WMF polypolygon: negative count")
        self.h.stress(1 + n_polys)
        counts = []
        p = body + 2
        for _ in range(n_polys):
            if p + 2 > end:
                raise MalformedError("WMF polypolygon: count array past record")
            counts.append(self._i16(data, p))
            p += 2
        for c in counts:
            if c < 0:
                raise MalformedError("WMF polypolygon: negative sub-count")
            self.h.stress(c)                            # advance-charge each polygon
            if p + c * 4 > end:
                raise MalformedError("WMF polypolygon: points exceed record")
            pts = []
            for _ in range(c):
                pts.append((self._i16(data, p), self._i16(data, p + 2)))
                p += 4
            self._polyline(pts, closed=True)

    def _wmf_textout(self, data, body, end):
        count = self._i16(data, body) if body + 2 <= end else 0
        if count < 0:
            raise MalformedError("WMF textout: negative length")
        self.h.stress(1 + count // 32)
        s_off = body + 2
        if s_off + count > end:
            raise MalformedError("WMF textout: string past record")
        text = bytes(data[s_off:s_off + count]).decode("latin-1")
        pad = count + (count & 1)
        yo = s_off + pad
        if yo + 4 > end:
            raise MalformedError("WMF textout: coords past record")
        y = self._i16(data, yo)
        x = self._i16(data, yo + 2)
        self._text(x, y, text)
