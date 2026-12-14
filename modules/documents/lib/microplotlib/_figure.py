# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Axes and Figure: the orchestration.

Axes holds the artists, the limits, the scales and the legend, and knows the
order things happen in: autoscale, then ticks, then measure the labels to find
the margins, then build the projection, then let each artist draw itself. It
does not know how a line is drawn or how a polar system works -- those live in
the artist and the projection. This is the same separation the formula engine
used: the thing that owns the pieces is not the thing that knows how each piece
is rendered.

Figure is the page: a grid of axes, the layout, and the single method that turns
it all into SVG. Axes are placed in fixed rectangles of a grid; there is no
constraint solver moving them to fit their labels.
"""

import math
import re
from contextlib import contextmanager
from functools import wraps

from ._errors import InputError, ColorError, StateError
from ._organism import _mx_public
from ._numfmt import _mx_num
from ._backend import _mx_Backend, _mx_Style
from ._color import _mx_color
from ._cmap import _mx_get_colormap
from ._projection import _mx_projection_class, _mx_View
from ._validate import (_mx_numbers, _mx_matrix, _mx_real, _mx_count, _mx_text,
                        _mx_labels, _mx_positions, _mx_choice, _mx_flag,
                        _mx_length, _mx_items)
from ._transforms import _mx_Bounds
from ._ticker import (_mx_MaxNLocator, _mx_LogLocator, _mx_make_formatter,
                      _mx_format)
from ._artist import (_mx_Artist, _mx_Line2D, _mx_Scatter, _mx_Bars, _mx_Fill,
                      _mx_Step, _mx_ErrorBar, _mx_Hist, _mx_Pie, _mx_Heatmap,
                      _mx_Contour, _mx_Surface, _mx_Scatter3D, _mx_Bar3D,
                      _mx_Line3D, _mx_Quiver, _mx_AxLine, _mx_Stack,
                      _mx_BoxPlot, _mx_Violin, _mx_Hexbin, _mx_BarLabel, _MX_DASHES)
from ._transforms import _mx_finite, _mx_safe_range
from ._coords3d import _mx_spherical_grid
from ._richtext import _mx_draw_rich, _mx_measure_rich
from ._themes import _mx_theme, _mx_theme_names

_MX_LINESTYLES = tuple(_MX_DASHES)
# Live memory of one artist object with its attributes, before its data.
_MX_ARTIST_BYTES = 512
# Axes, its layout, style and artist collections, before data.
_MX_AXES_BYTES = 4096

# text metrics: a rough advance per character at a given size, good enough to
# reserve margins. A constant width keeps the font tables out of plain axis
# labels, and margins are taken generously anyway.
_MX_CHAR_W = 0.55
# a unit circle for legend marker samples, matching the artist marker
_MX_LEGEND_DOT = ("M 1 0 C 1 0.5523 0.5523 1 0 1 C -0.5523 1 -1 0.5523 -1 0 "
                  "C -1 -0.5523 -0.5523 -1 0 -1 C 0.5523 -1 1 -0.5523 1 0 Z")
_MX_ASCENT = 0.72
_MX_DESCENT = 0.22


def _mx_text_width(text, size):
    return len(text) * size * _MX_CHAR_W


# Live memory of one warning line beyond its characters: the string object,
# its list slot and its entry in the set that keeps lines unique.
_MX_WARNING_BYTES = 160
# Work and live memory of one histogram bin: counting into it, its edge and
# height kept in lists, and its share of the drawing before it is drawn.
_MX_BIN_COST = 24
_MX_BIN_BYTES = 96
# Characters of a keyword name quoted in a warning.
_MX_KEY_SHOWN = 40


def _mx_key(key):
    """A keyword name as quoted in a warning, cut short if it is long."""
    text = str(key)
    if len(text) > _MX_KEY_SHOWN:
        text = text[:_MX_KEY_SHOWN - 3] + "..."
    return repr(text)


def _mx_series(method):
    @wraps(method)
    def change(self, *args, **kwargs):
        with self._series_change():
            return method(self, *args, **kwargs)
    return _mx_public(change)


class _mx_Axes:
    """One plotting area."""

    __slots__ = ("figure", "rect_fraction", "artists", "xlim", "ylim",
                 "xscale", "yscale", "projection_class", "title", "xlabel",
                 "ylabel", "grid_on", "grid_axis", "legend_on", "legend_loc", "_legend_bytes",
                 "xticks_override", "yticks_override", "_tick_style", "_tick_notes", "_labels", "_left", "_right",
                 "_last_rect", "categories", "_palette_counter",
                 "_text_notes", "_bar_labels_mode", "_bar_labels_fmt",
                 "_highlight", "xformat", "yformat", "_view_angles")

    def __init__(self, figure, rect_fraction, projection_class):
        self.figure = figure
        self.rect_fraction = rect_fraction        # (l, b, w, h) in 0..1
        self.artists = []
        self.xlim = None
        self.ylim = None
        self.xscale = "linear"
        self.yscale = "linear"
        self.projection_class = projection_class
        self.title = None
        self.xlabel = None
        self.ylabel = None
        self.grid_on = False
        self.grid_axis = "both"
        self.legend_on = False
        self.legend_loc = "best"
        self._legend_bytes = 0
        self.xticks_override = self.yticks_override = None
        self._left = self._right = None
        self._last_rect = None
        self._tick_style = {"x": {}, "y": {}}
        self._tick_notes = {"x": {}, "y": {}}
        self._labels = {}
        self.categories = {}
        self._palette_counter = 0
        self._text_notes = []
        self._view_angles = (30.0, -60.0)
        # bar value labels: 'auto' shows them until there are too many bars to
        # read, 'on' always, 'off' never. Auto by default in the clean look,
        # because a labelled bar reads without the axis, but fifty histogram
        # bins would collide.
        self._bar_labels_mode = "auto"
        self._bar_labels_fmt = None
        self._highlight = None
        self.xformat = None
        self.yformat = None

    # ----------------------------------------------------- boundary helpers

    def _mx_live_organism(self):
        return self.figure._mx_live_organism()

    @property
    def _org(self):
        return self.figure.organism

    def _accept(self, method, kwargs, names):
        """Record keyword arguments the method does not understand.

        They do not stop the call: code written for matplotlib passes many
        options this library does not draw, and refusing them would break it.
        They are listed in the figure's warnings instead of vanishing.
        """
        for key in kwargs:
            if key not in names:
                self.figure._mx_ignored(method, key)

    def _numbers(self, values, name, allow_none=False):
        return _mx_numbers(values, name, self._org, self.figure, allow_none)

    def _pair(self, xs, ys, xname="x", yname="y"):
        x = self._numbers(xs, xname)
        y = self._numbers(ys, yname)
        if len(x) != len(y):
            raise InputError("%s and %s must have the same length, got %d and "
                             "%d" % (xname, yname, len(x), len(y)))
        return x, y

    @contextmanager
    def _series_change(self):
        """Guard append-only data until the caller has built the result.

        Scopes may nest. Each one owns only its new entries and allocations.
        Existing series must be updated only after all fallible work is done.
        """
        figure = self.figure
        baseline = figure._live
        count = len(self.artists)
        notes = len(self._text_notes)
        warnings = len(figure.warnings)
        grid = self.grid_on, self.grid_axis
        sizes = {key: len(values) for key, values in self.categories.items()}
        try:
            yield
        except BaseException:
            self.grid_on, self.grid_axis = grid
            del self.artists[count:]
            del self._text_notes[notes:]
            while len(figure.warnings) > warnings:
                figure._warned.discard(figure.warnings.pop())
            for key in tuple(self.categories):
                if key not in sizes:
                    del self.categories[key]
                    continue
                values = self.categories[key]
                while len(values) > sizes[key]:
                    values.popitem()
            figure._mx_drop(figure._live - baseline)
            raise

    def _series_pair(self, xs, ys, yname="y"):
        # Category names belong to the axes even after a line changes data.
        # Keep their index separate from the replaceable arrays.
        initial = self.figure._live
        x, labels = _mx_positions(xs, "x", self._org, self.figure)
        y = self._numbers(ys, yname)
        count = len(labels if labels is not None else x)
        if count != len(y):
            raise InputError("x and %s must have the same length, got %d and %d"
                             % (yname, count, len(y)))
        retained = self.figure._live - initial
        if labels is not None:
            x = self.category_positions("x", labels)
        return x, y, labels, retained

    def _grid(self, data, name="data"):
        return _mx_matrix(data, name, self._org, self.figure)

    def _colour(self, value, name="color"):
        if value is None:
            return None
        if isinstance(value, str) and value == "face":
            return value
        try:
            return _mx_color(value, self._org) or "none"
        except ColorError as exc:
            raise ColorError("%s: %s" % (name, exc))

    def _colours(self, values, name="colors"):
        if values is None:
            return None
        if isinstance(values, str):
            raise InputError("%s must be a list of colours" % name)
        count = _mx_length(values, self._org)
        if count is None:
            raise InputError("%s must be a list of colours" % name)
        self._org.stress(count)
        return [self._colour(v, name) for v in values]

    def _alpha(self, value):
        if value is None:
            return None
        alpha = _mx_real(value, "alpha", self._org)
        if not 0.0 <= alpha <= 1.0:
            raise InputError("alpha must be between 0 and 1, got %r" % (value,))
        return alpha

    def _size(self, value, name, allow_none=True):
        if value is None and allow_none:
            return None
        size = _mx_real(value, name, self._org)
        if size < 0:
            raise InputError("%s must not be negative, got %r" % (name, value))
        return size

    def _visible(self, value):
        self._org.stress(1)
        return _mx_flag(value, "visible")

    def _caption(self, value):
        return _mx_text(value, "text", self._org, self.figure)

    def _label(self, value, name="label"):
        return _mx_text(value, name, self._org, self.figure, allow_none=True)

    def _linestyle(self, value):
        if value is None:
            return "-"
        return _mx_choice(value, "linestyle", tuple(_MX_LINESTYLES))

    def _cmap(self, value):
        name = "viridis" if value is None else value
        if not isinstance(name, str):
            raise InputError("cmap must be a colormap name")
        _mx_get_colormap(name)
        return name

    def _marker(self, value, default):
        if value is None:
            return default
        if not isinstance(value, str):
            raise InputError("marker must be text such as 'o' or 's'")
        self._org.stress(len(value) // 16 + 1)
        return value

    def _work(self, units):
        """Charge, before an artist is built, for the work it will cost."""
        self._org.stress(units)

    def _add(self, artist):
        self.figure._mx_hold(_MX_ARTIST_BYTES)
        if isinstance(artist, (_mx_BoxPlot, _mx_Violin)):
            self.figure._mx_hold(len(artist.groups) * _MX_ARTIST_BYTES * 8)
            artist.prepare()
        self.artists.append(artist)
        return artist

    # --------------------------------------------------------- public API

    @_mx_series
    def add_artist(self, artist):
        """Add a custom artist instance: an object derived from Artist."""
        if not isinstance(artist, _mx_Artist):
            raise InputError("add_artist expects an Artist instance, not %s"
                             % (type(artist).__name__,))
        return self._add(artist)

    @_mx_series
    def plot(self, *args, **kwargs):
        self._accept("plot", kwargs, ("color", "c", "linewidth", "lw",
                                      "linestyle", "ls", "marker",
                                      "markersize", "ms", "alpha", "label"))
        series = _mx_parse_plot_args(args, self._org)
        colour_arg = self._colour(_mx_first(kwargs, "color", "c"))
        width = self._size(_mx_first(kwargs, "linewidth", "lw"), "linewidth")
        style_arg = _mx_first(kwargs, "linestyle", "ls")
        marker_arg = kwargs.get("marker")
        size = self._size(_mx_first(kwargs, "markersize", "ms"), "markersize")
        alpha = self._alpha(kwargs.get("alpha"))
        label = self._label(kwargs.get("label"))
        handles = []
        for xs, ys, fmt in series:
            original = None
            colour, linestyle, marker = _mx_parse_fmt(fmt)
            if xs is None:
                y = self._numbers(ys, "y")
                x = [float(i) for i in range(len(y))]
            else:
                x, y, original, _ = self._series_pair(xs, ys)
            self._work(len(x))
            handles.append(self._add(_mx_Line2D(
                x, y,
                color=colour_arg if colour_arg is not None else colour,
                linewidth=width,
                linestyle=self._linestyle(style_arg if style_arg is not None
                                          else (linestyle or "-")),
                marker=self._marker(marker_arg, marker),
                markersize=size, alpha=alpha, label=label)))
            handles[-1].original_x = original
        return handles

    @_mx_series
    def scatter(self, x, y, s=None, c=None, **kwargs):
        self._accept("scatter", kwargs, ("marker", "alpha", "edgecolors",
                                         "linewidths", "label", "color"))
        xs, ys, _, _ = self._series_pair(x, y)
        self._work(len(xs) * 8)
        if isinstance(s,(tuple,list)) and len(s) not in (1,len(xs)):
            raise InputError("s must have one size or one per point")
        colour = c if c is not None else kwargs.get("color")
        if isinstance(colour,(tuple,list)) and len(colour) not in (1,len(xs)) and not all(
                isinstance(v,(float,int)) for v in colour):
            raise InputError("c must have one color or one per point")
        return self._add(_mx_Scatter(
            xs, ys, s=self._sizes(s), c=self._bar_colours(colour, "c"),
            marker=self._marker(kwargs.get("marker"), "o"),
            alpha=self._alpha(kwargs.get("alpha")),
            edgecolors=self._bar_colours(kwargs.get("edgecolors"), "edgecolors"),
            linewidths=self._size(kwargs.get("linewidths"), "linewidths"),
            label=self._label(kwargs.get("label"))))

    def _sizes(self, values):
        if not isinstance(values, (tuple,list)):
            return self._size(values, "s")
        if not values:
            raise InputError("sizes cannot be empty")
        self._work(len(values))
        self.figure._mx_hold(16 * len(values))
        return [self._size(v, "s", allow_none=False) for v in values]

    def _require_artist(self, artist):
        self._work(1 + len(self.artists))
        for item in self.artists:
            if item is artist or (isinstance(item, _mx_ErrorBar) and item.data_line is artist):
                return
        raise InputError("the artist does not belong to these axes")

    @_mx_series
    def update_line(self, artist, xs, ys):
        self._require_artist(artist)
        x, y, original, retained = self._series_pair(xs, ys)
        artist.xs,artist.ys,artist.original_x = x,y,original
        self._replace_reservation(artist, retained)

    @_mx_series
    def update_vectors(self, artist, us, vs):
        self._require_artist(artist)
        initial = self.figure._live
        u,v = self._pair(us,vs,"u","v")
        if len(u)!=len(artist.xs):
            raise InputError("supply one vector per position")
        artist.us,artist.vs = u,v
        self._replace_reservation(artist, self.figure._live - initial)

    @_mx_series
    def update_grid(self, artist, values):
        self._require_artist(artist)
        initial = self.figure._live
        grid = self._grid(values, "data")
        if not grid or not grid[0]:
            raise InputError("expected a non-empty image")
        artist.data = grid
        self._replace_reservation(artist, self.figure._live - initial)

    def _replace_reservation(self, artist, size):
        # The original artist owns its construction cost. At most one later
        # version of its data is live, including when a handle is reused.
        previous = getattr(artist, "_replacement_bytes", 0)
        artist._replacement_bytes = size
        self.figure._mx_drop(previous)

    @_mx_public
    def set_line_style(self, artist, style):
        artist.linestyle = self._linestyle(style)
        artist.dash = _MX_DASHES[artist.linestyle]

    def _bar_colours(self, value, name):
        if isinstance(value, (tuple, list)) and value and not all(isinstance(v, (int, float)) for v in value):
            self.figure._mx_hold(96 * len(value))
            return self._colours(value, name)
        return self._colour(value, name)

    def category_positions(self, axis, labels):
        self._org.stress(1 + len(labels))
        categories = self.categories.setdefault(axis, {})
        positions = []
        for label in labels:
            if label not in categories:
                # The dictionary outlives the series data when set_data is called.
                self.figure._mx_hold(96 + 4 * len(label))
                categories[label] = len(categories)
            positions.append(categories[label])
        return positions

    def _bars(self, method, positions_arg, values_arg, thickness, base,
              horizontal, kwargs):
        positions, labels = _mx_positions(positions_arg, "x" if not horizontal
                                          else "y", self._org, self.figure)
        values = self._numbers(values_arg, "height" if not horizontal
                               else "width")
        count = len(labels if labels is not None else positions)
        if count != len(values):
            raise InputError("%s: positions and values must have the same "
                             "length, got %d and %d"
                             % (method, count, len(values)))
        if labels is not None:
            positions = self.category_positions("y" if horizontal else "x", labels)
        self._work(len(values) * 2)
        self.figure._mx_hold(len(values) * 128)
        highlight = kwargs.get("highlight")
        index, accent = _mx_highlight(highlight, len(values), self)
        return self._add(_mx_Bars(
            positions, values,
            width=self._size(thickness, "width", allow_none=False),
            bottom=_mx_real(base, "bottom", self._org, allow_none=True),
            horizontal=horizontal,
            color=self._bar_colours(kwargs.get("color"), "color"),
            edgecolor=self._bar_colours(kwargs.get("edgecolor"), "edgecolor"),
            linewidth=self._size(_mx_first(kwargs, "linewidth", "lw"),
                                 "linewidth"),
            alpha=self._alpha(kwargs.get("alpha")),
            label=self._label(kwargs.get("label")),
            highlight_index=index, highlight_color=accent))

    @_mx_series
    def bar(self, x, height, width=0.8, bottom=None, **kwargs):
        self._accept("bar", kwargs, ("color", "edgecolor", "linewidth", "lw",
                                     "alpha", "label", "highlight", "align"))
        return self._bars("bar", x, height, width, bottom, False, kwargs)

    @_mx_series
    def barh(self, y, width, height=0.8, left=None, **kwargs):
        self._accept("barh", kwargs, ("color", "edgecolor", "linewidth", "lw",
                                      "alpha", "label", "highlight", "align"))
        return self._bars("barh", y, width, height, left, True, kwargs)

    @_mx_series
    def step(self, x, y, where="pre", **kwargs):
        self._accept("step", kwargs, ("color", "linewidth", "lw", "alpha", "linestyle", "ls",
                                      "label"))
        xs, ys, original, _ = self._series_pair(x, y)
        self._work(len(xs) * 2)
        line = _mx_Step(
            xs, ys, where=_mx_choice(where, "where", ("pre", "post", "mid")),
            color=self._colour(kwargs.get("color")),
            linewidth=self._size(_mx_first(kwargs, "linewidth", "lw"),
                                 "linewidth"),
            alpha=self._alpha(kwargs.get("alpha")),
            label=self._label(kwargs.get("label")))
        line.original_x = original
        self.set_line_style(line, _mx_first(kwargs, "linestyle", "ls"))
        return self._add(line)

    def _errors(self, value, count, name):
        if value is None:
            return None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return [abs(_mx_real(value, name, self._org))] * count
        errors = self._numbers(value, name)
        if len(errors) != count:
            raise InputError("%s must have one value per point, got %d for %d"
                             % (name, len(errors), count))
        return [abs(e) for e in errors]

    @_mx_series
    def errorbar(self, x, y, yerr=None, xerr=None, **kwargs):
        self._accept("errorbar", kwargs, ("color", "capsize", "linewidth",
                                          "lw", "label", "fmt"))
        xs, ys, original, _ = self._series_pair(x, y)
        self._work(len(xs) * 4)
        fmt = kwargs.get("fmt", "")
        if not isinstance(fmt, str) or (fmt.lower() != "none" and not _mx_is_fmt(fmt)):
            raise InputError("use a line format such as '-', 'o', 's--' or 'none'")
        colour, style, marker = _mx_parse_fmt(fmt)
        if marker not in ("o", "s", None):
            raise InputError("errorbar supports markers 'o' and 's'")
        artist = _mx_ErrorBar(
            xs, ys, yerr=self._errors(yerr, len(xs), "yerr"),
            xerr=self._errors(xerr, len(xs), "xerr"),
            color=self._colour(kwargs.get("color", colour)),
            capsize=self._size(kwargs.get("capsize", 0.0), "capsize"),
            linewidth=self._size(_mx_first(kwargs, "linewidth", "lw"),
                                 "linewidth"),
            label=self._label(kwargs.get("label")))
        if fmt.lower() != "none":
            self.figure._mx_hold(_MX_ARTIST_BYTES + 16 * len(xs))
            artist.data_line = _mx_Line2D(xs, ys, color=artist.color, linewidth=artist.width,
                                          marker=marker, linestyle=style or ("none" if marker else "-"))
            artist.data_line.original_x = original
        return self._add(artist)

    @_mx_series
    def hist(self, x, bins=10, **kwargs):
        self._accept("hist", kwargs, ("density", "color", "edgecolor",
                                      "alpha", "label", "range"))
        values = self._numbers(x, "x")
        count = _mx_count(bins, "bins", self._org, minimum=1)
        self._work(len(values))
        # each bin is counted, kept as an edge and a height, and drawn
        self._work(count * _MX_BIN_COST)
        self.figure._mx_hold(count * (_MX_BIN_BYTES + 128))
        return self._add(_mx_Hist(
            values, bins=count,
            density=_mx_flag(kwargs.get("density", False), "density"),
            color=self._colour(kwargs.get("color")),
            edgecolor=self._colour(kwargs.get("edgecolor"), "edgecolor"),
            alpha=self._alpha(kwargs.get("alpha")),
            label=self._label(kwargs.get("label"))))

    @_mx_public
    def highlight(self, index):
        """Grey every series but one, which keeps its colour.

        The 'grey everything, then highlight' move: the surest way to make a
        chart look considered rather than default. Everything fades to light
        grey; the chosen index stays coloured.
        """
        self._highlight = _mx_count(index, "index", self._org)
        return self

    @_mx_series
    def label_series(self, bars, fmt=None, labels=None, padding=0):
        self._org.stress(1 + len(self.artists))
        if not isinstance(bars, _mx_Bars) or bars not in self.artists:
            raise InputError("bar_label expects a bar series from these axes")
        formatter = _mx_make_formatter(fmt, self._org)
        padding = _mx_real(padding, "padding", self._org) * self.figure.tick_size / 10.0
        names = _mx_labels(labels, "labels", self._org, self.figure) if labels is not None else []
        if len(names) > len(bars.values):
            raise InputError("bar_label has more labels than bars")
        self.figure._mx_hold(64 * len(bars.values))
        notes = []
        for i, length in enumerate(bars.values):
            self._org.stress(1)
            text = names[i] if i < len(names) else _mx_format(formatter, bars.base + length)
            notes.append(_mx_BarLabel(text, padding))
        bars.label_groups.append(notes)
        return notes

    @_mx_public
    def bar_label(self, show=True, fmt=None, **kwargs):
        """Value labels at the ends of the bars.

        `show` is True (always), False (never) or 'auto' (show unless there are
        too many bars to read). Auto is the default look; a caller passes False
        to suppress or True to force.
        """
        self._accept("bar_label", kwargs, ())
        if show is True:
            self._bar_labels_mode = "on"
        elif show is False:
            self._bar_labels_mode = "off"
        elif show == "auto" or show is None:
            self._bar_labels_mode = "auto"
        else:
            self._bar_labels_mode = "on"
        if fmt is not None:
            _mx_make_formatter(fmt, self._org)
            self._bar_labels_fmt = fmt
        return self

    def _surface(self, method, data, kwargs, wireframe):
        grid = self._grid(data)
        cells = len(grid) * (len(grid[0]) if grid else 0)
        self._work(cells * 24)
        return self._add(_mx_Surface(
            grid, cmap=self._cmap(kwargs.get("cmap")),
            wireframe=wireframe))

    @_mx_series
    def plot_surface(self, data, **kwargs):
        self._accept("plot_surface", kwargs, ("cmap", "wireframe"))
        return self._surface("plot_surface", data, kwargs,
                             _mx_flag(kwargs.get("wireframe", False),
                                      "wireframe"))

    @_mx_series
    def plot_wireframe(self, data, **kwargs):
        self._accept("plot_wireframe", kwargs, ("cmap",))
        return self._surface("plot_wireframe", data, kwargs, True)

    @_mx_series
    def plot_surface_spherical(self, radii, thetas, phis, **kwargs):
        """A surface in spherical coordinates: radius as a function of angles.

        The standard way to draw an antenna radiation pattern. `radii[i][j]` is
        the radius (gain) at angle thetas[i], phis[j] in radians. The library
        converts to Cartesian and draws it with the ordinary surface artist --
        the same recipe matplotlib users follow by hand, done inside instead.
        Cells are coloured by radius, so strong lobes stand out.
        """
        self._accept("plot_surface_spherical", kwargs, ("cmap", "wireframe"))
        grid = self._grid(radii, "radii")
        theta = self._numbers(thetas, "thetas")
        phi = self._numbers(phis, "phis")
        if len(grid) != len(theta) or (grid and len(grid[0]) != len(phi)):
            raise InputError("radii must have one row per theta and one column "
                             "per phi")
        self._work(len(theta) * len(phi) * 10)
        xs, ys, zs = _mx_spherical_grid(grid, theta, phi, self._org)
        return self._add(_mx_Surface(
            zs, cmap=self._cmap(kwargs.get("cmap")),
            wireframe=_mx_flag(kwargs.get("wireframe", False), "wireframe"),
            coords_x=xs, coords_y=ys, color_by=grid))

    @_mx_series
    def bar3d(self, xs, ys, zs, dx=0.8, dy=0.8, dz=None, **kwargs):
        self._accept("bar3d", kwargs, ("cmap",))
        x, y = self._pair(xs, ys, "xs", "ys")
        z = self._numbers(zs, "zs")
        heights = self._numbers(dz, "dz") if dz is not None else None
        if len(z) != len(x) or (heights is not None
                                and len(heights) != len(x)):
            raise InputError("bar3d: xs, ys, zs and dz must have the same "
                             "length")
        self._work(len(x) * 12)
        return self._add(_mx_Bar3D(
            x, y, z, dx=self._size(dx, "dx", False),
            dy=self._size(dy, "dy", False), dz=heights,
            cmap=self._cmap(kwargs.get("cmap"))))

    def _triple(self, xs, ys, zs):
        x, y = self._pair(xs, ys, "xs", "ys")
        z = self._numbers(zs, "zs")
        if len(z) != len(x):
            raise InputError("xs, ys and zs must have the same length")
        return x, y, z

    @_mx_series
    def plot3D(self, xs, ys, zs, **kwargs):
        self._accept("plot3D", kwargs, ("color", "linewidth", "lw"))
        x, y, z = self._triple(xs, ys, zs)
        self._work(len(x) * 2)
        return self._add(_mx_Line3D(
            x, y, z, color=self._colour(kwargs.get("color")),
            linewidth=self._size(_mx_first(kwargs, "linewidth", "lw"),
                                 "linewidth")))

    @_mx_series
    def scatter3D(self, xs, ys, zs, **kwargs):
        self._accept("scatter3D", kwargs, ("c", "s", "color"))
        x, y, z = self._triple(xs, ys, zs)
        self._work(len(x) * 4)
        colour = kwargs.get("c", kwargs.get("color"))
        return self._add(_mx_Scatter3D(
            x, y, z, c=self._colour(colour, "c"),
            s=self._size(kwargs.get("s"), "s")))

    @_mx_series
    def quiver(self, xs, ys, us, vs, **kwargs):
        self._accept("quiver", kwargs, ("color", "scale"))
        x, y = self._pair(xs, ys, "xs", "ys")
        u, v = self._pair(us, vs, "us", "vs")
        if len(u) != len(x):
            raise InputError("quiver: positions and vectors must have the same "
                             "length")
        self._work(len(x) * 6)
        return self._add(_mx_Quiver(
            x, y, u, v, color=self._colour(kwargs.get("color")),
            scale=_mx_real(kwargs.get("scale", 1.0), "scale", self._org)))

    def _axline(self, method, value, vertical, kwargs):
        self._accept(method, kwargs, ("color", "linewidth", "lw",
                                      "linestyle", "ls", "label", "alpha"))
        line = _mx_AxLine(
            _mx_real(value, "y" if not vertical else "x", self._org),
            vertical=vertical, color=self._colour(kwargs.get("color")),
            linewidth=self._size(_mx_first(kwargs, "linewidth", "lw"),
                                 "linewidth"),
            linestyle=self._linestyle(_mx_first(kwargs, "linestyle", "ls")))
        line.label = self._label(kwargs.get("label"))
        line.alpha = self._alpha(kwargs.get("alpha"))
        return self._add(line)

    @_mx_series
    def axhline(self, y=0, **kwargs):
        return self._axline("axhline", y, False, kwargs)

    @_mx_series
    def axvline(self, x=0, **kwargs):
        return self._axline("axvline", x, True, kwargs)

    @_mx_series
    def stackplot(self, x, *ys, **kwargs):
        self._accept("stackplot", kwargs, ("colors", "labels"))
        xs = self._numbers(x, "x")
        rows = ys
        if len(ys) == 1 and isinstance(ys[0], (list, tuple)) and ys[0] \
                and isinstance(ys[0][0], (list, tuple)):
            rows = ys[0]
        self._org.stress(len(rows))
        series = []
        for row in rows:
            values = self._numbers(row, "y")
            if len(values) != len(xs):
                raise InputError("stackplot: every series must have one value "
                                 "per x")
            series.append(values)
        self._work(len(xs) * (len(series) + 1) * 2)
        self.figure._mx_hold(128 * len(series))
        labels = kwargs.get("labels")
        return self._add(_mx_Stack(
            xs, series, colors=self._colours(kwargs.get("colors")),
            labels=_mx_labels(labels, "labels", self._org, self.figure)
            if labels is not None else None))

    def _groups(self, groups, name="data"):
        if isinstance(groups, (str, bytes)) or groups is None:
            raise InputError("%s must be a list of groups of numbers" % name)
        if _mx_length(groups, self._org) is None:
            raise InputError("%s must be a list of groups of numbers" % name)
        items = _mx_items(groups, name, self._org, self.figure)
        if items and all(isinstance(v, (int, float)) for v in items):
            return [self._numbers(items, name)]
        return [self._numbers(group, name) for group in items]

    def _group_positions(self, positions, count):
        if positions is None:
            return None
        values = self._numbers(positions, "positions")
        if len(values) != count:
            raise InputError("positions must have one value per group")
        return values

    @_mx_series
    def violinplot(self, dataset, positions=None, **kwargs):
        self._accept("violinplot", kwargs, ("color", "width", "widths"))
        groups = self._groups(dataset, "dataset")
        total = sum(len(g) for g in groups)
        self._work(total * 4)
        return self._add(_mx_Violin(
            groups, positions=self._group_positions(positions, len(groups)),
            color=self._colour(kwargs.get("color")),
            width=self._size(_mx_first(kwargs, "width", "widths") or 0.7,
                             "width")))

    @_mx_series
    def boxplot(self, x, positions=None, **kwargs):
        self._accept("boxplot", kwargs, ("color",))
        groups = self._groups(x, "x")
        total = sum(len(g) for g in groups)
        self._work(total * max(total.bit_length(), 1) // 8 + 1)
        return self._add(_mx_BoxPlot(
            groups, positions=self._group_positions(positions, len(groups)),
            color=self._colour(kwargs.get("color"))))

    @_mx_series
    def hexbin(self, x, y, gridsize=20, **kwargs):
        self._accept("hexbin", kwargs, ("cmap",))
        xs, ys = self._pair(x, y)
        pairs = [(a, b) for a, b in zip(xs, ys)
                 if _mx_finite(a) and _mx_finite(b)]
        size = _mx_count(gridsize, "gridsize", self._org, minimum=1)
        self._work(size * size * 4)
        self._work(len(pairs) * 2)
        self.figure._mx_hold(len(pairs) * 128)
        return self._add(_mx_Hexbin(
            [p[0] for p in pairs], [p[1] for p in pairs], gridsize=size,
            cmap=self._cmap(kwargs.get("cmap"))))

    def _levels(self, levels):
        if isinstance(levels, (int, float)) and not isinstance(levels, bool):
            return _mx_count(levels, "levels", self._org, minimum=1)
        values = self._numbers(levels, "levels")
        if not values or not all(_mx_finite(v) for v in values):
            raise InputError("levels must be a non-empty list of finite numbers")
        if any(a >= b for a, b in zip(values, values[1:])):
            raise InputError("contour levels must increase strictly")
        return values

    def _contour(self, method, data, levels, kwargs, filled):
        self._accept(method, kwargs, ("cmap",))
        grid = self._grid(data, "Z")
        if len(grid) < 2 or len(grid[0]) < 2:
            raise InputError("%s needs at least a 2x2 grid" % method)
        chosen = self._levels(levels)
        count = chosen if isinstance(chosen, int) else len(chosen)
        cells = len(grid) * len(grid[0])
        # tens of levels are usual, a few hundred heavy; thousands are strange
        self._work(count + (count // 32) ** 2)
        if filled and not isinstance(chosen, int) and count < 2:
            raise InputError("contourf requires at least two boundaries")
        # Generated floating point levels and the references in the level list.
        self.figure._mx_hold((count + 2) * 40)
        self._work(cells * ((2 + count.bit_length()) if filled else count))
        return self._add(_mx_Contour(grid, levels=chosen,
                                     cmap=self._cmap(kwargs.get("cmap")),
                                     filled=filled))

    @_mx_series
    def contour(self, Z, levels=8, **kwargs):
        return self._contour("contour", Z, levels, kwargs, False)

    @_mx_series
    def contourf(self, Z, levels=8, **kwargs):
        return self._contour("contourf", Z, levels, kwargs, True)

    def _heatmap(self, method, data, kwargs, annotate):
        grid = self._grid(data, "X" if method == "imshow" else "data")
        cells = len(grid) * (len(grid[0]) if grid else 0)
        self._work(cells * (24 if annotate else 8))
        return self._add(_mx_Heatmap(
            grid, cmap=self._cmap(kwargs.get("cmap")),
            vmin=_mx_real(kwargs.get("vmin"), "vmin", self._org,
                          allow_none=True),
            vmax=_mx_real(kwargs.get("vmax"), "vmax", self._org,
                          allow_none=True),
            annotate=annotate))

    @_mx_series
    def imshow(self, X, **kwargs):
        self._accept("imshow", kwargs, ("cmap", "vmin", "vmax", "aspect",
                                        "interpolation", "origin"))
        return self._heatmap("imshow", X, kwargs, False)

    @_mx_series
    def heatmap(self, data, **kwargs):
        self._accept("heatmap", kwargs, ("cmap", "vmin", "vmax", "annot"))
        return self._heatmap("heatmap", data, kwargs,
                             _mx_flag(kwargs.get("annot", False), "annot"))

    @_mx_series
    def pie(self, x, labels=None, colors=None, **kwargs):
        self._accept("pie", kwargs, ("startangle", "autopct"))
        values = self._numbers(x, "x")
        if any(not _mx_finite(v) for v in values):
            raise InputError("pie values must be finite numbers")
        names = _mx_labels(labels, "labels", self._org, self.figure) \
            if labels is not None else None
        colours = self._colours(colors)
        if names is not None and len(names) != len(values):
            raise InputError("pie: labels must have one entry per value")
        if colours is not None and len(colours) != len(values):
            raise InputError("pie: colors must have one entry per value")
        self._work(len(values) * 80)
        self.figure._mx_hold(len(values) * 128)
        pie = _mx_Pie(
            values, labels=names, colors=colours,
            startangle=_mx_real(kwargs.get("startangle", 90.0), "startangle",
                                self._org))
        fmt = kwargs.get("autopct")
        if fmt is not None:
            if not isinstance(fmt, str) or not re.fullmatch(r"%(?:[0-9]{1,2})?(?:[.][0-9]{1,2})?[fFgGd](?:%%)?", fmt):
                raise InputError("use a numeric autopct string such as '%1.1f%%'")
            self.figure._mx_hold(512 * len(values))
            pie.autotexts = [_mx_BarLabel(fmt % (v / pie._total * 100),0) for v in values]
        return self._add(pie)

    @_mx_series
    def fill_between(self, x, y1, y2=0.0, **kwargs):
        self._accept("fill_between", kwargs, ("color", "alpha", "label"))
        xs, upper, _, _ = self._series_pair(x, y1, "y1")
        if isinstance(y2, (int, float)) and not isinstance(y2, bool):
            lower = [_mx_real(y2, "y2", self._org)] * len(xs)
        else:
            lower = self._numbers(y2, "y2")
            if len(lower) != len(xs):
                raise InputError("x, y1 and y2 must have the same length")
        self._work(len(xs) * 2)
        return self._add(_mx_Fill(
            xs, upper, lower, color=self._colour(kwargs.get("color")),
            alpha=self._alpha(kwargs.get("alpha")),
            label=self._label(kwargs.get("label"))))

    @_mx_series
    def text(self, x, y, s, **kwargs):
        """A free text annotation at a data position. Formulas in $...$ work."""
        self._accept("text", kwargs, ("color", "fontsize", "size", "ha",
                                      "horizontalalignment"))
        size = self._size(_mx_first(kwargs, "fontsize", "size"), "fontsize")
        anchor = _mx_first(kwargs, "ha", "horizontalalignment")
        self.figure._mx_hold(_MX_ARTIST_BYTES)
        note = _mx_TextNote(
            _mx_real(x, "x", self._org), _mx_real(y, "y", self._org),
            _mx_text(s, "s", self._org, self.figure),
            self._colour(kwargs.get("color")), size,
            {"left": "start", "center": "middle", "right": "end", None:
             "start"}[_mx_choice(anchor, "ha", ("left", "center", "right"))
                      if anchor is not None else None])
        self._text_notes.append(note)
        return note

    @_mx_public
    def set_xlabel(self, xlabel, **kwargs):
        return self._set_label("xlabel", xlabel, kwargs)

    @_mx_public
    def set_ylabel(self, ylabel, **kwargs):
        return self._set_label("ylabel", ylabel, kwargs)

    @_mx_public
    def set_title(self, label, **kwargs):
        return self._set_label("title", label, kwargs)

    def _set_label(self, field, value, options):
        self._accept(field, options, ("fontsize","size","color"))
        label = self._label(value, field)
        size = self._size(_mx_first(options,"fontsize","size"), "fontsize")
        color = self._colour(options.get("color"))
        note = self._labels.get(field)
        if note is None:
            note = _mx_TextNote(0,0,label,None,None,"middle")
            self._labels[field] = note
        note.text = label
        if color is not None:
            note.color = color
        if size is not None:
            note.size = size
        setattr(self, field, label)
        return note

    @_mx_public
    def annotate(self, text, xy, xytext=None, xycoords="data", textcoords=None, **kwargs):
        if xycoords != "data" or textcoords not in (None, "data", "offset points"):
            raise InputError("use xycoords='data' and textcoords='data' or 'offset points'")
        target = self._numbers(xy, "xy")
        coords = self._numbers(xytext, "xytext") if xytext is not None else target
        if len(target)!=2 or len(coords)!=2:
            raise InputError("xy and xytext need two coordinates")
        arrow = kwargs.pop("arrowprops", None)
        if arrow is not None and (not isinstance(arrow,dict) or set(arrow)-{"color","arrowstyle"}
                                  or arrow.get("arrowstyle","->") not in ("->","-")):
            raise InputError("arrowprops supports color and arrowstyle '-' or '->'")
        paint = self._colour(arrow.get("color","black")) if arrow is not None else None
        note = self.text(*coords, text, **kwargs)
        note.target = target
        note.offset = textcoords=="offset points" and xytext is not None
        note.arrow = (paint, arrow.get("arrowstyle","->")) if arrow is not None else None
        return note

    @_mx_public
    def twinx(self):
        if self.projection_class.NAME != "rectilinear" or self._left or self._right:
            raise InputError("twinx supports a pair of rectangular axes")
        right = self.figure._new_axes(self.rect_fraction, "rectilinear")
        self._right, right._left = right, self
        right.xlim, right.xscale = self.xlim, self.xscale
        return right

    def _limits(self, left, right, name):
        if isinstance(left, (list, tuple)) and right is None:
            if len(left) != 2:
                raise InputError("%s takes (low, high)" % name)
            left, right = left
        low = _mx_real(left, name, self._org, allow_none=True)
        high = _mx_real(right, name, self._org, allow_none=True)
        if low is None and high is None:
            return None
        return (low, high)

    @_mx_public
    def set_xlim(self, left=None, right=None, auto=False):
        return self._set_limits("x",left,right,auto)

    @_mx_public
    def set_ylim(self, bottom=None, top=None, auto=False):
        return self._set_limits("y",bottom,top,auto)

    @_mx_public
    def get_xlim(self):
        return self._autoscale()[::2]

    @_mx_public
    def get_ylim(self):
        return self._autoscale()[1::2]

    def _set_limits(self, axis, low, high, auto):
        limits = self._limits(low, high, axis+"lim")
        if limits is None and not auto:
            return self.get_xlim() if axis=="x" else self.get_ylim()
        if auto:
            limits = None
        else:
            if None in limits:
                current = self.get_xlim() if axis=="x" else self.get_ylim()
                limits = tuple(c if v is None else v for v,c in zip(limits,current))
            if getattr(self, axis+"scale")=="log" and min(limits)<=0:
                raise InputError("log limits must be positive")
        setattr(self,axis+"lim", limits)
        peer = self._left or self._right
        if axis=="x" and peer:
            peer.xlim = limits
        return self.get_xlim() if axis=="x" else self.get_ylim()

    @_mx_public
    def set_number_format(self, fmt, axis="both"):
        """How to write the numbers on an axis: 'compact', 'percent', a format
        string. Per-axis, because the x and y of a chart rarely want the same
        thing -- money on one, a plain count on the other."""
        _mx_make_formatter(fmt, self._org)
        which = _mx_choice(axis, "axis", ("both", "x", "y"))
        if which in ("both", "x"):
            self.xformat = fmt
        if which in ("both", "y"):
            self.yformat = fmt
        return self

    @_mx_public
    def set_xscale(self, value, **kwargs):
        self._accept("set_xscale", kwargs, ())
        self.xscale = _mx_choice(value, "scale", ("linear", "log"))
        peer = self._left or self._right
        if peer:
            peer.xscale = self.xscale

    @_mx_public
    def set_yscale(self, value, **kwargs):
        self._accept("set_yscale", kwargs, ())
        self.yscale = _mx_choice(value, "scale", ("linear", "log"))

    @_mx_public
    def set_xticks(self, ticks, labels=None, **kwargs):
        return self._set_ticks("x", ticks, labels, kwargs)

    @_mx_public
    def set_yticks(self, ticks, labels=None, **kwargs):
        return self._set_ticks("y", ticks, labels, kwargs)

    def _set_ticks(self, axis, ticks, labels, options):
        positions = self._numbers(ticks, "ticks")
        names = _mx_labels(labels, "labels", self._org, self.figure) if labels is not None else None
        if names is not None and len(names)!=len(positions):
            raise InputError("labels must have one entry per tick")
        self.tick_params(axis, **options)
        source = self._left if axis=="x" and self._left else self
        source._tick_notes[axis].clear()
        setattr(source, axis+"ticks_override", (positions, names))
        return list(positions)

    @_mx_public
    def tick_params(self, axis="both", which="major", **kwargs):
        _mx_choice(axis,"axis",("both","x","y"))
        _mx_choice(which,"which",("major","both"))
        style = {}
        for key,value in kwargs.items():
            if key in ("labelsize","fontsize","length","width"):
                style["size" if key in ("labelsize","fontsize") else key] = self._size(value,key,False)
            elif key in ("rotation","labelrotation"):
                style["rotation"] = _mx_real(value,key,self._org)
            elif key in ("color","labelcolor","colors"):
                style[key] = self._colour(value,key)
            elif key in ("bottom","left","right","labelbottom","labelleft","labelright","visible"):
                style[key] = _mx_flag(value, key)
            else:
                raise InputError("unsupported tick option "+key)
        for name in ("xy" if axis=="both" else axis):
            source = self._left if name == "x" and self._left else self
            source._tick_style[name].update(style)

    @_mx_public
    def ticks(self, axis):
        _mx_choice(axis,"axis",("x","y"))
        low, high = self.get_xlim() if axis=="x" else self.get_ylim()
        values = self._tick_values(low, high, getattr(self,axis+"scale"), axis)
        self._work(len(values))
        return list(values), self._tick_labels(values,axis)

    @_mx_public
    def tick_notes(self, axis):
        """Materialize editable labels only when requested, keyed by tick position."""
        positions, labels = self.ticks(axis)
        source = self._left if axis == "x" and self._left else self
        notes = source._tick_notes[axis]
        result = []
        for pos, label in zip(positions, labels):
            if pos not in notes:
                self.figure._mx_hold(_MX_ARTIST_BYTES + len(label) * 4)
                notes[pos] = _mx_TextNote(0, 0, label, None, None, "middle")
            result.append(notes[pos])
        return positions, result

    @_mx_public
    def rotate_note(self, note, degrees):
        note.rotation = _mx_real(degrees, "rotation", self._org)

    @_mx_public
    def grid(self, visible=True, which="major", axis="both", **kwargs):
        self._accept("grid", kwargs, ("color", "alpha", "linestyle",
                                      "linewidth"))
        self.grid_on = _mx_flag(visible, "visible")
        self.grid_axis = _mx_choice(axis, "axis", ("both", "x", "y"))

    @_mx_series
    def legend(self, loc="best", **kwargs):
        self._accept("legend", kwargs, ("frameon", "fontsize", "title"))
        baseline = self.figure._live
        location = _mx_text(loc, "loc", self._org, self.figure)
        size = self.figure._live - baseline
        self.figure._mx_drop(self._legend_bytes)
        self._legend_bytes = size
        self.legend_loc = location
        self.legend_on = True
        return self

    @_mx_public
    def view_init(self, elev=30.0, azim=-60.0):
        """Set the 3D viewing angles, like mplot3d.view_init."""
        self._view_angles = (_mx_real(elev, "elev", self._org),
                             _mx_real(azim, "azim", self._org))
        return self

    def _autoscale(self):
        result = self._local_limits()
        peer = self._left or self._right
        if peer is not None and self.xlim is None:
            other = peer._local_limits()
            if not self.artists:
                return other[0], result[1], other[2], result[3]
            if peer.artists:
                return min(result[0],other[0]), result[1], max(result[2],other[2]), result[3]
        return result

    def _local_limits(self):
        bounds = _mx_Bounds()
        reference = {"x": [], "y": []}
        for artist in self.artists:
            self._org.stress(1 + artist.work_size())
            if isinstance(artist, _mx_AxLine):
                reference["x" if artist.vertical else "y"].append(artist.value)
            else:
                bounds.merge(artist.data_bounds())
        empty = bounds.empty
        if empty:
            bounds = _mx_Bounds(0.0, 0.0, 1.0, 1.0)

        # Value labels sit above the bars. Reserve room for them by lifting the
        # top data limit by the label height converted into data units, so the
        # label clears the bar with a small gap -- computed, not a guessed
        # percentage. The conversion needs the axes height in pixels, which is
        # not known here, so a proportional reserve is used and the label is
        # additionally drawn outside the clip region (see _draw) so it can never
        # be sliced even if the reserve is slightly off.
        has_bar_labels = any(
            a.KIND == "bars" and self._should_label_bars(a)
            for a in self.artists)
        if has_bar_labels and not bounds.empty:
            # half the span: the full difference of two huge values overflows
            half = bounds.y1 * 0.5 - bounds.y0 * 0.5
            if half > 0:
                # roughly one label-height of headroom; the out-of-clip drawing
                # is the real guarantee, this just keeps the label off the frame
                bounds.y1 += half * 0.20

        x0, y0, x1, y1 = bounds.as_tuple()
        # A horizontal reference never introduces zero into the x range.
        if reference["x"]:
            x0, x1 = min(x0, min(reference["x"])), max(x1, max(reference["x"]))
        if reference["y"]:
            y0, y1 = min(y0, min(reference["y"])), max(y1, max(reference["y"]))
        # sticky edges: an axis with a sticky value gets no margin on that side
        sticky_x = set()
        sticky_y = set()
        for artist in self.artists:
            for which, value in artist.sticky_edges():
                (sticky_x if which == "x" else sticky_y).add(value)

        mx = (x1 * 0.5 - x0 * 0.5) * 0.1 or 0.5
        my = (y1 * 0.5 - y0 * 0.5) * 0.1 or 0.5
        ax0 = x0 if x0 in sticky_x else x0 - mx
        ax1 = x1 if x1 in sticky_x else x1 + mx
        ay0 = y0 if y0 in sticky_y else y0 - my
        ay1 = y1 if y1 in sticky_y else y1 + my

        if empty and not reference["x"]:
            ax0, ax1 = x0, x1
        if empty and not reference["y"]:
            ay0, ay1 = y0, y1
        if self.xlim:
            ax0 = self.xlim[0] if self.xlim[0] is not None else ax0
            ax1 = self.xlim[1] if self.xlim[1] is not None else ax1
        if self.ylim:
            ay0 = self.ylim[0] if self.ylim[0] is not None else ay0
            ay1 = self.ylim[1] if self.ylim[1] is not None else ay1
        def ordered(low, high, axis, scale):
            reverse = low > high
            low,high = _mx_safe_range(low,high)
            if scale=="log" and low<=0:
                if high<=0:
                    return (1.0,10.0)
                data = [v for a in self.artists for v in getattr(a,axis+"s",()) if v is not None and v>0]
                low = min(data)*0.95 if data else high/10
            return (high,low) if reverse else (low,high)
        ax0,ax1 = ordered(ax0,ax1,"x",self.xscale)
        ay0,ay1 = ordered(ay0,ay1,"y",self.yscale)
        return (ax0, ay0, ax1, ay1)

    def _tick_values(self, lo, hi, scale, axis):
        source = self._left if axis=="x" and self._left else self
        override = getattr(source,axis+"ticks_override")
        if override is not None:
            return override[0]
        if axis in source.categories:
            return list(range(len(source.categories[axis])))
        lo,hi = sorted((lo,hi))
        if scale == "log":
            return _mx_LogLocator().ticks(lo, hi, self._org)
        return _mx_MaxNLocator(6).ticks(lo, hi, self._org)

    def _tick_labels(self, values, axis):
        source = self._left if axis=="x" and self._left else self
        override = getattr(source,axis+"ticks_override")
        if override is not None and override[1] is not None:
            return list(override[1])
        if override is None and axis in source.categories:
            return list(source.categories[axis])
        spec = self.xformat if axis == "x" else self.yformat
        if spec is None:
            spec = self.figure.number_format
        formatter = _mx_make_formatter(spec, self._org)
        self._org.stress(len(values))
        return [_mx_format(formatter, v) for v in values]

    # ---------------------------------------------------------- draw

    def _draw(self, backend, canvas_w, canvas_h):
        limits = self._autoscale()
        lo_x, lo_y, hi_x, hi_y = limits

        xticks = self._tick_values(lo_x, hi_x, self.xscale, "x")
        yticks = self._tick_values(lo_y, hi_y, self.yscale, "y")
        xlabels = self._tick_labels(xticks, "x")
        ylabels = self._tick_labels(yticks, "y")

        size = self.figure.tick_size
        # margins reserved from the axes rectangle for labels and titles
        self._org.stress(len(ylabels))
        left_pad = 12.0 + max((_mx_text_width(t, size) for t in ylabels),
                              default=0.0)
        if self.ylabel:
            left_pad += size * (_MX_ASCENT + _MX_DESCENT) + 8.0
        bottom_pad = 12.0 + size * (_MX_ASCENT + _MX_DESCENT) + 6.0
        if self.xlabel:
            bottom_pad += size * (_MX_ASCENT + _MX_DESCENT) + 6.0
        # A projection whose frame is not a box (polar) places its scale labels
        # OUTSIDE the circle -- the 90-degree label sits above the top of the
        # circle. If the rectangle is the whole region, that label lands in the
        # title's band. So for such a projection reserve a ring of space for
        # the labels on every side, and put the title above that ring.
        projection_peek = self.projection_class
        non_cartesian = not getattr(projection_peek, "CARTESIAN_TICKS", True)

        top_pad = 14.0
        if non_cartesian:
            # room for the outer angle label (12px offset + its text height)
            label_ring = size * (_MX_ASCENT + _MX_DESCENT) + 14.0
            top_pad = label_ring
        if self.title:
            top_pad += self.figure.title_size * (_MX_ASCENT + _MX_DESCENT) + 8.0
        right_pad = 12.0
        if self._right:
            names = self._right.ticks("y")[1]
            right_pad += max((_mx_text_width(t,size) for t in names),default=0) + 4*size
        bottom_extra = 0.0
        if non_cartesian:
            right_pad = size * (_MX_ASCENT + _MX_DESCENT) + 14.0
            bottom_extra = size * (_MX_ASCENT + _MX_DESCENT) + 14.0
            left_pad = right_pad
            bottom_pad = bottom_extra

        extra = self.figure.layout_pad * size
        left_pad += extra
        right_pad += extra
        top_pad += extra
        bottom_pad += extra
        fl, fb, fw, fh = self.rect_fraction
        region_x0 = fl * canvas_w
        region_y0 = (1.0 - fb - fh) * canvas_h
        region_w = fw * canvas_w
        region_h = fh * canvas_h

        rect = (region_x0 + left_pad,
                region_y0 + region_h - bottom_pad,
                region_x0 + region_w - right_pad,
                region_y0 + top_pad)
        # the very top of the whole region, where a title sits above any scale
        region_top = region_y0
        if self._left:
            rect = self._left._last_rect
        self._last_rect = rect

        # 3D artists carry a z range; collect it so the projection can place
        # the third axis. Two surfaces trigger a trace note about the
        # painter's-algorithm limitation.
        zlo, zhi = 0.0, 1.0
        z_artists = [a for a in self.artists if hasattr(a, "z_bounds")]
        if z_artists:
            zs = [a.z_bounds() for a in z_artists]
            zlo, zhi = _mx_safe_range(min(z[0] for z in zs),
                                      max(z[1] for z in zs))
            surfaces = [a for a in self.artists if a.KIND == "surface"]
            if len(surfaces) > 1:
                self.figure._mx_warn(
                    "two or more surfaces: where they cut through each other "
                    "the drawing order shows, as in matplotlib's 3D")
        view = _mx_View(rect=rect, limits=limits,
                        scales=(self.xscale, self.yscale),
                        angles=self._view_angles, zlimits=(zlo, zhi))
        projection = self.projection_class()

        theme = _mx_theme(self.figure.theme)
        group = backend.open_group()

        # axes background tint (ggplot/fivethirtyeight); white is a no-op look
        if not self._left and theme["face"] != "#ffffff":
            bg = _mx_Style(fill=_mx_color(theme["face"]))
            backend.draw_rect(rect[0], rect[3], rect[2] - rect[0],
                              rect[1] - rect[3], bg, parent=group)

        # grid, under the data. The theme decides which axes and how light.
        grid_axis = theme["grid_axis"] if self.grid_on else None
        if self.grid_on:
            grid_style = _mx_Style(stroke=_mx_color(theme["grid_color"]),
                                   width=theme["grid_width"])
            if grid_axis in ("both", "x"):
                for value in xticks:
                    backend.draw_polyline(
                        [(p[0], p[1]) for p in
                         [projection.transform_point((value, lo_y), view),
                          projection.transform_point((value, hi_y), view)]],
                        grid_style, parent=group)
            if grid_axis in ("both", "y"):
                for value in yticks:
                    backend.draw_polyline(
                        [(p[0], p[1]) for p in
                         [projection.transform_point((lo_x, value), view),
                          projection.transform_point((hi_x, value), view)]],
                        grid_style, parent=group)

        # data, clipped to the axes rectangle
        data_group = backend.open_group(clip_rect=rect, parent=group)
        # Pick colours in creation order, independently of z-order. Capture
        # legend styles while the theme applies, then restore local settings.
        entries = {}
        palette = theme["palette"]
        ordered = sorted(enumerate(self.artists), key=lambda pair: pair[1].ZORDER)
        for index, artist in ordered:
            if not artist.visible:
                continue
            local = getattr(artist, "color", None)
            try:
                if self._highlight is not None:
                    artist.color = (local or "#4C72B0") if index == self._highlight else "#cccccc"
                elif palette and hasattr(artist, "color") and local is None:
                    artist.color = palette[index % len(palette)]
                artist.draw(backend, projection, view, data_group, index)
                if self.legend_on and artist.visible:
                    entry = artist.legend_entry(index)
                    if entry is not None:
                        entries[index] = entry
            finally:
                if hasattr(artist, "color"):
                    artist.color = local
            if artist.KIND == "bars" and self._should_label_bars(artist):
                self._draw_bar_labels(backend, group, artist, projection, view)

        # some artists own the whole area and want no axes furniture (pie)
        wants_frame = all(getattr(a, "WANTS_FRAME", True)
                          for a in self.artists) if self.artists else True

        # frame and axis lines: the projection says where they go, so a box
        # for rectilinear and a circle for polar both come out right
        if wants_frame and not self._left:
            self._draw_spines(backend, group, rect, theme)

        # Cartesian tick marks along the bottom and left only make sense for a
        # projection whose frame is a box. A projection advertises this; polar
        # draws its own scale later rather than borrowing the rectangular one.
        if wants_frame and getattr(projection, "CARTESIAN_TICKS", True):
            self._draw_ticks(backend, group, projection, view, xticks, xlabels,
                             yticks, ylabels, rect, size)
            self._draw_labels(backend, group, rect, size)
        elif hasattr(projection, "polar_scale"):
            self._draw_polar_scale(backend, group, projection, view, rect,
                                   size, yticks)
            self._draw_title_only(backend, group, rect, size, region_top)
        else:
            self._draw_title_only(backend, group, rect, size, region_top)

        self._draw_notes(backend, group, projection, view, size)

        # legend
        if self.legend_on:
            self._draw_legend(backend, group, rect, [entries[i] for i in sorted(entries)])

        return group

    def _draw_notes(self, backend, group, projection, view, size):
        """Free text placed with ax.text, at its data position."""
        theme = _mx_theme(self.figure.theme)
        for note in self._text_notes:
            if not note.visible:
                continue
            if note.target:
                tx, ty, _ = projection.transform_point(note.target, view)
                if tx is None:
                    continue
            if note.offset:
                px, py = tx+note.x*self.figure.dpi/72, ty-note.y*self.figure.dpi/72
            else:
                px, py, _d = projection.transform_point((note.x, note.y), view)
            if px is None or py is None or not backend.visible(px, py):
                continue
            if note.arrow:
                ink = _mx_Style(stroke=note.arrow[0],width=1)
                backend.draw_polyline([(px,py),(tx,ty)],ink,parent=group)
                if note.arrow[1]=="->":
                    theta = math.atan2(py-ty,px-tx)
                    for angle in (theta-0.4,theta+0.4):
                        backend.draw_polyline([(tx,ty),(tx+7*math.cos(angle),ty+7*math.sin(angle))],ink,parent=group)
            colour = note.color if note.color is not None \
                else _mx_color(theme["text_color"])
            _mx_draw_rich(backend, px, py, note.text,
                          note.size if note.size else size, colour,
                          anchor=note.anchor, rotation=-(note.rotation or 0), parent=group)

    # above this many bars, auto-labelling stops: the numbers would overlap and
    # add clutter rather than clarity.
    _MX_BAR_LABEL_LIMIT = 15

    def _should_label_bars(self, artist):
        if artist.label_groups:
            return True
        mode = artist.label_mode or self._bar_labels_mode
        if mode == "off":
            return False
        if mode == "on":
            return True
        # auto
        return len(artist.values) <= self._MX_BAR_LABEL_LIMIT

    def _draw_bar_labels(self, backend, group, artist, projection, view):
        """Write each bar\'s value just past its end.

        The value at the tip of the bar removes the need to read it off the
        axis, and the axis can then be dropped entirely for a cleaner look.
        Formatted through the same formatter as the ticks so 1200000 reads as
        1.2M here too.
        """
        spec = self._bar_labels_fmt
        if spec is None:
            spec = self.yformat if not artist.horizontal else self.xformat
        if spec is None:
            spec = self.figure.number_format
        formatter = _mx_make_formatter(spec, self._org)
        size = self.figure.tick_size * 0.9
        theme = _mx_theme(self.figure.theme)
        style = _mx_Style(fill=_mx_color(theme["text_color"]), font_size=size,
                          font_family="DejaVu Sans, sans-serif")
        for notes in artist.label_groups or (None,):
            for index, (pos, length) in enumerate(zip(artist.positions, artist.values)):
                self._org.stress(1)
                if not artist.parts[index].visible or (notes and not notes[index].visible):
                    continue
                val = artist.base + length
                text = notes[index].text if notes is not None else _mx_format(formatter, val)
                pad = notes[index].padding if notes is not None else 4.0
                point = (val, pos) if artist.horizontal else (pos, val)
                x, y, _ = projection.transform_point(point, view)
                if x is None:
                    continue
                if artist.horizontal:
                    x += pad if length >= 0 else -pad
                    y += size * 0.35
                    anchor = "start" if length >= 0 else "end"
                else:
                    y += -pad if length >= 0 else size + pad
                    anchor = "middle"
                backend.draw_text(x, y, text, style, anchor=anchor, parent=group)

    def _draw_spines(self, backend, group, rect, theme):
        """Draw only the frame edges the theme keeps.

        matplotlib keeps all four; the clean look keeps left and bottom; ggplot
        and fivethirtyeight keep none. Drawing per-edge rather than a closed box
        is what makes despine free -- a removed spine is simply an edge not
        drawn.
        """
        x0, y0, x1, y1 = rect
        spines = theme["spines"]
        style = _mx_Style(stroke=_mx_color(theme["axis_color"]), width=0.8)
        if theme["axis_color"] == theme["face"]:
            return
        if "bottom" in spines:
            backend.draw_polyline([(x0, y0), (x1, y0)], style, parent=group)
        if "top" in spines:
            backend.draw_polyline([(x0, y1), (x1, y1)], style, parent=group)
        if "left" in spines:
            backend.draw_polyline([(x0, y0), (x0, y1)], style, parent=group)
        if "right" in spines:
            backend.draw_polyline([(x1, y0), (x1, y1)], style, parent=group)

    def _draw_ticks(self, backend, group, projection, view, xticks, xlabels,
                    yticks, ylabels, rect, size):
        x0, y0, x1, y1 = rect
        theme = _mx_theme(self.figure.theme)
        for axis,values,labels in (("x",xticks,xlabels),("y",yticks,ylabels)):
            if axis=="x" and self._left:
                continue
            style = self._tick_style[axis]
            side = "bottom" if axis=="x" else ("right" if self._left else "left")
            tick_len = style.get("length",4)
            font = style.get("size",size)
            text_style = _mx_Style(fill=_mx_color(style.get("labelcolor",style.get("colors",theme["text_color"]))),
                                   font_size=font,font_family="DejaVu Sans, sans-serif")
            line_style = _mx_Style(stroke=_mx_color(style.get("color",style.get("colors",theme["axis_color"]))),
                                   width=style.get("width",0.8))
            for value,label in zip(values, labels):
                data = (value,view.limits[1]) if axis=="x" else (view.limits[0],value)
                px,py,_ = projection.transform_point(data,view)
                if px is None or py is None:
                    continue
                if axis=="x":
                    start,end = (px,y0),(px,y0+tick_len)
                    x,y,anchor = px,y0+tick_len+font,"middle"
                else:
                    origin,sign,anchor = (x1,1,"start") if self._left else (x0,-1,"end")
                    start,end = (origin,py),(origin+sign*tick_len,py)
                    x,y = origin+sign*(tick_len+3),py+font*0.35
                if style.get(side,True):
                    backend.draw_polyline([start,end],line_style,parent=group)
                note = self._tick_notes[axis].get(value)
                if not style.get("label"+side, style.get("visible", True)) or (note and not note.visible):
                    continue
                paint = text_style
                rotation = style.get("rotation", 0)
                if note:
                    label = note.text
                    if note.rotation is not None:
                        rotation = note.rotation
                    paint = _mx_Style(fill=note.color or text_style.fill,
                                      font_size=note.size or font, font_family=text_style.font_family)
                backend.draw_text(x, y, label, paint, anchor=anchor, rotation=-rotation, parent=group)

    def _draw_labels(self, backend, group, rect, size):
        x0, y0, x1, y1 = rect
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        if self.xlabel and not self._left and ("xlabel" not in self._labels or self._labels["xlabel"].visible):
            note = self._labels.get("xlabel")
            _mx_draw_rich(backend, cx, y0 + size * 3.0, self.xlabel, (note and note.size) or size,
                          (note and note.color) or _mx_color("#000000"), anchor="middle", parent=group)
        if self.ylabel and ("ylabel" not in self._labels or self._labels["ylabel"].visible):
            note = self._labels.get("ylabel")
            _mx_draw_rich(backend, x1+size*3.2 if self._left else x0-size*3.2, cy, self.ylabel,
                          (note and note.size) or size, (note and note.color) or _mx_color("#000000"), anchor="middle",
                          rotation=-90.0, parent=group)
        if self.title:
            theme = _mx_theme(self.figure.theme)
            align = theme["title_align"]
            tx = x0 if align == "left" else cx
            anchor = "start" if align == "left" else "middle"
            self._draw_title(backend, group, tx, y1 - 6.0, anchor,
                             theme["title_bold"], theme["text_color"])

    def _draw_polar_scale(self, backend, group, projection, view, rect, size,
                          r_ticks):
        """Draw the circular grid: radial rings, angular spokes, their labels.

        Drawn under the data would be ideal, but the data is already down by
        now; a light grid over it still reads, and polar plots are usually
        sparse enough that it does not clash.
        """
        theme = _mx_theme(self.figure.theme)
        rings, spokes, radial_labels, angle_labels = projection.polar_scale(
            view, r_ticks)
        grid_style = _mx_Style(stroke=_mx_color(theme["grid_color"]),
                               width=0.8)
        for ring in rings:
            backend.draw_polyline(ring, grid_style, parent=group)
        for spoke in spokes:
            backend.draw_polyline(spoke, grid_style, parent=group)
        text_style = _mx_Style(fill=_mx_color(theme["text_color"]),
                               font_size=size * 0.85,
                               font_family="DejaVu Sans, sans-serif")
        for lx, ly, value in radial_labels:
            backend.draw_text(lx, ly, _mx_num(float(value)), text_style,
                              anchor="start", parent=group)
        for lx, ly, degrees in angle_labels:
            backend.draw_text(lx, ly + size * 0.3,
                              "%d\u00b0" % degrees, text_style,
                              anchor="middle", parent=group)

    def _draw_title_only(self, backend, group, rect, size, region_top):
        """For non-Cartesian projections: the title above the scale ring.

        The title cannot sit on the top of the plotting rectangle, because a
        polar plot's outermost angle label lives there. It goes above the whole
        reserved region instead, clear of the labels.
        """
        x0, y0, x1, y1 = rect
        if self.title:
            title_baseline = region_top + self.figure.title_size * _MX_ASCENT \
                + 2.0
            _mx_draw_rich(backend, (x0 + x1) / 2.0, title_baseline, self.title,
                          self.figure.title_size, _mx_color("#000000"),
                          anchor="middle", parent=group)

    def _draw_title(self, backend, group, x, y, anchor, bold, colour):
        """The title, optionally bold and left-aligned per theme.

        Bold is applied through the backend text style; if the title carries a
        formula it falls back to the rich path without weight, since a bold
        maths font is out of scope here.
        """
        note = self._labels.get("title")
        colour = (note and note.color) or colour
        size = (note and note.size) or self.figure.title_size
        if note and not note.visible:
            return
        if "$" in self.title:
            _mx_draw_rich(backend, x, y, self.title, size,
                          _mx_color(colour), anchor=anchor, parent=group)
            return
        style = _mx_Style(fill=_mx_color(colour),
                          font_size=size,
                          font_family="DejaVu Sans, sans-serif")
        element = backend.draw_text(x, y, self.title, style, anchor=anchor,
                                    parent=group)
        if bold and element is not None:
            element.set("font-weight", "bold")

    def _draw_legend(self, backend, group, rect, entries):
        if not entries:
            return
        x0, y0, x1, y1 = rect
        size = self.figure.tick_size
        line_h = size * 1.5
        box_w = 40.0 + max(_mx_measure_rich(e.label, size, self._org)[0]
                           for e in entries)
        box_h = line_h * len(entries) + 8.0
        bx = x1 - box_w - 8.0
        by = y1 + 8.0
        frame = _mx_Style(fill=_mx_color("#ffffffcc"),
                          stroke=_mx_color("#cccccc"), width=0.8)
        backend.draw_rect(bx, by, box_w, box_h, frame, parent=group)
        for index, entry in enumerate(entries):
            ey = by + 8.0 + line_h * index + size * 0.5
            sx = bx + 8.0
            if entry.kind == "line":
                backend.draw_polyline([(sx, ey), (sx + 22.0, ey)], entry.style,
                                      parent=group)
                if entry.marker:
                    marker_style = _mx_Style(fill=entry.style.stroke)
                    backend.draw_markers([(sx + 11.0, ey)], entry.marker, 6.0,
                                         marker_style, parent=group)
            elif entry.kind == "marker":
                # a dot sample for scatter and errorbar, not a rectangle
                marker_style = _mx_Style(fill=entry.style.fill)
                backend.draw_markers([(sx + 11.0, ey)],
                                     entry.marker or _MX_LEGEND_DOT, 6.0,
                                     marker_style, parent=group)
            else:
                sample = _mx_Style(fill=entry.style.fill)
                backend.draw_rect(sx, ey - size * 0.35, 14.0, size * 0.7,
                                  sample, parent=group)
            _mx_draw_rich(backend, sx + 28.0, ey + size * 0.32, entry.label,
                          size, _mx_color("#000000"), anchor="start",
                          parent=group)


class _mx_Figure:
    """The page: a grid of axes and the method that renders them.

    A figure belongs to the session that made it and is charged to that
    session's organism. It holds the data its artists were given; that memory
    is counted against the organism while the figure is open and let go when
    it is closed.
    """

    __slots__ = ("session", "number", "label", "current_axes", "layout_pad", "width", "height", "axes_list", "facecolor",
                 "tick_size", "title_size", "number_format", "organism",
                 "dpi", "_closed", "warnings", "theme", "_live", "_warned")

    def __init__(self, session, organism, figsize=(6.4, 4.8), dpi=100,
                 facecolor=None, theme="clean"):
        self.session = session
        self.organism = organism
        self._live = 0
        self._closed = False
        self.warnings = []
        self._warned = set()
        with organism.scope():
            size = _mx_figsize(figsize, organism)
        resolution = _mx_real(dpi, "dpi", organism)
        if resolution <= 0:
            raise InputError("dpi must be positive, got %r" % (dpi,))
        self.dpi = resolution
        self.width = size[0] * resolution
        self.height = size[1] * resolution
        if not (_mx_finite(self.width) and _mx_finite(self.height)):
            raise InputError("figsize times dpi is too large to draw")
        self.theme = _mx_choice(theme, "theme", _mx_theme_names())
        palette = _mx_theme(self.theme)
        self.facecolor = _mx_color(facecolor, organism) if facecolor \
            else _mx_color(palette["face"])
        self.tick_size = 10.0 * resolution / 72.0
        self.title_size = 12.0 * resolution / 72.0
        self.number_format = "plain"
        self.layout_pad = 0.0
        self.current_axes = None
        self.axes_list = []
        organism.stress(8)

    # ------------------------------------------------------------- boundary

    def _mx_live_organism(self):
        if self._closed:
            raise StateError("this figure is closed")
        if self.session is not None:
            self.session._mx_live_organism()
        return self.organism

    def _mx_warn(self, message):
        """Add a line to `warnings`, once. A line is paid for like any other
        text the figure keeps, so a flood of them meets its own bill."""
        self.organism.stress(len(message) + 1)
        if message in self._warned:
            return
        self._mx_hold(2 * len(message) + _MX_WARNING_BYTES)
        self._warned.add(message)
        self.warnings.append(message)

    def _mx_ignored(self, method, key):
        """The warning for one keyword argument the call does not use."""
        self._mx_warn("%s: ignored keyword %s" % (method, _mx_key(key)))

    def _mx_hold(self, nbytes):
        """Cortisol for data this figure keeps, until it is closed."""
        self.organism.charge(nbytes)
        self._live += nbytes

    def _mx_drop(self, nbytes):
        if nbytes:
            self._live -= nbytes
            self.organism.release(nbytes)

    # ---------------------------------------------------------------- axes

    def _new_axes(self, rect, projection):
        self.organism.stress(64)
        kind = _mx_projection_class(projection)
        self._mx_hold(_MX_AXES_BYTES)
        axes = _mx_Axes(self, rect, kind)
        self.axes_list.append(axes)
        self._select_axes(axes)
        return axes

    def _select_axes(self, axes):
        self.current_axes = axes
        if self.session and self.session._figure is self:
            self.session._axes = axes

    @_mx_public
    def tight_layout(self, pad=1.08):
        pad = _mx_real(pad, "pad", self.organism)
        if pad < 0:
            raise InputError("pad must be non-negative")
        self.layout_pad = pad

    @_mx_public
    def add_axes(self, rect, projection="rectilinear"):
        """Axes at (left, bottom, width, height) in figure fractions."""
        with self.organism.scope():
            box = _mx_numbers(rect, "rect", self.organism)
        if len(box) != 4 or not all(_mx_finite(v) for v in box):
            raise InputError("rect must be four finite numbers: (left, "
                             "bottom, width, height)")
        return self._new_axes(tuple(box), projection)

    @_mx_public
    def add_grid(self, nrows, ncols, projection="rectilinear"):
        """A regular grid of axes, row-major. Returns a list of lists."""
        rows_n = _mx_count(nrows, "nrows", self.organism, minimum=1)
        cols_n = _mx_count(ncols, "ncols", self.organism, minimum=1)
        self.organism.stress(rows_n)
        self.organism.stress(rows_n * cols_n * 64)
        kind = _mx_projection_class(projection)
        # Build privately. Cancellation must not leave a partial grid on a reused figure.
        size = rows_n * cols_n * _MX_AXES_BYTES
        self._mx_hold(size)
        rows = []
        try:
            for r in range(rows_n):
                self.organism.stress(cols_n * 64)
                rows.append([_mx_Axes(self, _mx_cell(rows_n, cols_n, r, c), kind)
                             for c in range(cols_n)])
        except BaseException:
            self._mx_drop(size)
            raise
        for row in rows:
            self.axes_list.extend(row)
        self._select_axes(rows[-1][-1])
        return rows

    @_mx_public
    def add_subplot(self, nrows=1, ncols=1, index=1, projection="rectilinear"):
        """One cell of an nrows x ncols grid, numbered from 1, row by row.

        Accepts the three-digit form too: add_subplot(221).
        """
        if isinstance(nrows, int) and not isinstance(nrows, bool) \
                and 111 <= nrows <= 999 and ncols == 1 and index == 1:
            nrows, ncols, index = nrows // 100, nrows // 10 % 10, nrows % 10
        rows_n = _mx_count(nrows, "nrows", self.organism, minimum=1)
        cols_n = _mx_count(ncols, "ncols", self.organism, minimum=1)
        cell = _mx_count(index, "index", self.organism, minimum=1)
        self.organism.stress_magnitude(rows_n * cols_n, 21)
        if cell > rows_n * cols_n:
            raise InputError("index %d is outside a %dx%d grid"
                             % (cell, rows_n, cols_n))
        r, c = divmod(cell - 1, cols_n)
        return self._new_axes(_mx_cell(rows_n, cols_n, r, c), projection)

    @_mx_public
    def get_axes(self):
        return list(self.axes_list)

    # -------------------------------------------------------------- output

    @_mx_public
    def to_svg(self):
        """The figure as SVG text.

        Everything built for the drawing is charged as it is made and let go
        when the text is returned: the peak is what matters, not the sum over
        many renders.
        """
        organism = self.organism
        organism.stress(len(self.axes_list) + 1)
        with organism.scope():
            backend = _mx_Backend(self.width, self.height, organism,
                                  facecolor=self.facecolor)
            for axes in self.axes_list:
                axes._draw(backend, self.width, self.height)
            for message in backend.warnings:
                self._mx_warn(message)
            return backend.to_string()

    @_mx_public
    def savefig(self, fname=None, **kwargs):
        """The SVG text. The library writes no files: storing it is the
        caller's business, which is why the name is accepted and unused."""
        for key in kwargs:
            if key not in ("dpi", "bbox_inches", "format", "transparent",
                           "facecolor"):
                self._mx_ignored("savefig", key)
        return self.to_svg()

    def close(self):
        """Let go of the figure's data. Closing twice is harmless.

        The memory is released first and the call paid for afterwards, so even
        a task that has run out of serotonin gives its memory back.
        """
        self._release()
        if self.session is not None:
            self.session._mx_forget(self)
        self.organism.stress(1)

    def _release(self):
        if self._closed:
            return
        self._closed = True
        self.current_axes = None
        for axis in self.axes_list:
            axis.artists.clear()
            axis._text_notes.clear()
            axis._labels.clear()
            axis._tick_notes.clear()
            axis._tick_style.clear()
            axis.title = axis.xlabel = axis.ylabel = ""
            axis.categories.clear()
            axis.xticks_override = axis.yticks_override = None
            axis._left = axis._right = None
        self.axes_list = []
        live = self._live
        self._live = 0
        if live:
            self.organism.release(live)


