# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Data structures shared by all layers. No behaviour here except small helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

# --- tolerance levels -------------------------------------------------------

# Strict levels compare normalized lines; "unescape" and "fuzzy" are the soft stages above them.
STRICT_LEVELS = ("exact", "trailing-ws", "indent", "inner-ws", "unicode")
LEVELS = STRICT_LEVELS + ("unescape", "fuzzy")
LEVEL_INDEX = {name: i for i, name in enumerate(LEVELS)}

LEVEL_TEXT = {
    "exact": "",
    "trailing-ws": "matched ignoring trailing spaces",
    "indent": "matched ignoring indentation",
    "inner-ws": "matched ignoring extra spaces",
    "unicode": "matched ignoring quotes, dashes and similar characters",
    "unescape": "matched after removing extra escaping",
    "fuzzy": "approximate match",
}


@dataclass(frozen=True)
class Limits:
    max_patch_chars: int = 4 * 1024 * 1024
    max_file_bytes: int = 32 * 1024 * 1024
    max_files: int = 256
    max_hunks_per_file: int = 1000
    max_hunks_total: int = 5000
    max_hunk_lines: int = 5000
    max_fuzzy_line_chars: int = 1024 * 1024
    max_matches: int = 50
    max_comparisons: int = 20_000_000
    max_fuzzy_windows: int = 60_000  # fuzzy candidates evaluated in one call, all changes together
    max_fuzzy_changes: int = 16  # changes in one call that may go to the fuzzy level


@dataclass(frozen=True)
class Options:
    """Call parameters. Use :func:`make_options` to start from a mode."""

    mode: str = "careful"
    max_level: str = "fuzzy"
    max_fuzz: int = 0
    hint_near: int = 5
    hint_far: int = 20
    reindent: bool = True
    atomic: bool = True
    allow_ambiguous: bool = False
    encoding: str | None = None
    fallback_encodings: tuple[str, ...] = ("cp1251",)
    strip: int | None = None
    fold_quotes: bool = True
    fold_dashes: bool = True
    fold_yo: bool = True
    fold_ellipsis: bool = True
    fold_spaces: bool = True
    strip_line_labels: bool = True
    fuzzy_threshold: float = 0.85
    fuzzy_margin: float = 0.05
    fuzzy_budget: int = 1500
    fuzzy_min_chars: int = 8
    fuzzy_typos_only: bool = True
    new_file_encoding: str = "utf-8"
    new_file_eol: str = "\n"
    limits: Limits = field(default_factory=Limits)

    def __post_init__(self):
        if self.max_level not in LEVEL_INDEX:
            raise ValueError(f"unknown max_level {self.max_level!r}; expected one of {LEVELS}")
        if self.max_fuzz < 0:
            raise ValueError("max_fuzz must be >= 0")
        if self.hint_near < 0 or self.hint_far < self.hint_near:
            raise ValueError("need 0 <= hint_near <= hint_far")
        if not 0.5 <= self.fuzzy_threshold <= 1.0:
            raise ValueError("fuzzy_threshold must be between 0.5 and 1.0")
        if not 0.0 <= self.fuzzy_margin <= 0.5:
            raise ValueError("fuzzy_margin must be between 0.0 and 0.5")
        if self.fuzzy_budget < 1 or self.fuzzy_min_chars < 1:
            raise ValueError("fuzzy_budget and fuzzy_min_chars must be >= 1")


MODES = {
    # Default for model-facing tools.
    "careful": dict(max_level="fuzzy", max_fuzz=0),
    # GNU patch compatible tolerance (fuzz 2), still refuses ambiguous matches.
    "compat": dict(max_level="fuzzy", max_fuzz=2),
}


def make_options(mode: str = "careful", **overrides) -> Options:
    """Options for a named mode with explicit overrides on top."""
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}; expected one of {tuple(MODES)}")
    params = dict(MODES[mode])
    params.update(overrides)
    return Options(mode=mode, **params)


# --- parsed representation --------------------------------------------------


@dataclass
class Note:
    code: str
    text: str
    line: int | None = None  # line in the patch text, 1-based


