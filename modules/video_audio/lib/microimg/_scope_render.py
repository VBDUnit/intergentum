# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Render already accumulated counts, without touching the source raster."""

from math import ceil, hypot, log1p

from ._analysis import Rect
from ._colorscope import Y, R, G, B, S, CB, CR, LEVELS, _bins, _projector
from ._core import output_bytes
from ._fontreg import Font
from ._paint import Canvas

_PAGE = (13, 18, 25)
_PANEL = (24, 32, 42)
_BACKGROUND = (7, 11, 17)
_GRID = (36, 49, 62)
_RING = (82, 101, 121)
_TEXT = (237, 243, 250)
_MUTED = (174, 190, 207)
_R, _G, _B = (255, 39, 30), (26, 255, 50), (14, 106, 255)
_CYAN, _MAGENTA, _YELLOW = (9, 241, 246), (249, 28, 228), (250, 236, 20)
_NEUTRAL = (191, 218, 243)
_MONO = Font("mono")
_BOLD = Font("sans", bold=True)
_LEVEL_TICKS = (0, 64, 128, 192, 255)

# Legend colors are the same as the traces. Names are kept short so the channel
# and its trace remain distinguishable in a small card.
_LABELS = (
    ("Y", _NEUTRAL), ("R", _R), ("G", _G), ("B", _B), ("S", _B), ("Cb", _MAGENTA), ("Cr", _YELLOW),
)
_TITLES = {
    "en": ("Vectorscope", "Brightness + saturation", "Histogram", "RGB waveform", "YUV waveform"),
    "ru": ("Вектороскоп", "Яркость + насыщенность", "Гистограмма", "Осциллограмма RGB", "Осциллограмма YUV"),
}
_CAPTIONS = {
    "en": ("Cb/Cr · outer chroma limit · brighter is denser",
           "X = column · Y = code · brighter is denser",
           "X is 8-bit code · height is frequency"),
    "ru": ("Cb/Cr · предел цветности · яркость = плотность",
           "X = столбец · Y = код · яркость = плотность",
           "X — код 8 бит · высота — частота"),
}
_TITLE_INDEX = {"vectorscope": 0, "brightness-saturation": 1, "histogram": 2, "rgb": 3, "yuv": 4}
_TARGETS = (
    ("R", (255, 0, 0), _R), ("G", (0, 255, 0), _G), ("B", (0, 0, 255), _B),
    ("C", (0, 255, 255), _CYAN), ("M", (255, 0, 255), _MAGENTA), ("Y", (255, 255, 0), _YELLOW),
)


def _label(g, x, y, text, size=12, color=_MUTED, *, align="left", font=_MONO):
    g.text(x, y, text, size, color, h_align=align, font=font)


