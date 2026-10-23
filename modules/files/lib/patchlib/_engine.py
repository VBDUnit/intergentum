# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Planning and applying: resolve every change against the original file, check overlaps,
then rebuild the file keeping each untouched line's own bytes and ending."""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass, field

from . import _messages as M
from ._search import (Budget, FileState, IndentMap, Span, TooExpensive, find_block, find_span,
                      levels_up_to, nearest, pick_by_hint)
from ._text import Doc, TextError, check_encodable, decode, encode
from ._types import FileOp, FilePlan, Hunk, HunkResult, Options, Patch, Result

_PLACEHOLDER = re.compile(
    r"^\s*(?:(?://|#|--|;|/\*|<!--|\*|\{/\*)\s*)?(?:\.\.\.|…)\s*"
    r"(?:(?:existing|rest of|unchanged|remaining|other|previous|same|keep|omitted)\b.*)?$",
    re.IGNORECASE)
_COMMENT_START = re.compile(r"^\s*(?://|#|--|;|/\*|<!--|\{/\*)")


def is_placeholder(line: str) -> bool:
    if not _PLACEHOLDER.match(line):
        return False
    s = line.strip()
    # a bare "..." is ordinary text (prose, Python Ellipsis); a commented "..." or a
    # "... existing code ..." line is a placeholder
    return bool(_COMMENT_START.match(line)) or bool(re.search(r"[A-Za-z]", s))


@dataclass
class LineEdit:
    start: int
    end: int
    items: list[tuple[str, str | None]]
    results: list[HunkResult]
    nl_change: str | None = None  # 'add' | 'remove' | None (only when touching the end)
    order: int = 0


@dataclass
class SpanEdit:
    span: Span
    new_text: str
    hr: HunkResult


@dataclass
class FileWork:
    edits: list[LineEdit] = field(default_factory=list)
    spans: list[SpanEdit] = field(default_factory=list)


# --- entry point ------------------------------------------------------------------------


def run(patch: Patch, files, opts: Options, write: bool) -> Result:
    res = Result(ok=False, status="failed", dry_run=not write, patch=patch, warnings=list(patch.warnings))
    if patch.errors:
        e = patch.errors[0]
        res.status = e.code if e.code in ("truncated", "too-large") else "malformed"
        prefix = {"str_replace": "str_replace", "insert": "insert"}.get(patch.format, "patch")
        text = f"{prefix}: {e.text}."
        if res.status == "truncated":
            text += " Nothing was applied. Send the whole patch again."
        else:
            text += " Nothing was applied."
        res.message = text
        return res
    lim = opts.limits
    if len(patch.files) > lim.max_files:
        res.status = "too-large"
        res.message = f"patch: too many files ({len(patch.files)} > {lim.max_files}). Nothing was applied."
        return res
    total_hunks = sum(len(op.hunks) for op in patch.files)
    if total_hunks > lim.max_hunks_total:
        res.status = "too-large"
        res.message = f"patch: too many changes ({total_hunks} > {lim.max_hunks_total}). Nothing was applied."
        return res

    initial = {k: v for k, v in files.items()}
    working: dict[str, bytes | None] = dict(initial)
    budget = Budget(lim.max_comparisons)
    plans: list[FilePlan] = []
    rejects: dict[str, str] = {}
    for op in patch.files:
        fp = _do_file(op, working, opts, budget, rejects)
        plans.append(fp)

    ok = all(fp.ok for fp in plans)
    res.files = plans
    res.ok = ok
    res.status = "ok" if ok else "failed"
    if any(h.status == "too-expensive" for fp in plans for h in fp.hunks) and not ok:
        res.status = "too-expensive"
    changed = {k: v for k, v in working.items() if initial.get(k) != v or (k not in initial and v is not None)}
    if ok or not opts.atomic:
        if write:
            res.outputs = changed
        res.rejects = rejects
    res.message = M.summary(plans, ok, opts.atomic, not write)
    return res


def _fail(fp: FilePlan, code: str, text: str = "") -> FilePlan:
    fp.status = "failed"
    fp.error = code
    fp.message = M.file_error(fp.new_path or fp.path, code, text)
    return fp


