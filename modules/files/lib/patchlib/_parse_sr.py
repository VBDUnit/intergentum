# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""SEARCH/REPLACE blocks: Aider, Cline and Roo variants, one tolerant parser.

Markers are recognised by shape (3+ repeated chars and the word), the word allows one
typo, trailing '>' and spaces are ignored. Bare '=' lines divide SEARCH from REPLACE;
when a block has several (markdown setext headings), all splits are kept and the one
that matches the file uniquely wins (resolved by the engine).
"""

from __future__ import annotations

import re

from ._paths import flags
from ._types import FileOp, Hunk, Note, Patch

_MARK = re.compile(r"^\s*([<>+\-])\1{2,}\s*([A-Za-z]{4,9})\s*>*\s*$")
_DIV = re.compile(r"^\s*(=){3,}\s*$")
_BARE_DASH = re.compile(r"^\s*([-+])\1{2,}\s*$")
_META = re.compile(r"^\s*:(start_line|end_line):\s*(\d+)\s*$")
_PATHLIKE = re.compile(r"^[\w.~\-][\w./\\~\-]*(?: [\w./\\~\-]+)*$")


def _near(word: str, target: str) -> bool:
    w, t = word.upper(), target
    if w == t:
        return True
    if abs(len(w) - len(t)) > 1:
        return False
    # Damerau-like distance <= 1 (one substitution, insertion, deletion or swap)
    if len(w) == len(t):
        diff = [k for k in range(len(w)) if w[k] != t[k]]
        if len(diff) == 1:
            return True
        return len(diff) == 2 and diff[1] == diff[0] + 1 and w[diff[0]] == t[diff[1]] and w[diff[1]] == t[diff[0]]
    a, b = (w, t) if len(w) < len(t) else (t, w)
    for k in range(len(b)):
        if b[:k] + b[k + 1:] == a:
            return True
    return False


def marker(line: str) -> str | None:
    """'open', 'close' or None."""
    m = _MARK.match(line)
    if not m:
        return None
    ch, word = m.group(1), m.group(2)
    if ch in "<-" and _near(word, "SEARCH"):
        return "open"
    if ch in ">+" and _near(word, "REPLACE"):
        return "close"
    return None


def looks_sr(lines: list[str]) -> bool:
    return any(marker(s) == "open" for s in lines)


def _unescape(line: str) -> str:
    if line.startswith("\\"):
        rest = line[1:]
        if marker(rest) or _DIV.match(rest) or _META.match(rest) or _BARE_DASH.match(rest):
            return rest
    return line


def _path_before(lines: list[str], i: int, floor: int) -> str | None:
    """Aider style: the file name sits on one of the 3 lines before the block, fences skipped."""
    seen = 0
    j = i - 1
    while j >= floor and seen < 3:
        s = lines[j].strip()
        j -= 1
        if not s or s.startswith("```") or s.startswith("~~~"):
            continue
        seen += 1
        cand = s.strip("`*#: ").strip()
        if cand and _PATHLIKE.match(cand) and ("." in cand or "/" in cand) and len(cand) < 256 \
                and not cand.endswith(":"):
            return cand
        return None
    return None


_PARTIAL_MARK = re.compile(r"^\s*(?:[<>]{3,}|[-+]{3,}\s*[A-Za-z]+)\s*[A-Za-z]*\s*$")
MAX_DIVIDERS = 16


def parse_sr(lines: list[str], default_path: str | None, patch: Patch) -> None:
    n = len(lines)
    if lines and marker(lines[-1]) is None and _PARTIAL_MARK.match(lines[-1]):
        patch.errors.append(Note(
            "truncated", f'the edit looks cut off at line {n} ("{lines[-1].strip()[:20]}" is an incomplete marker)', n))
        return
    ops_by_path: dict[str, FileOp] = {}
    order: list[str] = []
    cur_path = default_path
    i = 0
    block_no = 0
    floor = 0
    while i < n:
        kind = marker(lines[i])
        if kind == "close":
            patch.errors.append(Note("malformed", f'line {i + 1}: "{lines[i].strip()}" without an opening SEARCH marker', i + 1))
            return
        if kind != "open":
            i += 1
            continue
        block_no += 1
        open_line = i + 1
        if default_path is None:
            found = _path_before(lines, i, floor)
            if found:
                cur_path = found
        elif (found := _path_before(lines, i, floor)) and found != default_path:
            patch.warnings.append(Note("path-ignored", f'block {block_no}: file name "{found}" ignored, editing {default_path}', open_line))
        if cur_path is None:
            patch.errors.append(Note("malformed", f"block {block_no}: no file path for this block", open_line))
            return
        i += 1
        start_hint = end_hint = None
        # Roo metadata
        while i < n and _META.match(lines[i]):
            mm = _META.match(lines[i])
            if mm.group(1) == "start_line":
                start_hint = int(mm.group(2))
            else:
                end_hint = int(mm.group(2))
            i += 1
        if (start_hint is not None or end_hint is not None) and i < n and _BARE_DASH.match(lines[i]) and lines[i].strip()[0] == "-":
            i += 1
        body: list[str] = []
        body_line0 = i + 1
        closed = False
        while i < n:
            k = marker(lines[i])
            if k == "close":
                closed = True
                i += 1
                break
            if k == "open":
                patch.errors.append(Note(
                    "malformed",
                    f'block {block_no}: ">>>>>>> REPLACE" missing before line {i + 1}', i + 1))
                return
            body.append(lines[i])
            i += 1
        if not closed:
            patch.errors.append(Note(
                "truncated",
                f'the edit looks cut off: block {block_no} is not closed (">>>>>>> REPLACE" missing after line {n})', n))
            return
        floor = i
        divs = [k for k, s in enumerate(body) if _DIV.match(s)]
        for k, s in enumerate(body):
            mm = _META.match(s)
            if mm and (not divs or k > divs[0]):
                patch.errors.append(Note(
                    "malformed",
                    f'block {block_no}: ":{mm.group(1)}:" belongs in the SEARCH part, '
                    f"found in REPLACE at line {body_line0 + k}", body_line0 + k))
                return
        if not divs:
            dashes = [k for k, s in enumerate(body) if _BARE_DASH.match(s)]
            if len(dashes) == 1:
                k = dashes[0]
                patch.errors.append(Note(
                    "malformed",
                    f'block {block_no}: no "=======" divider; line {body_line0 + k} "{body[k].strip()}" looks like one. '
                    'Use "=======" to separate SEARCH from REPLACE.', body_line0 + k))
            else:
                patch.errors.append(Note("malformed", f'block {block_no}: no "=======" divider between SEARCH and REPLACE', open_line))
            return
        if len(divs) > MAX_DIVIDERS:
            patch.errors.append(Note(
                "malformed",
                f'block {block_no} has {len(divs)} "=======" lines; escape the ones that are part of the text '
                'as "\\=======" so the divider is unambiguous', open_line))
            return
        alternatives = []
        alt_lines = []
        alt_divs: list[str] = []
        for d in divs:
            search = [_unescape(s) for s in body[:d]]
            replace = [_unescape(s) for s in body[d + 1:]]
            alternatives.append(build_ops(search, replace))
            alt_lines.append(body_line0 + d)
            alt_divs.append(body[d].strip())
        # preferred split: a divider of exactly seven '=' if unique, else the first
        sevens = [k for k, d in enumerate(divs) if body[d].strip() == "======="]
        pref = sevens[0] if len(sevens) == 1 else 0
        hunk = Hunk(index=0, ops=alternatives[pref], kind="block", hint_line=start_hint, end_hint=end_hint,
                    source_line=open_line)
        if len(alternatives) > 1:
            order_ = [pref] + [k for k in range(len(alternatives)) if k != pref]
            hunk.alternatives = [alternatives[k] for k in order_]
            hunk.alt_lines = [alt_lines[k] for k in order_]
            hunk.alt_divs = [alt_divs[k] for k in order_]
        if cur_path not in ops_by_path:
            ops_by_path[cur_path] = FileOp("update", cur_path, path_flags=flags(cur_path), source_line=open_line,
                                           format="search-replace")
            order.append(cur_path)
        op = ops_by_path[cur_path]
        hunk.index = len(op.hunks) + 1
        op.hunks.append(hunk)
    for p in order:
        patch.files.append(ops_by_path[p])
    if block_no == 0:
        patch.errors.append(Note("malformed", "no SEARCH/REPLACE blocks found"))


def build_ops(old: list[str], new: list[str]) -> list[tuple[str, str]]:
    """Line diff of two sides as ops; equal lines become context (they keep the file's bytes)."""
    import difflib

    ops: list[tuple[str, str]] = []
    sm = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for tag, a0, a1, b0, b1 in sm.get_opcodes():
        if tag == "equal":
            ops.extend((" ", t) for t in old[a0:a1])
        else:
            ops.extend(("-", t) for t in old[a0:a1])
            ops.extend(("+", t) for t in new[b0:b1])
    return ops
