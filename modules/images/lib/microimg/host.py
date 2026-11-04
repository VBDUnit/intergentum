# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""The host door: the ONLY way this library reaches the world outside its own
arguments -- files, settings, the platform, worker processes, locks and the
native core. Nothing else in the package opens a file, reads the environment,
starts a process, creates a lock or loads a binary.

A host hands in its own door with ``set_host(door)``; without one the library
uses ``host_default`` (plain stdlib), loaded lazily on first use. The contract
is duck-typed: a door need not inherit from HostMethods, the library calls the
methods by name. Methods marked (optional) may be missing; the library checks
for them and works without them (no system fonts, no worker processes, no
native core -- the results are the same, only slower or without system fonts).

One door per process. Its methods must be thread-safe, including on a Python
build without the GIL. The library never calls the door while it holds one of
its own locks (not even new_lock), so a door may be slow and may take any locks
of its own, also ones that rank above the library's. Call ``set_host`` once, before the library is used from
several threads: the library builds its locks from the door at that moment.
"""

from ._core import ImageError


class WorkerLost(ImageError):
    """A worker process died (out of memory, killed, crashed) instead of returning.
    A door's worker handle raises it; the library retries with fewer workers and
    raises it itself when even the fewest workers die."""


class HostMethods:
    """The contract. Every method the library calls, with its arguments, result,
    errors and thread-safety. A door implements these by name.

    LOCKS ------------------------------------------------------------------
    new_lock(reentrant=False) -> lock
        A new mutual-exclusion lock: a context manager (``with lock:``) that also
        has acquire(blocking=True) -> bool and release(). reentrant=True: the
        thread holding it may enter it again. Required. Called when the library
        sets up its locks (set_host, or the first use of the default door) and
        whenever a font face is opened (each face guards its own parse state).

    SETTINGS ---------------------------------------------------------------
    setting(name) -> str | None                                     (optional)
        A configuration value by name, or None when unset. Names used:
          MICROIMG_SYSTEM_FONTS  "0"/"off"/"false"/"no" turns system fonts off
          MICROIMG_BACKEND       "auto" | "python" | "native" (native core use)
        Without this method every setting is unset.

    platform() -> "win" | "darwin" | "linux"                        (optional)
        The operating system family; picks the per-OS fallback font families.
        Without this method: "linux".

    FILES (all optional: without them there are no system fonts and no
    Font.from_file) ---------------------------------------------------------
    font_dirs() -> list[str]
        Folders to search for font files, in priority order.
    scan_dir(path) -> list[(name, kind, size, mtime_ns)]
        The entries of one folder. kind: "dir" for a real sub-folder (a symbolic
        link to a folder is NOT "dir"), "file" for a regular file (following a
        symbolic link), "other" for anything else; size and mtime_ns of that file
        (0, 0 for a folder or "other"). Raises OSError when it cannot be listed.
    dir_mtime(path) -> int | None
        Modification time (ns) of a folder; None when there is no such folder.
    open_file(path) -> handle
        Open a REGULAR file for reading. Must not block on a FIFO or a device and
        must judge the OPEN handle (a file swapped after a check is still caught).
        Raises OSError when the path is missing, unreadable or not a regular file.
        handle.size -> int (bytes); handle.mtime_ns -> int (modification time,
        0 when unknown); handle.read_at(offset, n) -> bytes (exactly what is there,
        possibly shorter at the end of the file); handle.close(); the handle is
        also a context manager.
    real_path(path) -> str
        The canonical absolute path (symbolic links resolved). Without this
        method the path is used as given.
    join_path(folder, name) -> str
        The path of entry `name` (as scan_dir listed it) inside `folder`, in the
        door's own path syntax. Without this method: folder + "/" + name.

    WORKER PROCESSES (optional: without them everything runs in this process)
    cpu_count() -> int | None
        Logical CPUs this process may use; None when unknown.
    start_workers(fn, tasks, n_workers) -> handle
        Run ``fn(task)`` for every task in separate worker processes, at most
        n_workers at a time, and return at once. ``fn`` is a module-level
        function of this library and every task a tuple of plain values, so both
        can be pickled. ``handle.results()`` blocks and returns the results in
        task order; it raises MemoryError when a worker ran out of memory and
        WorkerLost when a worker died. Any other exception raised by ``fn``
        comes out of ``results()`` unchanged.
    shutdown_workers() -> None
        Stop the worker processes now (the library calls it on request).

    NATIVE CORE (optional) --------------------------------------------------
    native_core() -> core | None
        The compiled acceleration core, or None when there is none (not built for
        this machine, or refused by the host). The library never loads a binary
        itself. To switch the core off, return None (the library then runs on pure
        Python with the same results) -- or call the library's
        ``set_backend("python")``.

    native_reason() -> str                                          (optional)
        Why native_core() returned what it did ("ok", "no binary for this
        machine", ...) -- shown by backend_info(); diagnostics only.

        ``core.abi_version`` must equal the library's NATIVE_ABI; ``core.info()``
        returns a dict for diagnostics. Every call below takes ``slots``, a list of
        six ints (the organism buffer: serotonin, operation counter, cortisol now,
        cortisol peak, cortisol ceiling, flags); the core writes the new values
        back into that same list. Each returns the core's int status code (0 = ok)
        or, for the encoder, (code, n_bytes). Buffers are bytes (read) or
        bytearray (read/written in place).

          downscale_box(src, w, h, bpp, factor, dst, dw, dh, slots)
          fill_polygons_aa(buf, w, h, bpp, coords, ring_lens, color, even_odd,
                           clip, samples, lin, delin, slots)
              coords: list of floats x0,y0,x1,y1...; ring_lens: list of ints;
              color: bytes; clip: (x0, y0, x1, y1) or None; lin/delin: gamma
              tables (256 / 65536 ints) or None
          resample_bilinear(src, sw, sh, bpp, sx0, sy0, srw, srh, inv, achan,
                            premult, edge_clamp, ox, oy, ow, oh, dst, slots)
              inv: six floats
          encode_jpeg(color, src, w, h, bpp, quality, dst, slots) -> (code, n)
              dst None asks only for the output bound n (spends nothing)
          alpha_blit(canvas, cw, ch, sprite, sw, sh, x, y, channels, opacity,
                     mask, slots)
              mask: bytes or None
    """


_HOST_STATE = None     # (door, locks) -- replaced as a whole, never mutated


def set_host(door):
    """Install the host's door for the whole process. Returns the previous one.
    Call once at start-up, before the library is used from several threads."""
    global _HOST_STATE
    if door is None:
        raise TypeError("set_host: door must not be None")
    if not callable(getattr(door, "new_lock", None)):
        raise TypeError("set_host: the door has no new_lock()")
    prev = _HOST_STATE[0] if _HOST_STATE is not None else None
    _HOST_STATE = (door, _build_locks(door))
    _host_changed()
    return prev


def get_host():
    """The door in use: the one given to set_host, else the stdlib default."""
    return _host_state()[0]


def _host_state():
    st = _HOST_STATE
    if st is None:
        # The default door is built while its module is imported; Python imports a
        # module once and makes concurrent importers wait, so every thread gets the
        # same door and the same locks even on the very first concurrent call.
        from . import host_default
        st = host_default.DEFAULT_HOST_STATE
    return st


# The library's locks, one per kind of shared state. Built from the door in one
# go (never lazily one by one, which would race) and replaced only with the door.
_LOCK_NAMES = {
    "fonts": True,       # font index, resolved families, face and glyph caches
    "tables": True,      # lazily built lookup tables (JPEG, resize, text, ascii)
    "workers": False,    # worker sizing state (reactive shrink ceiling)
    "native": False,     # backend mode switch
    "ycc_lut": False,    # the shared 64 MB JPEG colour cache: one encoder at a time
}


def _build_locks(door):
    return {name: door.new_lock(reentrant=re) for name, re in _LOCK_NAMES.items()}


def host_lock(name):
    """The library's lock for one kind of shared state (see _LOCK_NAMES)."""
    return _host_state()[1][name]


def host_new_lock(reentrant=False):
    """A fresh lock from the door (for an object that guards its own state)."""
    return get_host().new_lock(reentrant=reentrant)


def host_call(method, *args, default=None):
    """Call an OPTIONAL door method; ``default`` when the door does not have it."""
    fn = getattr(get_host(), method, None)
    if fn is None:
        return default
    return fn(*args)


def host_has(method):
    return callable(getattr(get_host(), method, None))


_HOST_LISTENERS = []        # functions called after the door changes (fixed at import)


def on_host_change(fn):
    """Register (at import time only) a function run after set_host: caches that
    hold what the old door returned drop it."""
    _HOST_LISTENERS.append(fn)
    return fn


def _host_changed():
    for fn in tuple(_HOST_LISTENERS):
        fn()
