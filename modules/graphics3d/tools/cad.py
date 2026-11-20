# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Параметрическое моделирование через штатный эффектор правок (арх §7.3)."""
from kernel.tools import ToolArgument
from modules.graphics3d import state
from modules.graphics3d.limits import CAD_SPEC_CHARS, MAX_LENGTH
from modules.graphics3d.tools.common import choice, descriptor, effector, named, refusing, vector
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


def _face(value):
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


@refusing
async def cad_create_part(scene, name=None, location=None, rotation=None):
    step = {'op': 'cad_create_part', 'name': (name or '').strip()}
    for key, value in (('location', location), ('rotation', rotation)):
        if value is not None and value.strip():
            step[key] = vector(value, key)
    return await apply_steps(scene, [step])


@refusing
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
        step['face'] = _face(face)
    report, version = await apply_steps(scene, [step])
    svg = await effector('converter_model_sketch_svg').invoke_async(version, {'part': part, 'name': name})
    return report, version, named(svg, 'sketch')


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
    ]
