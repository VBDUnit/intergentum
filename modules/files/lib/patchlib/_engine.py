# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Planning and applying: resolve every change against the original file, check overlaps,
then rebuild the file keeping each untouched line's own bytes and ending."""

from __future__ import annotations

import copy
import re
from bisect import bisect_right
from dataclasses import dataclass, field

from . import _fuzzy as Z
from . import _messages as M
from ._parse_sr import build_ops
from ._search import (Budget, FileState, IndentMap, Span, TooExpensive, find_block, find_span,
                      indent_relation, levels_up_to, nearest, pick_by_hint)
from ._text import Doc, TextError, check_encodable, decode, encode
from ._types import LEVEL_INDEX, FileOp, FilePlan, Hunk, HunkResult, Options, Patch, Result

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
    budget = Budget(lim.max_comparisons, lim.max_fuzzy_windows, lim.max_fuzzy_changes)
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
            original = None
            if opts.strip_line_labels and hunk.kind in ("hunk", "block", "pair"):
                keep = copy.deepcopy(hunk)
                if _strip_line_labels(state, hunk, budget):
                    original = keep
                    hr.labels_removed = True
                    hr.preview = hunk.preview
                    if hr.hint_line is None:
                        hr.hint_line = hunk.hint_line
            tw = FileWork()
            _resolve_one(state, hunk, hr, opts, budget, tw, order, prev_offset, creating)
            if original is not None and hr.status == "not-found":
                # the numbers might have been text after all: try with them kept
                hr2 = HunkResult(index=hunk.index, status="applied", preview=original.preview, kind=hunk.kind,
                                 hint_line=original.hint_line)
                tw2 = FileWork()
                _resolve_one(state, original, hr2, opts, budget, tw2, order, prev_offset, creating)
                if hr2.status != "not-found":
                    results[-1] = hr = hr2
                    tw = tw2
                else:
                    hr.notes.append("labels")
            work.edits.extend(tw.edits)
            work.spans.extend(tw.spans)
            if hr.status == "applied" and hr.offset is not None and hunk.kind not in ("pair", "insert"):
                prev_offset = hr.offset
        except TooExpensive:
            hr.status = "too-expensive"
    _check_overlaps(state.doc, work, results, opts)
    _mark_noops(doc, work)
    _number_new_lines(work, results)
    return results, work


def _resolve_one(state, hunk, hr, opts, budget, work, order, prev_offset, creating) -> None:
    if _precheck(state, hunk, hr):
        return
    if hunk.kind == "pair":
        _resolve_pair(state, hunk, hr, opts, budget, work, creating)
    elif hunk.kind == "insert":
        _resolve_insert(state, hunk, hr, work, order)
    else:
        _resolve_lines_or_alts(state, hunk, hr, opts, budget, work, order, prev_offset, creating)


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
            _resolve_lines(state, h2, trial, opts, budget, tw, order, prev_offset, creating, want_candidate=False,
                           allow_fuzzy=False)
            trials.append((trial, tw, h2))
            if trial.status == "applied":
                winners.append((trial, tw, k))
        if len(winners) == 1 and _divider_is_file_text(state, winners[0][1], hunk.alt_divs[winners[0][2]]):
            winners = []  # the only matching split cuts through the file's own underline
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
    for name in ("status", "found_line", "end_line", "offset", "level", "fuzz", "by_line_hint", "reindented",
                 "matches", "match_count", "candidate", "replacements", "similarity", "fuzzy_candidates",
                 "fuzzy_cut", "respelled"):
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


def _soft(opts: Options, stage: str) -> bool:
    return LEVEL_INDEX[opts.max_level] >= LEVEL_INDEX[stage]


