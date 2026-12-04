# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Camera-space inspection for the optional analyze_model camera argument."""
from collections import Counter
from itertools import product
import math

from modules.graphics3d.lib import micro3d
from modules.graphics3d.lib import micro3d_masks as masks
from modules.graphics3d.lib.micro3d.core.linalg import _transform4
from modules.graphics3d.lib.micro3d.render.camera import camera_matrices
from modules.graphics3d.lib.micro3d.render.display import resolve_exposure
from modules.graphics3d.lib.micro3d.scene.entity import is_geometry


def projected_box(box, view, projection, near, far):
    corners = [_transform4(view, *p)[:3] for p in product(*zip(*box))]
    depths = [-p[2] for p in corners]
    lo, hi = min(depths), max(depths)
    if hi <= 0:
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
    xs = [p[0]/p[3] for p in screen]
    ys = [p[1]/p[3] for p in screen]
    left, right = min(xs), max(xs)
    bottom, top = min(ys), max(ys)
    if right < -1 or left > 1 or top < -1 or bottom > 1:
        return 'outside frame', lo, hi, 0
    area = (min(1, right)-max(-1, left)) * (min(1, top)-max(-1, bottom)) / 4
    partial = lo < near or hi > far or min(left, bottom) < -1 or max(right, top) > 1
    return 'partially clipped' if partial else 'in frame', lo, hi, area


def geometry_boxes(scene):
    budget = scene.h
    budget.stress()
    boxes = []
    for node in scene.iter_nodes():
        if getattr(node.payload, 'viewport_only', False):
            continue
        if is_geometry(node.payload) or hasattr(node.payload, 'bounds_local'):
            budget.charge(512)  # Retained (node, world bounds), coordinates and list slot.
            boxes.append((node, scene.world_aabb(node, include_children=False)))
    return boxes


def projection_cost(budget, count):
    budget.stress()
    budget.stress_amount(count / 8)  # Eight corners and twelve clipped edges per bounding box.
    budget.charge(8192 if count else 0)  # One projection's reusable peak scratch space.


def excluded_objects(boxes, camera, aspect, budget):
    lens = camera.payload
    groups = {}
    if not lens.linear or getattr(lens, 'dof', False):
        return groups
    projection_cost(budget, len(boxes))
    budget.charge(16 * len(boxes))  # Grouped references to excluded object names.
    view, projection = camera_matrices(camera, aspect)
    for node, box in boxes:
        if box is None:
            continue
        reason, _, _, _ = projected_box(box, view, projection, lens.near, lens.far)
        if reason in ('behind camera', 'before near clip', 'beyond far clip', 'outside frame'):
            groups.setdefault(reason, []).append(node.name)
    return groups


def lamp_description(node, unit, target):
    lamp = node.payload
    world = node.world_matrix()
    direction = world.transform_dir(0, 0, -1)
    norm = math.hypot(*direction)
    axis = tuple(v/norm for v in direction) if norm else (0, 0, 0)
    if isinstance(lamp, micro3d.SkyLight):
        return (f'{node.name}: sky, strength {lamp.environment.strength:g}' if lamp.environment is not None
                else f'{node.name}: sky, uses scene environment')
    data = masks.blender.LightData.from_lib(lamp, unit)
    power = data.energy
    if data.type == 'SUN':
        return (f'{node.name}: SUN {power:.4g} W/m², render-world direction {tuple(round(v,3) for v in axis)}, '
                f'angular diameter {math.degrees(data.angle):.3g}°')
    parts = [f'{node.name}: {data.type} {power:.4g} W']
    sphere = data.type == 'AREA' and lamp.shape == 'sphere'
    extent = 0.0
    if sphere:
        extent = lamp.radius * unit * max(math.hypot(*world.transform_dir(*v)) for v in ((1,0,0),(0,1,0),(0,0,1)))
        parts.append(f'sphere, local radius {lamp.radius*unit:g} m')
    elif data.type == 'AREA':
        width = data.size * unit * math.hypot(*world.transform_dir(1, 0, 0))
        side = data.size_y if data.shape == 'RECTANGLE' else data.size
        height = side * unit * math.hypot(*world.transform_dir(0, 1, 0))
        extent = max(width, height) / 2
        parts.append(f'{data.shape} {width:.4g} × {height:.4g} m')
    if target is not None:
        delta = tuple(t-o for t, o in zip(target, world.transform_point(0, 0, 0)))
        distance = math.hypot(*delta)
        metres = distance * unit
        parts.append(f'{metres:.4g} m to subject centre')
        if distance and not sphere and data.type in ('SPOT', 'AREA'):
            cosine = sum(v*d for v, d in zip(axis, delta)) / distance
            angle = math.degrees(math.acos(max(-1, min(1, cosine))))
            parts.append(f'{angle:.3g}° off axis')
            if data.type == 'SPOT':
                half_angle = math.degrees(data.spot_size)/2
                parts.append(f'half-cone {half_angle:.3g}°; centre {"inside" if angle <= half_angle else "outside"}')
            elif cosine < 0 and not lamp.two_sided:
                parts.append('centre behind emitting face')
        # A scale-aware order-of-magnitude screen, not an irradiance estimator for near-field panels.
        if max(metres, extent) > 0 and power > 4000 * max(metres, extent)**2:
            parts.append('high power for this distance and source size; check lamp units and a shaded frame')
    return ', '.join(parts)


