# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""SFNT container (OpenType / TrueType / collections) + the common Face interface.

Written from the OpenType specification (Microsoft) and the TrueType Reference
Manual (Apple). It reads the CONTAINER only -- table directory (also inside a
.ttc/.otc collection), head, maxp, hhea/hmtx, cmap, and lazily name / OS/2 / post.
Outlines live elsewhere: CFF in _otf, TrueType glyf/loca in _ttglyf; both are
subclasses of SfntFace, the one interface the text code talks to.

The bytes may come from a stranger (a font file anybody could have dropped into a
fonts folder). So, in the vegetative manner (believe the worst the file says):
  * every offset/length is checked against the data BEFORE a slice or an unpack;
  * every count the file declares is FEARED (strangeness past its point) before
    anything sized by it is built, and the lists it builds are charged as cortisol;
  * whatever slips through as IndexError / struct.error is turned into FontError at
    the entry points (the backstop), so a malformed font is always "bad input",
    never a crash -- and Burnout / CortisolOverflow pass through untouched.
"""
import struct
import functools

from . import host as _host
from ._core import MalformedError, need_organism, INT_COST


class FontError(MalformedError):
    """Malformed / unsupported font data (a kind of MalformedError)."""


# Errors a malformed font can provoke inside our own parsing code; the backstop
# turns them into FontError. Vegetative exhaustion (Burnout, CortisolOverflow) is
# not among them: it must reach the caller as itself.
_PARSE_FAULTS = (IndexError, KeyError, struct.error, OverflowError,
                 ZeroDivisionError, UnicodeDecodeError, RecursionError,
                 TypeError, ValueError)   # e.g. an operator handed too few operands


def font_backstop(fn):
    """Entry-point net: a parse fault in malformed font data becomes FontError."""
    @functools.wraps(fn)
    def wrapper(*a, **k):
        try:
            return fn(*a, **k)
        except _PARSE_FAULTS as e:
            raise FontError("malformed font (%s: %s)" % (type(e).__name__, e)) from None
    return wrapper


# ---- big-endian primitives ------------------------------------------------
def _u16(d, o):
    return struct.unpack_from(">H", d, o)[0]


def _i16(d, o):
    return struct.unpack_from(">h", d, o)[0]


def _u32(d, o):
    return struct.unpack_from(">I", d, o)[0]


# Points for counts a font file DECLARES (typical / heavy-honest -> x10).
_P_COLLECTION = 200        # fonts in a .ttc: 2-20, heavy ~20 (a CJK family)
_P_TABLES = 400            # tables in a font: 10-25, heavy ~40
_P_CMAP_RECORDS = 200      # cmap encoding records: 2-6, heavy ~20
_P_CMAP12_GROUPS = 100_000 # cmap 12 groups: 10-100, heavy ~10k (CJK)
_P_CMAP4_SEGMENTS = 50_000 # cmap 4 segments: 50-500, heavy ~5k
_P_NAME_RECORDS = 5_000    # name records: 20-60, heavy ~500 (many languages)
_P_NAME_CHARS = 100_000    # one name string: 5-100, heavy ~10k (a licence text)
_KCACHE_CAP = 4096         # kerning pairs remembered per face (a cache, not a gate)


NAME_IDS = (1, 2, 4, 6, 16, 17)   # family, subfamily, full, PostScript, typographic x2


def parse_name_table(d, o, l, org):
    """The 'name' table at d[o:o+l] -> {nameID: str} for NAME_IDS: Windows/Unicode
    UTF-16BE, US English preferred, any language next, Mac Roman last. A record
    pointing outside the table is skipped (one bad record does not lose the font)."""
    need_organism(org, "parse_name_table")
    if l < 6:
        raise FontError("name too small")
    count = _u16(d, o + 2)
    sto = o + _u16(d, o + 4)
    org.strangeness(count, _P_NAME_RECORDS)          # fear the declared count first
    org.stress(1 + count)
    if o + 6 + count * 12 > o + l:
        raise FontError("name records out of bounds")
    best = {}                                        # nameID -> (rank, str)
    for i in range(count):
        r = o + 6 + i * 12
        pid, eid, lang, nid, ln, off = struct.unpack_from(">HHHHHH", d, r)
        if nid not in NAME_IDS:
            continue
        if pid in (0, 3) and (pid == 0 or eid in (0, 1, 10)):
            rank = 3 if (pid == 3 and lang == 0x409) else 2
            enc = "utf-16-be"
        elif pid == 1 and eid == 0:
            rank = 1
            enc = "mac_roman"
        else:
            continue
        if nid in best and best[nid][0] >= rank:
            continue
        org.strangeness(ln, _P_NAME_CHARS)
        org.stress(1 + (ln >> 6))
        a = sto + off
        if a + ln > o + l or a < o:
            continue
        try:
            s = bytes(d[a:a + ln]).decode(enc)
        except UnicodeDecodeError:
            continue
        best[nid] = (rank, s.strip("\x00").strip())
    return {k: v[1] for k, v in best.items()}


def parse_style(os2, mac_style):
    """(weight 1..1000, italic) from the first 64 bytes of 'OS/2' (or None) and
    head.macStyle: usWeightClass and fsSelection ITALIC|OBLIQUE win when present."""
    weight = 700 if (mac_style & 1) else 400
    italic = bool(mac_style & 2)
    if os2 is not None and len(os2) >= 64:
        w = _u16(os2, 4)
        if 1 <= w <= 1000:
            weight = w
        italic = bool(_u16(os2, 62) & 0x201) or italic
    return weight, italic


class SfntReader:
    """The container of ONE font: a plain .ttf/.otf, or font `index` of a
    .ttc/.otc collection (all offsets in a collection are from the file start)."""

    def __init__(self, data, org, index=0):
        need_organism(org, "SfntReader.__init__")   # internal layer
        self.data = data
        org.stress(1 + (len(data) >> 12))           # weigh the parse up-front
        self._read_dir(index, org)
        self._read_head()
        self._read_maxp()
        self._read_hmtx(org)
        self._read_cmap(org)
        self._name = None
        self._os2 = None
        if "CFF " in self.tables:
            self.outline_kind = "cff"
        elif "glyf" in self.tables and "loca" in self.tables:
            self.outline_kind = "truetype"
        elif "CFF2" in self.tables:
            self.outline_kind = "cff2"          # recognised, not drawn (yet)
        else:
            self.outline_kind = None

    # -- bounds -------------------------------------------------------------------
    def _need(self, name):
        if name not in self.tables:
            raise FontError("missing table %r" % name)
        o, l = self.tables[name]
        if o + l > len(self.data) or o < 0 or l < 0:
            raise FontError("table %r out of bounds" % name)
        return o, l

    def table(self, name):
        """(offset, length) of a present, in-bounds table, or None."""
        if name not in self.tables:
            return None
        return self._need(name)

    # -- directory ------------------------------------------------------------------
    def _read_dir(self, index, org):
        d = self.data
        if len(d) < 12:
            raise FontError("too small")
        tag = bytes(d[:4])
        base = 0
        if tag == b"ttcf":
            n = _u32(d, 8)
            org.strangeness(n, _P_COLLECTION)        # fear the declared count first
            if 12 + 4 * n > len(d):
                raise FontError("collection header out of bounds")
            if not 0 <= index < n:
                raise FontError("font index %d not in a collection of %d" % (index, n))
            self.collection_size = n
            base = _u32(d, 12 + 4 * index)
            if base + 12 > len(d):
                raise FontError("collection member out of bounds")
            tag = bytes(d[base:base + 4])
        else:
            if index != 0:
                raise FontError("font index %d given for a single font" % index)
            self.collection_size = 1
        if tag not in (b"OTTO", b"\x00\x01\x00\x00", b"true"):
            raise FontError("not an SFNT font: %r" % tag)
        num = _u16(d, base + 4)
        org.strangeness(num, _P_TABLES)
        if base + 12 + num * 16 > len(d):
            raise FontError("table directory out of bounds")
        org.stress(num)
        self.tables = {}
        for i in range(num):
            rec = base + 12 + i * 16
            t = bytes(d[rec:rec + 4]).decode("latin-1")
            off = _u32(d, rec + 8)
            ln = _u32(d, rec + 12)
            self.tables[t] = (off, ln)

    # -- head / maxp / hhea+hmtx --------------------------------------------------------
    def _read_head(self):
        o, l = self._need("head")
        if l < 54:
            raise FontError("head too small")
        upm = _u16(self.data, o + 18) or 1000
        if not 16 <= upm <= 16384:                   # the spec's range: junk otherwise
            raise FontError("unitsPerEm %d outside 16..16384" % upm)
        self.units_per_em = upm
        self.mac_style = _u16(self.data, o + 44)
        self.index_to_loc_format = _i16(self.data, o + 50)

    def _read_maxp(self):
        o, l = self._need("maxp")
        if l < 6:
            raise FontError("maxp too small")
        self.num_glyphs = _u16(self.data, o + 4)

    def _read_hmtx(self, org):
        oh, lh = self._need("hhea")
        if lh < 36:
            raise FontError("hhea too small")
        self.ascender = _i16(self.data, oh + 4)      # font-unit vertical metrics
        self.descender = _i16(self.data, oh + 6)     # (descender is negative)
        self.line_gap = _i16(self.data, oh + 8)
        num_hm = _u16(self.data, oh + 34)            # 16-bit field: <= 65535 by width
        om, lm = self._need("hmtx")
        if num_hm < 1 or num_hm * 4 > lm + 4:
            raise FontError("hmtx/hhea inconsistent")
        org.stress(1 + (num_hm >> 4))
        org.charge(num_hm * (INT_COST + 8))         # the advances list (+ its slots), before it
        self._adv = []
        last = 0
        for i in range(num_hm):
            if i * 4 + 2 > lm:                       # the TABLE's end, not the file's
                break
            last = _u16(self.data, om + i * 4)
            self._adv.append(last)
        self._last_adv = last

    def advance(self, gid):
        if 0 <= gid < len(self._adv):
            return self._adv[gid]
        return self._last_adv

    def lsb(self, gid):
        """Left side bearing from hmtx (font units); 0 when the table lacks it."""
        om, lm = self._need("hmtx")
        n = len(self._adv)
        p = om + gid * 4 + 2 if gid < n else om + n * 4 + (gid - n) * 2
        if gid < 0 or p + 2 > om + lm:
            return 0
        return _i16(self.data, p)

    # -- cmap ---------------------------------------------------------------------------
    def _read_cmap(self, org):
        o, l = self._need("cmap")
        d = self.data
        if l < 4:
            raise FontError("cmap too small")
        nt = _u16(d, o + 2)
        org.strangeness(nt, _P_CMAP_RECORDS)
        org.stress(1 + nt)
        best = None
        symbol = None
        for i in range(nt):
            rec = o + 4 + i * 8
            if rec + 8 > o + l:
                break
            pid = _u16(d, rec)
            eid = _u16(d, rec + 2)
            so = o + _u32(d, rec + 4)
            if so + 2 > o + l:
                continue
            fmt = _u16(d, so)
            if pid == 3 and eid == 0 and fmt == 4:
                symbol = so                          # a symbol font (Wingdings & co.)
                continue
            if fmt == 12:
                score = 4
            elif fmt == 13 and pid == 0 and eid == 6:
                score = 4                            # many-to-one (LastResort-style)
            elif fmt == 4:
                score = 2
            else:
                continue
            if pid == 3 and eid in (1, 10):
                score += 1
            if best is None or score > best[0]:
                best = (score, so, fmt)
        self.symbol = False
        if best is None and symbol is not None:
            # spec: a (3,0) symbol cmap maps its codes into U+F000..U+F0FF; reached
            # from text as the plain codes 0x20..0xFF (see gid)
            best = (0, symbol, 4)
            self.symbol = True
        if best is None:
            raise FontError("no usable cmap (Unicode format 4 or 12)")
        _, so, fmt = best
        self._cmap_fmt = fmt
        if fmt == 4:
            self._parse_cmap4(so, o + l, org)
        else:
            self._parse_cmap12(so, o + l, org)       # 12 and 13 share the layout

    def _parse_cmap4(self, so, end, org):
        d = self.data
        if so + 14 > end:
            raise FontError("cmap4 header out of bounds")
        segX2 = _u16(d, so + 6)
        segc = segX2 // 2
        org.strangeness(segc, _P_CMAP4_SEGMENTS)
        org.stress(1 + (segc >> 4))
        eo = so + 14
        start_o = eo + segX2 + 2
        delta_o = start_o + segX2
        range_o = delta_o + segX2
        if range_o + segX2 > len(d):
            raise FontError("cmap4 out of bounds")
        org.charge(4 * segc * INT_COST)              # four parallel lists
        self._ends = list(struct.unpack_from(">%dH" % segc, d, eo))
        self._starts = list(struct.unpack_from(">%dH" % segc, d, start_o))
        self._deltas = list(struct.unpack_from(">%dh" % segc, d, delta_o))
        self._ranges = list(struct.unpack_from(">%dH" % segc, d, range_o))
        self._range_o = range_o
        if segc == 0:
            raise FontError("cmap4 without segments")

    def _parse_cmap12(self, so, end, org):
        d = self.data
        if so + 16 > end:
            raise FontError("cmap12 header out of bounds")
        ng = _u32(d, so + 12)
        org.strangeness(ng, _P_CMAP12_GROUPS)        # fear the declared count first
        if so + 16 + ng * 12 > len(d):
            raise FontError("cmap12 out of bounds")
        org.stress(1 + (ng >> 4))
        org.charge(ng * 4 * INT_COST)                # a 3-tuple per group
        self._groups = [struct.unpack_from(">III", d, so + 16 + g * 12)
                        for g in range(ng)]

    def gid(self, cp):
        """Glyph id for a Unicode code point; 0 (.notdef) when the font lacks it."""
        if self.symbol and 0x20 <= cp <= 0xFF:
            cp = 0xF000 + cp
        if self._cmap_fmt == 4:
            ends = self._ends
            lo, hi = 0, len(ends) - 1
            while lo < hi:
                mid = (lo + hi) // 2
                if ends[mid] < cp:
                    lo = mid + 1
                else:
                    hi = mid
            s = lo
            if cp < self._starts[s] or cp > ends[s]:
                return 0
            if self._ranges[s] == 0:
                return (cp + self._deltas[s]) & 0xFFFF
            gio = self._range_o + s * 2 + self._ranges[s] + (cp - self._starts[s]) * 2
            if gio + 2 > len(self.data):
                return 0
            g = _u16(self.data, gio)
            g = (g + self._deltas[s]) & 0xFFFF if g else 0
        else:
            groups = self._groups
            lo, hi = 0, len(groups) - 1
            g = 0
            while lo <= hi:
                mid = (lo + hi) // 2
                s, e, gid = groups[mid]
                if cp < s:
                    hi = mid - 1
                elif cp > e:
                    lo = mid + 1
                else:
                    g = gid if self._cmap_fmt == 13 else gid + (cp - s)
                    break
        return g if g < self.num_glyphs else 0      # a gid past the font is no glyph

    # -- name / OS/2 (lazy: only font lookup needs them) --------------------------------
    @font_backstop
    def names(self, org):
        """{nameID: str} for the IDs font lookup uses (see parse_name_table)."""
        need_organism(org, "SfntReader.names")
        if self._name is None:
            t = self.table("name")
            self._name = {} if t is None else parse_name_table(self.data, t[0], t[1], org)
        return self._name

    @font_backstop
    def style_info(self, org):
        """(weight 1..1000, italic, family, subfamily) for font lookup."""
        need_organism(org, "SfntReader.style_info")
        org.stress(1)
        nm = self.names(org)
        t = self.table("OS/2")
        os2 = None if t is None else bytes(self.data[t[0]:t[0] + min(t[1], 64)])
        weight, italic = parse_style(os2, self.mac_style)
        return weight, italic, nm.get(16) or nm.get(1) or "", nm.get(17) or nm.get(2) or ""

    def os2_heights(self):
        """(x_height, cap_height) in font units from OS/2 v2+, else (None, None)."""
        t = self.table("OS/2")
        if t is None or t[1] < 90:
            return None, None
        o = t[0]
        if _u16(self.data, o) < 2:
            return None, None
        return _i16(self.data, o + 86), _i16(self.data, o + 88)


class SfntFace:
    """One drawable face: metrics, cmap, advances, and (in a subclass) outlines.
    `face_id` is a hashable identity for the glyph caches (built-in name, or the
    file + member + size + mtime of a system font)."""

    def __init__(self, reader, face_id, lock=None):
        self.sfnt = reader
        self.face_id = face_id
        # A face is shared by every thread (it lives in the font caches) and its
        # parsers keep memoryviews of the font data. One memoryview object sliced
        # from several threads at once breaks on a Python without the GIL ("released
        # memoryview"), so everything that reads through those views -- outlines,
        # kerning -- runs under this face's own lock. A caller that builds the face
        # while holding a library lock hands the face's lock in, made beforehand:
        # the door is never asked under a library lock.
        self.lock = lock if lock is not None else _host.host_new_lock()
        self.units_per_em = reader.units_per_em
        self.ascender = reader.ascender              # font units
        self.descender = reader.descender            # font units (negative)
        self.line_gap = reader.line_gap
        self.num_glyphs = reader.num_glyphs

    def gid(self, cp):
        return self.sfnt.gid(cp)

    def advance(self, gid):
        return self.sfnt.advance(gid)

    def glyph_path(self, gid, org):                  # path tuples, font units, Y-up
        need_organism(org, "SfntFace.glyph_path")
        raise NotImplementedError

    def blue_zones(self, gid):                       # [(lo, hi, ref, is_bottom)]
        return []

    def kern(self, left, right, org):
        """Pair adjustment (font units) added after `left` when `right` follows."""
        with self.lock:
            k = self.__dict__.get("_kerner")
            if k is None:
                from ._kern import Kerner
                self._kcache = {}
                k = self._kerner = Kerner(self.sfnt, org)
            if not (k.subtables or k.pairs):
                return 0
            key = (left, right)
            v = self._kcache.get(key)
            if v is None:
                v = k.pair(left, right, org)
                if len(self._kcache) >= _KCACHE_CAP:
                    self._kcache.clear()     # cache eviction policy, not an input gate
                self._kcache[key] = v
            else:
                org.stress(1)
            return v