def _resolve_lines(state, hunk, hr, opts, budget, work, order, prev_offset, creating, want_candidate=True,
                   allow_unescape=True, allow_fuzzy=True):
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

    decided, anchors_missing = _ladder_lines(state, hunk, hr, opts, budget, work, order, prev_offset)
    if decided:
        return
    # not found at any strict level: already applied? then a span (inside-a-line) match for blocks
    if _already_applied_lines(state, hunk, hr, opts, budget):
        return
    if hunk.kind == "block":
        search = "\n".join(old)
        replace = "\n".join(hunk.new_lines)
        st = _span_strict(state, search, replace, hr, opts, budget, work, hint=hunk.hint_line, whole_words="always")
        if st == "applied":
            hr.notes.append("matched inside a line")
            return
        if st:
            return
        if _applied_span(state, replace, hr, opts, budget):
            return
    # soft stages
    fuzzy_src = hunk
    if allow_unescape and _soft(opts, "unescape"):
        h2 = _unescaped_hunk(state, hunk)
        if h2 is not None:
            trial = HunkResult(index=hr.index, status="applied", preview=hr.preview, kind=hr.kind,
                               hint_line=hr.hint_line)
            tw = FileWork()
            _resolve_lines(state, h2, trial, opts, budget, tw, order, prev_offset, creating, want_candidate=False,
                           allow_unescape=False, allow_fuzzy=False)
            if trial.status != "not-found":
                _copy_result(hr, trial)
                if hr.status == "applied":
                    hr.level = "unescape"
                work.edits.extend(_rebind(tw.edits, hr))
                work.spans.extend(SpanEdit(sp.span, sp.new_text, hr) for sp in tw.spans)
                return
            fuzzy_src = h2
    if allow_fuzzy and _soft(opts, "fuzzy") and not hunk.alternatives and _enter_fuzzy(budget, hr):
        got = _fuzzy_lines(state, fuzzy_src, hr, opts, budget, work, order, prev_offset)
        if got:
            return
        if fuzzy_src.kind == "block" and got is not None:
            if _fuzzy_span(state, "\n".join(fuzzy_src.old_lines), "\n".join(fuzzy_src.new_lines), hr, opts,
                           budget, work, fuzzy_src.hint_line):
                return
    if anchors_missing:
        hr.status = "context-not-found"
        hr.notes = [hunk.anchors[0]]
        return
    hr.status = "not-found"
    if want_candidate:
        hr.candidate = nearest(state, old, budget)


def _ladder_lines(state, hunk, hr, opts, budget, work, order, prev_offset) -> tuple[bool, bool]:
    """Strict levels for whole-line changes. Return (decided, anchors_missing)."""
    doc = state.doc
    n = len(doc.lines)
    ops = hunk.ops
    lim = opts.limits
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
                return True, anchors_missing
            s, imap = matches[pick]
            _emit_ops(doc, hunk, region, s, imap, opts, hr, work, order)
            hr.found_line = s - d1 + 1
            hr.level = level
            hr.fuzz = f
            hr.by_line_hint = by_hint
            if hunk.hint_line is not None:
                hr.offset = (s - d1) - (hunk.hint_line - 1)
            return True, anchors_missing
    return False, anchors_missing


# --- line-number labels ("  12→text") ---------------------------------------------------------------

_LABEL_STYLES = (
    re.compile(r"^ *(\d{1,7})→"),           # readers that print "    12→text"
    re.compile(r"^ *(\d{1,7}) \|(?: |$)"),  # Roo read_file: "12 | text"
    re.compile(r"^ *(\d{1,7})\t"),          # cat -n: "    12\ttext"
)


def _label_style(lines: list[str]):
    """The label style carried by every non-empty line, with increasing numbers; else None."""
    filled = [x for x in lines if x.strip()]
    if not filled:
        return None
    for rx in _LABEL_STYLES:
        nums = []
        for x in filled:
            mt = rx.match(x)
            if not mt:
                break
            nums.append(int(mt.group(1)))
        else:
            if all(b > a for a, b in zip(nums, nums[1:])):
                return rx, nums[0]
    return None


def _unlabel(rx, line: str) -> str:
    mt = rx.match(line)
    return line[mt.end():] if mt else line


def _labels_are_file_text(state: FileState, hunk: Hunk, old_lines: list[str], budget: Budget) -> bool:
    """The old side, labels included, matches the file at some strict level."""
    for level in _levels(state.opts):
        if hunk.kind == "pair":
            if find_span(state, hunk.old_text, level, budget, 1)[1]:
                return True
        elif find_block(state, old_lines, level, budget, 1)[1]:
            return True
        elif hunk.kind == "block" and find_span(state, "\n".join(old_lines), level, budget, 1)[1]:
            return True
    return False


