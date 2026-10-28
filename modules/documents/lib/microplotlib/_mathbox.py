# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Laid-out geometry: boxes with width, height, depth and a symmetry axis.

A box knows its three measurements and where its own maths axis sits, and it
carries its contents as offsets relative to its own origin -- which is on its
baseline at its left edge. Nothing here knows where it will end up on the page;
absolute coordinates appear in a separate pass, once every measurement is
settled.

The axis is a field rather than a parameter threaded through the layout code
because fraction rules, minus signs, delimiters and large operators all centre
on it rather than on the baseline. Passing it alongside works until the first
fraction inside brackets, at which point every construct has to be revisited at
once.
"""

from ._errors import BoxError
from ._organism import _mx_org

# Item kinds inside a box. Kept as short strings so a dump is readable.
_MX_ITEM_GLYPH = "glyph"
_MX_ITEM_RULE = "rule"


class _mx_Box:
    """One laid-out thing.

    `items` are (dx, dy, kind, payload) in font units relative to this box's
    origin. dy grows upwards, matching the maths convention; the flip to SVG
    happens once, at emission.
    """

    __slots__ = ("width", "height", "depth", "axis", "visible", "items")

    def __init__(self, width=0.0, height=0.0, depth=0.0, axis=0.0,
                 visible=True, items=None):
        self.width = width
        self.height = height
        self.depth = depth
        self.axis = axis
        self.visible = visible
        self.items = items if items is not None else []

    def shifted(self, dx, dy):
        """This box's items, moved. Used when placing a box inside another."""
        return [(x + dx, y + dy, kind, payload)
                for (x, y, kind, payload) in self.items]

    def check(self, where=""):
        """Fail loudly on a box that cannot be right.

        Negative width is allowed only for kerns, which are built by the kern
        helper rather than by hand; heights and depths may legitimately be
        negative (TeX takes the modulus of the x-height in several places), so
        the check is about coherence, not about sign.
        """
        label = (" in " + where) if where else ""
        for name in ("width", "height", "depth", "axis"):
            value = getattr(self, name)
            if value != value:
                raise BoxError("box%s has a NaN %s" % (label, name))
            if value in (float("inf"), float("-inf")):
                raise BoxError("box%s has an infinite %s" % (label, name))
        return self

    def __repr__(self):
        return ("Box(w=%.1f h=%.1f d=%.1f axis=%.1f items=%d)"
                % (self.width, self.height, self.depth, self.axis,
                   len(self.items)))


def _mx_glyph_box(name, advance, height, depth, scale=1.0, axis=0.0):
    """A single glyph, already scaled."""
    return _mx_Box(advance * scale, height * scale, depth * scale, axis,
                   True, [(0.0, 0.0, _MX_ITEM_GLYPH, (name, scale))])


def _mx_rule_box(width, thickness, shift=0.0):
    """A filled rectangle: fraction rule, vinculum, overline.

    `shift` lifts the rule above the baseline; the box's height follows it, so
    a rule placed on the axis reports its extent honestly.
    """
    return _mx_Box(width, max(0.0, shift + thickness), max(0.0, -shift), 0.0,
                   True, [(0.0, shift, _MX_ITEM_RULE, (width, thickness))])


def _mx_kern_box(width):
    """A horizontal shift. The one box whose width may be negative."""
    return _mx_Box(width, 0.0, 0.0, 0.0, True, [])


def _mx_phantom_box(source):
    """Same measurements, nothing drawn."""
    return _mx_Box(source.width, source.height, source.depth, source.axis,
                   False, [])


