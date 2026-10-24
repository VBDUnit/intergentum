# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Report lines in the style of GNU patch, built only from the result data.

Wording follows live runs of GNU patch 2.7.6 (appendix A of the stage 1 document).
"""

from __future__ import annotations

from ._types import Result

_FAILED = ("not-found", "ambiguous", "overlap", "context-not-found", "divider-ambiguous", "divider-not-found",
           "placeholder", "too-expensive", "unencodable", "out-of-range", "count-mismatch", "no-change", "empty-search",
           "indent-mismatch")


def render_gnu(result: Result) -> tuple[str, int]:
    """(stdout text, exit code) as GNU patch would print them; 0 ok, 1 failures, 2 trouble."""
    if result.status in ("truncated", "malformed", "too-large"):
        text = result.message.removeprefix("patch: ")
        if result.status == "truncated":
            return "patch: **** unexpected end of file in patch\n", 2
        return f"patch: **** {text}\n", 2
    out: list[str] = []
    code = 0
    verb = "checking" if result.dry_run else "patching"
    patch = result.patch
    ops = patch.files if patch is not None else []
    for k, fp in enumerate(result.files):
        name = fp.new_path or fp.path
        op = ops[k] if k < len(ops) else None
        if fp.error == "file-missing":
            line = op.source_line if op and op.source_line else 0
            out.append(f"can't find file to patch at input line {line}")
            n = len(op.hunks) if op else 0
            if n:
                out.append(f"{n} out of {n} hunk{'s' if n != 1 else ''} ignored")
            code = max(code, 1)
            continue
        if fp.error == "file-exists":
            out.append(f"The next patch would create the file {name},")
            out.append("which already exists!  Skipping patch.")
            n = len(op.hunks) if op else 0
            if n:
                out.append(f"{n} out of {n} hunk{'s' if n != 1 else ''} ignored")
            code = max(code, 1)
            continue
        if fp.error == "binary":
            out.append(f"File {name}: git binary diffs are not supported.")
            code = max(code, 1)
            continue
        if fp.kind == "rename":
            out.append(f"{verb} file {name} (renamed from {fp.path})")
        elif fp.kind == "copy":
            out.append(f"{verb} file {name} (copied from {fp.path})")
        else:
            out.append(f"{verb} file {name}")
        if fp.error in ("bad-encoding", "unencodable", "too-large"):
            out.append(fp.message)
            code = max(code, 1)
            continue
        hunks = fp.hunks
        total = len(hunks)
        failed = 0
        ignored = 0
        if hunks and all(h.status == "already-applied" for h in hunks):
            out.append("Reversed (or previously applied) patch detected!  Skipping patch.")
            out.append(f"{total} out of {total} hunk{'s' if total != 1 else ''} ignored")
            code = max(code, 1)
            continue
        for h in hunks:
            if h.status == "applied":
                parts = []
                if h.fuzz:
                    parts.append(f" with fuzz {h.fuzz}")
                if h.offset:
                    parts.append(f" (offset {h.offset} line{'s' if abs(h.offset) != 1 else ''})")
                if parts:
                    out.append(f"Hunk #{h.index} succeeded at {h.new_line or h.found_line}{''.join(parts)}.")
            elif h.status == "already-applied":
                ignored += 1
            elif h.status in _FAILED:
                failed += 1
                at = h.hint_line or h.found_line or 1
                out.append(f"Hunk #{h.index} FAILED at {at}.")
        if failed:
            tail = "" if result.dry_run else f" -- saving rejects to file {name}.rej"
            out.append(f"{failed} out of {total} hunk{'s' if total != 1 else ''} FAILED{tail}")
            code = max(code, 1)
        if ignored and not failed:
            out.append(f"{ignored} out of {total} hunk{'s' if total != 1 else ''} ignored")
    return ("\n".join(out) + "\n") if out else "", code
