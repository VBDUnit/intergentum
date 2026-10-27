# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Pair kerning: 'GPOS' (lookup type 2, PairPos formats 1 and 2, also behind a
type 9 extension; the lookups of the 'kern' feature) and the old 'kern' table
(format 0). Written from the OpenType specification.

Nothing is built up front: a pair is looked up by binary search straight in the
table bytes (Coverage, PairSet, ClassDef), so a big table costs nothing until it is
asked, and every query is O(log n). The counts the table declares are checked
against its length before use and feared past their points.

Kerning is OPTIONAL typography: a font whose kerning data is malformed simply draws
without kerning (the face records why) -- the text still renders. Vegetative
exhaustion is never swallowed.
"""
import struct

from ._core import need_organism, Burnout, CortisolOverflow
from ._sfnt import FontError, _u16, _i16, _u32

_P_LOOKUPS = 5_000         # GPOS lookups: 5-50, heavy ~500
_P_LOOKUP_REFS = 20_000    # lookup references of the kern features: 1-20, heavy ~2k
_P_SUBTABLES = 5_000       # subtables of the kern lookups: 1-20, heavy ~500
_P_KERN_PAIRS = 1_000_000  # 'kern' format 0 pairs: 1-5k, heavy ~100k

# ValueRecord field bits (each present field is 2 bytes)
_X_ADVANCE = 0x0004


def _vsize(fmt):
    return 2 * bin(fmt & 0xFF).count("1")


def _x_advance(d, o, fmt):
    """XAdvance of a ValueRecord at d[o] with format `fmt` (0 if absent)."""
    if not fmt & _X_ADVANCE:
        return 0
    off = 2 * bin(fmt & 0x3).count("1")               # XPlacement, YPlacement before
    return _i16(d, o + off)


class Kerner:
    """Pair adjustments of one face (font units, added to the left glyph's
    advance)."""

    def __init__(self, reader, org):
        need_organism(org, "Kerner.__init__")   # internal layer
        self.subtables = []            # [(offset_of_PairPos_subtable)]
        self.pairs = None              # 'kern' format 0: (offset of pairs, count)
        self.error = None
        org.stress(1)
        # each table is read through a view of ITSELF: an offset past the table is
        # an IndexError (-> kerning off), never a silent read of a neighbouring table
        view = memoryview(reader.data)
        try:
            t = reader.table("GPOS")
            if t is not None:
                self.d = view[t[0]:t[0] + t[1]]
                self._read_gpos(0, t[1], org)
            if not self.subtables:
                t = reader.table("kern")
                if t is not None:
                    self.d = view[t[0]:t[0] + t[1]]
                    self._read_kern(0, t[1], org)
        except (Burnout, CortisolOverflow):
            raise
        except (FontError, IndexError, struct.error) as e:
            self.subtables = []
            self.pairs = None
            self.error = "kerning disabled: %s" % e

    # -- GPOS -------------------------------------------------------------------
    def _read_gpos(self, o, l, org):
        d = self.d
        end = o + l
        if l < 10:
            raise FontError("GPOS too small")
        fl = o + _u16(d, o + 6)                      # FeatureList
        ll = o + _u16(d, o + 8)                      # LookupList
        if fl + 2 > end or ll + 2 > end:
            raise FontError("GPOS lists out of bounds")
        nf = _u16(d, fl)
        if fl + 2 + 6 * nf > end:
            raise FontError("FeatureList out of bounds")
        org.stress(1 + nf)
        lookups = set()
        refs = 0
        for i in range(nf):
            r = fl + 2 + 6 * i
            if bytes(d[r:r + 4]) != b"kern":
                continue
            ft = fl + _u16(d, r + 4)
            if ft + 4 > end:
                raise FontError("Feature out of bounds")
            n = _u16(d, ft + 2)
            if ft + 4 + 2 * n > end:
                raise FontError("Feature lookups out of bounds")
            refs += n                                # many records may point at ONE
            org.strangeness(refs, _P_LOOKUP_REFS)    # big Feature: fear the total
            org.stress(1 + n)                        # and pay each walk, before it
            for k in range(n):
                lookups.add(_u16(d, ft + 4 + 2 * k))
        nl = _u16(d, ll)
        org.strangeness(nl, _P_LOOKUPS)
        if ll + 2 + 2 * nl > end:
            raise FontError("LookupList out of bounds")
        n_sub = 0
        for li in sorted(lookups):
            if li >= nl:
                continue
            lk = ll + _u16(d, ll + 2 + 2 * li)
            if lk + 6 > end:
                raise FontError("Lookup out of bounds")
            ltype = _u16(d, lk)
            ns = _u16(d, lk + 4)
            n_sub += ns
            org.strangeness(n_sub, _P_SUBTABLES)
            org.stress(1 + ns)
            if lk + 6 + 2 * ns > end:
                raise FontError("Lookup subtables out of bounds")
            for k in range(ns):
                st = lk + _u16(d, lk + 6 + 2 * k)
                t = ltype
                if t == 9:                           # extension: the real subtable
                    if st + 8 > end:
                        raise FontError("extension out of bounds")
                    t = _u16(d, st + 2)
                    st = st + _u32(d, st + 4)
                if t == 2 and st + 10 <= end:
                    self.subtables.append(st)
        self._gend = end

    def _coverage(self, cov, g):
        """Coverage index of glyph g, or -1."""
        d = self.d
        fmt = _u16(d, cov)
        n = _u16(d, cov + 2)
        if fmt == 1:
            lo, hi = 0, n - 1
            while lo <= hi:
                mid = (lo + hi) >> 1
                v = _u16(d, cov + 4 + 2 * mid)
                if v < g:
                    lo = mid + 1
                elif v > g:
                    hi = mid - 1
                else:
                    return mid
            return -1
        if fmt == 2:
            lo, hi = 0, n - 1
            while lo <= hi:
                mid = (lo + hi) >> 1
                r = cov + 4 + 6 * mid
                s, e = _u16(d, r), _u16(d, r + 2)
                if g < s:
                    hi = mid - 1
                elif g > e:
                    lo = mid + 1
                else:
                    return _u16(d, r + 4) + g - s
            return -1
        return -1

    def _class(self, cd, g):
        d = self.d
        fmt = _u16(d, cd)
        if fmt == 1:
            start, n = _u16(d, cd + 2), _u16(d, cd + 4)
            return _u16(d, cd + 6 + 2 * (g - start)) if start <= g < start + n else 0
        if fmt == 2:
            n = _u16(d, cd + 2)
            lo, hi = 0, n - 1
            while lo <= hi:
                mid = (lo + hi) >> 1
                r = cd + 4 + 6 * mid
                s, e = _u16(d, r), _u16(d, r + 2)
                if g < s:
                    hi = mid - 1
                elif g > e:
                    lo = mid + 1
                else:
                    return _u16(d, r + 4)
        return 0

    def _pairpos(self, st, a, b):
        """(found, xadvance) of subtable st for the pair (a, b)."""
        d = self.d
        fmt = _u16(d, st)
        ci = self._coverage(st + _u16(d, st + 2), a)
        if ci < 0:
            return False, 0
        vf1, vf2 = _u16(d, st + 4), _u16(d, st + 6)
        s1, s2 = _vsize(vf1), _vsize(vf2)
        if fmt == 1:
            n = _u16(d, st + 8)
            if ci >= n:
                return False, 0
            ps = st + _u16(d, st + 10 + 2 * ci)
            cnt = _u16(d, ps)
            rec = 2 + s1 + s2
            lo, hi = 0, cnt - 1
            while lo <= hi:
                mid = (lo + hi) >> 1
                r = ps + 2 + rec * mid
                g2 = _u16(d, r)
                if g2 < b:
                    lo = mid + 1
                elif g2 > b:
                    hi = mid - 1
                else:
                    return True, _x_advance(d, r + 2, vf1)
            return False, 0
        if fmt == 2:
            c1 = self._class(st + _u16(d, st + 8), a)
            c2 = self._class(st + _u16(d, st + 10), b)
            n1, n2 = _u16(d, st + 12), _u16(d, st + 14)
            if c1 >= n1 or c2 >= n2:
                return False, 0
            r = st + 16 + (c1 * n2 + c2) * (s1 + s2)
            return True, _x_advance(d, r, vf1)
        return False, 0

    # -- old 'kern' ---------------------------------------------------------------
    def _read_kern(self, o, l, org):
        d = self.d
        if l < 4 or _u16(d, o) != 0:                 # Microsoft version 0 only
            return
        n = _u16(d, o + 2)
        p = o + 4
        for _ in range(n):
            if p + 6 > o + l:
                raise FontError("kern subtable out of bounds")
            ln = _u16(d, p + 2)
            cov = _u16(d, p + 4)
            if (cov >> 8) == 0 and (cov & 0x1) and not (cov & 0x6):   # fmt 0, horizontal
                np_ = _u16(d, p + 6)
                org.strangeness(np_, _P_KERN_PAIRS)
                if p + 14 + 6 * np_ > o + l:
                    raise FontError("kern pairs out of bounds")
                self.pairs = (p + 14, np_)
                return
            if ln < 6:
                raise FontError("kern subtable length")
            p += ln

    def _kern0(self, a, b):
        base, n = self.pairs
        key = (a << 16) | b
        d = self.d
        lo, hi = 0, n - 1
        while lo <= hi:
            mid = (lo + hi) >> 1
            k = _u32(d, base + 6 * mid)
            if k < key:
                lo = mid + 1
            elif k > key:
                hi = mid - 1
            else:
                return _i16(d, base + 6 * mid + 4)
        return 0

    def pair(self, a, b, org):
        """Kerning for the pair (a, b), font units."""
        org.stress(1)
        try:
            if self.subtables:
                for st in self.subtables:
                    found, v = self._pairpos(st, a, b)
                    if found:
                        return v
                return 0
            if self.pairs is not None:
                return self._kern0(a, b)
        except (IndexError, struct.error) as e:      # data past the table: no kerning
            self.subtables = []
            self.pairs = None
            self.error = "kerning disabled: %s" % e
        return 0
