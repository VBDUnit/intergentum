# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Tokeniser for LaTeX-like maths.

Deliberately small. The input is not a TeX document but a formula, usually
short, often written by something that has learned the shape of LaTeX rather
than its rules -- so the tokeniser recognises what is there and leaves judgment
about whether it makes sense to the parser.

Digits are not glued into numbers. In mathematics `12` is two atoms, not one:
the distinction matters for inter-atom spacing and it is what makes `\\frac12`
mean a half.
"""

from ._errors import LexError
from ._organism import _mx_org

_MX_T_CHAR = "char"
_MX_T_COMMAND = "command"
_MX_T_OPEN = "open"
_MX_T_CLOSE = "close"
_MX_T_SUP = "sup"
_MX_T_SUB = "sub"
_MX_T_AMP = "amp"
_MX_T_EOF = "eof"

_MX_LETTERS = frozenset(set("abcdefghijklmnopqrstuvwxyz"
                  "ABCDEFGHIJKLMNOPQRSTUVWXYZ"))


class _mx_Token:
    __slots__ = ("kind", "value", "position")

    def __init__(self, kind, value, position):
        self.kind = kind
        self.value = value
        self.position = position

    def __repr__(self):
        return "%s(%r)" % (self.kind, self.value)


# Price of one source character through the whole pipeline, and its memory.
# A long formula is a few thousand characters; a hundred thousand is strange.
_MX_LEX_CHAR_COST = 20
_MX_LEX_CHAR_BYTES = 256


def _mx_tokenise(source, organism=None):
    """String to tokens. Charged before anything is looked at."""
    org = _mx_org(organism)
    org.stress(1)
    org.stress_magnitude(len(source), 16)
    # Each character becomes a token, a node, a box and usually a glyph path:
    # the whole pipeline is paid for here, before any of it runs, together
    # with the memory the tree will hold while it is laid out.
    org.stress(len(source) * _MX_LEX_CHAR_COST)
    org.charge(len(source) * _MX_LEX_CHAR_BYTES)

    tokens = []
    index = 0
    length = len(source)
    while index < length:
        char = source[index]

        if char in " \t\n\r":
            index += 1
            continue

        if char == "%":
            while index < length and source[index] != "\n":
                index += 1
            continue

        if char == "\\":
            start = index
            index += 1
            if index >= length:
                raise LexError(
                    "the input ends with a lone backslash at position %d"
                    % start)
            if source[index] in _MX_LETTERS:
                begin = index
                while index < length and source[index] in _MX_LETTERS:
                    index += 1
                tokens.append(_mx_Token(_MX_T_COMMAND, source[begin:index],
                                        start))
            else:
                # a one-character command: \, \! \{ \\ and friends
                tokens.append(_mx_Token(_MX_T_COMMAND, source[index], start))
                index += 1
            continue

        if char == "{":
            tokens.append(_mx_Token(_MX_T_OPEN, char, index))
        elif char == "}":
            tokens.append(_mx_Token(_MX_T_CLOSE, char, index))
        elif char == "^":
            tokens.append(_mx_Token(_MX_T_SUP, char, index))
        elif char == "_":
            tokens.append(_mx_Token(_MX_T_SUB, char, index))
        elif char == "&":
            tokens.append(_mx_Token(_MX_T_AMP, char, index))
        else:
            tokens.append(_mx_Token(_MX_T_CHAR, char, index))
        index += 1

        if len(tokens) % 64 == 0:
            org.stress(64)

    org.stress(len(tokens) % 64 + 1)
    tokens.append(_mx_Token(_MX_T_EOF, None, length))
    return tokens
