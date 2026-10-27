# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Codex '*** Begin Patch' envelope parser (tolerant).

Grammar per openai/codex apply_patch.lark; tolerances follow the observed behaviour of
its parser (heredoc wrapper, blank lines as empty context, first chunk without '@@',
whitespace around headers). Written from a behavioural description, no code reused.
"""

from __future__ import annotations

import re

from ._paths import flags, header_path
from ._types import FileOp, Hunk, Note, Patch

BEGIN = "*** Begin Patch"
END = "*** End Patch"
_HEREDOC_OPEN = re.compile(r"""^\s*(?:apply_patch\s*)?<<-?\s*['"]?([A-Za-z_]+)['"]?\s*$""")


def looks_codex(lines: list[str]) -> bool:
    return any(s.strip() == BEGIN for s in lines)


def parse_codex(lines: list[str], patch: Patch) -> None:
    n = len(lines)
    start = next(i for i, s in enumerate(lines) if s.strip() == BEGIN)
    end = None
    for j in range(start + 1, n):
        if lines[j].strip() == END:
            end = j
            break
    if end is None:
        tail = [s.rstrip() for s in lines[start + 1:] if s.strip()]
        # closed by a fence or a heredoc terminator (raw line, no leading space)
        closed = bool(tail) and (tail[-1].startswith("```") or re.fullmatch(r"[A-Z_]+", tail[-1]) is not None)
        if closed:
            patch.warnings.append(Note("no-end", 'missing "*** End Patch"; the patch was closed otherwise, applying'))
            end = n
        else:
            patch.errors.append(Note(
                "truncated",
                f'the patch looks cut off after line {n} ("*** End Patch" is missing)', n))
            return
    body = lines[start + 1:end]
    # Strip a closing fence / heredoc terminator that sits inside the envelope range.
    while body and (body[-1].startswith("```") or not body[-1].strip()
                    or (end == n and re.fullmatch(r"[A-Z_]+", body[-1].rstrip()))):
        body.pop()

    i = 0
    m = len(body)
    while i < m:
        raw = body[i]
        s = raw.strip()
        line_no = start + 2 + i
        if not s:
            i += 1
            continue
        if s.startswith("*** Add File:"):
            path, q = header_path(s[len("*** Add File:"):].strip())
            i += 1
            content: list[str] = []
            while i < m and not body[i].strip().startswith("*** "):
                t = body[i]
                if t.startswith("+"):
                    content.append(t[1:])
                elif t == "":
                    content.append("")
                else:
                    patch.errors.append(Note("malformed", f'line {start + 2 + i}: lines of an added file must start with "+"', start + 2 + i))
                    return
                i += 1
            while content and content[-1] == "" and not body[i - 1].startswith("+"):
                content.pop()
            hunk = Hunk(index=1, ops=[("+", c) for c in content], kind="hunk", source_line=line_no)
            op = FileOp("create", path, hunks=[hunk], path_flags=flags(path, q), source_line=line_no, format="codex")
            patch.files.append(op)
            continue
        if s.startswith("*** Delete File:"):
            path, q = header_path(s[len("*** Delete File:"):].strip())
            patch.files.append(FileOp("delete", path, path_flags=flags(path, q), source_line=line_no, format="codex"))
            i += 1
            continue
        if s.startswith("*** Update File:"):
            path, q = header_path(s[len("*** Update File:"):].strip())
            i += 1
            new_path = None
            if i < m and body[i].strip().startswith("*** Move to:"):
                new_path, _ = header_path(body[i].strip()[len("*** Move to:"):].strip())
                i += 1
            hunks: list[Hunk] = []
            cur: Hunk | None = None
            pending_anchors: list[str] = []
            while i < m:
                t = body[i]
                ts = t.strip()
                if ts.startswith("*** ") and ts != "*** End of File":
                    break
                if ts == "*** End of File":
                    if cur is not None:
                        cur.at_eof = True
                    i += 1
                    continue
                if t.startswith("@@") and (t.strip() == "@@" or t.startswith("@@ ")):
                    if cur is not None and cur.ops:
                        hunks.append(cur)
                        cur = None
                    anchor = t[2:].strip()
                    if anchor:
                        pending_anchors.append(anchor)
                    i += 1
                    continue
                if t == "" or t[0] in " +-":
                    if cur is None:
                        cur = Hunk(index=len(hunks) + 1, ops=[], anchors=tuple(pending_anchors),
                                   source_line=start + 2 + i)
                        pending_anchors = []
                    tag, text = (" ", "") if t == "" else (t[0], t[1:])
                    cur.ops.append((tag, text))
                    i += 1
                    continue
                patch.errors.append(Note(
                    "malformed",
                    f'line {start + 2 + i}: unexpected line in update of {path}; '
                    'chunk lines start with " ", "-", "+" or "@@"', start + 2 + i))
                return
            if cur is not None and cur.ops:
                hunks.append(cur)
            for k, h in enumerate(hunks, 1):
                h.index = k
                while len(h.ops) > 1 and h.ops[-1] == (" ", ""):
                    h.ops.pop()  # trailing blank line before the next header
            if not hunks and new_path is None:
                patch.errors.append(Note("malformed", f"update of {path} has no changes", line_no))
                return
            kind = "rename" if new_path and new_path != path else "update"
            op = FileOp(kind, path, new_path=new_path if kind == "rename" else None, hunks=hunks,
                        path_flags=flags(path, q), new_path_flags=flags(new_path) if new_path else (),
                        source_line=line_no, format="codex")
            patch.files.append(op)
            continue
        patch.errors.append(Note(
            "malformed",
            f"line {line_no}: '{s[:60]}' is not a valid section header; expected "
            "'*** Add File: <path>', '*** Delete File: <path>' or '*** Update File: <path>'", line_no))
        return
