# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Artists: the plot types, and the registry that holds them.

The other axis of extension. An artist knows its data and how to turn it into
primitives; it does not know the coordinate system -- it asks the projection to
place its points -- and it does not know the layout. That ignorance is what lets
a line be drawn in any projection and a new projection serve every existing
artist, instead of a class per (type, projection) pair.

Registration mirrors the projection registry and the formula engine's construct
registry: an artist is added by decorating a class, and Axes dispatches through
the registry rather than naming types one by one.
"""

from bisect import bisect_left
from types import MappingProxyType
import math

from ._errors import InputError
from ._registry import _mx_Registry
from ._transforms import _mx_Bounds, _mx_finite, _mx_fraction
from ._backend import _mx_Style
from ._color import _mx_color, _mx_cycle_color
from ._cmap import _mx_colormap_color
from ._stats import _mx_percentile, _mx_kde

# A unit circle marker path (radius 1, centred on origin), scaled per use by the
# backend. Storing markers as unit shapes lets one definition serve every size.
# A circle as four cubic Beziers, not an arc: the marker scaler
# multiplies every number in the path, and arc flags (large-arc,
# sweep) are 0/1 booleans that must not be scaled -- a circle built
# from beziers has only coordinates, so scaling it is safe.
_MX_MARKER_CIRCLE = "M 1 0 C 1 0.5523 0.5523 1 0 1 C -0.5523 1 -1 0.5523 -1 0 C -1 -0.5523 -0.5523 -1 0 -1 C 0.5523 -1 1 -0.5523 1 0 Z"
_MX_MARKER_SQUARE = "M -1 -1 L 1 -1 L 1 1 L -1 1 Z"

# scatter's default size is markersize squared, in points squared: 6*6 = 36,
# NOT 72. A different value throws every scatter off scale.
_MX_DEFAULT_SCATTER_S = 36.0
_MX_DEFAULT_MARKERSIZE = 6.0
_MX_DEFAULT_LINEWIDTH = 1.5

_MX_DASHES = MappingProxyType({
    "-": None, "solid": None,
    "--": (3.7, 1.6), "dashed": (3.7, 1.6),
    ":": (1.0, 1.65), "dotted": (1.0, 1.65),
    "-.": (6.4, 1.6, 1.0, 1.6), "dashdot": (6.4, 1.6, 1.0, 1.6),
})


class _mx_LegendEntry:
    __slots__ = ("label", "kind", "style", "marker")

    def __init__(self, label, kind, style, marker=None):
        self.label = label
        self.kind = kind
        self.style = style
        self.marker = marker


def _mx_paint(spec, palette, alpha=None, index=0):
    """Choose one paint before applying opacity. A missing paint stays missing."""
    if isinstance(spec, list):
        spec = spec[index % len(spec)] if spec else None
    if spec is None:
        rgba = _mx_cycle_color(palette) if palette is not None else None
    else:
        # Axes has already converted the input to byte channels. Parsing
        # (0, 0, 0, 1) again would turn a nearly invisible black opaque.
        rgba = spec if isinstance(spec, tuple) and len(spec) == 4 else _mx_color(spec)
    return rgba if rgba is None or alpha is None else (*rgba[:3], round(alpha * 255))


class _mx_BarLabel:
    __slots__ = ("text", "padding", "visible", "__weakref__")

    def __init__(self, text, padding):
        self.visible = True
        self.text = text
        self.padding = padding


class _mx_Part:
    """Style of one independently addressable part of a series."""
    visible = True
    alpha = None
    color = None
    width = None

    def paint(self, fallback, alpha=None):
        value = _mx_paint(self.color, None) if self.color is not None else fallback
        opacity = self.alpha if self.alpha is not None else alpha
        return value if value is None or opacity is None else (*value[:3], round(opacity * 255))


class _mx_Artist:
    """Base of every plot type."""

    visible = True
    alpha = None
    label = None
    def work_size(self):
        return (sum(len(getattr(self,k,())) for k in ("xs","values","positions","_counts")) +
                sum(len(row) for row in getattr(self,"groups",())) +
                len(getattr(self,"series",())) * len(getattr(self,"xs",())))

    KIND = None
    ZORDER = 2
    # a few artists own the whole axes and want no rectangular frame, ticks or
    # labels around them -- a pie is proportions of a circle, not data on axes.
    # An artist advertises this and Axes honours it.
    WANTS_FRAME = True

    def data_bounds(self):
        raise InputError("artist %s does not implement data_bounds()"
                         % type(self).__name__)

    def sticky_edges(self):
        """Axis values autoscale must not add a margin around, e.g. the zero a
        bar sits on. (which, value) pairs; empty by default."""
        return ()

    def draw(self, backend, projection, view, parent, palette_index):
        raise InputError("artist %s does not implement draw()"
                         % type(self).__name__)

    def legend_entry(self, palette_index):
        return None


_MX_ARTISTS = _mx_Registry("artist")


def _mx_artist(cls):
    return _MX_ARTISTS.add(getattr(cls, "KIND", None), cls)


# ------------------------------------------------------------------- line

@_mx_artist
class _mx_Line2D(_mx_Artist):
    """A polyline through data points, optionally with markers.

    The artist never projects its own points: it hands them to the projection
    and draws whatever comes back. So the same class draws a line on a linear
    plot, a log plot and (once it exists) a polar plot, with no change.
    """

    KIND = "line"
    ZORDER = 2

    __slots__ = ("xs", "ys", "color", "width", "dash", "marker",
                 "markersize", "alpha", "label")

    def __init__(self, xs, ys, color=None, linewidth=None, linestyle="-",
                 marker=None, markersize=None, alpha=None, label=None):
        self.xs = list(xs)
        self.ys = list(ys)
        self.color = color
        self.width = linewidth if linewidth is not None \
            else _MX_DEFAULT_LINEWIDTH
        self.linestyle = linestyle
        self.dash = _MX_DASHES.get(linestyle, None)
        self.marker = marker
        self.markersize = markersize if markersize is not None \
            else _MX_DEFAULT_MARKERSIZE
        self.alpha = alpha
        self.label = label

    def _resolve_color(self, palette_index, index=0):
        return _mx_paint(self.color, palette_index, self.alpha, index)

    def data_bounds(self):
        bounds = _mx_Bounds()
        for x, y in zip(self.xs, self.ys):
            bounds.include_point(x, y)
        return bounds

    def draw(self, backend, projection, view, parent, palette_index):
        colour = self._resolve_color(palette_index)
        points = projection.transform_path(list(zip(self.xs, self.ys)), view,
                                            backend.organism)
        if self.linestyle != "none":
            style = _mx_Style(stroke=colour, width=self.width, dash=self.dash,
                              cap="round", join="round")
            backend.draw_polyline([(p[0], p[1]) for p in points], style, parent=parent)
        if self.marker is not None:
            marker_style = _mx_Style(fill=colour)
            path = _MX_MARKER_SQUARE if self.marker == "s" else _MX_MARKER_CIRCLE
            backend.draw_markers([(p[0], p[1]) for p in points], path,
                                 self.markersize, marker_style, parent=parent)

    def legend_entry(self, palette_index):
        if self.label is None:
            return None
        colour = self._resolve_color(palette_index)
        return _mx_LegendEntry(
            self.label, "line",
            _mx_Style(stroke=colour, width=self.width, dash=self.dash),
            marker=(self.marker and (_MX_MARKER_SQUARE if self.marker == "s"
                                     else _MX_MARKER_CIRCLE)))


# ------------------------------------------------------------------- scatter

@_mx_artist
class _mx_Scatter(_mx_Artist):
    """Points, drawn through the backend's marker mechanism.

    Always via draw_markers, never as individual paths: a scatter of many
    thousands of points must reference one marker definition, or the SVG is
    unusable.
    """

    KIND = "scatter"
    ZORDER = 3

    __slots__ = ("xs", "ys", "size", "color", "marker", "alpha",
                 "edgecolor", "edgewidth", "label")

    def __init__(self, xs, ys, s=None, c=None, marker="o", alpha=None,
                 edgecolors=None, linewidths=None, label=None):
        self.xs = list(xs)
        self.ys = list(ys)
        self.size = s if s is not None else _MX_DEFAULT_SCATTER_S
        self.color = c
        self.marker = marker
        self.alpha = alpha
        self.edgecolor = edgecolors
        self.edgewidth = linewidths if linewidths is not None else 1.0
        self.label = label

    def _marker_pixels(self):
        # s is an area in points squared; the marker's radius in pixels is the
        # square root, halved because the unit marker has radius 1 (diameter 2)
        return math.sqrt(self.size)

    def _resolve_color(self, palette_index, index=0):
        return _mx_paint(self.color, palette_index, self.alpha, index)

    def data_bounds(self):
        bounds = _mx_Bounds()
        for x, y in zip(self.xs, self.ys):
            bounds.include_point(x, y)
        return bounds

    def draw(self, backend, projection, view, parent, palette_index):
        path = _MX_MARKER_SQUARE if self.marker == "s" else _MX_MARKER_CIRCLE
        # Preserve source order, including overpainting and missing coordinates.
        for i, point in enumerate(zip(self.xs, self.ys)):
            backend.organism.stress(1)
            x, y, _ = projection.transform_point(point, view)
            if x is None or y is None:
                continue
            colour = self._resolve_color(palette_index, i)
            edge = colour if self.edgecolor == "face" else _mx_paint(self.edgecolor, None, self.alpha, i)
            area = self.size[i % len(self.size)] if isinstance(self.size, list) else self.size
            style = _mx_Style(fill=colour, stroke=edge, width=self.edgewidth)
            backend.draw_markers([(x, y)], path, math.sqrt(area), style, parent=parent)

    def legend_entry(self, palette_index):
        if self.label is None:
            return None
        colour = self._resolve_color(palette_index)
        path = _MX_MARKER_SQUARE if self.marker == "s" else _MX_MARKER_CIRCLE
        return _mx_LegendEntry(self.label, "marker", _mx_Style(fill=colour),
                               marker=path)


# ------------------------------------------------------------------- bars

@_mx_artist
class _mx_Bars(_mx_Artist):
    """Rectangles from a baseline, vertical or horizontal.

    Declares a sticky edge at the baseline so autoscale does not float the bars
    off the zero line -- a bar hanging above the axis is the classic tell of a
    missing sticky edge.
    """

    KIND = "bars"
    ZORDER = 1

    __slots__ = ("positions", "values", "width", "base", "horizontal",
                 "color", "edgecolor", "edgewidth", "alpha", "label",
                 "highlight_index", "highlight_color", "label_mode", "label_groups")

    def __init__(self, positions, values, width=0.8, bottom=None,
                 horizontal=False, color=None, edgecolor=None, linewidth=None,
                 alpha=None, label=None, highlight_index=None,
                 highlight_color=None):
        self.label_mode = None
        self.label_groups = []
        self.parts = [_mx_Part() for _ in values]
        self.positions = list(positions)
        self.values = list(values)
        self.width = width
        self.highlight_index = highlight_index
        self.highlight_color = highlight_color
        self.base = 0.0 if bottom is None else bottom
        self.horizontal = horizontal
        self.color = color
        self.edgecolor = edgecolor
        self.edgewidth = linewidth if linewidth is not None else (1.0 if edgecolor else 0.0)
        self.alpha = alpha
        self.label = label

    def _resolve_color(self, palette_index, index=0):
        return _mx_paint(self.color, palette_index, self.alpha, index)

    def data_bounds(self):
        bounds = _mx_Bounds()
        half = self.width / 2.0
        for pos, length in zip(self.positions, self.values):
            val = self.base + length
            if self.horizontal:
                bounds.include_point(self.base, pos - half)
                bounds.include_point(val, pos + half)
            else:
                bounds.include_point(pos - half, self.base)
                bounds.include_point(pos + half, val)
        return bounds

    def sticky_edges(self):
        return (("y" if not self.horizontal else "x", self.base),)

    def draw(self, backend, projection, view, parent, palette_index):
        half = self.width / 2.0
        accent = _mx_color("#cccccc")
        for index, (pos, length) in enumerate(zip(self.positions, self.values)):
            val = self.base + length
            colour = self._resolve_color(palette_index, index)
            edge = self.edgecolor[index % len(self.edgecolor)] if isinstance(self.edgecolor, list) else self.edgecolor
            if self.highlight_index is not None:
                if index != self.highlight_index:
                    colour = accent
                elif self.highlight_color:
                    colour = _mx_color(self.highlight_color)
            part = self.parts[index]
            if not part.visible:
                continue
            alpha = self.alpha if part.alpha is None else part.alpha
            fill = part.paint(colour, alpha)
            stroke = fill if edge == "face" else _mx_paint(edge, None, alpha)
            bar_style = _mx_Style(fill=fill, stroke=stroke, width=self.edgewidth)
            if self.horizontal:
                corners = [(self.base, pos - half), (val, pos - half),
                           (val, pos + half), (self.base, pos + half)]
            else:
                corners = [(pos - half, self.base), (pos - half, val),
                           (pos + half, val), (pos + half, self.base)]
            points = projection.transform_path(corners, view,
                                                backend.organism)
            backend.draw_polyline([(p[0], p[1]) for p in points], bar_style,
                                  closed=True, parent=parent)

    def legend_entry(self, palette_index):
        if self.label is None:
            return None
        colour = self._resolve_color(palette_index)
        return _mx_LegendEntry(self.label, "patch", _mx_Style(fill=colour))


# ------------------------------------------------------------------- fill

@_mx_artist
class _mx_Fill(_mx_Artist):
    """A filled band between two y-curves over shared x.

    Registered like any other artist and drawing through the projection like
    any other artist: adding it touches nothing in Axes or the backend. That is
    the gate this type exists to test.
    """

    KIND = "fill"
    ZORDER = 1

    __slots__ = ("xs", "y1", "y2", "color", "alpha", "label")

    def __init__(self, xs, y1, y2=0.0, color=None, alpha=None, label=None):
        self.xs = list(xs)
        self.y1 = list(y1)
        if isinstance(y2, (int, float)):
            self.y2 = [float(y2)] * len(self.xs)
        else:
            self.y2 = list(y2)
        self.color = color
        self.alpha = alpha
        self.label = label

    def _resolve_color(self, palette_index, index=0):
        return _mx_paint(self.color, palette_index, self.alpha, index)

    def data_bounds(self):
        bounds = _mx_Bounds()
        for x, a, b in zip(self.xs, self.y1, self.y2):
            bounds.include_point(x, a)
            bounds.include_point(x, b)
        return bounds

    def draw(self, backend, projection, view, parent, palette_index):
        colour = self._resolve_color(palette_index)
        style = _mx_Style(fill=colour)
        # the closed polygon runs along the upper curve and back along the
        # lower one; the projection places every vertex, so this works in any
        # coordinate system without the artist knowing which
        upper = list(zip(self.xs, self.y1))
        lower = list(zip(reversed(self.xs), reversed(self.y2)))
        ring = projection.transform_path(upper + lower, view, backend.organism)
        backend.draw_polyline([(p[0], p[1]) for p in ring], style,
                              closed=True, parent=parent)

    def legend_entry(self, palette_index):
        if self.label is None:
            return None
        return _mx_LegendEntry(self.label, "patch",
                               _mx_Style(fill=self._resolve_color(
                                   palette_index)))


# ------------------------------------------------------------------- step

@_mx_artist
class _mx_Step(_mx_Artist):
    """A step line: value held constant between x positions.

    `where` decides where the riser sits -- 'pre' before the point, 'post'
    after, 'mid' halfway. Built by expanding the data into a staircase of
    points and then drawing it exactly as a line does, so it inherits the
    line's projection-agnosticism for free.
    """

    KIND = "step"
    ZORDER = 2

    __slots__ = ("xs", "ys", "where", "color", "width", "alpha", "label")

    def __init__(self, xs, ys, where="pre", color=None, linewidth=None,
                 alpha=None, label=None):
        self.xs = list(xs)
        self.ys = list(ys)
        self.where = where
        self.color = color
        self.width = linewidth if linewidth is not None \
            else _MX_DEFAULT_LINEWIDTH
        self.alpha = alpha
        self.label = label

    def _staircase(self):
        xs, ys = self.xs, self.ys
        if not xs:
            return []
        points = []
        if self.where == "mid":
            points.append((xs[0], ys[0]))
            for i in range(1, len(xs)):
                mid = (xs[i - 1] + xs[i]) / 2.0
                points.append((mid, ys[i - 1]))
                points.append((mid, ys[i]))
            points.append((xs[-1], ys[-1]))
        elif self.where == "post":
            for i in range(len(xs)):
                points.append((xs[i], ys[i]))
                if i + 1 < len(xs):
                    points.append((xs[i + 1], ys[i]))
        else:  # pre
            for i in range(len(xs)):
                if i > 0:
                    points.append((xs[i], ys[i - 1]))
                points.append((xs[i], ys[i]))
        return points

    def _resolve_color(self, palette_index, index=0):
        return _mx_paint(self.color, palette_index, self.alpha, index)

    def data_bounds(self):
        bounds = _mx_Bounds()
        for x, y in zip(self.xs, self.ys):
            bounds.include_point(x, y)
        return bounds

    def draw(self, backend, projection, view, parent, palette_index):
        colour = self._resolve_color(palette_index)
        style = _mx_Style(stroke=colour, width=self.width, dash=getattr(self,"dash",None), cap="butt",
                          join="miter")
        points = projection.transform_path(self._staircase(), view,
                                            backend.organism)
        backend.draw_polyline([(p[0], p[1]) for p in points], style,
                              parent=parent)

    def legend_entry(self, palette_index):
        if self.label is None:
            return None
        return _mx_LegendEntry(self.label, "line",
                               _mx_Style(stroke=self._resolve_color(
                                   palette_index), width=self.width))


# ------------------------------------------------------------------- errorbar

@_mx_artist
class _mx_ErrorBar(_mx_Artist):
    """Points with error whiskers.

    Draws the central line or markers, then a vertical (or horizontal) whisker
    at each point with a cap. Each whisker is a tiny path placed by the
    projection, so error bars work in any coordinate system without special
    casing.
    """

    KIND = "errorbar"
    ZORDER = 3

    __slots__ = ("xs", "ys", "yerr", "xerr", "color", "capsize", "width",
                 "label")

    def __init__(self, xs, ys, yerr=None, xerr=None, color=None, capsize=3.0,
                 linewidth=None, label=None):
        self.xs = list(xs)
        self.ys = list(ys)
        self.yerr = _mx_as_list(yerr, len(self.xs))
        self.xerr = _mx_as_list(xerr, len(self.xs))
        self.color = color
        self.capsize = capsize
        self.data_line = None
        self.errors = {axis: _mx_Part() for axis, data in (("x", xerr), ("y", yerr)) if data is not None}
        self.caps = {(axis, side): _mx_Part() for axis in self.errors for side in (-1, 1) if capsize}
        self.width = linewidth if linewidth is not None else 1.0
        self.label = label

    def _resolve_color(self, palette_index, index=0):
        return _mx_paint(self.color, palette_index, self.alpha, index)

    def data_bounds(self):
        bounds = _mx_Bounds()
        for i, (x, y) in enumerate(zip(self.xs, self.ys)):
            bounds.include_point(x, y)
            if self.yerr:
                bounds.include_point(x, y - self.yerr[i])
                bounds.include_point(x, y + self.yerr[i])
            if self.xerr:
                bounds.include_point(x - self.xerr[i], y)
                bounds.include_point(x + self.xerr[i], y)
        return bounds

    def draw(self, backend, projection, view, parent, palette_index):
        colour = self._resolve_color(palette_index)
        if self.data_line is not None and self.data_line.visible:
            self.data_line.draw(backend, projection, view, parent, palette_index)
        for axis, part in self.errors.items():
            for i, (x, y) in enumerate(zip(self.xs, self.ys)):
                error = self.yerr[i] if axis == "y" else self.xerr[i]
                dx, dy = (0, error) if axis == "y" else (error, 0)
                points = [projection.transform_point((x+k*dx,y+k*dy), view)[:2] for k in (-1,1)]
                if any(px is None or py is None for px,py in points):
                    continue
                if part.visible:
                    backend.draw_polyline(points, _mx_Style(stroke=part.paint(colour),
                                          width=part.width or self.width), parent=parent)
                for side, (px,py) in zip((-1,1), points):
                    cap = self.caps.get((axis,side))
                    if cap is not None and cap.visible:
                        ox,oy = (self.capsize,0) if axis=="y" else (0,self.capsize)
                        backend.draw_polyline([(px-ox,py-oy),(px+ox,py+oy)],
                                              _mx_Style(stroke=cap.paint(colour),
                                                        width=cap.width or self.width), parent=parent)

    def legend_entry(self, palette_index):
        if self.label is None:
            return None
        return _mx_LegendEntry(self.label, "marker",
                               _mx_Style(fill=self._resolve_color(
                                   palette_index)), marker=_MX_MARKER_CIRCLE)


def _mx_as_list(value, length):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return [float(value)] * length
    return list(value)


# ------------------------------------------------------------------- hist

@_mx_artist
class _mx_Hist(_mx_Artist):
    """A histogram: bins the data itself, then draws bars.

    The default bin count is 10, matching plt.hist and deliberately NOT
    seaborn's 'auto' -- the two disagree and must not be reconciled. Binning is
    done here rather than asked of the caller, because hist's job is to turn raw
    values into counts.
    """

    KIND = "hist"
    ZORDER = 1

    __slots__ = ("values", "bins", "density", "color", "edgecolor", "alpha",
                 "label", "_edges", "_counts")

    def __init__(self, values, bins=10, density=False, color=None,
                 edgecolor=None, alpha=None, label=None):
        self.values = [v for v in values if _mx_finite(v)]
        self.bins = bins
        self.density = density
        self.color = color
        self.edgecolor = edgecolor
        self.alpha = alpha
        self.label = label
        self._edges, self._counts = self._bin()
        self.parts = [_mx_Part() for _ in self._counts]

    def _bin(self):
        if not self.values:
            return [0.0, 1.0], [0]
        lo = min(self.values)
        hi = max(self.values)
        if hi == lo:
            lo, hi = lo - 0.5, hi + 0.5
            if lo == hi:
                lo, hi = lo - abs(lo) * 1e-9, hi + abs(hi) * 1e-9
        n = self.bins
        step = hi / n - lo / n
        edges = [lo + step * i for i in range(n)] + [hi]
        counts = [0] * n
        for v in self.values:
            index = int(_mx_fraction(v, lo, hi) * n)
            if index >= n:
                index = n - 1
            elif index < 0:
                index = 0
            counts[index] += 1
        if self.density:
            total = len(self.values) * step
            if total > 0.0 and _mx_finite(total):
                counts = [c / total for c in counts]
        return edges, counts

    def _resolve_color(self, palette_index, index=0):
        return _mx_paint(self.color, palette_index, self.alpha, index)

    def sticky_edges(self):
        return (("y", 0.0),)

    def data_bounds(self):
        bounds = _mx_Bounds()
        for i, count in enumerate(self._counts):
            bounds.include_point(self._edges[i], 0.0)
            bounds.include_point(self._edges[i + 1], count)
        return bounds

    def draw(self, backend, projection, view, parent, palette_index):
        colour = self._resolve_color(palette_index)
        for i, count in enumerate(self._counts):
            part = self.parts[i]
            if not part.visible:
                continue
            edge = _mx_paint(self.edgecolor or "white", None,
                             self.alpha if part.alpha is None else part.alpha)
            style = _mx_Style(fill=part.paint(colour, self.alpha), stroke=edge, width=0.5)
            corners = [(self._edges[i], 0.0), (self._edges[i], count),
                       (self._edges[i + 1], count), (self._edges[i + 1], 0.0)]
            points = projection.transform_path(corners, view,
                                                backend.organism)
            backend.draw_polyline([(p[0], p[1]) for p in points], style,
                                  closed=True, parent=parent)

    def legend_entry(self, palette_index):
        if self.label is None:
            return None
        return _mx_LegendEntry(self.label, "patch",
                               _mx_Style(fill=self._resolve_color(
                                   palette_index)))


# ------------------------------------------------------------------- pie

@_mx_artist
class _mx_Pie(_mx_Artist):
    """A pie chart: wedges sized by value share.

    Its own geometry rather than a projection: a pie is not data in a
    coordinate system, it is proportions of a circle, so it draws directly in
    the axes rectangle and reports fixed bounds. This is the honest exception
    to going through a projection, and it stays contained in one artist.
    """

    KIND = "pie"
    ZORDER = 1
    WANTS_FRAME = False

    __slots__ = ("values", "labels", "colors", "start_angle", "_total")

    def __init__(self, values, labels=None, colors=None, startangle=90.0):
        self.values = [max(0.0, v) for v in values]
        self.labels = [_mx_BarLabel(name, 0) for name in (labels or [""] * len(values))]
        self.colors = colors
        self.start_angle = startangle
        self._total = sum(self.values) or 1.0
        self.parts = [_mx_Part() for _ in values]
        self.autotexts = []

    def data_bounds(self):
        # a pie fixes its own square extent; report a unit box so autoscale
        # gives it room without stretching
        return _mx_Bounds(-1.3, -1.3, 1.3, 1.3)

    def draw(self, backend, projection, view, parent, palette_index):
        x0, y0, x1, y1 = view.rect
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        radius = min(abs(x1 - x0), abs(y1 - y0)) / 2.0 * 0.8
        angle = math.radians(self.start_angle)
        for i, value in enumerate(self.values):
            sweep = value / self._total * 2.0 * math.pi
            colour = _mx_paint(self.colors, i, index=i)
            style = _mx_Style(fill=self.parts[i].paint(colour), stroke=_mx_color("#ffffff"),
                              width=1.0)
            wedge = _mx_wedge_path(cx, cy, radius, angle, angle - sweep)
            title = None
            if self.labels:
                pct = value / self._total * 100.0
                title = "%s: %.1f%%" % (self.labels[i].text, pct)
            if self.parts[i].visible:
                _mx_draw_wedge(backend, wedge, style, parent, title)
            if self.autotexts and self.autotexts[i].visible:
                mid = angle - sweep / 2.0
                backend.draw_text(cx + radius * 0.6 * math.cos(mid), cy - radius * 0.6 * math.sin(mid),
                                  self.autotexts[i].text, _mx_Style(fill=_mx_color("black"), font_size=10),
                                  anchor="middle", parent=parent)
            if self.labels and self.labels[i].visible:
                mid = angle - sweep / 2.0
                lx = cx + radius * 1.15 * math.cos(mid)
                ly = cy - radius * 1.15 * math.sin(mid)
                text_style = _mx_Style(fill=_mx_color("#000000"),
                                       font_size=10.0,
                                       font_family="DejaVu Sans, sans-serif")
                backend.draw_text(lx, ly, self.labels[i].text, text_style,
                                  anchor="middle", parent=parent)
            angle -= sweep

    def legend_entry(self, palette_index):
        return None


def _mx_wedge_path(cx, cy, radius, a0, a1):
    """Points of a pie wedge from angle a0 to a1 (radians, y up)."""
    points = [(cx, cy)]
    steps = max(2, int(abs(a0 - a1) / (math.pi / 32)) + 1)
    for s in range(steps + 1):
        a = a0 + (a1 - a0) * s / steps
        points.append((cx + radius * math.cos(a), cy - radius * math.sin(a)))
    points.append((cx, cy))
    return points


def _mx_draw_wedge(backend, points, style, parent, title):
    backend.draw_polyline(points, style, closed=True, parent=parent,
                          title=title)


# ------------------------------------------------------------------- heatmap

@_mx_artist
class _mx_Heatmap(_mx_Artist):
    """A grid of coloured cells, value mapped to colour through a colormap.

    Covers imshow and seaborn's heatmap: a 2D array becomes a grid of
    rectangles, each filled by its value's place in the colormap. Cells are
    plain rectangles placed by the projection, so a heatmap works on ordinary
    axes; the colour, not the geometry, carries the data.
    """

    KIND = "heatmap"
    ZORDER = 0

    __slots__ = ("data", "cmap", "vmin", "vmax", "annotate", "cell_labels")

    def __init__(self, data, cmap="viridis", vmin=None, vmax=None,
                 annotate=False):
        self.data = [list(row) for row in data]
        self.cmap = cmap
        finite = [v for row in self.data for v in row if _mx_finite(v)]
        self.vmin = vmin if vmin is not None else (min(finite)
                                                   if finite else 0.0)
        self.vmax = vmax if vmax is not None else (max(finite)
                                                   if finite else 1.0)
        if self.vmax == self.vmin:
            self.vmax = self.vmin + 1.0
        self.annotate = annotate

    def data_bounds(self):
        rows = len(self.data)
        cols = len(self.data[0]) if rows else 0
        return _mx_Bounds(0.0, 0.0, float(cols), float(rows))

    def draw(self, backend, projection, view, parent, palette_index):
        rows = len(self.data)
        backend.organism.stress(rows * (len(self.data[0]) if rows else 0))
        for r, row in enumerate(self.data):
            for c, value in enumerate(row):
                if not _mx_finite(value):
                    continue
                fraction = _mx_fraction(value, self.vmin, self.vmax)
                colour = _mx_colormap_color(self.cmap, fraction)
                # cell spans one unit; y flips because row 0 is at the top
                y_top = rows - r
                corners = [(c, y_top - 1), (c + 1, y_top - 1),
                           (c + 1, y_top), (c, y_top)]
                points = projection.transform_path(corners, view,
                                                    backend.organism)
                style = _mx_Style(fill=colour)
                title = "%.3g" % value
                backend.draw_polyline([(p[0], p[1]) for p in points], style,
                                      closed=True, parent=parent, title=title)
                if self.annotate:
                    centre = projection.transform_point(
                        (c + 0.5, y_top - 0.5), view)
                    if centre[0] is None:
                        continue
                    # dark text on light cells, light on dark
                    lum = 0.299 * colour[0] + 0.587 * colour[1] \
                        + 0.114 * colour[2]
                    ink = "#000000" if lum > 140 else "#ffffff"
                    text_style = _mx_Style(fill=_mx_color(ink), font_size=9.0,
                                           font_family="DejaVu Sans, "
                                           "sans-serif")
                    backend.draw_text(centre[0], centre[1] + 3.0,
                                      "%.3g" % value, text_style,
                                      anchor="middle", parent=parent)

    def legend_entry(self, palette_index):
        return None


# ------------------------------------------------------------------- contour

@_mx_artist
class _mx_Contour(_mx_Artist):
    """Contour lines of a 2D field, by marching squares.

    For each level, every grid cell is inspected: where the level crosses the
    cell edges, a short segment is drawn, interpolated to the exact crossing.
    The classic marching-squares method -- the same one contour plots have used
    for decades -- assembled per cell, so no cell-to-cell state and no special
    cases beyond the sixteen edge patterns, which reduce to a handful once
    symmetry is used.
    """

    KIND = "contour"
    ZORDER = 2

    __slots__ = ("data", "levels", "cmap", "filled", "_zmin", "_zmax")

    def __init__(self, data, levels=8, cmap="viridis", filled=False):
        self.data = [list(row) for row in data]
        finite = [v for row in self.data for v in row if _mx_finite(v)]
        self._zmin = min(finite) if finite else 0.0
        self._zmax = max(finite) if finite else 1.0
        if self._zmax == self._zmin:
            self._zmax = self._zmin + 1.0
        if isinstance(levels, int):
            step = self._zmax / (levels + 1) - self._zmin / (levels + 1)
            self.levels = [self._zmin + step * (i + 1) for i in range(levels)]
            if filled:
                self.levels = [self._zmin, *self.levels, self._zmax]
        else:
            self.levels = [v for v in levels if _mx_finite(v)]
        self.cmap = cmap
        self.filled = filled

    def data_bounds(self):
        rows = len(self.data)
        cols = len(self.data[0]) if rows else 0
        return _mx_Bounds(0.0, 0.0, float(cols - 1), float(rows - 1))

    def draw(self, backend, projection, view, parent, palette_index):
        rows = len(self.data)
        cols = len(self.data[0]) if rows else 0
        span = self._zmax - self._zmin
        if self.filled:
            self._draw_filled(backend, projection, view, parent, rows, cols,
                              span)
            return
        for level in self.levels:
            fraction = _mx_fraction(level, self._zmin, self._zmax)
            colour = _mx_colormap_color(self.cmap, fraction)
            style = _mx_Style(stroke=colour, width=1.2, cap="round")
            segments = _mx_marching_squares(self.data, level, rows, cols)
            for (x0, y0), (x1, y1) in segments:
                # data y grows down the rows, flip for the plot
                p0 = projection.transform_point((x0, (rows - 1) - y0), view)
                p1 = projection.transform_point((x1, (rows - 1) - y1), view)
                backend.draw_polyline([(p0[0], p0[1]), (p1[0], p1[1])], style,
                                      parent=parent)

    def _draw_filled(self, backend, projection, view, parent, rows, cols,
                     span):
        _mx_contour_filled(self, backend, projection, view, parent, rows,
                           cols, span)

    def legend_entry(self, palette_index):
        return None


def _mx_contour_filled(artist, backend, projection, view, parent, rows, cols,
                       span):
    """Fill each grid cell by its mean value, quantised to the nearest band.

    A stepped fill between contour levels -- contourf. Cheaper than clipping
    polygons to level bands and, at a reasonable grid resolution, visually the
    same.
    """
    for r in range(rows - 1):
        for c in range(cols - 1):
            vals = [artist.data[r][c], artist.data[r][c + 1],
                    artist.data[r + 1][c + 1], artist.data[r + 1][c]]
            if not all(_mx_finite(v) for v in vals):
                continue
            mean = vals[0] * 0.25 + vals[1] * 0.25 + vals[2] * 0.25 \
                + vals[3] * 0.25
            # Filled intervals are closed on the right, with the first
            # interval including its lower bound. No implicit extension.
            levels = artist.levels
            if mean < levels[0] or mean > levels[-1]:
                continue
            upper = bisect_left(levels, mean, lo=1)
            midpoint = levels[upper-1] * 0.5 + levels[upper] * 0.5
            fraction = _mx_fraction(midpoint, levels[0], levels[-1])
            colour = _mx_colormap_color(artist.cmap, fraction)
            corners = [(c, (rows - 1) - r), (c + 1, (rows - 1) - r),
                       (c + 1, (rows - 1) - (r + 1)),
                       (c, (rows - 1) - (r + 1))]
            points = projection.transform_path(corners, view,
                                                backend.organism)
            style = _mx_Style(fill=colour, stroke=colour, width=0.3)
            backend.draw_polyline([(p[0], p[1]) for p in points], style,
                                  closed=True, parent=parent)


def _mx_marching_squares(data, level, rows, cols):
    """Line segments where `level` crosses each grid cell. The core routine.

    Each cell has four corners; each corner is above or below the level, giving
    a 4-bit case. The level crosses the edges between an above and a below
    corner; the crossing point is found by linear interpolation along the edge.
    Connecting the crossings of a cell gives the segment(s) through it.
    """
    segments = []

    def interp(xa, ya, xb, yb, va, vb):
        # position along the edge where the value equals level
        if vb == va:
            t = 0.5
        else:
            t = (level - va) / (vb - va)
        return (xa + (xb - xa) * t, ya + (yb - ya) * t)

    for r in range(rows - 1):
        for c in range(cols - 1):
            tl = data[r][c]
            tr = data[r][c + 1]
            br = data[r + 1][c + 1]
            bl = data[r + 1][c]
            if not all(_mx_finite(v) for v in (tl, tr, br, bl)):
                continue
            # crossings on each edge, if any
            crossings = []
            # top edge (tl-tr)
            if (tl >= level) != (tr >= level):
                crossings.append(interp(c, r, c + 1, r, tl, tr))
            # right edge (tr-br)
            if (tr >= level) != (br >= level):
                crossings.append(interp(c + 1, r, c + 1, r + 1, tr, br))
            # bottom edge (br-bl)
            if (br >= level) != (bl >= level):
                crossings.append(interp(c + 1, r + 1, c, r + 1, br, bl))
            # left edge (bl-tl)
            if (bl >= level) != (tl >= level):
                crossings.append(interp(c, r + 1, c, r, bl, tl))
            # a cell crossed on exactly two edges gives one segment; four edges
            # (saddle) gives two, paired by nearest -- good enough for display
            if len(crossings) == 2:
                segments.append((crossings[0], crossings[1]))
            elif len(crossings) == 4:
                segments.append((crossings[0], crossings[1]))
                segments.append((crossings[2], crossings[3]))
    return segments


# ------------------------------------------------------------------- surface 3D

@_mx_artist
class _mx_Surface(_mx_Artist):
    """A 3D surface z = f(x, y) over a grid, as coloured quadrilaterals.

    Each grid cell becomes one quad; the quads are sorted far-to-near by their
    average depth and drawn in that order (painter's algorithm). This is why a
    single surface is correct but two surfaces that pierce each other are not:
    a quad has one depth and cannot be split at the intersection. matplotlib's
    mplot3d has exactly this limitation.
    """

    KIND = "surface"
    ZORDER = 2

    __slots__ = ("data", "cmap", "wireframe", "_zmin", "_zmax",
                 "coords_x", "coords_y", "color_by")

    def __init__(self, data, cmap="viridis", wireframe=False,
                 coords_x=None, coords_y=None, color_by=None):
        # data is the height field z[i][j]; coords_x/coords_y, if given, are the
        # explicit Cartesian x and y of each grid point (a spherical surface
        # supplies all three, so the grid is not just (col, row)). color_by, if
        # given, colours cells by a separate field (the radius/gain) rather than
        # by height.
        self.data = [list(row) for row in data]
        self.coords_x = [list(r) for r in coords_x] if coords_x else None
        self.coords_y = [list(r) for r in coords_y] if coords_y else None
        self.color_by = [list(r) for r in color_by] if color_by else None
        basis = self.color_by if self.color_by else self.data
        finite = [v for row in basis for v in row if _mx_finite(v)]
        self._zmin = min(finite) if finite else 0.0
        self._zmax = max(finite) if finite else 1.0
        if self._zmax == self._zmin:
            self._zmax = self._zmin + 1.0
        self.cmap = cmap
        self.wireframe = wireframe

    def data_bounds(self):
        if self.coords_x is not None:
            x0, y0, x1, y1 = self.xy_bounds()
            return _mx_Bounds(x0, y0, x1, y1)
        rows = len(self.data)
        cols = len(self.data[0]) if rows else 0
        return _mx_Bounds(0.0, 0.0, float(cols - 1), float(rows - 1))

    def z_bounds(self):
        # the z axis range is the height field; for a spherical surface the
        # height IS a Cartesian z already, so this bounds the vertical extent
        finite = [v for row in self.data for v in row if _mx_finite(v)]
        return (min(finite), max(finite)) if finite else (0.0, 1.0)

    def xy_bounds(self):
        """Cartesian x/y extent, for spherical surfaces whose x,y are not the
        grid indices."""
        if self.coords_x is None:
            cols = len(self.data[0]) if self.data else 0
            return (0.0, 0.0, float(cols - 1), float(len(self.data) - 1))
        xs = [v for row in self.coords_x for v in row if _mx_finite(v)]
        ys = [v for row in self.coords_y for v in row if _mx_finite(v)]
        return (min(xs), min(ys), max(xs), max(ys))

    def draw(self, backend, projection, view, parent, palette_index):
        rows = len(self.data)
        cols = len(self.data[0]) if rows else 0
        quads = []
        for r in range(rows - 1):
            for c in range(cols - 1):
                z00 = self.data[r][c]
                z10 = self.data[r][c + 1]
                z11 = self.data[r + 1][c + 1]
                z01 = self.data[r + 1][c]
                if not all(_mx_finite(v) for v in (z00, z10, z11, z01)):
                    continue
                if self.coords_x is not None:
                    corners = [
                        (self.coords_x[r][c], self.coords_y[r][c], z00),
                        (self.coords_x[r][c + 1], self.coords_y[r][c + 1], z10),
                        (self.coords_x[r + 1][c + 1],
                         self.coords_y[r + 1][c + 1], z11),
                        (self.coords_x[r + 1][c], self.coords_y[r + 1][c],
                         z01)]
                else:
                    corners = [(c, r, z00), (c + 1, r, z10),
                               (c + 1, r + 1, z11), (c, r + 1, z01)]
                projected = [projection.transform_point(pt, view)
                             for pt in corners]
                if any(p[0] is None for p in projected):
                    continue
                depth = sum(p[2] for p in projected) / 4.0
                if self.color_by is not None:
                    mean_z = (self.color_by[r][c] * 0.25
                              + self.color_by[r][c + 1] * 0.25
                              + self.color_by[r + 1][c + 1] * 0.25
                              + self.color_by[r + 1][c] * 0.25)
                else:
                    mean_z = z00 * 0.25 + z10 * 0.25 + z11 * 0.25 + z01 * 0.25
                fraction = _mx_fraction(mean_z, self._zmin, self._zmax)
                quads.append((depth, projected, fraction))
        # far to near: smaller depth (further) first
        quads.sort(key=lambda q: q[0])
        for _depth, projected, fraction in quads:
            colour = _mx_colormap_color(self.cmap, fraction)
            if self.wireframe:
                style = _mx_Style(stroke=colour, width=0.8)
            else:
                edge = (max(0, colour[0] - 30), max(0, colour[1] - 30),
                        max(0, colour[2] - 30), 255)
                style = _mx_Style(fill=colour, stroke=edge, width=0.3)
            backend.draw_polyline([(p[0], p[1]) for p in projected], style,
                                  closed=True, parent=parent)

    def legend_entry(self, palette_index):
        return None


# ------------------------------------------------------------------- scatter 3D

@_mx_artist
class _mx_Scatter3D(_mx_Artist):
    """Points in 3D, drawn back to front so nearer points overlap farther."""

    KIND = "scatter3d"
    ZORDER = 3

    __slots__ = ("xs", "ys", "zs", "color", "size", "_zmin", "_zmax")

    def __init__(self, xs, ys, zs, c=None, s=None):
        self.xs = list(xs)
        self.ys = list(ys)
        self.zs = list(zs)
        self.color = c
        self.size = s if s is not None else _MX_DEFAULT_SCATTER_S
        finite = [z for z in self.zs if _mx_finite(z)]
        self._zmin = min(finite) if finite else 0.0
        self._zmax = max(finite) if finite else 1.0

    def data_bounds(self):
        bounds = _mx_Bounds()
        for x, y in zip(self.xs, self.ys):
            bounds.include_point(x, y)
        return bounds

    def z_bounds(self):
        return (self._zmin, self._zmax)

    def draw(self, backend, projection, view, parent, palette_index):
        colour = _mx_color(self.color) if self.color is not None \
            else _mx_cycle_color(palette_index)
        points = [(projection.transform_point((x, y, z), view))
                  for x, y, z in zip(self.xs, self.ys, self.zs)]
        # near points last, so they sit on top
        points.sort(key=lambda p: p[2])
        radius = math.sqrt(self.size)
        style = _mx_Style(fill=colour)
        backend.draw_markers([(p[0], p[1]) for p in points],
                             _MX_MARKER_CIRCLE, radius, style, parent=parent)

    def legend_entry(self, palette_index):
        return None


# ------------------------------------------------------------------- bar3d

@_mx_artist
class _mx_Bar3D(_mx_Artist):
    """3D bars: boxes standing on the xy-plane, sorted far-to-near.

    Each bar is a box of six faces; every face is a quad going into the same
    painter's sort as a surface. Bars do not usually pierce each other, so the
    per-box depth sort is correct here more often than for surfaces.
    """

    KIND = "bar3d"
    ZORDER = 2

    __slots__ = ("xs", "ys", "zs", "dx", "dy", "dz", "cmap", "_zmin", "_zmax")

    def __init__(self, xs, ys, zs, dx=0.8, dy=0.8, dz=None, cmap="viridis"):
        self.xs = list(xs)
        self.ys = list(ys)
        self.zs = list(zs)          # base heights (usually 0)
        self.dx = dx
        self.dy = dy
        self.dz = list(dz) if dz is not None else [1.0] * len(self.xs)
        self.cmap = cmap
        tops = [z + h for z, h in zip(self.zs, self.dz)]
        self._zmin = min(self.zs) if self.zs else 0.0
        self._zmax = max(tops) if tops else 1.0
        if self._zmax == self._zmin:
            self._zmax = self._zmin + 1.0

    def data_bounds(self):
        bounds = _mx_Bounds()
        for x, y in zip(self.xs, self.ys):
            bounds.include_point(x, y)
            bounds.include_point(x + self.dx, y + self.dy)
        return bounds

    def z_bounds(self):
        return (self._zmin, self._zmax)

    def _box_faces(self, x, y, z, dz):
        # eight corners, then six faces as quads
        x1, y1, z1 = x + self.dx, y + self.dy, z + dz
        c = [(x, y, z), (x1, y, z), (x1, y1, z), (x, y1, z),
             (x, y, z1), (x1, y, z1), (x1, y1, z1), (x, y1, z1)]
        return [
            (c[0], c[1], c[2], c[3]),   # bottom
            (c[4], c[5], c[6], c[7]),   # top
            (c[0], c[1], c[5], c[4]),   # front
            (c[2], c[3], c[7], c[6]),   # back
            (c[1], c[2], c[6], c[5]),   # right
            (c[0], c[3], c[7], c[4]),   # left
        ]

    def draw(self, backend, projection, view, parent, palette_index):
        """Sort whole boxes far-to-near, and draw each box\'s faces in a fixed
        visibility order -- not all faces of all boxes pooled together.

        Pooling every face and sorting by centroid was the bug: a tall box\'s
        front wall could sort between a short box\'s faces, so the short box\'s
        top landed on top of the tall box\'s wall. Boxes do not intersect, so
        sorting by the box\'s own depth and drawing each box atomically (its
        hidden back and bottom first, its top and front last) gives a correct
        occlusion: a nearer box always lands entirely over a farther one.
        """
        boxes = []
        for i in range(len(self.xs)):
            top = self.zs[i] + self.dz[i]
            fraction = _mx_fraction(top, self._zmin, self._zmax)
            centre = (self.xs[i] + self.dx / 2.0,
                      self.ys[i] + self.dy / 2.0,
                      self.zs[i] + self.dz[i] / 2.0)
            box_depth = projection.transform_point(centre, view)[2]
            if not (_mx_finite(top) and _mx_finite(box_depth)):
                continue
            faces = self._box_faces(self.xs[i], self.ys[i], self.zs[i],
                                    self.dz[i])
            boxes.append((box_depth, faces, fraction))
        # farther boxes (smaller depth) first
        boxes.sort(key=lambda b: b[0])
        # within a box, order faces by their own depth so the box is internally
        # consistent (its own back before its own front); this never crosses
        # between boxes because the whole box is drawn before the next one
        for _bd, faces, fraction in boxes:
            colour = _mx_colormap_color(self.cmap, fraction)
            edge = (max(0, colour[0] - 40), max(0, colour[1] - 40),
                    max(0, colour[2] - 40), 255)
            style = _mx_Style(fill=colour, stroke=edge, width=0.5)
            ordered = []
            for face in faces:
                projected = [projection.transform_point(pt, view)
                             for pt in face]
                if any(p[0] is None for p in projected):
                    continue
                fd = sum(p[2] for p in projected) / 4.0
                ordered.append((fd, projected))
            ordered.sort(key=lambda f: f[0])
            for _fd, projected in ordered:
                backend.draw_polyline([(p[0], p[1]) for p in projected], style,
                                      closed=True, parent=parent)

    def legend_entry(self, palette_index):
        return None


# ------------------------------------------------------------------- plot3D

@_mx_artist
class _mx_Line3D(_mx_Artist):
    """A polyline through points in space -- a 3D parametric curve."""

    KIND = "line3d"
    ZORDER = 2

    __slots__ = ("xs", "ys", "zs", "color", "width", "_zmin", "_zmax")

    def __init__(self, xs, ys, zs, color=None, linewidth=None):
        self.xs = list(xs)
        self.ys = list(ys)
        self.zs = list(zs)
        self.color = color
        self.width = linewidth if linewidth is not None \
            else _MX_DEFAULT_LINEWIDTH
        finite = [z for z in self.zs if _mx_finite(z)]
        self._zmin = min(finite) if finite else 0.0
        self._zmax = max(finite) if finite else 1.0

    def data_bounds(self):
        bounds = _mx_Bounds()
        for x, y in zip(self.xs, self.ys):
            bounds.include_point(x, y)
        return bounds

    def z_bounds(self):
        return (self._zmin, self._zmax)

    def draw(self, backend, projection, view, parent, palette_index):
        colour = _mx_color(self.color) if self.color is not None \
            else _mx_cycle_color(palette_index)
        points = [projection.transform_point((x, y, z), view)
                  for x, y, z in zip(self.xs, self.ys, self.zs)]
        style = _mx_Style(stroke=colour, width=self.width, cap="round",
                          join="round")
        backend.draw_polyline([(p[0], p[1]) for p in points], style,
                              parent=parent)

    def legend_entry(self, palette_index):
        return None


# ------------------------------------------------------------------- quiver

@_mx_artist
class _mx_Quiver(_mx_Artist):
    """A field of arrows: at each point, a vector drawn as a line plus a head.

    2D by default; a vector field. Each arrow is a shaft and two short head
    strokes, placed by the projection like everything else.
    """

    KIND = "quiver"
    ZORDER = 3

    __slots__ = ("xs", "ys", "us", "vs", "color", "scale")

    def __init__(self, xs, ys, us, vs, color=None, scale=1.0):
        self.xs = list(xs)
        self.ys = list(ys)
        self.us = list(us)
        self.vs = list(vs)
        self.color = color
        self.scale = scale

    def data_bounds(self):
        bounds = _mx_Bounds()
        for x, y, u, v in zip(self.xs, self.ys, self.us, self.vs):
            bounds.include_point(x, y)
            bounds.include_point(x + u * self.scale, y + v * self.scale)
        return bounds

    def draw(self, backend, projection, view, parent, palette_index):
        colour = _mx_color(self.color) if self.color is not None \
            else _mx_cycle_color(palette_index)
        style = _mx_Style(stroke=colour, width=1.2, cap="round", join="round")
        for x, y, u, v in zip(self.xs, self.ys, self.us, self.vs):
            ex = x + u * self.scale
            ey = y + v * self.scale
            tail = projection.transform_point((x, y), view)
            tip = projection.transform_point((ex, ey), view)
            if tail[0] is None or tip[0] is None:
                continue
            backend.draw_polyline([(tail[0], tail[1]), (tip[0], tip[1])],
                                  style, parent=parent)
            # arrowhead: two short strokes back from the tip in screen space
            dx = tip[0] - tail[0]
            dy = tip[1] - tail[1]
            length = math.hypot(dx, dy) or 1.0
            ux, uy = dx / length, dy / length
            head = min(8.0, length * 0.3)
            for angle in (2.6, -2.6):
                hx = tip[0] + head * (ux * math.cos(angle)
                                      - uy * math.sin(angle))
                hy = tip[1] + head * (ux * math.sin(angle)
                                      + uy * math.cos(angle))
                backend.draw_polyline([(tip[0], tip[1]), (hx, hy)], style,
                                      parent=parent)

    def legend_entry(self, palette_index):
        return None


# ------------------------------------------------------------------- axline

@_mx_artist
class _mx_AxLine(_mx_Artist):
    """A horizontal or vertical reference line across the whole axes.

    axhline/axvline: a line at a constant y or x spanning the data. Common for
    marking a threshold, a mean, a zero. Drawn from the current data limits, so
    it always reaches edge to edge.
    """

    KIND = "axline"
    ZORDER = 1

    __slots__ = ("value", "vertical", "color", "width", "dash")

    def __init__(self, value, vertical=False, color=None, linewidth=None,
                 linestyle="-"):
        self.value = value
        self.vertical = vertical
        self.label = None
        self.color = color
        self.width = linewidth if linewidth is not None else 1.0
        self.linestyle = linestyle
        self.dash = _MX_DASHES.get(linestyle, None)

    def data_bounds(self):
        bounds = _mx_Bounds()
        if self.vertical:
            bounds.include_x(self.value)
        else:
            bounds.include_y(self.value)
        return bounds

    def draw(self, backend, projection, view, parent, palette_index):
        colour = _mx_paint(self.color or "black", None, self.alpha)
        style = _mx_Style(stroke=colour, width=self.width, dash=self.dash)
        lo_x, lo_y, hi_x, hi_y = view.limits
        if self.vertical:
            ends = [(self.value, lo_y), (self.value, hi_y)]
        else:
            ends = [(lo_x, self.value), (hi_x, self.value)]
        points = projection.transform_path(ends, view, backend.organism)
        backend.draw_polyline([(p[0], p[1]) for p in points], style,
                              parent=parent)

    def legend_entry(self, palette_index):
        if self.label is not None:
            return _mx_LegendEntry(self.label, "line", _mx_Style(
                stroke=_mx_paint(self.color or "black", None, self.alpha), width=self.width, dash=self.dash))


# ------------------------------------------------------------------- stackplot

@_mx_artist
class _mx_Stack(_mx_Artist):
    """Stacked filled areas: each series sits on the sum of the ones below.

    stackplot -- a part-to-whole over x. Areas accumulate, so the top edge is
    the total. Drawn back (bottom) to front (top) so each band covers the one
    beneath at its own baseline.
    """

    KIND = "stack"
    ZORDER = 1

    __slots__ = ("xs", "series", "colors", "labels")

    def __init__(self, xs, series, colors=None, labels=None):
        self.xs = list(xs)
        self.series = [list(s) for s in series]
        self.parts = [_mx_Part() for _ in series]
        self.colors = colors
        self.labels = labels

    def data_bounds(self):
        bounds = _mx_Bounds()
        totals = [0.0] * len(self.xs)
        for s in self.series:
            for i, v in enumerate(s):
                totals[i] += v
        for x, t in zip(self.xs, totals):
            bounds.include_point(x, 0.0)
            bounds.include_point(x, t)
        return bounds

    def sticky_edges(self):
        return (("y", 0.0),)

    def draw(self, backend, projection, view, parent, palette_index):
        baseline = [0.0] * len(self.xs)
        for index, s in enumerate(self.series):
            top = [b + v for b, v in zip(baseline, s)]
            part = self.parts[index]
            if not part.visible:
                baseline = top
                continue
            style = _mx_Style(fill=part.paint(_mx_paint(self.colors, index, self.alpha, index)))
            ring = (list(zip(self.xs, top))
                    + list(zip(reversed(self.xs), reversed(baseline))))
            points = projection.transform_path(ring, view, backend.organism)
            backend.draw_polyline([(p[0], p[1]) for p in points], style,
                                  closed=True, parent=parent)
            baseline = top

    def legend_entry(self, palette_index):
        if self.labels:
            return _mx_LegendEntry(self.labels[0], "patch",
                                   _mx_Style(fill=_mx_cycle_color(0)))
        return None


# ------------------------------------------------------------------- boxplot

@_mx_artist
class _mx_BoxPlot(_mx_Artist):
    """Box-and-whisker: quartiles as a box, whiskers to 1.5*IQR, outliers dots.

    The statistical summary of a distribution matplotlib draws with boxplot.
    Computes its own quartiles from each group; no data reduction asked of the
    caller.
    """

    KIND = "boxplot"
    ZORDER = 2

    __slots__ = ("groups", "positions", "color")

    def __init__(self, groups, positions=None, color=None):
        self.groups = [sorted(v for v in g if _mx_finite(v)) for g in groups]
        self.positions = positions if positions is not None \
            else list(range(1, len(self.groups) + 1))
        self.color = color

    def _quartiles(self, values):
        if not values:
            return (0.0, 0.0, 0.0, 0.0, 0.0)
        q1 = _mx_percentile(values, 0.25)
        med = _mx_percentile(values, 0.5)
        q3 = _mx_percentile(values, 0.75)
        iqr = q3 - q1
        lo = min(v for v in values if v >= q1 - 1.5 * iqr)
        hi = max(v for v in values if v <= q3 + 1.5 * iqr)
        return (lo, q1, med, q3, hi)

    def prepare(self):
        parts = {k: [] for k in ("boxes", "medians", "caps", "whiskers", "fliers", "means")}
        def line(key, xs, ys):
            item = _mx_Line2D(xs, ys, color=self.color, linewidth=1.2)
            parts[key].append(item)
            return item
        w = 0.3
        for pos, group in zip(self.positions, self.groups):
            lo,q1,med,q3,hi = self._quartiles(group)
            line("boxes", [pos-w,pos+w,pos+w,pos-w,pos-w], [q1,q1,q3,q3,q1])
            line("medians", [pos-w,pos+w], [med,med])
            for start,end in ((q1,lo),(q3,hi)):
                line("whiskers", [pos,pos], [start,end])
                line("caps", [pos-w/2,pos+w/2], [end,end])
            outliers = [v for v in group if v<lo or v>hi]
            flier = line("fliers", [pos]*len(outliers), outliers)
            flier.marker, flier.width = "o", 0
        self.components = parts

    def data_bounds(self):
        bounds = _mx_Bounds()
        for pos, group in zip(self.positions, self.groups):
            for v in group:
                bounds.include_point(pos, v)
        return bounds

    def draw(self, backend, projection, view, parent, palette_index):
        for lines in self.components.values():
            for line in lines:
                if line.visible:
                    line.draw(backend, projection, view, parent, palette_index)

    def legend_entry(self, palette_index):
        return None


# ------------------------------------------------------------------- violin

@_mx_artist
class _mx_Violin(_mx_Artist):
    """Violin plot: a KDE of each group mirrored into a symmetric shape.

    Shows the full distribution where a boxplot shows only summary stats: the
    width at each height is the estimated density there. Computes its own KDE,
    so the caller passes raw values.
    """

    KIND = "violin"
    ZORDER = 2

    __slots__ = ("groups", "positions", "color", "width")

    def __init__(self, groups, positions=None, color=None, width=0.7):
        self.groups = [list(g) for g in groups]
        self.positions = positions if positions is not None \
            else list(range(1, len(self.groups) + 1))
        self.color = color
        self.width = width

    def prepare(self):
        self.parts = [_mx_Part() for _ in self.groups]
        self.extrema = {name: _mx_Part() for name in ("cmins","cmaxes","cbars")}

    def data_bounds(self):
        bounds = _mx_Bounds()
        for pos, group in zip(self.positions, self.groups):
            finite = [v for v in group if _mx_finite(v)]
            for v in (min(finite), max(finite)) if finite else ():
                bounds.include_point(pos, v)
            bounds.include_point(pos - self.width / 2.0, 0.0)
            bounds.include_point(pos + self.width / 2.0, 0.0)
        return bounds

    def draw(self, backend, projection, view, parent, palette_index):
        colour = _mx_paint(self.color, palette_index)
        for part, pos, group in zip(self.parts, self.positions, self.groups):
            if not group:
                continue
            low, high = min(group), max(group)
            for name, ext in self.extrema.items():
                if ext.visible:
                    a, b = (low, high) if name=="cbars" else ((low,low) if name=="cmins" else (high,high))
                    dx = 0 if name=="cbars" else self.width/8
                    ends = projection.transform_path([(pos-dx,a),(pos+dx,b)], view, backend.organism)
                    backend.draw_polyline([(x,y) for x,y,_ in ends],
                                          _mx_Style(stroke=ext.paint(colour),width=1),parent=parent)
            if not part.visible:
                continue
            style = _mx_Style(fill=part.paint(colour,0.35), stroke=part.paint(colour), width=1.0)
            xs, dens = _mx_kde(group, gridsize=40,
                               organism=backend.organism)
            if not xs:
                continue
            peak = max(dens) or 1.0
            half = self.width / 2.0
            # right side going up, left side coming down: a closed violin
            right = [(pos + d / peak * half, x) for x, d in zip(xs, dens)]
            left = [(pos - d / peak * half, x)
                    for x, d in zip(reversed(xs), reversed(dens))]
            ring = right + left
            points = projection.transform_path(ring, view, backend.organism)
            backend.draw_polyline([(p[0], p[1]) for p in points], style,
                                  closed=True, parent=parent)

    def legend_entry(self, palette_index):
        return None


# ------------------------------------------------------------------- hexbin

@_mx_artist
class _mx_Hexbin(_mx_Artist):
    """Hexagonal binning: a density heatmap of scattered points in hex cells.

    For many points a scatter turns to mush; hexbin counts points per hexagon
    and colours by count. The hexagon tiling avoids the visual bias of square
    bins.
    """

    KIND = "hexbin"
    ZORDER = 1

    __slots__ = ("xs", "ys", "gridsize", "cmap")

    def __init__(self, xs, ys, gridsize=20, cmap="viridis"):
        self.xs = list(xs)
        self.ys = list(ys)
        self.gridsize = gridsize
        self.cmap = cmap

        self.binned = self._bin()

    def data_bounds(self):
        bounds = _mx_Bounds()
        for x, y in zip(self.xs, self.ys):
            bounds.include_point(x, y)
        return bounds

    def _bin(self):
        if not self.xs:
            return {}, 0.0, 0.0, 1.0
        x0, x1 = min(self.xs), max(self.xs)
        y0, y1 = min(self.ys), max(self.ys)
        half = max(x1 * 0.5 - x0 * 0.5, y1 * 0.5 - y0 * 0.5)
        w = half * 2.0 / self.gridsize if half > 0.0 else 1.0
        if not _mx_finite(w):
            w = half / self.gridsize * 2.0
        counts = {}
        for x, y in zip(self.xs, self.ys):
            col = int(_mx_fraction(x, x0, x0 + w * self.gridsize)
                      * self.gridsize)
            row = int(_mx_fraction(y, y0, y0 + w * self.gridsize)
                      * self.gridsize)
            # offset every other row half a cell -- the hex stagger
            key = (col, row)
            counts[key] = counts.get(key, 0) + 1
        return counts, x0, y0, w

    def draw(self, backend, projection, view, parent, palette_index):
        counts, x0, y0, w = self.binned
        if not counts:
            return
        cmax = max(counts.values())
        for (col, row), n in counts.items():
            cx = x0 + (col + (0.5 if row % 2 else 0.0)) * w
            cy = y0 + row * w * 0.87
            fraction = n / cmax
            colour = _mx_colormap_color(self.cmap, fraction)
            style = _mx_Style(fill=colour, stroke=colour, width=0.3)
            hexagon = [(cx + w * 0.5 * math.cos(math.pi / 3 * k + math.pi / 6),
                        cy + w * 0.5 * math.sin(math.pi / 3 * k + math.pi / 6))
                       for k in range(6)]
            points = projection.transform_path(hexagon, view,
                                                backend.organism)
            backend.draw_polyline([(p[0], p[1]) for p in points], style,
                                  closed=True, parent=parent,
                                  title="count: %d" % n)

    def legend_entry(self, palette_index):
        return None
