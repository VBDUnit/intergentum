# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""TrueType outlines ('glyf' + 'loca') -> library paths. TrueTypeFace.

Written from the OpenType specification ('glyf', 'loca' chapters) and the Apple
TrueType Reference Manual. Simple glyphs (contours of on/off-curve points, flags
with run-length repeats, delta-coded coordinates) and composite glyphs (components
placed by an offset or by matching two points, scaled by a 2x2 F2Dot14 matrix) are
turned into the library's path tuples. TrueType curves are quadratic; each one is
emitted as the exactly equivalent cubic.

HINTING IS NEVER EXECUTED. The glyph instructions (and 'fpgm'/'prep'/'cvt ') are
a Turing-complete virtual machine; we read their LENGTH and skip them. Outlines are
declarative data -- that is all we interpret.

Vegetative (the file may be hostile):
  * a simple glyph fears its declared contour and point counts BEFORE reading the
    points, and charges the point lists as cortisol before building them;
  * a composite glyph descends one SHARED nesting level per component (self- and
    mutual references burn out on the depth exponent -- no cycle check), and,
    fears the size of what it expands: the points accumulated over
    the whole component tree. That catches the branching bomb (40 copies of a glyph
    made of 40 copies of a glyph...), which depth alone does not see;
  * the per-point work is charged in one batch per contour/glyph, not per point.
