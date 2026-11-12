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
                                             m3d_of, named, refusing, report_text, scene_chunk, stem, vector,
                                             visible)

GROUP_MESH = 'scene_mesh'
BOOLEAN_OPERATIONS = ('UNION', 'DIFFERENCE', 'INTERSECT')
#: Таймаут булеана по умолчанию, секунды: точный булеан на плоскостях — секунды–минуты (арх §7.2).
BOOLEAN_TIMEOUT = 600

SCENE_HELP = {'ru': 'какая сцена: имя вложения (как имя файла) или путь к файлу',
              'en': 'which scene: an attachment name (like a file name) or a file path'}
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
    'ru': 'Булева операция UNION / DIFFERENCE / INTERSECT (как модификатор Boolean в Blender): результат — в '
          'object_name, target удаляется. Если тела не задевают друг друга или только касаются — отчёт так и скажет '
          '(ничего не вырезано), с расстоянием. Два CAD-тела — построением в историю; иначе точный булеан по '
          'плоскостям: медленный, результат гранёный.',
    'en': 'A boolean UNION / DIFFERENCE / INTERSECT (as the Blender Boolean modifier): the result goes into '
          'object_name, target is removed. If the bodies do not meet or only touch, the report says so (nothing was '
          'cut), with the distance. Two CAD bodies — as a step of the history; otherwise an exact boolean on planes: '
          'slow, the result is faceted.'}
DELETE = {
    'ru': 'Удалить объекты вместе с потомками. Отвечает отчётом и новой версией сцены.',
    'en': 'Delete objects together with their children. Answers with the report and a new version of the scene.'}
ANALYZE = {
    'ru': 'Проверка и меры сцены без изменений: находки (висит в воздухе, тела проросли друг в друга, вывернуто, '
          'дыры, вне кадра, подозрительно мелко), меры каждого тела (замкнутость, объём, площадь, габарит) и все '
          'касания, пересечения и вложения тел — кто, где (какой гранью), на каком расстоянии. object_name — только '
          'это тело.',
    'en': 'Checks and measures of the scene without changing it: findings (floating, bodies grown into each other, '
          'inside out, holes, off the frame, suspiciously tiny), measures of each body (closed, volume, area, size) '
          'and every contact, intersection and nesting of bodies — who, where (by which face), at what distance. '
          'object_name — only this body.'}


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
    result = named(made, stem(chunk, scene))
    lines = [texts.text('changed', scene=visible(chunk) or scene, file=visible(result))]
    return '\n'.join(lines + report_text(made)), result


@refusing
async def extrude_faces(scene, object_name, faces, amount=None):
    return await apply_steps(scene, [{'op': 'extrude', 'object': object_name, 'faces': _words(faces),
                                      'amount': _amount(amount, state.SETTINGS.mesh.amount, 'amount')}])


@refusing
async def inset_faces(scene, object_name, faces, amount=None):
    return await apply_steps(scene, [{'op': 'inset', 'object': object_name, 'faces': _words(faces),
                                      'amount': _amount(amount, state.SETTINGS.mesh.inset, 'amount')}])


@refusing
async def bevel_edges(scene, object_name, edges, amount=None):
    return await apply_steps(scene, [{'op': 'bevel', 'object': object_name, 'edges': _words(edges),
                                      'amount': _amount(amount, state.SETTINGS.mesh.amount, 'amount')}])


@refusing
async def bridge_faces(scene, object_name, faces):
    return await apply_steps(scene, [{'op': 'bridge', 'object': object_name, 'faces': _words(faces)}])


@refusing
async def move_vertices(scene, object_name, vertices, offset):
    return await apply_steps(scene, [{'op': 'move', 'object': object_name, 'vertices': _words(vertices),
                                      'offset': vector(offset, 'offset')}])


@refusing
async def boolean_operation(scene, object_name, target, operation):
    return await apply_steps(scene, [{'op': 'boolean', 'object': object_name, 'target': target,
                                      'operation': choice(operation, BOOLEAN_OPERATIONS, 'operation')}])


@refusing
async def delete_object(scene, object_name):
    names = _words(object_name)
    if not names:
        raise Refusal(texts.text('bad_argument', error='object_name: one or more object names through commas'))
    return await apply_steps(scene, [{'op': 'delete', 'object': names}])


@refusing
async def analyze_model(scene, object_name=None):
    chunk, fmt = await scene_chunk(scene)
    answer = await effector('analyzer_model_check').invoke_async(chunk, {'object': (object_name or '').strip()})
    return '\n'.join([texts.text('analyzed', scene=visible(chunk) or scene), answer['text']])


def _scene(*rest):
    return [ToolArgument('scene', 'text', SCENE_HELP), ToolArgument('object_name', 'text', OBJECT_HELP), *rest]


def tools(settings):
    amount = ToolArgument('amount', 'text', AMOUNT_HELP, optional=True, default=str(settings.mesh.amount))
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
        (descriptor('boolean_operation', BOOLEAN,
                    _scene(ToolArgument('target', 'text', {'ru': 'второе тело (удаляется)',
                                                           'en': 'the second body (it is removed)'}),
                           ToolArgument('operation', 'text', {'ru': 'UNION, DIFFERENCE или INTERSECT',
                                                              'en': 'UNION, DIFFERENCE or INTERSECT'})),
                    group=GROUP_MESH, timeout=BOOLEAN_TIMEOUT), boolean_operation),
        (descriptor('delete_object', DELETE,
                    [ToolArgument('scene', 'text', SCENE_HELP),
                     ToolArgument('object_name', 'text', {'ru': 'имя объекта или несколько через запятую',
                                                          'en': 'an object name or several through commas'})],
                    group=GROUP_OBJECTS), delete_object),
        (descriptor('analyze_model', ANALYZE,
                    [ToolArgument('scene', 'text', SCENE_HELP),
                     ToolArgument('object_name', 'text', OBJECT_HELP, optional=True)],
                    group=GROUP_VIEW), analyze_model),
    ]
