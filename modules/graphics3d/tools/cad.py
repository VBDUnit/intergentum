# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Параметрическое моделирование через штатный эффектор правок (арх §7.3)."""
from kernel.tools import ToolArgument
from modules.graphics3d import state
from modules.graphics3d.limits import CAD_ITEMS, CAD_SPEC_CHARS, MAX_LENGTH
from modules.graphics3d.tools.common import choice, descriptor, effector, named, editing, vector
from modules.graphics3d.tools.mesh import SCENE_HELP, apply_steps

CAD_TIMEOUT = 600  # APPENDIX_tool_timeouts, graphics3d
CREATE_PART = {
    'ru': 'Создать пустое CAD-тело с базовыми плоскостями XY, XZ и YZ. '
          'Возвращает имя тела и новую версию сцены.',
    'en': 'Create an empty CAD part with the XY, XZ, and YZ base planes. '
          'Returns the part name and a new version of the scene.',
}
SKETCH = {
    'ru': 'Добавить эскиз в CAD-тело на плоскости или плоской грани. Возвращает отчёт контуров, SVG и новую сцену.',
    'en': 'Add a sketch to a CAD part on a plane or planar face. Returns a contour report, SVG and a new scene.',
}
EXTRUDE = {
    'ru': 'Выдавить замкнутые контуры по нормали эскиза. NEW заменяет геометрию детали, ADD добавляет материал, '
          'CUT вырезает, в том числе насквозь от плоской грани. Булева ветка может отказать на совпадающих гранях.',
    'en': 'Extrude closed contours along the sketch normal. NEW replaces part geometry, ADD adds material, '
          'CUT removes it, optionally through the part from a planar face. Booleans can refuse coincident faces.',
}
HOLE = {
    'ru': 'Просверлить группу отверстий на плоской грани. Точки u v от центра грани в её локальной рамке. '
          'Базис выбранной грани показывает get_object_info(face=…). Без depth отверстия сквозные. При сверлении на выбранной грани можно сделать цековку или потай '
          'с полным углом конуса 90°. Для готового отверстия нужна фаска его кромки.',
    'en': 'Drill a group of holes on a planar face. Points u v are relative to the face center in its local frame. '
          'Use get_object_info with face to read its frame. Omit depth for through holes. During drilling, optionally add a counterbore or a countersink with a '
          '90-degree included cone angle at the selected entrance. Use an edge chamfer on an existing rim.',
}
FACE = {
    'ru': 'Тег грани или YAML-словарь: name, normal, at_max/at_min (x/y/z), surface, radius, contains, and, or. '
          'Координаты в системе CAD-тела.',
    'en': 'Face tag or YAML mapping: name, normal, at_max/at_min (x/y/z), surface, radius, contains, and, or. '
          'Coordinates are in the CAD part frame.',
}
ENTITIES = {
    'ru': 'YAML-список элементов с полем type. line: a,b. arc: a,b,c либо center,radius,start,end в градусах. '
          'circle: center,radius. rect: center,width,height. polygon: points либо center,sides,radius. '
          'polyline: points,closed. slot: a,b,width. linear_array: entities,count,step. polar_array: '
          'entities,center,count,angle. mirror: entities,axis,at. construction: true — вспомогательная геометрия.',
    'en': 'YAML list of entities with type. line: a,b. arc: a,b,c or center,radius,start,end in degrees. '
          'circle: center,radius. rect: center,width,height. polygon: points or center,sides,radius. '
          'polyline: points,closed. slot: a,b,width. linear_array: entities,count,step. polar_array: '
          'entities,center,count,angle. mirror: entities,axis,at. construction: true excludes geometry from contours.',
}


def _required(value, key):
    if not value.strip():
        raise ValueError(f'{key}: give a name')
    return value.strip()


def _yaml(value, key, kind):
    if len(value) > CAD_SPEC_CHARS:
        raise ValueError(f'{key}: expected at most {CAD_SPEC_CHARS} characters')
    try:
        documents = state.CTX.kernel_parse_strict_yaml_non_atomic(value.strip())
    except ValueError as error:
        raise ValueError(f'{key}: {error}') from error
    if len(documents) != 1 or not isinstance(documents[0], kind):
        raise ValueError(f'{key}: expected one YAML {"list" if kind is list else "mapping"}')
    return documents[0]