def _parts(box, count, *, vertical=False):
    if count == 1:
        return (box,)
    gap = 10
    x, y, w, h = box
    span = (h if vertical else w) - gap * (count - 1)
    edges = tuple(i * span // count for i in range(count + 1))
    return tuple(
        Rect(x, y + edges[i] + i * gap, w, edges[i + 1] - edges[i])
        if vertical else Rect(x + edges[i] + i * gap, y, edges[i + 1] - edges[i], h)
        for i in range(count)
    )


def _colors(panel):
    if panel.kind == "vectorscope":
        return ()
    labels = list(_LABELS[i] for i in panel.channels)
    if panel.kind in ("brightness-saturation", "yuv"):
        labels[0] = ("Y", _G if panel.kind == "brightness-saturation" else _CYAN)
    return tuple(labels)


def _axis_level(code, length, cell=1):
    # Place ticks at the centers of the plotted code bins, including after a fold
    # into fewer display pixels. At both endpoints the trace stays in the plot.
    bins = min(LEVELS, length // cell)
    pos = code * bins // LEVELS
    return ((pos * length // bins) + ((pos + 1) * length // bins) - 1) // 2


def _grid(g, box, *, levels=True, columns=True):
    x, y, w, h = box
    for i, code in enumerate(_LEVEL_TICKS):
        if levels:
            yy = y + h - 1 - _axis_level(code, h)
            g.line(x, yy, x + w - 1, yy, _GRID)
        if columns:
            xx = x + i * (w - 1) // 4
            g.line(xx, y, xx, y + h - 1, _GRID)


def _level_axis(g, box, label_x=None, cell=1):
    x, y, _, h = box
    label_x = x - 6 if label_x is None else label_x
    for code in _LEVEL_TICKS:
        _label(g, label_x, y + h - 1 - _axis_level(code, h, cell) - 5, str(code), 10, align="right")


def _x_axis(g, box, first, last, *, middle=False):
    x, y, w, h = box
    y += h + 5
    if first == last:
        _label(g, x + w // 2, y, str(first), 10, align="center")
    else:
        _label(g, x, y, str(first), 10)
        if middle and w >= 116:
            _label(g, x + w // 2, y, str((first + last + 1) // 2), 10, align="center")
        _label(g, x + w - 1, y, str(last), 10, align="right")


def _compress(plane, cols, rows, width, height, org):
    """Add counts of cells that land on the same display bin."""
    if (cols, rows) == (width, height):
        return plane
    org.stress(1 + cols * rows // 128)
    out = _bins(width * height, org)
    org.charge(cols * 40)
    xs = tuple(x * width // cols for x in range(cols))
    for y in range(rows):
        row = y * cols
        dest = y * height // rows * width
        for x, px in enumerate(xs):
            count = plane[row + x]
            if count:
                out[dest + px] += count
    return out


def _paint_density(g, box, planes, colors, cols, rows, peak, cell=1):
    # This is the only scope-specific raster primitive. Canvas owns the buffer.
    # Pay for checking all bins and writing their possible coverage up front.
    org = g.h
    x0, y0, w, h = box
    nx, ny = min(w // cell, cols), min(h // cell, rows)
    org.stress(1 + len(planes) * cols * rows // 128 + w * h // 128)
    with org.scope():
        grids = tuple(_compress(plane, cols, rows, nx, ny, org) for plane in planes)
        local_peak = max(max(grid) for grid in grids)
        if not local_peak:
            return
        limit = log1p(max(peak, local_peak))
        org.charge((nx + 1) * 40 + w * 3)
        edges = tuple(j * w // nx for j in range(nx + 1))
        data = g.data
        stride = g.width * 3
        for row in range(ny):
            y_bottom = y0 + h - row * h // ny
            y_top = y0 + h - (row + 1) * h // ny
            for column in range(nx):
                i = row * nx + column
                red, green, blue = 0, 0, 0
                for grid, (r, g_, b) in zip(grids, colors):
                    count = grid[i]
                    if count:
                        gain = 0.26 + 0.74 * log1p(count) / limit
                        red += int(r * gain)
                        green += int(g_ * gain)
                        blue += int(b * gain)
                if red or green or blue:
                    span = edges[column + 1] - edges[column]
                    ink = bytes((min(255, blue), min(255, green), min(255, red))) * span
                    offset = (x0 + edges[column]) * 3
                    for y in range(y_top, y_bottom):
                        start = y * stride + offset
                        data[start:start + span * 3] = ink


def _vectorscope(g, box, data, scales):
    g.h.stress()
    project = _projector(False, True)
    targets = tuple((name, project(b, green, r)[CB:], ink) for name, (r, green, b), ink in _TARGETS)
    # The RGB cube projects to a polygon on these axes. The circle is the
    # outer chroma reference, derived from those vertices in the same codes.
    radius = max(hypot(cb - 128, cr - 128) for _, (cb, cr), _ in targets)
    outer = min(box.width, box.height)
    side = outer * LEVELS // (2 * (ceil(radius) + 2))
    x = box.x + (box.width - side) // 2
    y = box.y + (box.height - side) // 2
    plot = Rect(x, y, side, side)
    field = Rect(box.x + (box.width - outer) // 2, box.y + (box.height - outer) // 2, outer, outer)
    g.fill_rect(*field, _BACKGROUND)
    # Keep isolated points visible after the card is displayed at a smaller size.
    cell = 2
    center = _axis_level(128, side, cell)
    cx, cy = x + center, y + side - 1 - center
    if scales:
        g.line(cx, field.y, cx, field.y + outer - 1, _GRID)
        g.line(field.x, cy, field.x + outer - 1, cy, _GRID)
        arc = radius * side / LEVELS
        g.ellipse_outline(cx - arc, cy - arc, arc * 2, arc * 2, _RING)
    _paint_density(g, plot, (data.vector,), (_NEUTRAL,), LEVELS, LEVELS, 0, cell)
    if not scales:
        return
    _label(g, cx, field.y - 17, "+Cr", align="center")
    _label(g, min(field.x + outer + 26, box.x + box.width + 10), cy - 5, "+Cb", 10, align="right")
    _x_axis(g, Rect(x, y, side, field.y + outer - y), 0, 255, middle=True)
    _level_axis(g, plot, label_x=field.x - 6, cell=cell)
    for name, (cb, cr), ink in targets:
        xx = x + _axis_level(cb, side, cell)
        yy = y + side - 1 - _axis_level(cr, side, cell)
        # Open square marks the target. It leaves the measured point visible.
        g.rect(xx - 3, yy - 3, 6, 6, ink)
        anchor = "right" if cb >= 128 else "left"
        _label(g, xx - 6 if anchor == "right" else xx + 6, yy - 6, name, 11, ink, align=anchor)


def _waveform(g, box, panel, data, region, scales):
    legend = _colors(panel)
    overlay = panel.layout == "overlay"
    plots = _parts(box, 1 if overlay else len(legend))
    groups = (panel.channels,) if overlay else tuple((channel,) for channel in panel.channels)
    inks = (tuple(color for _, color in legend),) if overlay else tuple((color,) for _, color in legend)
    g.h.stress(1 + len(panel.channels) * data.columns * LEVELS // 128)
    peak = max(max(data.waves[channel]) for channel in panel.channels)
    for i, (plot, group, colors) in enumerate(zip(plots, groups, inks)):
        g.fill_rect(*plot, _BACKGROUND)
        if scales:
            _grid(g, plot)
        _paint_density(g, plot, tuple(data.waves[channel] for channel in group), colors,
                       data.columns, LEVELS, peak)
        if not overlay:
            _label(g, plot.x + 5, plot.y + 5, legend[i][0], 12, legend[i][1])
        if scales:
            if not i:
                _level_axis(g, plot)
            _x_axis(g, plot, region.x, region.x + region.width - 1, middle=True)


def _paint_histogram(g, box, planes, colors, peak):
    x, y, w, h = box
    count = len(planes[0])
    # Predict the worst-case fill (several colors filling the entire graph).
    org = g.h
    org.stress(1 + len(planes) * w * h // 128)
    with org.scope():
        org.charge(len(planes) * count * 40 + w * 3)
        bars = tuple(tuple(max(1, n * h // peak) if n else 0 for n in plane) for plane in planes)
        buf = g.data
        stride = g.width * 3
        for i in range(count):
            offset = (x + i * w // count) * 3
            end = (x + (i + 1) * w // count) * 3
            levels = tuple(heights[i] for heights in bars)
            bottom = 0
            # For an overlaid plot the active channels change only at bar tops,
            # so each resulting horizontal span can be painted in one color.
            for top in sorted(set(levels) - {0}):
                active = tuple(color for height, color in zip(levels, colors) if height >= top)
                ink = bytes(min(255, sum(color[k] for color in active)) for k in (2, 1, 0))
                ink *= (end - offset) // 3
                for row in range(y + h - top, y + h - bottom):
                    start = row * stride + offset
                    buf[start:start + len(ink)] = ink
                bottom = top


def _histogram(g, box, panel, data, scales):
    legend = _colors(panel)
    stack = panel.layout in ("rgb-stack", "brightness-rgb")
    together = panel.layout == "rgb-overlay"
    plots = _parts(box, 1 if together else len(legend), vertical=stack)
    channels = (panel.channels,) if together else tuple((channel,) for channel in panel.channels)
    inks = (tuple(color for _, color in legend),) if together else tuple((color,) for _, color in legend)
    org = g.h
    with org.scope():
        buckets = tuple(tuple(_compress(data.histogram[c], LEVELS, 1, min(LEVELS, plot.width), 1, org)
                              for c in group) for plot, group in zip(plots, channels))
        org.stress(1 + len(panel.channels) * LEVELS // 128)
        peak = max(max(plane) for group in buckets for plane in group)
        for i, (plot, values, colors) in enumerate(zip(plots, buckets, inks)):
            g.fill_rect(*plot, _BACKGROUND)
            if scales:
                _grid(g, plot, levels=False)
            if peak:
                _paint_histogram(g, plot, values, colors, peak)
            if not together and len(legend) > 1:
                _label(g, plot.x + 5, plot.y + 4, legend[i][0], 11, legend[i][1])
            if scales:
                if not stack or i == len(plots) - 1:
                    _x_axis(g, plot, 0, 255, middle=True)
                if stack or not i:
                    _label(g, plot.x - 4, plot.y, str(peak), 9, align="right")
                if (stack or not i) and peak and plot.height >= 20:
                    _label(g, plot.x - 4, plot.y + plot.height - 9, "0", 9, align="right")


def _panel(g, box, panel, data, region, scales, captions, language):
    x, y, w, h = box
    g.fill_rect(*box, _PANEL)
    title = _TITLES[language][_TITLE_INDEX[panel.kind]]
    _label(g, x + 14, y + 11, title, 19, _TEXT, font=_BOLD)
    for i, (name, ink) in enumerate(_colors(panel)):
        col = x + 14 + i * 44
        g.fill_rect(col, y + 40, 9, 3, ink)
        _label(g, col + 13, y + 35, name, 13)
    left = (48 if panel.kind == "histogram" else 41) if scales else 14
    top = 69 if scales else 57
    tail = (22 if scales else 10) + (30 if captions else 3)
    inner = Rect(x + left, y + top, w - left - 15, h - top - tail)
    if panel.kind == "vectorscope":
        _vectorscope(g, inner, data, scales)
    elif panel.kind == "histogram":
        _histogram(g, inner, panel, data, scales)
    else:
        _waveform(g, inner, panel, data, region, scales)
    if captions:
        index = 0 if panel.kind == "vectorscope" else 2 if panel.kind == "histogram" else 1
        g.text_rect(x + 14, y + h - 30, w - 28, 26, _CAPTIONS[language][index],
                    12, _MUTED, v_align="center")


def render(panels, data, region, width, height, scales, captions, language, org):
    org.stress(1 + width * height // 128)
    size = output_bytes(width, height, "bgr8")
    with org.scope():
        canvas = Canvas(width, height, "bgr8", homeostasis=org)
        org.charge(size)  # the surface stays live until the output frame is made
        g = canvas.graphics(organism=org, antialias=False)
        g.fill(_PAGE)
        margin = 14
        area = Rect(margin, margin, width - 2 * margin, height - 2 * margin)
        if len(panels) == 1:
            boxes = (area,)
        else:
            boxes = tuple(cell for row in _parts(area, 2, vertical=True) for cell in _parts(row, 2))
        for box, panel in zip(boxes, panels):
            _panel(g, box, panel, data, region, scales, captions, language)
        org.stress(1 + size // 4096)
        org.charge(size)  # Canvas.to_frame copies to an immutable buffer
        frame = canvas.to_frame()
    org.charge(size)      # retained by the operation while it formats the report
    return frame
