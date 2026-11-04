# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""The system font index: which font files are installed, and which one is
"Arial, bold".

Plain directory walking, the same on Windows, macOS and Linux -- no registry, no
fontconfig, no dependency. From each candidate file only the table directory and
the 'head', 'name' and 'OS/2' tables are read (pieces, each paid before it is read),
never the whole file: a Linux box with Noto + TeX easily holds 3000+ font files and
half a gigabyte.

Every touch of the file system goes through the host door (host.py): the folders
come from door.font_dirs(), listings from door.scan_dir(), files from
door.open_file(). Without those door methods there are simply no system fonts.

Vegetative (the fonts folder is input anybody may have written into):
  * every directory level descends one shared nesting level (a bottomless tree dies
    on the depth exponent); links to DIRECTORIES are not followed (the standard
    semantics of a directory walk -- and the end of link cycles), links to FILES are
    (Linux fonts often live behind /etc/alternatives);
  * every directory entry costs a tick and its name pays for its length;
  * only regular files are opened (the door refuses a FIFO or a device behind a
    .ttf name on the open handle); each piece read is cortisol first and exactly as
    long as the file's own table directory says, within the file size;
  * a broken font is skipped with its reason (it must not lose the whole index), but
    Burnout / CortisolOverflow are never swallowed.
