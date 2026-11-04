# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""CFF outlines: the Type 2 charstring interpreter and CffFace.

Written from Adobe Technical Notes #5176 (CFF) and #5177 (Type 2 Charstrings).
The container (table directory, cmap, advances) is _sfnt; this module turns the
'CFF ' table into glyph paths in THIS library's own command-tuple format
(("M",x,y),("L",x,y),("C",..6..),("Z",)). Downstream flatten_path /
fill_polygons_aa do the rest -- we add no geometry code.

Coordinates come out in raw font units (Y-up, as in the font). The caller scales
by size/unitsPerEm and flips Y when placing the glyph.

The same interpreter now reads FOREIGN fonts (system fonts, caller files), so it is
armed for hostile data:
  * every operator costs a tick and every subroutine call descends one shared
    nesting level (cycles and bottomless subr chains burn out emergently);
  * the op count of ONE glyph is feared past its point (a glyph that runs forever
    through subroutines dies in a fraction of a second instead of minutes);
  * the growing path is charged as cortisol in batches, before it grows;
  * the operand stack past the spec's 48 is feared (the stack is memory too);
  * INDEXes are lazy views: nothing is copied per glyph, nothing up front.
"""

import struct

from ._core import need_organism
from ._sfnt import FontError, SfntFace, font_backstop, _u16


# Points (typical / heavy-honest -> x10)
_P_DICT_BYTES = 20_000     # a Top/Private/FD DICT: 50-500 B, heavy ~2 KB
_P_FDS = 2_560             # FDs of a CID font: ~20, heavy 255 (FDSelect is a byte)
_P_FD_RANGES = 50_000      # FDSelect fmt 3 ranges: hundreds, heavy ~5k
_P_CS_OPS = 50_000         # charstring ops for ONE glyph incl. subrs: 50-1000, heavy ~5k
_P_CS_STACK = 480          # operand stack: the spec allows 48
_P_TASK_OPS = 15_000_000   # charstring ops in ONE task: a dense CJK page is ~3000
                           # glyphs x ~400 = ~1.2M (heavy honest) -> x10. Catches the
                           # font whose every glyph sits just under _P_CS_OPS
_CS_OPS_BATCH = 1024       # how often the per-glyph op count is feared
_CS_TICK_EVERY = 8         # one tick per this many ops: an op is mass work;
                           # the teeth are the per-glyph op fear, not the op price
_SEG_BYTES = 256           # one path tuple of floats, rounded toward danger
_SEG_BATCH = 256           # path growth is charged per this many segments


# --------------------------------------------------------------------------
# CFF INDEX / DICT primitives
# --------------------------------------------------------------------------
class _Index:
    """A CFF INDEX read lazily: len() and [i] slice the data on demand (a
    memoryview, so nothing is copied). Offsets are checked when an item is taken."""
    __slots__ = ("d", "count", "osz", "oo", "base", "end")

    def __init__(self, d, o):
        self.d = d
        self.count = _u16(d, o)
        o += 2
        if self.count == 0:
            self.osz = 0
            self.oo = self.base = o
            self.end = o
            return
        osz = d[o]
        o += 1
        if osz < 1 or osz > 4:
            raise FontError("bad INDEX offSize")
        self.osz = osz
        self.oo = o
        if o + (self.count + 1) * osz > len(d):
            raise FontError("INDEX offsets out of bounds")
        self.base = o + (self.count + 1) * osz - 1
        last = self._off(self.count)
        if self._off(0) < 1 or self.base + last > len(d):
            raise FontError("INDEX data out of bounds")
        self.end = self.base + last

    def _off(self, i):
        p = self.oo + i * self.osz
        return int.from_bytes(self.d[p:p + self.osz], "big")

    def __len__(self):
        return self.count

    def __getitem__(self, i):
        if not 0 <= i < self.count:
            raise IndexError(i)
        a = self._off(i)
        b = self._off(i + 1)
        if b < a:
            raise FontError("INDEX offsets not ascending")
        return self.d[self.base + a:self.base + b]


def _parse_dict(b, org):
    """Parse a CFF DICT (Top/Private/FD). Returns {operator: [operands]}."""
    need_organism(org, "_parse_dict")
    org.strangeness(len(b), _P_DICT_BYTES)
    org.stress(1 + (len(b) >> 6))
    ops = {}
    st = []
    i = 0
    n = len(b)
    while i < n:
        c = b[i]
        if c <= 21:                          # operator
            op = c
            i += 1
            if c == 12:
                op = 1200 + b[i]
                i += 1
            ops[op] = st
            st = []
        elif c == 28:
            st.append(struct.unpack_from(">h", b, i + 1)[0]); i += 3
        elif c == 29:
            st.append(struct.unpack_from(">i", b, i + 1)[0]); i += 5
        elif c == 30:                        # real (BCD)
            i += 1
            s = ""
            done = False
            while i < n and not done:
                byte = b[i]; i += 1
                for nib in (byte >> 4, byte & 0xF):
                    if nib <= 9:
                        s += chr(48 + nib)
                    elif nib == 0xa:
                        s += "."
                    elif nib == 0xb:
                        s += "E"
                    elif nib == 0xc:
                        s += "E-"
                    elif nib == 0xe:
                        s += "-"
                    elif nib == 0xf:
                        done = True
                        break
            try:
                st.append(float(s) if s else 0.0)
            except ValueError:
                st.append(0.0)
        elif 32 <= c <= 246:
            st.append(c - 139); i += 1
        elif 247 <= c <= 250:
            st.append((c - 247) * 256 + b[i + 1] + 108); i += 2
        elif 251 <= c <= 254:
            st.append(-(c - 251) * 256 - b[i + 1] - 108); i += 2
        else:
            i += 1                           # reserved -> skip
    return ops


def _int_operand(ops, op, default=None):
    """First operand of a DICT operator as an int offset/size (a real or a huge
    value in a hostile DICT is junk, not a crash)."""
    v = ops.get(op, [default])
    v = v[0] if v else default
    if v is None:
        return None
    if isinstance(v, float) and not (-2.0 ** 31 <= v <= 2.0 ** 31):
        raise FontError("DICT operand out of range")
    return int(v)


def _subr_bias(count):
    if count < 1240:
        return 107
    if count < 33900:
        return 1131
    return 32768


def _decode_blues(bluevals, otherblues):
    """Decode BlueValues/OtherBlues (delta-encoded pairs) into alignment zones.
    Returns [(lo, hi, ref, is_bottom)] in font units. `ref` is the flat/reference
    edge; `is_bottom` marks zones the glyph SITS on (baseline + descenders) whose
    overshoot collapses DOWNWARD onto a line -- those we snap. Top zones (x-height,
    cap: free round caps) are decoded but NOT snapped: pulling a round cap down to
    its reference flattens/eats it (per-point snapping cannot keep the arc smooth
    without full interpolated grid-fitting, which we deliberately do not do)."""
    def cum(arr):
        out = []
        acc = 0
        for i, d in enumerate(arr):
            acc = int(d) if i == 0 else acc + int(d)
            out.append(acc)
        return out

    zones = []
    bv = cum(bluevals) if bluevals else []
    ob = cum(otherblues) if otherblues else []
    for i in range(0, len(bv) - 1, 2):
        lo, hi = bv[i], bv[i + 1]
        if i == 0:
            zones.append((lo, hi, hi, True))     # baseline: sits on the line -> snap
        else:
            zones.append((lo, hi, lo, False))    # x-height/cap: free cap -> keep
    for i in range(0, len(ob) - 1, 2):
        lo, hi = ob[i], ob[i + 1]
        zones.append((lo, hi, hi, True))         # descender line: sits -> snap
    return zones


# --------------------------------------------------------------------------
# CFF font: header, indexes, TopDICT, CharStrings, Private/local subrs, and
# (for CID fonts like Noto) FDArray + FDSelect.
# --------------------------------------------------------------------------
class _CFF:
    def __init__(self, data, org=None):
        # `data` is the raw 'CFF ' table (bytes or a memoryview of the file).
        need_organism(org, "_CFF.__init__")   # internal layer, organism must be threaded
        data = memoryview(data)
        self.d = data
        org.stress(1 + (len(data) >> 12))
        if len(data) < 4:
            raise FontError("CFF header too small")
        hdr_size = data[2]
        p = hdr_size
        p = _Index(data, p).end                      # Name INDEX
        tops = _Index(data, p)                       # Top DICT INDEX
        p = tops.end
        p = _Index(data, p).end                      # String INDEX
        self.gsubrs = _Index(data, p)                # Global Subr INDEX
        self.gbias = _subr_bias(len(self.gsubrs))
        if not len(tops):
            raise FontError("empty Top DICT INDEX")
        top = _parse_dict(tops[0], org)

        cs_off = _int_operand(top, 17)               # CharStrings
        if cs_off is None or not 0 <= cs_off < len(data):
            raise FontError("no CharStrings offset")
        self.charstrings = _Index(data, cs_off)

        self.is_cid = 1230 in top                    # ROS operator -> CID-keyed
        # Per-glyph local subrs + nominalWidthX are keyed by FD for CID fonts,
        # else there is a single Private DICT for the whole font.
        if self.is_cid:
            self._read_fdarray(top, org)
            self._read_fdselect(top, len(self.charstrings), org)
        else:
            lsubrs, nomw, blues = self._read_private(top.get(18), org)
            self._fd_local = [lsubrs]
            self._fd_bias = [_subr_bias(len(lsubrs))]
            self._fd_blues = [blues]
            self._fdselect = None

    def _read_private(self, priv_operand, org):
        """priv_operand = [size, offset]. Returns (local_subrs, nomWidthX, blue_zones).
        Blue zones (BlueValues/OtherBlues) survive subsetting even when per-glyph
        stem hints do not; we use them for zone snapping (overshoot suppression)."""
        if not priv_operand or len(priv_operand) < 2:
            return _EMPTY_INDEX, 0, []
        size = int(priv_operand[0]); off = int(priv_operand[1])
        if off < 0 or size < 0 or off + size > len(self.d):
            raise FontError("Private DICT out of bounds")
        pdict = _parse_dict(self.d[off:off + size], org)
        nomw = pdict.get(21, [0])[0]                 # nominalWidthX
        lsubrs = _EMPTY_INDEX
        if 19 in pdict:                              # local Subrs (offset rel. to Private)
            so = off + _int_operand(pdict, 19, 0)
            if not 0 <= so < len(self.d):
                raise FontError("local Subrs out of bounds")
            lsubrs = _Index(self.d, so)
        blues = _decode_blues(pdict.get(6), pdict.get(7))   # BlueValues, OtherBlues
        return lsubrs, nomw, blues

    def _read_fdarray(self, top, org):
        fdao = _int_operand(top, 1236)               # FDArray
        if fdao is None or not 0 <= fdao < len(self.d):
            raise FontError("CID font without FDArray")
        fddicts = _Index(self.d, fdao)
        org.strangeness(len(fddicts), _P_FDS)
        org.stress(1 + len(fddicts))
        self._fd_local = []
        self._fd_bias = []
        self._fd_nomw = []
        self._fd_blues = []
        for k in range(len(fddicts)):
            fd = _parse_dict(fddicts[k], org)
            lsubrs, nomw, blues = self._read_private(fd.get(18), org)
            self._fd_local.append(lsubrs)
            self._fd_bias.append(_subr_bias(len(lsubrs)))
            self._fd_nomw.append(nomw)
            self._fd_blues.append(blues)
        if not self._fd_local:
            raise FontError("CID font with an empty FDArray")

    def blue_zones(self, gid):
        """Blue zones (font units) for this glyph's FD: list of (lo, hi, ref)."""
        return self._fd_blues[self._fd_of(gid)]

    def _read_fdselect(self, top, nglyphs, org):
        fso = _int_operand(top, 1237)                # FDSelect
        if fso is None or not 0 <= fso < len(self.d):
            raise FontError("CID font without FDSelect")
        o = fso
        d = self.d
        fmt = d[o]
        org.stress(1 + (nglyphs >> 6))
        org.charge(8 * nglyphs)                      # one small int slot per glyph
        sel = [0] * nglyphs
        if fmt == 0:
            for g in range(nglyphs):
                if o + 1 + g < len(d):
                    sel[g] = d[o + 1 + g]
        elif fmt == 3:
            nr = _u16(d, o + 1)
            org.strangeness(nr, _P_FD_RANGES)
            base = o + 3
            if base + nr * 3 + 2 > len(d):            # nr ranges + the u16 sentinel
                raise FontError("FDSelect ranges out of bounds")
            prev = -1
            for r in range(nr):
                first = _u16(d, base + r * 3)
                fd = d[base + r * 3 + 2]
                nxt = _u16(d, base + (r + 1) * 3)
                # spec: ranges start at 0 and strictly ascend -- so their total
                # span is <= nglyphs (already paid above); overlapping ranges
                # would let a 120 KB table spin a billion steps for free
                if (r == 0 and first != 0) or first <= prev or nxt <= first:
                    raise FontError("FDSelect ranges not ascending")
                prev = first
                for g in range(first, min(nxt, nglyphs)):
                    sel[g] = fd
        else:
            raise FontError("unsupported FDSelect fmt %d" % fmt)
        self._fdselect = sel

    def _fd_of(self, gid):
        if self._fdselect is None:
            return 0
        fd = self._fdselect[gid] if 0 <= gid < len(self._fdselect) else 0
        return fd if fd < len(self._fd_local) else 0   # a selector past the FDArray

    # ---- the Type2 charstring interpreter ---------------------------------
    def glyph_path(self, gid, org=None):
        """Interpret the charstring for `gid` into a path (command tuples, font
        units, Y-up). Every operator costs a stress tick; every subr call charges
        nesting; the glyph's op count is feared past its point; the path's growth
        is cortisol -- so a runaway/cyclic charstring burns out instead of hanging
        or eating memory. Charges cortisol: the CALLER scopes it."""
        need_organism(org, "_CFF.glyph_path")   # internal layer, organism must be threaded
        if gid < 0 or gid >= len(self.charstrings):
            return []
        fd = self._fd_of(gid)
        lsubrs = self._fd_local[fd]
        lbias = self._fd_bias[fd]
        gsubrs = self.gsubrs
        gbias = self.gbias

        path = []
        st = []                       # operand stack
        pos = [0.0, 0.0]              # current point (font units)
        state = {"nstems": 0, "width_done": False, "open": False, "ended": False}
        counts = [0, 0]               # ops run, path segments charged for

        def grow():
            """Path growth: cortisol for the next batch of segments, before it."""
            if len(path) >= counts[1]:
                org.charge(_SEG_BATCH * _SEG_BYTES)
                counts[1] += _SEG_BATCH

        def moveto(dx, dy):
            grow()
            if state["open"]:
                path.append(("Z",))
            pos[0] += dx; pos[1] += dy
            path.append(("M", pos[0], pos[1]))
            state["open"] = True

        def lineto(dx, dy):
            grow()
            pos[0] += dx; pos[1] += dy
            path.append(("L", pos[0], pos[1]))

        def curveto(dx1, dy1, dx2, dy2, dx3, dy3):
            grow()
            x1 = pos[0] + dx1; y1 = pos[1] + dy1
            x2 = x1 + dx2;     y2 = y1 + dy2
            x3 = x2 + dx3;     y3 = y2 + dy3
            pos[0] = x3; pos[1] = y3
            path.append(("C", x1, y1, x2, y2, x3, y3))

        def run(code, depth):
            i = 0
            n = len(code)
            while i < n:
                counts[0] += 1
                if not counts[0] % _CS_TICK_EVERY:     # ticks in batches of ops
                    org.stress(1)
                    if not counts[0] % _CS_OPS_BATCH:  # fear THIS glyph's op
                        org.strangeness(counts[0], _P_CS_OPS)   # count, in batches,
                        org.fear_total("charstring ops", _CS_OPS_BATCH, _P_TASK_OPS)
                b0 = code[i]; i += 1
                if b0 >= 32 or b0 == 28:
                    # operand
                    if b0 == 28:
                        st.append(struct.unpack_from(">h", code, i)[0]); i += 2
                    elif b0 < 247:
                        st.append(b0 - 139)
                    elif b0 < 251:
                        st.append((b0 - 247) * 256 + code[i] + 108); i += 1
                    elif b0 < 255:
                        st.append(-(b0 - 251) * 256 - code[i] - 108); i += 1
                    else:                            # 255: 16.16 fixed
                        st.append(struct.unpack_from(">i", code, i)[0] / 65536.0); i += 4
                    if len(st) > 48:                 # past the spec: the stack is memory
                        org.strangeness(len(st), _P_CS_STACK)
                    continue

                # operator
                if b0 in (1, 3, 18, 23):             # h/v stem(hm)
                    if not state["width_done"] and len(st) % 2 == 1:
                        del st[0]
                    state["width_done"] = True
                    state["nstems"] += len(st) // 2
                    st.clear()
                elif b0 in (19, 20):                 # hintmask / cntrmask
                    if not state["width_done"] and len(st) % 2 == 1:
                        del st[0]
                    state["width_done"] = True
                    state["nstems"] += len(st) // 2
                    st.clear()
                    i += (state["nstems"] + 7) // 8   # skip mask bytes
                elif b0 == 21:                        # rmoveto
                    if not state["width_done"] and len(st) > 2:
                        del st[0]
                    state["width_done"] = True
                    moveto(st[0], st[1]); st.clear()
                elif b0 == 22:                        # hmoveto
                    if not state["width_done"] and len(st) > 1:
                        del st[0]
                    state["width_done"] = True
                    moveto(st[0], 0.0); st.clear()
                elif b0 == 4:                         # vmoveto
                    if not state["width_done"] and len(st) > 1:
                        del st[0]
                    state["width_done"] = True
                    moveto(0.0, st[0]); st.clear()
                elif b0 == 5:                         # rlineto
                    j = 0
                    while j + 1 < len(st):
                        lineto(st[j], st[j + 1]); j += 2
                    st.clear()
                elif b0 in (6, 7):                    # hlineto / vlineto (alternating)
                    horiz = (b0 == 6)
                    for v in st:
                        if horiz:
                            lineto(v, 0.0)
                        else:
                            lineto(0.0, v)
                        horiz = not horiz
                    st.clear()
                elif b0 == 8:                         # rrcurveto
                    j = 0
                    while j + 5 < len(st):
                        curveto(*st[j:j + 6]); j += 6
                    st.clear()
                elif b0 == 24:                        # rcurveline: {6}+ then dxd dyd
                    if len(st) < 8 or (len(st) - 2) % 6:
                        raise FontError("rcurveline: %d operands" % len(st))
                    j = 0
                    while j + 5 < len(st) - 2:
                        curveto(*st[j:j + 6]); j += 6
                    lineto(st[j], st[j + 1]); st.clear()
                elif b0 == 25:                        # rlinecurve: {dxa dya}+ then 6
                    if len(st) < 8 or (len(st) - 6) % 2:
                        raise FontError("rlinecurve: %d operands" % len(st))
                    j = 0
                    while j + 1 < len(st) - 6:
                        lineto(st[j], st[j + 1]); j += 2
                    curveto(*st[j:j + 6]); st.clear()
                elif b0 == 26:                        # vvcurveto
                    j = 0
                    dx1 = 0.0
                    if len(st) % 4 == 1:
                        dx1 = st[0]; j = 1
                    while j + 3 < len(st):
                        curveto(dx1, st[j], st[j + 1], st[j + 2], 0.0, st[j + 3])
                        dx1 = 0.0; j += 4
                    st.clear()
                elif b0 == 27:                        # hhcurveto
                    j = 0
                    dy1 = 0.0
                    if len(st) % 4 == 1:
                        dy1 = st[0]; j = 1
                    while j + 3 < len(st):
                        curveto(st[j], dy1, st[j + 1], st[j + 2], st[j + 3], 0.0)
                        dy1 = 0.0; j += 4
                    st.clear()
                elif b0 in (30, 31):                  # vhcurveto / hvcurveto
                    horiz = (b0 == 31)
                    j = 0
                    N = len(st)
                    while j + 3 < N:
                        last = (N - j) == 5
                        df = st[j + 4] if last else 0.0
                        if horiz:
                            curveto(st[j], 0.0, st[j + 1], st[j + 2], df, st[j + 3])
                        else:
                            curveto(0.0, st[j], st[j + 1], st[j + 2], st[j + 3], df)
                        horiz = not horiz
                        j += 4
                    st.clear()
                elif b0 == 10:                        # callsubr
                    idx = int(st.pop()) + lbias
                    if 0 <= idx < len(lsubrs):
                        with org.descend():
                            run(lsubrs[idx], depth + 1)
                        if state["ended"]:                # endchar inside the subr
                            return                        # ends the GLYPH (spec)
                elif b0 == 29:                        # callgsubr
                    idx = int(st.pop()) + gbias
                    if 0 <= idx < len(gsubrs):
                        with org.descend():
                            run(gsubrs[idx], depth + 1)
                        if state["ended"]:
                            return
                elif b0 == 11:                        # return
                    return
                elif b0 == 14:                        # endchar
                    if not state["width_done"] and len(st) in (1, 5):
                        del st[0]
                    state["width_done"] = True
                    if state["open"]:
                        path.append(("Z",))
                        state["open"] = False
                    state["ended"] = True
                    return
                elif b0 == 12:                        # escape (two-byte operators)
                    b1 = code[i]; i += 1
                    _flex(b1, st, curveto)
                    st.clear()
                else:
                    st.clear()                        # unknown -> drop, keep going

        org.stress(1)                            # every glyph costs >= 1
        run(self.charstrings[gid], 0)
        org.fear_total("charstring ops", counts[0] % _CS_OPS_BATCH, _P_TASK_OPS)
        if state["open"]:
            path.append(("Z",))
        return path