def face_selector(value):
    if len(value) > CAD_SPEC_CHARS:
        raise ValueError(f'face: expected at most {CAD_SPEC_CHARS} characters')
    if value.lstrip().startswith('{'):
        raise ValueError('face: use a plain CAD tag or block YAML, for example at_max: z')
    return _yaml(value, 'face', dict) if ':' in value else _required(value, 'face')


def _numbers(text, key, count):
    fields = text.replace(',', ' ').split()
    if len(fields) != count:
        raise ValueError(f'{key}: expected {count} numbers')
    try:
        values = tuple(float(field) for field in fields)
    except ValueError:
        raise ValueError(f'{key}: expected {count} numbers') from None
    if not all(-MAX_LENGTH <= value <= MAX_LENGTH for value in values):
        raise ValueError(f'{key}: expected finite values within ±{MAX_LENGTH:g}')
    return values


def _length(text, key):
    value, = _numbers(text, key, 1)
    if value <= 0:
        raise ValueError(f'{key}: expected a positive length')
    return value


@editing
async def cad_create_part(scene, name=None, location=None, rotation=None):
    step = {'op': 'cad_create_part', 'name': (name or '').strip()}
    for key, value in (('location', location), ('rotation', rotation)):
        if value is not None and value.strip():
            step[key] = vector(value, key)
    return await apply_steps(scene, [step])


@editing
async def cad_sketch(scene, part, name, entities, plane=None, face=None, tolerance=None):
    part, name = _required(part, 'part'), _required(name, 'name')
    if plane is not None and face is not None:
        raise ValueError('sketch: give either plane or face')
    tolerance = state.SETTINGS.cad.sketch_tolerance if tolerance is None else _length(tolerance, 'tolerance')
    step = dict(op='cad_sketch', part=part, name=name, entities=_yaml(entities, 'entities', list),
                tolerance=tolerance)
    if face is None:
        step['plane'] = (plane or '').strip() or 'XY'
    else:
        step['face'] = face_selector(face)
    report, version = await apply_steps(scene, [step])
    svg = await effector('converter_model_sketch_svg').invoke_async(version, {'part': part, 'name': name})
    return report, version, named(svg, 'sketch')


def _contours(value):
    text = (value or 'all').strip().lower()
    if text == 'all':
        return ('all', [])
    mode, colon, indices = text.partition(':')
    ids = [item.strip() for item in indices.split(',')]
    if (not colon or mode not in ('only', 'except') or len(ids) > CAD_ITEMS
            or any(not item.isascii() or not item.isdecimal() or len(item) > 4 for item in ids)):
        raise ValueError('contours: expected all, only: 0,2, or except: 1 (zero-based outer contour indices)')
    return (mode, list(dict.fromkeys(map(int, ids))))


@editing
async def cad_extrude(scene, part, sketch, depth=None, mode=None, through=None, direction=None, contours=None, name=None):
    mode = choice(mode or 'NEW', ('NEW', 'ADD', 'CUT'), 'mode')
    through = choice(through or 'false', ('TRUE', 'FALSE'), 'through') == 'TRUE'
    direction = choice(direction or '1', ('1', '-1'), 'direction')
    if through and (mode != 'CUT' or depth is not None or direction != '1'):
        raise ValueError('through: use CUT with the default direction and omit depth')
    if depth is None and not through:
        raise ValueError('depth: required for a non-through extrusion')
    step = dict(op='cad_extrude', part=_required(part, 'part'), sketch=_required(sketch, 'sketch'),
                depth=None if depth is None else _length(depth, 'depth'), mode=mode, through=through,
                direction=int(direction), contours=_contours(contours), name=(name or '').strip() or None)
    return await apply_steps(scene, [step])


