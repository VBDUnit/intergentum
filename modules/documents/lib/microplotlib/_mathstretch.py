# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Stretching: making a glyph the size the content turned out to need.

Six mechanisms, all driven by data the font provides rather than by branches in
the layout rules:

    fixed       nothing to do
    vertical    brackets, bars, the radical sign
    horizontal  wide accents, arrows, the braces that go over a group
    assembly    what happens vertically or horizontally when the ready-made
                sizes run out
    scaled      large operators, which switch between an inline and a display
                shape rather than growing to fit
    rule        drawn as a rectangle: fraction lines, vinculums, overlines

The mechanism belongs to the construct as a field, and the recipe belongs to
the font, so adding a stretchable symbol is a matter of the glyph table rather
than of this file.

The subtle part is the overlap between assembled pieces. Two neighbouring parts
share a connector region whose length may be anything between the font's
minimum and the shorter of the two connectors. Choosing the largest is the
natural-looking mistake and it is fatal: an extender whose full advance equals
its connector length then contributes nothing at all, so the stack never grows
and the loop spins until a guard stops it. Growth uses the minimum; the slack
between minimum and maximum is then spent shrinking the result onto the height
actually asked for, which is also what keeps a pair of brackets the same size.
"""

import math

from ._organism import _mx_org


class _mx_Part:
    """One piece of an assembled glyph."""

    __slots__ = ("glyph", "extender", "full", "start", "end")

    def __init__(self, glyph, extender, full, start, end):
        self.glyph = glyph
        self.extender = extender
        self.full = full
        self.start = start
        self.end = end


class _mx_Recipe:
    """Everything the font knows about growing one glyph in one direction."""

    __slots__ = ("base", "variants", "parts", "min_overlap")

    def __init__(self, base, variants=(), parts=(), min_overlap=0):
        self.base = base
        self.variants = list(variants)      # [(glyph name, measurement)]
        self.parts = list(parts)
        self.min_overlap = min_overlap

    def largest(self):
        if self.variants:
            return self.variants[-1][1]
        return 0


class _mx_Plan:
    """The decision: one ready glyph, or a stack of pieces with offsets."""

    __slots__ = ("kind", "glyph", "pieces", "offsets", "size", "capped")

    def __init__(self, kind, glyph=None, pieces=None, offsets=None, size=0.0,
                 capped=False):
        self.kind = kind
        self.glyph = glyph
        self.pieces = pieces or []
        self.offsets = offsets or []
        self.size = size
        self.capped = capped


def _mx_delimiter_target(height, depth, axis, factor, shortfall):
    """How tall a delimiter must be for content of this height and depth.

    Measured from the axis in both directions, because a delimiter is centred
    on the axis rather than on the baseline: taking only the height leaves a
    bracket that is visibly short under a deep fraction.
    """
    reach = max(height - axis, depth + axis)
    span = 2.0 * reach
    return max(span * factor / 1000.0, span - shortfall)


def _mx_choose(recipe, needed, organism=None):
    """Smallest ready size that covers `needed`, or a plan to assemble one."""
    org = _mx_org(organism)
    org.stress(1)
    if recipe is None:
        return _mx_Plan("single")
    org.stress(len(recipe.variants) + 1)

    for name, measurement in recipe.variants:
        if measurement >= needed:
            return _mx_Plan("variant", glyph=name, size=measurement)

    if not recipe.parts:
        if recipe.variants:
            name, measurement = recipe.variants[-1]
            return _mx_Plan("variant", glyph=name, size=measurement,
                            capped=True)
        return _mx_Plan("single", glyph=recipe.base)

    return _mx_assemble(recipe, needed, org)


def _mx_assemble(recipe, needed, organism=None):
    """Stack extenders until the pieces reach `needed`, then trim onto it."""
    org = _mx_org(organism)
    extenders = [part for part in recipe.parts if part.extender]
    if not extenders:
        return _mx_Plan("single", glyph=recipe.base)

    def build(repeats, extra_overlap):
        pieces = []
        for part in recipe.parts:
            if part.extender:
                pieces.extend([part] * repeats)
            else:
                pieces.append(part)
        offsets = []
        total = 0.0
        for index, piece in enumerate(pieces):
            if index == 0:
                offsets.append(0.0)
                total = piece.full
                continue
            previous = pieces[index - 1]
            ceiling = min(previous.end, piece.start)
            joint = recipe.min_overlap + extra_overlap
            if joint > ceiling:
                joint = ceiling
            if joint < recipe.min_overlap:
                joint = recipe.min_overlap
            offsets.append(total - joint)
            total = total - joint + piece.full
        return pieces, offsets, total

    # Each extra repeat of the extenders adds the same height, so the number
    # of repeats is computed rather than searched for, and paid for before
    # the pieces are built.
    org.stress(len(recipe.parts) * 2)
    _p, _o, one = build(1, 0.0)
    _p, _o, two = build(2, 0.0)
    step = two - one
    repeats = 1
    if needed > one and step > 0.0:
        estimate = (needed - one) / step
        if not math.isfinite(estimate):
            org.stress(math.inf)
        org.stress_magnitude(int(estimate), 16)
        repeats = 1 + int(math.ceil(estimate))
    org.stress(repeats * len(extenders))
    org.charge(repeats * len(extenders) * 64)
    pieces, offsets, total = build(repeats, 0.0)

    joints = len(pieces) - 1
    if joints > 0 and total > needed:
        slack = (total - needed) / float(joints)
        pieces, offsets, total = build(repeats, slack)

    org.stress(len(pieces) + 1)
    return _mx_Plan("assembly", pieces=pieces, offsets=offsets, size=total)
