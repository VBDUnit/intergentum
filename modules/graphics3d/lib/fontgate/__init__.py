# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""fontgate -- the one door to the operating system's fonts.

Exactly one kind of access to the world is allowed through it:

    READ  &&  A FONT FILE  &&  THE ONE SYSTEM FONT FOLDER OF THE OS

* extensions: a white list -- .ttf, .otf, .ttc, .otc (the requested name AND the
  file it finally resolves to);
* the folder: one per OS -- Windows ``%WINDIR%\\Fonts``, macOS
  ``/System/Library/Fonts``, Linux ``/usr/share/fonts``; no user folders;
* sub-folders: forbidden on Windows and macOS (fonts lie in the folder itself);
  allowed on Linux, but only down into that folder: the path is checked AFTER every
  symbolic link is resolved, and a link that leads out of the folder is refused;
* no writing: the door has no method that writes, and the hosts that put it in front
  of a general file access refuse every write into the folder.

The door checks first and touches the world only after: every request is judged on
its text (inside the folder? the right extension? no sub-folder where none is
allowed?), then resolved link by link, then judged again on the resolved path.

The library itself never touches the world. It asks a *world* object, handed in by
the host, for five things (all synchronous; OSError is the world's answer):

    link_kind(path) -> 'file' | 'dir' | 'link' | 'other' | None   (no link followed;
                                                                    None: no such name)
    read_link(path) -> str | None        the target as written in the link; None: the
                                         host cannot read link targets (the link is
                                         then refused)
    list_names(path) -> [name, ...]      the names in a folder
    stat(path) -> (size, mtime_ns)       of a regular file (links followed)
    names(path) -> int                   how many names (hard links) the regular file has
                                         (links followed); a host layer refuses a file
                                         with more than one, as everywhere else
    dir_mtime(path) -> int               modification time (ns) of a folder
    read(path, offset, size) -> bytes    of a regular file; size None: to the end

``os_world`` (loaded lazily, only where the host asks for it) is that world on the
plain standard library -- for a process without the host system (a worker). A host
with its own way to the world (acts) writes its own world object.

Two ready doors over a gate: ``MicroimgDoor`` (the file part of microimg's host door,
the rest delegated to the door it wraps) and ``MicrodocFontHost`` (the font host of
microviz / micropdf, ``font_sources(host=...)``).
"""
import errno

__version__ = "0.4.0"

EXTENSIONS = (".ttf", ".otf", ".ttc", ".otc")
LINUX, WINDOWS, DARWIN = "linux", "windows", "darwin"
#: The one system font folder of each OS (owner's decision 03.11).
LINUX_ROOT = "/usr/share/fonts"
DARWIN_ROOT = "/System/Library/Fonts"
WINDOWS_FOLDER = "Fonts"
FILE, DIR, LINK, OTHER = "file", "dir", "link", "other"
#: Links followed while resolving one path: the Linux kernel's own limit (MAXSYMLINKS
#: = 40, then ELOOP) -- deeper is a loop or an attack, never a real font layout.
MAX_LINKS = 40


class FontGateRefused(PermissionError):
    """The gate refused the request: not a font file, not in the system font folder,
    a sub-folder where none is allowed, a link that leads out, or a write. An OSError
    (EACCES), so every caller that already handles "permission denied" handles it."""

    def __init__(self, reason, path):
        super().__init__(errno.EACCES, "font gate: %s" % reason, path)
        self.reason = reason


def system_of(name):
    """The OS family from a platform name ('Linux', 'linux', 'Windows', 'win32',
    'Darwin', 'darwin', ...) -> LINUX | WINDOWS | DARWIN, or None (no system font
    folder is known for it)."""
    low = str(name or "").strip().lower()
    if low.startswith("win"):
        return WINDOWS
    if low == "darwin":
        return DARWIN
    if low.startswith("linux"):
        return LINUX
    return None


def root_for(system, windir=None):
    """The system font folder of `system` (LINUX / WINDOWS / DARWIN); Windows needs
    the Windows folder (%WINDIR%). None when there is none to give."""
    if system == LINUX:
        return LINUX_ROOT
    if system == DARWIN:
        return DARWIN_ROOT
    if system == WINDOWS and windir:
        return windir.rstrip("\\/") + "\\" + WINDOWS_FOLDER
    return None


def has_font_extension(name):
    return name.lower().endswith(EXTENSIONS)


class Gate:
    """The rules of the door over one world. `system` picks the policy (sub-folders,
    case of names); `root` is the font folder; `world` is the host's world object."""

    __slots__ = ("system", "root", "subdirs", "_world", "_anchor", "_parts", "_fold", "_real_root")

    def __init__(self, system, root, world):
        if system not in (LINUX, WINDOWS, DARWIN):
            raise ValueError("font gate: unknown system %r" % (system,))
        self.system = system
        self.subdirs = system == LINUX
        self._fold = system in (WINDOWS, DARWIN)     # case-insensitive file systems by default
        self._world = world
        parsed = self._parse(root)
        if parsed is None or not parsed[1]:
            raise ValueError("font gate: the font folder must be an absolute path below the root, got %r" % (root,))
        self._anchor, self._parts = parsed
        self.root = self._join(self._anchor, self._parts)
        self._real_root = None

    @classmethod
    def for_system(cls, platform_name, windir, world):
        """The gate of this OS, or None when its font folder is unknown."""
        system = system_of(platform_name)
        root = root_for(system, windir)
        if root is None:
            return None
        return cls(system, root, world)

    # --- path text ---------------------------------------------------------

    def _parse(self, path):
        """(anchor, parts) of an absolute path, or None. Separators: '/' (and '\\' on
        Windows); the anchor is '/' or 'X:/'. '.' and '..' are kept as parts."""
        if not isinstance(path, str) or not path:
            return None
        text = path.replace("\\", "/") if self.system == WINDOWS else path
        if self.system == WINDOWS and len(text) >= 2 and text[1] == ":" and text[0].isalpha():
            anchor, rest = text[:2].upper() + "/", text[2:]
            if not rest.startswith("/"):
                return None                               # 'C:fonts' is relative to a drive's cwd
        elif text.startswith("/"):
            anchor, rest = "/", text
        else:
            return None
        return anchor, [part for part in rest.split("/") if part]

    @staticmethod
    def _join(anchor, parts):
        return anchor + "/".join(parts)

    def _key(self, part):
        return part.casefold() if self._fold else part

    def _depth(self, anchor, parts, base_anchor, base_parts):
        """How deep `parts` lie below the base folder: 0 -- the folder itself, 1 -- in it,
        2+ -- in a sub-folder; None -- not below it."""
        if self._key(anchor) != self._key(base_anchor) or len(parts) < len(base_parts):
            return None
        for mine, theirs in zip(parts, base_parts):
            if self._key(mine) != self._key(theirs):
                return None
        return len(parts) - len(base_parts)

    def _request(self, path):
        """A requested path -> (anchor, parts); a relative path or '.' / '..' -- refused
        (the gate judges the path as written, it does not normalise it into the folder)."""
        parsed = self._parse(path)
        if parsed is None:
            raise FontGateRefused("not an absolute path", path)
        anchor, parts = parsed
        if any(part in (".", "..") for part in parts):
            raise FontGateRefused("'.' and '..' are not allowed", path)
        return anchor, parts

    def covers(self, path):
        """The path, as written, is the font folder or lies inside it (no world touched).
        Hosts that put the gate in front of a general file access route by this."""
        parsed = self._parse(path)
        if parsed is None:
            return False
        return self._depth(parsed[0], parsed[1], self._anchor, self._parts) is not None

    def permits_declaration(self, path):
        """Recognize literal, absolute font names in an access declaration without touching disk."""
        if not isinstance(path, str) or any(c in path for c in "*?[") or path.startswith("//"):
            return False
        if self.system != WINDOWS and "\\" in path:
            return False
        try:
            anchor, parts = self._request(path)
        except FontGateRefused:
            return False
        depth = self._depth(anchor, parts, self._anchor, self._parts)
        return depth == 0 or (depth is not None and
                              (self.subdirs or (depth == 1 and has_font_extension(parts[-1]))))

    # --- resolving links ---------------------------------------------------

    def resolve(self, path):
        """The path with every symbolic link resolved, component by component (the
        world's link_kind / read_link) -> canonical text. FileNotFoundError when a
        component is missing; a link the world cannot read -- refused."""
        parsed = self._parse(path)
        if parsed is None:
            raise FontGateRefused("not an absolute path", path)
        return self._walk(parsed[0], [], parsed[1], path)

    def _walk(self, anchor, done, pending, path):
        done, pending, hops = list(done), list(pending), 0
        while pending:
            name = pending.pop(0)
            if name in ("", "."):
                continue
            if name == "..":
                if done:
                    done.pop()
                continue
            candidate = self._join(anchor, done + [name])
            kind = self._world.link_kind(candidate)
            if kind is None:
                raise FileNotFoundError(errno.ENOENT, "No such file or directory", path)
            if kind == LINK:
                hops += 1
                if hops > MAX_LINKS:
                    raise OSError(errno.ELOOP, "Too many levels of symbolic links", path)
                target = self._world.read_link(candidate)
                if not target:
                    raise FontGateRefused("a link whose target cannot be read", path)
                parsed = self._parse(target)
                if parsed is not None:                      # absolute target: start over from its anchor
                    anchor, done, parts = parsed[0], [], parsed[1]
                else:                                       # relative: from the link's folder
                    text = target.replace("\\", "/") if self.system == WINDOWS else target
                    parts = [part for part in text.split("/") if part]
                pending = parts + pending
                continue
            if pending and kind != DIR:
                raise NotADirectoryError(errno.ENOTDIR, "Not a directory", path)
            done.append(name)
        return self._join(anchor, done)

    def _root_real(self):
        """The font folder itself, resolved (the folder may sit behind a link of the OS)."""
        real = self._real_root
        if real is None:
            real = self._real_root = self._parse(self.resolve(self.root))
        return real

    # --- the rules ---------------------------------------------------------

    def _real_depth(self, real, path):
        anchor, parts = self._parse(real)
        root_anchor, root_parts = self._root_real()
        depth = self._depth(anchor, parts, root_anchor, root_parts)
        if depth is None:
            raise FontGateRefused("a link leads out of the system font folder", path)
        return depth

    def _file_text(self, path):
        anchor, parts = self._request(path)
        depth = self._depth(anchor, parts, self._anchor, self._parts)
        if depth is None or depth == 0:
            raise FontGateRefused("not inside the system font folder", path)
        if depth > 1 and not self.subdirs:
            raise FontGateRefused("sub-folders of the system font folder are not allowed on this OS", path)
        if not has_font_extension(parts[-1]):
            raise FontGateRefused("not a font file (.ttf, .otf, .ttc, .otc)", path)
        return anchor, parts

    def _file_real(self, real, path):
        depth = self._real_depth(real, path)
        if depth == 0 or (depth > 1 and not self.subdirs):
            raise FontGateRefused("a link leads out of the system font folder", path)
        if not has_font_extension(real.rsplit("/", 1)[-1]):
            raise FontGateRefused("a link leads to a file that is not a font", path)
        if self._world.link_kind(real) != FILE:
            raise FontGateRefused("not a regular file", path)
        return real

    def check_file(self, path):
        """A font file the gate lets read -> its resolved path; otherwise FontGateRefused
        (or the world's OSError: no such file)."""
        self._file_text(path)
        return self._file_real(self.resolve(path), path)

    def check_dir(self, path):
        """The font folder (or, on Linux, a sub-folder of it) -> its resolved path."""
        anchor, parts = self._request(path)
        depth = self._depth(anchor, parts, self._anchor, self._parts)
        if depth is None:
            raise FontGateRefused("not inside the system font folder", path)
        if depth > 0 and not self.subdirs:
            raise FontGateRefused("sub-folders of the system font folder are not allowed on this OS", path)
        real = self.resolve(path)
        depth = self._real_depth(real, path)
        if depth > 0 and not self.subdirs:
            raise FontGateRefused("a link leads out of the system font folder", path)
        if self._world.link_kind(real) != DIR:
            raise NotADirectoryError(errno.ENOTDIR, "Not a directory", path)
        return real

    def list_dir(self, path):
        """What the gate shows of a folder: [(name, kind, resolved path)] sorted by name,
        kind FILE (a font file the gate lets read) or DIR (a real sub-folder -- Linux only;
        a link to a folder is not shown: the walk never follows folder links). Anything
        else is not shown at all."""
        real_dir = self.check_dir(path)
        anchor, parts = self._request(path)
        real_anchor, real_parts = self._parse(real_dir)
        out = []
        for name in sorted(self._world.list_names(real_dir)):
            if not isinstance(name, str) or not name or name in (".", "..") or "/" in name or "\\" in name:
                continue
            child = self._join(anchor, parts + [name])
            try:
                if has_font_extension(name):
                    self._file_text(child)
                    real = self._walk(real_anchor, real_parts, [name], child)
                    out.append((name, FILE, self._file_real(real, child)))
                elif self.subdirs and self._world.link_kind(self._join(real_anchor, real_parts + [name])) == DIR:
                    out.append((name, DIR, self._join(real_anchor, real_parts + [name])))
            except OSError:
                continue                   # refused, vanished or unreadable: not shown
        return out

    def stat(self, path):
        """(size, mtime_ns) of a font file the gate lets read."""
        return self._world.stat(self.check_file(path))

    def names(self, path):
        """How many names (hard links) a font file the gate lets read has -- the real count,
        so the host's guard against files with several names works here as everywhere."""
        return self._world.names(self.check_file(path))

    def dir_mtime(self, path):
        """Modification time (ns) of the font folder (or, on Linux, a sub-folder of it)."""
        return self._world.dir_mtime(self.check_dir(path))

    def read(self, path, offset=0, size=None):
        """Bytes of a font file the gate lets read."""
        return self._world.read(self.check_file(path), offset, size)

    def refuse_write(self, path):
        """Every write into the folder: refused (the door only reads)."""
        raise FontGateRefused("the system font folder is read-only", path)


# =============================================================================
# The OS world, for a process without the host system (a worker)
# =============================================================================
def os_gate():
    """The gate of the OS this process runs on, over the plain standard library (the
    ``os_world`` file -- external environment, loaded only here). None: no system
    font folder is known for this OS."""
    from . import os_world
    return Gate.for_system(os_world.system(), os_world.windir(), os_world.OsWorld())


# =============================================================================
# Ready doors over a gate
# =============================================================================
class _Handle:
    """An open font file for microimg: size, mtime_ns, read_at, close; a context manager."""

    __slots__ = ("_gate", "_real", "size", "mtime_ns")

    def __init__(self, gate, real, size, mtime_ns):
        self._gate = gate
        self._real = real
        self.size = size
        self.mtime_ns = mtime_ns

    def read_at(self, offset, n):
        return self._gate._world.read(self._real, offset, n)

    def close(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class MicroimgDoor:
    """microimg's host door: the file methods (font_dirs, scan_dir, dir_mtime,
    open_file, real_path, join_path) go through the gate; every other method of the
    contract is the wrapped door's. `gate` None: no system fonts at all."""

    #: Marks a door whose files already go through the gate (a host does not wrap it twice).
    font_gate = True

    def __init__(self, gate, base):
        object.__setattr__(self, "_gate", gate)
        object.__setattr__(self, "_base", base)

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "_base"), name)

    def font_dirs(self):
        gate = self._gate
        return [] if gate is None else [gate.root]

    def scan_dir(self, path):
        gate = self._gate
        if gate is None:
            raise FontGateRefused("no system font folder", path)
        out = []
        for name, kind, real in gate.list_dir(path):
            if kind == DIR:
                out.append((name, "dir", 0, 0))
                continue
            try:
                size, mtime = gate._world.stat(real)
            except OSError:
                continue
            out.append((name, "file", int(size), int(mtime)))
        return out

    def dir_mtime(self, path):
        gate = self._gate
        if gate is None:
            return None
        try:
            return int(gate.dir_mtime(path))
        except OSError:
            return None

    def open_file(self, path):
        gate = self._gate
        if gate is None:
            raise FontGateRefused("no system font folder", path)
        real = gate.check_file(path)
        size, mtime = gate._world.stat(real)
        return _Handle(gate, real, int(size), int(mtime))

    def real_path(self, path):
        gate = self._gate
        if gate is None or not gate.covers(path):
            return path
        try:
            return gate.resolve(path)
        except OSError:
            return path

    def join_path(self, folder, name):
        return folder.rstrip("/\\") + "/" + name


