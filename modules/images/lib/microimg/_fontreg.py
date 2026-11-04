# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Font selection + the two-level lazy glyph cache for outline fonts.

Families: "fancy" (the built-in stroke font, handled in _text/_glyphs), "sans" and
"serif" (built-in outline fonts, packed in _fontdata), any family installed in the
system (found by _fontdb through the host door), and explicit fonts given as a
file (Font.from_file, read through the host door) or as bytes (Font.from_bytes).
Every outline font goes through the same parser (_sfnt / _otf / _ttglyf), which
treats the font as hostile input.

    Font(family="sans", bold=False, italic=False, fallback=None, strict=False)

bold/italic pick the REAL designed variant when the font has one; a family
without it gets a synthetic one (SyntheticFace). For "fancy" they are synthesised
elsewhere (bold = thicker strokes, italic = shear).

TWO-LEVEL CACHE
  L1  "glyph became a vector": the outline of (face, glyph) interpreted ONCE into a
      path (font units). Size-independent.
  L2  "glyph became a raster": that path, for ONE pixel size, scaled + flattened +
      filled ONCE into a small grayscale COVERAGE MASK (alpha, not colour -- so the
      same stamp serves any text colour). Upright text only; rotated/skewed text
      flattens+fills the vector directly.

MEMORY DISCIPLINE. These caches PERSIST across organisms (a stamp is useless if it
dies with one draw call), so they carry their OWN LRU ceilings -- the wall against
a cache growing without bound. The vegetative organism is charged per USE instead:
building a glyph on a miss spends serotonin and cortisol; every blit spends a tick.

