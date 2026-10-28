# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Projections: the coordinate systems, and the registry that holds them.

One of the two axes of extension. A projection turns a data point into a canvas
point plus a depth, decides where the frame, axes, grid and ticks go, and says
what region to clip data to. It knows geometry and nothing else -- not the data,
not the styling, not the layout.

The single return shape (px, py, depth) is deliberate. In two dimensions depth
is a constant, so a plane projection pays nothing for it; in three it carries
the painter's-algorithm sort order. An artist reads the same shape from every
projection and so never branches on dimensionality -- which is the whole point
of separating the two axes of extension, and the reason depth is part of the
contract for every projection, flat ones included.

Registration mirrors the formula engine's construct registry: a projection is
added by decorating a class, and the core never names a projection directly.
"""

import math
from types import MappingProxyType

from ._errors import ProjectionError

from ._organism import _mx_org
from ._registry import _mx_Registry
from ._transforms import _mx_Affine, _mx_finite, _mx_fraction


class _mx_View:
    """Everything a projection needs from the axes, passed in, never held.

    Keeping the projection stateless and handing it a view each call is what
    keeps rendering deterministic and lets one projection instance serve every
    axes. `rect` is the axes rectangle in canvas pixels (x0, y0, x1, y1) with y
    growing down; `limits` is the data box (x0, y0, x1, y1); `scales` names the
    per-axis scale; `angles` and `dist` are for 3D and ignored in the plane.
    """

    __slots__ = ("rect", "limits", "scales", "angles", "dist", "zlimits")

    def __init__(self, rect, limits, scales=("linear", "linear"),
                 angles=(30.0, -60.0), dist=10.0, zlimits=(0.0, 1.0)):
        self.rect = rect
        self.limits = limits
        self.scales = scales
        self.angles = angles
        self.dist = dist
        self.zlimits = zlimits


class _mx_FrameSpec:
    """Where to draw the frame and where the axes lines run.

    `outline` is a closed path in canvas pixels (the box, or a circle for
    polar, or three walls for 3D). `axes` are the lines that carry ticks:
    (kind, points) where kind is 'x'/'y'/'z'. `grid_lines(values)` is provided
    by the projection so a straight grid in data space bends correctly on the
    canvas.
    """

    __slots__ = ("outline", "axes")

    def __init__(self, outline, axes):
        self.outline = outline
        self.axes = axes


class _mx_Projection:
    """Base of every coordinate system."""

    NAME = None
    DIMENSIONS = 2
    # whether the bottom/left rectangular tick marks apply. True for a box
    # frame, False for a circular or 3D one that carries its own scale.
    CARTESIAN_TICKS = True

    def transform_point(self, point, view):
        raise ProjectionError("projection %s does not implement "
                              "transform_point()" % type(self).__name__)

    def transform_path(self, points, view, organism=None):
        """A connected path. Non-linear projections override to resample
        straight data segments into canvas curves, because a straight line in
        data space bends on the canvas."""
        org = _mx_org(organism)
        org.stress(len(points) // 64 + 1)
        return [self.transform_point(p, view) for p in points]

    def transform_points(self, points, view, organism=None):
        """A set of independent points, NOT connected. Never resampled: a
        marker sits exactly where its data point projects to. This is what
        scatter uses; transform_path is what lines use. Confusing the two makes
        a scatter sprout connecting arcs in a curved projection."""
        org = _mx_org(organism)
        org.stress(len(points) // 64 + 1)
        return [self.transform_point(p, view) for p in points]

    def frame(self, view):
        raise ProjectionError("projection %s does not implement frame()"
                              % type(self).__name__)

    def grid_line(self, axis, value, view):
        """Canvas points of a single gridline at `value` on `axis`."""
        raise ProjectionError("projection %s does not implement grid_line()"
                              % type(self).__name__)

    def clip_rect(self, view):
        """Axes rectangle for clipping, or None to not clip."""
        return view.rect


_MX_PROJECTIONS = _mx_Registry("projection")


def _mx_projection(cls):
    return _MX_PROJECTIONS.add(getattr(cls, "NAME", None), cls)


# matplotlib's names for the same projections
_MX_PROJECTION_ALIASES = MappingProxyType({"3d": "threed"})


def _mx_projection_names():
    return _MX_PROJECTIONS.names()


def _mx_projection_class(spec):
    """A projection by registered name, or a caller's Projection subclass."""
    if isinstance(spec, type) and issubclass(spec, _mx_Projection):
        return spec
    if isinstance(spec, str):
        cls = _MX_PROJECTIONS.get(_MX_PROJECTION_ALIASES.get(spec, spec))
        if cls is not None:
            return cls
        shown = spec if len(spec) <= 40 else spec[:37] + "..."
        raise ProjectionError(
            "no projection named %r; known: %s"
            % (shown, ", ".join(_mx_projection_names())))
    raise ProjectionError(
        "projection must be a name or a Projection subclass, not %r"
        % (type(spec).__name__,))


