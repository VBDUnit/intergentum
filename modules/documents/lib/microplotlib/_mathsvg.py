# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Emission: boxes to SVG.

The one pass that knows about absolute coordinates. Everything above works in
font units with y growing upwards; here it is flipped once, scaled once, and
written out. Doing the flip in one place is what keeps the layout rules
readable, since the maths convention and the SVG convention disagree about
which way is up.

Glyphs become paths rather than <text>, always. A formula set in whatever font
the viewer happens to have is worse than a picture: it falls apart in a way an
ordinary label does not.
"""

from ._organism import _mx_org
from ._numfmt import _mx_num
from ._svgdoc import _mx_Element
from ._mathbox import _MX_ITEM_GLYPH, _MX_ITEM_RULE

# Live memory of one emitted element, and of each drawing command in a glyph
# path: an element object with its attributes, and the text of the command.
# Rounded up: an estimate on the safe side, not a measurement.
_MX_GLYPH_BYTES = 512
_MX_OP_BYTES = 48
# Work of writing a glyph out: a little for the element, and the rest by the
# number of drawing commands in its outline, which varies tenfold between a
# simple and an ornate letter. Measured against the time it takes.
_MX_GLYPH_COST = 8
_MX_OP_COST = 3


def _mx_quadratic_run(points, start):
    """Expand a TrueType-style run of quadratics into single segments.

    A quadratic contour may carry several control points in a row, with the
    on-curve points between them left implied at the midpoints. Emitting the
    whole run as one Q command is silently wrong: the extra controls are read
    as coordinates and the outline folds in on itself, which fills a page with
    black rather than failing.
    """
    segments = []
    if not points:
        return segments, start
    controls = list(points[:-1])
    final = points[-1]
    if final is None:
        # a contour made only of control points: the path starts and ends at
        # the midpoint between the last and the first
        if not controls:
            return segments, start
        final = ((controls[0][0] + controls[-1][0]) / 2.0,
                 (controls[0][1] + controls[-1][1]) / 2.0)
    for index, control in enumerate(controls):
        if index + 1 < len(controls):
            following = controls[index + 1]
            end = ((control[0] + following[0]) / 2.0,
                   (control[1] + following[1]) / 2.0)
        else:
            end = final
        segments.append((control, end))
    if not controls:
        segments.append((None, final))
    return segments, final


def _mx_path_data(ops, scale, origin_x, origin_y):
    """One glyph outline as path data, already placed and flipped."""
    parts = []
    current = (0.0, 0.0)
    for op, args in ops:
        points = [None if p is None
                  else (origin_x + p[0] * scale, origin_y - p[1] * scale)
                  for p in args]
        if op == "moveTo":
            current = points[0]
            parts.append("M%s %s" % (_mx_num(current[0]),
                                     _mx_num(current[1])))
        elif op == "lineTo":
            current = points[0]
            parts.append("L%s %s" % (_mx_num(current[0]),
                                     _mx_num(current[1])))
        elif op == "curveTo":
            parts.append("C" + " ".join("%s %s" % (_mx_num(x), _mx_num(y))
                                        for x, y in points))
            current = points[-1]
        elif op == "qCurveTo":
            segments, current = _mx_quadratic_run(points, current)
            for control, end in segments:
                if control is None:
                    parts.append("L%s %s" % (_mx_num(end[0]),
                                             _mx_num(end[1])))
                else:
                    parts.append("Q%s %s %s %s"
                                 % (_mx_num(control[0]), _mx_num(control[1]),
                                    _mx_num(end[0]), _mx_num(end[1])))
        elif op == "closePath":
            parts.append("Z")
    return "".join(parts)


def _mx_emit(box, font, unit, origin_x, baseline_y, colour="#000000",
             organism=None):
    """Box to a list of SVG elements.

    `unit` converts font units to output pixels. Coordinates come out flat, not
    nested inside transforms: nested transforms multiply rounding error and get
    in the way of merging paths later.
    """
    org = _mx_org(organism)
    org.stress(1)
    org.stress(len(box.items) + 1)

    elements = []
    for dx, dy, kind, payload in box.items:
        x = origin_x + dx * unit
        y = baseline_y - dy * unit
        if kind == _MX_ITEM_GLYPH:
            name, scale = payload
            ops = font.outline(name)
            if not ops:
                continue
            org.stress(_MX_GLYPH_COST + len(ops) * _MX_OP_COST)
            org.charge(_MX_GLYPH_BYTES + len(ops) * _MX_OP_BYTES)
            elements.append(_mx_Element(
                "path", d=_mx_path_data(ops, scale * unit, x, y),
                fill=colour))
        elif kind == _MX_ITEM_RULE:
            width, thickness = payload
            org.charge(_MX_GLYPH_BYTES)
            elements.append(_mx_Element(
                "rect", x=x, y=y - thickness * unit,
                width=width * unit, height=thickness * unit, fill=colour))
    return elements