def _strip_line_labels(state: FileState, hunk: Hunk, budget: Budget) -> bool:
    """Remove line-number labels copied from a reader's output (before the exact level).

    The old side loses its labels only when every non-empty line has one and the labelled
    text is not literally in the file; the new side only when every non-empty line has one
    (or, for a line copied unchanged from the old side, when that copy had one).
    """
    if hunk.kind == "pair":
        old_lines = (hunk.old_text or "").split("\n")
        new_lines = (hunk.new_text or "").split("\n")
    else:
        old_lines = [t for tag, t in hunk.ops if tag != "+"]
        new_lines = [t for tag, t in hunk.ops if tag == "+"] if hunk.kind == "hunk" else hunk.new_lines
    found = _label_style(old_lines)
    if found is None:
        return False
    rx, first = found
    # the labels might be real file text (TSV ids, "12 | x" tables): keep them if the old
    # side, labels included, matches at any strict level
    if _labels_are_file_text(state, hunk, old_lines, budget):
        return False
    labelled_old = {x for x in old_lines if rx.match(x)}
    new_all = _label_style(new_lines) is not None and all(rx.match(x) for x in new_lines if x.strip())

    def new_fix(x: str) -> str:
        return _unlabel(rx, x) if (new_all or x in labelled_old) else x

    if hunk.kind == "pair":
        hunk.old_text = "\n".join(_unlabel(rx, x) for x in old_lines)
        hunk.new_text = "\n".join(new_fix(x) for x in new_lines)
        hunk.ops = [("-", x) for x in hunk.old_text.split("\n")] + [("+", x) for x in hunk.new_text.split("\n")]
    elif hunk.kind == "block":
        hunk.ops = build_ops([_unlabel(rx, x) for x in old_lines], [new_fix(x) for x in new_lines])
    else:
        hunk.ops = [(tag, _unlabel(rx, t) if tag != "+" else new_fix(t)) for tag, t in hunk.ops]
    if hunk.hint_line is None:
        hunk.hint_line = first
    return True


# --- extra escaping ("\n" written as two characters) -------------------------------------------------

_ESC_RE = re.compile(r"""\\([nrt"'\\])""")
_ESC_MAP = {"n": "\n", "r": "\n", "t": "\t", '"': '"', "'": "'", "\\": "\\"}


def _unescape(s: str) -> str:
    # an escaped CRLF is one line break; line endings are the file's business anyway
    s = s.replace("\\r\\n", "\\n")
    return _ESC_RE.sub(lambda mt: _ESC_MAP[mt.group(1)], s)


def _unescape_applies(state: FileState, old_text: str) -> bool:
    """Escapes in the old side that the file never contains: the model escaped once too often."""
    seqs = {mt.group(0) for mt in _ESC_RE.finditer(old_text)}
    if not seqs:
        return False
    view = state.view
    return not any(q in view for q in seqs)


def _unescaped_hunk(state: FileState, hunk: Hunk) -> Hunk | None:
    old_text = "\n".join(t for tag, t in hunk.ops if tag != "+")
    if not _unescape_applies(state, old_text):
        return None
    if hunk.kind == "block":
        ops = build_ops(_unescape("\n".join(hunk.old_lines)).split("\n"),
                        _unescape("\n".join(hunk.new_lines)).split("\n"))
    else:
        ops = []
        for tag, t in hunk.ops:
            ops.extend((tag, x) for x in _unescape(t).split("\n"))
    h2 = Hunk(index=hunk.index, ops=ops, kind=hunk.kind, hint_line=hunk.hint_line, end_hint=hunk.end_hint,
              old_start=hunk.old_start, old_len=hunk.old_len, new_start=hunk.new_start, new_len=hunk.new_len,
              anchors=tuple(_unescape(a) for a in hunk.anchors), at_eof=hunk.at_eof,
              no_newline_old=hunk.no_newline_old, no_newline_new=hunk.no_newline_new,
              source_line=hunk.source_line)
    if state.opts.strip_line_labels:
        _strip_line_labels(state, h2, Budget(10 ** 9))  # labels hidden inside an escaped one-liner
    return h2


# --- fuzzy: shared helpers ----------------------------------------------------------------------------


def _enter_fuzzy(budget: Budget, hr: HunkResult) -> bool:
    """One change starts a fuzzy search; a call has a limited number of them."""
    if budget.fuzzy_changes_left <= 0 or budget.fuzzy_left <= 0:
        hr.fuzzy_cut = "limit"
        return False
    budget.fuzzy_changes_left -= 1
    return True


def _fuzzy_text(state: FileState) -> Z.FuzzyText:
    ft = getattr(state, "_fuzzy", None)
    if ft is None:
        ft = Z.FuzzyText(state.doc.lines, state.opts)
        state._fuzzy = ft
    return ft


def _nonspace(s: str) -> int:
    return sum(1 for ch in s if not ch.isspace())


def _gap_ok(text: str) -> bool:
    """A line the pattern has and the file lacks (or the other way round) that a typo-only
    match may skip: blank, or one or two stray punctuation marks ("}", ");")."""
    t = text.strip()
    return not t or (len(t) <= 2 and not any(ch.isalnum() for ch in t))


class _IndentUnknown(Exception):
    pass