def _do_file(op: FileOp, working: dict[str, bytes | None], opts: Options, budget: Budget,
             rejects: dict[str, str]) -> FilePlan:
    fp = FilePlan(path=op.path, kind=op.kind, new_path=op.new_path, old_mode=op.old_mode, new_mode=op.new_mode)
    lim = opts.limits
    if op.binary:
        return _fail(fp, "binary")
    if len(op.hunks) > lim.max_hunks_per_file:
        return _fail(fp, "too-large", f"too many changes in one file ({len(op.hunks)} > {lim.max_hunks_per_file})")
    for h in op.hunks:
        if len(h.ops) > lim.max_hunk_lines:
            return _fail(fp, "too-large", f"change {h.index} is too long ({len(h.ops)} lines > {lim.max_hunk_lines})")
    data = working.get(op.path)
    if data is not None and len(data) > lim.max_file_bytes:
        return _fail(fp, "too-large", f"file is too large ({len(data)} bytes > {lim.max_file_bytes})")

    kind = op.kind
    if kind == "mode":
        if data is None:
            return _fail(fp, "file-missing")
        fp.message = f"{op.path}: mode {op.old_mode or '?'} -> {op.new_mode or '?'} (not applied by this library)."
        return fp
    if kind == "delete":
        if data is None:
            return _fail(fp, "file-missing")
        if op.hunks:
            try:
                doc = decode(data, opts)
            except TextError as e:
                return _fail(fp, e.code, e.text)
            _describe(fp, doc)
            old = [t for h in op.hunks for tag, t in h.ops if tag != "+"]
            hr = HunkResult(index=1, status="applied", preview=op.hunks[0].preview, kind="hunk")
            state = FileState(doc, opts)
            found = False
            try:
                for level in levels_up_to(opts.max_level):
                    m, c = find_block(state, old, level, budget, 2)
                    if any(s == 0 for s, _ in m) and len(old) == len(doc.lines):
                        found = True
                        hr.level = level
                        break
            except TooExpensive:
                hr.status = "too-expensive"
            if not found and hr.status != "too-expensive":
                hr.status = "not-found"
                hr.candidate = nearest(state, old, budget)
            hr.message = M.hunk_message(op.path, hr)
            fp.hunks = [hr]
            if not hr.ok:
                fp.status = "failed"
                fp.message = hr.message
                return fp
        working[op.path] = None
        fp.message = f"{op.path}: deleted."
        return fp

    target = op.new_path or op.path
    if kind in ("rename", "copy"):
        if data is None:
            return _fail(fp, "file-missing")
        if target != op.path and working.get(target) is not None:
            return _fail(fp, "file-exists")

    creating = kind == "create" or (data is None and op.hunks and all(_creates(h) for h in op.hunks))
    if data is None and not creating:
        return _fail(fp, "file-missing")
    if kind == "create" and data is not None and len(data) > 0:
        return _fail(fp, "file-exists")

    if data is None or (creating and not data):
        doc = Doc([], [], opts.new_file_encoding, "new", b"")
        if opts.encoding:
            doc.encoding = opts.encoding
            doc.encoding_source = "param"
    else:
        try:
            doc = decode(data, opts)
        except TextError as e:
            return _fail(fp, e.code, e.text)
    _describe(fp, doc)

    results, work = _plan(doc, op, opts, budget, creating)
    fp.hunks = results
    good = all(r.ok for r in results)
    out_doc = None
    if good or not opts.atomic:
        try:
            out_doc = _rebuild(doc, work, opts, creating)
        except TextError as e:
            for r in results:
                if r.status == "applied":
                    r.status = "unencodable"
                    r.notes = [e.text]
            good = False
            fp.status = "failed"
            fp.error = e.code
            fp.message = M.file_error(target, e.code, e.text)
            return fp
    path_for_msgs = target
    for r in results:
        r.message = M.hunk_message(path_for_msgs, r)
    if good:
        fp.status = "already-applied" if results and all(r.status == "already-applied" for r in results) else "ok"
    else:
        fp.status = "failed"
    fp.message = "\n".join(r.message for r in results if r.message) or (
        f"{target}: {'renamed from ' + op.path if kind == 'rename' else 'copied from ' + op.path if kind == 'copy' else 'ok'}.")
    failed = [h for h, r in zip(op.hunks, results) if not r.ok]
    if failed:
        rejects[target] = _reject_text(op, failed)
    if out_doc is not None and (good or not opts.atomic):
        new_bytes = encode(out_doc)
        if kind == "rename" and target != op.path:
            working[op.path] = None
        if new_bytes != data or kind in ("rename", "copy", "create"):
            working[target] = new_bytes
    return fp