def _mx_figsize(value, organism):
    if isinstance(value, (str, bytes)) or value is None:
        raise InputError("figsize must be (width, height) in inches")
    size = _mx_numbers(value, "figsize", organism)
    if len(size) != 2 or not all(_mx_finite(v) and v > 0 for v in size):
        raise InputError("figsize must be two positive numbers: (width, "
                         "height) in inches")
    return size


def _mx_cell(nrows, ncols, r, c):
    gap = 0.08
    cell_w = (1.0 - gap * (ncols + 1)) / ncols
    cell_h = (1.0 - gap * (nrows + 1)) / nrows
    if cell_w <= 0 or cell_h <= 0:
        gap = 0.0
        cell_w = 1.0 / ncols
        cell_h = 1.0 / nrows
    left = gap + c * (cell_w + gap)
    bottom = gap + (nrows - 1 - r) * (cell_h + gap)
    return (left, bottom, cell_w, cell_h)


class _mx_TextNote:
    """One ax.text annotation, kept until the figure is drawn."""

    visible = True
    target = arrow = rotation = None
    offset = False

    def __init__(self, x, y, text, color, size, anchor):
        self.x = x
        self.y = y
        self.text = text
        self.color = color
        self.size = size
        self.anchor = anchor


# ------------------------------------------------------------- arg parsing

