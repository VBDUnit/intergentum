# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Colour maps: mapping a value in [0,1] to a colour.

Two families matter and they are not interchangeable. A sequential map runs
low-to-high through steadily rising lightness -- viridis is the perceptually
uniform default, and the reason jet is refused: jet's lightness is not
monotone, so it invents banding the data does not have. A diverging map has a
neutral middle and two contrasting ends, for data with a meaningful centre like
profit and loss.

Each map is a short table of anchor colours; a value is placed by linear
interpolation between the two nearest anchors in sRGB. A handful of anchors is
enough because the anchors themselves were chosen to be perceptually even.
"""

from types import MappingProxyType
from ._errors import ColormapError

# Source of viridis and plasma: the colormaps by Nathaniel J. Smith, Stefan van
# der Walt and Eric Firing (2015), published as 256-entry tables with
# matplotlib and dedicated to the public domain under CC0. The anchors below
# are entries of those tables at even intervals, rounded to three decimals.

# viridis: perceptually uniform, monotone lightness; eleven anchors.
_MX_VIRIDIS = (
    (0.267, 0.005, 0.329), (0.283, 0.141, 0.458), (0.254, 0.265, 0.530),
    (0.207, 0.372, 0.553), (0.164, 0.471, 0.558), (0.128, 0.567, 0.551),
    (0.135, 0.659, 0.518), (0.267, 0.749, 0.441), (0.478, 0.821, 0.318),
    (0.741, 0.873, 0.150), (0.993, 0.906, 0.144),
)

# plasma: another uniform sequential map, warmer; nine anchors.
_MX_PLASMA = (
    (0.050, 0.030, 0.528), (0.294, 0.011, 0.631), (0.489, 0.012, 0.658),
    (0.660, 0.134, 0.588), (0.797, 0.280, 0.470), (0.900, 0.425, 0.353),
    (0.973, 0.585, 0.255), (0.993, 0.759, 0.156), (0.940, 0.975, 0.131),
)

# coolwarm: diverging, blue-white-red, for data with a centre. Source: K.
# Moreland, "Diverging Color Maps for Scientific Visualization" (ISVC 2009),
# the smooth cool-warm map, ends RGB (59, 76, 192) and (180, 4, 38); the
# anchors are samples of that map at even intervals.
_MX_COOLWARM = (
    (0.230, 0.299, 0.754), (0.406, 0.537, 0.934), (0.603, 0.731, 0.999),
    (0.788, 0.846, 0.939), (0.917, 0.832, 0.767), (0.968, 0.718, 0.612),
    (0.925, 0.517, 0.417), (0.796, 0.281, 0.276), (0.706, 0.016, 0.150),
)

# a plain grey ramp
_MX_GRAY = ((1.0, 1.0, 1.0), (0.0, 0.0, 0.0))

_MX_COLORMAPS = MappingProxyType({
    "viridis": _MX_VIRIDIS,
    "plasma": _MX_PLASMA,
    "coolwarm": _MX_COOLWARM,
    "gray": _MX_GRAY,
    "grey": _MX_GRAY,
})

# jet is refused on purpose: its lightness is not monotone, so it fabricates
# contours the data does not contain and is poor for colour-vision deficiency.
_MX_REFUSED = ("jet", "rainbow", "hsv")


def _mx_get_colormap(name):
    if name in _MX_REFUSED:
        raise ColormapError(
            "colormap %r is not offered: its lightness is not monotone, which "
            "invents banding and fails for colour blindness; use 'viridis' for "
            "ordered data or 'coolwarm' for data with a centre" % name)
    table = _MX_COLORMAPS.get(name)
    if table is None:
        raise ColormapError(
            "no colormap named %r; available: %s"
            % (name, ", ".join(sorted(_MX_COLORMAPS))))
    return table


def _mx_sample(table, fraction):
    """Colour at `fraction` in [0,1] along a table, linearly interpolated."""
    if fraction <= 0.0:
        anchor = table[0]
        return _mx_rgb(anchor)
    if fraction >= 1.0:
        anchor = table[-1]
        return _mx_rgb(anchor)
    scaled = fraction * (len(table) - 1)
    lo = int(scaled)
    hi = min(lo + 1, len(table) - 1)
    weight = scaled - lo
    a = table[lo]
    b = table[hi]
    return _mx_rgb((a[0] + (b[0] - a[0]) * weight,
                    a[1] + (b[1] - a[1]) * weight,
                    a[2] + (b[2] - a[2]) * weight))


def _mx_rgb(triple):
    return (max(0, min(255, int(round(triple[0] * 255)))),
            max(0, min(255, int(round(triple[1] * 255)))),
            max(0, min(255, int(round(triple[2] * 255)))),
            255)


def _mx_colormap_color(name, fraction):
    return _mx_sample(_mx_get_colormap(name), fraction)
