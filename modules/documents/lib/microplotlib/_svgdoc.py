# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Minimal deterministic SVG document tree.

Not a general XML library: it only knows what this project emits. Attributes
keep insertion order, ids are handed out by a counter, so the same drawing
always serialises to the same bytes.
"""

import re

from ._numfmt import _mx_num

_MX_ESCAPES = (
    ("&", "&amp;"),
    ("<", "&lt;"),
    (">", "&gt;"),
    ('"', "&quot;"),
)


# Characters XML 1.0 does not allow anywhere in a document, not even as a
# character reference (XML 1.0, fifth edition, section 2.2 "Characters"):
# control characters other than tab and the two line ends, lone surrogate
# halves, and U+FFFE, U+FFFF.
_MX_NOT_XML = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd"
                         "\U00010000-\U0010ffff]")
# What stands in for such a character: the replacement character.
_MX_REPLACEMENT = "\ufffd"


def _mx_escape(text):
    """Escape text for an attribute value or a text node.

    A character XML cannot carry is shown as U+FFFD, so the document stays
    well formed and the reader still sees that something was there.
    """
    out = _MX_NOT_XML.sub(_MX_REPLACEMENT, text)
    for bad, good in _MX_ESCAPES:
        out = out.replace(bad, good)
    return out


class _mx_Element:
    """One SVG element. Children and attributes keep the order they were added."""

    __slots__ = ("tag", "attrs", "children", "text")

    def __init__(self, tag, **attrs):
        self.tag = tag
        self.attrs = []
        self.children = []
        self.text = None
        for key, value in attrs.items():
            self.set(key, value)

    def set(self, key, value):
        """Set an attribute. None removes it; floats go through the formatter."""
        name = key.replace("__", ":").replace("_", "-")
        if value is None:
            self.attrs = [(k, v) for (k, v) in self.attrs if k != name]
            return self
        if isinstance(value, float):
            text = _mx_num(value)
        elif isinstance(value, bool):
            text = "true" if value else "false"
        else:
            text = str(value)
        for index, (existing, _old) in enumerate(self.attrs):
            if existing == name:
                self.attrs[index] = (name, text)
                return self
        self.attrs.append((name, text))
        return self

    def add(self, child):
        self.children.append(child)
        return child

    def set_text(self, value):
        self.text = value
        return self

    def serialize(self, out):
        out.append("<")
        out.append(self.tag)
        for name, value in self.attrs:
            out.append(" ")
            out.append(name)
            out.append('="')
            out.append(_mx_escape(value))
            out.append('"')
        if not self.children and self.text is None:
            out.append("/>")
            return
        out.append(">")
        if self.text is not None:
            out.append(_mx_escape(self.text))
        for child in self.children:
            child.serialize(out)
        out.append("</")
        out.append(self.tag)
        out.append(">")

    def to_string(self):
        out = []
        self.serialize(out)
        return "".join(out)