@dataclass
class Hunk:
    """One unit of change.

    ``ops`` is a list of (tag, text) with tag in ' ', '-', '+'.  For whole-block
    formats (SEARCH/REPLACE, str_replace) ``ops`` is built from a line diff of the
    two sides so that unchanged lines keep the file's own bytes.
    """

    index: int
    ops: list[tuple[str, str]]
    hint_line: int | None = None  # 1-based line of the first old line, if known
    end_hint: int | None = None
    old_start: int | None = None  # header numbers (unified)
    old_len: int | None = None
    new_start: int | None = None
    new_len: int | None = None
    anchors: tuple[str, ...] = ()  # Codex @@ lines
    at_eof: bool = False
    no_newline_old: bool = False
    no_newline_new: bool = False
    source_line: int | None = None
    kind: str = "hunk"  # 'hunk' | 'block' | 'pair' | 'insert'
    # SEARCH/REPLACE with several possible "=======" dividers: alternatives
    # (each an ops list); resolved against the file.
    alternatives: list[list[tuple[str, str]]] = field(default_factory=list)
    alt_lines: list[int] = field(default_factory=list)
    alt_divs: list[str] = field(default_factory=list)
    # str_replace specifics
    old_text: str | None = None
    new_text: str | None = None
    replace_all: bool = False
    expected: int | None = None
    # insert specifics
    after_line: int | None = None

    @property
    def old_lines(self) -> list[str]:
        return [t for tag, t in self.ops if tag != "+"]

    @property
    def new_lines(self) -> list[str]:
        return [t for tag, t in self.ops if tag != "-"]

    @property
    def preview(self) -> str:
        for line in self.old_lines or self.new_lines:
            if line.strip():
                return line.strip()[:60]
        return ""


@dataclass
class FileOp:
    kind: str  # update | create | delete | rename | copy | mode
    path: str
    new_path: str | None = None
    hunks: list[Hunk] = field(default_factory=list)
    path_flags: tuple[str, ...] = ()
    new_path_flags: tuple[str, ...] = ()
    old_mode: str | None = None
    new_mode: str | None = None
    binary: bool = False
    source_line: int | None = None
    format: str = ""

    @property
    def target(self) -> str:
        return self.new_path or self.path


@dataclass
class Patch:
    format: str
    files: list[FileOp] = field(default_factory=list)
    warnings: list[Note] = field(default_factory=list)
    errors: list[Note] = field(default_factory=list)

    def paths(self) -> list[str]:
        """Every path the caller must provide (bytes or None) to check/apply."""
        seen: list[str] = []
        for op in self.files:
            for p in (op.path, op.new_path):
                if p and p not in seen:
                    seen.append(p)
        return seen


# --- results ------------------------------------------------------------------


@dataclass
class Candidate:
    line: int  # 1-based
    similarity: float
    diff: list[str]


@dataclass
class HunkResult:
    index: int
    status: str  # applied | already-applied | not-found | ambiguous | overlap | ...
    preview: str = ""
    hint_line: int | None = None
    found_line: int | None = None  # 1-based in old file
    new_line: int | None = None  # 1-based in new file
    end_line: int | None = None
    offset: int | None = None
    level: str | None = None
    fuzz: int = 0
    by_line_hint: bool = False
    reindented: bool = False
    matches: list[int] = field(default_factory=list)
    match_count: int = 0
    candidate: Candidate | None = None
    overlaps_with: int | None = None
    message: str = ""
    replacements: int = 0
    kind: str = "hunk"
    notes: list[str] = field(default_factory=list)
    similarity: float | None = None  # fuzzy level: similarity of the matched text, 0..1
    fuzzy_candidates: list[tuple[int, float]] = field(default_factory=list)  # (line, similarity)
    labels_removed: bool = False
    fuzzy_cut: str | None = None  # why the fuzzy level gave up: "similar" (too many look-alikes) | "limit" (call budget)
    respelled: list[tuple[str, str]] = field(default_factory=list)  # misspelled word -> file spelling written instead

    @property
    def ok(self) -> bool:
        return self.status in ("applied", "already-applied")


@dataclass
class FilePlan:
    path: str
    kind: str
    new_path: str | None = None
    status: str = "ok"  # ok | already-applied | failed | skipped
    encoding: str | None = None
    encoding_source: str | None = None
    bom: bool = False
    eol: str | None = None
    hunks: list[HunkResult] = field(default_factory=list)
    message: str = ""
    error: str | None = None
    old_mode: str | None = None
    new_mode: str | None = None

    @property
    def ok(self) -> bool:
        return self.status in ("ok", "already-applied")


@dataclass
class Result:
    ok: bool
    status: str  # ok | failed | truncated | malformed | too-expensive | too-large
    files: list[FilePlan] = field(default_factory=list)
    outputs: dict[str, bytes | None] = field(default_factory=dict)
    rejects: dict[str, str] = field(default_factory=dict)
    message: str = ""
    warnings: list[Note] = field(default_factory=list)
    dry_run: bool = True
    patch: Patch | None = None


FilesMap = Mapping[str, "bytes | None"]

__all__ = [
    "LEVELS", "STRICT_LEVELS", "LEVEL_INDEX", "LEVEL_TEXT", "Limits", "Options", "MODES", "make_options",
    "Note", "Hunk", "FileOp", "Patch", "Candidate", "HunkResult", "FilePlan", "Result",
]