"""

import struct

from ._core import need_organism
from ._sfnt import FontError, SfntFace, font_backstop, _u16, _i16, _u32


# Points (typical / heavy-honest -> x10)
_P_CONTOURS = 2_000        # contours in one glyph: 1-10, heavy 100-200 (complex hanzi)
_P_POINTS = 20_000         # points in one simple glyph: 10-150, heavy 1-2k
_P_COMPONENTS = 300        # components of one composite: 2-4, heavy 20-30
_P_TREE_POINTS = 50_000    # points over a whole composite tree: as a glyph, heavy ~5k
_P_TREE_COMPONENTS = 2_000  # components expanded over a whole tree: 2-10, heavy ~100-200
                            # (points alone miss a tree of EMPTY leaves: 300^3 = 27 M
                            # visits, no point among them -- 80 s of CPU, now ~0.1 s)
_P_TASK_COMPONENTS = 2_000_000   # components expanded in ONE task: heavy ~3000 x 50 -> x10
_P_TASK_POINTS = 10_000_000  # points decoded in ONE task: a dense CJK page is ~3000
                             # glyphs x ~300 = ~1M (heavy honest) -> x10. Catches the
                             # font whose every glyph sits just under _P_POINTS
_POINT_SHIFT = 2           # serotonin per decoded point = 1/4: a point is MASS data
                           # (the atom << 1, charged per glyph in one batch); the
                           # teeth are the per-glyph fears above, not the point price
_PT_BYTES = 192            # cortisol per point: flag + coords + (x, y, on) tuple
_SEG_BYTES = 256           # cortisol per emitted path tuple (rounded toward danger)

# composite flags
_ARG_WORDS = 0x0001
_ARGS_XY = 0x0002
_HAVE_SCALE = 0x0008
_MORE = 0x0020
_HAVE_XY_SCALE = 0x0040
_HAVE_2X2 = 0x0080
_SCALED_OFFSET = 0x0800
_UNSCALED_OFFSET = 0x1000

# simple-glyph flags
_ON = 0x01
_X_SHORT = 0x02
_Y_SHORT = 0x04
_REPEAT = 0x08
_X_SAME_POS = 0x10
_Y_SAME_POS = 0x20


def _f2dot14(d, o):
    return _i16(d, o) / 16384.0


class TrueTypeFace(SfntFace):
    """A face with TrueType (quadratic) outlines."""

    def __init__(self, reader, face_id, org, lock=None):
        need_organism(org, "TrueTypeFace.__init__")   # internal layer
        SfntFace.__init__(self, reader, face_id, lock)
        self._lo, self._ll = reader._need("loca")
        self._go, self._gl = reader._need("glyf")
        fmt = reader.index_to_loc_format
        if fmt not in (0, 1):
            raise FontError("indexToLocFormat %d" % fmt)
        self._long = fmt == 1
        org.stress(1)
        # the baseline zone the zone snap uses (as CFF BlueValues' first pair): a
        # glyph sitting on the baseline overshoots it by ~1.5 % of the em
        self._zones = [(-int(round(self.units_per_em * 0.015)), 0, 0, True)]

    # -- loca ---------------------------------------------------------------------
    def _range(self, gid):
        """[start, end) of glyph `gid` inside the file; (0, 0) = empty glyph."""
        d = self.sfnt.data
        if not 0 <= gid < self.num_glyphs:
            return 0, 0
        if self._long:
            p = self._lo + gid * 4
            if p + 8 > self._lo + self._ll:
                return 0, 0                          # loca shorter than the font says
            a, b = _u32(d, p), _u32(d, p + 4)
        else:
            p = self._lo + gid * 2
            if p + 4 > self._lo + self._ll:
                return 0, 0
            a, b = _u16(d, p) * 2, _u16(d, p + 2) * 2
        if a == b:
            return 0, 0
        if b < a or b > self._gl:
            raise FontError("loca entry %d out of order or past glyf" % gid)
        return self._go + a, self._go + b

    # -- outlines -------------------------------------------------------------------
    def _outline(self, gid, org, acc):
        """Contours of `gid` as lists of (x, y, on_curve) points (font units).
        `acc` = [points, components] expanded so far in this glyph's whole tree."""
        org.stress(1)
        a, b = self._range(gid)
        if a == b:
            return []
        if b - a < 10:
            raise FontError("glyph %d shorter than its header" % gid)
        nc = _i16(self.sfnt.data, a)
        if nc >= 0:
            return self._simple(a, b, nc, org, acc)
        return self._composite(a, b, org, acc)

    def _simple(self, a, b, nc, org, acc):
        d = self.sfnt.data
        org.strangeness(nc, _P_CONTOURS)             # fear the declared counts first
        p = a + 10
        if p + 2 * nc + 2 > b:
            raise FontError("contour ends past the glyph")
        ends = struct.unpack_from(">%dH" % nc, d, p) if nc else ()
        for i in range(1, nc):
            if ends[i] <= ends[i - 1]:
                raise FontError("contour ends not increasing")
        npts = ends[-1] + 1 if nc else 0
        org.strangeness(npts, _P_POINTS)
        acc[0] += npts
        org.strangeness(acc[0], _P_TREE_POINTS)
        org.fear_total("glyph points", npts, _P_TASK_POINTS)
        org.stress(1 + (npts >> _POINT_SHIFT))       # the whole decode, up front
        org.charge(npts * _PT_BYTES)                 # the point lists, before them
        p += 2 * nc
        il = _u16(d, p)
        p += 2 + il                                  # instructions: SKIPPED, never run
        if p > b:
            raise FontError("instructions past the glyph")
        # flags (run-length coded): a repeat may never run past the declared points
        flags = bytearray(npts)
        i = 0
        while i < npts:
            if p >= b:
                raise FontError("flags past the glyph")
            f = d[p]
            p += 1
            flags[i] = f
            i += 1
            if f & _REPEAT:
                if p >= b:
                    raise FontError("flag repeat past the glyph")
                r = d[p]
                p += 1
                if i + r > npts:
                    raise FontError("flag repeat runs past the points")
                flags[i:i + r] = bytes((f,)) * r
                i += r
        xs = [0] * npts
        v = 0
        for i in range(npts):
            f = flags[i]
            if f & _X_SHORT:
                if p >= b:
                    raise FontError("x coordinates past the glyph")
                dv = d[p]
                p += 1
                v += dv if f & _X_SAME_POS else -dv
            elif not f & _X_SAME_POS:
                if p + 2 > b:
                    raise FontError("x coordinates past the glyph")
                v += _i16(d, p)
                p += 2
            xs[i] = v
        ys = [0] * npts
        v = 0
        for i in range(npts):
            f = flags[i]
            if f & _Y_SHORT:
                if p >= b:
                    raise FontError("y coordinates past the glyph")
                dv = d[p]
                p += 1
                v += dv if f & _Y_SAME_POS else -dv
            elif not f & _Y_SAME_POS:
                if p + 2 > b:
                    raise FontError("y coordinates past the glyph")
                v += _i16(d, p)
                p += 2
            ys[i] = v
        contours = []
        s = 0
        for e in ends:
            contours.append([(xs[k], ys[k], bool(flags[k] & _ON)) for k in range(s, e + 1)])
            s = e + 1
        return contours

    def _composite(self, a, b, org, acc):
        d = self.sfnt.data
        p = a + 10
        out = []
        n = 0
        while True:
            if p + 4 > b:
                raise FontError("component past the glyph")
            flags = _u16(d, p)
            gi = _u16(d, p + 2)
            p += 4
            n += 1
            org.stress(1)
            org.strangeness(n, _P_COMPONENTS)
            acc[1] += 1                              # every expansion in the tree,
            org.strangeness(acc[1], _P_TREE_COMPONENTS)   # empty leaves included
            org.fear_total("glyph components", 1, _P_TASK_COMPONENTS)
            if flags & _ARG_WORDS:
                if p + 4 > b:
                    raise FontError("component args past the glyph")
                if flags & _ARGS_XY:
                    a1, a2 = _i16(d, p), _i16(d, p + 2)
                else:
                    a1, a2 = _u16(d, p), _u16(d, p + 2)
                p += 4
            else:
                if p + 2 > b:
                    raise FontError("component args past the glyph")
                a1, a2 = d[p], d[p + 1]
                if flags & _ARGS_XY:                 # signed bytes
                    a1 = a1 - 256 if a1 > 127 else a1
                    a2 = a2 - 256 if a2 > 127 else a2
                p += 2
            m00, m01, m10, m11 = 1.0, 0.0, 0.0, 1.0  # x' = m00*x + m10*y ; y' = m01*x + m11*y
            if flags & _HAVE_SCALE:
                if p + 2 > b:
                    raise FontError("component scale past the glyph")
                m00 = m11 = _f2dot14(d, p)
                p += 2
            elif flags & _HAVE_XY_SCALE:
                if p + 4 > b:
                    raise FontError("component scale past the glyph")
                m00, m11 = _f2dot14(d, p), _f2dot14(d, p + 2)
                p += 4
            elif flags & _HAVE_2X2:
                if p + 8 > b:
                    raise FontError("component matrix past the glyph")
                m00, m01 = _f2dot14(d, p), _f2dot14(d, p + 2)
                m10, m11 = _f2dot14(d, p + 4), _f2dot14(d, p + 6)
                p += 8
            with org.descend():                      # one shared depth, before
                child = self._outline(gi, org, acc)  # the child is expanded
            # fear the size of what came back, before copying it
            cn = 0
            for c in child:
                cn += len(c)
            org.stress(1 + (cn >> _POINT_SHIFT))
            org.charge(cn * _PT_BYTES)
            plain = (m00, m01, m10, m11) == (1.0, 0.0, 0.0, 1.0)
            if not plain:
                child = [[(m00 * x + m10 * y, m01 * x + m11 * y, on) for (x, y, on) in c]
                         for c in child]
            if flags & _ARGS_XY:
                dx, dy = a1, a2
                if (flags & _SCALED_OFFSET) and not (flags & _UNSCALED_OFFSET):
                    dx, dy = m00 * a1 + m10 * a2, m01 * a1 + m11 * a2
            else:                                    # match parent point a1 to child a2
                parent = [pt for c in out for pt in c]
                kid = [pt for c in child for pt in c]
                if not (0 <= a1 < len(parent) and 0 <= a2 < len(kid)):
                    raise FontError("component anchor point out of range")
                dx = parent[a1][0] - kid[a2][0]
                dy = parent[a1][1] - kid[a2][1]
            if dx or dy:
                child = [[(x + dx, y + dy, on) for (x, y, on) in c] for c in child]
            out.extend(child)
            if not flags & _MORE:
                break
        return out

    # -- to library path -----------------------------------------------------------
    @font_backstop
    def glyph_path(self, gid, org):
        """The glyph as path tuples (font units, Y-up). Quadratic segments become
        the exact cubic: C1 = P0 + 2/3 (Q - P0), C2 = P2 + 2/3 (Q - P2). Charges
        cortisol (the caller scopes it)."""
        need_organism(org, "TrueTypeFace.glyph_path")   # internal layer
        contours = self._outline(gid, org, [0, 0])
        if contours:
            # the spec's phantom points: the outline is placed so that its xMin sits
            # at the hmtx left side bearing (they agree in most fonts, not in all)
            a, _ = self._range(gid)
            dx = self.sfnt.lsb(gid) - _i16(self.sfnt.data, a + 2)
            if dx:
                contours = [[(x + dx, y, on) for (x, y, on) in c] for c in contours]
        n = 0
        for c in contours:
            n += len(c)
        org.stress(1 + (n >> _POINT_SHIFT))
        org.charge((n + 2 * len(contours)) * _SEG_BYTES)   # the path, before it
        path = []
        for c in contours:
            _contour_to_path(c, path)
        return path

    def blue_zones(self, gid):
        return self._zones