def _describe(fp: FilePlan, doc: Doc) -> None:
    fp.encoding = doc.encoding
    fp.encoding_source = doc.encoding_source
    fp.bom = bool(doc.bom)
    fp.eol = doc.eol_style


def _creates(h: Hunk) -> bool:
    if h.kind == "pair":
        return h.old_text == ""
    return not any(tag != "+" for tag, _ in h.ops) and not h.anchors


# --- planning -------------------------------------------------------------------------------


def _plan(doc: Doc, op: FileOp, opts: Options, budget: Budget, creating: bool) -> tuple[list[HunkResult], FileWork]:
    state = FileState(doc, opts)
    work = FileWork()
    results: list[HunkResult] = []
    prev_offset = 0
    for order, hunk in enumerate(op.hunks):
        _strip_bom_chars(hunk)
        hr = HunkResult(index=hunk.index, status="applied", preview=hunk.preview, kind=hunk.kind,
                        hint_line=hunk.hint_line)
        results.append(hr)
        try:
            bad = _precheck(state, hunk, hr)
            if bad:
                continue
            if hunk.kind == "pair":
                _resolve_pair(state, hunk, hr, opts, budget, work, creating)
            elif hunk.kind == "insert":
                _resolve_insert(state, hunk, hr, work, order)
            else:
                _resolve_lines_or_alts(state, hunk, hr, opts, budget, work, order, prev_offset, creating)
                if hr.status == "applied" and hr.offset is not None:
                    prev_offset = hr.offset
        except TooExpensive:
            hr.status = "too-expensive"
    _check_overlaps(state.doc, work, results, opts)
    _mark_noops(doc, work)
    _number_new_lines(work, results)
    return results, work


def _strip_bom_chars(hunk: Hunk) -> None:
    """Models copy the BOM a reader shows them; the file's BOM is kept separately anyway."""
    def clean(t: str) -> str:
        return t.lstrip("﻿")

    hunk.ops = [(tag, clean(t)) for tag, t in hunk.ops]
    hunk.alternatives = [[(tag, clean(t)) for tag, t in alt] for alt in hunk.alternatives]
    if hunk.old_text is not None:
        hunk.old_text = "\n".join(clean(x) for x in hunk.old_text.split("\n"))
    if hunk.new_text is not None:
        hunk.new_text = "\n".join(clean(x) for x in hunk.new_text.split("\n"))
    hunk.anchors = tuple(clean(a) for a in hunk.anchors)


def _precheck(state: FileState, hunk: Hunk, hr: HunkResult) -> bool:
    if hunk.kind == "block" and not hunk.alternatives and hunk.old_lines == hunk.new_lines:
        hr.status = "no-change"
        return True
    if hunk.kind == "pair" and hunk.old_text == hunk.new_text:
        hr.status = "no-change"
        return True
    # placeholders ("// ... existing code ...") that are not real lines of the file
    if hunk.kind == "pair":
        cands = (hunk.new_text or "").split("\n") + (hunk.old_text or "").split("\n")
    elif hunk.kind == "block":
        cands = [t for _, t in hunk.ops]
    else:
        cands = [t for tag, t in hunk.ops if tag == "+"]
    file_lines = None
    for line in cands:
        if is_placeholder(line):
            if file_lines is None:
                file_lines = {x.strip() for x in state.doc.lines}
            if line.strip() not in file_lines:
                hr.status = "placeholder"
                hr.notes = [line.strip()]
                return True
    return False


def _levels(opts: Options) -> list[str]:
    return levels_up_to(opts.max_level)


