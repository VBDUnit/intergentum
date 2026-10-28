# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Named look-and-feel profiles, as dictionaries of concrete values.

A theme is a table of drawing choices, the way seaborn's axes_style is a set of
style parameters. 'clean' is the default: the look the well-regarded chart
styles share -- no top and right spines, a light grid on one axis, softer text,
a bolder title. 'default' reproduces matplotlib out of the box for a caller who
wants exactly that.

The values are the published ones: the greys and the grid colour from
seaborn's documented style parameters, the whole-figure tints and palettes from
matplotlib's 'ggplot' and 'fivethirtyeight' style sheets as shown in its style
reference. The tables are read-only once the module is loaded.
"""

from types import MappingProxyType

# hex greys seaborn uses: dark_gray = .15, light_gray = .8
_MX_DARK = "#262626"
_MX_LIGHT = "#cccccc"


_MX_THEMES = MappingProxyType({
    # matplotlib out of the box: all four spines, faint grid only if asked,
    # black-ish text.
    "default": MappingProxyType({
        "spines": ("left", "bottom", "right", "top"),
        "grid_axis": "both",
        "grid_color": "#b0b0b0",
        "grid_width": 0.8,
        "face": "#ffffff",
        "text_color": "#000000",
        "axis_color": "#000000",
        "title_bold": False,
        "title_align": "center",
        "palette": None,          # tab10, from the colour module
    }),
    # the look the beautiful themes share: open frame, soft grid, grey text,
    # bold left-aligned title. Opt-in via set_theme("clean").
    "clean": MappingProxyType({
        "spines": ("left", "bottom"),
        "grid_axis": "y",
        "grid_color": _MX_LIGHT,
        "grid_width": 0.8,
        "face": "#ffffff",
        "text_color": _MX_DARK,
        "axis_color": _MX_DARK,
        "title_bold": True,
        "title_align": "left",
        "palette": None,
    }),
    # ggplot: grey panel, white grid sunk behind the data.
    "ggplot": MappingProxyType({
        "spines": (),
        "grid_axis": "both",
        "grid_color": "#ffffff",
        "grid_width": 1.0,
        "face": "#e5e5e5",
        "text_color": "#555555",
        "axis_color": "#ffffff",
        "title_bold": True,
        "title_align": "center",
        "palette": ("#E24A33", "#348ABD", "#988ED5", "#777777", "#FBC15E",
                    "#8EBA42", "#FFB5B8"),
    }),
    # fivethirtyeight: light-grey whole figure, thick lines, no ticks.
    "fivethirtyeight": MappingProxyType({
        "spines": (),
        "grid_axis": "both",
        "grid_color": "#cbcbcb",
        "grid_width": 1.0,
        "face": "#f0f0f0",
        "text_color": "#3c3c3c",
        "axis_color": "#f0f0f0",
        "title_bold": True,
        "title_align": "left",
        "palette": ("#30a2da", "#fc4f30", "#e5ae38", "#6d904f", "#8b8b8b"),
    }),
})


def _mx_theme(name):
    return _MX_THEMES.get(name, _MX_THEMES["default"])


def _mx_theme_names():
    return tuple(sorted(_MX_THEMES))
