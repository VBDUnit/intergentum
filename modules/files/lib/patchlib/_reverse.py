# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""The inverse of a parsed patch (patch -R)."""

from __future__ import annotations

from dataclasses import replace

from ._types import FileOp, Hunk, Note, Patch

_SWAP = {" ": " ", "-": "+", "+": "-"}


def _rev_ops(ops):
    out = [(_SWAP[t], x) for t, x in ops]
    # keep "-" before "+" inside each changed run, as diff writes it
    res = []
    i = 0
    while i < len(out):
        if out[i][0] == " ":
            res.append(out[i])
            i += 1
            continue
        j = i
        while j < len(out) and out[j][0] != " ":
            j += 1
        run = out[i:j]
        res.extend([x for x in run if x[0] == "-"] + [x for x in run if x[0] == "+"])
        i = j
    return res


def reverse_hunk(h: Hunk) -> Hunk:
    r = replace(h, ops=_rev_ops(h.ops), alternatives=[_rev_ops(a) for a in h.alternatives],
                no_newline_old=h.no_newline_new, no_newline_new=h.no_newline_old,
                old_start=h.new_start, new_start=h.old_start, old_len=h.new_len, new_len=h.old_len,
                old_text=h.new_text, new_text=h.old_text)
    if h.new_start is not None:
        r.hint_line = h.new_start if h.new_len else h.new_start + 1
    return r


def reverse(patch: Patch) -> Patch:
    out = Patch(format=patch.format, warnings=list(patch.warnings), errors=list(patch.errors))
    for op in reversed(patch.files):
        hunks = [reverse_hunk(h) for h in op.hunks]
        if op.kind == "create":
            nop = replace(op, kind="delete", hunks=hunks)
        elif op.kind == "delete":
            if not op.hunks:
                out.errors.append(Note("malformed", f"cannot reverse the deletion of {op.path}: the patch does not carry its content"))
                continue
            nop = replace(op, kind="create", hunks=hunks)
        elif op.kind == "rename":
            nop = replace(op, path=op.new_path, new_path=op.path, path_flags=op.new_path_flags,
                          new_path_flags=op.path_flags, hunks=hunks)
        elif op.kind == "copy":
            nop = FileOp("delete", op.new_path, hunks=[], path_flags=op.new_path_flags, format=op.format)
        else:
            nop = replace(op, hunks=hunks)
        nop = replace(nop, old_mode=op.new_mode, new_mode=op.old_mode)
        out.files.append(nop)
    return out