def _mx_highlight(spec, count, axes):
    """(index, accent colour) from an int or an (index, colour) pair.

    Blue is the default accent because it is neutral (it does not signal good
    or bad the way green or red do) and safe for colour-vision deficiency. A
    caller who means something specific -- red for a loss, green for a gain --
    passes it explicitly.
    """
    if spec is None:
        return None, None
    colour = "#2B7CB3"
    if isinstance(spec, (tuple, list)):
        if len(spec) != 2:
            raise InputError("highlight must be an index or (index, colour)")
        spec, colour = spec
    index = _mx_count(spec, "highlight", axes._org)
    if index >= count:
        raise InputError("highlight index %d is outside %d bars"
                         % (index, count))
    return index, axes._colour(colour, "highlight")


def _mx_first(kwargs, *names):
    for name in names:
        if name in kwargs and kwargs[name] is not None:
            return kwargs[name]
    return None


def _mx_parse_plot_args(args, organism):
    """Turn plot's positional args into (xs, ys, fmt) triples.

    Handles plot(y), plot(x, y), plot(x, y, fmt) and repeated groups. Format
    strings are recognised by being short strings of the fmt alphabet. xs is
    None when only y was given.
    """
    organism.stress(len(args) + 1)
    if not args:
        raise InputError("plot needs at least the y values")
    series = []
    items = list(args)
    index = 0
    while index < len(items):
        first = items[index]
        if _mx_is_fmt(first):
            raise InputError("plot: a format string %r must follow the data "
                             "it styles" % (first,))
        if index + 1 < len(items) and not _mx_is_fmt(items[index + 1]):
            xs = first
            ys = items[index + 1]
            index += 2
        else:
            xs = None
            ys = first
            index += 1
        fmt = ""
        if index < len(items) and _mx_is_fmt(items[index]):
            fmt = items[index]
            index += 1
        series.append((xs, ys, fmt))
    return series


_MX_FMT_CHARS = frozenset("bgrcmykw-.,:o^vsdph+x*|_0123456789 ")


def _mx_is_fmt(value):
    return isinstance(value, str) and len(value) <= 8 and all(
        ch in _MX_FMT_CHARS for ch in value)


def _mx_parse_fmt(fmt):
    """Split a format string into colour, linestyle, marker."""
    if not fmt:
        return (None, None, None)
    colour_letters = {"b": "#0000ff", "g": "#008000", "r": "#ff0000",
                      "c": "#00bfbf", "m": "#bf00bf", "y": "#bfbf00",
                      "k": "#000000", "w": "#ffffff"}
    marker_letters = set("o^vsdph+x*")
    colour = linestyle = marker = None
    i = 0
    while i < len(fmt):
        ch = fmt[i]
        two = fmt[i:i + 2]
        if two in ("--", "-.", ":"):
            linestyle = two
            i += 2
            continue
        if ch == "-":
            linestyle = "-"
        elif ch == ":":
            linestyle = ":"
        elif ch in colour_letters:
            colour = colour_letters[ch]
        elif ch in marker_letters:
            marker = ch
        i += 1
    return (colour, linestyle, marker)
