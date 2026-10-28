# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Layout: turning the object model into boxes.

Two passes, and the reason for them is a matrix. The width of a cell depends on
the other cells in its column, which is a constraint running across the tree
rather than up it, so a single bottom-up recursion cannot satisfy it. The same
shape of problem appears with a wide accent, which has to take the width of a
base that has not been measured yet, and with a delimiter, which has to take the
height of its contents.

So a rule may lay its children out, look at the resulting boxes, and only then
decide where they go -- measurement and placement are separate steps in the code
even when a construct is simple enough not to need the separation.

Rules live in a registry keyed by the construct's kind, mirroring the model's
own registry. At import time every registered construct must have a rule; a
missing one is an error then, not on the first formula that uses it.
"""

from ._errors import LayoutError
from ._registry import _mx_Registry
from ._organism import _mx_org
from ._mathalpha import _mx_resolve
from ._mathconst import _MX_DEFAULT_CONSTANTS, _MX_THIN_SPACE
from ._mathmodel import _mx_Symbol
from ._mathbox import (_mx_Box, _mx_hbox, _mx_vbox, _mx_centred, _mx_glyph_box,
                       _mx_ink_bbox,
                       _mx_rule_box, _mx_kern_box, _mx_phantom_box)
from ._mathstretch import _mx_choose, _mx_delimiter_target
from ._mathstyle import (_mx_style_apply, _mx_style_size, _mx_is_display,
                         _mx_spacing, _mx_reclassify, _MX_ATOM_BY_NAME)


class _mx_GlyphMetrics:
    """What layout needs to know about one glyph. Supplied by the font.

    `low` and `high` are where the ink actually is, and they are not the same
    as depth and height: a combining accent has no depth at all yet its ink
    starts well above the baseline, so anything positioned by the origin ends
    up floating. Height and depth stay for measuring a line; low and high are
    for placing a mark against something else.
    """

    __slots__ = ("name", "advance", "low", "high", "italic",
                 "accent_attach", "extended")

    def __init__(self, name, advance, high, depth=None, italic=0.0,
                 accent_attach=None, extended=False, low=None):
        self.name = name
        self.advance = advance
        self.high = high
        self.low = low if low is not None else (-depth if depth else 0.0)
        self.italic = italic
        self.accent_attach = accent_attach
        self.extended = extended

    @property
    def height(self):
        return max(0.0, self.high)

    @property
    def depth(self):
        return max(0.0, -self.low)


class _mx_Context:
    """Everything a rule needs that is not the node itself.

    `font` answers `metrics(codepoint)` with a _mx_GlyphMetrics or None. Keeping
    it behind a method rather than a table means the baked glyph blob can stay
    unopened until a formula actually needs a shape.
    """

    __slots__ = ("font", "constants", "organism", "trace", "variant")

    def __init__(self, font, constants=None, organism=None, variant="italic"):
        self.font = font
        self.constants = constants or _MX_DEFAULT_CONSTANTS
        self.organism = _mx_org(organism)
        self.trace = []
        self.variant = variant

    def note(self, message):
        """Record a decision taken for this call. Not for standing facts."""
        self.organism.stress(1)
        if len(self.trace) < 32:
            self.trace.append(message)


# ----------------------------------------------------------------- registry

_MX_RULES = _mx_Registry("layout rule")


def _mx_rule(kind):
    def register(function):
        return _MX_RULES.add(kind, function)
    return register


def _mx_layout(node, style, ctx, target=None):
    """Lay a node out. `target` carries a size requested by the parent."""
    ctx.organism.stress(1)
    rule = _MX_RULES.get(node.KIND)
    if rule is None:
        raise LayoutError(
            "no layout rule for construct %r; registered rules: %s"
            % (node.KIND, ", ".join(_MX_RULES.names())))
    with ctx.organism.descend():
        box = rule(node, style, ctx, target)
    return box.check(node.KIND)


# -------------------------------------------------------------------- rules

@_mx_rule("symbol")
def _mx_layout_symbol(node, style, ctx, target=None):
    scale = _mx_style_size(style)
    variant = node.style_name or ctx.variant
    codepoint = _mx_resolve(node.literal, variant)
    metrics = ctx.font.metrics(codepoint)
    if metrics is None:
        # Never draw a wrong-but-visible glyph: fall back to upright, and if
        # that is missing too, occupy the space honestly and say so.
        fallback = _mx_resolve(node.literal, "upright")
        metrics = ctx.font.metrics(fallback)
        if metrics is None:
            ctx.note("no glyph for %r" % node.literal)
            width = ctx.constants.upem * 0.5 * scale
            return _mx_Box(width, width, 0.0)
        ctx.note("%r has no %s form" % (node.literal, variant))
    return _mx_glyph_box(metrics.name, metrics.advance, metrics.height,
                         metrics.depth, scale)


@_mx_rule("space")
def _mx_layout_space(node, style, ctx, target=None):
    return _mx_kern_box(node.amount * ctx.constants.upem
                        * _mx_style_size(style))


@_mx_rule("style")
def _mx_layout_style(node, style, ctx, target=None):
    inner = node.force_style if node.force_style is not None else style
    if node.variant:
        saved = ctx.variant
        ctx.variant = node.variant
        try:
            return _mx_layout(node.slot("body"), inner, ctx, target)
        finally:
            ctx.variant = saved
    return _mx_layout(node.slot("body"), inner, ctx, target)


@_mx_rule("phantom")
def _mx_layout_phantom(node, style, ctx, target=None):
    inner = _mx_layout(node.slot("body"), style, ctx)
    ghost = _mx_phantom_box(inner)
    if not node.keep_width:
        ghost.width = 0.0
    if not node.keep_height:
        ghost.height = 0.0
    if not node.keep_depth:
        ghost.depth = 0.0
    return ghost


def _mx_atom_of(node, ctx):
    """Atom class of a node, for spacing. Symbols carry their own."""
    name = getattr(node, "atom", None) or node.ATOM
    return _MX_ATOM_BY_NAME[name]


@_mx_rule("row")
def _mx_layout_row(node, style, ctx, target=None):
    """A sequence, with the spacing that makes it read as mathematics.

    Reclassification runs over the whole row before any gap is computed,
    because whether a minus is binary depends on what stands to its left.
    """
    items = node.slot("items") or []
    if not items:
        return _mx_Box()
    ctx.organism.stress(len(items) + 1)

    boxes = [_mx_layout(child, style, ctx) for child in items]
    classes = _mx_reclassify([_mx_atom_of(child, ctx) for child in items],
                             ctx.organism)

    scale = _mx_style_size(style)
    gaps = []
    for index in range(len(boxes) - 1):
        amount = _mx_spacing(classes[index], classes[index + 1], style)
        gaps.append(amount * ctx.constants.upem * scale)
    return _mx_hbox(boxes, gaps, organism=ctx.organism)


@_mx_rule("fraction")
def _mx_layout_fraction(node, style, ctx, target=None):
    """Numerator over denominator, rule on the axis.

    The gaps are minimums, not offsets. A numerator that is tall must be pushed
    further up than the nominal shift, and a rule that only applies the nominal
    shift lets nested fractions collide with the rule above them -- which looks
    entirely plausible in the numbers.
    """
    consts = ctx.constants
    scale = _mx_style_size(style)
    numerator = _mx_layout(node.slot("num"),
                           _mx_style_apply("numerator", style), ctx)
    denominator = _mx_layout(node.slot("den"),
                             _mx_style_apply("denominator", style), ctx)

    thickness = node.rule_thickness
    if thickness is None:
        thickness = consts.rule_thickness
    thickness *= scale
    axis = consts.axis * scale

    if thickness > 0:
        shift_up = consts.numerator_shift(style) * scale
        shift_down = consts.denominator_shift(style) * scale
        gap_num = consts.numerator_gap(style) * scale
        gap_denom = consts.denominator_gap(style) * scale
        rule_top = axis + thickness / 2.0
        rule_bottom = axis - thickness / 2.0
        # enforce the minimum clearances
        if shift_up - numerator.depth < rule_top + gap_num:
            shift_up = rule_top + gap_num + numerator.depth
        if -shift_down + denominator.height > rule_bottom - gap_denom:
            shift_down = denominator.height - rule_bottom + gap_denom
    else:
        # \binom and friends: no rule, a single gap between the two
        shift_up = consts.stack_top_shift(style) * scale
        shift_down = consts.stack_bottom_shift(style) * scale
        gap = consts.stack_gap(style) * scale
        clearance = (shift_up - numerator.depth) - (denominator.height
                                                    - shift_down)
        if clearance < gap:
            deficit = (gap - clearance) / 2.0
            shift_up += deficit
            shift_down += deficit

    # TeX wraps a fraction in null delimiters, which is where the air on either
    # side comes from; without it the fraction is a third of an em too narrow
    # and neighbours crowd the rule.
    pad = consts.null_delimiter_space * scale
    width = max(numerator.width, denominator.width) + pad * 2
    entries = [(_mx_centred(numerator, width), shift_up),
               (_mx_centred(denominator, width), -shift_down)]
    if thickness > 0:
        rule = _mx_rule_box(width - pad, thickness, axis - thickness / 2.0)
        entries.append((_mx_centred(rule, width), 0.0))
    box = _mx_vbox(entries, axis=axis, organism=ctx.organism)
    return box


@_mx_rule("scripts")
def _mx_layout_scripts(node, style, ctx, target=None):
    """Sub- and superscripts, reconciled against each other.

    Italic correction moves the superscript right and leaves the subscript
    alone. Variables are set in italic by convention, so this applies almost
    everywhere; without it every exponent sits under the overhang of its base.
    """
    consts = ctx.constants
    scale = _mx_style_size(style)
    base_node = node.slot("base")
    base = _mx_layout(base_node, style, ctx)

    italic = 0.0
    if getattr(base_node, "KIND", None) == "symbol":
        codepoint = _mx_resolve(base_node.literal,
                                base_node.style_name or ctx.variant)
        metrics = ctx.font.metrics(codepoint)
        if metrics is not None:
            italic = metrics.italic * scale

    sup_node = node.slot("sup")
    sub_node = node.slot("sub")
    sup = sub = None
    if sup_node is not None:
        sup = _mx_layout(sup_node, _mx_style_apply("superscript", style), ctx)
    if sub_node is not None:
        sub = _mx_layout(sub_node, _mx_style_apply("subscript", style), ctx)

    sup_shift = sub_shift = 0.0
    if sup is not None:
        sup_shift = consts.superscript_shift(style) * scale
        sup_shift = max(sup_shift,
                        base.height - consts.superscript_baseline_drop * scale,
                        sup.depth + consts.superscript_bottom_min * scale)
    if sub is not None:
        sub_shift = consts.subscript_shift(sup is not None) * scale
        sub_shift = max(sub_shift,
                        base.depth + consts.subscript_baseline_drop * scale,
                        sub.height - consts.subscript_top_max * scale)

    if sup is not None and sub is not None:
        clearance = (sup_shift - sup.depth) - (sub.height - sub_shift)
        needed = consts.script_gap * scale
        if clearance < needed:
            sub_shift += needed - clearance
            # having pushed the subscript down, check the superscript did not
            # end up too low in the process
            bottom = sup_shift - sup.depth
            floor = consts.superscript_bottom_min * scale
            if bottom < floor:
                sup_shift += floor - bottom

    # Two different allowances, and both are real: SpaceAfterScript is the
    # font's own air after a script, \scriptspace is TeX's addition to the
    # width of the script box. Leaving the second out makes every script four
    # percent narrow, which compounds up a tower of exponents.
    after = (consts.space_after_script + consts.script_space) * scale
    script_width = 0.0
    entries = [(base, 0.0)]
    if sup is not None:
        placed = _mx_Box(sup.width, sup.height, sup.depth, sup.axis, True,
                         sup.shifted(base.width + italic, 0.0))
        entries.append((placed, sup_shift))
        script_width = max(script_width, italic + sup.width + after)
    if sub is not None:
        placed = _mx_Box(sub.width, sub.height, sub.depth, sub.axis, True,
                         sub.shifted(base.width, 0.0))
        entries.append((placed, -sub_shift))
        script_width = max(script_width, sub.width + after)

    box = _mx_vbox(entries, axis=base.axis, organism=ctx.organism)
    box.width = base.width + script_width
    return box


# ------------------------------------------------- stretched constructs

def _mx_place_plan(plan, ctx, scale, bottom):
    """Turn a stretch plan into box items, with the ink bottom at `bottom`.

    Positioning is by the ink, not by the origin: a radical descends below its
    own baseline, so offsetting by plus its lowest point instead of minus drops
    the whole sign by its descender -- which looks like the sign hanging under
    the formula and is easy to mistake for a spacing problem.
    """
    items = []
    width = 0.0
    height = 0.0
    if plan.kind in ("variant", "single"):
        name = plan.glyph
        metrics = ctx.font.metrics_by_name(name)
        if metrics is None:
            return [], 0.0, 0.0
        items.append((0.0, bottom + metrics.depth * scale, "glyph",
                      (name, scale)))
        width = metrics.advance * scale
        height = (metrics.height + metrics.depth) * scale
        return items, width, height

    for piece, offset in zip(plan.pieces, plan.offsets):
        metrics = ctx.font.metrics_by_name(piece.glyph)
        if metrics is None:
            continue
        items.append((0.0, bottom + offset * scale + metrics.depth * scale,
                      "glyph", (piece.glyph, scale)))
        width = max(width, metrics.advance * scale)
    return items, width, plan.size * scale


@_mx_rule("radical")
def _mx_layout_radical(node, style, ctx, target=None):
    """Cover the content, then lay the vinculum onto the sign by its bbox.

    The rule is not the delimiter rule: a bracket reaches about ninety percent
    of its content, a radical covers all of it plus the clearance, or the bar
    cuts into what is underneath.

    The join is done by reading the placed sign's ink bounding box and matching
    the bar to it, not by computing the bar's position from constants. Computing
    it was the mistake: the sign's origin, the bottom of its ink and the height
    of its ink sit in different relations for a ready glyph and for an assembled
    one, so a bar positioned from those numbers drifted by a different amount in
    different formulas. Two conditions define the join and both come from one
    coordinate system -- the sign's own bbox after it has been placed:

        the bar's top edge sits on the sign's ink top;
        the bar's left edge sits at the sign's ink right.
    """
    consts = ctx.constants
    scale = _mx_style_size(style)
    body = _mx_layout(node.slot("body"),
                      _mx_style_apply("cramped", style), ctx)

    gap = consts.radical_gap(style) * scale
    rule = consts.radical_rule * scale
    ascender = consts.radical_ascender * scale
    axis = consts.axis * scale

    needed = (body.height + body.depth + gap + rule) / max(scale, 1e-9)
    plan = _mx_choose(ctx.font.stretch(0x221A), needed, ctx.organism)
    if plan.capped:
        ctx.note("radical taller than the font provides")

    # Place the sign first, then measure it. Everything after keys off the
    # measurement, so there is one coordinate system and no drift.
    sign_items, sign_width, sign_height = _mx_place_plan(plan, ctx, scale, 0.0)
    top = max(axis + sign_height / 2.0, body.height + gap + rule)
    bottom = top - sign_height
    sign_box = _mx_Box(sign_width, 0.0, 0.0, 0.0, True,
                       [(x, y + bottom, k, p) for (x, y, k, p) in sign_items])
    ink = _mx_ink_bbox(sign_box, ctx.font)
    if ink is None:
        ink = (0.0, bottom, sign_width, bottom + sign_height)
    _ix0, _iy0, ink_right, ink_top = ink

    # the two join conditions, straight from the bbox
    bar_top = ink_top
    bar_bottom = bar_top - rule
    bar_left = ink_right

    items = list(sign_box.items)
    items.append((bar_left, bar_bottom, "rule",
                  (sign_width + body.width - bar_left, rule)))
    body_lift = bar_top - rule - gap - body.height
    items.extend(body.shifted(sign_width, body_lift))

    lead = 0.0
    degree = node.slot("degree")
    if degree is not None:
        index_box = _mx_layout(degree, _mx_style_apply("degree", style), ctx)
        raise_by = (consts.radical_degree_raise / 100.0) * sign_height
        before = consts.radical_kern_before_degree * scale
        after = consts.radical_kern_after_degree * scale
        lead = max(0.0, before + index_box.width + after)
        items = [(x + lead, y, k, p) for (x, y, k, p) in items]
        items.extend(index_box.shifted(before, bottom + raise_by))

    return _mx_Box(lead + sign_width + body.width,
                   max(bar_top + ascender, body.height + body_lift),
                   max(body.depth - body_lift, -bottom),
                   axis, True, items)


@_mx_rule("overline")
def _mx_layout_overline(node, style, ctx, target=None):
    consts = ctx.constants
    scale = _mx_style_size(style)
    body = _mx_layout(node.slot("body"),
                      _mx_style_apply("cramped", style), ctx)
    if node.under:
        gap = consts.underbar_gap * scale
        rule = consts.underbar_rule * scale
        extra = consts.underbar_descender * scale
        y = -body.depth - gap
        items = list(body.items)
        items.append((0.0, y, "rule", (body.width, rule)))
        return _mx_Box(body.width, body.height, body.depth + gap + rule + extra,
                       body.axis, True, items)
    gap = consts.overbar_gap * scale
    rule = consts.overbar_rule * scale
    extra = consts.overbar_ascender * scale
    y = body.height + gap + rule
    items = list(body.items)
    items.append((0.0, y, "rule", (body.width, rule)))
    return _mx_Box(body.width, y + extra, body.depth, body.axis, True, items)


@_mx_rule("delimited")
def _mx_layout_delimited(node, style, ctx, target=None):
    """A bracketed group. The pair is sized once, together.

    Sizing each side against the content independently is what makes a left
    bracket taller than its right partner: one of them may have a ready-made
    variant of the right size while the other has to be assembled, and the two
    answers differ. So the required size is computed once and handed to both.
    """
    consts = ctx.constants
    scale = _mx_style_size(style)
    inner = _mx_layout_row_items(node.slot("body") or [], style, ctx)

    axis = consts.axis * scale
    needed = _mx_delimiter_target(inner.height, inner.depth, axis,
                                  consts.delimiter_factor,
                                  consts.delimiter_shortfall * scale)
    needed /= max(scale, 1e-9)

    sides = []
    for codepoint in (node.left, node.right):
        if codepoint is None:
            sides.append(_mx_kern_box(consts.null_delimiter_space * scale))
            continue
        plan = _mx_choose(ctx.font.stretch(codepoint), needed, ctx.organism)
        if plan.capped:
            ctx.note("delimiter taller than the font provides")
        items, width, height = _mx_place_plan(plan, ctx, scale, 0.0)
        # A delimiter is centred on the axis, not on the baseline: half of it
        # goes above and half below, whatever the content did.
        shift = axis - height / 2.0
        sides.append(_mx_Box(width, height + shift, -shift, axis, True,
                             [(x, y + shift, k, p) for (x, y, k, p) in items]))

    return _mx_hbox([sides[0], inner, sides[1]], organism=ctx.organism)


def _mx_layout_row_items(items, style, ctx):
    """Shared by row and delimited: a sequence with its spacing."""
    if not items:
        return _mx_Box()
    boxes = [_mx_layout(child, style, ctx) for child in items]
    classes = _mx_reclassify([_mx_atom_of(child, ctx) for child in items],
                             ctx.organism)
    scale = _mx_style_size(style)
    gaps = []
    for index in range(len(boxes) - 1):
        amount = _mx_spacing(classes[index], classes[index + 1], style)
        gaps.append(amount * ctx.constants.upem * scale)
    return _mx_hbox(boxes, gaps, organism=ctx.organism)


@_mx_rule("bigop")
def _mx_layout_bigop(node, style, ctx, target=None):
    """A large operator, with its limits above and below or beside it.

    Which of the two happens is a property of the symbol, not of the style
    alone: a sum stacks its limits in display and moves them beside in line,
    while an integral keeps them beside even in display.
    """
    consts = ctx.constants
    scale = _mx_style_size(style)
    op_node = node.slot("op")
    op_box = _mx_layout(op_node, style, ctx)

    # in display the operator takes its larger shape
    if _mx_is_display(style) and getattr(op_node, "literal", None):
        codepoint = _mx_resolve(op_node.literal, "upright")
        recipe = ctx.font.stretch(codepoint)
        if recipe is not None and recipe.variants:
            plan = _mx_choose(recipe, consts.display_operator_min_height,
                              ctx.organism)
            items, width, height = _mx_place_plan(plan, ctx, scale, 0.0)
            if items:
                metrics = ctx.font.metrics_by_name(plan.glyph or "")
                depth = metrics.depth * scale if metrics else 0.0
                op_box = _mx_Box(width, height - depth, depth,
                                 consts.axis * scale, True,
                                 [(x, y - depth, k, p)
                                  for (x, y, k, p) in items])

    axis = consts.axis * scale
    # centre the operator on the axis
    centre_shift = axis - (op_box.height - op_box.depth) / 2.0
    op_box = _mx_Box(op_box.width, op_box.height + centre_shift,
                     op_box.depth - centre_shift, axis, True,
                     op_box.shifted(0.0, centre_shift))

    lower_node = node.slot("lower")
    upper_node = node.slot("upper")
    stacked = node.limits
    if stacked is None:
        stacked = _mx_is_display(style) and getattr(op_node, "limits_default",
                                                    True)

    lower = upper = None
    if lower_node is not None:
        lower = _mx_layout(lower_node, _mx_style_apply("subscript", style),
                           ctx)
    if upper_node is not None:
        upper = _mx_layout(upper_node, _mx_style_apply("superscript", style),
                           ctx)

    if not stacked:
        scripts = _mx_Scripts_like(op_box, lower, upper, consts, scale, ctx,
                                   italic=_mx_italic_of(op_node, ctx, scale))
        return scripts

    width = op_box.width
    if upper is not None:
        width = max(width, upper.width)
    if lower is not None:
        width = max(width, lower.width)

    entries = [(_mx_centred(op_box, width), 0.0)]
    air = consts.limit_extra_air * scale
    if upper is not None:
        shift = max(op_box.height + consts.upper_limit_gap * scale
                    + upper.depth,
                    consts.upper_limit_rise * scale + op_box.height)
        entries.append((_mx_centred(upper, width), shift))
    if lower is not None:
        drop = max(op_box.depth + consts.lower_limit_gap * scale
                   + lower.height,
                   consts.lower_limit_drop * scale + op_box.depth)
        entries.append((_mx_centred(lower, width), -drop))
    box = _mx_vbox(entries, axis=axis, organism=ctx.organism)
    # air above the top limit and below the bottom one, which is TeX's
    # big_op_spacing5 and has no OpenType equivalent
    if upper is not None:
        box.height += air
    if lower is not None:
        box.depth += air
    return box


def _mx_italic_of(node, ctx, scale):
    if getattr(node, "KIND", None) != "symbol":
        return 0.0
    metrics = ctx.font.metrics(_mx_resolve(node.literal,
                                           node.style_name or ctx.variant))
    return metrics.italic * scale if metrics else 0.0


def _mx_Scripts_like(base, sub, sup, consts, scale, ctx, italic=0.0):
    """Place the limits of a large operator beside it.

    The rule differs from ordinary scripts, and the difference is easy to miss.
    For an ordinary base the superscript moves right by the italic correction
    and the box grows accordingly. For a large operator the subscript moves
    LEFT by it instead, and the width does not grow: the slanted stroke of an
    integral already leans over the space the lower limit occupies.
    """
    sup_shift = sub_shift = 0.0
    if sup is not None:
        sup_shift = max(consts.superscript_shift(0) * scale,
                        base.height - consts.superscript_baseline_drop * scale,
                        sup.depth + consts.superscript_bottom_min * scale)
    if sub is not None:
        sub_shift = max(consts.subscript_shift(sup is not None) * scale,
                        base.depth + consts.subscript_baseline_drop * scale,
                        sub.height - consts.subscript_top_max * scale)
    after = (consts.space_after_script + consts.script_space) * scale
    entries = [(base, 0.0)]
    extra = 0.0
    if sup is not None:
        entries.append((_mx_Box(sup.width, sup.height, sup.depth, sup.axis,
                                True, sup.shifted(base.width, 0.0)),
                        sup_shift))
        extra = max(extra, sup.width)
    if sub is not None:
        entries.append((_mx_Box(sub.width, sub.height, sub.depth, sub.axis,
                                True, sub.shifted(base.width - italic, 0.0)),
                        -sub_shift))
        extra = max(extra, sub.width - italic)
    extra += after
    box = _mx_vbox(entries, axis=base.axis, organism=ctx.organism)
    box.width = base.width + extra
    return box


# ------------------------------------------------- remaining constructs

@_mx_rule("function")
def _mx_layout_function(node, style, ctx, target=None):
    r"""\sin, \log and the rest: upright letters, and an Op for spacing."""
    scale = _mx_style_size(style)
    letters = [_mx_layout(_mx_symbol_upright(ctx, char), style, ctx)
               for char in (node.name or "")]
    name_box = _mx_hbox(letters, organism=ctx.organism)
    argument = node.slot("arg")
    if argument is None:
        return name_box
    gap = _MX_THIN_SPACE * scale
    arg_box = _mx_layout(argument, style, ctx)
    return _mx_hbox([name_box, arg_box], [gap], organism=ctx.organism)


def _mx_symbol_upright(ctx, char):
    return _mx_Symbol(char, atom="Ord", style_name="upright")


@_mx_rule("accent")
def _mx_layout_accent(node, style, ctx, target=None):
    """A mark over the base, centred on where the base wants it.

    Centring on half the width is wrong for anything slanted: a font records a
    top accent attachment point precisely because the visual centre of an
    italic letter is not its middle. Wide accents are a different mechanism
    again -- they grow horizontally to the width of the base, which is why the
    base has to be measured before the accent can be chosen.
    """
    consts = ctx.constants
    scale = _mx_style_size(style)
    base = _mx_layout(node.slot("base"),
                      _mx_style_apply("cramped", style), ctx)

    codepoint = node.accent
    if codepoint is None:
        return base

    if node.wide:
        recipe = ctx.font.stretch(codepoint, horizontal=True)
        plan = _mx_choose(recipe, base.width / max(scale, 1e-9), ctx.organism)
        if plan.capped:
            ctx.note("accent wider than the font provides")
        name = plan.glyph
        metrics = ctx.font.metrics_by_name(name) if name else None
    else:
        metrics = ctx.font.metrics(codepoint)
        name = metrics.name if metrics else None
    if metrics is None:
        ctx.note("no accent glyph for U+%04X" % codepoint)
        return base

    accent_width = metrics.advance * scale
    ink_low = metrics.low * scale
    ink_high = metrics.high * scale

    # where the base wants its mark, and where the accent carries its own
    base_point = _mx_accent_point(node.slot("base"), ctx, base, scale)
    accent_point = metrics.accent_attach
    if accent_point is None:
        accent_point = metrics.advance / 2.0
    offset = base_point - accent_point * scale

    items = list(base.items)
    if node.under:
        # ink top just below the base
        top = -base.depth
        shift = top - ink_high
        items.append((offset, shift, "glyph", (name, scale)))
        depth = base.depth + (ink_high - ink_low)
        height = base.height
    else:
        # Marks over short letters line up with each other rather than each
        # hugging its own letter, so a hat over x and a hat over a sit at the
        # same level; a tall base pushes its mark up from there.
        target = max(base.height, consts.accent_base_height * scale)
        shift = target - ink_low
        items.append((offset, shift, "glyph", (name, scale)))
        depth = base.depth
        height = max(base.height, shift + ink_high)
    width = max(base.width, offset + accent_width)
    return _mx_Box(width, height, depth, base.axis, True, items)


def _mx_accent_point(base_node, ctx, base_box, scale):
    """Where a mark should sit over this base, horizontally."""
    if getattr(base_node, "KIND", None) == "symbol":
        metrics = ctx.font.metrics(
            _mx_resolve(base_node.literal,
                        base_node.style_name or ctx.variant))
        if metrics is not None and metrics.accent_attach is not None:
            return metrics.accent_attach * scale
    return base_box.width / 2.0


@_mx_rule("groupchar")
def _mx_layout_groupchar(node, style, ctx, target=None):
    """A brace stretched over or under a group, with an optional label."""
    consts = ctx.constants
    scale = _mx_style_size(style)
    body = _mx_layout(node.slot("body"), style, ctx)

    plan = _mx_choose(ctx.font.stretch(node.char, horizontal=True),
                      body.width / max(scale, 1e-9), ctx.organism)
    if plan.capped:
        ctx.note("group character wider than the font provides")
    name = plan.glyph
    metrics = ctx.font.metrics_by_name(name) if name else None
    if metrics is None:
        return body

    ink_low = metrics.low * scale
    ink_high = metrics.high * scale
    brace_span = ink_high - ink_low
    brace_width = metrics.advance * scale
    offset = (body.width - brace_width) / 2.0
    gap = consts.overbar_gap * scale

    items = list(body.items)
    label = node.slot("label")
    if node.under:
        top = -body.depth - gap
        items.append((offset, top - ink_high, "glyph", (name, scale)))
        depth = body.depth + gap + brace_span
        height = body.height
        if label is not None:
            label_box = _mx_layout(label, _mx_style_apply("subscript", style),
                                   ctx)
            items.extend(label_box.shifted(
                (body.width - label_box.width) / 2.0,
                -depth - gap - label_box.height))
            depth += gap + label_box.height + label_box.depth
    else:
        bottom = body.height + gap
        items.append((offset, bottom - ink_low, "glyph", (name, scale)))
        height = bottom + brace_span
        depth = body.depth
        if label is not None:
            label_box = _mx_layout(label,
                                   _mx_style_apply("superscript", style), ctx)
            items.extend(label_box.shifted(
                (body.width - label_box.width) / 2.0, height + gap))
            height += gap + label_box.height + label_box.depth
    return _mx_Box(body.width, height, depth, body.axis, True, items)


@_mx_rule("overlay")
def _mx_layout_overlay(node, style, ctx, target=None):
    """Two things in the same place: a stroke through a relation, a circle on
    an integral. The one construct whose children are meant to overlap, which
    is why it is a construct and not a flag."""
    base = _mx_layout(node.slot("base"), style, ctx)
    over = _mx_layout(node.slot("over"), style, ctx)
    offset = (base.width - over.width) / 2.0
    items = list(base.items)
    items.extend(over.shifted(offset, 0.0))
    return _mx_Box(max(base.width, over.width),
                   max(base.height, over.height),
                   max(base.depth, over.depth), base.axis, True, items)


def _mx_grid(rows, style, ctx, column_align):
    """Measure every cell, then place them. The two passes, made literal.

    A cell cannot be positioned until the widest cell in its column is known,
    and that is a constraint running across the tree rather than up it. So the
    first loop only measures and the second only places; nothing is laid out
    twice.
    """
    consts = ctx.constants
    scale = _mx_style_size(style)
    ctx.organism.stress(len(rows) + 1)

    measured = []
    for row_nodes in rows:
        ctx.organism.stress(len(row_nodes) + 1)
        measured.append([_mx_layout(cell, style, ctx) for cell in row_nodes])

    columns = max((len(row) for row in measured), default=0)
    widths = [0.0] * columns
    for row in measured:
        for index, cell in enumerate(row):
            if cell.width > widths[index]:
                widths[index] = cell.width

    column_gap = consts.upem * 0.9 * scale
    row_gap = consts.upem * 0.35 * scale

    heights = [max((cell.height for cell in row), default=0.0)
               for row in measured]
    depths = [max((cell.depth for cell in row), default=0.0)
              for row in measured]

    total_height = 0.0
    baselines = []
    for index, row in enumerate(measured):
        if index:
            total_height += depths[index - 1] + row_gap
        total_height += heights[index]
        baselines.append(total_height)
    # centre the whole grid on the axis
    span = total_height + (depths[-1] if depths else 0.0)
    axis = consts.axis * scale
    top = axis + span / 2.0

    items = []
    width = 0.0
    for row_index, row in enumerate(measured):
        y = top - baselines[row_index]
        x = 0.0
        for index, cell in enumerate(row):
            align = column_align(index)
            if align == "right":
                pad = widths[index] - cell.width
            elif align == "left":
                pad = 0.0
            else:
                pad = (widths[index] - cell.width) / 2.0
            items.extend(cell.shifted(x + pad, y))
            x += widths[index]
            if index < columns - 1:
                x += column_gap
        width = max(width, x)
    return _mx_Box(width, top, span - top, axis, True, items)


@_mx_rule("matrix")
def _mx_layout_matrix(node, style, ctx, target=None):
    alignment = node.align
    return _mx_grid(node.slot("rows") or [], style, ctx,
                    lambda index: alignment)


@_mx_rule("aligned")
def _mx_layout_aligned(node, style, ctx, target=None):
    """Equations lined up on a marked column: odd columns right, even left,
    so the relation signs form a straight edge."""
    return _mx_grid(node.slot("rows") or [], style, ctx,
                    lambda index: "right" if index % 2 == 0 else "left")
