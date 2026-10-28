# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Single place that turns a number into SVG text.

Every coordinate in the output goes through here. Two reasons it is one
function and not a scattered f-string: determinism (the same input must give
byte-identical output) and size (two decimals instead of seventeen shrinks a
dense chart several times over).
"""

from ._errors import InternalError

_MX_DECIMALS = 2
_MX_SCALE = 100          # 10 ** _MX_DECIMALS
# From 2**52 up every double is a whole number, so it is written as one,
# exactly, and never multiplied by the scale (which could overflow).
_MX_WHOLE = 4503599627370496.0


def _mx_num(value):
    """Format a coordinate: at most two decimals, no exponent, no -0.

    Rounding is half-away-from-zero, not Python's half-to-even: a separate
    "collapse anything tiny to zero" threshold used to fight with banker's
    rounding at exactly the half-way point, so there is one rule and no
    threshold. Values whose binary representation sits just under a half (0.145
    is really 0.14499...) round down; that is honest and, more importantly,
    identical on every run.
    """
    if value != value or value in (float("inf"), float("-inf")):
        # NaN/inf must never reach the output; callers are expected to filter,
        # this is the last line of defence and it fails loudly.
        raise InternalError("a coordinate is not a finite number")
    # Nothing is clamped here: geometry far off the canvas is clipped by the
    # backend before it is written, so a number that arrives is a true one.
    if value >= _MX_WHOLE or value <= -_MX_WHOLE:
        return "%d" % int(value)
    shifted = value * _MX_SCALE
    if shifted >= 0:
        scaled = int(shifted + 0.5)
    else:
        scaled = int(shifted - 0.5)
    if scaled == 0:
        return "0"
    neg = scaled < 0
    if neg:
        scaled = -scaled
    whole, frac = divmod(scaled, _MX_SCALE)
    if frac == 0:
        text = str(whole)
    else:
        digits = "%02d" % frac
        digits = digits.rstrip("0")
        text = "%d.%s" % (whole, digits)
    if neg:
        return "-" + text
    return text