def _mx_hbox(boxes, gaps=None, axis=None, organism=None):
    """Lay boxes out in a row on a shared baseline.

    `gaps` are inserted between boxes, so a row of n boxes takes n-1 gaps. The
    axis of the row is inherited from the first box that has one, unless given
    explicitly -- a row of ordinary letters has no meaningful axis, but a row
    containing a fraction does.
    """
    org = _mx_org(organism)
    org.stress(1)
    org.stress(len(boxes) + 1)

    items = []
    cursor = 0.0
    height = depth = 0.0
    found_axis = 0.0 if axis is None else axis
    for index, box in enumerate(boxes):
        if gaps and index:
            cursor += gaps[index - 1]
        if box.visible:
            items.extend(box.shifted(cursor, 0.0))
        cursor += box.width
        if box.height > height:
            height = box.height
        if box.depth > depth:
            depth = box.depth
        if axis is None and box.axis and not found_axis:
            found_axis = box.axis
    return _mx_Box(cursor, height, depth, found_axis, True, items).check("hbox")


def _mx_vbox(entries, axis=0.0, organism=None):
    """Stack boxes vertically.

    `entries` are (box, shift) where the shift lifts the box above the
    baseline of the result. The caller decides the shifts, because every
    construct has its own rule for them; this only assembles and measures.
    """
    org = _mx_org(organism)
    org.stress(1)
    org.stress(len(entries) + 1)

    items = []
    height = depth = 0.0
    width = 0.0
    for box, shift in entries:
        if box.visible:
            items.extend(box.shifted(0.0, shift))
        top = shift + box.height
        bottom = box.depth - shift
        if top > height:
            height = top
        if bottom > depth:
            depth = bottom
        if box.width > width:
            width = box.width
    return _mx_Box(width, height, depth, axis, True, items).check("vbox")


def _mx_centred(box, width):
    """Centre a box inside a wider slot. Used by fractions and by limits."""
    if width <= box.width:
        return box
    offset = (width - box.width) / 2.0
    return _mx_Box(width, box.height, box.depth, box.axis, box.visible,
                   box.shifted(offset, 0.0))


def _mx_ink_bbox(box, font):
    """Bounding box of the ACTUAL INK a box will draw, in its own coordinates.

    Distinct from _mx_bbox, which bounds the reference points of the drawing
    operations. This one asks the font where each glyph's ink really is and
    where each rule's rectangle sits, then unions the lot. It is what a layout
    rule should key off when it has to make two parts meet -- a vinculum to a
    radical sign, an accent to a letter -- because it answers the only question
    that matters at a join: where does the ink end.

    Returns (x0, y0, x1, y1) or None for an empty box.
    """
    x0 = y0 = float("inf")
    x1 = y1 = float("-inf")
    found = False
    for dx, dy, kind, payload in box.items:
        if kind == _MX_ITEM_GLYPH:
            name, scale = payload
            ink = font.ink_box(name)
            if ink is None:
                continue
            gx0, gy0, gx1, gy1 = ink
            corners = ((dx + gx0 * scale, dy + gy0 * scale),
                       (dx + gx1 * scale, dy + gy1 * scale))
        elif kind == _MX_ITEM_RULE:
            width, thickness = payload
            corners = ((dx, dy), (dx + width, dy + thickness))
        else:
            continue
        for cx, cy in corners:
            found = True
            if cx < x0:
                x0 = cx
            if cx > x1:
                x1 = cx
            if cy < y0:
                y0 = cy
            if cy > y1:
                y1 = cy
    return (x0, y0, x1, y1) if found else None


def _mx_bbox(box):
    """Extent actually covered by drawn items: (x0, y0, x1, y1) or None.

    Used by the test that the measurements a box reports agree with what it
    draws. A mismatch means the layout pass and the emission pass have drifted
    apart, which is the failure this project cares about most.
    """
    x0 = y0 = float("inf")
    x1 = y1 = float("-inf")
    found = False
    for dx, dy, kind, payload in box.items:
        if kind == _MX_ITEM_RULE:
            width, thickness = payload
            corners = ((dx, dy), (dx + width, dy + thickness))
        else:
            corners = ((dx, dy), (dx, dy))
        for cx, cy in corners:
            found = True
            if cx < x0:
                x0 = cx
            if cx > x1:
                x1 = cx
            if cy < y0:
                y0 = cy
            if cy > y1:
                y1 = cy
    return (x0, y0, x1, y1) if found else None
