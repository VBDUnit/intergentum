# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""CAD-операции над деталями .m3d и вывод эскиза в SVG."""
from contextlib import contextmanager
from itertools import islice
import math

from kernel.multimodal import EXECUTION_POOL_ONLY, Converter, EffectorInputError, Field
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.graphics3d import formats
from modules.graphics3d.effectors.common import (CODEC_COST, CODEC_DURATION, Micro3dSession, body, find_node,
                                                 limits, multiplier_field)
from modules.graphics3d.lib import micro3d, micro3d_masks as masks
from modules.graphics3d.lib.micro3d.cad.contours import build_contours
from modules.graphics3d.lib.micro3d.cad.datums import WorkPlane
from modules.graphics3d.lib.micro3d.geom.curve import Circle, Ellipse, Line
from modules.graphics3d.lib.micro3d.cad.features import EXCEPT, ONLY
from modules.graphics3d.lib.micro3d.cad.sketch2d import mirror
from modules.graphics3d.lib.micro3d.cad.sketch_diag import sketch_report, sketch_svg
from modules.graphics3d.limits import CAD_ITEMS, CAD_NESTING, MAX_LENGTH

SVG_HINT = 'image/svg+xml'


def _part(scene, container, name):
    node = find_node(scene, container, name)
    if not isinstance(node.payload, micro3d.CADBody):
        raise EffectorInputError(f'{node.name!r} is not a CAD part')
    return node


@contextmanager
def _face_feedback(model):
    """Match the library's ordinal face listing to tags accepted by these tools."""
    try:
        yield
    except micro3d.UnsupportedError as error:
        if model is None or error.code not in ('SELECTOR_EMPTY', 'SELECTOR_AMBIGUOUS'):
            raise
        tagged = []
        faces = (face for face in model.brep.faces() if face.surface is not None)
        for index, face in enumerate(islice(faces, 12)):
            tags = sorted(model.tags.get(id(face), ()))
            if tags:
                tagged.append(f'#{index}: face={tags[0]!r}')
        hint = error.hint or ''
        if tagged:
            hint += '\nCAD tags by inventory index (viewport labels are separate): ' + '; '.join(tagged)
        raise EffectorInputError(f'{error}\n{hint}') from error


def _number(value, label, *, positive=False):
    if (type(value) not in (int, float) or not -MAX_LENGTH <= value <= MAX_LENGTH
            or (positive and value <= 0)):
        condition = f'greater than 0 and at most {MAX_LENGTH:g}' if positive else f'within ±{MAX_LENGTH:g}'
        raise EffectorInputError(f'{label}: a number {condition}')
    return float(value)


def _point(value, label, size=2):
    if not isinstance(value, (list, tuple)) or len(value) != size:
        raise EffectorInputError(f'{label}: expected {size} coordinates')
    return tuple(_number(component, label) for component in value)


def _keys(spec, required, optional, label):
    missing = set(required) - spec.keys()
    unknown = spec.keys() - set(required) - set(optional)
    if missing or unknown:
        raise EffectorInputError(f'{label}: missing {sorted(missing)}; unexpected {sorted(unknown)}')


def _face(value, depth=0):
    if isinstance(value, str) and value.strip():
        return micro3d.faces(name=value.strip())
    if not isinstance(value, dict) or not value:
        raise EffectorInputError('face: give a face tag or a YAML mapping of selection criteria')
    if depth >= CAD_NESTING:
        raise EffectorInputError('face: the selection is nested too deeply')
    criteria = {}
    for key, criterion in value.items():
        if key in ('and', 'or'):
            continue
        if key in ('normal', 'contains'):
            criterion = _point(criterion, key, 3)
        elif key == 'radius':
            criterion = _number(criterion, key, positive=True)
        elif key in ('at_max', 'at_min'):
            if criterion not in ('x', 'y', 'z'):
                raise EffectorInputError(f'face: {key} takes one axis x, y or z. Example: {key}: z')
        elif key == 'surface' and criterion in ('plane', 'cylinder', 'cone', 'sphere'):
            pass
        elif key == 'name' and isinstance(criterion, str) and criterion.strip():
            pass
        else:
            raise EffectorInputError(f'face: invalid criterion {key!r}')
        criteria[key] = criterion
    if not criteria:
        raise EffectorInputError('face: give at least one selection criterion')
    query = micro3d.faces(**criteria)
    if 'and' in value:
        query = query & _face(value['and'], depth + 1)
    if 'or' in value:
        query = query | _face(value['or'], depth + 1)
    return query


def _bounded_items(items, label):
    if not isinstance(items, (list, tuple)) or not 1 <= len(items) <= CAD_ITEMS:
        raise EffectorInputError(f'{label}: expected 1–{CAD_ITEMS} items')
    return items