def _indent_mapper(file_lines: list[str], pat_lines: list[str]):
    """Function giving a new line the file's indentation, or None if the old side's
    indentation does not correspond to the file's consistently.

    One common shift (or tabs <-> spaces) when there is one; otherwise a table from each
    indentation of the old side to the file's indentation at that place. A new line whose
    indentation the table does not know raises _IndentUnknown.
    """
    consistent, imap = indent_relation(file_lines, pat_lines)
    if consistent:
        return (lambda t: imap.apply(t)) if imap is not None else (lambda t: t)
    table: dict[str, str] = {}
    for f, p in zip(file_lines, pat_lines):
        if not f.strip() or not p.strip():
            continue
        pi, fi = _indent_of(p), _indent_of(f)
        if table.setdefault(pi, fi) != fi:
            return None

    def apply(t: str) -> str:
        if not t.strip():
            return t
        pi = _indent_of(t)
        if pi not in table:
            raise _IndentUnknown()
        return table[pi] + t[len(pi):]

    return apply


def _indent_of(s: str) -> str:
    return s[: len(s) - len(s.lstrip())]


def _fuzzy_cut(hr: HunkResult, why: str) -> bool:
    hr.fuzzy_cut = why
    return False


def _fuzzy_ambiguous(hr: HunkResult, group) -> None:
    hr.status = "ambiguous"
    hr.level = "fuzzy"
    hr.fuzzy_candidates = sorted(((c.s + 1, c.sim) for c in group), key=lambda x: (-x[1], x[0]))
    hr.matches = sorted(line for line, _ in hr.fuzzy_candidates)
    hr.match_count = len(group)


def _fuzzy_applied(hr: HunkResult, first: int, last: int, sim: float, hint_line, multi: bool,
                   respelled) -> None:
    hr.status = "applied"
    hr.level = "fuzzy"
    hr.similarity = sim
    hr.found_line = first + 1
    hr.end_line = last + 1
    hr.by_line_hint = multi
    hr.respelled = list(respelled)
    if hint_line is not None:
        hr.offset = first - (hint_line - 1)


# --- fuzzy: whole lines --------------------------------------------------------------------------------

MAX_WINDOW_SLACK_LINES = 60  # longer old sides are compared line by line only (no +-1 windows)


def _check_line_match(lm, pn: list[str], ft: Z.FuzzyText, opts: Options) -> None:
    maps = []
    ok = True
    for i, j in enumerate(lm.mapping):
        if j is None:
            ok = ok and _gap_ok(pn[i])
            continue
        pr = Z.typo_pairs(pn[i], ft.norm[j])
        if pr is None:
            ok = False
            lm.numbers_differ = lm.numbers_differ or Z.numbers_differ(pn[i], ft.norm[j])
        else:
            maps.append(pr)
    for j in lm.extra:
        ok = ok and _gap_ok(ft.norm[j])
    lm.valid = ok or not opts.fuzzy_typos_only
    lm.pairs = Z.merge_pairs(maps)


