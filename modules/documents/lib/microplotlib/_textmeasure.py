# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Measuring plain text by the baked font's own advances.

The layout needs to know how wide a label is to reserve room and to size a
legend box. A flat constant per character is close but wrong for wide letters
like 'm' and narrow ones like 'i', which is what let a 'd' spill out of a legend
box measured that way. The baked metrics table already holds a real advance for
every glyph, so measuring against it is both more accurate and free of a second
guess.

The baked font is the maths font, and plain labels are drawn in a sans font, so
the widths are close but not identical. That is acceptable here: the label is
emitted as <text> and rendered in whatever font the viewer has, and the measured
width only reserves space, which is taken generously anyway. What matters is that
a wide word reserves more than a narrow one, which per-glyph advances give and a
constant does not.
"""

from ._organism import _mx_org
from ._mathfont import _mx_font

# Fallback advance in em for a glyph the font does not carry, so an exotic
# character still reserves something rather than zero.
_MX_FALLBACK_ADVANCE = 0.55


def _mx_measure_text(text, size, organism=None):
    """Width of a plain string at a pixel size, from real glyph advances."""
    org = _mx_org(organism)
    org.stress(len(text) // 32 + 1)
    font = _mx_font()
    units = 0.0
    for char in text:
        metrics = font.metrics(ord(char))
        if metrics is not None:
            units += metrics.advance
        else:
            units += _MX_FALLBACK_ADVANCE * font.upem
    return units / font.upem * size