def _resolve_lines_or_alts(state, hunk, hr, opts, budget, work, order, prev_offset, creating):
    if hunk.alternatives:
        winners = []
        trials = []
        for k, ops in enumerate(hunk.alternatives):
            trial = HunkResult(index=hr.index, status="applied", preview=hr.preview, kind=hr.kind, hint_line=hr.hint_line)
            tw = FileWork()
            h2 = Hunk(index=hunk.index, ops=ops, kind="block", hint_line=hunk.hint_line, source_line=hunk.source_line)
            if h2.old_lines == h2.new_lines:
                continue
            _resolve_lines(state, h2, trial, opts, budget, tw, order, prev_offset, creating, want_candidate=False)
            trials.append((trial, tw, h2))
            if trial.status == "applied":
                winners.append((trial, tw, k))
        if len(winners) == 1:
            trial, tw, k = winners[0]
            _copy_result(hr, trial)
            work.edits.extend(_rebind(tw.edits, hr))
            work.spans.extend(SpanEdit(s.span, s.new_text, hr) for s in tw.spans)
            if k != 0:
                hr.notes.append(f'used line {hunk.alt_lines[k]} as the "=======" divider')
            return
        if len(winners) > 1:
            # Tie-break: a split whose "=" line is literally the file line right after the
            # matched SEARCH is cutting through file text (a setext heading underline).
            real = [w for w in winners if not _divider_is_file_text(state, w[1], hunk.alt_divs[w[2]])]
            if len(real) == 1:
                trial, tw, k = real[0]
                _copy_result(hr, trial)
                work.edits.extend(_rebind(tw.edits, hr))
                work.spans.extend(SpanEdit(s.span, s.new_text, hr) for s in tw.spans)
                hr.notes.append(f'used line {hunk.alt_lines[k]} as the "=======" divider')
                return
            hr.status = "divider-ambiguous"
            hr.matches = sorted(hunk.alt_lines[k] for _, _, k in winners)
            return
        already = [t for t, _, _ in trials if t.status == "already-applied"]
        if len(already) == 1:
            _copy_result(hr, already[0])
            return
        hr.status = "divider-not-found"
        hr.matches = sorted(hunk.alt_lines)
        return
    _resolve_lines(state, hunk, hr, opts, budget, work, order, prev_offset, creating)


def _divider_is_file_text(state: FileState, tw: FileWork, div: str) -> bool:
    lines = state.doc.lines
    ends = [e.end for e in tw.edits] + [sp.span.lj + 1 for sp in tw.spans]
    return any(0 <= end < len(lines) and lines[end].strip() == div for end in ends)


def _copy_result(dst: HunkResult, src: HunkResult) -> None:
    for name in ("status", "found_line", "offset", "level", "fuzz", "by_line_hint", "reindented", "matches",
                 "match_count", "candidate", "replacements"):
        setattr(dst, name, getattr(src, name))
    dst.notes.extend(src.notes)


def _rebind(edits: list[LineEdit], hr: HunkResult) -> list[LineEdit]:
    for e in edits:
        e.results = [hr]
    return edits


def _resolve_insert(state: FileState, hunk: Hunk, hr: HunkResult, work: FileWork, order: int) -> None:
    n = len(state.doc.lines)
    at = hunk.after_line
    if at is None or at < 0 or at > n:
        hr.status = "out-of-range"
        hr.notes = [f"line {at} is out of range: the file has {n} lines"]
        return
    items = [(t, None) for t in hunk.new_lines]
    work.edits.append(LineEdit(at, at, items, [hr], order=order))
    hr.found_line = at
    hr.level = "exact"


def _anchor_occurrences(state: FileState, anchor: str, level: str, budget: Budget) -> list[int]:
    norm = state.normalizer(level)
    na = norm(anchor)
    occ = list(state.index(level).get(na, ()))
    if not occ and na:
        # an anchor may be a fragment of the line (e.g. "def f" for "def f(x):")
        F = state.lines(level)
        budget.tick(len(F))
        occ = [i for i, s in enumerate(F) if na in s]
    return occ


def _anchor_ends(state: FileState, anchors: tuple[str, ...], level: str, budget: Budget) -> list[int] | None:
    """Positions just after each complete chain of Codex '@@' anchors (None: not found).

    Each later anchor is the first occurrence after the previous one (Codex semantics);
    chains start at every occurrence of the first anchor.
    """
    lists = [_anchor_occurrences(state, a, level, budget) for a in anchors]
    if any(not x for x in lists):
        return None
    ends = set()
    for p in lists[0]:
        pos = p
        for occ in lists[1:]:
            budget.tick()
            k = bisect_right(occ, pos)
            if k == len(occ):
                pos = None
                break
            pos = occ[k]
        if pos is not None:
            ends.add(pos + 1)
    return sorted(ends) or None


