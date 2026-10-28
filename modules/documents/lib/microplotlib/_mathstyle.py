# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""The eight maths styles, their transitions and the inter-atom spacing table.

Everything here is a table, not a branch. Two reasons. The transitions are
already written down in the specification, so encoding them as data lets a test
compare the code against the spec row by row -- which is exactly the check that
was missing when the transition for scripts was implemented as "level plus one"
and silently produced exponents the same size as their base. And the spacing
table is genuinely a table in TeX; expressing it as conditionals would obscure
that.

Styles are numbered 0..7 so a transition is a lookup, not a computation:

    0 D    1 D'    2 T    3 T'    4 S    5 S'    6 SS    7 SS'

where the primed variants are "cramped": used under a radical rule, in a
denominator and in a subscript, where a superscript must not rise as far.
"""

from types import MappingProxyType
from ._errors import InternalError
from ._organism import _mx_org

_MX_D, _MX_DC, _MX_T, _MX_TC, _MX_S, _MX_SC, _MX_SS, _MX_SSC = range(8)

# Size of each style as a fraction of the base size. Display and text are the
# same size; only the script levels shrink, and scriptscript is the floor.
_MX_STYLE_SIZE = (1.0, 1.0, 1.0, 1.0, 0.7, 0.7, 0.5, 0.5)

# Transitions, indexed by the current style. Compare with the table in the
# specification: one row there is one column here.
_MX_TO_NUMERATOR = (_MX_T, _MX_TC, _MX_S, _MX_SC, _MX_SS, _MX_SSC,
                    _MX_SS, _MX_SSC)
_MX_TO_DENOMINATOR = (_MX_TC, _MX_TC, _MX_SC, _MX_SC, _MX_SSC, _MX_SSC,
                      _MX_SSC, _MX_SSC)
_MX_TO_SUPERSCRIPT = (_MX_S, _MX_SC, _MX_S, _MX_SC, _MX_SS, _MX_SSC,
                      _MX_SS, _MX_SSC)
_MX_TO_SUBSCRIPT = (_MX_SC, _MX_SC, _MX_SC, _MX_SC, _MX_SSC, _MX_SSC,
                    _MX_SSC, _MX_SSC)
_MX_TO_CRAMPED = (_MX_DC, _MX_DC, _MX_TC, _MX_TC, _MX_SC, _MX_SC,
                  _MX_SSC, _MX_SSC)
# A degree of a radical is always set in the smallest style.
_MX_TO_DEGREE = (_MX_SSC,) * 8
# Slots that simply carry the style through (row contents, delimiter bodies).
_MX_TO_SAME = tuple(range(8))

# Slot style rules are looked up by name, so a construct declares "numerator"
# rather than importing a function.
_MX_STYLE_RULES = MappingProxyType({
    "same": _MX_TO_SAME,
    "numerator": _MX_TO_NUMERATOR,
    "denominator": _MX_TO_DENOMINATOR,
    "superscript": _MX_TO_SUPERSCRIPT,
    "subscript": _MX_TO_SUBSCRIPT,
    "cramped": _MX_TO_CRAMPED,
    "degree": _MX_TO_DEGREE,
})


def _mx_style_apply(rule, style):
    """Style of a slot, given the parent style and the slot's rule name."""
    table = _MX_STYLE_RULES.get(rule)
    if table is None:
        raise InternalError("unknown style rule %r; known rules: %s"
                       % (rule, ", ".join(sorted(_MX_STYLE_RULES))))
    return table[style]


def _mx_style_size(style):
    return _MX_STYLE_SIZE[style]


def _mx_is_display(style):
    return style in (_MX_D, _MX_DC)


def _mx_is_cramped(style):
    return bool(style & 1)


def _mx_is_tight(style):
    """Script and scriptscript: medium and thick spacing is suppressed there."""
    return style >= _MX_S


# --------------------------------------------------------------- atom classes

_MX_ORD, _MX_OP, _MX_BIN, _MX_REL, _MX_OPEN, _MX_CLOSE, _MX_PUNCT, _MX_INNER = \
    range(8)

_MX_ATOM_NAMES = ("Ord", "Op", "Bin", "Rel", "Open", "Close", "Punct", "Inner")
_MX_ATOM_BY_NAME = MappingProxyType(dict((name, index)
                        for index, name in enumerate(_MX_ATOM_NAMES)))

# Space between adjacent atoms, in eighteenths of an em:
#   0 none, 1 thin (3/18), 2 medium (4/18), 3 thick (5/18).
# -1 marks a pair that cannot occur; reaching it means the reclassification in
# _mx_reclassify was skipped.
_MX_IMPOSSIBLE = -1
_MX_SPACING = (
    #        Ord Op  Bin Rel Open Close Punct Inner
    (          0,  1,  2,  3,  0,   0,    0,    1),   # Ord
    (          1,  1, -1,  3,  0,   0,    0,    1),   # Op
    (          2,  2, -1, -1,  2,  -1,   -1,    2),   # Bin
    (          3,  3, -1,  0,  3,   0,    0,    3),   # Rel
    (          0,  0, -1,  0,  0,   0,    0,    0),   # Open
    (          0,  1,  2,  3,  0,   0,    0,    1),   # Close
    (          1,  1, -1,  1,  1,   1,    1,    1),   # Punct
    (          1,  1,  2,  3,  1,   0,    1,    1),   # Inner
)

_MX_MU = (0.0, 3.0 / 18.0, 4.0 / 18.0, 5.0 / 18.0)


def _mx_spacing(left, right, style):
    """Space between two adjacent atoms, as a fraction of an em.

    Medium and thick spacing disappears in script styles; thin survives. A pair
    marked impossible means the caller skipped reclassification, so it fails
    loudly rather than silently inserting nothing.
    """
    code = _MX_SPACING[left][right]
    if code == _MX_IMPOSSIBLE:
        raise InternalError(
            "atom pair %s followed by %s cannot occur; reclassify the binary "
            "operator first" % (_MX_ATOM_NAMES[left], _MX_ATOM_NAMES[right]))
    if code >= 2 and _mx_is_tight(style):
        return 0.0
    return _MX_MU[code]


# Binary operators become ordinary when there is nothing on the left for them
# to bind: at the start of a list, or right after one of these.
_MX_BIN_KILLERS = (_MX_OP, _MX_BIN, _MX_REL, _MX_OPEN, _MX_PUNCT)
# ... and when what follows cannot be a right operand.
_MX_BIN_ORPHANS = (_MX_REL, _MX_CLOSE, _MX_PUNCT)


def _mx_reclassify(atoms, organism=None):
    """Turn binary operators into ordinary ones where they cannot bind.

    This is the rule that sets `-x` without spaces and `a-b` with medium ones.
    Runs over the whole row before any spacing is computed.
    """
    org = _mx_org(organism)
    org.stress(1)
    org.stress(len(atoms) + 1)
    out = list(atoms)
    for index, atom in enumerate(out):
        if atom != _MX_BIN:
            continue
        if index == 0 or out[index - 1] in _MX_BIN_KILLERS:
            out[index] = _MX_ORD
            continue
        if index + 1 < len(out) and out[index + 1] in _MX_BIN_ORPHANS:
            out[index] = _MX_ORD
    return out
