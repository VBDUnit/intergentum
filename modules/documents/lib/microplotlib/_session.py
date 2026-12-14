# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Session: the pyplot-style entry point, with its state kept in an object.

matplotlib's pyplot keeps a current figure and current axes in the module, so
`plt.plot()` knows where to draw. Module state is shared by every caller in the
process, which is wrong when many tasks run at once. Here that state lives in a
Session: each task makes its own, and its methods carry the familiar names --
figure, subplots, plot, bar, savefig and the rest -- so code written for pyplot
runs against a session unchanged:

    with Session() as plt:
        plt.plot([1, 2, 3], [4, 1, 9])
        svg = plt.savefig("chart.svg")

A session is also one task for the safety system: it owns one organism, and
every figure, call and render inside it is charged to that organism. Heavy but
honest work raises `multiplier`; a host with its own organism passes it.

`savefig` and `show` return the SVG text. The library writes no files and
opens no windows.
"""

from ._errors import InputError, StateError, ColorError
from ._organism import _mx_public, _mx_organism, _mx_task
from ._figure import _mx_Figure
from ._color import _mx_color
from ._themes import _mx_theme_names
from ._seaborn import _mx_Seaborn
from ._validate import _mx_count, _mx_real, _mx_flag, _mx_choice


class Session:
    """A pyplot-style drawing session: current figure, current axes, theme."""

    __slots__ = ("organism", "_figures", "_figure", "_axes", "_theme",
                 "_closed", "sns")

    def __init__(self, multiplier=1.0, organism=None, theme="clean"):
        self.organism = _mx_organism(organism, multiplier)
        self.organism.stress(1)
        self._theme = _mx_choice(theme, "theme", _mx_theme_names())
        self._figures = []
        self._figure = None
        self._axes = None
        self._closed = False
        self.sns = _mx_Seaborn(self)

    # ------------------------------------------------------------- lifetime

    def _mx_live_organism(self):
        if self._closed:
            raise StateError("this session is closed")
        return self.organism

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._finish()
        return False

    def end(self):
        """Close every figure and end the session. Ending twice is harmless.

        Memory is given back first and the call paid for afterwards, so a
        session that has burned out can still be ended cleanly.
        """
        self._finish()
        self.organism.stress(1)

    def _finish(self):
        for figure in self._figures:
            figure._release()
        self._figures = []
        self._figure = None
        self._axes = None
        self._closed = True

    def _mx_colour(self, value, name):
        try:
            return _mx_color(value, self.organism)
        except ColorError as exc:
            raise ColorError("%s: %s" % (name, exc))

    # --------------------------------------------------------------- figures

    def _make_figure(self, figsize, dpi, facecolor, num=None, *, grid=None, ignored=()):
        """Only publish a new figure after its initial grid and options succeeded."""
        if num is not None:
            current = self.find_figure(num)
            if current is not None:
                # Activation reorders the session. Pay before touching the figure.
                self.organism.stress(1 + len(self._figures))
                if grid is not None:
                    rows = current.add_grid(*grid)
                self._activate(current, prepaid=True)
                return current if grid is None else (current, rows)
        self.organism.stress(1 + len(self._figures))
        figure = _mx_Figure(self, self.organism,
                            figsize=(6.4, 4.8) if figsize is None else figsize,
                            dpi=dpi, facecolor=facecolor, theme=self._theme)
        try:
            for key in ignored:
                figure._mx_ignored("figure" if grid is None else "subplots", key)
            if grid is not None:
                rows = figure.add_grid(*grid)
        except BaseException:
            figure._release()
            raise
        figure.number = num if type(num) is int else max((f.number for f in self._figures), default=0) + 1
        figure.label = num if isinstance(num, str) else ""
        self._figures.append(figure)
        self._figure = figure
        self._axes = figure.current_axes
        return figure if grid is None else (figure, rows)

    @_mx_public
    def figure(self, figsize=None, dpi=100, facecolor=None, num=None, **kwargs):
        """A new figure, which becomes the current one."""
        return self._make_figure(figsize, dpi, facecolor, num, ignored=kwargs)

    def find_figure(self, key):
        self.organism.stress(1 + len(self._figures))
        if key is None:
            return self._figure
        if type(key) not in (int, str):
            raise InputError("figure identifier must be an integer or a label")
        return next((f for f in self._figures if
                     (f.number if type(key) is int else f.label) == key), None)

    def _activate(self, figure, *, prepaid=False):
        if not prepaid:
            self.organism.stress(1 + len(self._figures))
        self._figures.remove(figure)
        self._figures.append(figure)
        self._figure = figure
        self._axes = figure.current_axes

    @_mx_public
    def subplots(self, nrows=1, ncols=1, figsize=None, dpi=100, sharex=False,
                 sharey=False, squeeze=True, projection="rectilinear",
                 **kwargs):
        """A figure and a grid of axes, returned the way matplotlib does.

        One axes when 1x1 and squeeze is on; a row or column as a list when
        one dimension is 1; otherwise a grid indexed a[i][j] or a[i, j].
        """
        squeeze = _mx_flag(squeeze, "squeeze")
        figure, rows = self._make_figure(figsize, dpi, None, kwargs.pop("num", None),
                                         grid=(nrows, ncols, projection), ignored=kwargs)
        self._axes = figure.current_axes = rows[0][0]
        if squeeze:
            if len(rows) == 1 and len(rows[0]) == 1:
                return figure, rows[0][0]
            if len(rows) == 1:
                return figure, _mx_AxesRow(rows[0], self.organism)
            if len(rows[0]) == 1:
                return figure, _mx_AxesRow([row[0] for row in rows],
                                           self.organism)
        return figure, _mx_AxesArray(rows, self.organism)

    @_mx_public
    def subplot(self, nrows=1, ncols=1, index=1, projection="rectilinear"):
        """One cell of a grid on the current figure, made current."""
        axes = self.gcf().add_subplot(nrows, ncols, index, projection)
        self._axes = axes
        return axes

    @_mx_public
    def gcf(self):
        if self._figure is None:
            self._make_figure(None, 100, None)
        return self._figure

    @_mx_public
    def gca(self, projection=None):
        if self._axes is None:
            figure = self.gcf()
            self._axes = figure.add_axes(
                (0.125, 0.11, 0.775, 0.79),
                "rectilinear" if projection is None else projection)
        return self._axes

    @_mx_public
    def sca(self, ax):
        if not hasattr(ax, "figure") or ax.figure.session is not self:
            raise InputError("sca expects an Axes of this session")
        self._activate(ax.figure)
        self._axes = ax.figure.current_axes = ax
        return ax

    @_mx_public
    def close(self, fig=None):
        """Close the current figure, a given one, or 'all'."""
        if isinstance(fig, str):
            _mx_choice(fig, "fig", ("all",))
            targets = list(self._figures)
        elif fig is None:
            targets = [self._figure] if self._figure is not None else []
        else:
            if fig not in self._figures:
                raise InputError("close expects a figure of this session")
            targets = [fig]
        for target in targets:
            target._release()
            self._mx_forget(target)

    def _mx_forget(self, figure):
        """A figure closed: drop it, and if it was current, the most recent
        figure still open becomes current, as in matplotlib."""
        # Figure.close() has already released the data. A failed charge must
        # never leave this session pointing to a released figure.
        cost = len(self._figures) + 1
        if figure in self._figures:
            self._figures.remove(figure)
        if figure is self._figure:
            self._figure = self._figures[-1] if self._figures else None
            self._axes = self._figure.current_axes if self._figure else None
        self.organism.stress(cost)

    @_mx_public
    def savefig(self, fname=None, **kwargs):
        """The current figure as SVG text; nothing is written to disk."""
        return self.gcf().savefig(fname, **kwargs)

    @_mx_public
    def show(self):
        """The current figure as SVG text."""
        return self.gcf().to_svg()

    @_mx_public
    def tight_layout(self, pad=1.08):
        return self.gcf().tight_layout(pad=pad)

    @_mx_public
    def set_style_profile(self, name):
        """The look for figures created from now on: 'clean' (default),
        'default' (matplotlib's), 'ggplot', 'fivethirtyeight'."""
        self._mx_apply_profile(name)

    def _mx_apply_profile(self, name):
        # Shared by the paid setter and by cleanup of a scoped style. Cleanup
        # must restore the previous profile before the host can interrupt it.
        self._theme = _mx_choice(name, "name", _mx_theme_names())

    @_mx_public
    def linspace(self, start, stop, num=50, endpoint=True):
        with self.organism.scope():
            return _mx_linspace(start, stop, num, endpoint, self.organism)

    @_mx_public
    def arange(self, start, stop=None, step=1):
        with self.organism.scope():
            return _mx_arange(start, stop, step, self.organism)

    # --------------------------------------------- the current axes, pyplot

    @_mx_public
    def plot(self, *args, **kwargs):
        return self.gca().plot(*args, **kwargs)

    @_mx_public
    def scatter(self, x, y, s=None, c=None, **kwargs):
        return self.gca().scatter(x, y, s, c, **kwargs)

    @_mx_public
    def bar(self, x, height, width=0.8, bottom=None, **kwargs):
        return self.gca().bar(x, height, width, bottom, **kwargs)

    @_mx_public
    def barh(self, y, width, height=0.8, left=None, **kwargs):
        return self.gca().barh(y, width, height, left, **kwargs)

    @_mx_public
    def fill_between(self, x, y1, y2=0.0, **kwargs):
        return self.gca().fill_between(x, y1, y2, **kwargs)

    @_mx_public
    def step(self, x, y, where="pre", **kwargs):
        return self.gca().step(x, y, where, **kwargs)

    @_mx_public
    def errorbar(self, x, y, yerr=None, xerr=None, **kwargs):
        return self.gca().errorbar(x, y, yerr, xerr, **kwargs)

    @_mx_public
    def hist(self, x, bins=10, **kwargs):
        return self.gca().hist(x, bins, **kwargs)

    @_mx_public
    def pie(self, x, labels=None, colors=None, **kwargs):
        return self.gca().pie(x, labels, colors, **kwargs)

    @_mx_public
    def imshow(self, X, **kwargs):
        return self.gca().imshow(X, **kwargs)

    @_mx_public
    def contour(self, Z, levels=8, **kwargs):
        return self.gca().contour(Z, levels, **kwargs)

    @_mx_public
    def contourf(self, Z, levels=8, **kwargs):
        return self.gca().contourf(Z, levels, **kwargs)

    @_mx_public
    def axhline(self, y=0, **kwargs):
        return self.gca().axhline(y, **kwargs)

    @_mx_public
    def axvline(self, x=0, **kwargs):
        return self.gca().axvline(x, **kwargs)

    @_mx_public
    def stackplot(self, x, *ys, **kwargs):
        return self.gca().stackplot(x, *ys, **kwargs)

    @_mx_public
    def boxplot(self, x, positions=None, **kwargs):
        return self.gca().boxplot(x, positions, **kwargs)

    @_mx_public
    def violinplot(self, dataset, positions=None, **kwargs):
        return self.gca().violinplot(dataset, positions, **kwargs)

    @_mx_public
    def quiver(self, xs, ys, us, vs, **kwargs):
        return self.gca().quiver(xs, ys, us, vs, **kwargs)

    @_mx_public
    def hexbin(self, x, y, gridsize=20, **kwargs):
        return self.gca().hexbin(x, y, gridsize, **kwargs)

    @_mx_public
    def text(self, x, y, s, **kwargs):
        return self.gca().text(x, y, s, **kwargs)

    @_mx_public
    def bar_label(self, show=True, fmt=None, **kwargs):
        return self.gca().bar_label(show, fmt, **kwargs)

    @_mx_public
    def highlight(self, index):
        return self.gca().highlight(index)

    @_mx_public
    def set_number_format(self, fmt, axis="both"):
        return self.gca().set_number_format(fmt, axis)

    @_mx_public
    def xlabel(self, xlabel, **kwargs):
        return self.gca().set_xlabel(xlabel, **kwargs)

    @_mx_public
    def ylabel(self, ylabel, **kwargs):
        return self.gca().set_ylabel(ylabel, **kwargs)

    @_mx_public
    def title(self, label, **kwargs):
        return self.gca().set_title(label, **kwargs)

    @_mx_public
    def xlim(self, left=None, right=None, auto=False):
        return self.gca().set_xlim(left, right, auto)

    @_mx_public
    def ylim(self, bottom=None, top=None, auto=False):
        return self.gca().set_ylim(bottom, top, auto)

    @_mx_public
    def xscale(self, value, **kwargs):
        return self.gca().set_xscale(value, **kwargs)

    @_mx_public
    def yscale(self, value, **kwargs):
        return self.gca().set_yscale(value, **kwargs)

    @_mx_public
    def xticks(self, ticks=None, labels=None, **kwargs):
        axes = self.gca()
        if ticks is not None:
            axes.set_xticks(ticks,labels,**kwargs)
        elif labels is not None:
            raise InputError("xticks: labels need tick positions")
        elif kwargs:
            axes.tick_params("x", **kwargs)
        return axes.ticks("x")

    @_mx_public
    def yticks(self, ticks=None, labels=None, **kwargs):
        axes = self.gca()
        if ticks is not None:
            axes.set_yticks(ticks,labels,**kwargs)
        elif labels is not None:
            raise InputError("yticks: labels need tick positions")
        elif kwargs:
            axes.tick_params("y", **kwargs)
        return axes.ticks("y")

    @_mx_public
    def grid(self, visible=True, which="major", axis="both", **kwargs):
        return self.gca().grid(visible, which, axis, **kwargs)

    @_mx_public
    def legend(self, loc="best", **kwargs):
        return self.gca().legend(loc, **kwargs)


def _mx_pick(items, index, what, organism):
    """items[index] for a caller's index, with the library's own errors.

    An index is a whole number (negative counts from the end) or a slice, as
    with any Python list; anything else, or a number past the end, is a
    malformed argument rather than a failure inside the library.
    """
    organism.stress(1)
    if isinstance(index, slice):
        for part in (index.start, index.stop, index.step):
            if part is not None and (isinstance(part, bool)
                                     or not isinstance(part, int)):
                raise InputError("%s slice bounds must be whole numbers"
                                 % what)
        if index.step == 0:
            raise InputError("%s slice step must not be zero" % what)
        return items[index]
    if isinstance(index, bool) or not isinstance(index, int):
        raise InputError("%s index must be a whole number, not %s"
                         % (what, type(index).__name__))
    if not -len(items) <= index < len(items):
        raise InputError("%s index %d is out of range for %d"
                         % (what, index, len(items)))
    return items[index]


class _mx_AxesRow:
    """One row (or column) of axes: a[i], len(), iteration."""

    __slots__ = ("_cells", "_org")

    def __init__(self, cells, organism):
        self._cells = list(cells)
        self._org = organism

    def __getitem__(self, index):
        return _mx_pick(self._cells, index, "axes", self._org)

    def __len__(self):
        return len(self._cells)

    def __iter__(self):
        self._org.stress(1)
        return iter(self._cells)

    @property
    def flat(self):
        return self.flatten()

    def flatten(self):
        self._org.stress(1)
        return list(self._cells)

    def ravel(self):
        return self.flatten()


class _mx_AxesArray:
    """A 2D grid of axes: a[i][j], a[i, j], .flat, .shape -- no numpy needed."""

    __slots__ = ("_rows", "nrows", "ncols", "_org")

    def __init__(self, rows, organism):
        self._rows = rows
        self._org = organism
        self.nrows = len(rows)
        self.ncols = len(rows[0]) if rows else 0

    def __getitem__(self, key):
        if isinstance(key, tuple):
            if len(key) != 2:
                raise InputError("axes are indexed a[row, column]")
            row, column = key
            if isinstance(row, slice) or isinstance(column, slice):
                raise InputError("a[row, column] takes two whole numbers")
            cells = _mx_pick(self._rows, row, "axes row", self._org)
            return _mx_pick(cells, column, "axes column", self._org)
        picked = _mx_pick(self._rows, key, "axes row", self._org)
        if isinstance(key, slice):
            return [_mx_AxesRow(row, self._org) for row in picked]
        return _mx_AxesRow(picked, self._org)

    @property
    def flat(self):
        return self.flatten()

    def flatten(self):
        self._org.stress(self.nrows * self.ncols + 1)
        return [cell for row in self._rows for cell in row]

    def ravel(self):
        return self.flatten()

    @property
    def shape(self):
        return (self.nrows, self.ncols)

    def __len__(self):
        return self.nrows

    def __iter__(self):
        self._org.stress(self.nrows + 1)
        for row in self._rows:
            yield _mx_AxesRow(row, self._org)


# ------------------------------------------------------- numpy stand-ins

def _mx_linspace(start, stop, num, endpoint, organism):
    low = _mx_real(start, "start", organism)
    high = _mx_real(stop, "stop", organism)
    count = _mx_count(num, "num", organism)
    organism.stress(count)
    organism.charge(count * 32)
    if count == 0:
        return []
    if count == 1:
        return [low]
    divisor = (count - 1) if _mx_flag(endpoint, "endpoint") else count
    step = (high - low) / divisor
    return [low + step * i for i in range(count)]


def _mx_arange(start, stop, step, organism):
    if stop is None:
        start, stop = 0, start
    low = _mx_real(start, "start", organism)
    high = _mx_real(stop, "stop", organism)
    stride = _mx_real(step, "step", organism)
    if stride == 0.0:
        raise InputError("arange step must not be zero")
    span = (high - low) / stride
    if span != span or span == float("inf"):
        raise InputError("arange of %r to %r by %r has no finite length"
                         % (start, stop, step))
    count = int(span) + (1 if span > int(span) else 0) if span > 0 else 0
    organism.stress_magnitude(count, 21)
    organism.stress(count)
    organism.charge(count * 32)
    whole = all(isinstance(v, int) and not isinstance(v, bool)
                for v in (start, stop, step))
    if whole:
        return [int(start) + int(step) * i for i in range(count)]
    return [low + stride * i for i in range(count)]


def linspace(start, stop, num=50, endpoint=True, organism=None,
             multiplier=1.0):
    """numpy.linspace stand-in: evenly spaced values over an interval."""
    return _mx_task("linspace",
                    lambda org: _mx_linspace(start, stop, num, endpoint, org),
                    organism, multiplier)


def arange(start, stop=None, step=1, organism=None, multiplier=1.0):
    """numpy.arange stand-in."""
    return _mx_task("arange",
                    lambda org: _mx_arange(start, stop, step, org),
                    organism, multiplier)