def _contour_to_path(pts, path):
    n = len(pts)
    if n == 0:
        return
    if pts[0][2]:
        start = (pts[0][0], pts[0][1])
        seq = pts[1:]
    elif pts[-1][2]:
        start = (pts[-1][0], pts[-1][1])
        seq = pts[:-1]
    else:                                            # both ends off-curve: the implied
        start = ((pts[-1][0] + pts[0][0]) / 2.0,     # on-curve point between them
                 (pts[-1][1] + pts[0][1]) / 2.0)
        seq = pts
    path.append(("M", start[0], start[1]))
    cur = start
    ctrl = None
    for (x, y, on) in seq:
        if on:
            if ctrl is None:
                path.append(("L", x, y))
            else:
                path.append(_quad(cur, ctrl, (x, y)))
                ctrl = None
            cur = (x, y)
        else:
            if ctrl is not None:                     # two off-curve: implied on-curve
                mid = ((ctrl[0] + x) / 2.0, (ctrl[1] + y) / 2.0)
                path.append(_quad(cur, ctrl, mid))
                cur = mid
            ctrl = (x, y)
    if ctrl is not None:
        path.append(_quad(cur, ctrl, start))
    path.append(("Z",))


def _quad(p0, q, p2):
    return ("C",
            p0[0] + 2.0 / 3.0 * (q[0] - p0[0]), p0[1] + 2.0 / 3.0 * (q[1] - p0[1]),
            p2[0] + 2.0 / 3.0 * (q[0] - p2[0]), p2[1] + 2.0 / 3.0 * (q[1] - p2[1]),
            p2[0], p2[1])
