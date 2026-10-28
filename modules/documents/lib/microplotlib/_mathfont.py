# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Reading the baked glyph data back.

Everything here is lazy, and deliberately so. Importing the library must not
unpack a hundred kilobytes of outlines that a caller asking for the width of a
label will never look at, so each blob decompresses on its first real use and
not before. A test imports the library and checks that no table is unpacked.

The three blobs are also unpacked independently. Asking a formula how wide it is
touches metrics only. Drawing it touches contours. Only a bracket that has to
grow touches the recipes.
"""

import base64
import zlib
from types import MappingProxyType

from ._fontdata_math import (_MX_FONT_UPEM_DATA, _MX_METRICS_BLOB,
                             _MX_TAGS_BLOB, _MX_COORDS_BLOB,
                             _MX_RECIPES_BLOB)
from ._mathlayout import _mx_GlyphMetrics
from ._mathstretch import _mx_Recipe, _mx_Part

# The baked format is cubic only: a quadratic source is converted once, when
# it is baked, so nothing here has to deal with implied on-curve points.
_MX_ARITY = MappingProxyType({0: 1, 1: 1, 2: 3, 4: 0})
_MX_OPS = MappingProxyType({0: "moveTo", 1: "lineTo", 2: "curveTo", 4: "closePath"})


def _mx_unpack(text):
    return zlib.decompress(base64.b85decode(text.encode("ascii")))


class _mx_Reader:
    """Varint stream reader. Zigzag is undone here so callers see plain ints."""

    __slots__ = ("data", "position")

    def __init__(self, data):
        self.data = data
        self.position = 0

    def value(self):
        shift = 0
        raw = 0
        while True:
            byte = self.data[self.position]
            self.position += 1
            raw |= (byte & 0x7F) << shift
            shift += 7
            if not byte & 0x80:
                break
        return (raw >> 1) ^ -(raw & 1)

    def done(self):
        return self.position >= len(self.data)


class _mx_BakedFont:
    """The font the library ships: no files, no parsing at import.

    Shared by every thread. Each table is unpacked on first use into a fresh
    object that is complete before the one reference to it is published, and
    never modified afterwards; a reader takes that reference once. Two threads
    arriving together may both unpack, and both publish identical, immutable
    results -- wasted work, never a torn read.

    The font is trusted data, so it carries no organism of its own: callers
    charge for what they draw.
    """

    __slots__ = ("upem", "_metrics_table", "_contours", "_recipes")

    def __init__(self):
        self.upem = _MX_FONT_UPEM_DATA
        self._metrics_table = None
        self._contours = None
        self._recipes = None

    # ------------------------------------------------------------- metrics

    def _metrics_pair(self):
        table = self._metrics_table
        if table is not None:
            return table
        reader = _mx_Reader(_mx_unpack(_MX_METRICS_BLOB))
        count = reader.value()
        metrics = []
        advance = low = high = italic = 0
        for index in range(count):
            advance += reader.value()
            low += reader.value()
            high += reader.value()
            italic += reader.value()
            has_accent = reader.value()
            accent = reader.value() if has_accent else None
            metrics.append(_mx_GlyphMetrics(
                index, advance, high, italic=italic,
                accent_attach=accent, low=low))
        pairs = reader.value()
        cmap = {}
        codepoint = 0
        for _ in range(pairs):
            codepoint += reader.value()
            cmap[codepoint] = reader.value()
        table = (tuple(metrics), MappingProxyType(cmap))
        self._metrics_table = table
        return table

    def metrics(self, codepoint):
        metrics, cmap = self._metrics_pair()
        identifier = cmap.get(codepoint)
        if identifier is None:
            return None
        return metrics[identifier]

    def metrics_by_name(self, name):
        """Glyphs are numbered, not named, so a name here is an index."""
        metrics = self._metrics_pair()[0]
        if not isinstance(name, int) or not 0 <= name < len(metrics):
            return None
        return metrics[name]

    # ------------------------------------------------------------ contours

    def _contour_table(self):
        table = self._contours
        if table is not None:
            return table
        tags = _mx_unpack(_MX_TAGS_BLOB)
        reader = _mx_Reader(_mx_unpack(_MX_COORDS_BLOB))
        glyphs = []
        current = None
        x = y = 0
        for tag in tags:
            if tag == 0xFF:
                if current is not None:
                    glyphs.append(tuple(current))
                current = []
                x = y = 0
                continue
            points = []
            for _ in range(_MX_ARITY[tag]):
                x += reader.value()
                y += reader.value()
                points.append((x, y))
            current.append((_MX_OPS[tag], tuple(points)))
        if current is not None:
            glyphs.append(tuple(current))
        table = tuple(glyphs)
        self._contours = table
        return table

    def outline(self, name):
        contours = self._contour_table()
        if not isinstance(name, int) or not 0 <= name < len(contours):
            return ()
        return contours[name]

    def ink_box(self, name):
        """Extent of a glyph's actual ink: (x0, y0, x1, y1) or None.

        Read from the contours, so it needs them unpacked; a caller that only
        measures never asks for this.
        """
        outline = self.outline(name)
        xs = [point[0] for _op, args in outline for point in args]
        ys = [point[1] for _op, args in outline for point in args]
        if not xs:
            return None
        return (min(xs), min(ys), max(xs), max(ys))

    # ------------------------------------------------------------- recipes

    def _recipe_table(self):
        table = self._recipes
        if table is not None:
            return table
        reader = _mx_Reader(_mx_unpack(_MX_RECIPES_BLOB))
        count = reader.value()
        entries = {}
        raw = []
        for _ in range(count):
            codepoint = reader.value()
            horizontal = reader.value()
            sizes = []
            for _ in range(reader.value()):
                identifier = reader.value()
                sizes.append((identifier, reader.value()))
            parts = []
            for _ in range(reader.value()):
                identifier = reader.value()
                extender = reader.value()
                full = reader.value()
                start = reader.value()
                end = reader.value()
                parts.append((identifier, extender, full, start, end))
            raw.append((codepoint, horizontal, sizes, parts))
        overlap = reader.value()
        for codepoint, horizontal, sizes, parts in raw:
            entries[(codepoint, bool(horizontal))] = _mx_Recipe(
                None, tuple(sizes),
                tuple(_mx_Part(identifier, bool(extender), full, start, end)
                      for identifier, extender, full, start, end in parts),
                overlap)
        table = MappingProxyType(entries)
        self._recipes = table
        return table

    def stretch(self, codepoint, horizontal=False):
        return self._recipe_table().get((codepoint, horizontal))


_MX_FONT = _mx_BakedFont()


def _mx_font():
    """The one font instance. Nothing is unpacked until something is asked."""
    return _MX_FONT
