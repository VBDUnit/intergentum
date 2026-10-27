# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Path text from patches: unquoting, -pN stripping, suspicious-path flags.

Paths are never resolved here; the caller decides what a path means.
"""

from __future__ import annotations

import re

_C_ESCAPES = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v",
              "\\": "\\", '"': '"'}

_DATE_TAIL = re.compile(r"\s+\d{4}-\d\d-\d\d[ T]\d\d:\d\d(:\d\d(\.\d+)?)?(\s*[+-]\d{4})?\s*$")


def unquote_c(s: str) -> tuple[str, int]:
    """Parse a C-quoted string starting at s[0] == '"'. Return (value, chars consumed)."""
    out = bytearray()
    i = 1
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == '"':
            return out.decode("utf-8", "surrogateescape"), i + 1
        if ch == "\\" and i + 1 < n:
            nx = s[i + 1]
            if nx in "01234567":
                j = i + 1
                while j < n and j < i + 4 and s[j] in "01234567":
                    j += 1
                out.append(int(s[i + 1:j], 8) & 0xFF)
                i = j
                continue
            out.extend(_C_ESCAPES.get(nx, nx).encode("utf-8", "surrogateescape"))
            i += 2
            continue
        out.extend(ch.encode("utf-8", "surrogateescape"))
        i += 1
    raise ValueError("unterminated quoted path")


def header_path(rest: str) -> tuple[str, bool]:
    """Path from the text after '--- ' / '+++ ' / '*** Update File: '. Return (path, quoted)."""
    rest = rest.rstrip("\r\n")
    if rest.startswith('"'):
        try:
            value, _ = unquote_c(rest)
            return value, True
        except ValueError:
            pass
    if "\t" in rest:
        rest = rest.split("\t", 1)[0]
    rest = _DATE_TAIL.sub("", rest)
    return rest.strip(), False


def git_header_paths(rest: str) -> tuple[str | None, str | None]:
    """Paths from 'diff --git <a> <b>' (text after the prefix)."""
    rest = rest.strip()
    if rest.startswith('"'):
        try:
            a, used = unquote_c(rest)
        except ValueError:
            return None, None
        tail = rest[used:].strip()
        if tail.startswith('"'):
            try:
                b, _ = unquote_c(tail)
            except ValueError:
                return a, None
        else:
            b = tail
        return a, b
    # Unquoted: paths may contain spaces; git writes "a/X b/X". Prefer the split
    # where both halves name the same file after the prefixes.
    candidates = [m.start() for m in re.finditer(" ", rest)]
    for pos in candidates:
        a, b = rest[:pos], rest[pos + 1:]
        if _strip_one(a) == _strip_one(b):
            return a, b
    for pos in candidates:
        a, b = rest[:pos], rest[pos + 1:]
        if b.startswith("b/"):
            return a, b
    if candidates:
        pos = candidates[len(candidates) // 2]
        return rest[:pos], rest[pos + 1:]
    return rest, rest


def _strip_one(p: str) -> str:
    return p.split("/", 1)[1] if "/" in p else p


def strip_components(path: str, n: int) -> str:
    if n <= 0 or path == "/dev/null":
        return path
    parts = path.split("/")
    if len(parts) <= n:
        return parts[-1]
    return "/".join(parts[n:])


def auto_strip(old: str | None, new: str | None) -> int:
    """Strip a/ and b/ when both sides carry them (git style); otherwise nothing."""
    olds = old if old and old != "/dev/null" else None
    news = new if new and new != "/dev/null" else None
    if olds and news:
        return 1 if olds.startswith("a/") and news.startswith("b/") else 0
    if olds:
        return 1 if olds.startswith("a/") else 0
    if news:
        return 1 if news.startswith("b/") else 0
    return 0


def flags(path: str | None, quoted: bool = False) -> tuple[str, ...]:
    if path is None:
        return ()
    out = []
    if path == "/dev/null":
        return ("devnull",)
    if not path.strip():
        out.append("empty")
    if path.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", path) or path.startswith("~"):
        out.append("absolute")
    if any(part == ".." for part in re.split(r"[\\/]", path)):
        out.append("dotdot")
    if any(ord(c) < 32 or ord(c) == 127 for c in path):
        out.append("control-chars")
    if quoted:
        out.append("quoted")
    return tuple(out)
