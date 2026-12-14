# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""A seaborn-shaped layer over the plotter.

seaborn is mostly convenience over matplotlib: it aggregates tidy data, draws a
confidence interval, ships nicer palettes and cleaner themes. This offers the
axes-level functions people reach for -- lineplot, scatterplot, barplot,
histplot, kdeplot, plus heatmap, boxplot and violinplot -- each built from the
existing artists plus the statistics module, and each taking data as a dict of
lists (the DataFrame stand-in) or as plain sequences.

Nothing here is a new plot type: a barplot is bars plus an error whisker, a
lineplot with repeats is a line through the group means with a shaded band. The
value seaborn adds is the aggregation and the defaults, and that is what is
reproduced.

The theme (palette, grid) belongs to the session; nothing here is global. The
functions receive the axes to draw on and the session's theme.
"""

from ._errors import InputError
from ._organism import _mx_public
from ._stats import (_mx_aggregate, _mx_bootstrap_ci, _mx_mean, _mx_kde,
                     _mx_bins_auto)
from ._validate import (_mx_numbers, _mx_labels, _mx_text, _mx_count,
                        _mx_real, _mx_flag, _mx_choice, _mx_length,
                        _mx_items)
from ._transforms import _mx_finite

# seaborn's 'deep' and 'colorblind' palettes, as published in its colour
# palette documentation.
_MX_DEEP = ("#4C72B0", "#DD8452", "#55A868", "#C44E52", "#8172B3",
            "#937860", "#DA8BC3", "#8C8C8C", "#CCB974", "#64B5CD")
_MX_COLORBLIND = ("#0173B2", "#DE8F05", "#029E73", "#D55E00", "#CC78BC",
                  "#CA9161", "#FBAFE4", "#949494", "#ECE133", "#56B4E9")


class _mx_SeabornTheme:
    """The session's seaborn look: a palette and whether to draw a grid."""

    __slots__ = ("palette", "grid")

    def __init__(self):
        self.palette = _MX_DEEP
        self.grid = True

    def colour(self, index):
        return self.palette[index % len(self.palette)]