def _reserve(count, remaining):
    if not 0 < count <= remaining:
        raise EffectorInputError(f'entities: keep the expanded sketch within {CAD_ITEMS} entities')


def _count(spec, key, minimum=1):
    value = spec[key]
    if type(value) is not int or not minimum <= value <= CAD_ITEMS:
        raise EffectorInputError(f'{key}: a whole number from {minimum} to {CAD_ITEMS}')
    return value


def _arc(spec):
    if 'center' in spec:
        _keys(spec, ('center', 'radius', 'start', 'end'), (), 'arc')
        center = _point(spec['center'], 'center')
        radius = _number(spec['radius'], 'radius', positive=True)
        start, end = (_number(spec[key], key) for key in ('start', 'end'))
        if not 0 < abs(end - start) < 360:
            raise EffectorInputError('arc: the angular span must be below 360 degrees and nonzero; use circle for a full turn')
        return micro3d.Arc2.from_center(center, radius, start, end)
    _keys(spec, ('a', 'b', 'c'), (), 'arc')
    return micro3d.Arc2.three_points(*(_point(spec[key], key) for key in ('a', 'b', 'c')))


def _polygon(spec, kind, remaining, h):
    if kind == 'polygon' and 'points' not in spec:
        _keys(spec, ('center', 'sides', 'radius'), ('start',), 'polygon')
        sides = _count(spec, 'sides', 3)
        _reserve(sides, remaining)
        return micro3d.polygon(*_point(spec['center'], 'center'), sides,
                               _number(spec['radius'], 'radius', positive=True),
                               _number(spec.get('start', 0), 'start'), h=h)
    _keys(spec, ('points',), ('closed',) if kind == 'polyline' else (), kind)
    closed = spec.get('closed', kind == 'polygon')
    if type(closed) is not bool:
        raise EffectorInputError('closed: expected true or false')
    points = [_point(point, 'points') for point in _bounded_items(spec['points'], 'points')]
    if closed and points[0] != points[-1]:
        points.append(points[0])
    if len(points) < (4 if closed else 2):
        raise EffectorInputError(f'{kind}: expected {"at least three vertices" if closed else "at least two points"}')
    _reserve(len(points) - 1, remaining)
    return [micro3d.Seg2(a, b) for a, b in zip(points, points[1:])]


