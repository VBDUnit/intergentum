# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Model-facing texts. Short, English, developer-tool style; each says what to do next."""

from __future__ import annotations

from ._types import LEVEL_TEXT, FilePlan, HunkResult

UNIT = {"hunk": "hunk", "block": "block", "pair": "edit", "insert": "insert"}


def unit(hr: HunkResult) -> str:
    u = UNIT.get(hr.kind, "hunk")
    if hr.kind == "insert":
        return u
    return f"{u} {hr.index}"


def head(path: str, hr: HunkResult) -> str:
    preview = f' ("{hr.preview}")' if hr.preview else ""
    return f"{path}: {unit(hr)}{preview}"


def _lines(nums: list[int]) -> str:
    return ", ".join(str(x) for x in nums)


def hunk_message(path: str, hr: HunkResult) -> str:
    h = head(path, hr)
    s = hr.status
    if s == "applied":
        extra = []
        if hr.offset:
            extra.append(f"offset {hr.offset:+d}")
        if hr.level and hr.level != "exact":
            extra.append(LEVEL_TEXT[hr.level])
        if hr.fuzz:
            extra.append(f"ignoring {hr.fuzz} outer context line{'s' if hr.fuzz > 1 else ''} on each side")
        if hr.by_line_hint:
            extra.append("chosen by the line number among several matches")
        if hr.reindented:
            extra.append("indentation of new lines adjusted")
        where = f" at line {hr.found_line}" if hr.found_line else ""
        if hr.replacements > 1:
            where = f" ({hr.replacements} places)"
        return f"{h} applied{where}" + (f" ({', '.join(extra)})." if extra else ".")
    if s == "already-applied":
        return f"{h} is already applied (line {hr.found_line}). Nothing to do."
    if s == "not-found":
        out = [f"{h} not found."]
        c = hr.candidate
        if c is not None:
            pct = min(99, int(c.similarity * 100))  # 100% would claim the text was there
            out.append(f"Closest match at line {c.line} ({pct}% similar):")
            out.extend("  " + d for d in c.diff)
            out.append("Copy those lines from the file exactly and retry.")
        else:
            out.append("Nothing similar in the file. Read the file again and copy the lines exactly.")
        return "\n".join(out)
    if s == "ambiguous":
        more = f" (showing the first {len(hr.matches)})" if hr.match_count > len(hr.matches) else ""
        where = _lines(hr.matches)
        tail = "Add a neighbouring line to make it unique"
        if hr.kind == "pair":
            tail += ", or set replace_all"
        return f"{h} matches {hr.match_count} places: lines {where}{more}.\n{tail}."
    if s == "count-mismatch":
        return f"{h} expected {hr.notes[0] if hr.notes else '?'} matches, found {hr.match_count} (lines {_lines(hr.matches)})."
    if s == "overlap":
        return f"{h} overlaps {UNIT.get(hr.kind, 'hunk')} {hr.overlaps_with}. Merge them into one."
    if s == "no-change":
        return f"{h}: SEARCH and REPLACE are identical. Nothing to change."
    if s == "divider-ambiguous":
        return (f"{h}: lines {_lines(hr.matches)} all look like the \"=======\" divider and more than one split matches the file; "
                'escape the one that is part of the text as "\\=======".')
    if s == "divider-not-found":
        return (f"{h} not found with any of the \"=======\" lines {_lines(hr.matches)} as the divider. "
                'If one of them is part of the text, escape it as "\\=======".')
    if s == "context-not-found":
        return f"{h}: context line \"{hr.notes[0] if hr.notes else ''}\" not found. Copy it from the file exactly."
    if s == "out-of-range":
        return f"{h}: {hr.notes[0] if hr.notes else 'line is out of range'}."
    if s == "unencodable":
        return f"{path}: {hr.notes[0] if hr.notes else 'text cannot be written in the file encoding'}"
    if s == "placeholder":
        return (f"{h} contains a placeholder (\"{hr.notes[0] if hr.notes else '...'}\"). "
                "Placeholders are not supported: write out the full text.")
    if s == "too-expensive":
        return f"{h}: search is too expensive here. Add more distinctive lines."
    if s == "empty-search":
        return f"{h}: empty SEARCH on a non-empty file. Quote the lines to replace."
    return f"{h}: {s}."


def file_error(path: str, code: str, text: str = "") -> str:
    if code == "file-missing":
        return f"{path}: file not found. To create it, use an empty SEARCH or an Add File / new file section."
    if code == "file-exists":
        return f"{path}: file already exists. Edit it instead of creating it."
    if code == "binary":
        return f"{path}: binary patches are not supported."
    if code == "bad-encoding":
        return f"{path}: {text}. Nothing was applied."
    if code == "unencodable":
        return f"{path}: {text}."
    if code == "too-large":
        return f"{path}: {text}."
    return f"{path}: {text or code}."


def summary(files: list[FilePlan], ok: bool, atomic: bool, dry_run: bool) -> str:
    total = sum(len(f.hunks) for f in files)
    good = sum(1 for f in files for h in f.hunks if h.ok)
    lines = [f.message for f in files if f.message]
    if ok:
        return "\n".join(lines)
    if total > 1 and good:
        if atomic:
            lines.append(f"{good} of {total} changes would apply; the rest failed (see above). Nothing was written. "
                         "Resend only the failed ones, fixed.")
        else:
            lines.append(f"{good} of {total} changes applied. Resend only the failed ones, fixed.")
    elif atomic and not dry_run:
        lines.append("Nothing was written.")
    return "\n".join(lines)
