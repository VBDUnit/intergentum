# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""The object model: what a formula IS, kept apart from how it is drawn.

A node declares its slots as data and nothing else. It has no draw method and
no knowledge of glyphs or coordinates; layout lives elsewhere and finds its
rule by the node's kind. Three things follow from that separation, and all
three are why it is worth the extra layer.

A new construct is added by registering a class, not by editing a traversal
that names types one by one. The tree can be asked questions other than
"what does this look like" -- which slots are empty, which commands were used,
is this valid. And measurement can be separated from placement, which is the
only way to lay out a matrix, where the width of a cell depends on the other
cells in its column.

The catalogue below is drawn from three independent sources that turn out to
agree: Office's OMML, MathML, and the noads of TeX. They differ in notation --
tagged slots, positional arguments, fields of a noad -- and not in substance.
"""

from ._errors import ModelError
from ._registry import _mx_Registry
from ._organism import _mx_org
from ._mathstyle import _MX_ATOM_BY_NAME, _MX_STYLE_RULES


class _mx_Slot:
    """One named place where content goes.

    `style` names a transition rule rather than holding a function, so the
    whole style table stays in one module and can be compared against the
    specification row by row.
    """

    __slots__ = ("name", "required", "style", "is_list", "role")

    def __init__(self, name, required=True, style="same", is_list=False,
                 role=None):
        if style not in _MX_STYLE_RULES:
            raise ModelError(
                "slot %r asks for style rule %r, which does not exist; known "
                "rules: %s" % (name, style, ", ".join(sorted(_MX_STYLE_RULES))))
        self.name = name
        self.required = required
        self.style = style
        self.is_list = is_list
        self.role = role

    def __repr__(self):
        return "Slot(%r%s%s)" % (self.name,
                                 "" if self.required else ", optional",
                                 ", list" if self.is_list else "")


_MX_REGISTRY = _mx_Registry("formula construct")


def _mx_construct(cls):
    """Register a construct. The registry is the only source of truth.

    Everything downstream -- parsing, validation, the published command list,
    the check that every kind has a layout rule -- reads this dictionary. A
    list written by hand always looks complete at the moment it is written.
    """
    kind = getattr(cls, "KIND", None)
    if cls.ATOM not in _MX_ATOM_BY_NAME:
        raise ModelError(
            "%s declares atom class %r; known classes: %s"
            % (cls.__name__, cls.ATOM, ", ".join(sorted(_MX_ATOM_BY_NAME))))
    seen = set()
    for slot in cls.SLOTS:
        if slot.name in seen:
            raise ModelError(
                "%s declares slot %r twice" % (cls.__name__, slot.name))
        seen.add(slot.name)
    return _MX_REGISTRY.add(kind, cls)


class _mx_MathNode:
    """Base of every construct."""

    KIND = None
    SLOTS = ()
    ATOM = "Ord"
    STRETCH = None          # see the stretching module; None = fixed size

    __slots__ = ("values", "literal")

    def __init__(self, literal=None, **values):
        declared = dict((slot.name, slot) for slot in self.SLOTS)
        for name in values:
            if name not in declared:
                raise ModelError(
                    "%s has no slot %r; it has: %s"
                    % (self.KIND, name,
                       ", ".join(s.name for s in self.SLOTS) or "none"))
        for slot in self.SLOTS:
            value = values.get(slot.name)
            if slot.required and value is None:
                raise ModelError(
                    "%s needs its %r slot filled" % (self.KIND, slot.name))
            if slot.is_list and value is not None and not isinstance(
                    value, (list, tuple)):
                raise ModelError(
                    "slot %r of %s takes a list" % (slot.name, self.KIND))
        self.values = values
        self.literal = literal

    def slot(self, name):
        return self.values.get(name)

    def children(self):
        """Every child node, flattened, in slot order. Used by generic walks."""
        out = []
        for slot in self.SLOTS:
            value = self.values.get(slot.name)
            if value is None:
                continue
            if slot.is_list:
                for item in value:
                    if isinstance(item, (list, tuple)):
                        out.extend(item)
                    else:
                        out.append(item)
            else:
                out.append(value)
        return out

    def walk(self, organism=None):
        """Depth-first traversal. Charges as it goes: a tree is work."""
        org = _mx_org(organism)
        org.stress(1)
        stack = [self]
        while stack:
            node = stack.pop()
            org.stress(1)
            yield node
            stack.extend(reversed(node.children()))

    def __repr__(self):
        if self.literal is not None:
            return "%s(%r)" % (self.KIND, self.literal)
        filled = [s.name for s in self.SLOTS if self.values.get(s.name) is not None]
        return "%s(%s)" % (self.KIND, ", ".join(filled))


# ------------------------------------------------------------- the catalogue

@_mx_construct
class _mx_Symbol(_mx_MathNode):
    """A single character. Its atom class comes from the symbol table."""
    KIND = "symbol"
    SLOTS = ()
    ATOM = "Ord"

    __slots__ = ("atom", "style_name")

    def __init__(self, literal, atom="Ord", style_name=None):
        _mx_MathNode.__init__(self, literal=literal)
        if atom not in _MX_ATOM_BY_NAME:
            raise ModelError("unknown atom class %r" % atom)
        self.atom = atom
        self.style_name = style_name


@_mx_construct
class _mx_Row(_mx_MathNode):
    """A sequence. Where inter-atom spacing is decided."""
    KIND = "row"
    SLOTS = (_mx_Slot("items", True, "same", is_list=True),)
    ATOM = "Ord"


@_mx_construct
class _mx_Scripts(_mx_MathNode):
    """Sub- and superscripts, including the two prescript corners."""
    KIND = "scripts"
    SLOTS = (
        _mx_Slot("base", True, "same", role="base"),
        _mx_Slot("sub", False, "subscript"),
        _mx_Slot("sup", False, "superscript"),
        _mx_Slot("presub", False, "subscript"),
        _mx_Slot("presup", False, "superscript"),
    )
    ATOM = "Ord"


@_mx_construct
class _mx_Fraction(_mx_MathNode):
    """Numerator over denominator; a rule thickness of zero gives \\binom."""
    KIND = "fraction"
    SLOTS = (
        _mx_Slot("num", True, "numerator"),
        _mx_Slot("den", True, "denominator"),
    )
    ATOM = "Ord"

    __slots__ = ("rule_thickness",)

    def __init__(self, rule_thickness=None, **values):
        _mx_MathNode.__init__(self, **values)
        self.rule_thickness = rule_thickness      # None = the font's default


@_mx_construct
class _mx_Radical(_mx_MathNode):
    KIND = "radical"
    SLOTS = (
        _mx_Slot("body", True, "cramped"),
        _mx_Slot("degree", False, "degree"),
    )
    ATOM = "Ord"
    STRETCH = "vertical"


@_mx_construct
class _mx_BigOp(_mx_MathNode):
    """Sum, product, integral: limits go above and below, or beside."""
    KIND = "bigop"
    SLOTS = (
        _mx_Slot("op", True, "same", role="base"),
        _mx_Slot("lower", False, "subscript", role="limit"),
        _mx_Slot("upper", False, "superscript", role="limit"),
    )
    ATOM = "Op"
    STRETCH = "scaled"

    __slots__ = ("limits",)

    def __init__(self, limits=None, **values):
        _mx_MathNode.__init__(self, **values)
        # None = follow the symbol's own habit (sums stack, integrals do not)
        self.limits = limits


@_mx_construct
class _mx_Delimited(_mx_MathNode):
    """\\left ... \\right: becomes an Inner atom whatever it contains."""
    KIND = "delimited"
    SLOTS = (
        _mx_Slot("body", True, "same", is_list=True),
    )
    ATOM = "Inner"
    STRETCH = "vertical"

    __slots__ = ("left", "right")

    def __init__(self, left=None, right=None, **values):
        _mx_MathNode.__init__(self, **values)
        self.left = left            # None = an empty delimiter, as in \left.
        self.right = right


@_mx_construct
class _mx_Accent(_mx_MathNode):
    """Hat, tilde, vector. Wide variants stretch across the base."""
    KIND = "accent"
    SLOTS = (_mx_Slot("base", True, "cramped", role="base"),)
    ATOM = "Ord"
    STRETCH = "horizontal"

    __slots__ = ("accent", "wide", "under")

    def __init__(self, accent=None, wide=False, under=False, **values):
        _mx_MathNode.__init__(self, **values)
        self.accent = accent
        self.wide = wide
        self.under = under


@_mx_construct
class _mx_Overline(_mx_MathNode):
    """A rule above or below the content."""
    KIND = "overline"
    SLOTS = (_mx_Slot("body", True, "cramped"),)
    ATOM = "Ord"
    STRETCH = "rule"

    __slots__ = ("under",)

    def __init__(self, under=False, **values):
        _mx_MathNode.__init__(self, **values)
        self.under = under


@_mx_construct
class _mx_GroupChar(_mx_MathNode):
    """A horizontal brace over or under, with an optional label."""
    KIND = "groupchar"
    SLOTS = (
        _mx_Slot("body", True, "same"),
        _mx_Slot("label", False, "superscript", role="limit"),
    )
    ATOM = "Ord"
    STRETCH = "horizontal"

    __slots__ = ("char", "under")

    def __init__(self, char=None, under=False, **values):
        _mx_MathNode.__init__(self, **values)
        self.char = char
        self.under = under


@_mx_construct
class _mx_Matrix(_mx_MathNode):
    """Rows of cells. The construct that forces two-pass layout."""
    KIND = "matrix"
    SLOTS = (_mx_Slot("rows", True, "same", is_list=True),)
    ATOM = "Ord"

    __slots__ = ("align",)

    def __init__(self, align="center", **values):
        _mx_MathNode.__init__(self, **values)
        self.align = align


@_mx_construct
class _mx_Aligned(_mx_MathNode):
    """Equations aligned on a marked column, as in `aligned`."""
    KIND = "aligned"
    SLOTS = (_mx_Slot("rows", True, "same", is_list=True),)
    ATOM = "Ord"


@_mx_construct
class _mx_Function(_mx_MathNode):
    """\\sin, \\log, \\operatorname: upright, and an Op for spacing."""
    KIND = "function"
    SLOTS = (
        _mx_Slot("arg", False, "same"),
    )
    ATOM = "Op"

    __slots__ = ("name", "takes_limits")

    def __init__(self, name=None, takes_limits=False, **values):
        _mx_MathNode.__init__(self, **values)
        self.name = name
        self.takes_limits = takes_limits


@_mx_construct
class _mx_Phantom(_mx_MathNode):
    """Occupies space without being drawn; \\smash zeroes a measurement."""
    KIND = "phantom"
    SLOTS = (_mx_Slot("body", True, "same"),)
    ATOM = "Ord"

    __slots__ = ("keep_width", "keep_height", "keep_depth")

    def __init__(self, keep_width=True, keep_height=True, keep_depth=True,
                 **values):
        _mx_MathNode.__init__(self, **values)
        self.keep_width = keep_width
        self.keep_height = keep_height
        self.keep_depth = keep_depth


@_mx_construct
class _mx_Space(_mx_MathNode):
    KIND = "space"
    SLOTS = ()
    ATOM = "Ord"

    __slots__ = ("amount",)

    def __init__(self, amount=0.0):
        _mx_MathNode.__init__(self)
        self.amount = amount        # fraction of an em, may be negative


@_mx_construct
class _mx_StyleChange(_mx_MathNode):
    """Forces a style or a font variant on its content."""
    KIND = "style"
    SLOTS = (_mx_Slot("body", True, "same"),)
    ATOM = "Ord"

    __slots__ = ("force_style", "variant")

    def __init__(self, force_style=None, variant=None, **values):
        _mx_MathNode.__init__(self, **values)
        self.force_style = force_style
        self.variant = variant


@_mx_construct
class _mx_Overlay(_mx_MathNode):
    """Two things drawn in the same place: \\not, cancellation strokes.

    Its own construct rather than a flag, because it is the one place where
    the children of a box are allowed to overlap, and that exception should be
    visible in the model instead of hiding inside a boolean.
    """
    KIND = "overlay"
    SLOTS = (
        _mx_Slot("base", True, "same", role="base"),
        _mx_Slot("over", True, "same"),
    )
    ATOM = "Ord"