_EMPTY_INDEX = _Index(b"\x00\x00", 0)


def _flex(op, st, curveto):
    """flex family (escape ops): each emits two cubic curves."""
    if op == 34:                          # hflex
        curveto(st[0], 0.0, st[1], st[2], st[3], 0.0)
        curveto(st[4], 0.0, st[5], -st[2], st[6], 0.0)
    elif op == 36:                        # hflex1
        curveto(st[0], st[1], st[2], st[3], st[4], 0.0)
        curveto(st[5], 0.0, st[6], st[7], st[8], -(st[1] + st[3] + st[7]))
    elif op == 35:                        # flex
        curveto(st[0], st[1], st[2], st[3], st[4], st[5])
        curveto(st[6], st[7], st[8], st[9], st[10], st[11])
    elif op == 37:                        # flex1
        dx = sum(st[i] for i in (0, 2, 4, 6, 8))
        dy = sum(st[i] for i in (1, 3, 5, 7, 9))
        curveto(st[0], st[1], st[2], st[3], st[4], st[5])
        if abs(dx) > abs(dy):
            curveto(st[6], st[7], st[8], st[9], st[10], -dy)
        else:
            curveto(st[6], st[7], st[8], st[9], -dx, st[10])
    # any other escape op (arithmetic) -> ignored for outline extraction


# --------------------------------------------------------------------------
# The face
# --------------------------------------------------------------------------
class CffFace(SfntFace):
    """A face with CFF outlines (.otf, and the built-in Noto/STIX)."""

    def __init__(self, reader, face_id, org, lock=None):
        need_organism(org, "CffFace.__init__")   # internal layer
        SfntFace.__init__(self, reader, face_id, lock)
        o, l = reader._need("CFF ")
        self.cff = _CFF(memoryview(reader.data)[o:o + l], org)

    @font_backstop
    def glyph_path(self, gid, org):
        need_organism(org, "CffFace.glyph_path")   # internal layer
        with self.lock:                  # the CFF parser reads through shared views
            return self.cff.glyph_path(gid, org)

    def blue_zones(self, gid):
        return self.cff.blue_zones(gid)