def _fuzzy_lines(state, hunk, hr, opts, budget, work, order, prev_offset) -> bool | None:
    doc = state.doc
    n = len(doc.lines)
    old = hunk.old_lines
    m = len(old)
    if not m or not n:
        return False
    if budget.fuzzy_left <= 0:
        return _fuzzy_cut(hr, "limit")
    ft = _fuzzy_text(state)
    pn = Z.normalize_lines(old, opts)
    if _nonspace("".join(pn)) < opts.fuzzy_min_chars:
        return False
    positional = hunk.kind == "hunk"
    sizes = [m] if positional or m > MAX_WINDOW_SLACK_LINES else [m, m - 1, m + 1]
    anchor_ends = None
    if hunk.anchors:
        for level in _levels(opts):
            anchor_ends = _anchor_ends(state, hunk.anchors, level, budget)
            if anchor_ends:
                break
        if not anchor_ends:
            return False
    floor_s = anchor_ends[0] if anchor_ends else 0
    at_eof = hunk.at_eof

    def allowed(s, w):
        return s >= floor_s and (not at_eof or s + w == n)

    thr, margin = opts.fuzzy_threshold, opts.fuzzy_margin
    anchor_lines = None
    if opts.fuzzy_typos_only:
        anchors = Z.digit_anchors(ft.text, "\n".join(pn))
        if anchors is not None:
            if not anchors:
                return False  # a number of the old side is nowhere in the file
            anchor_lines = sorted({ft.line_of(a) for a in anchors})
    hint = hunk.hint_line - 1 + prev_offset if hunk.hint_line is not None else None
    lenp = sum(len(x) for x in pn)
    p_hist = [Z.char_hist(x) for x in pn]
    p_lens = [len(x) for x in pn]
    cache: dict = {}
    found: dict = {}

    def search(level: float) -> str | None:
        """Evaluate windows that may reach ``level``; None, or why the search gave up."""
        windows = Z.line_windows(ft, pn, sizes, level, budget, allowed, anchor_lines)
        if windows is None:
            return "similar"
        best = None
        k = 0
        for win in windows:
            floor = level if best is None else max(level, best - margin)
            if win.ub < floor:
                break
            key = (win.s, win.w)
            if key not in found and m <= MAX_WINDOW_SLACK_LINES:
                # a cheap second bound: character counts, line by line
                lenw = sum(ft.lens[win.s:win.s + win.w])
                hb = Z.window_hist_bound(p_hist, p_lens, ft, win.s, win.w)
                budget.tick(1 + 2 * m)
                if 1 - max(hb, win.lb) / max(lenp, lenw, 1) < floor:
                    continue
            if k >= opts.fuzzy_budget or budget.fuzzy_left <= 0:
                return "similar" if k >= opts.fuzzy_budget else "limit"
            k += 1
            if key in found:
                lm = found[key]
            else:
                budget.fuzzy_left -= 1
                lenw = sum(ft.lens[win.s:win.s + win.w])
                cap = int((1 - floor) * max(lenp, lenw, 1)) + 1
                lm = Z.eval_line_window(pn, ft, win.s, win.w, positional, cache, budget, cap)
                if lm is None:
                    continue
                _check_line_match(lm, pn, ft, opts)
                found[key] = lm
            if lm.valid and lm.sim >= thr and (best is None or lm.sim > best):
                best = lm.sim
        return None

    why = search(thr)
    if why:
        return _fuzzy_cut(hr, why)
    best = max((c.sim for c in found.values() if c.valid and c.sim >= thr), default=None)
    if best is None:
        # None: whole lines this similar exist but are not typos of the old side; a span
        # search over the same text would only find them again
        return None if any(c.sim >= thr for c in found.values()) else False
    if best - margin < thr:
        # rivals may sit below the threshold: look again down to best - margin
        why = search(best - margin)
        if why:
            return _fuzzy_cut(hr, why)
    cands = list(found.values())
    dec = Z.decide(cands, thr, margin, hint, opts.hint_near, opts.hint_far, opts.allow_ambiguous, pick_by_hint,
                   prefer_w=m, anchor_ends=anchor_ends)
    if dec.status == "none":
        return False
    if dec.status == "ambiguous":
        _fuzzy_ambiguous(hr, dec.group)
        return True
    lm = dec.best
    pairs_fp = [(doc.lines[j], old[i]) for i, j in enumerate(lm.mapping) if j is not None]
    mapper = _indent_mapper([a for a, _ in pairs_fp], [b for _, b in pairs_fp]) if opts.reindent else (lambda t: t)
    if mapper is None:
        hr.status = "indent-mismatch"
        hr.found_line = lm.s + 1
        return True
    respelled: list = []

    def fix(t: str) -> str:
        t2, used = Z.respell(t, lm.pairs)
        for u in used:
            if u not in respelled:
                respelled.append(u)
        t3 = mapper(t2)
        if t3 != t2 and t2[:1].isspace():
            hr.reindented = True
        return t3

    try:
        items = _fuzzy_items(doc, hunk.ops, lm, fix)
    except _IndentUnknown:
        hr.status = "indent-mismatch"
        hr.found_line = lm.s + 1
        return True
    end = lm.s + lm.w
    work.edits.append(LineEdit(lm.s, end, items, [hr], _nl_change(hunk) if positional else None, order))
    js = [j for j in lm.mapping if j is not None]
    _fuzzy_applied(hr, js[0], js[-1], lm.sim, hunk.hint_line, len(dec.group) > 1, respelled)
    return True


def _fuzzy_items(doc: Doc, ops, lm, fix) -> list[tuple[str, str | None]]:
    """New lines for a fuzzy window, following the line alignment.

    Context lines keep the file's own text; a context line that is not in the file is not
    written; a file line the old side does not mention is kept; removed lines go; added
    lines take the file's spelling of words the old side misspelled, and its indentation.
    """
    items: list[tuple[str, str | None]] = []
    ptr = lm.s
    end = lm.s + lm.w
    i = 0
    pending: str | None = None

    def keep_until(j):
        nonlocal ptr
        while ptr < j:
            items.append((doc.lines[ptr], doc.eols[ptr]))
            ptr += 1

    for tag, t in ops:
        if tag == " ":
            j = lm.mapping[i]
            i += 1
            if j is None:
                continue
            keep_until(j)
            items.append((doc.lines[j], doc.eols[j]))
            ptr = j + 1
            pending = None
        elif tag == "-":
            j = lm.mapping[i]
            i += 1
            if j is None:
                continue
            keep_until(j)
            pending = doc.eols[j]
            ptr = j + 1
        else:
            items.append((fix(t), pending))
    keep_until(end)
    return items


# --- fuzzy: text spans (fragments of lines) ------------------------------------------------------------


