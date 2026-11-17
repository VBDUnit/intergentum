# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Bounded readback inspection, before labels and other postprocessing.

Samples are evidence of suspicion, never proof that an image is correct. Confirmation uses
one scanline render under the caller's active creature, not a new render process/budget.
"""
import math

from ..core.errors import GpuLostError
from ..core.colorspace import linear_to_srgb8

# Two 8-bit code steps allow readback/rounding noise; this is not a brightness quality score.
COLOR_TOLERANCE = 2
GRID = 5
# Per sample: coordinate tuple, RGBA tuple and floats, depth and coverage, collection pointers.
# Conservative accounting before allocating those Python objects (not just their packed bytes).
SAMPLE_BYTES = 512


def sample_points(width, height):
    """Stratified 5×5 grid, ±1/8 of a cell reproducible jitter; fewer cells for tiny images."""
    nx, ny = min(GRID, width), min(GRID, height)
    for row in range(ny):
        for col in range(nx):
            jx = ((row * 7 + col * 11) % 9 - 4) / 32.0
            jy = ((row * 13 + col * 5 + 3) % 9 - 4) / 32.0
            yield (min(width - 1, int((col + 0.5 + jx) * width / nx)),
                   min(height - 1, int((row + 0.5 + jy) * height / ny)))


class FrameCheck:
    __slots__ = ('size', 'colors', 'covered', 'reason')

    def differs(self, other):
        """Confirm a suspicious sample against software, with the same camera/grid before post."""
        if self.size != other.size:
            # A postprocessor changed the grid: no claim of a confirmed device fault.
            return False
        return any(a != b or max(abs(x - y) for x, y in zip(c[:3], d[:3])) > COLOR_TOLERANCE
                   for a, b, c, d in zip(self.covered, other.covered, self.colors, other.colors))


def inspect_frame(fb, h, original=False, geometry=True):
    """Sample raw color and visibility; never scan the whole frame or allocate its copy.

    `original` selects color~0 retained by the common post pipeline when it overwrites color.
    An empty scene is valid. Uniformity, or black covered geometry on a nonblack background,
    warrants confirmation, not a device-failure diagnosis. Small geometry can miss the grid.
    """
    h.stress()
    w, ht = fb.width, fb.height
    n = w * ht
    count = min(GRID, w) * min(GRID, ht)
    h.charge(count * SAMPLE_BYTES)
    h.stress_amount(count / 256.0)
    color = fb.planes.get('color~0', fb.color) if original else fb.color
    coverage = fb.planes.get('coverage~0', fb.planes.get('coverage')) if original else fb.planes.get('coverage')
    depth = fb.planes.get('depth~0', fb.depth) if original else fb.depth
    if len(color) != 4 * n or len(depth) != n or (coverage is not None and len(coverage) != n):
        raise GpuLostError('native readback: invalid color/depth/coverage buffer size')
    result = FrameCheck()
    result.size = (w, ht)
    result.colors, result.covered = [], []
    for x, y in sample_points(w, ht):
        i = y * w + x
        rgba = tuple(color[4 * i + c] for c in range(4))
        dep = depth[i]
        if not all(math.isfinite(c) for c in rgba) or math.isnan(dep):
            raise GpuLostError('native readback: nonfinite sampled color or invalid depth')
        cov = coverage[i] if coverage is not None else float(math.isfinite(dep))
        if not math.isfinite(cov) or not 0 <= cov <= 1:
            raise GpuLostError('native readback: invalid sampled coverage')
        # Compare actual display codes, as Framebuffer.to_bgra8 does. A tolerance of 2/255
        # in linear light would hide visibly different dark pixels after the sRGB transfer.
        result.colors.append(tuple(linear_to_srgb8(c) for c in rgba[:3]))
        result.covered.append(cov > 0)
    result.reason = ''
    if geometry:
        colors = result.colors
        uniform = all(max(abs(a - b) for a, b in zip(c[:3], colors[0][:3])) <= COLOR_TOLERANCE for c in colors)
        hits = [c for c, hit in zip(colors, result.covered) if hit]
        black = bool(hits) and all(max(abs(c) for c in rgba[:3]) <= COLOR_TOLERANCE for rgba in hits)
        if uniform or black:
            result.reason = 'uniform readback' if uniform else 'black sampled geometry'
    return result


class SuspiciousFrame(Exception):
    """Internal request for one bounded scanline confirmation; not a device-failure diagnosis."""
    def __init__(self, check):
        super().__init__(check.reason)
        self.check = check
