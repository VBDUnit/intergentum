# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Объекты и внешний вид тулами (арх §7.1, §7.4; ТЗ захода 2 v2 §2.2, заход 2б): создать, изменить, копировать,
сгруппировать, объединить и разобрать объекты; материал, мир, активная камера и кадрирование.

Тело тонкое (арх §7.0): аргументы → шаг `{op, …}` → `processor_model_apply` в пуле. Шаги делают функции масок
`micro3d_masks.blender` — те же, что под фасадом `bpy` у скрипта агента: тул и скрипт дают одну сцену. Аргументы и
имена параметров — как у Blender (оси масок: Z вверх, повороты — Эйлер XYZ в радианах); параметры генератора, лампы,
камеры, материала, мира — строками `ключ: значение`. Ответ — что сделано, отчёт масок, касания изменённых тел и
новая версия сцены. Снапшот-контракт — РЕСТАРТ."""
from kernel.tools import ToolArgument
from modules.graphics3d import texts
from modules.graphics3d.lib import micro3d_masks as masks
from modules.graphics3d.tools.common import GROUP_OBJECTS, Refusal, choice, descriptor, refusing, vector
from modules.graphics3d.tools.common import parameters as read_parameters
from modules.graphics3d.tools.mesh import apply_steps

GROUP_LOOK = 'scene_look'

SCENE_HELP = {'ru': 'какая сцена: имя вложения (как имя файла) или путь к файлу',
              'en': 'which scene: an attachment name (like a file name) or a file path'}
OBJECT_HELP = {'ru': 'имя объекта в сцене', 'en': 'the name of the object in the scene'}
OBJECTS_HELP = {'ru': 'имена объектов через запятую', 'en': 'object names through commas'}
NAME_HELP = {'ru': 'имя', 'en': 'a name'}
LOCATION_HELP = {'ru': 'место [x, y, z]', 'en': 'the location [x, y, z]'}
ROTATION_HELP = {'ru': 'поворот [x, y, z], радианы (Эйлер XYZ)', 'en': 'the rotation [x, y, z], radians (Euler XYZ)'}
SCALE_HELP = {'ru': 'масштаб [x, y, z]', 'en': 'the scale [x, y, z]'}
TARGET_HELP = {'ru': 'навести на объект (имя) или точку [x, y, z]; пусто — снять',
               'en': 'aim at an object (name) or a point [x, y, z]; empty — clear'}
PARAMETERS_HELP = {'ru': 'параметры по строке «ключ: значение», имена Blender',
                   'en': 'parameters, one «key: value» per line, Blender names'}

CREATE = {
    'ru': 'Создать объект (как bpy.ops.mesh.primitive_*_add в Blender) и вернуть отчёт: новые грани с короткими '
          'именами и цветами, находки, касания. type: ' + ', '.join(masks.blender.OBJECT_TYPES) + '. Параметры — '
          'строками «ключ: значение» с именами Blender: CUBE size; UV_SPHERE radius, segments, ring_count; CYLINDER '
          'radius, depth, vertices; CONE radius1, radius2, depth; TORUS major_radius, minor_radius; PYRAMID width, '
          'depth, height, top_scale; TEXT body, size, extrude; LIGHT light_type (POINT, SUN, SPOT, AREA), energy '
          '(ватты), color; CAMERA camera_type (PERSP, ORTHO, PANO), lens. Генератор живой: параметры правятся потом '
          'modify_object. Оси как в Blender: Z вверх.',
    'en': 'Create an object (as bpy.ops.mesh.primitive_*_add in Blender) and answer with the report: the new faces '
          'with short names and colours, findings, contacts. type: ' + ', '.join(masks.blender.OBJECT_TYPES) + '. '
          'Parameters — «key: value» lines with Blender names: CUBE size; UV_SPHERE radius, segments, ring_count; '
          'CYLINDER radius, depth, vertices; CONE radius1, radius2, depth; TORUS major_radius, minor_radius; PYRAMID '
          'width, depth, height, top_scale; TEXT body, size, extrude; LIGHT light_type (POINT, SUN, SPOT, AREA), '
          'energy (watts), color; CAMERA camera_type (PERSP, ORTHO, PANO), lens. The generator stays live: change '
          'its parameters later with modify_object. Axes as in Blender: Z is up.'}
MODIFY = {
    'ru': 'Изменить объект: позу, родителя (объект остаётся на месте в мире), наведение, параметры генератора, '
          'лампы или камеры (те же имена, что у create_object), тени, имя. Отвечает отчётом и новой версией сцены.',
    'en': 'Change an object: its pose, parent (the object stays in place in the world), aiming, the parameters of '
          'its generator, light or camera (the same names as in create_object), shadows, name. Answers with the '
          'report and a new version of the scene.'}
DUPLICATE = {
    'ru': 'Копия объекта с потомками: генераторы остаются живыми, материал и тени — те же, у граней копии — свои '
          'имена. count и offset — ряд копий со сдвигом.',
    'en': 'A copy of an object with its children: generators stay live, the material and shadows are the same, the '
          'copy\'s faces get their own names. count and offset make a row of copies with a shift.'}
GROUP = {
    'ru': 'Собрать объекты в группу — пустышку-родителя (как Parent to Empty); объекты остаются на местах.',
    'en': 'Gather objects into a group — an empty parent (as Parent to Empty); the objects stay in place.'}
JOIN = {
    'ru': 'Объединить объекты в первый из перечня (как Join в Blender): тела живут внутри, separate_object вернёт '
          'их по отдельности.',
    'en': 'Join objects into the first one listed (as Join in Blender): the bodies live inside, separate_object '
          'gives them back one by one.'}
SEPARATE = {
    'ru': 'Разобрать объект: объединённый — по телам, меш — по несвязным кускам; куски — новыми объектами на тех '
          'же местах.',
    'en': 'Split an object: a joined one — by its bodies, a mesh — by loose parts; the parts become new objects in '
          'the same places.'}
MATERIAL = {
    'ru': 'Материал объекту (как Principled BSDF в Blender). type: STANDARD (base_color, metallic, roughness, ior, '
          'alpha, transmission ≥ 0.5 — стекло, emission_color, emission_strength, alpha_mode BLEND / CLIP / OPAQUE), '
          'GLASS (color, ior, roughness), SHADOW_CATCHER (только тень). Цвета — [r, g, b] или [r, g, b, a] 0–1, '
          'линейные. Одинаковое имя материала — один цвет на разметке материалов.',
    'en': 'A material for an object (as Principled BSDF in Blender). type: STANDARD (base_color, metallic, '
          'roughness, ior, alpha, transmission ≥ 0.5 — glass, emission_color, emission_strength, alpha_mode BLEND / '
          'CLIP / OPAQUE), GLASS (color, ior, roughness), SHADOW_CATCHER (shadow only). Colours — [r, g, b] or '
          '[r, g, b, a] 0–1, linear. The same material name — one colour on the material markup.'}
WORLD = {
    'ru': 'Мир сцены (как World в Blender): color [r, g, b], strength, visible (виден ли фоном). Мир светит сам; '
          'без ламп рендер берёт стандартный свет.',
    'en': 'The scene world (as World in Blender): color [r, g, b], strength, visible (seen as the background). The '
          'world gives light itself; with no lamps the render takes the default light.'}
CAMERA = {
    'ru': 'Активная камера (с неё рендер по умолчанию) и (или) кадрирование: frame=true — камера встаёт так, чтобы '
          'объект (objects — одно имя; пусто — вся сцена) поместился с запасом margin; fit: tight, box, sphere. Нет '
          'камеры — добавится перспективная.',
    'en': 'The active camera (the default render view) and/or framing: frame=true places the camera so that the '
          'object (objects — one name; empty — the whole scene) fits with the margin; fit: tight, box, sphere. With '
          'no camera a perspective one is added.'}


def _vectors(location, rotation, scale):
    out = {}
    for key, text in (('location', location), ('rotation', rotation), ('scale', scale)):
        if text is not None and str(text).strip():
            out[key] = vector(text, key)
    return out


def _target(text):
    if text is None:
        return None
    raw = str(text).strip()
    return vector(raw, 'target') if raw.startswith('[') else raw


def _words(text):
    return [part.strip() for part in str(text or '').split(',') if part.strip()]


def _flag(text, argument):
    if text is None or not str(text).strip():
        return None
    word = str(text).strip().lower()
    if word not in ('true', 'false'):
        raise Refusal(texts.text('bad_argument', error=f'{argument}: true or false, got {text!r}'))
    return word == 'true'


@refusing
async def create_object(scene, type, name=None, location=None, rotation=None, scale=None, parent=None, target=None,
                        parameters=None):
    step = {'op': 'create', 'type': choice(type, masks.blender.OBJECT_TYPES, 'type'), 'name': (name or '').strip(),
            'parent': (parent or '').strip(), 'params': read_parameters(parameters, 'parameters'),
            **_vectors(location, rotation, scale)}
    if target is not None and str(target).strip():
        step['target'] = _target(target)
    return await apply_steps(scene, [step])


@refusing
async def modify_object(scene, object_name, location=None, rotation=None, scale=None, parent=None, target=None,
                        parameters=None, cast_shadows=None, receive_shadows=None, name=None):
    step = {'op': 'modify', 'object': object_name, 'params': read_parameters(parameters, 'parameters'),
            'cast_shadows': _flag(cast_shadows, 'cast_shadows'),
            'receive_shadows': _flag(receive_shadows, 'receive_shadows'), 'name': (name or '').strip(),
            **_vectors(location, rotation, scale)}
    if parent is not None:
        step['parent'] = str(parent).strip()
    if target is not None:
        step['target'] = _target(target)
    return await apply_steps(scene, [step])


@refusing
async def duplicate_object(scene, object_name, name=None, location=None, rotation=None, scale=None, count=None,
                           offset=None):
    try:
        copies = int(str(count).strip()) if count is not None and str(count).strip() else 1
    except ValueError:
        raise Refusal(texts.text('bad_argument', error=f'count: a whole number, got {count!r}')) from None
    step = {'op': 'duplicate', 'object': object_name, 'name': (name or '').strip(), 'count': copies,
            **_vectors(location, rotation, scale)}
    if offset is not None and str(offset).strip():
        step['offset'] = vector(offset, 'offset')
    return await apply_steps(scene, [step])


@refusing
async def group_objects(scene, objects, name=None):
    return await apply_steps(scene, [{'op': 'group', 'objects': _words(objects), 'name': (name or '').strip()}])


@refusing
async def join_objects(scene, objects, name=None):
    return await apply_steps(scene, [{'op': 'join', 'objects': _words(objects), 'name': (name or '').strip()}])


@refusing
async def separate_object(scene, object_name):
    return await apply_steps(scene, [{'op': 'separate', 'object': object_name}])


@refusing
async def set_material(scene, object_name, material_name=None, type=None, parameters=None):
    return await apply_steps(scene, [{'op': 'material', 'object': object_name,
                                      'material_name': (material_name or '').strip(),
                                      'type': choice(type or 'STANDARD', ('STANDARD', 'GLASS', 'SHADOW_CATCHER'),
                                                     'type'),
                                      'params': read_parameters(parameters, 'parameters')}])


@refusing
async def set_world(scene, color=None, strength=None, visible=None):
    params = {}
    if color is not None and str(color).strip():
        params['color'] = tuple(vector(color, 'color'))
    if strength is not None and str(strength).strip():
        params.update(read_parameters(f'strength: {strength}', 'strength'))
    if _flag(visible, 'visible') is not None:
        params['visible'] = _flag(visible, 'visible')
    return await apply_steps(scene, [{'op': 'world', 'params': params}])


@refusing
async def set_active_camera(scene, camera=None, objects=None, frame=None, fit=None, margin=None):
    step = {'op': 'camera', 'camera': (camera or '').strip(), 'frame': bool(_flag(frame, 'frame')),
            'objects': _words(objects), 'fit': (fit or 'tight').strip()}
    if margin is not None and str(margin).strip():
        step['margin'] = read_parameters(f'margin: {margin}', 'margin')['margin']
    return await apply_steps(scene, [step])


def _pose_arguments():
    return [ToolArgument('location', 'text', LOCATION_HELP, optional=True),
            ToolArgument('rotation', 'text', ROTATION_HELP, optional=True),
            ToolArgument('scale', 'text', SCALE_HELP, optional=True)]


def _parameters():
    return ToolArgument('parameters', 'text', PARAMETERS_HELP, optional=True)


def tools(settings):
    scene = ToolArgument('scene', 'text', SCENE_HELP)
    target = ToolArgument('target', 'text', TARGET_HELP, optional=True)
    flag = {'ru': 'true или false', 'en': 'true or false'}
    return [
        (descriptor('create_object', CREATE,
                    [scene, ToolArgument('type', 'text', {'ru': 'тип объекта', 'en': 'the object type'}),
                     ToolArgument('name', 'text', NAME_HELP, optional=True), *_pose_arguments(),
                     ToolArgument('parent', 'text', {'ru': 'родитель', 'en': 'the parent'}, optional=True), target,
                     _parameters()],
                    group=GROUP_OBJECTS), create_object),
        (descriptor('modify_object', MODIFY,
                    [scene, ToolArgument('object_name', 'text', OBJECT_HELP), *_pose_arguments(),
                     ToolArgument('parent', 'text', {'ru': 'новый родитель; пусто — в корень',
                                                     'en': 'the new parent; empty — to the root'}, optional=True),
                     target, _parameters(),
                     ToolArgument('cast_shadows', 'text', flag, optional=True),
                     ToolArgument('receive_shadows', 'text', flag, optional=True),
                     ToolArgument('name', 'text', {'ru': 'новое имя', 'en': 'a new name'}, optional=True)],
                    group=GROUP_OBJECTS), modify_object),
        (descriptor('duplicate_object', DUPLICATE,
                    [scene, ToolArgument('object_name', 'text', OBJECT_HELP),
                     ToolArgument('name', 'text', NAME_HELP, optional=True), *_pose_arguments(),
                     ToolArgument('count', 'text', {'ru': 'сколько копий', 'en': 'how many copies'}, optional=True,
                                  default='1'),
                     ToolArgument('offset', 'text', {'ru': 'сдвиг каждой следующей копии [x, y, z]',
                                                     'en': 'the shift of each next copy [x, y, z]'}, optional=True)],
                    group=GROUP_OBJECTS), duplicate_object),
        (descriptor('group_objects', GROUP,
                    [scene, ToolArgument('objects', 'text', OBJECTS_HELP),
                     ToolArgument('name', 'text', NAME_HELP, optional=True)],
                    group=GROUP_OBJECTS), group_objects),
        (descriptor('join_objects', JOIN,
                    [scene, ToolArgument('objects', 'text', OBJECTS_HELP),
                     ToolArgument('name', 'text', NAME_HELP, optional=True)],
                    group=GROUP_OBJECTS), join_objects),
        (descriptor('separate_object', SEPARATE, [scene, ToolArgument('object_name', 'text', OBJECT_HELP)],
                    group=GROUP_OBJECTS), separate_object),
        (descriptor('set_material', MATERIAL,
                    [scene, ToolArgument('object_name', 'text', OBJECT_HELP),
                     ToolArgument('material_name', 'text', {'ru': 'имя материала', 'en': 'the material name'},
                                  optional=True),
                     ToolArgument('type', 'text', {'ru': 'STANDARD, GLASS или SHADOW_CATCHER',
                                                   'en': 'STANDARD, GLASS or SHADOW_CATCHER'}, optional=True,
                                  default='STANDARD'),
                     _parameters()],
                    group=GROUP_LOOK), set_material),
        (descriptor('set_world', WORLD,
                    [scene, ToolArgument('color', 'text', {'ru': 'цвет [r, g, b]', 'en': 'the colour [r, g, b]'},
                                         optional=True),
                     ToolArgument('strength', 'text', {'ru': 'сила', 'en': 'the strength'}, optional=True),
                     ToolArgument('visible', 'text', flag, optional=True)],
                    group=GROUP_LOOK), set_world),
        (descriptor('set_active_camera', CAMERA,
                    [scene, ToolArgument('camera', 'text', {'ru': 'имя камеры', 'en': 'the camera name'},
                                         optional=True),
                     ToolArgument('frame', 'text', flag, optional=True, default='false'),
                     ToolArgument('objects', 'text', {'ru': 'что кадрировать', 'en': 'what to frame'}, optional=True),
                     ToolArgument('fit', 'text', {'ru': 'tight, box или sphere', 'en': 'tight, box or sphere'},
                                  optional=True, default='tight'),
                     ToolArgument('margin', 'text', {'ru': 'запас кадра', 'en': 'the frame margin'}, optional=True,
                                  default='1.15')],
                    group=GROUP_LOOK), set_active_camera),
    ]
