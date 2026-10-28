# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Colour parsing and the default cycle.

Every form matplotlib accepts is accepted here, because generated code uses all
of them. Internally a colour is an (r, g, b, a) tuple of ints 0..255: alpha is
carried separately because the emitter may have to pre-mix or split it.
"""

from types import MappingProxyType
import math

from ._errors import ColorError

# The default colour cycle: matplotlib's 'tab10', as listed in its colour
# documentation (C0..C9). Code written for matplotlib expects exactly these; a
# different colour reads as a bug rather than a choice.
_MX_CYCLE = (
    "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
    "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf",
)

# matplotlib's single-letter base colours, as documented.
_MX_SHORT = MappingProxyType({
    "b": "#0000ff", "g": "#008000", "r": "#ff0000", "c": "#00bfbf",
    "m": "#bf00bf", "y": "#bfbf00", "k": "#000000", "w": "#ffffff",
})

# Named colours with the values of the CSS Color Module Level 4 keyword table.
_MX_NAMES = MappingProxyType({
    "black": "#000000", "white": "#ffffff", "red": "#ff0000",
    "green": "#008000", "blue": "#0000ff", "yellow": "#ffff00",
    "cyan": "#00ffff", "magenta": "#ff00ff", "gray": "#808080",
    "grey": "#808080", "orange": "#ffa500", "purple": "#800080",
    "brown": "#a52a2a", "pink": "#ffc0cb", "lime": "#00ff00",
    "navy": "#000080", "teal": "#008080", "olive": "#808000",
    "maroon": "#800000", "silver": "#c0c0c0", "gold": "#ffd700",
    "indigo": "#4b0082", "violet": "#ee82ee", "salmon": "#fa8072",
    "khaki": "#f0e68c", "crimson": "#dc143c", "darkblue": "#00008b",
    "darkgreen": "#006400", "darkred": "#8b0000", "lightblue": "#add8e6",
    "lightgreen": "#90ee90", "lightgray": "#d3d3d3", "lightgrey": "#d3d3d3",
    # the rest of the commonly used CSS keywords (steelblue, coral, ...)
    "steelblue": "#4682b4", "coral": "#ff7f50", "tomato": "#ff6347",
    "chocolate": "#d2691e", "orangered": "#ff4500", "darkorange": "#ff8c00",
    "goldenrod": "#daa520", "darkgoldenrod": "#b8860b", "tan": "#d2b48c",
    "beige": "#f5f5dc", "ivory": "#fffff0", "wheat": "#f5deb3",
    "turquoise": "#40e0d0", "darkturquoise": "#00ced1", "aqua": "#00ffff",
    "aquamarine": "#7fffd4", "cadetblue": "#5f9ea0", "cornflowerblue": "#6495ed",
    "deepskyblue": "#00bfff", "dodgerblue": "#1e90ff", "royalblue": "#4169e1",
    "mediumblue": "#0000cd", "midnightblue": "#191970", "skyblue": "#87ceeb",
    "lightskyblue": "#87cefa", "powderblue": "#b0e0e6", "slateblue": "#6a5acd",
    "darkslateblue": "#483d8b", "mediumslateblue": "#7b68ee",
    "forestgreen": "#228b22", "seagreen": "#2e8b57", "mediumseagreen": "#3cb371",
    "limegreen": "#32cd32", "yellowgreen": "#9acd32", "olivedrab": "#6b8e23",
    "darkolivegreen": "#556b2f", "greenyellow": "#adff2f",
    "springgreen": "#00ff7f", "mediumspringgreen": "#00fa9a",
    "palegreen": "#98fb98", "darkseagreen": "#8fbc8f", "chartreuse": "#7fff00",
    "hotpink": "#ff69b4", "deeppink": "#ff1493", "lightpink": "#ffb6c1",
    "palevioletred": "#db7093", "mediumvioletred": "#c71585",
    "orchid": "#da70d6", "mediumorchid": "#ba55d3", "darkorchid": "#9932cc",
    "darkviolet": "#9400d3", "blueviolet": "#8a2be2", "plum": "#dda0dd",
    "thistle": "#d8bfd8", "lavender": "#e6e6fa", "fuchsia": "#ff00ff",
    "firebrick": "#b22222", "darkmagenta": "#8b008b", "darkcyan": "#008b8b",
    "sienna": "#a0522d", "peru": "#cd853f", "rosybrown": "#bc8f8f",
    "sandybrown": "#f4a460", "burlywood": "#deb887", "saddlebrown": "#8b4513",
    "slategray": "#708090", "slategrey": "#708090", "dimgray": "#696969",
    "dimgrey": "#696969", "darkgray": "#a9a9a9", "darkgrey": "#a9a9a9",
    "lightslategray": "#778899", "gainsboro": "#dcdcdc",
    "whitesmoke": "#f5f5f5", "snow": "#fffafa", "linen": "#faf0e6",
    "mistyrose": "#ffe4e1", "lightyellow": "#ffffe0", "lightcyan": "#e0ffff",
    "lightcoral": "#f08080", "indianred": "#cd5c5c", "darkkhaki": "#bdb76b",
    "mediumaquamarine": "#66cdaa", "mediumturquoise": "#48d1cc",
    "lightseagreen": "#20b2aa", "cornsilk": "#fff8dc", "moccasin": "#ffe4b5",
    "navajowhite": "#ffdead", "peachpuff": "#ffdab9", "lavenderblush": "#fff0f5",
    "azure": "#f0ffff", "aliceblue": "#f0f8ff", "honeydew": "#f0fff0",
    "mintcream": "#f5fffa", "ghostwhite": "#f8f8ff", "seashell": "#fff5ee",
    "oldlace": "#fdf5e6", "floralwhite": "#fffaf0", "papayawhip": "#ffefd5",
    "blanchedalmond": "#ffebcd", "bisque": "#ffe4c4", "antiquewhite": "#faebd7",
    "none": None,
})

# 'tab:blue' and friends name positions in the cycle, not standalone colours --
# resolving them to pure blue would look nothing like what the caller expects.
_MX_TAB = MappingProxyType({
    "blue": 0, "orange": 1, "green": 2, "red": 3, "purple": 4,
    "brown": 5, "pink": 6, "gray": 7, "grey": 7, "olive": 8, "cyan": 9,
})


def _mx_clamp255(value):
    if value < 0:
        return 0
    if value > 255:
        return 255
    return int(value)


def _mx_from_hex(text):
    shown = text if len(text) <= 40 else text[:37] + "..."
    body = text[1:]
    if len(body) == 3:
        body = "".join(ch * 2 for ch in body)
    if len(body) == 4:
        body = "".join(ch * 2 for ch in body)
    if len(body) == 6:
        body += "ff"
    if len(body) != 8:
        raise ColorError(
            "colour %r is not a valid hex form; use '#rgb', '#rrggbb' or "
            "'#rrggbbaa'" % shown)
    try:
        return tuple(int(body[i:i + 2], 16) for i in (0, 2, 4, 6))
    except ValueError:
        raise ColorError("colour %r contains non-hex digits" % shown)


def _mx_color(spec, organism=None):
    """Parse any accepted colour spec into (r, g, b, a) ints, or None for 'none'.

    Accepted: name, single letter, '#rgb'/'#rrggbb'/'#rrggbbaa', 'C0'..'C9',
    'tab:blue'-style, a grey level as a string ('0.5'), and (r,g,b[,a]) floats
    in 0..1 or ints in 0..255.

    A value that came from a caller is parsed with the caller's organism, which
    pays for its length before any work on it. Constants of the library itself
    and values already checked at the boundary are parsed without one.
    """
    if organism is not None:
        organism.stress(1)

    if spec is None:
        return None

    if isinstance(spec, (tuple, list)):
        if organism is not None:
            organism.stress(len(spec))
        if len(spec) not in (3, 4):
            raise ColorError(
                "colour tuple must have three or four components: (r,g,b) or "
                "(r,g,b,a)")
        for value in spec:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ColorError("colour components must be numbers, got %r"
                                 % (type(value).__name__,))
            if isinstance(value, float) and not math.isfinite(value):
                raise ColorError("colour components must be finite numbers")
        floats = all(isinstance(v, float) or v <= 1 for v in spec)
        scale = 255.0 if floats else 1.0
        parts = [_mx_clamp255(round(min(max(v, -1.0), 256.0) * scale))
                 for v in spec]
        if len(parts) == 3:
            parts.append(255)
        return tuple(parts)

    if not isinstance(spec, str):
        raise ColorError(
            "colour must be a name, '#rrggbb', (r,g,b) or (r,g,b,a), not %r"
            % (type(spec).__name__,))

    if organism is not None:
        organism.stress(len(spec) + 1)
    text = spec.strip()
    lowered = text.lower()

    if lowered.startswith("#"):
        return _mx_from_hex(lowered)

    if lowered.startswith("tab:"):
        name = lowered[4:]
        if name in _MX_TAB:
            return _mx_from_hex(_MX_CYCLE[_MX_TAB[name]])
        lowered = name

    if len(lowered) == 2 and lowered[0] == "c" and lowered[1].isdigit():
        return _mx_from_hex(_MX_CYCLE[int(lowered[1])])

    if lowered in _MX_NAMES:
        value = _MX_NAMES[lowered]
        if value is None:
            return None
        return _mx_from_hex(value)

    if lowered in _MX_SHORT:
        return _mx_from_hex(_MX_SHORT[lowered])

    if len(lowered) <= 32:
        try:
            level = float(lowered)
        except ValueError:
            level = None
        if level is not None and 0.0 <= level <= 1.0:
            grey = _mx_clamp255(round(level * 255))
            return (grey, grey, grey, 255)

    shown = spec if len(spec) <= 40 else spec[:37] + "..."
    raise ColorError(
        "colour %r is not recognised; use a name, '#rrggbb', 'C0'..'C9', a grey "
        "level like '0.5', or (r,g,b)" % shown)


def _mx_cycle_color(index):
    """Colour number `index` of the default cycle, wrapping round."""
    return _mx_from_hex(_MX_CYCLE[index % len(_MX_CYCLE)])


def _mx_to_hex(rgba):
    """(r,g,b,a) -> '#rrggbb'. Alpha is carried separately by the emitter."""
    if rgba is None:
        return "none"
    return "#%02x%02x%02x" % (rgba[0], rgba[1], rgba[2])


def _mx_alpha(rgba):
    """Alpha of a colour as a 0..1 float, or None when fully opaque."""
    if rgba is None or rgba[3] >= 255:
        return None
    return rgba[3] / 255.0
