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
from modules.graphics3d import state, texts
from modules.graphics3d.lib import micro3d_masks as masks
from modules.graphics3d.tools.common import (GROUP_OBJECTS, Refusal, choice, descriptor, file_or_attachment,
                                             refusing, vector)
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
          'линейные. Одинаковое имя материала — один цвет на разметке материалов. faces — только этим граням '
          '(короткие имена с картинки): у объекта станет несколько материалов по граням.',
    'en': 'A material for an object (as Principled BSDF in Blender). type: STANDARD (base_color, metallic, '
          'roughness, ior, alpha, transmission ≥ 0.5 — glass, emission_color, emission_strength, alpha_mode BLEND / '
          'CLIP / OPAQUE), GLASS (color, ior, roughness), SHADOW_CATCHER (shadow only). Colours — [r, g, b] or '
          '[r, g, b, a] 0–1, linear. The same material name — one colour on the material markup. faces — only these '
          'faces (short names from the picture): the object gets several materials by faces.'}
WORLD = {
    'ru': 'Мир сцены (как World в Blender): color [r, g, b], strength, visible (виден ли фоном). Мир светит сам; '
          'без ламп рендер берёт стандартный свет.',
    'en': 'The scene world (as World in Blender): color [r, g, b], strength, visible (seen as the background). The '
          'world gives light itself; with no lamps the render takes the default light.'}
CAMERA = {
    'ru': 'Активная камера сцены — с неё рендер по умолчанию (как выбрать камеру сцены в Blender).',
    'en': 'The active camera of the scene — the default render view (as choosing the scene camera in Blender).'}