"""
import struct
from collections import namedtuple, OrderedDict

from . import host as _host
from ._core import need_organism, Burnout, CortisolOverflow, EnvHomeostasis, Limits
from ._sfnt import FontError, parse_name_table, parse_style, _P_COLLECTION, _P_TABLES

FontInfo = namedtuple("FontInfo", "family style weight italic path index kind synthetic")
FontInfo.__doc__ = """One installed face. family/style as the font names itself
(typographic names preferred), weight 1..1000, italic, the file and its member index,
kind 'truetype' | 'cff' | 'builtin', and `synthetic` -- '' or the style microimg
draws on top of it ('bold', 'italic', 'bold+italic') when the family lacks it."""

_EXTS = (".ttf", ".otf", ".ttc", ".otc")
# A file probe is a small decode of its own: directory + head + name + OS/2.
# Honest: ~1-50 k ticks and a few KB; heavy (a 500 KB multilingual name table, a
# 20-member collection): ~1 M ticks, a few MB. Its own reserve is x10 of that.
_PROBE_SEROTONIN = 10_000_000
_PROBE_CORTISOL = 64 * 1024 * 1024
_P_NAME_TABLE = 5_000_000        # a 'name' table: 1-50 KB, heavy ~500 KB (many languages)
_P_DIR_ENTRIES = 50_000          # files in the font folders: 100-600, heavy 3-5k (Linux)
_ENTRY_BYTES = 512               # a kept directory entry, rounded toward danger



def _entry_path(door, folder, name):
    """The path of a listed entry: the door's own syntax when it says, else "/"
    (which every operating system the default door runs on accepts)."""
    j = getattr(door, "join_path", None)
    if j is not None:
        return j(folder, name)
    return folder.rstrip("/\\") + "/" + name

def font_dirs():
    """The folders searched, in order (the host door decides them)."""
    return list(_host.host_call("font_dirs", default=()) or ())


# --------------------------------------------------------------------------
# Reading the few pieces of a file the index needs
# --------------------------------------------------------------------------
def _read_at(f, size, off, n, org):
    """Exactly n bytes at off, inside a file of `size` bytes: cortisol first."""
    if off < 0 or n < 0 or off + n > size:
        raise FontError("table outside the file")
    org.charge(n)
    b = f.read_at(off, n)
    if len(b) != n:
        raise FontError("file shorter than its directory says")
    return b


def _probe_member(f, size, base, org):
    """One SFNT inside the file at `base` -> (kind, family, style, weight, italic,
    names) or None if it has no outlines we draw."""
    hdr = _read_at(f, size, base, 12, org)
    tag = hdr[:4]
    if tag not in (b"OTTO", b"\x00\x01\x00\x00", b"true"):
        raise FontError("not an SFNT font: %r" % tag)
    num = struct.unpack_from(">H", hdr, 4)[0]
    org.strangeness(num, _P_TABLES)
    rec = _read_at(f, size, base + 12, 16 * num, org)
    tables = {}
    for i in range(num):
        t = rec[16 * i:16 * i + 4].decode("latin-1")
        off, ln = struct.unpack_from(">II", rec, 16 * i + 8)
        tables[t] = (off, ln)
    if "CFF " in tables:
        kind = "cff"
    elif "glyf" in tables and "loca" in tables:
        kind = "truetype"
    else:
        return None                                  # CFF2-only, bitmap-only...
    mac_style = 0
    if "head" in tables and tables["head"][1] >= 54:
        h = _read_at(f, size, tables["head"][0], 54, org)
        mac_style = struct.unpack_from(">H", h, 44)[0]
    os2 = None
    if "OS/2" in tables and tables["OS/2"][1] >= 64:
        os2 = _read_at(f, size, tables["OS/2"][0], 64, org)
    names = {}
    if "name" in tables:
        o, ln = tables["name"]
        org.strangeness(ln, _P_NAME_TABLE)
        nb = _read_at(f, size, o, ln, org)
        names = parse_name_table(nb, 0, ln, org)
    weight, italic = parse_style(os2, mac_style)
    family = names.get(16) or names.get(1) or ""
    style = names.get(17) or names.get(2) or ""
    return kind, family, style, weight, italic, names


def open_regular(path):
    """Open a font file through the host door -> (handle, size). The door opens
    regular files only and never blocks on a FIFO or a device; any refusal comes
    back as FontError."""
    if not _host.host_has("open_file"):
        raise FontError("cannot open font file %r: the host gives no file access" % (path,))
    try:
        f = _host.get_host().open_file(path)
    except OSError as e:
        raise FontError("cannot open font file %r: %s" % (path, e.strerror or e)) from None
    return f, int(f.size)


def probe_file(path, org):
    """[(index, kind, family, style, weight, italic, names)] for a font file."""
    need_organism(org, "probe_file")   # internal layer
    org.stress(1)
    f, size = open_regular(path)
    out = []
    with org.scope(), f:                             # the pieces read: transient
        if size < 12:
            raise FontError("too small")
        head = _read_at(f, size, 0, 12, org)
        if head[:4] == b"ttcf":
            n = struct.unpack_from(">I", head, 8)[0]
            org.strangeness(n, _P_COLLECTION)
            offs = struct.unpack_from(">%dI" % n, _read_at(f, size, 12, 4 * n, org))
        else:
            offs = (0,)
        for i, base in enumerate(offs):
            org.stress(1)
            r = _probe_member(f, size, base, org)
            if r is not None:
                out.append((i,) + r)
    return out


# --------------------------------------------------------------------------
# The index
# --------------------------------------------------------------------------
_Entry = namedtuple("_Entry", "info keys")
_INDEX = {"sig": None, "entries": (), "skipped": (), "gen": 0}
# "sig": ((dir, mtime) of every folder seen, (path, dir, name, size, mtime) of every
# font file):
# a font overwritten IN PLACE does not touch its folder's mtime, so files count too.
# "gen" grows on every rebuild: caches built on the index (resolved faces, fallback
# hits) compare it and drop themselves when it moved.


def _norm(name):
    return "".join(ch for ch in name.lower() if ch not in " -_")


def _walk(dirs, org):
    """Font files under `dirs` + the (dir, mtime) signature of every folder seen,
    + {file: (size, mtime_ns)} from the same listings."""
    door = _host.get_host()
    files = []
    stats = {}
    sig = []
    n_entries = [0]

    def visit(d):
        mt = door.dir_mtime(d)
        if mt is None:
            return
        try:
            listing = door.scan_dir(d)
        except OSError:
            return
        sig.append((d, mt))
        kept = []
        for ent in listing:                          # each entry is paid BEFORE it is
            n_entries[0] += 1                        # kept (a folder of 10 M files dies
            org.stress(1)                            # here, not after keeping them all)
            org.strangeness(n_entries[0], _P_DIR_ENTRIES)
            org.strangeness(len(ent[0]), 2560)       # a name: <= 255 bytes by FS
            org.charge(_ENTRY_BYTES)
            kept.append(ent)
        kept.sort(key=lambda e: e[0])                # a deterministic order
        for name, kind, size, mtime in kept:
            path = _entry_path(door, d, name)
            if kind == "dir":
                with org.descend():                  # depth, before descending
                    visit(path)
            elif kind == "file" and name.lower().endswith(_EXTS):
                files.append(path)
                stats[path] = (d, name, int(size), int(mtime))
    for d in dirs:
        visit(d)
    return files, tuple(sig), stats


def _have_files():
    return all(_host.host_has(m) for m in ("font_dirs", "scan_dir", "dir_mtime", "open_file"))


def _top_signature():
    """(dir, mtime) of the top font folders -- what a failed build waits on."""
    out = []
    for d in font_dirs():
        mt = _host.get_host().dir_mtime(d)
        if mt is not None:
            out.append((d, mt))
    return tuple(out)


def _stat_files(by_dir, org):
    """{(dir, name): (size, mtime_ns)} through ONE listing per folder (on Windows
    the listing itself carries size and time: no per-file request)."""
    door = _host.get_host()
    out = {}
    for d, want in by_dir.items():
        org.stress(1)
        try:
            listing = door.scan_dir(d)
        except OSError:
            continue
        org.stress(1 + (len(listing) >> 4))
        for name, kind, size, mtime in listing:
            if kind == "file" and name in want:
                out[(d, name)] = (int(size), int(mtime))
    return out


def _signature(org, sig):
    """Freshness check of a snapshot `sig` of the index: every folder and every
    font file it saw, unchanged. Asks the door: never called under a lock."""
    if sig is None:
        return None
    dirs, files = sig
    org.stress(1 + len(dirs))
    door = _host.get_host()
    for d, mt in dirs:
        if door.dir_mtime(d) != mt:
            return None
    by_dir = {}
    for _p, d, name, _size, _mt in files:
        by_dir.setdefault(d, set()).add(name)
    now = _stat_files(by_dir, org)
    for _p, d, name, size, mt in files:
        if now.get((d, name)) != (size, mt):
            return None
    return sig


# The switch: system fonts on/off for the whole process. Off = microimg draws only
# its built-in families (and fonts handed in explicitly via Font.from_file /
# Font.from_bytes); no font folder is ever read. Default from the environment
# (MICROIMG_SYSTEM_FONTS=0/off/false/no), read once; set_system_fonts() at runtime.
_SWITCH = {"on": None}


def system_fonts_enabled():
    """True when system fonts are used (the default)."""
    on = _SWITCH["on"]
    if on is None:
        # the door is asked OUTSIDE the lock (its own locks may rank above ours);
        # the first answer published wins
        v = (_host.host_call("setting", "MICROIMG_SYSTEM_FONTS") or "1").strip().lower()
        with _host.host_lock("fonts"):
            if _SWITCH["on"] is None:
                _SWITCH["on"] = v not in ("0", "off", "false", "no")
            on = _SWITCH["on"]
    return on


def set_system_fonts(enabled):
    """Turn system fonts on or off for the whole process. Every cache built on the
    index (resolved families, opened system faces, fallback hits) is invalidated, so
    the change applies to the very next draw. Returns the previous setting."""
    system_fonts_enabled()                   # settle the default first (asks the door)
    with _host.host_lock("fonts"):
        prev = _SWITCH["on"]
        on = bool(enabled)
        if on != prev:
            _SWITCH["on"] = on
            _forget_index()
        return prev


def _forget_index():
    """Drop the index and everything built on it (the caller holds the fonts lock)."""
    _INDEX["sig"] = None
    _INDEX["gen"] += 1
    _INDEX["entries"] = ()
    _INDEX["skipped"] = ()
    _RESOLVED.clear()


@_host.on_host_change
def _fontdb_door_changed():
    with _host.host_lock("fonts"):
        _SWITCH["on"] = None                 # the new door's settings decide again
        _forget_index()


def font_index(org, refresh=False):
    """The entries of the system font index, rebuilt when a folder changed. The
    build is the library's own process on the shared environment (EnvHomeostasis):
    the caller pays a toll -- a tick per call, a tick per file indexed for it."""
    need_organism(org, "font_index")   # internal layer
    org.stress(1)
    # Every touch of the door (listing folders, probing files, checking times) runs
    # OUTSIDE the lock: a host's door may take locks of its own that rank above the
    # library's. The lock only guards reading a snapshot and installing a new index.
    while True:
        if not system_fonts_enabled() or not _have_files():
            return ()                                # switched off: no folder is read
        with _host.host_lock("fonts"):
            sig, entries, gen = _INDEX["sig"], _INDEX["entries"], _INDEX["gen"]
        if not refresh and sig is not None and _signature(org, sig) is not None:
            return entries
        built = _build_index(org)
        with _host.host_lock("fonts"):
            if _INDEX["gen"] == gen:
                _forget_index()
                _INDEX["sig"], _INDEX["entries"], _INDEX["skipped"] = built
                return _INDEX["entries"]
            if _INDEX["sig"] is not None:
                # another thread installed a fresh index meanwhile: take it, drop ours
                return _INDEX["entries"]
        # the index was dropped meanwhile (the switch or the door changed): ours may
        # describe the old world -- start over (each round pays its toll)
        refresh = False
        org.stress(1)


def _build_index(org):
    """Walk the folders and probe every font file -> (sig, entries, skipped). Talks
    to the door; touches no shared state (the caller installs the result)."""
    walk_org = EnvHomeostasis(Limits())
    try:
        files, sig, stats = _walk(font_dirs(), walk_org)
    except (Burnout, CortisolOverflow) as e:
        # the folders themselves are absurd (a bottomless tree, a flood of entries):
        # no index -- system families fall back to the built-ins until they change
        org.stress(1)
        return ((_top_signature(), ()), (),
                (("<font folders>", "panicked: %s: %s" % (type(e).__name__, e)),))
    org.stress(1 + len(files))                       # the caller's toll
    entries = []
    skipped = []
    for p in files:
        probe_org = EnvHomeostasis(Limits(step_budget=_PROBE_SEROTONIN,
                                          max_output_bytes=_PROBE_CORTISOL))
        try:
            members = probe_file(p, probe_org)
        except (Burnout, CortisolOverflow) as e:     # that FILE panicked: skip it,
            skipped.append((p, "panicked: %s" % type(e).__name__))   # loudly
            continue
        except (FontError, OSError, struct.error, IndexError, UnicodeDecodeError) as e:
            skipped.append((p, str(e)[:120]))
            continue
        for (i, kind, family, style, weight, italic, names) in members:
            if not family:
                continue
            info = FontInfo(family, style, weight, italic, p, i, kind, "")
            keys = {_norm(n) for n in (family, names.get(1, ""), names.get(4, ""),
                                       names.get(6, "")) if n}
            entries.append(_Entry(info, frozenset(keys)))
    return ((sig, tuple((p,) + stats[p] for p in files)), tuple(entries), tuple(skipped))


_RESOLVED = OrderedDict()        # (family key, bold, italic) -> FontInfo | None
_RESOLVED_CAP = 512              # names come from the CALLER: a bounded cache


def find_installed(family, bold, italic, org):
    """Best installed face for (family, bold, italic) -> FontInfo, or None.
    A full name / PostScript name ("Arial Bold", "Arial-BoldMT") picks that very
    face; a family name picks the face whose weight and slant are closest, and
    `synthetic` says what microimg must add (a regular face asked to be bold)."""
    need_organism(org, "find_installed")   # internal layer
    org.strangeness(len(family), 10_000)    # a family name: 5-40 chars, heavy ~100
    org.stress(1 + (len(family) >> 6))
    key = (_norm(family), bool(bold), bool(italic))
    gen = _INDEX["gen"]                      # read BEFORE: if the index is rebuilt
    ents = font_index(org)                   # from here on, nothing is remembered
    with _host.host_lock("fonts"):
        if key in _RESOLVED:
            _RESOLVED.move_to_end(key)
            return _RESOLVED[key]
    want_w = 700 if bold else 400
    best = None
    for e in ents:
        if key[0] not in e.keys:
            continue
        inf = e.info
        exact_face = key[0] != _norm(inf.family)     # matched a full/PostScript name
        score = (0 if exact_face else 1,
                 0 if inf.italic == key[2] or exact_face else 1,
                 0 if exact_face else abs(inf.weight - want_w),
                 inf.path, inf.index)
        if best is None or score < best[0]:
            best = (score, inf)
    if best is None:
        _remember(key, None, gen)
        return None
    score, inf = best
    synth = []
    if score[0] and bold and inf.weight < 600:
        synth.append("bold")
    if score[0] and italic and not inf.italic:
        synth.append("italic")
    res = inf._replace(synthetic="+".join(synth))
    _remember(key, res, gen)
    return res


def _remember(key, val, gen):
    with _host.host_lock("fonts"):
        if _INDEX["gen"] != gen:             # the index moved on meanwhile: do not
            return                           # file an answer from the old one
        _RESOLVED[key] = val
        while len(_RESOLVED) > _RESOLVED_CAP:
            _RESOLVED.popitem(last=False)    # cache eviction policy, not an input gate


def index_generation():
    """Grows on every rebuild of the index (for caches built on top of it)."""
    return _INDEX["gen"]


def skipped_fonts():
    """[(path, reason)] of the font files the last index build could not read."""
    return list(_INDEX["skipped"])