def _span_candidate(ft: Z.FuzzyText, opts: Options, pn: str, p_norm_lines: list[str], li, cs, lj, ce,
                    tail_nl: bool, budget) -> Z.SpanMatch:
    raw = ft.raw

    def score(cs_, ce_):
        sub = Z.raw_text(ft, li, cs_, lj, ce_)
        sn = "\n".join(Z.normalize_lines(sub.split("\n"), opts))
        budget.tick(1 + (len(pn) + len(sn)) // 32)
        return 1 - Z.lev(pn, sn) / max(len(pn), len(sn), 1), sn

    best_v = None
    # the alignment may have traded an edge punctuation mark for a neighbouring letter:
    # try moving each edge over up to two non-space, non-word characters
    starts = [cs]
    for k in (1, 2):
        c = cs - k
        if c >= 0 and not raw[li][c].isspace() and not Z._is_word(raw[li][c]):
            starts.append(c)
        else:
            break
    ends = [ce]
    if not tail_nl:
        for k in (1, 2):
            c = ce + k
            if c <= len(raw[lj]) and not raw[lj][c - 1].isspace() and not Z._is_word(raw[lj][c - 1]):
                ends.append(c)
            else:
                break
    if li != lj and len(p_norm_lines) == lj - li + 1:
        # other numbers on some line: certainly another text, no need to measure it
        sn0 = Z.normalize_lines(Z.raw_text(ft, li, cs, lj, ce).split("\n"), opts)
        if any(Z.numbers_differ(x, y) for x, y in zip(p_norm_lines, sn0)):
            sm = Z.SpanMatch(li, cs, lj, ce, 0.0, ft.raw_starts[li] + cs, ft.raw_starts[lj] + ce)
            sm.valid = False
            sm.numbers_differ = True
            return sm
    first_p, last_p = pn[:1], pn[-1:]
    if li != lj and len(p_norm_lines) == lj - li + 1 and len(starts) * len(ends) > 1:
        # the edges only change the first and the last line: choose each on its own line
        def edge(c0, c1, k):
            seg = raw[li][c0:] if k == 0 else raw[lj][:c1]
            sn_ = Z.normalize_lines([seg], opts)[0]
            pl = p_norm_lines[0] if k == 0 else p_norm_lines[-1]
            ch = (sn_[:1] == first_p) if k == 0 else (sn_[-1:] == last_p)
            return (-Z.lev(pl, sn_), ch, -len(seg))
        starts = [max(starts, key=lambda c: edge(c, 0, 0))]
        ends = [max(ends, key=lambda c: edge(0, c, 1))]
    for c0 in starts:
        for c1 in ends:
            sim, sn = score(c0, c1)
            edges = (sn[:1] == first_p) + (sn[-1:] == last_p)
            key = (round(sim, 9), edges, -(c1 - c0))
            if best_v is None or key > best_v[0]:
                best_v = (key, c0, c1, sim, sn)
    _, cs, ce, sim, sn = best_v
    a = ft.raw_starts[li] + cs
    b = ft.raw_starts[lj] + ce
    sm = Z.SpanMatch(li, cs, lj, ce, sim, a, b)
    s_norm_lines = sn.split("\n")
    if len(s_norm_lines) != len(p_norm_lines):
        sm.valid = False  # a different line structure: no line-by-line correspondence
        return sm
    maps = []
    ok = True
    for x, y in zip(p_norm_lines, s_norm_lines):
        pr = Z.typo_pairs(x, y)
        if pr is None:
            ok = False
            sm.numbers_differ = sm.numbers_differ or Z.numbers_differ(x, y)
        else:
            maps.append(pr)
    sm.valid = ok or not opts.fuzzy_typos_only
    sm.pairs = Z.merge_pairs(maps)
    return sm


def _fuzzy_span(state, old: str, new: str, hr, opts, budget, work, hint_line) -> bool:
    doc = state.doc
    if not doc.lines:
        return False
    # newlines the old and new side share at the edges are not part of the change
    while old.startswith("\n") and new.startswith("\n"):
        old, new = old[1:], new[1:]
    if old.startswith("\n") or not old.strip():
        return False
    tail_nl = old.endswith("\n")
    if tail_nl:
        if not new.endswith("\n"):
            return False  # the change joins lines: too much to guess approximately
        old, new = old[:-1], new[:-1]
        while old.endswith("\n") and new.endswith("\n"):
            old, new = old[:-1], new[:-1]
        if old.endswith("\n"):
            return False
    p_lines = old.split("\n")
    p_norm_lines = Z.normalize_lines(p_lines, opts)
    pn = "\n".join(p_norm_lines)
    if _nonspace(pn) < opts.fuzzy_min_chars:
        return False
    thr, margin = opts.fuzzy_threshold, opts.fuzzy_margin
    if int((1 - thr) / thr * len(pn)) < 1:
        return False
    if budget.fuzzy_left <= 0:
        return _fuzzy_cut(hr, "limit")
    ft = _fuzzy_text(state)
    anchors = Z.digit_anchors(ft.text, pn) if opts.fuzzy_typos_only else None
    if anchors is not None and not anchors:
        return False  # a number of the old side is nowhere in the file
    found: dict = {}
    by_lines = len(p_norm_lines) >= 3

    def search(level: float) -> str | None:
        """Evaluate the pieces that may hold a candidate reaching ``level``."""
        maxd = max(1, int((1 - level) / level * len(pn)))
        intervals = Z.text_intervals(ft, pn, maxd, budget, anchors)
        if intervals is None:
            return "similar"
        best = None
        for k, iv in enumerate(intervals):
            floor = level if best is None else max(level, best - margin)
            if iv.ub < floor:
                break
            if k >= opts.fuzzy_budget or budget.fuzzy_left <= 0:
                return "similar" if k >= opts.fuzzy_budget else "limit"
            budget.fuzzy_left -= 1
            lo = max(0, iv.a - maxd)
            hi = min(len(ft.text), iv.b + maxd)
            budget.tick(1 + (hi - lo) * (1 + len(pn) // 64) // 4)
            for a, b, _ in Z.approx_occurrences(pn, ft.text[lo:hi], maxd, starts=not by_lines):
                if by_lines:
                    # several lines: the occurrence spans as many lines as the old side
                    lj_ = ft.line_of(lo + b - 1)
                    li_ = lj_ - (len(p_norm_lines) - 1)
                    if li_ < 0:
                        continue
                    r = Z.to_raw_span(ft, ft.starts[li_] + Z.suffix_start(ft.norm[li_], p_norm_lines[0]), lo + b)
                else:
                    r = Z.to_raw_span(ft, lo + a, lo + b)
                if r is None:
                    continue
                li, cs, lj, ce = r
                if tail_nl:
                    ce = len(ft.raw[lj])
                key = (li, cs, lj, ce)
                if key in found:
                    sm = found[key]
                else:
                    sm = _span_candidate(ft, opts, pn, p_norm_lines, li, cs, lj, ce, tail_nl, budget)
                    found[key] = sm
                if sm.valid and sm.sim >= thr and (best is None or sm.sim > best):
                    best = sm.sim
        return None

    why = search(thr)
    if why:
        return _fuzzy_cut(hr, why)
    best = max((c.sim for c in found.values() if c.valid and c.sim >= thr), default=None)
    if best is None:
        return False
    if best - margin < thr:
        why = search(best - margin)  # rivals may sit below the threshold
        if why:
            return _fuzzy_cut(hr, why)
    cands = [c for c in found.values() if c.sim >= best - margin]
    hint = hint_line - 1 if hint_line is not None else None
    dec = Z.decide(cands, thr, margin, hint, opts.hint_near, opts.hint_far, opts.allow_ambiguous, pick_by_hint)
    if dec.status == "none":
        return False
    if dec.status == "ambiguous":
        _fuzzy_ambiguous(hr, dec.group)
        return True
    sm = dec.best
    whole_first = sm.cs == 0
    s_lines = Z.raw_text(ft, sm.li, sm.cs, sm.lj, sm.ce).split("\n")
    n_lines = new.split("\n")
    idx = [k for k in range(len(p_lines)) if k > 0 or whole_first]
    mapper = _indent_mapper([s_lines[k] for k in idx], [p_lines[k] for k in idx]) if (idx and opts.reindent) \
        else (lambda t: t)
    if mapper is None:
        hr.status = "indent-mismatch"
        hr.found_line = sm.li + 1
        return True
    respelled: list = []
    out: list[str] = []
    pi = 0
    try:
        # keep the file's own text on lines the edit leaves unchanged; added lines take the
        # file's spelling of misspelled words and the file's indentation
        for tag, t in build_ops(p_lines, n_lines):
            if tag == " ":
                out.append(s_lines[pi])
                pi += 1
            elif tag == "-":
                pi += 1
            else:
                t2, used = Z.respell(t, sm.pairs)
                for u in used:
                    if u not in respelled:
                        respelled.append(u)
                if out or whole_first:
                    t3 = mapper(t2)
                    if t3 != t2 and t2[:1].isspace():
                        hr.reindented = True
                    t2 = t3
                out.append(t2)
    except _IndentUnknown:
        hr.status = "indent-mismatch"
        hr.found_line = sm.li + 1
        return True
    text = "\n".join(out)
    end_li, end_ce = sm.lj, sm.ce
    if tail_nl and (sm.lj + 1 < len(doc.lines) or doc.eols[-1]):
        end_li, end_ce = sm.lj + 1, 0  # consume the line break, as the old side did
        text += "\n"
    work.spans.append(SpanEdit(Span(sm.li, sm.cs, end_li, end_ce, None, whole_first), text, hr))
    _fuzzy_applied(hr, sm.li, sm.lj, sm.sim, hint_line, len(dec.group) > 1, respelled)
    hr.replacements = 1
    return True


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
    hint = hunk.hint_line
    many = hunk.replace_all or hunk.expected is not None
    if _span_strict(state, old, new, hr, opts, budget, work, hunk.replace_all, hunk.expected, hint):
        return
    unesc = None
    if _soft(opts, "unescape") and _unescape_applies(state, old):
        unesc = (_unescape(old), _unescape(new))
        if opts.strip_line_labels:
            hp = Hunk(index=hunk.index, ops=[], kind="pair", old_text=unesc[0], new_text=unesc[1])
            if _strip_line_labels(state, hp, budget):
                unesc = (hp.old_text, hp.new_text)
                hr.labels_removed = True
                if hint is None:
                    hint = hp.hint_line
        st = _span_strict(state, unesc[0], unesc[1], hr, opts, budget, work, hunk.replace_all, hunk.expected, hint)
        if st == "applied":
            hr.level = "unescape"
        if st:
            return
    if _applied_span(state, new, hr, opts, budget):
        return
    if unesc and _applied_span(state, unesc[1], hr, opts, budget):
        return
    if not many and _soft(opts, "fuzzy") and _enter_fuzzy(budget, hr):
        src = unesc or (old, new)
        if _fuzzy_span(state, src[0], src[1], hr, opts, budget, work, hint):
            return
    hr.status = "not-found"
    hr.candidate = nearest(state, old.split("\n"), budget)


def _cuts_word(state: FileState, sp: Span) -> bool:
    """A partial edge of the match splits a word ("esult" inside "result")."""
    lines = state.doc.lines
    if sp.cs > 0:
        line = lines[sp.li]
        if sp.cs < len(line) and _is_word(line[sp.cs - 1]) and _is_word(line[sp.cs]):
            return True
    if sp.lj < len(lines):
        line = lines[sp.lj]
        if 0 < sp.ce < len(line) and _is_word(line[sp.ce - 1]) and _is_word(line[sp.ce]):
            return True
    return False


def _span_strict(state: FileState, old: str, new: str, hr: HunkResult, opts: Options, budget: Budget,
                 work: FileWork, replace_all: bool = False, expected: int | None = None,
                 hint: int | None = None, whole_words: str = "soft") -> str | None:
    """Substring match at the strict levels. Return the decided status, or None if not found.

    ``whole_words``: "always" — a partial edge must not split a word (SEARCH blocks, which
    are written as whole lines); "soft" — only at the tolerant levels (str_replace keeps any
    exact substring, as the str_replace tools do).
    """
    lim = opts.limits
    for level in _levels(opts):
        spans, count = find_span(state, old, level, budget)
        if count and (whole_words == "always" or level != "exact"):
            spans = [sp for sp in spans if not _cuts_word(state, sp)]
            count = len(spans)
        if count == 0:
            continue
        if replace_all or expected is not None:
            chosen = _non_overlapping(spans)
            if expected is not None and len(chosen) != expected:
                hr.status = "count-mismatch"
                hr.match_count = len(chosen)
                hr.matches = sorted({s.li + 1 for s in chosen})[: lim.max_matches]
                hr.notes = [str(expected)]
                return hr.status
        elif count == 1:
            chosen = spans
        else:
            k = pick_by_hint([s.li for s in spans], hint - 1, opts.hint_near, opts.hint_far) if hint else None
            if k is None and opts.allow_ambiguous:
                k = 0
            if k is None:
                hr.status = "ambiguous"
                hr.match_count = count
                hr.matches = sorted(s.li + 1 for s in spans)[: lim.max_matches]
                hr.level = level
                return hr.status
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
        return hr.status
    return None


def _applied_span(state: FileState, new: str, hr: HunkResult, opts: Options, budget: Budget) -> bool:
    """The new text is in the file exactly once (as a whole word run): already applied."""
    if not new or not new.strip():
        return False
    for level in _levels(opts):
        spans, count = find_span(state, new, level, budget, 2)
        if count == 1 and _bounded(state, spans[0], new):
            hr.status = "already-applied"
            hr.found_line = spans[0].li + 1
            hr.level = level
            return True
        if count > 1:
            return False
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