@editing
async def cad_hole(scene, part, face, points, diameter, depth=None, counterbore=None, countersink=None, name=None):
    diameter = _length(diameter, 'diameter')
    depth = None if depth is None else _length(depth, 'depth')
    if counterbore is not None and countersink is not None:
        raise ValueError('hole: give either counterbore or countersink')
    if counterbore is not None:
        counterbore = _numbers(counterbore, 'counterbore', 2)
        width, recess = counterbore
        if width <= diameter or recess <= 0 or (depth is not None and recess >= depth):
            raise ValueError('counterbore: diameter must exceed the hole diameter; depth must be positive '
                             'and less than the blind hole depth when given')
    if countersink is not None:
        countersink = _numbers(countersink, 'countersink', 2)
        width, angle = countersink
        if angle != 90:
            raise ValueError('countersink requires a 90-degree included cone angle')
        if width <= diameter or (depth is not None and (width - diameter) / 2 >= depth):
            raise ValueError('countersink: diameter must exceed the hole diameter and leave room for the blind hole')
    if len(points) > CAD_SPEC_CHARS:
        raise ValueError(f'points: expected at most {CAD_SPEC_CHARS} characters')
    rows = [row for row in points.splitlines() if row.strip()]
    if not 1 <= len(rows) <= CAD_ITEMS:
        raise ValueError(f'points: expected 1–{CAD_ITEMS} centers, one u v pair per line')
    step = dict(op='cad_hole', part=_required(part, 'part'), face=face_selector(face),
                points=[_numbers(row, 'points', 2) for row in rows], diameter=diameter, depth=depth,
                counterbore=counterbore, countersink=countersink, name=(name or '').strip() or None)
    return await apply_steps(scene, [step])


def _text(key, ru, en, *, optional=False):
    return ToolArgument(key, 'text', {'ru': ru, 'en': en}, optional=optional)


def tools(settings):
    scene = ToolArgument('scene', 'text', SCENE_HELP)
    part = _text('part', 'имя CAD-тела', 'CAD part name')
    name = _text('name', 'имя построения', 'feature name', optional=True)
    face = ToolArgument('face', 'text', FACE)
    depth = _text('depth', 'глубина в единицах сцены', 'depth in scene units', optional=True)
    return [
        (descriptor('cad_create_part', CREATE_PART, [
            scene, _text('name', 'имя детали (без имени — part)', 'part name (defaults to part)', optional=True),
            _text('location', 'место [x, y, z] в единицах сцены', 'location [x, y, z] in scene units', optional=True),
            _text('rotation', 'углы Эйлера XYZ [x, y, z] в радианах',
                  'Euler XYZ rotation [x, y, z] in radians', optional=True),
        ], group='scene_cad', timeout=CAD_TIMEOUT), cad_create_part),
        (descriptor('cad_sketch', SKETCH, [
            scene, part, _text('name', 'имя эскиза', 'sketch name'), ToolArgument('entities', 'text', ENTITIES),
            _text('plane', 'плоскость XY, XZ, YZ или именованная; по умолчанию XY',
                  'XY, XZ, YZ or a named plane; default XY', optional=True),
            ToolArgument('face', 'text', FACE, optional=True),
            _text('tolerance', 'допуск стыков в единицах сцены', 'joint tolerance in scene units',
                  optional=True),
        ], group='scene_cad', timeout=CAD_TIMEOUT), cad_sketch),
        (descriptor('cad_extrude', EXTRUDE, [
            scene, part, _text('sketch', 'имя эскиза', 'sketch name'), depth, name,
            _text('mode', 'NEW (по умолчанию), ADD или CUT', 'NEW (default), ADD or CUT', optional=True),
            _text('through', 'true для сквозного CUT без depth', 'true for a through CUT without depth',
                  optional=True),
            _text('direction', '1 (по умолчанию) или -1. CUT с 1 идёт против нормали эскиза',
                  '1 (default) or -1. CUT with 1 goes opposite to the sketch normal', optional=True),
            _text('contours', 'all, only: 0,2 или except: 1; номера внешних контуров с 0',
                  'all, only: 0,2 or except: 1; zero-based outer contour indices', optional=True),
        ], group='scene_cad', timeout=CAD_TIMEOUT), cad_extrude),
        (descriptor('cad_hole', HOLE, [
            scene, part, face, _text('points', 'координаты u v по строке от центра грани',
                                    'one u v pair per line, relative to the face center'),
            _text('diameter', 'диаметр отверстия в единицах сцены', 'hole diameter in scene units'), depth, name,
            _text('counterbore', 'диаметр и глубина цековки через пробел',
                  'counterbore diameter and depth separated by a space', optional=True),
            _text('countersink', 'диаметр входа и полный угол конуса (только 90°) через пробел',
                  'mouth diameter and included cone angle (90 degrees only) separated by a space', optional=True),
        ], group='scene_cad', timeout=CAD_TIMEOUT), cad_hole),
    ]