class _mx_Seaborn:
    """`session.sns`: seaborn-style functions drawing into the session."""

    __slots__ = ("session", "theme")

    def __init__(self, session):
        self.session = session
        self.theme = _mx_SeabornTheme()

    def _mx_live_organism(self):
        return self.session._mx_live_organism()

    @property
    def _org(self):
        return self.session.organism

    def _axes(self, ax):
        if ax is None:
            return self.session.gca()
        if not hasattr(ax, "_mx_live_organism") or not hasattr(ax, "plot"):
            raise InputError("ax must be an Axes of this library")
        if ax.figure.session is not self.session:
            raise InputError("ax belongs to another session")
        return ax

    def _column(self, data, key, name):
        if data is None:
            return key
        if not hasattr(data, "get") or not hasattr(data, "keys"):
            raise InputError("data must be a dict of columns")
        if not isinstance(key, str):
            return key
        if key not in data:
            raise InputError("data has no column %r" % (key[:40],))
        return data[key]

    def _values(self, data, key, name, axes):
        column = self._column(data, key, name)
        if column is None:
            return None
        return _mx_numbers(column, name, self._org, axes.figure)

    def _xy(self, data, x, y, axes, categorical_x=False):
        xs_raw = self._column(data, x, "x")
        ys = self._values(data, y, "y", axes)
        if xs_raw is None or ys is None:
            raise InputError("x and y are both needed")
        items = _mx_items(xs_raw, "x", self._org, axes.figure)
        if categorical_x and items and all(isinstance(v, str) for v in items):
            xs = _mx_labels(items, "x", self._org, axes.figure)
        else:
            xs = _mx_numbers(items, "x", self._org, axes.figure)
        if len(xs) != len(ys):
            raise InputError("x and y must have the same length")
        return xs, ys

    def _hue(self, data, hue, count, axes):
        if hue is None:
            return None
        column = self._column(data, hue, "hue")
        if isinstance(column, (str, bytes)):
            raise InputError("hue must name a column or be a sequence")
        if _mx_length(column, self._org) is None:
            raise InputError("hue must have one value per observation")
        values = _mx_items(column, "hue", self._org, axes.figure)
        if len(values) != count:
            raise InputError("hue must have one value per observation")
        for value in values:
            if value is not None and not isinstance(value, (str, int, float, bool)):
                raise InputError("hue values must be text or numbers")
        return values

    def _accept(self, method, axes, kwargs, names):
        for key in kwargs:
            if key not in names:
                axes.figure._mx_ignored("sns." + method, key)

    def _grid(self, axes):
        if self.theme.grid:
            axes.grid(True)

    def _ci(self, errorbar):
        if errorbar is None:
            return None
        level = 95.0
        if isinstance(errorbar, (tuple, list)):
            if len(errorbar) != 2:
                raise InputError("errorbar must be ('ci', level) or None")
            kind, level = errorbar
            _mx_choice(kind, "errorbar", ("ci",))
        elif errorbar != "ci":
            raise InputError("errorbar must be ('ci', level), 'ci' or None")
        level = _mx_real(level, "errorbar level", self._org)
        if not 0.0 < level < 100.0:
            raise InputError("the confidence level must be between 0 and 100")
        return level

    @_mx_public
    def set_theme(self, style="darkgrid", palette=None, **kwargs):
        """Set the palette and the grid for later seaborn calls."""
        _mx_choice(style, "style", ("darkgrid", "whitegrid", "dark", "white",
                                    "ticks"))
        if palette is None or palette == "deep":
            chosen = _MX_DEEP
        elif palette == "colorblind":
            chosen = _MX_COLORBLIND
        elif isinstance(palette, (list, tuple)) and palette:
            size = _mx_length(palette, self._org)
            self._org.stress(size)
            from_axes = [self.session._mx_colour(c, "palette") for c in palette]
            chosen = tuple(from_axes)
        else:
            raise InputError("palette must be 'deep', 'colorblind' or a list "
                             "of colours")
        self.theme.palette = chosen
        self.theme.grid = style in ("darkgrid", "whitegrid")
        for key in kwargs:
            self.session.gcf()._mx_ignored("set_theme", key)

    @_mx_public
    def scatterplot(self, x=None, y=None, data=None, hue=None, ax=None,
                    **kwargs):
        axes = self._axes(ax)
        with axes._series_change():
            self._accept("scatterplot", axes, kwargs, ("label",))
            xs, ys = self._xy(data, x, y, axes)
            hues = self._hue(data, hue, len(xs), axes)
            if hues is not None:
                return self._hued(axes, xs, ys, hues, "scatter")
            axes.scatter(xs, ys, c=self.theme.colour(0), label=kwargs.get("label"))
            self._grid(axes)
            return axes

    @_mx_public
    def lineplot(self, x=None, y=None, data=None, hue=None, estimator="mean",
                 errorbar=("ci", 95), n_boot=1000, ax=None, **kwargs):
        """A line through the mean of repeated observations, with a band.

        When x has repeats, the y values are grouped, the mean plotted, and a
        bootstrap confidence band drawn around it -- seaborn's signature
        behaviour. With no repeats it is a plain line.
        """
        axes = self._axes(ax)
        with axes._series_change():
            self._accept("lineplot", axes, kwargs, ("label",))
            xs, ys = self._xy(data, x, y, axes)
            level = self._ci(errorbar)
            boots = _mx_count(n_boot, "n_boot", self._org, minimum=1)
            hues = self._hue(data, hue, len(xs), axes)
            if hues is not None:
                return self._hued(axes, xs, ys, hues, "line")
            unique, means, lists = _mx_aggregate(xs, ys, self._org)
            colour = self.theme.colour(0)
            if level is not None and any(len(group) > 1 for group in lists):
                los = []
                his = []
                for group in lists:
                    lo, hi = _mx_bootstrap_ci(group, boots, level, self._org)
                    los.append(lo)
                    his.append(hi)
                axes.fill_between(unique, his, los, color=colour, alpha=0.2)
            axes.plot(unique, means, color=colour, label=kwargs.get("label"))
            self._grid(axes)
            return axes

    @_mx_public
    def barplot(self, x=None, y=None, data=None, hue=None, estimator="mean",
                errorbar=("ci", 95), n_boot=1000, ax=None, **kwargs):
        """Bars of the group mean with a bootstrap error whisker on each."""
        axes = self._axes(ax)
        with axes._series_change():
            self._accept("barplot", axes, kwargs, ("label",))
            xs, ys = self._xy(data, x, y, axes, categorical_x=True)
            level = self._ci(errorbar)
            boots = _mx_count(n_boot, "n_boot", self._org, minimum=1)
            unique, means, lists = _mx_aggregate(xs, ys, self._org)
            axes.bar(unique, means, color=self.theme.colour(0),
                     label=kwargs.get("label"))
            if level is not None:
                positions = [float(i) for i in range(len(unique))] \
                    if unique and isinstance(unique[0], str) else unique
                for pos, group in zip(positions, lists):
                    if len(group) > 1:
                        lo, hi = _mx_bootstrap_ci(group, boots, level, self._org)
                        axes.errorbar([pos], [_mx_mean(group)],
                                      yerr=[(hi - lo) / 2.0], color="#333333",
                                      capsize=4)
            self._grid(axes)
            return axes

    @_mx_public
    def histplot(self, x=None, data=None, bins="auto", kde=False, ax=None,
                 **kwargs):
        """A histogram whose default bin rule is seaborn's 'auto', not ten.

        The difference from plt.hist is deliberate and must not be reconciled:
        each API keeps the default its own users expect.
        """
        axes = self._axes(ax)
        with axes._series_change():
            self._accept("histplot", axes, kwargs, ("label",))
            values = self._values(data, x, "x", axes)
            if values is None:
                raise InputError("histplot needs x")
            finite = [v for v in values if _mx_finite(v)]
            if bins == "auto":
                count = _mx_bins_auto(finite, self._org)
            else:
                count = _mx_count(bins, "bins", self._org, minimum=1)
            axes.hist(finite, bins=count, color=self.theme.colour(0),
                      label=kwargs.get("label"))
            if _mx_flag(kde, "kde") and finite:
                xs, dens = _mx_kde(finite, organism=self._org)
                if xs:
                    width = (max(finite) - min(finite)) / count
                    scaled = [d * len(finite) * width for d in dens]
                    axes.plot(xs, scaled, color="#333333")
            self._grid(axes)
            return axes

    @_mx_public
    def kdeplot(self, x=None, data=None, fill=False, bw_adjust=1.0, ax=None,
                **kwargs):
        """A smooth density curve by Gaussian KDE, Scott's bandwidth."""
        axes = self._axes(ax)
        with axes._series_change():
            self._accept("kdeplot", axes, kwargs, ("label",))
            values = self._values(data, x, "x", axes)
            if values is None:
                raise InputError("kdeplot needs x")
            finite = [v for v in values if _mx_finite(v)]
            adjust = _mx_real(bw_adjust, "bw_adjust", self._org)
            if adjust <= 0:
                raise InputError("bw_adjust must be positive")
            xs, dens = _mx_kde(finite, bw_adjust=adjust, organism=self._org)
            colour = self.theme.colour(0)
            if xs:
                if _mx_flag(fill, "fill"):
                    axes.fill_between(xs, dens, 0.0, color=colour, alpha=0.3)
                axes.plot(xs, dens, color=colour, label=kwargs.get("label"))
            self._grid(axes)
            return axes

    @_mx_public
    def heatmap(self, data, annot=False, cmap="viridis", ax=None, **kwargs):
        axes = self._axes(ax)
        with axes._series_change():
            self._accept("heatmap", axes, kwargs, ())
            axes.heatmap(data, annot=annot, cmap=cmap)
            return axes

    @_mx_public
    def boxplot(self, data=None, ax=None, **kwargs):
        axes = self._axes(ax)
        with axes._series_change():
            self._accept("boxplot", axes, kwargs, ())
            axes.boxplot(data, color=self.theme.colour(0))
            self._grid(axes)
            return axes

    @_mx_public
    def violinplot(self, data=None, ax=None, **kwargs):
        axes = self._axes(ax)
        with axes._series_change():
            self._accept("violinplot", axes, kwargs, ())
            axes.violinplot(data, color=self.theme.colour(0))
            self._grid(axes)
            return axes

    def _hued(self, axes, xs, ys, hues, kind):
        """One series per hue level, each its own colour, with a legend.

        seaborn's hue: a categorical column becomes several coloured series.
        Each level goes through the same artist as the unhued call, so hue is
        a grouping on top, not a new drawing path.
        """
        groups = {}
        order = []
        for x, y, level in zip(xs, ys, hues):
            key = (type(level).__name__, level)
            if key not in groups:
                groups[key] = ([], [])
                order.append(key)
            groups[key][0].append(x)
            groups[key][1].append(y)
        self._org.stress(len(order) * 16)
        for index, key in enumerate(order):
            lx, ly = groups[key]
            colour = self.theme.colour(index)
            label = _mx_text(key[1], "hue", self._org, axes.figure,
                             allow_none=True) or "None"
            if kind == "scatter":
                axes.scatter(lx, ly, c=colour, label=label)
            else:
                unique, means, _lists = _mx_aggregate(lx, ly, self._org)
                axes.plot(unique, means, color=colour, label=label)
        self._grid(axes)
        axes.legend()
        return axes
