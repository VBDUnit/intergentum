# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Camera-space inspection for the optional analyze_model camera argument."""
from collections import Counter
import math

from modules.graphics3d.lib import micro3d
from modules.graphics3d.lib import micro3d_masks as masks
from modules.graphics3d.lib.micro3d_masks.visibility import (
    geometry_boxes, projected_box, projection_cost, LightCoverage,
)
from modules.graphics3d.lib.micro3d.render.camera import camera_matrices
from modules.graphics3d.lib.micro3d.render.display import resolve_exposure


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
        if getattr(lens, 'dof', False):
            lines.append('Depth of field: bounds below describe the central ray projection only.')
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
    targets = [(node, box) for node, box in boxes if node.name == subject] if subject else boxes
    if targets:
        lines.extend(LightCoverage(scene, budget).warnings(targets))
    return lines