# --------------------------------------------------------------- scales

def _mx_scale_forward(scale, value):
    """Map a data value into the linear space the axis rectangle spans.

    A log axis is linear in the logarithm, so everything downstream -- the
    box-to-box affine, the locators -- works in that space and only the values
    themselves are bent here. Non-positive values on a log axis have no image
    and are dropped by returning None.
    """
    if scale == "log":
        if value <= 0.0:
            return None
        return math.log10(value)
    return value


# --------------------------------------------------------------- rectilinear

@_mx_projection
class _mx_Rectilinear(_mx_Projection):
    """The ordinary Cartesian plane, with optional per-axis log scaling.

    Log is handled as a scale on top of rectilinear rather than as a separate
    projection, because the geometry is identical once the values are mapped
    into log space -- which is also how a straight line stays straight on a log
    plot's canvas and needs no resampling.
    """

    NAME = "rectilinear"
    DIMENSIONS = 2

    def _affine(self, view):
        sx, sy = view.scales
        x0, y0, x1, y1 = view.limits
        fx0 = _mx_scale_forward(sx, x0)
        fx1 = _mx_scale_forward(sx, x1)
        fy0 = _mx_scale_forward(sy, y0)
        fy1 = _mx_scale_forward(sy, y1)
        if fx0 is None or fx1 is None:
            fx0, fx1 = 0.0, 1.0
        if fy0 is None or fy1 is None:
            fy0, fy1 = 0.0, 1.0
        return _mx_Affine.from_boxes((fx0, fy0, fx1, fy1), view.rect)

    def transform_point(self, point, view):
        sx, sy = view.scales
        if not _mx_finite(point[0]) or not _mx_finite(point[1]):
            return (None, None, 0.0)
        fx = _mx_scale_forward(sx, point[0])
        fy = _mx_scale_forward(sy, point[1])
        if fx is None or fy is None:
            return (None, None, 0.0)
        px, py = self._affine(view).apply(fx, fy)
        if not (_mx_finite(px) and _mx_finite(py)):
            return (None, None, 0.0)
        return (px, py, 0.0)

    def transform_path(self, points, view, organism=None):
        org = _mx_org(organism)
        org.stress(len(points) // 64 + 1)
        sx, sy = view.scales
        affine = self._affine(view)
        out = []
        for x, y in points:
            if not _mx_finite(x) or not _mx_finite(y):
                out.append((None, None, 0.0))
                continue
            fx = _mx_scale_forward(sx, x)
            fy = _mx_scale_forward(sy, y)
            if fx is None or fy is None:
                out.append((None, None, 0.0))
                continue
            px, py = affine.apply(fx, fy)
            if not (_mx_finite(px) and _mx_finite(py)):
                out.append((None, None, 0.0))
                continue
            out.append((px, py, 0.0))
        return out

    def frame(self, view):
        x0, y0, x1, y1 = view.rect
        outline = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
        axes = [("x", [(x0, y1), (x1, y1)]),
                ("y", [(x0, y0), (x0, y1)])]
        return _mx_FrameSpec(outline, axes)

    def grid_line(self, axis, value, view):
        px, py, _d = self.transform_point(
            (value, view.limits[1]) if axis == "x"
            else (view.limits[0], value), view)
        x0, y0, x1, y1 = view.rect
        if axis == "x":
            return [(px, y0), (px, y1)]
        return [(x0, py), (x1, py)]

    def clip_rect(self, view):
        return view.rect


@_mx_projection
class _mx_Polar(_mx_Projection):
    """Polar coordinates: theta is the first data value, r the second.

    Two things this projection must do that rectilinear does not, and both are
    handled here so no artist has to care. A straight segment between two data
    points is an arc on the canvas, so transform_path resamples each segment.
    And the frame is a circle with radial spokes, not a box. An artist written
    for the plane -- a line, a filled band -- draws correctly in polar with no
    change, which is the whole point of the projection being a separate axis of
    extension.
    """

    NAME = "polar"
    DIMENSIONS = 2
    CARTESIAN_TICKS = False
    _RESAMPLE = 24

    def _centre_and_scale(self, view):
        x0, y0, x1, y1 = view.rect
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        radius = min(abs(x1 - x0), abs(y1 - y0)) / 2.0
        r_lo, r_hi = view.limits[1], view.limits[3]
        if r_hi == r_lo:
            r_hi = r_lo + 1.0
        return cx, cy, radius, r_lo, r_hi

    def transform_point(self, point, view):
        cx, cy, radius, r_lo, r_hi = self._centre_and_scale(view)
        theta, r = point[0], point[1]
        if not (_mx_finite(theta) and _mx_finite(r)):
            return (None, None, 0.0)
        rr = _mx_fraction(r, r_lo, r_hi) * radius
        px = cx + rr * math.cos(theta)
        py = cy - rr * math.sin(theta)
        if not (_mx_finite(px) and _mx_finite(py)):
            return (None, None, 0.0)
        return (px, py, 0.0)

    def transform_path(self, points, view, organism=None):
        org = _mx_org(organism)
        org.stress(len(points) // 32 + 1)
        out = []
        previous = None
        for point in points:
            if previous is not None:
                # bend the straight data segment into an arc by sampling it in
                # data space and projecting each sample
                for step in range(1, self._RESAMPLE + 1):
                    t = step / float(self._RESAMPLE)
                    theta = previous[0] + (point[0] - previous[0]) * t
                    r = previous[1] + (point[1] - previous[1]) * t
                    out.append(self.transform_point((theta, r), view))
            else:
                out.append(self.transform_point(point, view))
            previous = point
        return out

    def frame(self, view):
        cx, cy, radius, _rl, _rh = self._centre_and_scale(view)
        outline = []
        for step in range(65):
            angle = 2.0 * math.pi * step / 64.0
            outline.append((cx + radius * math.cos(angle),
                            cy - radius * math.sin(angle)))
        axes = [("x", [(cx, cy), (cx + radius, cy)])]
        return _mx_FrameSpec(outline, axes)

    def grid_line(self, axis, value, view):
        cx, cy, radius, r_lo, r_hi = self._centre_and_scale(view)
        if axis == "y":
            # a circle of constant radius
            rr = _mx_fraction(value, r_lo, r_hi) * radius
            return [(cx + rr * math.cos(2.0 * math.pi * s / 48.0),
                     cy - rr * math.sin(2.0 * math.pi * s / 48.0))
                    for s in range(49)]
        # a spoke of constant angle
        return [(cx, cy),
                (cx + radius * math.cos(value), cy - radius * math.sin(value))]

    def polar_scale(self, view, r_ticks):
        """The circular scale: radial rings at r_ticks and angular spokes.

        A polar plot's grid is not a box: it is concentric circles for the
        radius and spokes for the angle. The projection owns this because only
        it knows the geometry; Axes just asks for it and draws what comes back.
        Returns (rings, spokes, radial_labels, angle_labels).
        """
        cx, cy, radius, r_lo, r_hi = self._centre_and_scale(view)
        rings = []
        radial_labels = []
        for r in r_ticks:
            if r <= r_lo:
                continue
            rr = _mx_fraction(r, r_lo, r_hi) * radius
            ring = [(cx + rr * math.cos(2.0 * math.pi * s / 60.0),
                     cy - rr * math.sin(2.0 * math.pi * s / 60.0))
                    for s in range(61)]
            rings.append(ring)
            # label the ring at the top
            radial_labels.append((cx + 4.0, cy - rr, r))
        spokes = []
        angle_labels = []
        for k in range(8):
            angle = 2.0 * math.pi * k / 8.0
            ex = cx + radius * math.cos(angle)
            ey = cy - radius * math.sin(angle)
            spokes.append([(cx, cy), (ex, ey)])
            lx = cx + (radius + 12.0) * math.cos(angle)
            ly = cy - (radius + 12.0) * math.sin(angle)
            degrees = int(round(k * 45.0))
            angle_labels.append((lx, ly, degrees))
        return (rings, spokes, radial_labels, angle_labels)

    def clip_rect(self, view):
        # a circular region cannot be a rectangle clip; leave unclipped
        return None


@_mx_projection
class _mx_ThreeD(_mx_Projection):
    """A 3D projection: rotate the point into view space, then flatten it.

    Honestly a painter's algorithm, not a real renderer -- exactly what
    matplotlib's mplot3d is, and its documentation says as much. A point
    (x, y, z) is rotated by the elevation and azimuth angles, projected onto the
    plane, and returned with its view-space depth so the caller can sort
    polygons far-to-near. This is the whole 3D machinery: no z-buffer, so two
    surfaces that pierce each other render wrong along the intersection, because
    a polygon has one depth and cannot be partly in front and partly behind.
    One surface, and most scenes, are correct.

    depth being in the projection contract from the start is what lets this be
    a plain projection: the artists already hand back a depth, so nothing above
    changes.
    """

    NAME = "threed"
    DIMENSIONS = 3
    CARTESIAN_TICKS = False

    def _matrix(self, view):
        """Rotation for the current elevation and azimuth, as nine numbers."""
        elev, azim = view.angles
        e = math.radians(elev)
        a = math.radians(azim)
        ce, se = math.cos(e), math.sin(e)
        ca, sa = math.cos(a), math.sin(a)
        # azimuth about the vertical axis, then elevation about the horizontal
        return (ca, sa, 0.0,
                -se * sa, se * ca, ce,
                ce * sa, -ce * ca, se)

    def _bounds3(self, view):
        # data bounds in three axes; z bounds ride in view.zlimits
        x0, y0, x1, y1 = view.limits
        z0, z1 = view.zlimits
        return (x0, x1, y0, y1, z0, z1)

    def _project(self, point, view):
        x0, x1, y0, y1, z0, z1 = self._bounds3(view)
        x, y, z = point[0], point[1], (point[2] if len(point) > 2 else 0.0)
        # normalise each axis to [-0.5, 0.5] so the cube is centred at origin
        nx = _mx_fraction(x, x0, x1) - 0.5
        ny = _mx_fraction(y, y0, y1) - 0.5
        nz = _mx_fraction(z, z0, z1) - 0.5
        m = self._matrix(view)
        vx = m[0] * nx + m[1] * ny + m[2] * nz
        vy = m[3] * nx + m[4] * ny + m[5] * nz
        vz = m[6] * nx + m[7] * ny + m[8] * nz
        return vx, vy, vz

    def transform_point(self, point, view):
        vx, vy, vz = self._project(point, view)
        rx0, ry0, rx1, ry1 = view.rect
        cx = (rx0 + rx1) / 2.0
        cy = (ry0 + ry1) / 2.0
        scale = min(abs(rx1 - rx0), abs(ry1 - ry0)) * 0.75
        px = cx + vx * scale
        py = cy - vy * scale
        if not (_mx_finite(px) and _mx_finite(py) and _mx_finite(vz)):
            return (None, None, 0.0)
        # depth: larger vz is nearer the viewer; return it for sorting
        return (px, py, vz)

    def transform_points(self, points, view, organism=None):
        org = _mx_org(organism)
        org.stress(len(points) // 64 + 1)
        return [self.transform_point(p, view) for p in points]

    def transform_path(self, points, view, organism=None):
        org = _mx_org(organism)
        org.stress(len(points) // 64 + 1)
        return [self.transform_point(p, view) for p in points]

    def frame(self, view):
        # three back walls of the cube, drawn as the axes box
        corners = {}
        for name, pt in (("o", (0, 0, 0)), ("x", (1, 0, 0)),
                         ("y", (0, 1, 0)), ("z", (0, 0, 1)),
                         ("xy", (1, 1, 0)), ("xz", (1, 0, 1)),
                         ("yz", (0, 1, 1)), ("xyz", (1, 1, 1))):
            x0, x1, y0, y1, z0, z1 = self._bounds3(view)
            real = (x0 + pt[0] * (x1 - x0), y0 + pt[1] * (y1 - y0),
                    z0 + pt[2] * (z1 - z0))
            px, py, _d = self.transform_point(real, view)
            corners[name] = (px, py)
        # floor and two back walls
        outline = [corners["o"], corners["x"], corners["xy"], corners["y"],
                   corners["o"], corners["z"], corners["xz"], corners["x"]]
        return _mx_FrameSpec(outline, [])

    def clip_rect(self, view):
        return None