def _resolve_lines(state, hunk, hr, opts, budget, work, order, prev_offset, creating, want_candidate=True):
    doc = state.doc
    n = len(doc.lines)
    ops = hunk.ops
    old = [t for tag, t in ops if tag != "+"]
    lim = opts.limits
    if not old:
        # pure insertion
        if hunk.anchors:
            for level in _levels(opts):
                ends = _anchor_ends(state, hunk.anchors, level, budget)
                if ends:
                    break
            if not ends:
                hr.status = "context-not-found"
                hr.notes = [hunk.anchors[0]]
                return
            if len(ends) > 1:
                hr.status = "ambiguous"
                hr.matches = [e for e in ends][: lim.max_matches]
                hr.match_count = len(ends)
                return
            at = ends[0]
        elif hunk.hint_line is not None:
            at = hunk.hint_line - 1 + prev_offset
            if at < 0 or at > n:
                hr.status = "out-of-range"
                hr.notes = [f"line {hunk.hint_line} is out of range: the file has {n} lines"]
                return
        elif hunk.kind == "block":
            if n and not creating:
                hr.status = "empty-search"
                return
            at = 0
        else:
            at = n  # Codex chunk without old lines: append at the end
        items = [(t, None) for t in hunk.new_lines]
        work.edits.append(LineEdit(at, at, items, [hr], _nl_change(hunk), order))
        hr.found_line = at + 1 if at < n else max(n, 1)
        hr.level = "exact"
        if hunk.hint_line is not None:
            hr.offset = at - (hunk.hint_line - 1)
        return

    lead = 0
    for tag, _ in ops:
        if tag != " ":
            break
        lead += 1
    trail = 0
    for tag, _ in reversed(ops):
        if tag != " ":
            break
        trail += 1
    if lead == len(ops):
        trail = 0
    fuzzes = [0]
    if hunk.kind == "hunk" and (lead or trail):
        fuzzes = list(range(0, opts.max_fuzz + 1))
    tried = set()
    anchors_missing = False
    for f in fuzzes:
        d1, d2 = min(f, lead), min(f, trail)
        if (d1, d2) in tried:
            continue
        tried.add((d1, d2))
        region = ops[d1: len(ops) - d2]
        pat = [t for tag, t in region if tag != "+"]
        if f and sum(1 for t in pat if t.strip()) < 2:
            break
        for level in _levels(opts):
            matches, count = find_block(state, pat, level, budget)
            if hunk.at_eof:
                matches = [(s, m) for s, m in matches if s + len(pat) == n]
                count = len(matches)
            if hunk.anchors and count:
                ends = _anchor_ends(state, hunk.anchors, level, budget)
                if ends is None:
                    anchors_missing = True
                    continue
                chosen = []
                for e in ends:
                    after = [(s, m) for s, m in matches if s >= e]
                    if after and after[0] not in chosen:
                        chosen.append(after[0])
                matches, count = chosen, len(chosen)
            if count == 0:
                continue
            pick = 0 if count == 1 else None
            by_hint = False
            if pick is None and hunk.hint_line is not None:
                expected = hunk.hint_line - 1 + prev_offset + d1
                k = pick_by_hint([s for s, _ in matches], expected, opts.hint_near, opts.hint_far) \
                    if count <= len(matches) else None
                if k is not None:
                    pick, by_hint = k, True
            if pick is None and opts.allow_ambiguous:
                if hunk.hint_line is not None:
                    expected = hunk.hint_line - 1 + prev_offset + d1
                    pick = min(range(len(matches)), key=lambda k: abs(matches[k][0] - expected))
                else:
                    pick = 0
                by_hint = True
            if pick is None:
                hr.status = "ambiguous"
                hr.match_count = count
                hr.matches = sorted(s - d1 + 1 for s, _ in matches)[: lim.max_matches]
                hr.level = level
                return
            s, imap = matches[pick]
            _emit_ops(doc, hunk, region, s, imap, opts, hr, work, order)
            hr.found_line = s - d1 + 1
            hr.level = level
            hr.fuzz = f
            hr.by_line_hint = by_hint
            if hunk.hint_line is not None:
                hr.offset = (s - d1) - (hunk.hint_line - 1)
            return

    # not found at any level: already applied? then a span (inside-a-line) match for blocks
    if _already_applied_lines(state, hunk, hr, opts, budget):
        return
    if hunk.kind == "block":
        search = "\n".join(old)
        replace = "\n".join(hunk.new_lines)
        if _resolve_span_text(state, search, replace, hr, opts, budget, work, hint=hunk.hint_line):
            hr.notes.append("matched inside a line")
            return
        if hr.status == "ambiguous":
            return
    if anchors_missing:
        hr.status = "context-not-found"
        hr.notes = [hunk.anchors[0]]
        return
    hr.status = "not-found"
    if want_candidate:
        hr.candidate = nearest(state, old, budget)


