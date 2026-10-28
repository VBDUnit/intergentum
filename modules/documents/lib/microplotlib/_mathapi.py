# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""The public entry points for formulas.

Five functions, and between them they return nothing but strings and numbers.
No object from the model, the box tree or the font table crosses this boundary:
each type exposed would have to be explained to whoever calls the library, and
none of them would help.

Each call is one task with one organism: the caller's, if passed, or a fresh
one scaled by `multiplier`. A batch is one task for all its formulas.

`math_metrics` exists because measuring is much cheaper than drawing. Laying a
label out needs to know how wide a formula is long before anything is rendered,
and answering that question never touches the outline data at all.
"""

import math

from ._errors import InputError
from ._organism import _mx_org, _mx_task
from ._numfmt import _mx_num
from ._svgdoc import _mx_Element
from ._mathparse import _mx_parse, _mx_supported_commands
from ._mathlayout import _mx_Context, _mx_layout
from ._mathfont import _mx_font
from ._mathsvg import _mx_emit
from ._mathstyle import _MX_D, _MX_T
from ._color import _mx_color, _mx_to_hex
from ._validate import _mx_real, _mx_flag, _mx_text, _mx_labels


def _mx_build(source, size, display, organism):
    """Parse and lay out, returning the box and the unit scale."""
    org = _mx_org(organism)
    org.stress(1)
    node, parse_trace = _mx_parse(source, org)
    font = _mx_font()
    ctx = _mx_Context(font, organism=org)
    ctx.trace.extend(parse_trace)
    box = _mx_layout(node, _MX_D if display else _MX_T, ctx)
    unit = float(size) / font.upem
    return box, unit, ctx


def _mx_size(size, org):
    value = _mx_real(size, "size", org)
    if value <= 0:
        raise InputError("size must be positive, got %r" % (size,))
    return value


def _mx_report(ctx, source, notes):
    """Hand the reader's remarks about a formula to whoever collects them."""
    if notes is None:
        return
    shown = source if len(source) <= 40 else source[:37] + "..."
    for message in ctx.trace:
        ctx.organism.stress(len(message) + len(shown))
        notes.append("formula %r: %s" % (shown, message))


def _mx_math_elements(source, size, colour, organism, display=False,
                      origin_x=0.0, baseline_y=0.0, notes=None):
    """Elements of one formula, for embedding in a larger drawing.

    Returns (elements, width, height, depth) in pixels. Used by the plotter's
    labels so a formula inside a title is charged to the figure's own task.
    Remarks the reader made (an unknown command it skipped, a brace it
    closed) are added to `notes` when a list is given.
    """
    org = _mx_org(organism)
    box, unit, ctx = _mx_build(source, size, display, org)
    _mx_report(ctx, source, notes)
    _mx_drawable(box, unit, origin_x, baseline_y)
    elements = _mx_emit(box, ctx.font, unit, origin_x, baseline_y, colour,
                        org)
    return (elements, box.width * unit, box.height * unit, box.depth * unit)


def _mx_drawable(box, unit, *offsets):
    """Refuse a formula whose coordinates would not be finite numbers."""
    extent = (abs(box.width) + abs(box.height) + abs(box.depth)) * unit * 4.0
    for offset in offsets:
        extent += 4.0 * abs(offset)
    if not math.isfinite(extent):
        raise InputError("the formula is too large to draw at this size")


def _mx_math_size(source, size, organism, display=False):
    box, unit, _ctx = _mx_build(source, size, display, _mx_org(organism))
    return (box.width * unit, box.height * unit, box.depth * unit)


def _mx_arguments(org, src, size, color, display):
    source = _mx_text(src, "src", org)
    pixels = _mx_size(size, org)
    colour = _mx_to_hex(_mx_color(color, org)) if color is not None else None
    flag = _mx_flag(display, "display")
    return source, pixels, colour, flag


def _mx_notes(notes):
    if notes is not None and not isinstance(notes, list):
        raise InputError("notes must be a list to collect remarks in, or None")
    return notes


