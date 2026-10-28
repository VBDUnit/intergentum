<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# microplotlib

Charts and mathematical formulas as SVG text, in pure Python with the standard
library only. No files are read or written, no windows are opened, nothing is
rasterised: every call takes values and returns text or numbers.

## Charts

Charts are built in a `Session`, which carries the familiar pyplot names:

```python
from microplotlib import Session

with Session() as plt:
    plt.plot([1, 2, 3], [4, 1, 9], "o-", label="sales")
    plt.title(r"Growth, $\Delta = 5\%$")
    plt.legend()
    svg = plt.savefig("chart.svg")      # the SVG text; nothing is written
```

A session keeps the current figure and axes, the look for new figures and the
seaborn-style theme. Sessions are independent of each other; there is no
module-level state. A session belongs to one task and one thread at a time.

- **Session**: `figure`, `subplots`, `subplot`, `gcf`, `gca`, `sca`, `close`,
  `end`, `savefig`, `show`, `tight_layout`, `set_style_profile`, `linspace`,
  `arange`, and the plotting and labelling calls on the current axes (`plot`,
  `scatter`, `bar`, `barh`, `hist`, `pie`, `imshow`, `contour`, `contourf`,
  `fill_between`, `step`, `errorbar`, `stackplot`, `boxplot`, `violinplot`,
  `quiver`, `hexbin`, `axhline`, `axvline`, `text`, `title`, `xlabel`,
  `ylabel`, `xlim`, `ylim`, `xscale`, `yscale`, `xticks`, `grid`, `legend`,
  `bar_label`, `highlight`, `set_number_format`).
- **Figure**: `add_axes`, `add_subplot` (also `111` form and
  `projection="polar"` or `"3d"`), `add_grid`, `get_axes`, `to_svg`,
  `savefig`, `close`, and the list `warnings`.
- **Axes**: the plotting calls above under their `Axes` names (`set_title`,
  `set_xlim`, ...), plus `heatmap`, `plot_surface`, `plot_wireframe`,
  `plot_surface_spherical`, `bar3d`, `plot3D`, `scatter3D`, `view_init`,
  `add_artist`.
- **session.sns**: `lineplot`, `scatterplot`, `barplot`, `histplot`,
  `kdeplot`, `heatmap`, `boxplot`, `violinplot`, `set_theme`. Data is given
  as sequences or as a dict of columns.

Looks: `clean` (default), `default` (matplotlib's), `ggplot`,
`fivethirtyeight`. Number formats on axes: `plain`, `percent`, `eng`,
`compact` (1.2M), `currency:<symbol>`, or a template such as `{x:,.0f}`.

Keyword arguments the library does not use are not an error: they are listed
in the figure's `warnings`, so code written for matplotlib keeps running and
nothing disappears silently.

`linspace` and `arange` also exist at module level for code that expects the
numpy names.

## Formulas

```python
from microplotlib import math_to_svg, math_metrics
svg = math_to_svg(r"\int_0^1 x^2\,dx = \frac{1}{3}", size=20)
width, height, depth = math_metrics(r"\sqrt{a^2+b^2}")
```

`math_to_svg`, `math_to_fragment` (a group to embed, with its measurements),
`math_metrics` (sizes only), `math_to_svg_batch` (several formulas as one
task) and `math_commands` (every command understood). Formulas in `$...$`
inside any chart label are typeset the same way.

A formula with a slip in it (an unknown command, a brace left open, `\left`
without `\right`) is still drawn, as TeX would draw it after its complaint.
The remarks are not lost: pass a list as `notes=` to any `math_*` call and
they are added to it; in a chart they go to the figure's `warnings`.

## Limits on work and memory

Each task -- a session, or one formula call -- has a budget of work and a
ceiling on the memory it holds at once. Every call spends some of the budget,
and large requests are paid for by their size before any of the work is done.
When the budget runs out the task raises `SerotoninBurnout`; when an
allocation would pass the memory ceiling it raises `CortisolBurnout` and
nothing is allocated. Closing a figure or ending a session gives its memory
back.

The defaults let ordinary and heavy charts through: a line of 200 000 points,
a 500x500 heatmap, a kernel density estimate over 100 000 values, a formula of
several thousand characters. A caller with heavier honest work raises the
multiplier, which scales both the budget and the ceiling:

```python
Session(multiplier=20)                     # 0 to 1000; 1 is the default
math_to_svg(source, multiplier=5)
```

A host that keeps its own accounting passes it instead
(`Session(organism=...)`, `math_to_svg(..., organism=...)`): an object with
`stress(n)`, `charge(n)` and `release(n)`. The library then charges that
object, and its exhaustion is the host's own exception.

## Errors

Every exception raised is a `MicroplotlibError`:

- `InputError` (also a `ValueError`) -- a malformed argument; subclasses
  `ColorError`, `ColormapError`, `ProjectionError`, `FormulaError` (with
  `LexError`, `ParseError`, `ModelError`, `LayoutError`, `BoxError`,
  `StretchError`);
- `Burnout` -- the safety system refused; `SerotoninBurnout` or
  `CortisolBurnout`, with `.hormone` and `.operation`;
- `StateError` -- the session has ended or the figure is closed;
- `InternalError` -- the library failed where it should not; the original
  exception is its cause. Always a bug.

## Extending

A custom plot type subclasses `Artist` and is added with
`axes.add_artist(instance)`; a custom coordinate system subclasses
`Projection` and is passed as `add_axes(rect, projection=TheClass)`. The
built-in registries are fixed once the library is imported.

## What it does not do

- Output is SVG only; there is no raster or PDF output.
- A working subset of matplotlib and seaborn: no `twinx`, `colorbar`,
  `annotate` arrows, date axes, `symlog`, figure-level seaborn functions
  (`relplot`, `catplot`, `FacetGrid`, `pairplot`), or pandas objects.
- 3D is drawn by sorting polygons far to near: two surfaces that cut through
  each other show artefacts at the cut, as in matplotlib's own 3D toolkit.
- Formulas use one typeface. No line breaking of long formulas.

## Glyph data

The formula glyphs are derived from the font DejaVu Math TeX Gyre 2.37 (DejaVu
fonts project). The notice that applies to them is in `_fontdata_math.py`.