FRAME = {
    'ru': 'Кадрировать камерой: камера (по умолчанию — активная) встаёт так, чтобы объект (objects — одно имя; пусто — '
          'вся сцена) поместился с запасом margin, направление взгляда то же; fit: tight, box, sphere. Нет камеры — '
          'добавится перспективная и станет активной.',
    'en': 'Frame with a camera: the camera (the active one by default) moves so that the object (objects — one name; '
          'empty — the whole scene) fits with the margin, looking the same way; fit: tight, box, sphere. With no '
          'camera a perspective one is added and made active.'}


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
async def set_material(scene, object_name, material_name=None, type=None, parameters=None, faces=None):
    return await apply_steps(scene, [{'op': 'material', 'object': object_name, 'faces': _words(faces),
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
async def set_active_camera(scene, camera):
    return await apply_steps(scene, [{'op': 'camera', 'camera': (camera or '').strip()}])


@refusing
async def frame_objects(scene, camera=None, objects=None, fit=None, margin=None):
    step = {'op': 'camera', 'camera': (camera or '').strip(), 'frame': True, 'objects': _words(objects),
            'fit': (fit or 'tight').strip()}
    if margin is not None and str(margin).strip():
        step['margin'] = read_parameters(f'margin: {margin}', 'margin')['margin']
    return await apply_steps(scene, [step])


CURVE = {
    'ru': 'Сплайн или форма (как Curve в Blender): вершины по строке «x y z [вид] [ручка_вход hx hy hz] [ручка_выход '
          'ox oy oz]», вид — corner (умолч.), bezier_corner, smooth, bezier; ручки — смещения от вершины. closed — '
          'замкнуть; holes — дыры формы теми же строками, контуры через пустую строку (только у замкнутой). Кривая — '
          'не тело: на картинке линия, в сетку — curve_to_mesh.',
    'en': 'A spline or a shape (as Curve in Blender): vertices one per line «x y z [kind] [in handle hx hy hz] [out '
          'handle ox oy oz]», kind — corner (default), bezier_corner, smooth, bezier; handles are offsets from the '
          'vertex. closed — close it; holes — the shape holes in the same lines, outlines separated by an empty line '
          '(closed only). A curve is not a body: a line on the picture, into a mesh — curve_to_mesh.'}
CURVE_TO_MESH = {
    'ru': 'Сетка из кривой — новый объект на её месте, без живых параметров. EXTRUDE (height, segments, top_scale, '
          'caps; дыры формы — насквозь), REVOLVE (axis X / Y / Z, segments, sector в градусах, caps), SWEEP (сечение '
          '— эта кривая в плоскости XY, путь — кривая path; twist в градусах, scale), LOFT (до кольца second с тем '
          'же числом вершин), APEX (свести в точку apex [x, y, z] или на height над центром). Параметры — строками '
          '«ключ: значение».',
    'en': 'A mesh from a curve — a new object in its place, with no live parameters. EXTRUDE (height, segments, '
          'top_scale, caps; shape holes go through), REVOLVE (axis X / Y / Z, segments, sector in degrees, caps), '
          'SWEEP (the section is this curve in the XY plane, the path is the curve path; twist in degrees, scale), '
          'LOFT (to the ring second with the same vertex count), APEX (pull into the point apex [x, y, z] or height '
          'above the centre). Parameters — «key: value» lines.'}


def _points(text, what):
    rows = []
    for line in str(text or '').splitlines():
        words = line.replace(',', ' ').replace('[', ' ').replace(']', ' ').split()
        if not words:
            continue
        kind = None
        numbers = []
        for word in words:
            try:
                numbers.append(float(word))
            except ValueError:
                if kind is not None or len(numbers) != 3:
                    raise Refusal(texts.text('bad_argument', error=f'{what}: «x y z [kind] [hx hy hz] [ox oy oz]», '
                                                                   f'got {line.strip()!r}')) from None
                kind = word.lower()
        if len(numbers) not in (3, 6, 9):
            raise Refusal(texts.text('bad_argument', error=f'{what}: «x y z [kind] [hx hy hz] [ox oy oz]», got '
                                                           f'{line.strip()!r}'))
        handles = [numbers[3:6] or None, numbers[6:9] or None]
        rows.append(numbers[:3] + [kind or 'corner'] + handles)
    return rows


def _outlines(text):
    blocks, current = [], []
    for line in str(text or '').splitlines() + ['']:
        if line.strip():
            current.append(line)
        elif current:
            blocks.append(_points('\n'.join(current), 'holes'))
            current = []
    return blocks


@refusing
async def create_curve(scene, points, closed=None, holes=None, steps=None, name=None, location=None, rotation=None):
    step = {'op': 'curve', 'points': _points(points, 'points'), 'closed': bool(_flag(closed, 'closed')),
            'holes': _outlines(holes), 'name': (name or '').strip(), **_vectors(location, rotation, None)}
    if steps is not None and str(steps).strip():
        step['steps'] = read_parameters(f'steps: {steps}', 'steps')['steps']
    return await apply_steps(scene, [step])


@refusing
async def curve_to_mesh(scene, object_name, operation, path=None, second=None, parameters=None, name=None):
    return await apply_steps(scene, [{'op': 'curve_to_mesh', 'object': object_name,
                                      'operation': choice(operation, ('EXTRUDE', 'REVOLVE', 'SWEEP', 'LOFT', 'APEX'),
                                                          'operation'),
                                      'path': (path or '').strip(), 'second': (second or '').strip(),
                                      'params': read_parameters(parameters, 'parameters'),
                                      'name': (name or '').strip()}])


TEXTURE = {
    'ru': 'Текстура во вход материала объекта: texture_type CHECKER (color_a, color_b, scale — клеток на единицу), '
          'NOISE (scale, seed, color_a, color_b), GRADIENT (kind linear / radial, color_a, color_b, scale), IMAGE '
          '(image — вложение или путь png / jpeg / hdr / exr; wrap repeat / clamp / mirror; filter); input — '
          'base_color (умолч.), roughness, metallic, emission_color, normal (карта нормалей); mapping у IMAGE и '
          'GRADIENT — UV (умолч.), XYZ, PLANAR, BOX, CYLINDRICAL, SPHERICAL, SCREEN, DIRECTION. Остальные числа '
          'материала остаются.',
    'en': 'A texture into a material input of the object: texture_type CHECKER (color_a, color_b, scale — squares '
          'per unit), NOISE (scale, seed, color_a, color_b), GRADIENT (kind linear / radial, color_a, color_b, '
          'scale), IMAGE (image — an attachment or a path to png / jpeg / hdr / exr; wrap repeat / clamp / mirror; '
          'filter); input — base_color (default), roughness, metallic, emission_color, normal (a normal map); '
          'mapping for IMAGE and GRADIENT — UV (default), XYZ, PLANAR, BOX, CYLINDRICAL, SPHERICAL, SCREEN, '
          'DIRECTION. The other material numbers stay.'}


@refusing
async def set_texture(scene, object_name, texture_type, input=None, image=None, mapping=None, parameters=None):
    step = {'op': 'texture', 'object': object_name,
            'texture': choice(texture_type, ('CHECKER', 'NOISE', 'GRADIENT', 'IMAGE'), 'texture_type'),
            'input': (input or 'base_color').strip(), 'mapping': (mapping or 'UV').strip(),
            'params': read_parameters(parameters, 'parameters')}
    if image is not None and str(image).strip():
        chunk, _ = await file_or_attachment(image)
        step['data'] = bytes(await chunk.read_all_async())
    return await apply_steps(scene, [step])


NODES = {
    'ru': 'Материал графом узлов (YAML) — когда пресета set_material мало. nodes: имя → {type, входы}; outputs: '
          'surface (обязательно), emission, opacity, normal, medium → имя узла или значение. Узлы: const (value), '
          'attr (key, table vertex / face / object, default), tex (texture: {type: checker / noise / gradient, …}), '
          'normal_map (texture, strength), lerp (a, b, t), mul (a, b), add (a, b), component (value, index), diffuse '
          '(color), ggx (f0, roughness), mix (a, b, w), layer (top, bottom), standard_stack (base_color, metallic, '
          'roughness, transmission, ior), dielectric (ior, roughness, tint), medium (ior, absorption). Вход — имя '
          'другого узла или число / [r, g, b].',
    'en': 'A material as a node graph (YAML) — when the set_material preset is not enough. nodes: name → {type, '
          'inputs}; outputs: surface (required), emission, opacity, normal, medium → a node name or a value. Nodes: '
          'const (value), attr (key, table vertex / face / object, default), tex (texture: {type: checker / noise / '
          'gradient, …}), normal_map (texture, strength), lerp (a, b, t), mul (a, b), add (a, b), component (value, '
          'index), diffuse (color), ggx (f0, roughness), mix (a, b, w), layer (top, bottom), standard_stack '
          '(base_color, metallic, roughness, transmission, ior), dielectric (ior, roughness, tint), medium (ior, '
          'absorption). An input is another node name or a number / [r, g, b].'}


@refusing
async def set_material_nodes(scene, object_name, material_name, nodes):
    try:
        graph = state.CTX.kernel_load_yaml_non_atomic(nodes or '', schema='core')
    except ValueError as error:                      # YamlError — ValueError: строка и позиция в тексте ошибки
        raise Refusal(texts.text('bad_argument', error=f'nodes: {error}')) from None
    if not isinstance(graph, dict):
        raise Refusal(texts.text('bad_argument', error='nodes: a YAML mapping with nodes and outputs'))
    return await apply_steps(scene, [{'op': 'material_nodes', 'object': object_name,
                                      'material_name': (material_name or '').strip(), 'graph': graph}])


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
        (descriptor('create_curve', CURVE,
                    [scene, ToolArgument('points', 'text', {'ru': 'вершины по строке', 'en': 'vertices, one per line'}),
                     ToolArgument('closed', 'text', flag, optional=True, default='false'),
                     ToolArgument('holes', 'text', {'ru': 'дыры формы: контуры через пустую строку',
                                                    'en': 'shape holes: outlines separated by an empty line'},
                                  optional=True),
                     ToolArgument('steps', 'text', {'ru': 'точек на кривой сегмент', 'en': 'points per curved segment'},
                                  optional=True, default='8'),
                     ToolArgument('name', 'text', NAME_HELP, optional=True),
                     ToolArgument('location', 'text', LOCATION_HELP, optional=True),
                     ToolArgument('rotation', 'text', ROTATION_HELP, optional=True)],
                    group=GROUP_OBJECTS), create_curve),
        (descriptor('curve_to_mesh', CURVE_TO_MESH,
                    [scene, ToolArgument('object_name', 'text', {'ru': 'кривая', 'en': 'the curve'}),
                     ToolArgument('operation', 'text', {'ru': 'EXTRUDE, REVOLVE, SWEEP, LOFT или APEX',
                                                        'en': 'EXTRUDE, REVOLVE, SWEEP, LOFT or APEX'}),
                     ToolArgument('path', 'text', {'ru': 'путь протяжки (SWEEP)', 'en': 'the sweep path (SWEEP)'},
                                  optional=True),
                     ToolArgument('second', 'text', {'ru': 'второе кольцо (LOFT)', 'en': 'the second ring (LOFT)'},
                                  optional=True),
                     _parameters(), ToolArgument('name', 'text', NAME_HELP, optional=True)],
                    group=GROUP_OBJECTS), curve_to_mesh),
        (descriptor('set_material', MATERIAL,
                    [scene, ToolArgument('object_name', 'text', OBJECT_HELP),
                     ToolArgument('material_name', 'text', {'ru': 'имя материала', 'en': 'the material name'},
                                  optional=True),
                     ToolArgument('type', 'text', {'ru': 'STANDARD, GLASS или SHADOW_CATCHER',
                                                   'en': 'STANDARD, GLASS or SHADOW_CATCHER'}, optional=True,
                                  default='STANDARD'),
                     _parameters(),
                     ToolArgument('faces', 'text', {'ru': 'только этим граням: короткие имена через запятую',
                                                    'en': 'only these faces: short names through commas'},
                                  optional=True)],
                    group=GROUP_LOOK), set_material),
        (descriptor('set_material_nodes', NODES,
                    [scene, ToolArgument('object_name', 'text', OBJECT_HELP),
                     ToolArgument('material_name', 'text', {'ru': 'имя материала', 'en': 'the material name'}),
                     ToolArgument('nodes', 'text', {'ru': 'граф узлов — YAML', 'en': 'the node graph — YAML'})],
                    group=GROUP_LOOK), set_material_nodes),
        (descriptor('set_texture', TEXTURE,
                    [scene, ToolArgument('object_name', 'text', OBJECT_HELP),
                     ToolArgument('texture_type', 'text', {'ru': 'CHECKER, NOISE, GRADIENT или IMAGE',
                                                           'en': 'CHECKER, NOISE, GRADIENT or IMAGE'}),
                     ToolArgument('input', 'text', {'ru': 'вход материала', 'en': 'the material input'},
                                  optional=True, default='base_color'),
                     ToolArgument('image', 'text', {'ru': 'картинка: вложение или путь',
                                                    'en': 'the picture: an attachment or a path'}, optional=True),
                     ToolArgument('mapping', 'text', {'ru': 'проекция картинки', 'en': 'the picture projection'},
                                  optional=True, default='UV'),
                     _parameters()],
                    group=GROUP_LOOK), set_texture),
        (descriptor('set_world', WORLD,
                    [scene, ToolArgument('color', 'text', {'ru': 'цвет [r, g, b]', 'en': 'the colour [r, g, b]'},
                                         optional=True),
                     ToolArgument('strength', 'text', {'ru': 'сила', 'en': 'the strength'}, optional=True),
                     ToolArgument('visible', 'text', flag, optional=True)],
                    group=GROUP_LOOK), set_world),
        (descriptor('set_active_camera', CAMERA,
                    [scene, ToolArgument('camera', 'text', {'ru': 'имя камеры', 'en': 'the camera name'})],
                    group=GROUP_LOOK), set_active_camera),
        (descriptor('frame_objects', FRAME,
                    [scene, ToolArgument('camera', 'text', {'ru': 'имя камеры', 'en': 'the camera name'},
                                         optional=True),
                     ToolArgument('objects', 'text', {'ru': 'что кадрировать', 'en': 'what to frame'}, optional=True),
                     ToolArgument('fit', 'text', {'ru': 'tight, box или sphere', 'en': 'tight, box or sphere'},
                                  optional=True, default='tight'),
                     ToolArgument('margin', 'text', {'ru': 'запас кадра', 'en': 'the frame margin'}, optional=True,
                                  default='1.15')],
                    group=GROUP_LOOK), frame_objects),
    ]
