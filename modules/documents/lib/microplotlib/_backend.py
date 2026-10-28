# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""The drawing backend: logical primitives, and the one place that knows SVG.

Everything above hands the backend logical requests -- a path in this style, a
run of text at this point, a group of markers -- and the backend turns them into
elements. Two reasons to funnel it here. The rules that keep the output portable
(no dominant-baseline, opacity as an attribute, markers via defs and use) live in
one spot instead of scattered through every artist. And the capability profile
that decides which of those workarounds apply is read here and nowhere else, so
when a target renderer grows up, one flag changes rather than forty call sites.

Coordinates arrive already in canvas pixels: projecting is the projection's job,
so the backend is purely about turning geometry into markup.
"""

import re

from ._organism import _mx_org
from ._numfmt import _mx_num
from ._svgdoc import _mx_Element
from ._color import _mx_to_hex, _mx_alpha


# Live memory, rounded up: one element object with its attribute list, one
# point once written into path text, one character of text. Estimates that err
# up; the ceiling guards against danger, it is not a measurement.
_MX_ELEMENT_BYTES = 400
_MX_POINT_BYTES = 40
_MX_CHAR_BYTES = 2


class _mx_Caps:
    """What the target renderer can be trusted to do.

    Defaults are conservative: assume the least, so the output survives a poor
    renderer. A browser profile can relax them, but nothing above the backend
    is allowed to know which are set -- that knowledge stays here.
    """

    __slots__ = ("fill_opacity", "font_variants", "dominant_baseline",
                 "text_as_text")

    def __init__(self, fill_opacity=False, font_variants=False,
                 dominant_baseline=False, text_as_text=True):
        self.fill_opacity = fill_opacity
        self.font_variants = font_variants
        self.dominant_baseline = dominant_baseline
        self.text_as_text = text_as_text

    @staticmethod
    def full():
        return _mx_Caps(fill_opacity=True, font_variants=True,
                        dominant_baseline=True)


class _mx_Style:
    """A logical description of how to paint. The backend decides the markup.

    Colours are (r,g,b,a) tuples or None; the backend splits alpha off into an
    opacity attribute when the renderer cannot be trusted with fill-opacity.
    """

    __slots__ = ("fill", "stroke", "width", "dash", "cap", "join",
                 "font_family", "font_size", "opacity")

    def __init__(self, fill=None, stroke=None, width=1.0, dash=None,
                 cap="butt", join="round", font_family=None, font_size=None,
                 opacity=None):
        self.fill = fill
        self.stroke = stroke
        self.width = width
        self.dash = dash
        self.cap = cap
        self.join = join
        self.font_family = font_family
        self.font_size = font_size
        self.opacity = opacity


# Drawing is cut to the canvas plus this many canvas sizes on every side, and
# a few pixels more for a tiny canvas. Strokes, markers and labels near the
# edge stay whole; what lies past the margin could never be seen.
_MX_CLIP_MARGIN = 2.0
_MX_CLIP_PAD = 256.0
# Work, in serotonin, of one element written out (a shape, a rectangle, a run
# of text: building it, painting it, serialising it) and of one point of a
# path. Measured against the time each takes; markers are cheaper because they
# are references to one shape.
_MX_ELEMENT_COST = 24
_MX_POINT_COST = 2


class _mx_Backend:
    """Turns primitive requests into SVG elements under a root group."""

    __slots__ = ("caps", "root", "_defs", "_marker_ids", "organism",
                 "warnings", "_clip_count", "_box")

    def __init__(self, width, height, organism, caps=None,
                 facecolor=(255, 255, 255, 255)):
        self.caps = caps or _mx_Caps()
        self.organism = _mx_org(organism)
        self.organism.stress(1)
        self.warnings = []
        self._defs = None
        self._marker_ids = {}
        self._clip_count = 0
        margin = _MX_CLIP_MARGIN * max(width, height) + _MX_CLIP_PAD
        self._box = (-margin, -margin, width + margin, height + margin)
        self._hold(2)
        self.root = _mx_Element(
            "svg", xmlns="http://www.w3.org/2000/svg",
            width=_mx_num(width), height=_mx_num(height),
            viewBox="0 0 %s %s" % (_mx_num(width), _mx_num(height)))
        if facecolor is not None:
            self.root.add(_mx_Element(
                "rect", x=0.0, y=0.0, width=width, height=height,
                fill=_mx_to_hex(facecolor)))

    def _hold(self, elements, points=0, chars=0):
        """Cortisol for elements about to be created, before they exist."""
        self.organism.charge(elements * _MX_ELEMENT_BYTES
                             + points * _MX_POINT_BYTES
                             + chars * _MX_CHAR_BYTES)

    # ------------------------------------------------------------ helpers

    def _defs_element(self):
        if self._defs is None:
            self._defs = _mx_Element("defs")
            self.root.children.insert(0, self._defs)
        return self._defs

    def _apply_paint(self, element, style):
        """Fill, stroke, width, dash -- with opacity split off when needed.

        When the renderer cannot be trusted with fill-opacity/stroke-opacity,
        an element with different fill and stroke alpha would composite wrong,
        so a single opacity attribute is used and, if the two alphas disagree,
        the caller is expected to split the element. Here we take the fill
        alpha as the element opacity, which is correct for the common case of
        one translucent colour.
        """
        if style.fill is not None:
            element.set("fill", _mx_to_hex(style.fill))
        else:
            element.set("fill", "none")
        if style.stroke is not None:
            element.set("stroke", _mx_to_hex(style.stroke))
            element.set("stroke-width", _mx_num(style.width))
            if style.cap != "butt":
                element.set("stroke-linecap", style.cap)
            if style.join != "miter":
                element.set("stroke-linejoin", style.join)
            if style.dash:
                element.set("stroke-dasharray",
                            " ".join(_mx_num(v) for v in style.dash))

        if self.caps.fill_opacity:
            if style.fill is not None:
                alpha = _mx_alpha(style.fill)
                if alpha is not None:
                    element.set("fill-opacity", _mx_num(alpha))
            if style.stroke is not None:
                alpha = _mx_alpha(style.stroke)
                if alpha is not None:
                    element.set("stroke-opacity", _mx_num(alpha))
        else:
            alpha = None
            if style.fill is not None:
                alpha = _mx_alpha(style.fill)
            if alpha is None and style.stroke is not None:
                alpha = _mx_alpha(style.stroke)
            if style.opacity is not None:
                alpha = style.opacity
            if alpha is not None:
                element.set("opacity", _mx_num(alpha))
        return element

    def visible(self, x, y):
        """Whether a point lies in the region anything is drawn in: the canvas
        and a wide margin around it. Past that nothing can show."""
        left, top, right, bottom = self._box
        return left <= x <= right and top <= y <= bottom

    # ---------------------------------------------------------- primitives

    def draw_polyline(self, points, style, closed=False, parent=None,
                      title=None):
        """A run of connected segments. None breaks the line into pieces.

        A None coordinate is how a projection reports a point with no image (a
        non-positive value on a log axis, say); the line is split there rather
        than drawn to nowhere.
        """
        count = len(points)
        self.organism.stress(count * _MX_POINT_COST + 1)
        self._hold(1, count)
        target = parent if parent is not None else self.root
        segments = []
        for run in _mx_split_on_none(points):
            if closed:
                segments.append(_mx_clip_polygon(run, self._box))
            else:
                segments.extend(_mx_clip_polyline(run, self._box))
        self.organism.stress(len(segments) * _MX_ELEMENT_COST)
        self._hold(len(segments))
        for segment in segments:
            if not segment or (len(segment) < 2 and not closed):
                continue
            data = _mx_path_from_points(segment, closed)
            element = _mx_Element("path", d=data)
            self._apply_paint(element, style)
            if title is not None:
                child = _mx_Element("title")
                child.set_text(title)
                element.add(child)
            target.add(element)
        return target

    def draw_rect(self, x, y, w, h, style, parent=None, title=None):
        self.organism.stress(_MX_ELEMENT_COST)
        self._hold(2, 0, len(title) if title else 0)
        target = parent if parent is not None else self.root
        if w < 0:
            x, w = x + w, -w
        if h < 0:
            y, h = y + h, -h
        left, top, right, bottom = self._box
        x0, y0 = max(x, left), max(y, top)
        x1, y1 = min(x + w, right), min(y + h, bottom)
        if x1 < x0 or y1 < y0:
            return None
        x, y, w, h = x0, y0, x1 - x0, y1 - y0
        element = _mx_Element("rect", x=x, y=y, width=w, height=h)
        self._apply_paint(element, style)
        if title is not None:
            child = _mx_Element("title")
            child.set_text(title)
            element.add(child)
        target.add(element)
        return element

    def draw_markers(self, centres, marker_path, size, style, parent=None):
        """Many identical markers via one defs symbol and many uses.

        This is what keeps a scatter of tens of thousands of points from
        becoming tens of thousands of paths: the shape is declared once and
        every point is a short reference to it.
        """
        count = len(centres)
        self.organism.stress(count // 8 + 1)
        self._hold(count + 2, 2)
        target = parent if parent is not None else self.root
        marker_id = self._register_marker(marker_path, size, style)
        for cx, cy in centres:
            if cx is None or not self.visible(cx, cy):
                continue
            use = _mx_Element("use")
            use.set("href", "#" + marker_id)
            use.set("x", _mx_num(cx))
            use.set("y", _mx_num(cy))
            target.add(use)
        return target

    def _register_marker(self, marker_path, size, style):
        key = (marker_path, round(size, 3),
               _mx_to_hex(style.fill), _mx_to_hex(style.stroke),
               round(style.width, 3))
        if key in self._marker_ids:
            return self._marker_ids[key]
        marker_id = "m%d" % (len(self._marker_ids) + 1)
        self._marker_ids[key] = marker_id
        symbol = _mx_Element("g", id=marker_id)
        scaled = _mx_scale_marker(marker_path, size)
        element = _mx_Element("path", d=scaled)
        self._apply_paint(element, style)
        symbol.add(element)
        self._defs_element().add(symbol)
        return marker_id

    def draw_text(self, x, y, text, style, anchor="start", rotation=0.0,
                  parent=None):
        """A run of plain text. Vertical placement is by y, never by a
        baseline attribute, which is unreliable across renderers."""
        self.organism.stress(len(text) // 32 + _MX_ELEMENT_COST)
        if not self.visible(x, y):
            return None
        self._hold(1, 0, len(text))
        target = parent if parent is not None else self.root
        element = _mx_Element("text", x=x, y=y)
        if anchor != "start":
            element.set("text-anchor", anchor)
        if style.font_size is not None:
            element.set("font-size", _mx_num(style.font_size))
        if self.caps.font_variants and style.font_family:
            element.set("font-family", style.font_family)
        elif style.font_family:
            element.set("font-family", style.font_family)
        if style.fill is not None:
            element.set("fill", _mx_to_hex(style.fill))
        if rotation:
            element.set("transform",
                        "rotate(%s %s %s)" % (_mx_num(rotation), _mx_num(x),
                                              _mx_num(y)))
        element.set_text(text)
        target.add(element)
        return element

    def open_group(self, clip_rect=None, parent=None):
        self.organism.stress(1)
        self._hold(3)
        target = parent if parent is not None else self.root
        group = _mx_Element("g")
        if clip_rect is not None:
            clip_id = self._register_clip(clip_rect)
            group.set("clip-path", "url(#%s)" % clip_id)
        target.add(group)
        return group

    def _register_clip(self, rect):
        x0, y0, x1, y1 = rect
        if x1 < x0:
            x0, x1 = x1, x0
        if y1 < y0:
            y0, y1 = y1, y0
        # a unique id per clip: keying it off marker count gave every clip the
        # same id when there were no markers (histograms, bars), so a grid of
        # subplots shared one clip region and all but one axes came out blank.
        self._clip_count += 1
        clip_id = "clip%d" % (self._clip_count + 1000)
        clip = _mx_Element("clipPath", id=clip_id)
        clip.add(_mx_Element("rect", x=x0, y=y0, width=x1 - x0,
                             height=y1 - y0))
        self._defs_element().add(clip)
        return clip_id

    def to_string(self):
        """The document text. Its size is known from the pieces before they
        are joined, so the memory for the joined text is charged first."""
        self.organism.stress(1)
        pieces = ['<?xml version="1.0" encoding="UTF-8"?>\n']
        self.root.serialize(pieces)
        total = 0
        for piece in pieces:
            total += len(piece)
        self.organism.stress(len(pieces) // 64 + 1)
        self.organism.charge(total * _MX_CHAR_BYTES)
        return "".join(pieces)


# ------------------------------------------------------------- geometry utils

def _mx_split_on_none(points):
    """Break a point list at None coordinates into runs of real points."""
    segments = []
    current = []
    for point in points:
        if point[0] is None or point[1] is None:
            if current:
                segments.append(current)
                current = []
        else:
            current.append(point)
    if current:
        segments.append(current)
    return segments


def _mx_clip_polyline(points, box):
    """An open line cut to the box: a list of runs, each wholly inside.

    Each segment is cut where it crosses the box edge (Liang and Barsky's
    parametric clipping), so what remains keeps its true direction. Moving a
    far point to the edge instead would bend the line.
    """
    if all(_mx_inside(point, box) for point in points):
        return [points]
    runs = []
    current = []
    for index in range(1, len(points)):
        piece = _mx_clip_segment(points[index - 1], points[index], box)
        if piece is None:
            if current:
                runs.append(current)
                current = []
            continue
        start, end = piece
        if not current or current[-1] != start:
            if current:
                runs.append(current)
            current = [start]
        current.append(end)
        if end != points[index]:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    return runs


def _mx_inside(point, box):
    return box[0] <= point[0] <= box[2] and box[1] <= point[1] <= box[3]


def _mx_clip_segment(a, b, box):
    """The part of segment a-b inside the box, or None."""
    (ax, ay), (bx, by) = a, b
    dx = bx - ax
    dy = by - ay
    low, high = 0.0, 1.0
    for p, q in ((-dx, ax - box[0]), (dx, box[2] - ax),
                 (-dy, ay - box[1]), (dy, box[3] - ay)):
        if p == 0.0:
            if q < 0.0:
                return None
            continue
        t = q / p
        if p < 0.0:
            low = max(low, t)
        else:
            high = min(high, t)
        if low > high:
            return None
    start = a if low == 0.0 else (ax + low * dx, ay + low * dy)
    end = b if high == 1.0 else (ax + high * dx, ay + high * dy)
    return start, end


def _mx_clip_polygon(points, box):
    """A closed shape cut to the box (Sutherland and Hodgman): the region it
    fills inside the box is unchanged, and nothing reaches past it."""
    if all(_mx_inside(point, box) for point in points):
        return points
    shape = points
    for axis, bound, keep_low in ((0, box[0], False), (0, box[2], True),
                                  (1, box[1], False), (1, box[3], True)):
        if not shape:
            break
        shape = _mx_clip_edge(shape, axis, bound, keep_low)
    return shape


def _mx_clip_edge(points, axis, bound, keep_low):
    def keep(point):
        return point[axis] <= bound if keep_low else point[axis] >= bound

    out = []
    previous = points[-1]
    for point in points:
        if keep(point):
            if not keep(previous):
                out.append(_mx_cross(previous, point, axis, bound))
            out.append(point)
        elif keep(previous):
            out.append(_mx_cross(previous, point, axis, bound))
        previous = point
    return out


def _mx_cross(a, b, axis, bound):
    """Where segment a-b meets the line coordinate[axis] == bound."""
    t = (bound - a[axis]) / (b[axis] - a[axis])
    x = a[0] + t * (b[0] - a[0])
    y = a[1] + t * (b[1] - a[1])
    return (bound, y) if axis == 0 else (x, bound)


def _mx_path_from_points(points, closed):
    parts = []
    first = True
    for x, y in points:
        if first:
            parts.append("M%s %s" % (_mx_num(x), _mx_num(y)))
            first = False
        else:
            parts.append("L%s %s" % (_mx_num(x), _mx_num(y)))
    if closed:
        parts.append("Z")
    return "".join(parts)


def _mx_scale_marker(marker_path, size):
    """A marker path is defined on a unit circle; scale it to `size` pixels.

    Marker paths are stored as unit shapes (radius 1 around origin) so one
    definition serves every size; here the coordinates are multiplied through.
    """
    half = size / 2.0

    def scale_match(match):
        return _mx_num(float(match.group(0)) * half)

    return re.sub(r"-?\d+\.?\d*", scale_match, marker_path)
