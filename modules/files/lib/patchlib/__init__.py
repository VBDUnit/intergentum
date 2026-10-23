# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""patchlib: parse and apply file edits written by language models.

Pure library: bytes and text in, bytes and a report out. No file system access.

Typical use::

    patch = patchlib.parse(text)                      # unified/git diff, Codex envelope, SEARCH/REPLACE
    files = {p: read(p) for p in patch.paths()}       # caller reads; None = file does not exist
    result = patchlib.apply(patch, files)             # all-or-nothing by default
    if result.ok:
        for path, data in result.outputs.items():     # None = delete
            write(path, data)
    else:
        tell_model(result.message)
"""

from __future__ import annotations

from typing import Mapping, Sequence

from . import _engine
from ._gnu import render_gnu
from ._parse import FORMATS, parse
from ._reverse import reverse
from ._types import (LEVELS, MODES, STRICT_LEVELS, Candidate, FileOp, FilePlan, Hunk, HunkResult, Limits, Note, Options,
                     Patch, Result, make_options)

__version__ = "0.2.1"

__all__ = [
    "__version__", "parse", "check", "apply", "str_replace", "insert", "reverse", "render_gnu",
    "make_options", "Options", "Limits", "LEVELS", "STRICT_LEVELS", "MODES", "FORMATS",
    "Patch", "FileOp", "Hunk", "Note", "Result", "FilePlan", "HunkResult", "Candidate",
]


def _opts(options: Options | None) -> Options:
    return options if options is not None else make_options("careful")


def _lf(s: str) -> str:
    return s.replace("\r\n", "\n").replace("\r", "\n")


def _malformed(path, data, options, dry_run, text: str) -> Result:
    patch = Patch(format="str_replace")
    patch.errors.append(Note("malformed", text))
    return _engine.run(patch, {path: data}, _opts(options), write=not dry_run)


def check(patch: Patch, files: Mapping[str, bytes | None], options: Options | None = None) -> Result:
    """Plan without changing anything: where each change lands, at which level, what fails."""
    return _engine.run(patch, files, _opts(options), write=False)


def apply(patch: Patch, files: Mapping[str, bytes | None], options: Options | None = None) -> Result:
    """Plan and produce new bytes in ``result.outputs`` (path -> bytes, or None to delete)."""
    return _engine.run(patch, files, _opts(options), write=True)


def str_replace(path: str, data: bytes | None, old: str | None = None, new: str | None = None, *,
                replace_all: bool = False, expected: int | None = None,
                edits: Sequence[Mapping | tuple] | None = None,
                options: Options | None = None, dry_run: bool = False) -> Result:
    """Replace text in one file: a single ``old``/``new`` pair or a list of ``edits``.

    Each edit is a mapping with ``old_string``/``new_string`` (``old``/``new`` accepted),
    optional ``replace_all`` and ``expected``, or a tuple ``(old, new[, replace_all])``.
    All edits are found in the original text and applied together, or none is.
    ``data`` None means the file does not exist (an empty ``old`` then creates it).
    """
    if edits is not None and (old is not None or new is not None):
        return _malformed(path, data, options, dry_run, "pass either old_string/new_string or edits, not both")
    if edits is None:
        if old is None or new is None:
            return _malformed(path, data, options, dry_run, "old_string and new_string are required")
        edits = [{"old_string": old, "new_string": new, "replace_all": replace_all, "expected": expected}]
    hunks = []
    if isinstance(edits, (str, bytes)) or not isinstance(edits, Sequence):
        return _malformed(path, data, options, dry_run, "edits must be a list of old_string/new_string pairs")
    for k, e in enumerate(edits, 1):
        if isinstance(e, Mapping):
            o = e.get("old_string", e.get("old"))
            nw = e.get("new_string", e.get("new"))
            ra = e.get("replace_all", False)
            ex = e.get("expected")
        elif isinstance(e, (tuple, list)) and len(e) in (2, 3):
            o, nw = e[0], e[1]
            ra = e[2] if len(e) > 2 else False
            ex = None
        else:
            return _malformed(path, data, options, dry_run,
                              f"edit {k}: expected old_string/new_string (a mapping or a pair), got {type(e).__name__}")
        if not isinstance(o, str) or not isinstance(nw, str):
            return _malformed(path, data, options, dry_run, f"edit {k}: old_string and new_string must be text")
        if not isinstance(ra, bool) or (ex is not None and (not isinstance(ex, int) or isinstance(ex, bool) or ex < 1)):
            return _malformed(path, data, options, dry_run, f"edit {k}: replace_all must be true/false, expected a positive number")
        o = _lf(o)
        nw = _lf(nw)
        hunks.append(Hunk(index=k, ops=[("-", x) for x in o.split("\n")] + [("+", x) for x in nw.split("\n")],
                          kind="pair", old_text=o, new_text=nw, replace_all=ra, expected=ex))
    patch = Patch(format="str_replace", files=[FileOp("update", path, hunks=hunks, format="str_replace")])
    return _engine.run(patch, {path: data}, _opts(options), write=not dry_run)


def insert(path: str, data: bytes | None, after_line: int, text: str, *, options: Options | None = None,
           dry_run: bool = False) -> Result:
    """Insert ``text`` after line ``after_line`` (0 = at the top). A trailing newline in ``text`` is optional."""
    if not isinstance(after_line, int) or isinstance(after_line, bool) or not isinstance(text, str):
        return _malformed(path, data, options, dry_run, "insert needs a line number and text")
    body = _lf(text)
    if body.endswith("\n"):
        body = body[:-1]
    lines = body.split("\n")
    hunk = Hunk(index=1, ops=[("+", x) for x in lines], kind="insert", after_line=after_line)
    patch = Patch(format="insert", files=[FileOp("update", path, hunks=[hunk], format="insert")])
    if data is None:
        patch.files[0].kind = "create" if after_line == 0 else "update"
    return _engine.run(patch, {path: data}, _opts(options), write=not dry_run)