def _nl_change(hunk: Hunk) -> str | None:
    if hunk.no_newline_old == hunk.no_newline_new:
        return None
    return "remove" if hunk.no_newline_new else "add"


def _emit_ops(doc: Doc, hunk: Hunk, region, s: int, imap: IndentMap | None, opts: Options,
              hr: HunkResult, work: FileWork, order: int) -> None:
    items: list[tuple[str, str | None]] = []
    i = s
    pending: str | None = None
    for tag, t in region:
        if tag == " ":
            items.append((doc.lines[i], doc.eols[i]))
            i += 1
            pending = None
        elif tag == "-":
            pending = doc.eols[i]
            i += 1
        else:
            t2 = imap.apply(t) if (imap is not None and opts.reindent) else t
            if t2 != t:
                hr.reindented = True
            items.append((t2, pending))
    work.edits.append(LineEdit(s, i, items, [hr], _nl_change(hunk), order))


def _already_applied_lines(state: FileState, hunk: Hunk, hr: HunkResult, opts: Options, budget: Budget) -> bool:
    new = hunk.new_lines
    old = hunk.old_lines
    if not new or new == old or not any(t.strip() for t in new):
        return False
    # For a pure deletion the new side is the context joined up (the deleted lines gone);
    # finding it exactly once means the deletion already happened.
    for level in _levels(opts):
        matches, count = find_block(state, new, level, budget, 2)
        if count == 1:
            hr.status = "already-applied"
            hr.found_line = matches[0][0] + 1
            hr.level = level
            return True
        if count > 1:
            return False
    return False


# --- str_replace and inside-a-line matches -------------------------------------------------


def _resolve_pair(state: FileState, hunk: Hunk, hr: HunkResult, opts: Options, budget: Budget,
                  work: FileWork, creating: bool) -> None:
    old = hunk.old_text or ""
    new = hunk.new_text or ""
    if old == "":
        if creating or not state.doc.lines:
            items = [(t, None) for t in new.split("\n")]
            if new.endswith("\n"):
                items = items[:-1]
                work.edits.append(LineEdit(0, 0, items, [hr], None))
            else:
                work.edits.append(LineEdit(0, 0, items, [hr], "remove"))
            hr.found_line = 1
            hr.level = "exact"
            return
        hr.status = "empty-search"
        return
    _resolve_span_text(state, old, new, hr, opts, budget, work, replace_all=hunk.replace_all,
                       expected=hunk.expected, pair=True)


def _resolve_span_text(state: FileState, old: str, new: str, hr: HunkResult, opts: Options, budget: Budget,
                       work: FileWork, replace_all: bool = False, expected: int | None = None,
                       hint: int | None = None, pair: bool = False) -> bool:
    lim = opts.limits
    for level in _levels(opts):
        spans, count = find_span(state, old, level, budget)
        if count == 0:
            continue
        if replace_all or expected is not None:
            chosen = _non_overlapping(spans)
            if expected is not None and len(chosen) != expected:
                hr.status = "count-mismatch"
                hr.match_count = len(chosen)
                hr.matches = sorted({s.li + 1 for s in chosen})[: lim.max_matches]
                hr.notes = [str(expected)]
                return False
        elif count == 1:
            chosen = spans
        else:
            k = pick_by_hint([s.li for s in spans], hint - 1, opts.hint_near, opts.hint_far) if hint else None
            if k is None and opts.allow_ambiguous:
                k = 0
            if k is None:
                hr.status = "ambiguous"
                hr.match_count = count
                hr.matches = sorted({s.li + 1 for s in spans})[: lim.max_matches]
                hr.level = level
                return False
            chosen = [spans[k]]
            hr.by_line_hint = True
        for sp in chosen:
            work.spans.append(SpanEdit(sp, new, hr))
        hr.status = "applied"
        hr.level = level
        hr.found_line = chosen[0].li + 1
        hr.replacements = len(chosen)
        if hint:
            hr.offset = chosen[0].li - (hint - 1)
        if any(sp.imap is not None for sp in chosen):
            hr.reindented = True
        return True
    # not found
    if new and new.strip():
        for level in _levels(opts):
            spans, count = find_span(state, new, level, budget, 2)
            if count == 1 and _bounded(state, spans[0], new):
                hr.status = "already-applied"
                hr.found_line = spans[0].li + 1
                hr.level = level
                return False
            if count > 1:
                break
    if pair:
        hr.status = "not-found"
        hr.candidate = nearest(state, old.split("\n"), budget)
    return False


