# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Format detection and dispatch to the format parsers."""

from __future__ import annotations

from ._parse_codex import looks_codex, parse_codex
from ._parse_sr import looks_sr, parse_sr
from ._parse_unified import looks_unified, parse_unified
from ._types import Limits, Note, Patch

FORMATS = ("unified", "git", "codex", "search-replace")


def parse(text: str, format: str | None = None, *, path: str | None = None, strip: int | None = None,
          limits: Limits | None = None) -> Patch:
    """Parse an edit description into a :class:`Patch`.

    ``format``: None (detect), "unified"/"git", "codex" or "search-replace".
    ``path``: default file for blocks/hunks that name no file (apply_diff passes it).
    ``strip``: like ``patch -pN``; None strips a/ b/ when both paths carry them.
    """
    limits = limits or Limits()
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8", "replace")
    if len(text) > limits.max_patch_chars:
        p = Patch(format="unknown")
        p.errors.append(Note("too-large", f"the patch is too large ({len(text)} > {limits.max_patch_chars} characters)"))
        return p
    if text.startswith("﻿"):
        text = text[1:]
    ends_nl = text.endswith("\n") or text.endswith("\r")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    crlf = any(s.endswith("\r") for s in lines)
    lines = [s[:-1] if s.endswith("\r") else s for s in lines]
    fmt = format
    if fmt is None:
        if looks_codex(lines):
            fmt = "codex"
        elif looks_sr(lines):
            fmt = "search-replace"
        elif looks_unified(lines):
            fmt = "unified"
        else:
            p = Patch(format="unknown")
            p.errors.append(Note(
                "malformed",
                "no edit found: expected a unified diff, a '*** Begin Patch' envelope or SEARCH/REPLACE blocks"))
            return p
    if fmt == "git":
        fmt = "unified"
    if fmt not in ("unified", "codex", "search-replace"):
        raise ValueError(f"unknown format {format!r}; expected one of {FORMATS}")
    patch = Patch(format=fmt)
    if crlf:
        patch.warnings.append(Note("crlf-patch", "carriage returns in the patch text were ignored"))
    if fmt == "codex":
        if not looks_codex(lines):
            patch.errors.append(Note("malformed", "'*** Begin Patch' not found"))
            return patch
        parse_codex(lines, patch)
    elif fmt == "search-replace":
        parse_sr(lines, path, patch)
    else:
        parse_unified(lines, strip, path, patch, ends_nl)
        if not patch.files and not patch.errors:
            patch.errors.append(Note("malformed", "no file changes found in the diff"))
        if any(op.format == "git" for op in patch.files):
            patch.format = "git"
    return patch
