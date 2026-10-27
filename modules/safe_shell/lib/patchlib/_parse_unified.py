# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Unified diff and git diff parser (tolerant).

Grammar per GNU diffutils manual ("Detailed Unified") and git diff-generate-patch.
Tolerances: CR at line ends, blank context lines without the leading space,
wrong hunk counts (recounted from the body), "@@ @@" headers without numbers,
prose and code fences around the patch. A hunk that runs into the end of the text
before its header counts are met is reported as truncated.
"""

from __future__ import annotations

import re

from ._paths import auto_strip, flags, git_header_paths, header_path, strip_components
from ._types import FileOp, Hunk, Note, Patch

HUNK_RE = re.compile(r"^@@+\s*-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s*@@+(.*)$")
LOOSE_OK_RE = re.compile(r"^@@+\s*(?:@@+.*)?$")  # "@@" or "@@ @@ ..." without numbers


def _is_file_header(lines: list[str], i: int) -> bool:
    return lines[i].startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ ")


def _is_section_start(lines: list[str], i: int) -> bool:
    s = lines[i]
    return s.startswith("diff --git ") or s.startswith("@@") or _is_file_header(lines, i)


def looks_unified(lines: list[str]) -> bool:
    for i, s in enumerate(lines):
        if s.startswith("diff --git ") or HUNK_RE.match(s) or _is_file_header(lines, i):
            return True
    return False


class _FileBuilder:
    def __init__(self, line_no: int):
        self.line_no = line_no
        self.git = False
        self.dashes = False
        self.old: str | None = None
        self.new: str | None = None
        self.old_quoted = self.new_quoted = False
        self.kind: str | None = None
        self.old_mode: str | None = None
        self.new_mode: str | None = None
        self.rename_from: str | None = None
        self.rename_to: str | None = None
        self.copy_from: str | None = None
        self.copy_to: str | None = None
        self.binary = False
        self.hunks: list[Hunk] = []


def parse_unified(lines: list[str], strip: int | None, default_path: str | None, patch: Patch,
                  ends_with_newline: bool = True) -> None:
    n = len(lines)
    i = 0
    builders: list[_FileBuilder] = []
    cur: _FileBuilder | None = None
    junk = 0

    def new_builder(at: int) -> _FileBuilder:
        b = _FileBuilder(at + 1)
        builders.append(b)
        return b

    while i < n:
        s = lines[i]
        if s.startswith("diff --git "):
            cur = new_builder(i)
            cur.git = True
            a, b = git_header_paths(s[len("diff --git "):])
            cur.old, cur.new = a, b
            i += 1
            # extended header lines
            while i < n:
                t = lines[i]
                if t.startswith(("old mode ", "new mode ")):
                    if t.startswith("old"):
                        cur.old_mode = t[9:].strip()
                    else:
                        cur.new_mode = t[9:].strip()
                elif t.startswith("new file mode "):
                    cur.kind, cur.new_mode = "create", t[14:].strip()
                elif t.startswith("deleted file mode "):
                    cur.kind, cur.old_mode = "delete", t[18:].strip()
                elif t.startswith("rename from "):
                    cur.rename_from = header_path(t[12:])[0]
                elif t.startswith("rename to "):
                    cur.rename_to = header_path(t[10:])[0]
                elif t.startswith("copy from "):
                    cur.copy_from = header_path(t[10:])[0]
                elif t.startswith("copy to "):
                    cur.copy_to = header_path(t[8:])[0]
                elif t.startswith(("similarity index ", "dissimilarity index ", "index ")):
                    pass  # informational only
                elif t.startswith("GIT binary patch") or (t.startswith("Binary files ") and t.rstrip().endswith("differ")):
                    cur.binary = True
                else:
                    break
                i += 1
            continue
        if _is_file_header(lines, i):
            # A git section keeps its --- / +++ pair; anything else starts a new file.
            if not (cur is not None and cur.git and not cur.dashes and not cur.hunks):
                cur = new_builder(i)
            cur.dashes = True
            p_old, q_old = header_path(s[4:])
            p_new, q_new = header_path(lines[i + 1][4:])
            cur.old, cur.new = p_old, p_new
            cur.old_quoted, cur.new_quoted = q_old, q_new
            i += 2
            continue
        if s.startswith("@@"):
            if not HUNK_RE.match(s) and not LOOSE_OK_RE.match(s):
                if i == n - 1:
                    patch.errors.append(Note("truncated", f"the patch looks cut off in the hunk header at line {i + 1}", i + 1))
                else:
                    patch.errors.append(Note("malformed", f'line {i + 1}: bad hunk header "{s[:40]}"', i + 1))
                return
            if cur is None:
                if default_path is None:
                    patch.errors.append(Note("malformed", "hunk without a file header (--- / +++)", i + 1))
                    return
                cur = new_builder(i)
                cur.old = cur.new = default_path
            start_line = i + 1
            hunk, i, truncated = _read_hunk(lines, i, len(cur.hunks) + 1, patch, ends_with_newline)
            if hunk is None:
                if i >= n:
                    patch.errors.append(Note("truncated", f"the patch looks cut off after line {n} (hunk at line {start_line} is empty)", n))
                else:
                    patch.errors.append(Note("malformed", f"the hunk at line {start_line} is empty", start_line))
                return
            cur.hunks.append(hunk)
            if truncated:
                patch.errors.append(Note(
                    "truncated",
                    f"the patch looks cut off after line {n} (hunk {hunk.index} is incomplete)", n))
                break
            continue
        if s.startswith("GIT binary patch") or (s.startswith("Binary files ") and s.rstrip().endswith("differ")):
            if cur is None:
                cur = new_builder(i)
            cur.binary = True
            i += 1
            continue
        junk += 1
        i += 1

    for k, b in enumerate(builders):
        special = b.binary or (b.git and (b.kind or b.rename_from or b.copy_from or b.old_mode or b.new_mode))
        if b.dashes and not b.hunks and not special:
            name = b.new if b.new and b.new != "/dev/null" else b.old
            if k == len(builders) - 1:
                patch.errors.append(Note("truncated", f"the patch looks cut off after line {n} ({name} has no hunks)", n))
            else:
                patch.errors.append(Note("malformed", f"no changes for {name} (file header without hunks)", b.line_no))
            return
        op = _finish(b, strip, patch)
        if op is not None:
            patch.files.append(op)


def _read_hunk(lines: list[str], i: int, index: int, patch: Patch,
               ends_with_newline: bool = True) -> tuple[Hunk | None, int, bool]:
    """Read one hunk starting at lines[i] (an @@ line). Return (hunk, next index, truncated)."""
    n = len(lines)
    header = lines[i]
    m = HUNK_RE.match(header)
    if m:
        old_start = int(m.group(1))
        old_len = int(m.group(2)) if m.group(2) is not None else 1
        new_start = int(m.group(3))
        new_len = int(m.group(4)) if m.group(4) is not None else 1
        counted = True
    else:
        old_start = old_len = new_start = new_len = None  # "@@ @@" without numbers
        counted = False
    hunk = Hunk(index=index, ops=[], old_start=old_start, old_len=old_len, new_start=new_start,
                new_len=new_len, source_line=i + 1)
    if old_start is not None:
        # line of the first old line; for an empty old side the start names the line before
        hunk.hint_line = old_start if old_len else old_start + 1
    i += 1
    old_seen = new_seen = 0
    last_tag = None
    recounted = False

    def counts_met() -> bool:
        return counted and old_seen >= old_len and new_seen >= new_len

    while i < n:
        s = lines[i]
        if counts_met():
            # Counts satisfied: the hunk ends unless the next line is plainly more body
            # (then the header counts were too small and we recount).
            if s.startswith("\\"):
                _mark_no_newline(hunk, last_tag)
                i += 1
                continue
            if s == "-- " or _is_section_start(lines, i) or not s or s[0] not in " +-":
                break
            recounted = True
        else:
            if s.startswith("@@") or s.startswith("diff --git ") or _is_file_header(lines, i):
                break
        if s.startswith("\\"):
            _mark_no_newline(hunk, last_tag)
            i += 1
            continue
        if s == "":
            tag, text = " ", ""
        elif s[0] in " +-":
            tag, text = s[0], s[1:]
        else:
            break
        hunk.ops.append((tag, text))
        if tag != "+":
            old_seen += 1
        if tag != "-":
            new_seen += 1
        last_tag = tag
        i += 1

    if not counted:
        # trailing blank lines are separators, not context
        while hunk.ops and hunk.ops[-1] == (" ", ""):
            hunk.ops.pop()
        if not hunk.ops:
            return None, i, False
        hunk.old_len = sum(1 for t, _ in hunk.ops if t != "+")
        hunk.new_len = sum(1 for t, _ in hunk.ops if t != "-")
        return hunk, i, False

    if not counts_met():
        if i >= n and _looks_cut(hunk, ends_with_newline):
            return hunk, i, True  # ran into the end of the text: cut off
        recounted = True
    if recounted:
        while len(hunk.ops) > 1 and hunk.ops[-1] == (" ", "") and old_seen > old_len:
            hunk.ops.pop()  # blank separator swallowed by a too-large count
            old_seen -= 1
            new_seen -= 1
        patch.warnings.append(Note(
            "recounted",
            f"hunk {index}: header counts (-{old_len} +{new_len}) did not match its body "
            f"(-{old_seen} +{new_seen}); recounted", hunk.source_line))
        hunk.old_len, hunk.new_len = old_seen, new_seen
    if not hunk.ops:
        return None, i, False
    return hunk, i, False


def _looks_cut(hunk: Hunk, ends_with_newline: bool) -> bool:
    """A hunk whose counts are unmet at the end of the text: cut off, or just miscounted?

    Cut off when the text stops mid-line, or when the hunk has less trailing context than
    leading context (a complete hunk normally has both; a cut one loses its tail).
    """
    if not ends_with_newline:
        return True
    lead = 0
    for tag, _ in hunk.ops:
        if tag != " ":
            break
        lead += 1
    trail = 0
    for tag, _ in reversed(hunk.ops):
        if tag != " ":
            break
        trail += 1
    if lead == len(hunk.ops):
        return True  # only context: nothing to apply, so it was cut before the change
    return trail < lead


def _mark_no_newline(hunk: Hunk, last_tag: str | None) -> None:
    if last_tag in (" ", "-"):
        hunk.no_newline_old = True
    if last_tag in (" ", "+"):
        hunk.no_newline_new = True


def _finish(b: _FileBuilder, strip: int | None, patch: Patch) -> FileOp | None:
    old, new = b.old, b.new
    if b.rename_from and b.rename_to:
        old, new = b.rename_from, b.rename_to
        k_strip = 0  # extended headers carry paths without a/ b/
        kind = "rename"
    elif b.copy_from and b.copy_to:
        old, new = b.copy_from, b.copy_to
        k_strip = 0
        kind = "copy"
    else:
        kind = b.kind
        k_strip = strip if strip is not None else auto_strip(old, new)
        old = strip_components(old, k_strip) if old else old
        new = strip_components(new, k_strip) if new else new
    if kind is None:
        if old == "/dev/null" and new and new != "/dev/null":
            kind = "create"
        elif new == "/dev/null" and old and old != "/dev/null":
            kind = "delete"
        elif b.hunks or b.binary:
            kind = "update"
        elif b.old_mode or b.new_mode:
            kind = "mode"
        else:
            return None
    if kind == "create":
        path = new if new and new != "/dev/null" else old
        op = FileOp("create", path, hunks=b.hunks, path_flags=flags(path, b.new_quoted))
    elif kind == "delete":
        path = old if old and old != "/dev/null" else new
        op = FileOp("delete", path, hunks=b.hunks, path_flags=flags(path, b.old_quoted))
    elif kind in ("rename", "copy"):
        op = FileOp(kind, old, new_path=new, hunks=b.hunks, path_flags=flags(old), new_path_flags=flags(new))
    else:
        path = new if new and new != "/dev/null" else old
        if old and new and old != new and old != "/dev/null" and new != "/dev/null" and b.git:
            # git diff between different names without rename headers: treat as rename
            op = FileOp("rename", old, new_path=new, hunks=b.hunks, path_flags=flags(old), new_path_flags=flags(new))
        else:
            op = FileOp("update" if kind != "mode" else "mode", path, hunks=b.hunks,
                        path_flags=flags(path, b.new_quoted or b.old_quoted))
    op.old_mode, op.new_mode = b.old_mode, b.new_mode
    op.binary = b.binary
    op.source_line = b.line_no
    op.format = "git" if b.git else "unified"
    if len(b.hunks) > 0:
        _check_hunk_order(op, patch)
    return op


def _check_hunk_order(op: FileOp, patch: Patch) -> None:
    starts = [h.old_start for h in op.hunks if h.old_start is not None]
    if starts != sorted(starts):
        patch.warnings.append(Note("hunk-order", f"{op.path}: hunks are not in file order", op.source_line))