THREADS. The caches are shared by every thread: each lookup and each insert runs
under the "fonts" lock from the host door; the work between them (parsing,
rasterising) runs outside it, so two threads may build the same glyph once each --
the first insert wins and both results are identical.
"""

import math
import hashlib as _hashlib
from collections import OrderedDict

from . import host as _host
from ._core import armed, need_organism, ImageError
from ._sfnt import SfntReader, FontError, font_backstop


class FontNotFound(ImageError, LookupError):
    """A font family asked for with strict=True is not installed."""


from ._otf import CffFace
from ._ttglyf import TrueTypeFace
from . import _fontdb
from . import _fontdata
from ._draw import flatten_path, fill_polygons_aa, DEFAULT_FLATTEN_TOLERANCE

OUTLINE_FAMILIES = ("sans", "serif")
FAMILIES = ("fancy",) + OUTLINE_FAMILIES       # the BUILT-IN names (always present)


class Font:
    """Immutable descriptor of a text style. Cheap to make, hashable (so it is
    itself part of the cache key). Accepts a bare family string as sugar.

    family   "sans" / "serif" / "fancy" -- the built-ins (these names are reserved);
             any other name is a font family installed in the system ("Arial",
             "DejaVu Sans"), looked up when the font is first drawn.
    fallback fonts (Font or family names) that draw the characters this font lacks;
             the built-in "sans" always closes the chain. fallback="system" uses a
             fixed per-OS list of families with wide coverage (symbols, CJK).
    strict   a system family that is not installed raises FontNotFound instead of
             being drawn with the built-in "sans".
    Font.from_file(path) / Font.from_bytes(data) -- one explicit font file."""
    __slots__ = ("family", "bold", "italic", "fallback", "strict", "_source")

    def __init__(self, family="sans", bold=False, italic=False, fallback=None,
                 strict=False):
        if not isinstance(family, str) or not family.strip():
            raise ValueError("font family must be a non-empty string, got %r" % (family,))
        low = family.strip().lower()
        self.family = low if low in FAMILIES else family.strip()
        self.bold = bool(bold)
        self.italic = bool(italic)
        self.strict = bool(strict)
        self._source = None
        if fallback is None:
            self.fallback = ()
        elif isinstance(fallback, str) and fallback.strip().lower() == "system":
            self.fallback = "system"
        elif isinstance(fallback, (str, Font)):
            self.fallback = (Font.coerce(fallback),)
        else:
            self.fallback = tuple(Font.coerce(f) for f in fallback)

    @classmethod
    def coerce(cls, f):
        """None -> default; str -> family; Font -> itself."""
        if isinstance(f, Font):
            return f
        if f is None:
            return cls()
        if isinstance(f, str):
            return cls(family=f)
        raise TypeError("font must be a Font, a family string, or None")

    @classmethod
    def from_file(cls, path, index=0, fallback=None, homeostasis=None):
        """A font from one file (.ttf/.otf, or member `index` of a .ttc/.otc), read
        through the host door. The file is opened and checked now (a bad file raises
        FontError here, not at the first draw)."""
        org = armed(homeostasis)   # never a free public op
        return _font_from_source(cls, _FileSource(path, index, org), fallback, org)

    @classmethod
    def from_bytes(cls, data, index=0, fallback=None, homeostasis=None):
        """A font from bytes holding a .ttf/.otf/.ttc/.otc file."""
        org = armed(homeostasis)   # never a free public op
        return _font_from_source(cls, _BytesSource(data, index, org), fallback, org)

    @property
    def variant(self):
        """SFNT variant key: 'r' | 'b' | 'i' | 'bi'."""
        return (("b" if self.bold else "") + ("i" if self.italic else "")) or "r"

    @property
    def is_builtin(self):
        return self._source is None and self.family in FAMILIES

    @property
    def is_outline(self):
        return self.family != "fancy" or self._source is not None

    def _key(self):
        fb = self.fallback if isinstance(self.fallback, str) else \
            tuple(f._key() for f in self.fallback)
        src = None if self._source is None else self._source.face_id
        return (self.family if self.family in FAMILIES else self.family.lower(),
                self.bold, self.italic, fb, self.strict, src)

    def __hash__(self):
        return hash(self._key())

    def __eq__(self, other):
        return isinstance(other, Font) and self._key() == other._key()

    def __repr__(self):
        s = self.family
        if self._source is not None:
            s += " @" + self._source.label
        if self.bold:
            s += "+bold"
        if self.italic:
            s += "+italic"
        return "Font(%s)" % s


DEFAULT_FONT = Font()          # sans, regular


# --------------------------------------------------------------------------
# Explicit font sources (Font.from_file / Font.from_bytes) and their face cache.
# --------------------------------------------------------------------------
_P_PATH_CHARS = 40_960    # a path: 50-150 chars, heavy 4096 (Linux PATH_MAX) -> x10
_P_FONT_INDEX = 200       # a collection member: as the fonts in a collection


def _check_index(index, org):
    if isinstance(index, bool) or not isinstance(index, int):
        raise TypeError("font index must be an integer, got %r" % (index,))
    org.bit_gate(index)                      # a caller number -- bits first
    org.strangeness(abs(index), _P_FONT_INDEX)
    if index < 0:
        raise ValueError("font index must be >= 0, got %d" % index)
    return index


def _open_regular(path):
    """Open a font file through the door: only a regular file of at least a header
    passes (a FIFO, a device, /dev/zero behind a .ttf name are refused by the door
    on the OPEN handle, before anything is read). -> handle."""
    if not _host.host_has("open_file"):
        raise FontError("cannot open font file %r: the host gives no file access" % (path,))
    try:
        f = _host.get_host().open_file(path)
    except OSError as e:
        raise FontError("cannot open font file %r: %s" % (path, e.strerror or e)) from None
    if int(f.size) < 12:
        f.close()
        raise FontError("font file too small: %r" % (path,))
    return f


def _read_font_file(f, path, size, org):
    """Read an open font file WHOLE. Not mmap: a mapped file truncated by someone
    else (a package update) kills the whole host process with SIGBUS on the next
    touch -- no exception, no recovery. Reading costs memory, so it is cortisol first,
    and exactly the size the open handle promised is read."""
    org.stress(1 + (size >> 16))
    org.charge(size)
    try:
        data = f.read_at(0, size)
    except OSError as e:
        raise FontError("cannot read font file %r: %s" % (path, e.strerror or e)) from None
    if len(data) != size:
        raise FontError("font file changed while it was read: %r" % (path,))
    return data


def _as_path(p):
    """A path argument as str or bytes: as given, or what its __fspath__ returns
    (the path-like protocol, so pathlib paths work without importing os)."""
    if isinstance(p, (str, bytes)):
        return p
    f = getattr(type(p), "__fspath__", None)
    if f is None:
        raise TypeError("font path must be str, bytes or path-like, not %s"
                        % type(p).__name__)
    r = f(p)
    if not isinstance(r, (str, bytes)):
        raise TypeError("__fspath__ of %s returned %s" % (type(p).__name__, type(r).__name__))
    return r


def _last_part(path):
    """The file name of a path, for a label only (both separators count)."""
    return path.replace("\\", "/").rsplit("/", 1)[-1]


class _FileSource:
    def __init__(self, path, index, org):
        org.stress(1)
        path = _as_path(path)
        if isinstance(path, bytes):
            path = path.decode("utf-8", "surrogateescape")
        org.strangeness(len(path), _P_PATH_CHARS)   # a caller string: fear its length
        org.stress(1 + (len(path) >> 8))
        self.index = _check_index(index, org)
        real = _host.host_call("real_path", path) or path
        with _open_regular(real) as f:
            size, mtime = int(f.size), int(getattr(f, "mtime_ns", 0))
        self.path = real
        self.face_id = ("file", self.path, self.index, size, mtime)
        self.label = _last_part(self.path) + ("#%d" % index if index else "")

    def open(self, org):
        with _open_regular(self.path) as f:
            if (int(f.size), int(getattr(f, "mtime_ns", 0))) != self.face_id[3:]:
                raise FontError("font file changed since it was opened: %r" % self.path)
            data = _read_font_file(f, self.path, int(f.size), org)
        return open_face(data, self.face_id, org, self.index)


class _BytesSource:
    def __init__(self, data, index, org):
        org.stress(1)
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("font data must be bytes, got %s" % type(data).__name__)
        n = len(data)
        org.stress(1 + (n >> 12))                   # the copy + the digest below
        if not isinstance(data, bytes):
            org.charge(n)                           # the immutable copy we keep
            data = bytes(data)
        self.data = data
        self.index = _check_index(index, org)
        digest = _hashlib.sha256(data).hexdigest()[:32]
        self.face_id = ("bytes", digest, self.index, n)
        self.label = "bytes:" + digest[:8]

    def open(self, org):
        return open_face(self.data, self.face_id, org, self.index)


_XFACES = OrderedDict()            # face_id -> face, for explicit / system fonts
_XFACE_CAP = 32                   # faces kept open
_XFACE_BYTES = 0
_XFACE_BYTE_CAP = 256 * 1024 * 1024   # and their file bytes (a CJK font is 20-60 MB)


def _ext_face(src, org):
    """The face of an explicit source, opened once and kept in a bounded cache."""
    global _XFACE_BYTES
    with _host.host_lock("fonts"):
        face = _XFACES.get(src.face_id)
        if face is not None:
            _XFACES.move_to_end(src.face_id)
            return face
    with org.scope():                        # the parse + the file read: transient
        face = src.open(org)
    with _host.host_lock("fonts"):
        have = _XFACES.get(src.face_id)
        if have is not None:                 # another thread opened it meanwhile
            return have
        _XFACES[src.face_id] = face
        _XFACE_BYTES += len(face.sfnt.data)
        while (len(_XFACES) > _XFACE_CAP or _XFACE_BYTES > _XFACE_BYTE_CAP) and len(_XFACES) > 1:
            _, old = _XFACES.popitem(last=False)    # cache eviction policy, not an input gate
            _XFACE_BYTES -= len(old.sfnt.data)
    return face


def _font_from_source(cls, src, fallback, org):
    with org.scope():
        face = _ext_face(src, org)
        weight, italic, family, _sub = face.sfnt.style_info(org)
    f = cls("sans", fallback=fallback)
    f.family = family or src.label           # as the font names itself, never a
    f.bold = weight >= 600                   # built-in name's meaning
    f.italic = italic
    f._source = src
    return f


# --------------------------------------------------------------------------
# Opening a face: ONE entry for every source (built-in blob, system file, bytes).
# --------------------------------------------------------------------------
@font_backstop
def open_face(data, face_id, org, index=0, lock=None):
    """Parse an SFNT font (member `index` of a collection) into a face whose
    outlines we can draw. The parse's working memory is cortisol for its duration;
    the parsed face itself lives on in a bounded cache (its own ceiling)."""
    need_organism(org, "open_face")   # internal layer, organism must be threaded
    with org.scope():
        r = SfntReader(data, org, index)
        if r.outline_kind == "cff":
            return CffFace(r, face_id, org, lock)
        if r.outline_kind == "truetype":
            return TrueTypeFace(r, face_id, org, lock)
        raise FontError("no drawable outlines in this font (%s)"
                        % (r.outline_kind or "none"))


# --------------------------------------------------------------------------
# Face registry: (family, variant) -> parsed face. Loaded lazily; a
# family's four variants are unpacked together on first touch (the blob holds
# all four). Parsing is charged to whatever organism triggers the first load.
# --------------------------------------------------------------------------
_unpacked = {}                 # family -> {variant: otf bytes}
_faces = {}                    # (family, variant) -> face


_UNPACK_PEAK_BYTES = 72 * 1024 * 1024   # measured ~66 MB LZMA window, rounded up


def face_for(font, org=None):
    """Return the primary face for `font` (must be an outline family)."""
    need_organism(org, "face_for")   # internal layer, organism must be threaded
    if font._source is not None:
        return _ext_face(font._source, org)
    if font.family not in FAMILIES:
        return _system_face(font, org)
    fam = font.family
    var = font.variant
    key = (fam, var)
    face = _faces.get(key)                  # one dict read: atomic
    if face is not None:
        return face
    face_lock = _host.host_new_lock()       # the door is asked before the lock is taken
    with _host.host_lock("fonts"):          # built ONCE per process: the unpack is big
        face = _faces.get(key)
        if face is not None:
            return face
        blobs = _unpacked.get(fam)
        if blobs is None:
            # the bundled family is LZMA-packed; its decoder window peaks ~66 MB
            # for a moment (only ~1 MB stays cached). Not attacker-sizable, but REAL
            # memory: charged coarsely for the unpack and released right after.
            with org.scope():
                org.charge(_UNPACK_PEAK_BYTES)
                blobs = _fontdata.unpack_family(fam)
            _unpacked[fam] = blobs
        data = blobs.get(var) or blobs["r"]     # fall back to roman if a style is absent
        face = open_face(data, ("builtin", fam, var), org, lock=face_lock)
        _faces[key] = face
        return face


_SYSFACE = OrderedDict()         # Font key -> face for a system family by name
_SYSFACE_CAP = 256               # family names come from the caller: bounded


def _not_installed(family):
    if not _fontdb.system_fonts_enabled():
        return "font family %r: system fonts are switched off (set_system_fonts)" % family
    return "font family %r is not installed" % family


def _system_face(font, org):
    """A system family by name: the index finds the file, the face is opened once
    per Font; a style the family lacks is synthesised. Not installed: the built-in
    "sans" draws it -- or FontNotFound with strict=True."""
    key = font._key()
    with _host.host_lock("fonts"):
        ref = _SYSFACE.get(key)
        if ref is not None and ref[0] == _fontdb.index_generation():
            _SYSFACE.move_to_end(key)
        else:
            ref = None
    if ref is not None:
        return _face_of_ref(ref[1], font, org)
    info = _fontdb.find_installed(font.family, font.bold, font.italic, org)
    if info is None:
        if font.strict:
            raise FontNotFound(_not_installed(font.family))
        r = ("builtin",)
    else:
        r = ("file", _FileSource(info.path, info.index, org),
             "bold" in info.synthetic, "italic" in info.synthetic)
    # a REFERENCE, not the face: the face (and its whole file) lives only in the
    # byte-bounded face cache; this cache stays small whatever it remembers
    with _host.host_lock("fonts"):
        _SYSFACE[key] = (_fontdb.index_generation(), r)
        while len(_SYSFACE) > _SYSFACE_CAP:
            _SYSFACE.popitem(last=False)     # cache eviction policy, not an input gate
    return _face_of_ref(r, font, org)


def _face_of_ref(r, font, org):
    if r[0] == "builtin":
        return face_for(Font("sans", font.bold, font.italic), org)
    face = _ext_face(r[1], org)
    if r[2] or r[3]:
        face = SyntheticFace(face, r[2], r[3])
    return face


# --------------------------------------------------------------------------
# Synthetic styles: a family without a bold / italic face still draws one
# --------------------------------------------------------------------------
_SLANT = 0.21255656167002213     # tan(12 deg): the usual oblique
_EMBOLDEN_EM = 56.0              # outline pushed out by em/56 on each side
_MITER = 4.0                     # miter limit of the offset corners (geometry)


class SyntheticFace:
    """A face drawn bolder and/or slanted. Bold pushes every outline vertex out
    along the bisector of its two edge normals (so holes shrink and strokes thicken
    the same way, whatever direction the font winds its contours), then moves the
    glyph right by the same amount and widens its advance by twice it. Italic
    shears x by tan(12 deg) * y."""

    def __init__(self, base, bold, italic):
        self.base = base
        self.sfnt = base.sfnt
        self.face_id = ("synth", base.face_id, bool(bold), bool(italic))
        self.units_per_em = base.units_per_em
        self.ascender = base.ascender
        self.descender = base.descender
        self.line_gap = base.line_gap
        self.num_glyphs = base.num_glyphs
        self._d = base.units_per_em / _EMBOLDEN_EM if bold else 0.0
        self._k = _SLANT if italic else 0.0

    def gid(self, cp):
        return self.base.gid(cp)

    def advance(self, gid):
        return self.base.advance(gid) + 2.0 * self._d

    def blue_zones(self, gid):
        return self.base.blue_zones(gid)

    def kern(self, left, right, org):
        return self.base.kern(left, right, org)

    def glyph_path(self, gid, org):
        need_organism(org, "SyntheticFace.glyph_path")   # internal layer
        path = self.base.glyph_path(gid, org)
        org.stress(1 + (len(path) >> 2))
        org.charge(len(path) * 256)                      # the new path
        if self._d:
            path = _embolden(path, self._d)
        if self._k:
            k = self._k
            out = []
            for c in path:
                if c[0] in ("M", "L"):
                    out.append((c[0], c[1] + k * c[2], c[2]))
                elif c[0] == "C":
                    out.append(("C", c[1] + k * c[2], c[2], c[3] + k * c[4], c[4],
                                c[5] + k * c[6], c[6]))
                else:
                    out.append(c)
            path = out
        return path


def _embolden(path, d):
    # contours as lists of commands; their vertices = every point in order
    contours = []
    cur = None
    for c in path:
        if c[0] == "M":
            cur = [c]
            contours.append(cur)
        elif cur is not None:
            cur.append(c)
    def verts(cmds):
        v = []
        for c in cmds:
            if c[0] in ("M", "L"):
                v.append((c[1], c[2]))
            elif c[0] == "C":
                v += [(c[1], c[2]), (c[3], c[4]), (c[5], c[6])]
        return v
    vs = [verts(cc) for cc in contours]
    area = 0.0
    for v in vs:
        for i in range(len(v)):
            x0, y0 = v[i - 1]
            x1, y1 = v[i]
            area += x0 * y1 - x1 * y0
    sign = 1.0 if area > 0 else -1.0     # outward normal = sign * (ey, -ex)
    out = []
    for cmds, v in zip(contours, vs):
        n = len(v)
        moved = []
        for i in range(n):
            px, py = v[i]
            j = (i - 1) % n                  # previous distinct vertex
            while j != i and v[j] == v[i]:
                j = (j - 1) % n
            k = (i + 1) % n                  # next distinct vertex
            while k != i and v[k] == v[i]:
                k = (k + 1) % n
            if j == i or k == i:
                moved.append((px + d, py))
                continue
            e1x, e1y = px - v[j][0], py - v[j][1]
            e2x, e2y = v[k][0] - px, v[k][1] - py
            l1 = math.hypot(e1x, e1y)
            l2 = math.hypot(e2x, e2y)
            n1x, n1y = sign * e1y / l1, -sign * e1x / l1
            n2x, n2y = sign * e2y / l2, -sign * e2x / l2
            bx, by = n1x + n2x, n1y + n2y
            bl = math.hypot(bx, by)
            if bl < 1e-9:                    # a full turn back: push along one normal
                ox, oy = n1x * d, n1y * d
            else:
                bx /= bl
                by /= bl
                cos_half = bx * n1x + by * n1y
                # miter limit: a needle-sharp corner is offset at most _MITER * d
                # (geometry of the offset curve, not a gate on input)
                f = d / cos_half if cos_half > 1.0 / _MITER else d * _MITER
                ox, oy = bx * f, by * f
            moved.append((px + ox + d, py + oy))
        it = iter(moved)
        for c in cmds:
            if c[0] in ("M", "L"):
                x, y = next(it)
                out.append((c[0], x, y))
            elif c[0] == "C":
                a = next(it)
                b = next(it)
                e = next(it)
                out.append(("C", a[0], a[1], b[0], b[1], e[0], e[1]))
            else:
                out.append(c)
    return out


def _builtin_info(family, bold, italic):
    style = ("Bold " if bold else "") + ("Italic" if italic else "")
    return _fontdb.FontInfo(family, style.strip() or "Regular", 700 if bold else 400,
                            bool(italic), "", 0, "builtin", "")


def font_info(font, org):
    """What actually draws `font`: a FontInfo (kind 'builtin' when the built-in
    family draws it, including a system family that is not installed)."""
    need_organism(org, "font_info")   # internal layer
    org.stress(1)
    if font._source is not None:
        face = _ext_face(font._source, org)
        w, it, fam, sub = face.sfnt.style_info(org)
        path = getattr(font._source, "path", "")
        return _fontdb.FontInfo(fam, sub, w, it, path, font._source.index,
                                face.sfnt.outline_kind, "")
    if font.family in FAMILIES:
        return _builtin_info(font.family, font.bold, font.italic)
    info = _fontdb.find_installed(font.family, font.bold, font.italic, org)
    if info is None:
        if font.strict:
            raise FontNotFound(_not_installed(font.family))
        return _builtin_info("sans", font.bold, font.italic)
    return info


# fallback="system": families with wide coverage (symbols, CJK, other scripts),
# fixed per OS -- an explicit, deterministic chain, never a scan of every font.
SYSTEM_FALLBACK = {
    "win": ("Segoe UI", "Segoe UI Symbol", "Segoe UI Emoji", "Microsoft YaHei",
            "Yu Gothic", "Meiryo", "Malgun Gothic", "Nirmala UI", "Ebrima",
            "Segoe UI Historic", "Arial Unicode MS", "SimSun"),
    "darwin": ("Helvetica Neue", "Apple Symbols", "PingFang SC", "Hiragino Sans",
               "Apple SD Gothic Neo", "Kohinoor Devanagari", "Arial Unicode MS",
               "STIXGeneral"),
    "linux": ("DejaVu Sans", "Noto Sans", "Noto Sans CJK SC", "Noto Sans Symbols",
              "Noto Sans Symbols 2", "WenQuanYi Zen Hei", "FreeSerif", "Unifont"),
}
_P_FALLBACK = 100                # a fallback chain: 1-3 fonts, heavy ~10 -> x10
_FALLBACK_HIT = OrderedDict()    # (font key, cp) -> (face, gid) for a char the
_FALLBACK_HIT_CAP = 8192         # primary face lacks; bounded (text is caller input)


_CHAIN = {}                       # (bold, italic) -> (index generation, families)


def _system_chain(font, org):
    """The installed families of SYSTEM_FALLBACK, in order. Decided ONCE per index
    generation and style: a miss on a rare character must not look a dozen
    families up again (each lookup re-checks the whole index's freshness)."""
    plat = _host.host_call("platform") or "linux"
    if plat not in SYSTEM_FALLBACK:
        plat = "linux"
    key = (bool(font.bold), bool(font.italic))
    hit = _CHAIN.get(key)                    # one dict read: atomic
    if hit is not None and hit[0] == _fontdb.index_generation():
        org.stress(1)
        fams = hit[1]
    else:
        fams = []
        for fam in SYSTEM_FALLBACK[plat]:
            org.stress(1)
            if _fontdb.find_installed(fam, font.bold, font.italic, org) is not None:
                fams.append(fam)
        fams = tuple(fams)
        _CHAIN[key] = (_fontdb.index_generation(), fams)   # 4 keys at most: one write
    return [Font(fam, font.bold, font.italic) for fam in fams]


def resolve_glyph(font, cp, org=None):
    """THE one place that decides which face draws a character: (face, gid).
    The font's own face; for a character it lacks, its `fallback` fonts in order
    (fallback="system": the per-OS list of installed wide-coverage families), then
    the built-in "sans"; if nobody has it, the primary face's .notdef box."""
    need_organism(org, "resolve_glyph")   # internal layer, organism must be threaded
    face = face_for(font, org)
    g = face.gid(cp)
    if g:
        return face, g
    key = (font._key(), cp)
    gen = _fontdb.index_generation()
    with _host.host_lock("fonts"):
        hit = _FALLBACK_HIT.get(key)
        if hit is not None and hit[0] == gen:
            _FALLBACK_HIT.move_to_end(key)
        else:
            hit = None
    if hit is not None:
        return _chain_face(hit[1], font, face, org), hit[2]
    org.stress(1)
    if font.fallback == "system":
        chain = [(("sys", f.family), f) for f in _system_chain(font, org)]
    else:
        chain = [(("fb", k), f) for k, f in enumerate(font.fallback)]
    org.strangeness(len(chain), _P_FALLBACK)          # a caller-made chain: fear its length
    chain.append((("sans",), Font("sans", font.bold, font.italic)))
    where, res = ("primary",), (face, 0)
    for w, f in chain:
        org.stress(1)
        if f.family == "fancy" and f._source is None:
            continue                                  # the stroke font has no faces
        fc = face_for(f, org)
        gg = fc.gid(cp)
        if gg:
            where, res = w, (fc, gg)
            break
    # remember WHERE the glyph was found, never the face (it would pin a whole font
    # file past the byte-bounded face cache)
    with _host.host_lock("fonts"):
        _FALLBACK_HIT[key] = (gen, where, res[1])
        while len(_FALLBACK_HIT) > _FALLBACK_HIT_CAP:
            _FALLBACK_HIT.popitem(last=False)         # cache eviction policy, not an input gate
    return res


def _chain_face(where, font, primary, org):
    if where[0] == "primary":
        return primary
    if where[0] == "fb":
        return face_for(font.fallback[where[1]], org)
    if where[0] == "sys":
        return face_for(Font(where[1], font.bold, font.italic), org)
    return face_for(Font("sans", font.bold, font.italic), org)


def clear_font_caches():
    """Drop every font cache (faces, glyph vectors and stamps, fallback hits) and
    their byte counters -- for tests and for a host that wants memory back."""
    global _XFACE_BYTES, _L1_BYTES, _L2_BYTES
    with _host.host_lock("fonts"):
        for c in (_XFACES, _SYSFACE, _FALLBACK_HIT, _L1, _L2, _faces, _CHAIN):
            c.clear()
        _XFACE_BYTES = _L1_BYTES = _L2_BYTES = 0


def vmetrics(font, size, org=None):
    """(ascent_px, descent_px, line_gap_px) for laying out lines. descent is a
    positive depth. Pixel line height = ascent + descent + line_gap."""
    need_organism(org, "vmetrics")   # internal layer, organism must be threaded
    f = face_for(font, org)
    s = size / f.units_per_em
    return f.ascender * s, -f.descender * s, f.line_gap * s


# --------------------------------------------------------------------------
# L1: (face_id, gid) -> (path tuples in font units, advance units, upm, zones)
# --------------------------------------------------------------------------
_L1 = OrderedDict()
_L1_CAP = 4096                 # glyphs kept as vectors (paths are small)
_L1_BYTES = 0
_L1_BYTE_CAP = 32 * 1024 * 1024   # and in BYTES: a foreign font's glyph can be huge
_SEG_EST = 256                  # bytes per path tuple, rounded toward danger


def _vector(face, gid, org):
    """L1 lookup/fill for one (face, gid). Interpreted once; cached."""
    global _L1_BYTES
    key = (face.face_id, gid)
    with _host.host_lock("fonts"):
        hit = _L1.get(key)
        if hit is not None:
            _L1.move_to_end(key)
            return hit
    with org.scope():                        # the interpreter's cortisol (path growth)
        path = face.glyph_path(gid, org)
    adv = face.advance(gid)
    zones = face.blue_zones(gid)
    val = (path, adv, face.units_per_em, zones)
    with _host.host_lock("fonts"):
        have = _L1.get(key)
        if have is not None:                 # another thread built it meanwhile
            return have
        _L1[key] = val
        _L1_BYTES += len(path) * _SEG_EST
        while (len(_L1) > _L1_CAP or _L1_BYTES > _L1_BYTE_CAP) and len(_L1) > 1:
            _, old = _L1.popitem(last=False)     # cache eviction policy, not an input gate
            _L1_BYTES -= len(old[0]) * _SEG_EST
    return val


def glyph_vector(font, cp, org=None):
    """L1: the glyph outline as a path (font units) + its advance (font units)."""
    need_organism(org, "glyph_vector")   # internal layer, organism must be threaded
    face, gid = resolve_glyph(font, cp, org)
    return _vector(face, gid, org)


# --------------------------------------------------------------------------
# L2: (face_id, gid, size_q) -> coverage stamp
#   stamp = (mask bytes, mw, mh, left, top)
#   mask: mw*mh grayscale coverage (0..255); left/top: pixel offset of the mask's
#   top-left corner from the pen origin sitting on the baseline (y grows down).
# --------------------------------------------------------------------------
_L2 = OrderedDict()
_L2_BYTES = 0
_L2_BYTE_CAP = 8 * 1024 * 1024   # hard ceiling on total live stamp memory
_SIZE_Q = 2.0                    # size grid (half-pixel) -> bounds distinct keys


def _quantize_size(size):
    return round(size * _SIZE_Q) / _SIZE_Q


def glyph_stamp(font, cp, size, org=None):
    """L2: rasterised coverage mask for the glyph at `size` px. Built once per
    (family,variant,cp,size); cached under a hard byte ceiling (LRU eviction)."""
    need_organism(org, "glyph_stamp")   # internal layer, organism must be threaded
    global _L2_BYTES
    sq = _quantize_size(size)
    face, gid = resolve_glyph(font, cp, org)
    key = (face.face_id, gid, sq)
    with _host.host_lock("fonts"):
        hit = _L2.get(key)
        if hit is not None:
            _L2.move_to_end(key)
            return hit

    path, adv, upm, zones = _vector(face, gid, org)
    s = sq / upm
    # scale + flip Y (font is Y-up, raster is Y-down); baseline at device y=0.
    # zone snap suppresses sub-pixel overshoot fringe (see _snap_dev_y).
    dpath = _scale_flip(path, s, zones)
    stamp = _rasterise_stamp(dpath, org)
    with _host.host_lock("fonts"):
        have = _L2.get(key)
        if have is not None:                 # another thread built it meanwhile
            return have
        _L2[key] = stamp
        _L2_BYTES += len(stamp[0])
        while _L2_BYTES > _L2_BYTE_CAP and len(_L2) > 1:
            _, old = _L2.popitem(last=False)    # cache eviction policy, not an input gate
            _L2_BYTES -= len(old[0])
    return stamp


# A zone is only snapped while its overshoot is sub-pixel (that is the fringe we
# fight). At display sizes the overshoot spans real pixels and IS meant to show,
# so snapping disables itself -- a poor-man's BlueScale.
_SNAP_MAX_OVERSHOOT_PX = 0.9


def _snap_dev_y(yf, s, zones):
    """font-unit y -> device y (Y flipped). Snap only where the glyph SITS on a
    line (baseline, descender): collapse the sub-pixel overshoot onto the grid so
    the bottom fringe disappears. Free round caps (top zones) are left alone --
    snapping them per-point flattens the arc (the "eaten tops" artifact)."""
    for (lo, hi, ref, is_bottom) in zones:
        if is_bottom and lo <= yf <= hi and (hi - lo) * s <= _SNAP_MAX_OVERSHOOT_PX:
            return float(round(-ref * s))
    return -yf * s


def _scale_flip(path, s, zones=()):
    out = []
    for c in path:
        op = c[0]
        if op == "M" or op == "L":
            out.append((op, c[1] * s, _snap_dev_y(c[2], s, zones)))
        elif op == "C":
            out.append((op, c[1] * s, _snap_dev_y(c[2], s, zones),
                        c[3] * s, _snap_dev_y(c[4], s, zones),
                        c[5] * s, _snap_dev_y(c[6], s, zones)))
        else:
            out.append(c)                # Z
    return out


def _rasterise_stamp(dpath, org):
    """Flatten `dpath` (device space, baseline at y=0) and fill it into a tight
    coverage mask. Returns (mask, mw, mh, left, top)."""
    subs = flatten_path(dpath, DEFAULT_FLATTEN_TOLERANCE, org)
    rings = [pts for pts, _closed in subs]      # fill wants bare point lists
    if not rings:
        return (bytearray(), 0, 0, 0, 0)
    xmin = ymin = 1e30
    xmax = ymax = -1e30
    for pts in rings:
        for (x, y) in pts:
            if x < xmin: xmin = x
            if x > xmax: xmax = x
            if y < ymin: ymin = y
            if y > ymax: ymax = y
    left = int(math.floor(xmin)) - 1
    top = int(math.floor(ymin)) - 1
    mw = int(math.ceil(xmax)) - left + 1
    mh = int(math.ceil(ymax)) - top + 1
    if mw <= 0 or mh <= 0:
        return (bytearray(), 0, 0, 0, 0)
    # shift rings into the mask's local frame
    local = [[(x - left, y - top) for (x, y) in pts] for pts in rings]
    mask = bytearray(mw * mh)
    fill_polygons_aa(mask, mw, mh, local, bytes([255]), "nonzero", None,
                     4, True, org)
    return (mask, mw, mh, left, top)


# --------------------------------------------------------------------------
# Blit: composite a coverage stamp onto the target in a colour.
# --------------------------------------------------------------------------
def blit_stamp(buf, width, height, stamp, ox, oy, color, org=None, clip=None):
    """Alpha-composite `stamp` at pen origin (ox, oy) [baseline], colour `color`
    (bytes, bpp channels). Straight coverage blend onto opaque-ish targets.
    `clip` = (x0, y0, x1, y1) restricts drawing to that half-open box."""
    need_organism(org, "blit_stamp")   # internal layer, organism must be threaded
    mask, mw, mh, left, top = stamp
    if mw == 0:
        return
    bpp = len(color)
    org.stress(1 + (mw * mh) // 4096)          # blit work, cheap but charged
    cx0, cy0, cx1, cy1 = (0, 0, width, height) if clip is None else clip
    if cx0 < 0: cx0 = 0
    if cy0 < 0: cy0 = 0
    if cx1 > width: cx1 = width
    if cy1 > height: cy1 = height
    x0 = ox + left
    y0 = oy + top
    if bpp not in (1, 3, 4):
        raise ValueError("blit_stamp: 8-bit targets only (wide formats composite a "
                         "bgra8 text layer instead)")
    nch = 3 if bpp >= 3 else 1
    has_a = bpp == 4
    src_a = (color[3] / 255.0) if has_a else 1.0
    opaque = src_a >= 1.0
    for my in range(mh):
        yy = y0 + my
        if yy < cy0 or yy >= cy1:
            continue
        row = my * mw
        for mx in range(mw):
            a = mask[row + mx]
            if not a:
                continue
            xx = x0 + mx
            if xx < cx0 or xx >= cx1:
                continue
            di = (yy * width + xx) * bpp
            if a == 255 and opaque:
                buf[di:di + bpp] = color
                continue
            sa = (a / 255.0) * src_a             # coverage x source alpha
            if has_a:                            # straight-alpha source-over
                da = buf[di + 3] / 255.0
                oa = sa + da - sa * da
                if oa <= 1e-9:
                    buf[di + 3] = 0
                    continue
                wd = da * (1.0 - sa)
                r = 1.0 / oa
                for k in range(nch):
                    buf[di + k] = int((color[k] * sa + buf[di + k] * wd) * r + 0.5)
                buf[di + 3] = int(oa * 255.0 + 0.5)
            else:
                inv = 1.0 - sa
                for k in range(nch):
                    buf[di + k] = int(buf[di + k] * inv + color[k] * sa + 0.5)


# --------------------------------------------------------------------------
# Outline text render core (upright). Layout by real advances (hmtx). Full
# integration into the public text API (draw_text/measure/...) is layered on top.
# --------------------------------------------------------------------------
def draw_outline_text(buf, width, height, x, baseline, color, text, font, size,
                      org=None, letter_spacing=1.0):
    """Draw `text` in an outline `font` with its pen origin at (x, baseline).
    Returns the advance width in pixels."""
    need_organism(org, "draw_outline_text")   # internal layer, organism must be threaded
    penx = float(x)
    for ch in text:
        cp = ord(ch)
        org.stress(1)                          # per-glyph tick (frequency tax)
        stamp = glyph_stamp(font, cp, size, org)
        blit_stamp(buf, width, height, stamp, int(round(penx)), int(round(baseline)),
                   color, org)
        _, adv, upm, _ = glyph_vector(font, cp, org)
        penx += adv * (size / upm) * letter_spacing
    return penx - x
