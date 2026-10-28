# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microplotlib: charts and formulas as SVG, in pure Python.

Charts go through a Session, which carries the familiar pyplot names:

    from microplotlib import Session
    plt = Session()
    plt.plot([1, 2, 3], [4, 1, 9])
    svg = plt.savefig("chart.svg")      # the SVG text; nothing is written

Formulas are standalone calls: math_to_svg, math_to_fragment, math_metrics,
math_to_svg_batch, math_commands.

Every call is guarded by the safety system: a request that is too costly ends
in SerotoninBurnout or CortisolBurnout, malformed arguments in InputError.
Heavy honest work raises `multiplier` (0 to 1000) on Session or on a formula
call. Every exception raised is a MicroplotlibError.
"""

from ._errors import (MicroplotlibError, InputError, ColorError,
                      ColormapError, ProjectionError, FormulaError, LexError,
                      ParseError, ModelError, LayoutError, BoxError,
                      StretchError, StateError, Burnout, SerotoninBurnout,
                      CortisolBurnout, InternalError)
from ._organism import Organism
from ._session import Session, linspace, arange
from ._figure import _mx_Figure, _mx_Axes
from ._artist import _mx_Artist, _MX_ARTISTS
from ._projection import _mx_Projection, _mx_FrameSpec, _MX_PROJECTIONS
from ._transforms import _mx_Bounds
from ._backend import _mx_Style
from ._mathapi import (math_metrics, math_to_fragment, math_to_svg,
                       math_to_svg_batch, math_commands)
from ._mathmodel import _MX_REGISTRY
from ._mathlayout import _MX_RULES

__version__ = "1.0.0"

# The classes a caller meets, under their public names. Figure and Axes come
# from a Session; Artist, Projection, FrameSpec, Bounds and Style are what a
# custom artist or projection is built from.
Figure = _mx_Figure
Axes = _mx_Axes
Artist = _mx_Artist
Projection = _mx_Projection
FrameSpec = _mx_FrameSpec
Bounds = _mx_Bounds
Style = _mx_Style

# Registration happens while the library is imported; from here on the
# registries are only read.
_MX_ARTISTS.seal()
_MX_PROJECTIONS.seal()
_MX_REGISTRY.seal()
_MX_RULES.seal()