def camera_report(scene, requested, subject, width, height):
    budget = scene.h
    budget.stress()
    cameras = scene.cameras()
    camera = next((node for node in cameras if node.name == requested), None)
    if camera is None and requested.casefold() == 'active':
        camera = scene.active_camera()
    if camera is None:
        return [f'Camera {requested!r} unavailable. Scene cameras: ' +
                (', '.join(c.name for c in cameras[:16]) or 'none')]
    lens = camera.payload
    lines = [f'camera {camera.name}, {width}×{height}, clip {lens.near:g}…{lens.far:g} scene units']
    boxes = geometry_boxes(scene)
    target = None
    if lens.linear:
        view, projection = camera_matrices(camera, width/height)
        projection_cost(budget, len(boxes))
        rows = []
        for node, box in boxes:
            if box is None:
                continue
            state, lo, hi, area = projected_box(box, view, projection, lens.near, lens.far)
            budget.charge(512 + 4 * len(node.name))  # Row, formatted label and sorting workspace.
            desc = f'{node.name}: {state}, depth {lo:.4g}…{hi:.4g}, projected bounds {area:.1%}'
            rows.append((lo, hi, state, desc))
            if node.name == subject:
                lines.append('subject ' + desc)
        if rows:
            lines.append('geometry: ' + ', '.join(f'{key} {n}' for key,n in sorted(Counter(r[2] for r in rows).items())))
            lines += [r[3] for r in sorted(rows)[:5]]
            lines.extend(row[3] for row in sorted(rows)[5:] if row[2] not in ('in frame', 'partially clipped'))
            lines.append('farthest extent: ' + max(rows, key=lambda r:r[1])[3])
        else:
            lines.append('No geometric bodies in this scene.')
        lines.append('Bounds estimate only. For visible pixels use the same camera in get_viewport_screenshot '
                     f'with level=OBJECT, markup=true, resolution_x={width}, resolution_y={height}; '
                     'read the object pixel count at the reported resolution.')
    else:
        lines.append('Nonlinear lens: inspect OBJECT markup for visibility.')
    if subject:
        target = next((tuple((a+b)/2 for a,b in zip(*box)) for node,box in boxes if box and node.name == subject), None)
    ev = lens.ev100()
    gain = resolve_exposure(ev100=ev)
    lines.append(f'camera EV100 {ev if ev is not None else "unset"}, linear exposure ×{gain:.4g}; '
                 f'{"auto" if scene.auto_exposure else "manual"} exposure, compensation {scene.exposure_compensation:+g} stops.')
    if gain < 1/64 or gain > 64:
        lines.append('Exposure differs by over six stops from unit gain. Check the displayed subject.')
    env = scene.environment
    lines.append(f'world strength {env.strength:g}' if env else 'world: renderer default')
    lights = [node for node in scene.lights() if node.payload.enabled]
    lines.append(f'enabled lamps: {len(lights)}')
    for node in lights[:20]:
        lines.append(lamp_description(node, scene.unit, target))
    if len(lights) > 20:
        lines.append(f'{len(lights)-20} more enabled lamps')
    return lines
