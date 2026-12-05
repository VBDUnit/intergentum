# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Conservative coverage of world-space object bounds by cameras and scene lights."""
import math
from itertools import product

from ._lib import micro3d

_transform4 = micro3d.core.linalg._transform4
PAIR_LIMIT = 4096
LIGHT_LIMIT = 128
INSIDE = ('in frame', 'partially clipped')


def _turn(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _hull(points):
    """Convex outline of at most 20 clipped box vertices in normalized screen space."""
    points = sorted(set(points))
    if len(points) < 3:
        return points

    def chain(vertices):
        edge = []
        for vertex in vertices:
            while len(edge) >= 2 and _turn(edge[-2], edge[-1], vertex) <= 0:
                edge.pop()
            edge.append(vertex)
        return edge

    return chain(points)[:-1] + chain(reversed(points))[:-1]


def _hits_profile(points, circular):
    # The axis-aligned rejection for the rectangle has already run. For each
    # edge of the convex outline test the support of the image aperture. A disk
    # also has separating axes through the closest point of a polygon edge.
    hull = _hull(points)
    if len(hull) == 1:
        return not circular or math.hypot(*hull[0]) <= 1 + 1e-12
    origin_inside = len(hull) >= 3
    for i, a in enumerate(hull):
        b = hull[i - 1]
        dx, dy = a[0] - b[0], a[1] - b[1]
        side = dy * b[0] - dx * b[1]
        origin_inside &= side >= 0
        if circular:
            length = math.hypot(dx, dy)
            ux, uy = dx / length, dy / length
            along = max(0, min(length, -b[0] * ux - b[1] * uy))
            if math.hypot(b[0] + along * ux, b[1] + along * uy) <= 1 + 1e-12:
                return True
        elif side + abs(dx) + abs(dy) < -1e-12:
            return False
    return origin_inside if circular else True


def projected_box(box, view, projection, near, far, profile='rectangle', wide_angle=None):
    """Classify a world AABB. Positive depth follows local −Z; area is a bounds estimate."""
    corners = [_transform4(view, *p)[:3] for p in product(*zip(*box))]
    depths = [-p[2] for p in corners]
    lo, hi = min(depths), max(depths)
    if wide_angle is not None:
        # The excluded backward cone of a wide spot is convex. If every vertex
        # lies strictly inside it, so does the entire box, even for flat bounds.
        cosine = math.cos(wide_angle)
        outside = all(d < (cosine - 1e-14) * math.hypot(*p) for d, p in zip(depths, corners))
        return ('outside frame' if outside else 'in frame'), lo, hi, 0
    if projection is None:
        # Axes and world AABBs may each introduce roundoff at a grazing plane.
        scale = max(abs(v) for p in (*corners, *box) for v in p)
        tolerance = 16 * math.ulp(scale)
        state = ('behind emitting plane' if hi < -tolerance else
                 'touches emitting plane' if hi <= tolerance else 'in frame')
        return state, lo, hi, 0
    if hi <= 0 and near >= 0:
        return 'behind camera', lo, hi, 0
    if hi < near:
        return 'before near clip', lo, hi, 0
    if lo > far:
        return 'beyond far clip', lo, hi, 0
    clipped = [p for p, d in zip(corners, depths) if near <= d <= far]
    # The extrema of a projected convex box are at vertices. Clip its twelve edges
    # to positive depth before dividing by w, including boxes containing the camera.
    for i, a in enumerate(corners):
        for bit in (1, 2, 4):
            j = i ^ bit
            if j <= i:
                continue
            b = corners[j]
            for plane in (near, far):
                if min(depths[i], depths[j]) < plane < max(depths[i], depths[j]):
                    t = (plane-depths[i]) / (depths[j]-depths[i])
                    clipped.append(tuple(x + (y-x)*t for x, y in zip(a, b)))
    screen = [_transform4(projection, *p) for p in clipped]
    if any(p[3] <= 0 for p in screen):
        # A spot can straddle its apex. Retain ambiguous bounds, but still
        # reject a box proven outside a homogeneous side plane.
        for axis in (0, 1):
            for sign in (-1, 1):
                if all(sign * p[axis] > p[3] for p in screen):
                    return 'outside frame', lo, hi, 0
        return 'partially clipped', lo, hi, 0
    points = [(p[0] / p[3], p[1] / p[3]) for p in screen]
    xs, ys = zip(*points)
    left, right = min(xs), max(xs)
    bottom, top = min(ys), max(ys)
    if right < -1 or left > 1 or top < -1 or bottom > 1:
        return 'outside frame', lo, hi, 0
    circular = profile == 'circle'
    if circular:
        fits = all(math.hypot(x, y) <= 1 for x, y in points)
    else:
        fits = min(left, bottom) >= -1 and max(right, top) <= 1
    if not fits and not _hits_profile(points, circular):
        return 'outside frame', lo, hi, 0
    area = (min(1, right) - max(-1, left)) * (min(1, top) - max(-1, bottom)) / 4
    partial = lo < near or hi > far or not fits
    return 'partially clipped' if partial else 'in frame', lo, hi, area


def geometry_boxes(scene):
    budget = scene.h
    budget.stress()
    boxes = []
    for node in scene.iter_nodes():
        if getattr(node.payload, 'viewport_only', False):
            continue
        if micro3d.scene.entity.is_geometry(node.payload) or hasattr(node.payload, 'bounds_local'):
            budget.charge(512)  # Retained (node, world bounds), coordinates and list slot.
            boxes.append((node, scene.world_aabb(node, include_children=False)))
    return boxes


def projection_cost(budget, count):
    budget.stress()
    budget.stress_amount(count / 8)  # Eight corners and twelve clipped edges per bounding box.
    budget.charge(8192 if count else 0)  # One projection's reusable peak scratch space.


def dominant_support(node, box, boxes, up, budget):
    """Describe a lone broad horizontal bound when other geometry fits above it."""
    axis = max(range(3), key=lambda i: abs(up[i]))
    horizontal = [i for i in range(3) if i != axis]
    spans = [box[1][i] - box[0][i] for i in horizontal]
    short = min(spans)
    if short <= 0 or box[1][axis] - box[0][axis] > short * 1e-5:
        return False
    lower, upper = [math.inf, math.inf], [-math.inf, -math.inf]
    height = box[1][axis] if up[axis] > 0 else -box[0][axis]
    budget.stress_amount(len(boxes))
    for other, bounds in boxes:
        if other is node:
            continue
        if bounds is None:
            return False
        bottom = bounds[0][axis] if up[axis] > 0 else -bounds[1][axis]
        if bottom < height - short * 1e-5:
            return False
        for j, i in enumerate(horizontal):
            lower[j] = min(lower[j], bounds[0][i])
            upper[j] = max(upper[j], bounds[1][i])
    return all(span >= 2 * (hi - lo) for span, lo, hi in zip(spans, lower, upper))


def camera_coverage(boxes, camera, aspect, budget):
    """Return definite exclusions and candidates, preserving node identity."""
    lens = camera.payload
    if not lens.linear or getattr(lens, 'dof', False):
        return {}, boxes
    projection_cost(budget, len(boxes))
    budget.charge(32 * len(boxes))
    view, projection = micro3d.render.camera.camera_matrices(camera, aspect)
    excluded, candidates = {}, []
    for item in boxes:
        node, box = item
        state = projected_box(box, view, projection, lens.near, lens.far)[0] if box else None
        if state is None or state in INSIDE:
            candidates.append(item)
        else:
            excluded.setdefault(state, []).append(node.name)
    return excluded, candidates


def light_volume(node):
    """Projection and aperture from the emission model and the saved world transform."""
    lamp = node.payload
    if isinstance(lamp, micro3d.AreaLight):
        if lamp.two_sided or lamp.shape == 'sphere':
            return None
        radius, perspective, near = None, False, 0
    elif isinstance(lamp, micro3d.DirectionalLight):
        if not math.isfinite(lamp.beam_radius):
            return None
        radius, perspective, near = lamp.beam_radius, False, -math.inf
    elif isinstance(lamp, micro3d.SpotLight):
        radius, perspective, near = math.tan(lamp.cone_outer), True, 0
    else:
        return None

    # These emitters use normalized world -Z; inherited scale does not widen a spot.
    world = node.world_matrix()
    z = micro3d.Vec3(*world.transform_dir(0, 0, 1))
    if z.length() == 0:
        return None
    z = z.normalized()
    up = micro3d.Vec3(0, 1, 0) if abs(z.y) < 0.9 else micro3d.Vec3(1, 0, 0)
    x = up.cross(z).normalized()
    y = z.cross(x)
    origin = micro3d.Vec3(*world.transform_point(0, 0, 0))
    if isinstance(lamp, micro3d.AreaLight):
        # A nonuniformly scaled parent can shear a rotated panel. Account for
        # the full emitting surface along the renderer's actual emission axis.
        dx = z.dot(micro3d.Vec3(*world.transform_dir(1, 0, 0)))
        dy = z.dot(micro3d.Vec3(*world.transform_dir(0, 1, 0)))
        extent = (math.hypot(dx, dy) * lamp.radius if lamp.shape == 'disk' else
                  (abs(dx) * lamp.width + abs(dy) * lamp.height) / 2)
        origin = origin + z * extent
    view = tuple(v for axis in (x, y, z) for v in (axis.x, axis.y, axis.z, -axis.dot(origin))) + (0, 0, 0, 1)
    if perspective and lamp.cone_outer >= math.pi / 2:
        return view, None, near, math.inf, 'circle', lamp.cone_outer
    projection = None
    if radius is not None:
        # Keep small apertures in homogeneous w instead of dividing by their radius.
        projection = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0,
                      0, 0, -radius if perspective else 0, 0 if perspective else radius)
    return view, projection, near, math.inf, 'circle', None