def _pattern(kind, spec, remaining, depth, h):
    if kind == 'linear_array':
        _keys(spec, ('entities', 'step', 'count'), (), kind)
        step = _point(spec['step'], 'step')
        count = _count(spec, 'count')
        sub = _entities(spec['entities'], remaining // count, depth + 1, h)
        return micro3d.linear_array(sub, *step, count, h=h)
    if kind == 'polar_array':
        _keys(spec, ('entities', 'center', 'count'), ('angle',), kind)
        center = _point(spec['center'], 'center')
        count = _count(spec, 'count')
        angle = _number(spec.get('angle', 360), 'angle')
        sub = _entities(spec['entities'], remaining // count, depth + 1, h)
        return micro3d.polar_array(sub, *center, count, angle_deg=angle, h=h)
    _keys(spec, ('entities',), ('axis', 'at'), kind)
    axis = spec.get('axis', 'x')
    if axis not in ('x', 'y'):
        raise EffectorInputError('mirror axis: expected x or y')
    sub = _entities(spec['entities'], remaining, depth + 1, h)
    h.stress_amount(len(sub))
    h.charge(256 * len(sub))
    return mirror(sub, axis=axis, at=_number(spec.get('at', 0), 'at'))


def _entity(kind, spec, remaining, depth, h):
    if kind == 'line':
        _keys(spec, ('a', 'b'), (), kind)
        return [micro3d.Seg2(_point(spec['a'], 'a'), _point(spec['b'], 'b'))]
    if kind == 'arc':
        return [_arc(spec)]
    if kind == 'circle':
        _keys(spec, ('center', 'radius'), (), kind)
        return [micro3d.Circle2(_point(spec['center'], 'center'), _number(spec['radius'], 'radius', positive=True))]
    if kind == 'rect':
        _keys(spec, ('center', 'width', 'height'), (), kind)
        _reserve(4, remaining)
        return micro3d.rect(*_point(spec['center'], 'center'),
                            _number(spec['width'], 'width', positive=True),
                            _number(spec['height'], 'height', positive=True))
    if kind in ('polyline', 'polygon'):
        return _polygon(spec, kind, remaining, h)
    if kind == 'slot':
        _keys(spec, ('a', 'b', 'width'), (), kind)
        _reserve(4, remaining)
        return micro3d.slot(*_point(spec['a'], 'a'), *_point(spec['b'], 'b'),
                            _number(spec['width'], 'width', positive=True))
    if kind in ('linear_array', 'polar_array', 'mirror'):
        return _pattern(kind, spec, remaining, depth, h)
    raise EffectorInputError(f'entities: unknown type {kind!r}')


def _entities(items, remaining, depth, h):
    items = _bounded_items(items, 'entities')
    if depth >= CAD_NESTING:
        raise EffectorInputError('entities: the patterns are nested too deeply')
    out = []
    for item in items:
        h.stress()
        available = remaining - len(out)
        _reserve(1, available)
        if not isinstance(item, dict):
            raise EffectorInputError('entities: each item needs a type and its parameters')
        spec = dict(item)
        kind = spec.pop('type', None)
        construction = spec.pop('construction', False)
        if type(construction) is not bool:
            raise EffectorInputError('construction: expected true or false')
        made = _entity(kind, spec, available, depth, h)
        if construction:
            for entity in made:
                entity.construction = True
        out.extend(made)
    return out


def _sketch(part, name, h):
    model = part.body(h=h)
    sketch = model.sketches.get(name) if model is not None else None
    if sketch is None:
        raise EffectorInputError(f'sketch {name!r} not found')
    return sketch


def _sketch_text(part, sketch, report):
    ordinary = sum(not entity['construction'] for entity in report['entities'])
    lines = [f'{part.name}: sketch {sketch.name!r} on {report["plane"]}, '
             f'{ordinary} contour entities and {len(report["entities"]) - ordinary} construction entities',
             f'joints: {len(report["joints"])}; gaps: {len(report["gaps"])}; '
             f'intersections: {len(report["intersections"])}']
    if report['frame']:
        frame = report['frame']
        lines.append(f'origin {frame["origin"]}; u {frame["xdir"]}; v {frame["ydir"]}; normal {frame["normal"]}')
    for gap in report['gaps'][:8]:
        distance = f', nearest open end {gap["gap"]:.6g} units away' if gap['gap'] is not None else ''
        lines.append(f'open {gap["end"]} of entity {gap["entity"]} at {gap["point"]}{distance}')
    for index, contour in enumerate(item for item in report['contours'] if not item['is_hole']):
        lines.append(f'contour {index}: area {contour["area"]:.6g}, holes {contour["holes"]}, '
                     f'material area {contour["material_area"]:.6g}, nesting depth {contour["depth"]}')
    lines.extend(item['message'] for item in report['diagnostics'])
    return '\n'.join(lines)


def step_cad_sketch(scene, cont, step):
    part = _part(scene, cont, step['part'])
    name = step['name']
    with scene.edit():
        h = scene.h
        model = part.payload.body(h=h)
        if model is not None and name in model.sketches:
            raise EffectorInputError(f'sketch {name!r} already exists in {part.name!r}')
        h.charge(CAD_ITEMS * 256)
        entities = _entities(step['entities'], CAD_ITEMS, 0, h)
        face = _face(step['face']) if 'face' in step else None
        tolerance = _number(step['tolerance'], 'tolerance', positive=True)
        feature = micro3d.SketchFeature(name, plane=step.get('plane'), face=face, entities=entities,
                                        tol_sketch=tolerance)
        with _face_feedback(model):
            part.payload.apply_feature(feature, h=h)
        sketch = _sketch(part.payload, name, h)
        report = sketch_report(sketch, h=h)
    return _sketch_text(part, sketch, report)


def _selector(sketch, step, h):
    selection, indices = step['contours']
    if selection == 'all':
        return None
    count = len(build_contours(sketch, h=h))
    if any(index >= count for index in indices):
        raise EffectorInputError(f'contours: the sketch has {count} outer contours')
    selector = ONLY if selection == 'only' else EXCEPT
    return selector(*indices)


def step_cad_extrude(scene, cont, step):
    part = _part(scene, cont, step['part'])
    with scene.edit():
        h = scene.h
        sketch = _sketch(part.payload, step['sketch'], h)
        contour_selector = _selector(sketch, step, h)
        feature = micro3d.Extrude(depth=step.get('depth'), mode=step['mode'], sketch=sketch.name,
                                  contours=contour_selector, direction=step['direction'], name=step.get('name'),
                                  through=step['through'])
        try:
            part.payload.apply_feature(feature, h=h)
        except micro3d.UnsupportedError as error:
            if feature.mode != 'CUT' or error.code != 'EXTRUDE_BOOLEAN_REFUSED':
                raise
            placement = ('With the sketch and direction fixed, changing depth moves only the far end of the cutter. '
                         'If its entry face coincides with a body face, check the sketch plane and whether '
                         'the cut enters the part.')
            hint = f'{error.hint}\n{placement}' if error.hint else placement
            raise micro3d.UnsupportedError(str(error), code=error.code, hint=hint) from error
    return f'{part.name}: {feature.mode} extrusion {feature.name or "extrude"!r} from sketch {sketch.name!r}'


def _face_text(model, selector, part_name, h):
    if model is None:
        raise EffectorInputError(f'{part_name!r}: empty CAD part')
    face = model.resolve_face(selector)
    plane = WorkPlane.from_face('drill', face)
    axes = plane.xdir, plane.ydir()
    tags = ', '.join(sorted(model.tags.get(id(face), ())))
    lines = [f'{part_name} face {tags} (part-local coordinates, scene units)',
             f'O={tuple(plane.origin)} U={tuple(axes[0])} V={tuple(axes[1])} N={tuple(plane.normal)}']
    points = []
    for ce in face.outer_loop().coedges:
        h.stress_amount(1)
        edge = ce.edge
        points.extend((edge.v_start.point, edge.v_end.point))
        curve = edge.curve
        if isinstance(curve, Line):
            continue
        if isinstance(curve, Circle):
            a = b = curve.radius
        elif isinstance(curve, Ellipse):
            a, b = curve.semi_u, curve.semi_v
        else:
            return '\n'.join(lines + ['UV bounds unavailable for this edge curve'])
        lo, hi = sorted((edge.t0, edge.t1))
        for axis in axes:
            angle = math.atan2(b * axis.dot(curve.v_dir), a * axis.dot(curve.u_dir))
            for extremum in (angle, angle + math.pi):
                t = lo + (extremum - lo) % math.tau
                if t <= hi:
                    points.append(curve.point(t))
    for label, axis in zip(('u', 'v'), axes):
        values = [(p - plane.origin).dot(axis) for p in points]
        lines.append(f'{label} range [{min(values):.9g}, {max(values):.9g}]')
    return '\n'.join(lines)


def cad_face_text(scene, cont, name, selector):
    part = _part(scene, cont, name)
    try:
        model = part.payload.body(h=scene.h)
        with _face_feedback(model):
            return _face_text(model, _face(selector), name, scene.h)
    except micro3d.UnsupportedError as error:
        raise EffectorInputError(f'{error}\n{error.hint}' if error.hint else str(error)) from error


def step_cad_hole(scene, cont, step):
    part = _part(scene, cont, step['part'])
    with scene.edit():
        h = scene.h
        face = _face(step['face'])
        points = [_point(point, 'points') for point in _bounded_items(step['points'], 'points')]
        depth = step.get('depth')
        feature = micro3d.Hole(face, points, step['diameter'], depth=depth, through=depth is None,
                                countersink=step.get('countersink'), counterbore=step.get('counterbore'),
                                name=step.get('name'))
        model = part.payload.body(h=h)
        try:
            with _face_feedback(model):
                part.payload.apply_feature(feature, h=h)
        except micro3d.UnsupportedError as error:
            if error.code != 'HOLE_POINT_OUTSIDE':
                raise
            frame = _face_text(model, face, part.name, h)
            raise micro3d.UnsupportedError(f'{error}\n{frame}', code=error.code, hint=error.hint) from error
    return f'{part.name}: drilled {len(points)} {"through" if depth is None else "blind"} holes ({feature.name or "hole"})'


CAD_STEPS = {'cad_sketch': step_cad_sketch, 'cad_extrude': step_cad_extrude, 'cad_hole': step_cad_hole}


class SketchSvgSession(Micro3dSession):
    async def run(self, input, parameters, caught):
        scene = micro3d.decode_m3d(await body(input), limits=limits(parameters)).scene
        part = _part(scene, masks.container(scene, create=False), parameters['part'])
        with scene.edit():
            h = scene.h
            sketch = _sketch(part.payload, parameters['name'], h)
            report = sketch_report(sketch, h=h)
            svg = sketch_svg(sketch, report=report, h=h)
        return DetachedBinaryChunk(svg.encode('utf-8'), type_hint=SVG_HINT, extension='svg')


def sketch_svg_effector(settings):
    return Converter(name='converter_model_sketch_svg', session=SketchSvgSession, execution=EXECUTION_POOL_ONLY,
                     pairs=((formats.M3D.hint, SVG_HINT),), routable=False, lossy=True,
                     parameters=(Field('part', 'str'), Field('name', 'str'),
                                 multiplier_field(settings.limits.multiplier)),
                     cost=CODEC_COST, max_duration=CODEC_DURATION)