def math_metrics(src, size=16, display=False, organism=None, multiplier=1.0,
                 notes=None):
    """Width, height above the baseline and depth below, in pixels.

    Does not unpack the outlines: a caller sizing a label pays for the shapes
    only if it goes on to draw them.
    """
    def run(org):
        source, pixels, _colour, flag = _mx_arguments(org, src, size, None,
                                                      display)
        box, unit, ctx = _mx_build(source, pixels, flag, org)
        _mx_report(ctx, source, _mx_notes(notes))
        return (box.width * unit, box.height * unit, box.depth * unit)
    return _mx_task("math_metrics", run, organism, multiplier)


def math_to_fragment(src, size=16, color="#000000", display=False,
                     organism=None, multiplier=1.0, notes=None):
    """An SVG group for pasting into a larger drawing.

    The origin is on the baseline at the left edge, so the fragment can be
    placed the same way a run of text would be. Returns (svg_text, width,
    height, depth).
    """
    def run(org):
        source, pixels, colour, flag = _mx_arguments(org, src, size, color,
                                                     display)
        elements, w, h, d = _mx_math_elements(source, pixels, colour, org,
                                              flag, notes=_mx_notes(notes))
        group = _mx_Element("g")
        group.set("fill", colour)
        for element in elements:
            group.add(element)
        return (_mx_serialise(group, org), w, h, d)
    return _mx_task("math_to_fragment", run, organism, multiplier)


def _mx_svg_document(source, pixels, colour, padding, flag, org, notes):
    box, unit, ctx = _mx_build(source, pixels, flag, org)
    _mx_report(ctx, source, notes)
    _mx_drawable(box, unit, padding)
    width = box.width * unit + padding * 2
    height = (box.height + box.depth) * unit + padding * 2
    baseline = padding + box.height * unit
    elements = _mx_emit(box, ctx.font, unit, padding, baseline, colour, org)
    document = _mx_Element(
        "svg", xmlns="http://www.w3.org/2000/svg",
        width=_mx_num(width), height=_mx_num(height),
        viewBox="0 0 %s %s" % (_mx_num(width), _mx_num(height)))
    document.set("role", "img")
    document.set("aria-label", source)
    title = _mx_Element("title")
    title.set_text(source)
    document.add(title)
    group = _mx_Element("g")
    group.set("fill", colour)
    for element in elements:
        group.add(element)
    document.add(group)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + _mx_serialise(
        document, org)


def _mx_serialise(element, org):
    pieces = []
    element.serialize(pieces)
    org.stress(len(pieces) // 64 + 1)
    total = 0
    for piece in pieces:
        total += len(piece)
    org.charge(total * 2)
    return "".join(pieces)


def _mx_padding(padding, org):
    value = _mx_real(padding, "padding", org)
    if value < 0:
        raise InputError("padding must not be negative, got %r"
                         % (padding,))
    return value


def math_to_svg(src, size=16, color="#000000", padding=2, display=False,
                organism=None, multiplier=1.0, notes=None):
    """A complete SVG document holding one formula.

    The padding is not decoration. A vinculum, a superscript and an accent all
    reach past the nominal box by a fraction of the size, so a document trimmed
    exactly to the measurements clips them.
    """
    def run(org):
        source, pixels, colour, flag = _mx_arguments(org, src, size, color,
                                                     display)
        return _mx_svg_document(source, pixels, colour,
                                _mx_padding(padding, org), flag, org,
                                _mx_notes(notes))
    return _mx_task("math_to_svg", run, organism, multiplier)


def math_to_svg_batch(sources, size=16, color="#000000", padding=2,
                      display=False, organism=None, multiplier=1.0,
                      notes=None):
    """Several formulas as one task: one organism pays for all of them."""
    def run(org):
        texts = _mx_labels(sources, "sources", org)
        _ignored, pixels, colour, flag = _mx_arguments(org, "", size, color,
                                                       display)
        pad = _mx_padding(padding, org)
        collected = _mx_notes(notes)
        return [_mx_svg_document(text, pixels, colour, pad, flag, org,
                                 collected)
                for text in texts]
    return _mx_task("math_to_svg_batch", run, organism, multiplier)


def math_commands(organism=None, multiplier=1.0):
    """Every command understood, taken from the dictionary that defines them."""
    def run(org):
        names = _mx_supported_commands()
        org.stress(len(names) + 1)
        return names
    return _mx_task("math_commands", run, organism, multiplier)