def _is_word(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def _bounded(state: FileState, sp: Span, text: str) -> bool:
    """The match of ``text`` does not continue a word on either side ("timeout = 3" is not
    evidence of an applied edit inside "timeout = 30")."""
    lines = state.doc.lines
    before = lines[sp.li][sp.cs - 1] if sp.cs > 0 else ""
    after = ""
    if sp.lj < len(lines) and sp.ce < len(lines[sp.lj]):
        after = lines[sp.lj][sp.ce]
    if before and text[:1] and _is_word(text[0]) and _is_word(before):
        return False
    if after and text[-1:] and _is_word(text[-1]) and _is_word(after):
        return False
    return True


def _non_overlapping(spans: list[Span]) -> list[Span]:
    out: list[Span] = []
    last = (-1, -1)
    for s in sorted(spans, key=lambda s: (s.li, s.cs)):
        if (s.li, s.cs) >= last:
            out.append(s)
            last = (s.lj, s.ce)
    return out


# --- overlaps, no-ops, numbering ---------------------------------------------------------------


def _spans_to_edits(doc: Doc, work: FileWork, opts: Options) -> list[LineEdit]:
    """Turn substring edits into whole-line edits, merging edits that share lines."""
    n = len(doc.lines)
    spans = sorted(work.spans, key=lambda e: (e.span.li, e.span.cs))
    groups: list[list[SpanEdit]] = []
    for e in spans:
        if groups:
            g = groups[-1]
            g_end = max(x.span.lj for x in g)
            if e.span.li <= g_end:  # shares a line with the group: one combined edit
                g.append(e)
                continue
        groups.append([e])
    out: list[LineEdit] = []
    for g in groups:
        L0 = g[0].span.li
        L1 = max(x.span.lj for x in g)
        past_end = L1 >= n  # some match runs through the file's final newline
        last_line = min(L1, n - 1)
        text = "\n".join(doc.lines[L0:last_line + 1]) + ("\n" if past_end else "")
        offs = []
        pos = 0
        for i in range(L0, last_line + 1):
            offs.append(pos)
            pos += len(doc.lines[i]) + 1

        def at(li: int, c: int) -> int:
            if li >= n:
                return len(text)
            return offs[li - L0] + c

        pieces = []
        for e in g:
            a = at(e.span.li, e.span.cs)
            b = at(e.span.lj, e.span.ce)
            pieces.append((a, b, e))
        pieces.sort(key=lambda t: (t[0], t[1]))
        accepted: list[tuple[int, int, SpanEdit]] = []
        for a, b, e in pieces:
            if e.hr.status != "applied":
                continue
            owner = next((x for x in accepted if a < x[1] and x[2].hr is not e.hr), None)
            if owner is not None:
                e.hr.status = "overlap"
                e.hr.overlaps_with = owner[2].hr.index
                continue
            accepted.append((a, b, e))
        good = [p for p in accepted if p[2].hr.status == "applied"]
        if not good:
            continue
        for a, b, e in sorted(good, key=lambda t: -t[0]):
            new = e.new_text
            imap = e.span.imap
            if imap is not None and opts.reindent:
                parts = new.split("\n")
                first = 0 if e.span.whole_first else 1
                parts = parts[:first] + [imap.apply(x) for x in parts[first:]]
                new = "\n".join(parts)
            text = text[:a] + new + text[b:]
        nl_change = None
        if past_end:
            if text.endswith("\n"):
                text = text[:-1]
            else:
                nl_change = "remove"
        new_lines = text.split("\n")
        old_eols = doc.eols[L0:last_line + 1]
        items: list[tuple[str, str | None]] = []
        k = len(new_lines)
        for t, line in enumerate(new_lines):
            if t == k - 1:
                eol = old_eols[-1] if old_eols else None
                if nl_change == "remove":
                    eol = ""
            elif t < len(old_eols) - 1:
                eol = old_eols[t]
            else:
                eol = None
            items.append((line, eol))
        results = []
        for _, _, e in good:
            if e.hr not in results:
                results.append(e.hr)
        out.append(LineEdit(L0, last_line + 1, items, results, nl_change, order=min(r.index for r in results)))
    return out


def _check_overlaps(doc: Doc, work: FileWork, results: list[HunkResult], opts: Options) -> None:
    span_edits = _spans_to_edits(doc, work, opts) if work.spans else []
    work.edits.extend(span_edits)
    work.spans = []
    edits = [e for e in work.edits if all(r.status == "applied" for r in e.results)]
    edits.sort(key=lambda e: (e.start, e.end, e.order))
    furthest: LineEdit | None = None  # accepted edit reaching furthest down
    for b in edits:
        if furthest is not None and b.start < furthest.end:
            for r in b.results:
                r.status = "overlap"
                r.overlaps_with = furthest.results[0].index
            continue
        if furthest is None or b.end >= furthest.end:
            furthest = b
    work.edits = [e for e in work.edits if all(r.status == "applied" for r in e.results)]


def _mark_noops(doc: Doc, work: FileWork) -> None:
    """An edit that reproduces the original text is "already applied", never "applied"."""
    keep = []
    for e in work.edits:
        old = list(zip(doc.lines[e.start:e.end], doc.eols[e.start:e.end]))
        same = len(old) == len(e.items) and all(t == o[0] for (t, _), o in zip(e.items, old)) and e.nl_change is None
        if same and e.start != e.end:
            for r in e.results:
                if r.status == "applied":
                    r.status = "already-applied"
            continue
        keep.append(e)
    work.edits = keep


def _number_new_lines(work: FileWork, results: list[HunkResult]) -> None:
    delta = 0
    for e in sorted(work.edits, key=lambda e: (e.start, e.order)):
        for r in e.results:
            if r.found_line is not None:
                r.new_line = r.found_line + delta
        delta += len(e.items) - (e.end - e.start)
    for r in results:
        if r.new_line is None and r.found_line is not None:
            r.new_line = r.found_line


# --- rebuild ---------------------------------------------------------------------------------


def _rebuild(doc: Doc, work: FileWork, opts: Options, creating: bool) -> Doc:
    out = doc.copy()
    n_old = len(doc.lines)
    orig_missing_nl = bool(doc.eols) and doc.eols[-1] == ""
    default_eol = doc.dominant_eol(opts.new_file_eol)
    lines: list[str] = list(doc.lines)
    eols: list[str | None] = list(doc.eols)
    nl_change = None
    touched_end = False
    changed_idx: list[int] = []
    for e in sorted(work.edits, key=lambda e: (e.start, e.order), reverse=True):
        lines[e.start:e.end] = [t for t, _ in e.items]
        eols[e.start:e.end] = [x for _, x in e.items]
        if e.end >= n_old:
            touched_end = True
            if e.nl_change:
                nl_change = e.nl_change
    # fill unknown endings from neighbours
    n = len(lines)
    for i in range(n):
        if eols[i] is None or (eols[i] == "" and i < n - 1):
            prev = next((eols[j] for j in range(i - 1, -1, -1) if eols[j]), None)
            nxt = next((eols[j] for j in range(i + 1, n) if eols[j]), None)
            eols[i] = prev or nxt or default_eol
    if n:
        if nl_change == "remove":
            eols[-1] = ""
        elif nl_change == "add":
            if not eols[-1]:
                eols[-1] = default_eol
        elif orig_missing_nl:
            eols[-1] = ""
        elif not eols[-1]:
            eols[-1] = default_eol
    out.lines = lines
    out.eols = [e or "" for e in eols]
    # the last line legitimately has no ending only when decided above
    check_encodable(out, list(range(len(out.lines))))
    return out


# --- rejects -------------------------------------------------------------------------------------


def _reject_text(op: FileOp, hunks: list[Hunk]) -> str:
    path = op.new_path or op.path
    out = [f"--- {op.path}", f"+++ {path}"]
    for h in hunks:
        if h.kind == "pair":
            out.append(f"@@ edit {h.index} @@")
            out.extend("-" + t for t in (h.old_text or "").split("\n"))
            out.extend("+" + t for t in (h.new_text or "").split("\n"))
            continue
        o = sum(1 for t, _ in h.ops if t != "+")
        nn = sum(1 for t, _ in h.ops if t != "-")
        start = h.hint_line or 1
        out.append(f"@@ -{start},{o} +{start},{nn} @@")
        out.extend(tag + t for tag, t in h.ops)
    return "\n".join(out) + "\n"
