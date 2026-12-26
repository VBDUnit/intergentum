# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правка сцены тулами (арх §7.1–§7.2, §7.5; ТЗ захода 2 v2 §2.2): полигоны по коротким именам граней, булевы,
удаление объектов, диагностика.

Тело тонкое (арх §7.0): аргументы → шаг `{op, …}` → `processor_model_apply` в пуле (сцена любого 3D-формата сперва
переводится в `.m3d` декодером модуля) → ответ: что изменилось (отчёт масок: грани с именами и цветами, находки смысла
операции), касания изменённых тел и новая версия сцены с тем же именем. Чтение (`analyze_model`) — анализатором
`analyzer_model_check`, версии не пишет. Снапшот-контракт — РЕСТАРТ (правка заново с той же сцены даёт ту же версию)."""
from kernel.tools import ToolArgument
from modules.graphics3d import limits, state, texts
from modules.graphics3d.tools.common import (GROUP_OBJECTS, GROUP_VIEW, Refusal, choice, descriptor, effector,
                                             m3d_of, named, editing, refusing, report_text, scene_chunk, stem, vector,
                                             visible, whole)
from modules.graphics3d.tools.common import changed_text
from modules.graphics3d.tools.common import parameters as read_parameters

GROUP_MESH = 'scene_mesh'
BOOLEAN_OPERATIONS = ('UNION', 'DIFFERENCE', 'INTERSECT')
#: Таймаут булеана по умолчанию, секунды: точный булеан на плоскостях — секунды–минуты (арх §7.2).
BOOLEAN_TIMEOUT = 600

SCENE_HELP = {'ru': 'какая сцена: полный ID вложения или путь к файлу',
              'en': 'which scene: the full attachment ID or a file path'}
OBJECT_HELP = {'ru': 'имя объекта в сцене', 'en': 'the name of the object in the scene'}
FACES_HELP = {'ru': 'короткие имена граней через запятую — с картинки или из отчёта',
              'en': 'short face names through commas — from the picture or the report'}
AMOUNT_HELP = {'ru': 'длина в единицах сцены (минус — внутрь)', 'en': 'a length in scene units (minus — inwards)'}

EXTRUDE = {
    'ru': 'Выдавить грани объекта по нормали каждой (минус — вдавить); боковины — новые грани. Генератор при первой '
          'правке граней становится редактируемым мешем (параметры теряются), CAD-тело так не правится — отказ с '
          'рецептом. Отвечает: что изменилось (грани с именами и цветами, находки), касания изменённых тел и новая '
          'версия сцены.',
    'en': 'Extrude faces of an object along the normal of each (minus — push in); the sides become new faces. A '
          'generator turns into an editable mesh at the first face edit (its parameters are lost); a CAD body is not '
          'edited this way — a refusal with a recipe. Answers: what changed (faces with names and colours, findings), '
          'contacts of the changed bodies and a new version of the scene.'}
INSET = {
    'ru': 'Вставить грань внутрь каждой выбранной: amount — доля пути к центру грани (0–1). Отвечает отчётом, '
          'касаниями и новой версией сцены.',
    'en': 'Inset a face inside each chosen one: amount is the share of the way to the face centre (0–1). Answers '
          'with the report, contacts and a new version of the scene.'}
BEVEL = {
    'ru': 'Скосить рёбра одной фаской; ребро — пара соседних граней K-M. Отвечает отчётом, касаниями и новой версией.',
    'en': 'Bevel edges with one chamfer; an edge is a pair of neighbouring faces K-M. Answers with the report, '
          'contacts and a new version.'}
BRIDGE = {
    'ru': 'Мост между двумя гранями с равным числом вершин: грани исчезают, появляется тоннель.',
    'en': 'A bridge between two faces with equal vertex counts: the faces go away, a tunnel appears.'}
MOVE = {
    'ru': 'Сдвинуть вершины на вектор; вершина — общий угол трёх граней K-M-N. Топология и имена граней — те же.',
    'en': 'Move vertices by a vector; a vertex is the corner shared by three faces K-M-N. The topology and face names '
          'stay the same.'}
BOOLEAN = {
    'ru': 'UNION / DIFFERENCE / INTERSECT. При успехе результат заменяет object_name, target удаляется. '
          'Два CAD-тела в общей позе сохраняют историю. Для смешанных входов и перехода с CAD на сетку '
          'явно укажите as_mesh=true. В CAD пустой результат (BOOLEAN_EMPTY) и отсутствие изменения '
          '(NO_EFFECT) отклоняются. При отказе оба операнда сохраняются.',
    'en': 'UNION / DIFFERENCE / INTERSECT. Success replaces object_name and consumes target. Two CAD bodies '
          'in one pose keep their history. Mixed inputs and CAD conversion require explicit as_mesh=true. '
          'An empty CAD result (BOOLEAN_EMPTY) or an unchanged first CAD body (NO_EFFECT) is refused. '
          'A refusal preserves both operands.'}
DELETE = {
    'ru': 'Удалить объекты вместе с потомками. Отвечает отчётом и новой версией сцены.',
    'en': 'Delete objects together with their children. Answers with the report and a new version of the scene.'}
ANALYZE = {
    'ru': 'Проверка и меры сцены без изменений: находки (висит в воздухе, тела проросли друг в друга, вывернуто, '
          'дыры, вне кадра, подозрительно мелко), меры каждого тела (замкнутость, объём, площадь, способ расчёта, габарит) и все '
          'касания, пересечения и вложения тел — кто, где (какой гранью), на каком расстоянии. object_name — только '
          'меры выбранного тела и его пары. Предупреждения охватывают всю сцену.',
    'en': 'Checks and measures of the scene without changing it: findings (floating, bodies grown into each other, '
          'inside out, holes, off the frame, suspiciously tiny), measures of each body (closed, volume, area, method, size) '
          'and every contact, intersection and nesting of bodies — who, where (by which face), at what distance. '
          'object_name limits measures and contact pairs to this body. Warnings cover the whole scene.'}


def _words(text):
    return [part.strip() for part in str(text or '').split(',') if part.strip()]


def _amount(text, default, argument):
    if text is None or str(text).strip() == '':
        return float(default)
    try:
        value = float(str(text).strip())
    except ValueError:
        raise Refusal(texts.text('bad_argument', error=f'{argument}: a number, got {text!r}')) from None
    if value != value or abs(value) > limits.MAX_LENGTH:
        raise Refusal(texts.text('bad_argument', error=f'{argument}: within ±{limits.MAX_LENGTH:g}, got {text!r}'))
    return value


async def apply_steps(scene, steps):
    """Шаги правки над сценой → `(ответ словами, новая версия)`: сцена любого формата — в `.m3d`, правка — в пуле."""
    chunk, fmt = await scene_chunk(scene)
    source = await m3d_of(chunk, fmt)
    made = await effector('processor_model_apply').invoke_async(source, {'steps': list(steps)})
    result = named(made, stem(chunk, scene), previous=chunk)
    lines = [changed_text(scene)]
    return '\n'.join(lines + report_text(made)), result


@editing
async def extrude_faces(scene, object_name, faces, amount=None):
    return await apply_steps(scene, [{'op': 'extrude', 'object': object_name, 'faces': _words(faces),
                                      'amount': _amount(amount, state.SETTINGS.mesh.amount, 'amount')}])


@editing
async def inset_faces(scene, object_name, faces, amount=None):
    return await apply_steps(scene, [{'op': 'inset', 'object': object_name, 'faces': _words(faces),
                                      'amount': _amount(amount, state.SETTINGS.mesh.inset, 'amount')}])


@editing
async def bevel_edges(scene, object_name, edges, amount=None):
    return await apply_steps(scene, [{'op': 'bevel', 'object': object_name, 'edges': _words(edges),
                                      'amount': _amount(amount, state.SETTINGS.mesh.amount, 'amount')}])


@editing
async def bridge_faces(scene, object_name, faces):
    return await apply_steps(scene, [{'op': 'bridge', 'object': object_name, 'faces': _words(faces)}])


@editing
async def move_vertices(scene, object_name, vertices, offset):
    return await apply_steps(scene, [{'op': 'move', 'object': object_name, 'vertices': _words(vertices),
                                      'offset': vector(offset, 'offset')}])


@editing
async def boolean_operation(scene, object_name, target, operation, as_mesh=None):
    return await apply_steps(scene, [{'op': 'boolean', 'object': object_name, 'target': target,
                                      'as_mesh': _switch(as_mesh, 'as_mesh') if as_mesh is not None else False,
                                      'operation': choice(operation, BOOLEAN_OPERATIONS, 'operation')}])


@editing
async def delete_object(scene, object_name):
    names = _words(object_name)
    if not names:
        raise Refusal(texts.text('bad_argument', error='object_name: one or more object names through commas'))
    return await apply_steps(scene, [{'op': 'delete', 'object': names}])


@refusing
async def analyze_model(scene, object_name=None, camera=None, resolution_x=None, resolution_y=None):
    chunk, fmt = await scene_chunk(scene)
    parameters = {'object': (object_name or '').strip(), 'camera': (camera or '').strip()}
    if resolution_x is not None or resolution_y is not None:
        if not camera:
            raise Refusal(texts.text('bad_argument', error='resolution requires a camera name or active'))
        parameters['width'] = whole(resolution_x, state.SETTINGS.render.resolution_x, 'resolution_x', *limits.RENDER_SIDE)
        parameters['height'] = whole(resolution_y, state.SETTINGS.render.resolution_y, 'resolution_y', *limits.RENDER_SIDE)
    answer = await effector('analyzer_model_check').invoke_async(chunk, parameters)
    return '\n'.join([texts.text('analyzed', scene=visible(chunk) or scene), answer['text']])


EDGES = {
    'ru': 'Рёбра объекта острее порога angle (градусы) — именами K-M пар граней, готовыми для bevel_edges; '
          'открытый край — K-open. Только чтение.',
    'en': 'Edges of an object sharper than angle (degrees) — named K-M by their face pairs, ready for bevel_edges; '
          'an open border — K-open. Read only.'}
CLEANUP = {
    'ru': 'Сервис сетки: MERGE_BY_DISTANCE — сварить совпадающие вершины (threshold — допуск); DISSOLVE_DEGENERATE — '
          'убрать вырожденные треугольники и висячие вершины (threshold — площадь); RECALC_NORMALS — пересчитать '
          'нормали; AUTO_SMOOTH — сглаживание по углу (threshold — градусы); TO_POLY — меш треугольников в полигоны '
          '(грани — эвристикой, threshold — угол плоскости); TO_MESH — свернуть генератор или стек в меш. Отвечает '
          'отчётом и новой версией сцены.',
    'en': 'Mesh service: MERGE_BY_DISTANCE — weld coinciding vertices (threshold is the tolerance); '
          'DISSOLVE_DEGENERATE — remove degenerate triangles and loose vertices (threshold is the area); '
          'RECALC_NORMALS — recompute normals; AUTO_SMOOTH — smoothing by angle (threshold in degrees); TO_POLY — a '
          'triangle mesh into polygons (faces by a heuristic, threshold is the plane angle); TO_MESH — collapse a '
          'generator or a stack into a mesh. Answers with the report and a new version of the scene.'}
CLEANUP_OPERATIONS = ('MERGE_BY_DISTANCE', 'DISSOLVE_DEGENERATE', 'RECALC_NORMALS', 'AUTO_SMOOTH', 'TO_POLY',
                      'TO_MESH')


@refusing
async def select_edges_by_angle(scene, object_name, angle=None):
    chunk, fmt = await scene_chunk(scene)
    answer = await effector('analyzer_model_edges').invoke_async(
        chunk, {'object': (object_name or '').strip(), 'angle': _amount(angle, state.SETTINGS.mesh.edge_angle,
                                                                       'angle')})
    return f'{visible(chunk) or scene}\n{answer["text"]}'


@editing
async def mesh_cleanup(scene, object_name, operation, threshold=None):
    step = {'op': 'cleanup', 'object': object_name, 'operation': choice(operation, CLEANUP_OPERATIONS, 'operation')}
    if threshold is not None and str(threshold).strip():
        step['threshold'] = _amount(threshold, 0, 'threshold')
    return await apply_steps(scene, [step])


SETTINGS = {
    'ru': 'Настройки проверки сцены и деления на поверхности (хранятся в самой сцене). Проверка: rule — код правила '
          '(FLOATING, INTERPENETRATION, INSIDE_OUT, OPEN, OFF_FRAME, TINY, TOUCHING, …), enabled — вкл/выкл, '
          'threshold — его порог, ignore / unignore — не проверять этим правилом объекты (через запятую) или снова '
          'проверять; tolerance — общий допуск, доля размера сцены. Поверхности: surfaces_enabled, surface_angle '
          '(градусы); с object_name — своё у этого объекта. Отвечает, что изменилось, и новой версией сцены.',
    'en': 'Settings of the scene check and of the split into surfaces (kept in the scene itself). Check: rule — the '
          'rule code (FLOATING, INTERPENETRATION, INSIDE_OUT, OPEN, OFF_FRAME, TINY, TOUCHING, …), enabled — on/off, '
          'threshold — its threshold, ignore / unignore — stop or resume checking these objects (through commas) by '
          'the rule; tolerance — the common tolerance, a share of the scene size. Surfaces: surfaces_enabled, '
          'surface_angle (degrees); with object_name — this object\'s own. Answers with what changed and a new '
          'version of the scene.'}
SETTINGS_ARGUMENTS = (
    ('rule', {'ru': 'код правила проверки', 'en': 'the check rule code'}),
    ('enabled', {'ru': 'правило: true или false', 'en': 'the rule: true or false'}),
    ('threshold', {'ru': 'порог правила', 'en': 'the rule threshold'}),
    ('ignore', {'ru': 'объекты, которые правило не проверяет', 'en': 'objects the rule leaves out'}),
    ('unignore', {'ru': 'объекты, которые правило снова проверяет', 'en': 'objects the rule checks again'}),
    ('tolerance', {'ru': 'общий допуск, доля размера сцены', 'en': 'the common tolerance, a share of the scene size'}),
    ('surfaces_enabled', {'ru': 'деление на поверхности: true или false', 'en': 'surface split: true or false'}),
    ('surface_angle', {'ru': 'угол деления на поверхности, градусы', 'en': 'the surface split angle, degrees'}),
    ('object_name', {'ru': 'объект для своих настроек поверхностей', 'en': 'the object for its own surface settings'}))


def _switch(text, argument):
    word = str(text).strip().lower()
    if word not in ('true', 'false'):
        raise Refusal(texts.text('bad_argument', error=f'{argument}: true or false, got {text!r}'))
    return word == 'true'


@editing
async def scene_check_settings(scene, rule=None, enabled=None, threshold=None, ignore=None, unignore=None,
                               tolerance=None, surfaces_enabled=None, surface_angle=None, object_name=None):
    arguments = dict(rule=rule, enabled=enabled, threshold=threshold, ignore=ignore, unignore=unignore,
                     tolerance=tolerance, surfaces_enabled=surfaces_enabled, surface_angle=surface_angle,
                     object_name=object_name)
    given = {key: str(value).strip() for key, value in arguments.items() if value is not None and str(value).strip()}
    step = {'op': 'check_settings'}
    if 'rule' in given:
        step['rule'] = given['rule'].upper()
    if 'enabled' in given:
        step['enabled'] = _switch(given['enabled'], 'enabled')
    for key in ('threshold', 'tolerance', 'surface_angle'):
        if key in given:
            step[key] = _amount(given[key], 0, key)
    for key in ('ignore', 'unignore'):
        if key in given:
            step[key] = _words(given[key])
    if 'surfaces_enabled' in given:
        step['surfaces_enabled'] = _switch(given['surfaces_enabled'], 'surfaces_enabled')
    if 'object_name' in given:
        step['surface_object'] = given['object_name']
    return await apply_steps(scene, [step])


MODIFIERS = {
    'add_modifier': {
        'ru': 'Модификатор наверх стека объекта (как modifiers.new в Blender): BEVEL (width, segments, angle_limit), '
              'SIMPLE_DEFORM (deform_method BEND / TWIST / TAPER, angle или factor, deform_axis), SMOOTH_BY_ANGLE '
              '(angle), EDGE_SPLIT (split_angle). Параметры — строками «ключ: значение». Генератор под стеком остаётся '
              'живым. Отвечает стеком: что применилось, что пропущено и почему.',
        'en': 'A modifier on top of the object stack (as modifiers.new in Blender): BEVEL (width, segments, '
              'angle_limit), SIMPLE_DEFORM (deform_method BEND / TWIST / TAPER, angle or factor, deform_axis), '
              'SMOOTH_BY_ANGLE (angle), EDGE_SPLIT (split_angle). Parameters — «key: value» lines. The generator '
              'under the stack stays live. Answers with the stack: what applied, what was skipped and why.'},
    'set_modifier': {
        'ru': 'Изменить модификатор (номер в стеке или имя): параметры строками «ключ: значение», show_viewport: '
              'false — выключить.',
        'en': 'Change a modifier (its number in the stack or its name): parameters as «key: value» lines, '
              'show_viewport: false — switch it off.'},
    'remove_modifier': {
        'ru': 'Снять модификатор (номер в стеке или имя).',
        'en': 'Remove a modifier (its number in the stack or its name).'},
    'apply_modifiers': {
        'ru': 'Применить стек: объект становится мешем со всеми включёнными модификаторами; параметры генератора '
              'теряются.',
        'en': 'Apply the stack: the object becomes a mesh with all switched-on modifiers; the generator parameters '
              'are lost.'},
}


@editing
async def add_modifier(scene, object_name, type, parameters=None):
    return await apply_steps(scene, [{'op': 'modifier', 'action': 'add', 'object': object_name,
                                      'type': str(type or '').strip().upper(),
                                      'params': read_parameters(parameters, 'parameters')}])


@editing
async def set_modifier(scene, object_name, modifier, parameters=None):
    return await apply_steps(scene, [{'op': 'modifier', 'action': 'set', 'object': object_name,
                                      'modifier': str(modifier or '').strip(),
                                      'params': read_parameters(parameters, 'parameters')}])


@editing
async def remove_modifier(scene, object_name, modifier):
    return await apply_steps(scene, [{'op': 'modifier', 'action': 'remove', 'object': object_name,
                                      'modifier': str(modifier or '').strip()}])


@editing
async def apply_modifiers(scene, object_name):
    return await apply_steps(scene, [{'op': 'modifier', 'action': 'apply', 'object': object_name}])


def _scene(*rest):
    return [ToolArgument('scene', 'text', SCENE_HELP), ToolArgument('object_name', 'text', OBJECT_HELP), *rest]


def tools(settings):
    amount = ToolArgument('amount', 'text', AMOUNT_HELP, optional=True, default=str(settings.mesh.amount))
    params = ToolArgument('parameters', 'text', {'ru': 'параметры по строке «ключ: значение», имена Blender',
                                                 'en': 'parameters, one «key: value» per line, Blender names'},
                          optional=True)
    which = ToolArgument('modifier', 'text', {'ru': 'номер в стеке (с 0) или имя', 'en': 'the stack number (from 0) or '
                                                                                       'the name'})
    return [
        (descriptor('extrude_faces', EXTRUDE, _scene(ToolArgument('faces', 'text', FACES_HELP), amount),
                    group=GROUP_MESH), extrude_faces),
        (descriptor('inset_faces', INSET,
                    _scene(ToolArgument('faces', 'text', FACES_HELP),
                           ToolArgument('amount', 'text', {'ru': 'доля пути к центру грани, 0–1',
                                                           'en': 'a share of the way to the face centre, 0–1'},
                                        optional=True, default=str(settings.mesh.inset))),
                    group=GROUP_MESH), inset_faces),
        (descriptor('bevel_edges', BEVEL,
                    _scene(ToolArgument('edges', 'text', {'ru': 'рёбра парами граней K-M через запятую',
                                                          'en': 'edges as face pairs K-M through commas'}), amount),
                    group=GROUP_MESH), bevel_edges),
        (descriptor('bridge_faces', BRIDGE,
                    _scene(ToolArgument('faces', 'text', {'ru': 'ровно две грани: K, M',
                                                          'en': 'exactly two faces: K, M'})),
                    group=GROUP_MESH), bridge_faces),
        (descriptor('move_vertices', MOVE,
                    _scene(ToolArgument('vertices', 'text', {'ru': 'вершины тройками граней K-M-N через запятую',
                                                             'en': 'vertices as face triples K-M-N through commas'}),
                           ToolArgument('offset', 'text', {'ru': 'сдвиг [x, y, z]', 'en': 'the offset [x, y, z]'})),
                    group=GROUP_MESH), move_vertices),
        (descriptor('select_edges_by_angle', EDGES,
                    _scene(ToolArgument('angle', 'text', {'ru': 'порог, градусы', 'en': 'the threshold, degrees'},
                                        optional=True, default=f'{settings.mesh.edge_angle:g}')),
                    group=GROUP_MESH), select_edges_by_angle),
        (descriptor('mesh_cleanup', CLEANUP,
                    _scene(ToolArgument('operation', 'text', {'ru': ', '.join(CLEANUP_OPERATIONS),
                                                              'en': ', '.join(CLEANUP_OPERATIONS)}),
                           ToolArgument('threshold', 'text', {'ru': 'допуск, площадь или угол — по операции',
                                                              'en': 'a tolerance, an area or an angle — by operation'},
                                        optional=True)),
                    group=GROUP_MESH), mesh_cleanup),
        (descriptor('add_modifier', MODIFIERS['add_modifier'],
                    _scene(ToolArgument('type', 'text', {'ru': 'BEVEL, SIMPLE_DEFORM, SMOOTH_BY_ANGLE или EDGE_SPLIT',
                                                         'en': 'BEVEL, SIMPLE_DEFORM, SMOOTH_BY_ANGLE or EDGE_SPLIT'}),
                           params), group=GROUP_MESH), add_modifier),
        (descriptor('set_modifier', MODIFIERS['set_modifier'], _scene(which, params), group=GROUP_MESH),
         set_modifier),
        (descriptor('remove_modifier', MODIFIERS['remove_modifier'], _scene(which), group=GROUP_MESH),
         remove_modifier),
        (descriptor('apply_modifiers', MODIFIERS['apply_modifiers'], _scene(), group=GROUP_MESH), apply_modifiers),
        (descriptor('boolean_operation', BOOLEAN,
                    _scene(ToolArgument('target', 'text', {'ru': 'второе тело (удаляется)',
                                                           'en': 'the second body (it is removed)'}),
                           ToolArgument('operation', 'text', {'ru': 'UNION, DIFFERENCE или INTERSECT',
                                                              'en': 'UNION, DIFFERENCE or INTERSECT'}),
                           ToolArgument('as_mesh', 'text', {
                               'ru': 'true — результат PolyMesh без истории CAD. В SAT возможны только плоские грани. По умолчанию false.',
                               'en': 'true produces PolyMesh without CAD history. SAT export can only use planar facets. Default false.'},
                                        optional=True)),
                    group=GROUP_MESH, timeout=BOOLEAN_TIMEOUT), boolean_operation),
        (descriptor('delete_object', DELETE,
                    [ToolArgument('scene', 'text', SCENE_HELP),
                     ToolArgument('object_name', 'text', {'ru': 'имя объекта или несколько через запятую',
                                                          'en': 'an object name or several through commas'})],
                    group=GROUP_OBJECTS), delete_object),
        (descriptor('scene_check_settings', SETTINGS,
                    [ToolArgument('scene', 'text', SCENE_HELP)]
                    + [ToolArgument(name, 'text', words, optional=True) for name, words in SETTINGS_ARGUMENTS],
                    group=GROUP_VIEW), scene_check_settings),
        (descriptor('analyze_model', ANALYZE,
                    [ToolArgument('scene', 'text', SCENE_HELP),
                     ToolArgument('object_name', 'text', OBJECT_HELP, optional=True),
                     ToolArgument('camera', 'text', {'ru': 'имя камеры или active: кадр, отсечение и свет',
                                                     'en': 'camera name or active: framing, clipping and lights'}, optional=True),
                     ToolArgument('resolution_x', 'text', {'ru': 'ширина проверяемого кадра', 'en': 'intended frame width'}, optional=True),
                     ToolArgument('resolution_y', 'text', {'ru': 'высота проверяемого кадра', 'en': 'intended frame height'}, optional=True)],
                    group=GROUP_VIEW), analyze_model),
    ]
