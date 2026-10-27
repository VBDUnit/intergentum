# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Bytes <-> lines: encodings, BOM, per-line endings, comparison normalizations."""

from __future__ import annotations

import codecs
import re
from dataclasses import dataclass, field

from ._types import LEVEL_INDEX, Options

BOMS = (
    (codecs.BOM_UTF32_LE, None),  # refused (UTF-32 is out of 0.1.0); checked before UTF-16 LE
    (codecs.BOM_UTF32_BE, None),
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)


class TextError(Exception):
    """A file cannot be decoded or encoded. ``code`` is a stable short name."""

    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code = code
        self.text = text


@dataclass
class Doc:
    """A text file as lines without endings plus each line's own ending."""

    lines: list[str] = field(default_factory=list)
    eols: list[str] = field(default_factory=list)
    encoding: str = "utf-8"
    encoding_source: str = "utf8"
    bom: bytes = b""

    def copy(self) -> "Doc":
        return Doc(list(self.lines), list(self.eols), self.encoding, self.encoding_source, self.bom)

    @property
    def eol_style(self) -> str:
        kinds = {e for e in self.eols if e}
        if not kinds:
            return "none"
        if len(kinds) > 1:
            return "mixed"
        return {"\n": "lf", "\r\n": "crlf", "\r": "cr"}[kinds.pop()]

    def dominant_eol(self, default: str = "\n") -> str:
        counts: dict[str, int] = {}
        for e in self.eols:
            if e:
                counts[e] = counts.get(e, 0) + 1
        if not counts:
            return default
        return max(counts.items(), key=lambda kv: kv[1])[0]


def _norm_codec(name: str) -> str:
    try:
        return codecs.lookup(name).name
    except LookupError:
        raise TextError("bad-encoding", f'unknown encoding "{name}"')


def detect(data: bytes, opts: Options) -> tuple[str, str, bytes]:
    """Return (encoding, source, bom). Raises TextError when nothing fits."""
    if opts.encoding:
        enc = _norm_codec(opts.encoding)
        bom = b""
        # A BOM matching the forced encoding is kept as a BOM.
        if enc == "utf-8" and data.startswith(codecs.BOM_UTF8):
            bom = codecs.BOM_UTF8
        elif enc in ("utf-16-le", "utf-16") and data.startswith(codecs.BOM_UTF16_LE):
            enc, bom = "utf-16-le", codecs.BOM_UTF16_LE
        elif enc in ("utf-16-be", "utf-16") and data.startswith(codecs.BOM_UTF16_BE):
            enc, bom = "utf-16-be", codecs.BOM_UTF16_BE
        elif enc == "utf-16":
            enc = "utf-16-le"  # no BOM: little-endian, the common case
        return enc, "param", bom
    for b, name in BOMS:
        if data.startswith(b):
            if name is None:
                raise TextError("bad-encoding", "UTF-32 files are not supported; pass the encoding")
            return _norm_codec(name), "bom", b
    try:
        data.decode("utf-8")
        return "utf-8", "utf8", b""
    except UnicodeDecodeError:
        pass
    if _mostly_utf8(data):
        # valid UTF-8 text with a few stray bytes: keep UTF-8, stray bytes round-trip unchanged
        return "utf-8", "utf8-damaged", b""
    for name in opts.fallback_encodings:
        enc = _norm_codec(name)
        try:
            data.decode(enc)
            return enc, "fallback", b""
        except UnicodeDecodeError:
            continue
    tried = ", ".join(("utf-8",) + tuple(opts.fallback_encodings))
    raise TextError("bad-encoding", f"cannot decode the file as {tried}; pass the encoding")


def _mostly_utf8(data: bytes) -> bool:
    """Real multi-byte UTF-8 characters clearly outnumber invalid bytes.

    Text in a single-byte Cyrillic code page decodes as UTF-8 with almost every non-ASCII
    byte invalid and next to no valid multi-byte characters, so it never passes.
    """
    text = data.decode("utf-8", "surrogateescape")
    bad = sum(1 for ch in text if "\udc80" <= ch <= "\udcff")
    good = sum(1 for ch in text if ord(ch) > 0x7F and not ("\udc80" <= ch <= "\udcff"))
    return good >= 4 and good >= 3 * bad


_EOL_RE = re.compile(r"\r\n|\n|\r")


def split_lines(text: str) -> tuple[list[str], list[str]]:
    lines: list[str] = []
    eols: list[str] = []
    pos = 0
    for m in _EOL_RE.finditer(text):
        lines.append(text[pos:m.start()])
        eols.append(m.group())
        pos = m.end()
    if pos < len(text):
        lines.append(text[pos:])
        eols.append("")
    return lines, eols