class MicrodocFontHost:
    """The font host of microviz / micropdf (``font_sources(system=False,
    dirs=host.dirs(), host=host)``): the font folder through the gate, no environment,
    no home folder, no Windows registry. `gate` None: no folder at all."""

    def __init__(self, gate):
        self._gate = gate

    def dirs(self):
        return () if self._gate is None else (self._gate.root,)

    def font_dirs(self):
        """microdoc 1.2.3: the only folders the library looks in -- the gate's one folder."""
        return list(self.dirs())

    def font_exts(self):
        """microdoc 1.2.3: the only font files the library tries -- the gate's white list."""
        return EXTENSIONS

    def platform(self):
        return LINUX if self._gate is None else self._gate.system

    def env(self, name):
        return None

    def home(self):
        return ""

    def font_registry(self):
        return []

    def list_dir(self, path):
        if self._gate is None:
            return []
        try:
            return [(name, kind == DIR, kind == FILE) for name, kind, _real in self._gate.list_dir(path)]
        except OSError:
            return []

    def real_path(self, path):
        if self._gate is None or not self._gate.covers(path):
            return path
        try:
            return self._gate.resolve(path)
        except OSError:
            return path

    def stat(self, path):
        if self._gate is None:
            return None
        try:
            size, mtime_ns = self._gate.stat(path)
        except OSError:
            return None
        return (int(size), int(mtime_ns) // 1_000_000_000)

    def read_bytes(self, path, offset=0, length=None):
        if self._gate is None:
            raise FontGateRefused("no system font folder", path)
        return self._gate.read(path, offset, length)
