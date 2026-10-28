# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Resolve (letter, math style) to the codepoint that actually holds the glyph.

Mathematical Alphanumeric Symbols (U+1D400 and up) looks like a set of tidy
26-letter runs, and iterating those runs is the obvious implementation. It is
also wrong: the block has holes at exactly the letters that already existed in
Letterlike Symbols (U+2100 and up), so a naive walk produces .notdef for the
most-used symbols in mathematics -- blackboard R and N among them.

The exceptions below are not a workaround; they are where those characters live.
"""

# base codepoints of each run: (uppercase A, lowercase a)
from types import MappingProxyType

_MX_STYLE_BASES = MappingProxyType({
    "upright":          (0x0041, 0x0061),
    "bold":             (0x1D400, 0x1D41A),
    "italic":           (0x1D434, 0x1D44E),
    "bold-italic":      (0x1D468, 0x1D482),
    "script":           (0x1D49C, 0x1D4B6),
    "bold-script":      (0x1D4D0, 0x1D4EA),
    "fraktur":          (0x1D504, 0x1D51E),
    "double-struck":    (0x1D538, 0x1D552),
    "bold-fraktur":     (0x1D56C, 0x1D586),
    "sans":             (0x1D5A0, 0x1D5BA),
    "sans-bold":        (0x1D5D4, 0x1D5EE),
    "sans-italic":      (0x1D608, 0x1D622),
    "sans-bold-italic": (0x1D63C, 0x1D656),
    "monospace":        (0x1D670, 0x1D68A),
})

# Letters that are absent from the block because Letterlike Symbols got there
# first. Keyed by (style, letter).
_MX_LETTERLIKE = MappingProxyType({
    ("italic", "h"): 0x210E,

    ("script", "B"): 0x212C, ("script", "E"): 0x2130, ("script", "F"): 0x2131,
    ("script", "H"): 0x210B, ("script", "I"): 0x2110, ("script", "L"): 0x2112,
    ("script", "M"): 0x2133, ("script", "R"): 0x211B,
    ("script", "e"): 0x212F, ("script", "g"): 0x210A, ("script", "o"): 0x2134,

    ("fraktur", "C"): 0x212D, ("fraktur", "H"): 0x210C, ("fraktur", "I"): 0x2111,
    ("fraktur", "R"): 0x211C, ("fraktur", "Z"): 0x2128,

    ("double-struck", "C"): 0x2102, ("double-struck", "H"): 0x210D,
    ("double-struck", "N"): 0x2115, ("double-struck", "P"): 0x2119,
    ("double-struck", "Q"): 0x211A, ("double-struck", "R"): 0x211D,
    ("double-struck", "Z"): 0x2124,
})

# Greek runs. Upright Greek sits in the ordinary Greek block; the maths styles
# have their own runs, and they include the variant shapes at the tail.
_MX_GREEK_BASES = MappingProxyType({
    "upright":     (0x0391, 0x03B1),
    "bold":        (0x1D6A8, 0x1D6C2),
    "italic":      (0x1D6E2, 0x1D6FC),
    "bold-italic": (0x1D71C, 0x1D736),
    "sans-bold":   (0x1D756, 0x1D770),
})


def _mx_resolve_latin(letter, style):
    """Codepoint for a latin letter in a maths style, or None if unsupported."""
    key = (style, letter)
    if key in _MX_LETTERLIKE:
        return _MX_LETTERLIKE[key]
    bases = _MX_STYLE_BASES.get(style)
    if bases is None:
        return None
    if "A" <= letter <= "Z":
        return bases[0] + (ord(letter) - ord("A"))
    if "a" <= letter <= "z":
        return bases[1] + (ord(letter) - ord("a"))
    return None


def _mx_resolve_greek(letter, style):
    """Codepoint for a Greek letter in a maths style, or None."""
    bases = _MX_GREEK_BASES.get(style)
    if bases is None:
        return None
    code = ord(letter)
    if 0x391 <= code <= 0x3A9:
        return bases[0] + (code - 0x391)
    if 0x3B1 <= code <= 0x3C9:
        return bases[1] + (code - 0x3B1)
    return None


# Characters typed on a keyboard that mean something else in mathematics. The
# hyphen is the one that matters: U+002D is a third the width of U+2212 and
# sits at a different height, so a formula set with hyphens comes out visibly
# cramped and the metrics disagree with TeX by a third.
_MX_MATH_ALIASES = MappingProxyType({
    "-": 0x2212,        # minus sign, not hyphen-minus
    "*": 0x2217,        # asterisk operator
    "'": 0x2032,        # prime
})


def _mx_resolve(char, variant="italic"):
    """Codepoint for a character in a maths variant.

    Letters go through the variant tables; everything else -- digits, operators,
    punctuation -- is itself. Digits deliberately do not take the italic
    variant: in mathematics they stay upright.
    """
    if "A" <= char <= "Z" or "a" <= char <= "z":
        resolved = _mx_resolve_latin(char, variant)
        if resolved is not None:
            return resolved
        # A variant with a hole falls back to upright rather than to nothing;
        # the caller records the degradation.
        return _mx_resolve_latin(char, "upright")
    aliased = _MX_MATH_ALIASES.get(char)
    if aliased is not None:
        return aliased
    code = ord(char)
    if 0x391 <= code <= 0x3C9:
        resolved = _mx_resolve_greek(char, variant)
        if resolved is not None:
            return resolved
        return _mx_resolve_greek(char, "upright")
    return code
