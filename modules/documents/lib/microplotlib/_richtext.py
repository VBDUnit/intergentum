# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Mixed text and mathematics for labels.

A label like 'Speed $v_0$, m/s' is part prose and part formula. This splits it
on the dollar signs, measures each piece, and reports the whole run's width and
height so the layout can reserve room, then draws it as a row of <text> spans
and formula fragments sharing one baseline.

Plain prose stays <text>: selectable, and rendered in whatever font the viewer
has. A formula is drawn as paths by the formula engine, because a maths font
cannot be assumed present -- the same split of behaviour the formula side already
makes. The two are placed on a common baseline so they read as one line.
"""

from ._organism import _mx_org
from ._numfmt import _mx_num
from ._svgdoc import _mx_Element
from ._color import _mx_to_hex
from ._mathapi import _mx_math_elements, _mx_math_size
from ._backend import _mx_Style
from ._textmeasure import _mx_measure_text


_MX_PROSE_ASCENT = 0.72
_MX_PROSE_DESCENT = 0.22


def _mx_split_segments(source):
    """Split on unescaped $, alternating prose and math. Odd pieces are math.

    An unmatched $ leaves the tail as prose, so a stray dollar renders as text
    rather than swallowing the rest of the label.
    """
    parts = source.split("$")
    segments = []
    for index, part in enumerate(parts):
        if part == "" and index not in (0, len(parts) - 1):
            # empty math or empty prose between two dollars: skip
            continue
        segments.append((part, index % 2 == 1))
    # a trailing unmatched $ makes an odd count; the last math piece with no
    # closing $ is treated as prose
    if len(parts) % 2 == 0 and segments:
        text, _is_math = segments[-1]
        segments[-1] = (text, False)
    return [(t, m) for t, m in segments if t != "" or m]


def _mx_measure_rich(source, size, organism):
    """Total width, height above baseline and depth below, in pixels."""
    org = _mx_org(organism)
    org.stress(len(source) // 32 + 1)
    width = 0.0
    height = size * _MX_PROSE_ASCENT
    depth = size * _MX_PROSE_DESCENT
    for text, is_math in _mx_split_segments(source):
        if is_math:
            w, h, d = _mx_math_size(text, size, org)
            width += w
            height = max(height, h)
            depth = max(depth, d)
        else:
            width += _mx_measure_text(text, size, org)
    return width, height, depth


def _mx_draw_rich(backend, x, y, source, size, colour, anchor="start",
                  rotation=0.0, parent=None):
    """Draw a mixed label with its baseline at y and its start governed by
    anchor, mirroring how a plain text anchor works.

    Everything is laid out left to right from a computed start x, then the
    whole run is rotated about (x, y) if asked, so a rotated y-axis label works
    the same as a rotated plain one.
    """
    org = backend.organism
    org.stress(1)
    segments = _mx_split_segments(source)
    total_w, _h, _d = _mx_measure_rich(source, size, org)

    if anchor == "middle":
        start = x - total_w / 2.0
    elif anchor == "end":
        start = x - total_w
    else:
        start = x

    group = _mx_Element("g")
    if rotation:
        group.set("transform",
                  "rotate(%s %s %s)" % (_mx_num(rotation), _mx_num(x),
                                        _mx_num(y)))
    (parent if parent is not None else backend.root).add(group)

    cursor = start
    text_style = _mx_Style(fill=colour, font_size=size,
                           font_family="DejaVu Sans, sans-serif")
    for text, is_math in segments:
        if is_math:
            elements, w, _hh, _dd = _mx_math_elements(
                text, size, _mx_to_hex(colour), org, False, cursor, y,
                backend.warnings)
            formula = _mx_Element("g")
            formula.set("fill", _mx_to_hex(colour))
            for element in elements:
                formula.add(element)
            group.add(formula)
            cursor += w
        else:
            if text:
                backend.draw_text(cursor, y, text, text_style, anchor="start",
                                  parent=group)
                cursor += _mx_measure_text(text, size, org)
    return group