def decode(data: bytes, opts: Options) -> Doc:
    enc, source, bom = detect(data, opts)
    body = data[len(bom):]
    errors = "surrogateescape" if enc == "utf-8" else "strict"
    try:
        text = body.decode(enc, errors)
    except UnicodeDecodeError as e:
        raise TextError("bad-encoding", f"cannot decode the file as {enc} (byte {e.start}); pass the right encoding")
    lines, eols = split_lines(text)
    return Doc(lines, eols, enc, source, bom)


def check_encodable(doc: Doc, line_numbers: list[int]) -> None:
    """Raise TextError for the first listed line that cannot be written."""
    errors = "surrogateescape" if doc.encoding == "utf-8" else "strict"
    for i in line_numbers:
        line = doc.lines[i]
        try:
            line.encode(doc.encoding, errors)
        except UnicodeEncodeError as e:
            ch = line[e.start]
            raise TextError(
                "unencodable",
                f'line {i + 1}: character "{ch}" (U+{ord(ch):04X}) cannot be written in {doc.encoding}',
            )


def encode(doc: Doc) -> bytes:
    errors = "surrogateescape" if doc.encoding == "utf-8" else "strict"
    parts = []
    for line, eol in zip(doc.lines, doc.eols):
        parts.append(line)
        parts.append(eol)
    try:
        return doc.bom + "".join(parts).encode(doc.encoding, errors)
    except UnicodeEncodeError as e:  # pragma: no cover - check_encodable runs first
        raise TextError("unencodable", f"cannot write the file in {doc.encoding}: {e.reason}")


# --- comparison normalizations ---------------------------------------------

_QUOTES = {c: "'" for c in "‘’‚‛′ʼ"}
_QUOTES.update({c: '"' for c in "“”„‟″«»"})
_DASHES = {c: "-" for c in "‐‑‒–—―−"}
_SPACES = {c: " " for c in "            　"}
_YO = {"ё": "е", "Ё": "Е"}


def fold_table(opts: Options) -> dict[int, str]:
    table: dict[str, str] = {}
    if opts.fold_quotes:
        table.update(_QUOTES)
    if opts.fold_dashes:
        table.update(_DASHES)
    if opts.fold_spaces:
        table.update(_SPACES)
    if opts.fold_yo:
        table.update(_YO)
    if opts.fold_ellipsis:
        table["…"] = "..."
    return str.maketrans(table)


_WS_RUN = re.compile(r"\s+")


class Normalizer:
    """Line normalization for one level, cached per (level, opts)."""

    def __init__(self, level: str, opts: Options):
        self.level = level
        self.k = LEVEL_INDEX[level]
        self.table = fold_table(opts) if self.k >= LEVEL_INDEX["unicode"] else None
        self.max_chars = opts.limits.max_fuzzy_line_chars

    def __call__(self, line: str) -> str:
        k = self.k
        if k == 0:
            return line
        if len(line) > self.max_chars:
            return "\x00exact:" + line  # long lines compare only exactly
        if self.table is not None:
            line = line.translate(self.table)
        if k >= 3:
            return _WS_RUN.sub(" ", line).strip()
        if k >= 2:
            return line.strip()
        return line.rstrip()


# --- substring normalization with a position map (str_replace, partial lines) ---


def norm_with_map(s: str, level: str, opts: Options) -> tuple[str, list[int]]:
    """Normalize ``s`` for substring search and map each output char to a source index.

    Within a line: L1/L2 drop trailing whitespace, L2+ drop leading whitespace,
    L3+ collapse whitespace runs, L4 folds typography. The map has one entry per
    output char plus a final entry for the end position.
    """
    k = LEVEL_INDEX[level]
    table = fold_table(opts) if k >= LEVEL_INDEX["unicode"] else None
    out: list[str] = []
    idx: list[int] = []
    n = len(s)
    if k == 0:
        return s, list(range(n + 1))
    # strip edges
    start, end = 0, n
    while end > start and s[end - 1].isspace():
        end -= 1
    if k >= 2:
        while start < end and s[start].isspace():
            start += 1
    i = start
    while i < end:
        ch = s[i]
        if k >= 3 and ch.isspace():
            j = i
            while j < end and s[j].isspace():
                j += 1
            out.append(" ")
            idx.append(i)
            i = j
            continue
        if table is not None:
            rep = ch.translate(table)
            for c in rep:
                out.append(c)
                idx.append(i)
        else:
            out.append(ch)
            idx.append(i)
        i += 1
    idx.append(end)
    return "".join(out), idx