def _linked(lamp, node, budget):
    ids = lamp.include if lamp.include is not None else lamp.exclude
    if ids is None:
        return True
    while node is not None:
        budget.stress()
        if node.id in ids:
            return lamp.include is not None
        node = node.parent
    return lamp.include is None


class LightCoverage:
    """One bounded scan shared across views of a render request."""

    def __init__(self, scene, budget):
        self.budget = budget
        budget.stress()
        self.lights = []
        self.truncated = False
        for node in scene.lights():
            if node.payload.enabled:
                volume = light_volume(node)
                if volume is not None:
                    if len(self.lights) == LIGHT_LIMIT:
                        self.truncated = True
                        break
                    budget.charge(1024)
                    self.lights.append((node, volume))
        self.remaining = PAIR_LIMIT

    def warnings(self, boxes):
        self.budget.stress()
        if not boxes or not self.lights:
            return []
        self.budget.charge(16384)  # Peak projection scratch and bounded diagnostic text.
        findings = {}
        reported = 0
        incomplete = self.truncated
        for node, volume in self.lights:
            covered = []
            missed = []
            targets = 0
            grazing = False
            for obj, box in boxes:
                if self.remaining == 0:
                    incomplete = True
                    break
                self.remaining -= 1
                self.budget.stress_amount(1)
                if not _linked(node.payload, obj, self.budget):
                    continue
                targets += 1
                if box is None:
                    incomplete = True
                    break
                state = projected_box(box, *volume)[0]
                grazing |= state == 'touches emitting plane'
                if state in INSIDE:
                    covered.append(obj.name)
                    if len(covered) == 2:
                        break
                elif len(missed) < 3:
                    missed.append(obj.name[:96])
            else:
                if targets == 0 or len(covered) == targets:
                    continue
                if covered:
                    detail = f'only {covered[0][:96]} of {targets} targets may receive direct light'
                elif isinstance(node.payload, micro3d.AreaLight):
                    detail = ('all target bounds are behind or touch the emitting plane' if grazing else
                              'all target bounds are behind the emitting plane')
                else:
                    detail = 'all target bounds are outside the beam'
                omitted = targets - len(covered) - len(missed)
                listed = ', '.join(missed)
                if omitted:
                    listed += f' (+{omitted} more)'
                detail += f' (excluded: {listed})'
                position = node.world_matrix().transform_point(0, 0, 0)
                findings.setdefault(detail, []).append((node.name[:96], position))
                reported += 1
            if self.remaining == 0 or reported == 8:
                incomplete |= node is not self.lights[-1][0]
                break
        messages = []
        for detail, sources in findings.items():
            names = ', '.join(name for name, _ in sources)
            colocated = len(sources) > 1 and len({point for _, point in sources}) == 1
            placement = ' (same world position)' if colocated else ''
            messages.append(f'{names}{placement}: {detail}.')
        if messages:
            messages.append('Check saved light positions and aim if this coverage is unintended.')
        if incomplete:
            messages.append('Light coverage check incomplete (bounds or diagnostic limit).')
        return messages
