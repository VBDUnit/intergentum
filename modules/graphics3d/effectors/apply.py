# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правка сцены и диагностика (арх §7, §9; ТЗ захода 2 v2 §2.1): тело тула либу не зовёт — правку делает этот
обработчик в пуле, шагами.

- `processor_model_apply` (`model/x-m3d` → `model/x-m3d`): одна сессия на вызов — загрузить сцену, выполнить шаги
  (`steps`: список словарей `{op, …}`) по порядку внутри `Scene.track()` и в осях масок сцены, после каждого шага
  запечь поправку осей у генераторов, ставших мешем (`micro3d_masks.settle_fix`, как фасад после каждого действия),
  собрать отчёт (`micro3d_masks.ReportTextEN`: дельта граней с именами и цветами, находки смысла операций — «тела
  только касаются, ничего не вырезано» и т. п.) и **диагностику изменённых тел** (касания, пересечения, вложения —
  `Scene.contacts`, словами либы), сохранить новую версию. Отчёт — в мете результата (`graphics3d.report`: `text`,
  `warnings`), как у кодеков.
- Шаги — та же правда, что у скрипта агента: полигоны — `Scene.modify` с операциями либы по коротким именам граней,
  булеан — `Scene.boolean`, удаление — `micro3d_masks.blender.delete` (как `bpy.ops.object.delete`: потомки на своих
  местах, если не просили иначе). Шаг упал по вине входа — `EffectorInputError` словами масок (`refusal_text`) с номером
  шага; версия не пишется.
- `analyzer_model_check` (`model/*` → структура): проверка сцены (находки), меры тел, все касания, пересечения и
  вложения — одним текстом и числами (тул `analyze_model`)."""
import math
import re
from contextlib import contextmanager

from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import EXECUTION_POOL_ONLY, Analyzer, EffectorInputError, Field, Processor, Schema
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.workers import mark_progress
from modules.graphics3d import formats
from modules.graphics3d.object_guide import creation_fields, object_card, shape_note
from modules.graphics3d.effectors.cad import CAD_STEPS, sketch_svg_effector
from modules.graphics3d.effectors.common import (CODEC_COST, CODEC_DURATION, SCENE_REVISION_KEY, Micro3dSession, body, find_node,
                                                 limits, multiplier_field)
from modules.graphics3d.effectors.camera_report import camera_report
from modules.graphics3d.effectors.views import lib_axes, scene_of
from modules.graphics3d.lib import micro3d
from modules.graphics3d.lib import micro3d_masks as masks
from modules.graphics3d.lib.micro3d.core.errors import (DecodeError, LimitExceededError, MalformedError,
                                                         UnsupportedError)
from modules.graphics3d.lib.micro3d.io.m3d import decode_m3d, encode_m3d
from modules.graphics3d.lib.micro3d.mesh.faceid import face_ids
from modules.graphics3d.lib.micro3d.mesh.geometry import PolyMesh
from modules.graphics3d.lib.micro3d.scene.entity import is_geometry
from modules.graphics3d.lib.micro3d.scene.messages import Wording

#: Отчёт действия в мете результата (тот же ключ и вид, что у кодеков: `{text, warnings}`).
REPORT_KEY = 'graphics3d.report'
#: Булеан словами Blender → операция либы.
BOOLEAN_OPS = {'UNION': 'union', 'DIFFERENCE': 'difference', 'INTERSECT': 'intersection'}
#: Ошибки либы по вине входа на шаге: отказ словами, не поломка.
STEP_ERRORS = (MalformedError, UnsupportedError, DecodeError, LimitExceededError)
#: Пусто после правки — так и пишется (без «changes: …» пустого отчёта).
NO_CONTACTS = 'contacts of the changed objects: none detected at the current tolerance'


def _names(step, key):
    value = step.get(key)
    if isinstance(value, str):
        value = [part for part in value.replace(',', ' ').split() if part]
    if not isinstance(value, (list, tuple)) or not value or not all(isinstance(item, str) for item in value):
        raise EffectorInputError(f'{key}: a list of short face names from the report or the picture, got {value!r}')
    return [str(item) for item in value]


def _number(step, key):
    value = step.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise EffectorInputError(f'{key}: a number, got {value!r}')
    return float(value)


def _vector(step, key):
    value = step.get(key)
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or not all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in value)):
        raise EffectorInputError(f'{key}: three numbers [x, y, z], got {value!r}')
    return tuple(float(item) for item in value)


def _sets(step, key, size, what):
    """Рёбра (`size` 2: `K-M`) или вершины (`size` 3: `K-M-N`) — наборами коротких имён граней."""
    value = step.get(key)
    if isinstance(value, str):
        value = [part for part in value.replace(';', ',').split(',') if part.strip()]
    out = []
    for item in value if isinstance(value, (list, tuple)) else ():
        if isinstance(item, str):
            item = [part for part in item.replace('-', ' ').split() if part]
        if not isinstance(item, (list, tuple)) or len(item) != size:
            out = []
            break
        out.append(tuple(str(part) for part in item))
    if not out:
        example = '-'.join('KMN'[:size])
        raise EffectorInputError(f'{key}: {what} as {example} through commas, got {value!r}')
    return out


def _poly(scene, node, operation, **selection):
    """Полигональная правка по коротким именам (генератор и меш — схлопываются в редактируемый меш, CAD — отказ
    либы с рецептом)."""
    scene.modify(node, operation, **selection)


def step_extrude(scene, cont, step):
    _poly(scene, find_node(scene, cont, step.get('object')), micro3d.ExtrudeFaces(_number(step, 'amount')),
          faces=_names(step, 'faces'))


def step_inset(scene, cont, step):
    amount = _number(step, 'amount')
    if not 0 < amount < 1:
        raise EffectorInputError(f'amount: a share of the way to the face centre, above 0 and below 1, got {amount}')
    _poly(scene, find_node(scene, cont, step.get('object')), micro3d.InsetFaces(amount), faces=_names(step, 'faces'))


def step_bevel(scene, cont, step):
    _poly(scene, find_node(scene, cont, step.get('object')), micro3d.BevelEdges(_number(step, 'amount')),
          edges=_sets(step, 'edges', 2, 'edges between two neighbouring faces'))


def step_bridge(scene, cont, step):
    faces = _names(step, 'faces')
    if len(faces) != 2:
        raise EffectorInputError(f'faces: exactly two faces to bridge, got {len(faces)}')
    _poly(scene, find_node(scene, cont, step.get('object')), micro3d.BridgeFaces(), faces=faces)


def step_move(scene, cont, step):
    _poly(scene, find_node(scene, cont, step.get('object')), micro3d.MoveVertices(_vector(step, 'offset')),
          vertices=_sets(step, 'vertices', 3, 'vertices, each the corner shared by three faces'))


def step_boolean(scene, cont, step):
    operation = str(step.get('operation') or '').upper()
    if operation not in BOOLEAN_OPS:
        raise EffectorInputError(f'operation is one of {", ".join(BOOLEAN_OPS)}, got {step.get("operation")!r}')
    target = find_node(scene, cont, step.get('object'))
    tool = find_node(scene, cont, step.get('target'))
    if tool is target:
        raise EffectorInputError('a boolean needs two different objects')
    mark_progress(f'boolean {operation}: {target.name!r} with {tool.name!r}')
    as_mesh = step.get('as_mesh', False)
    if type(as_mesh) is not bool:
        raise EffectorInputError('as_mesh must be a boolean')
    inputs = (type(target.payload).__name__, type(tool.payload).__name__)
    scene.boolean(target, tool, BOOLEAN_OPS[operation], as_mesh=as_mesh)
    mark_progress(f'boolean {operation}: collecting the report for {target.name!r}')
    kind = type(target.payload).__name__
    history = ('CAD history retained' if kind == 'CADBody' else
               'mesh result without CAD history. SAT export can only use planar facets')
    return f'{operation} {inputs[0]} + {inputs[1]} → {kind}. {history}. Solid checks passed.'


def step_delete(scene, cont, step):
    """Удалить объекты с потомками (канон §7.1 `delete_object`); `object` — имя или перечень."""
    names = step.get('object')
    names = [names] if isinstance(names, str) else list(names or ())
    for node in [find_node(scene, cont, name) for name in names] or [find_node(scene, cont, '')]:
        if node.parent is not None:
            masks.blender.delete(scene, node, children=True)


#: Сервис сетки (арх §7.2 `mesh_cleanup`): операция → (метод сцены, имя порога в нём или None).
CLEANUP = {'MERGE_BY_DISTANCE': ('weld', 'tolerance'), 'DISSOLVE_DEGENERATE': ('clean', 'area_eps'),
           'RECALC_NORMALS': ('compute_normals', None), 'AUTO_SMOOTH': ('auto_smooth', 'angle_deg'),
           'TO_POLY': ('to_poly', 'coplanar_angle_deg'), 'TO_MESH': ('convert_to_mesh', None)}


def step_cleanup(scene, cont, step):
    operation = str(step.get('operation') or '').upper()
    if operation not in CLEANUP:
        raise EffectorInputError(f'operation is one of {", ".join(CLEANUP)}, got {step.get("operation")!r}')
    node = find_node(scene, cont, step.get('object'))
    method, threshold = CLEANUP[operation]
    options = {threshold: _number(step, 'threshold')} if threshold and step.get('threshold') is not None else {}
    getattr(scene, method)(node, **options)
    return f'{node.name}: {operation.lower().replace("_", " ")} done'


def _rule_threshold(settings, code, value):
    """Порог правила проверки: у правила одно числовое поле (доля, допуск, предел) — оно; иначе отказ с перечнем."""
    state = settings.as_dict()
    fields = [key for key, item in state['rules'][code].items() if key != 'enabled' and isinstance(item, (int, float))]
    if len(fields) != 1:
        raise EffectorInputError(f'rule {code} has no single threshold to set (its numbers: {", ".join(fields) or "none"})')
    state['rules'][code][fields[0]] = value
    settings.load(state)
    return fields[0]


def step_check_settings(scene, cont, step):
    """Настройки проверки и поверхностей, хранятся в сцене (арх §7.5 `scene_check_settings`)."""
    lines = []
    check = scene.check
    code = str(step.get('rule') or '').upper()
    if code:
        known = [rule for rule in check.as_dict()['rules']]
        if code not in known:
            raise EffectorInputError(f'rule is one of {", ".join(known)}, got {step.get("rule")!r}')
        if step.get('enabled') is not None:
            state = check.as_dict()
            state['rules'][code]['enabled'] = bool(step['enabled'])
            check.load(state)
            lines.append(f'rule {code}: {"on" if step["enabled"] else "off"}')
        if step.get('threshold') is not None:
            field = _rule_threshold(check, code, _number(step, 'threshold'))
            lines.append(f'rule {code}: {field} = {_number(step, "threshold"):g}')
        for key, verb in (('ignore', 'ignores'), ('unignore', 'checks again')):
            for name in _names(step, key) if step.get(key) else ():
                getattr(check, key)(find_node(scene, cont, name), code)
                lines.append(f'rule {code} {verb} {name}')
    elif step.get('enabled') is not None or step.get('threshold') is not None or step.get('ignore') \
            or step.get('unignore'):
        raise EffectorInputError('rule: name the check rule these settings are for')
    if step.get('tolerance') is not None:
        state = check.as_dict()
        state['tol_rel'] = _number(step, 'tolerance')
        check.load(state)
        lines.append(f'check tolerance: {state["tol_rel"]:g} of the scene size')
    angle = step.get('surface_angle')
    on = step.get('surfaces_enabled')
    if angle is not None or on is not None:
        name = str(step.get('surface_object') or '')
        if name:
            scene.surfaces.set(find_node(scene, cont, name), enabled=None if on is None else bool(on),
                               angle=None if angle is None else _number(step, 'surface_angle'))
            lines.append(f'surfaces of {name}: ' + ', '.join(
                part for part in (None if on is None else ('on' if on else 'off'),
                                  None if angle is None else f'angle {_number(step, "surface_angle"):g}°') if part))
        else:
            state = scene.surfaces.as_dict()
            if on is not None:
                state['enabled'] = bool(on)
            if angle is not None:
                state['angle'] = _number(step, 'surface_angle')
            scene.surfaces.load(state)
            lines.append(f'surfaces: {"on" if state["enabled"] else "off"}, angle {state["angle"]:g}°')
    if not lines:
        raise EffectorInputError('nothing to set: give a rule with enabled / threshold / ignore / unignore, a '
                                 'tolerance, or surface settings')
    return '\n'.join(lines)


# --- объекты, модификаторы, внешний вид (заход 2б): шаги — функции масок `blender` (та же правда, что у фасада `bpy`) ---

def _pose(step):
    return {key: tuple(step[key]) if isinstance(step[key], (list, tuple)) else step[key]
            for key in ('location', 'rotation', 'scale') if step.get(key) is not None}


def _params(step):
    params = step.get('params') or {}
    if not isinstance(params, dict):
        raise EffectorInputError(f'params: a dictionary of parameters, got {params!r}')
    return {str(key): tuple(value) if isinstance(value, list) else value for key, value in params.items()}


def _aim(scene, cont, node, target):
    """Навести объект: имя узла или точка `[x, y, z]`; пусто — снять наведение."""
    if target in ('', None):
        scene.clear_constraint(node)
        return f'{node.name}: no longer aimed'
    goal = find_node(scene, cont, target) if isinstance(target, str) else tuple(float(v) for v in target)
    masks.blender.look_at(scene, node, goal, live=not isinstance(goal, tuple))
    return f'{node.name}: aimed at {target}'


def step_create(scene, cont, step):
    kind = str(step.get('type') or '').upper()
    if kind not in masks.blender.OBJECT_TYPES:
        raise EffectorInputError(f'type is one of {", ".join(masks.blender.OBJECT_TYPES)}, got {step.get("type")!r}')
    parent = find_node(scene, cont, step['parent']) if step.get('parent') else None
    params = _params(step)
    unknown = params.keys() - creation_fields(kind)
    if unknown:
        raise EffectorInputError(f'Unknown create parameters: {", ".join(sorted(unknown))}. '
                                 f'Pass pose, name and parent as tool arguments.\n{object_card(kind)}')
    try:
        node = masks.blender.create_object(scene, kind, name=step.get('name') or None, parent=parent,
                                           **_pose(step), **params)
    except masks.blender.MaskMalformed as error:
        raise EffectorInputError(f'{error}\n{shape_note(kind)}') from error
    lines = [f'created {node.name} ({kind})']
    if step.get('target') not in (None, ''):
        lines.append(_aim(scene, cont, node, step['target']))
    return '\n'.join(lines)


def step_cad_create_part(scene, cont, step):
    name = masks.unique_name(scene, str(step.get('name') or 'part'), cont)
    node = scene.add_body(micro3d.CADBody(), parent=cont, name=name)
    pose = _pose(step)
    if pose:
        masks.blender.set_pose(scene, node, **pose)
    return f'created {node.name} (empty CAD part)'


def step_modify(scene, cont, step):
    node = find_node(scene, cont, step.get('object'))
    lines = []
    pose = _pose(step)
    if pose:
        masks.blender.set_pose(scene, node, **pose)
        lines.append(f'{node.name}: pose set')
    if 'parent' in step:
        parent = find_node(scene, cont, step['parent']) if step['parent'] else None
        masks.blender.set_parent(scene, node, parent, keep_world=True)
        lines.append(f'{node.name}: parent {parent.name if parent is not None else "none"} (stays in place)')
    if 'target' in step:
        lines.append(_aim(scene, cont, node, step['target']))
    params = _params(step)
    if params:
        kind = masks.blender.object_type(node)
        setter = {'LIGHT': masks.blender.set_light, 'CAMERA': masks.blender.set_camera}.get(kind,
                                                                                            masks.blender.set_params)
        if params.keys() & {'scene', 'node', 'self'}:
            raise EffectorInputError(f'{kind}: pass only object settings in parameters. {shape_note(kind)}')
        try:
            setter(scene, node, **params)
        except (masks.blender.MaskMalformed, masks.blender.MaskUnsupported) as error:
            raise EffectorInputError(f'{error}\n{kind}: {shape_note(kind)}') from error
        lines.append(f'{node.name}: parameters set ({", ".join(params)})')
    if step.get('cast_shadows') is not None or step.get('receive_shadows') is not None:
        masks.blender.set_shadows(scene, node, cast=step.get('cast_shadows'), receive=step.get('receive_shadows'))
        lines.append(f'{node.name}: shadows set')
    if step.get('name'):
        new = str(step['name'])
        if any(other.name == new for other in scene.iter_nodes(cont) if other is not node):
            raise EffectorInputError(f'the name {new!r} is taken by another object')
        old = node.name
        with scene.edit():
            node.name = new
        lines.append(f'{old} renamed to {new}')
    if not lines:
        raise EffectorInputError('nothing to change: give a pose, parent, target, parameters, shadows or a name')
    return '\n'.join(lines)


def step_duplicate(scene, cont, step):
    node = find_node(scene, cont, step.get('object'))
    count = int(step.get('count') or 1)
    if not 1 <= count <= MAX_COPIES:
        raise EffectorInputError(f'count: from 1 to {MAX_COPIES}, got {count}')
    pose = _pose(step)
    if count > 1 and pose:
        raise EffectorInputError('count > 1 makes a row with offset as its step. Use a single copy for an '
                                 'explicit pose, or set each pose in a script for a pattern.')
    offset = tuple(float(v) for v in (step.get('offset') or (0.0, 0.0, 0.0)))
    made = []
    for index in range(1, count + 1):
        (copy,) = masks.blender.duplicate(scene, [node], offset=tuple(v * index for v in offset), children=True)
        made.append(copy)
    if step.get('name'):
        with scene.edit():
            made[0].name = masks.unique_name(scene, str(step['name']), cont)
    if pose:
        masks.blender.set_pose(scene, made[0], **pose)
    return f'copies of {node.name}: {", ".join(copy.name for copy in made)}'


def step_group(scene, cont, step):
    nodes = [find_node(scene, cont, name) for name in _names(step, 'objects')]
    group = masks.blender.group(scene, nodes, name=str(step.get('name') or 'Group'))
    return f'group {group.name}: {", ".join(node.name for node in nodes)}'


def step_join(scene, cont, step):
    nodes = [find_node(scene, cont, name) for name in _names(step, 'objects')]
    if len(nodes) < 2:
        raise EffectorInputError('objects: at least two objects to join; the first one takes the others')
    target = masks.blender.join(scene, nodes[0], nodes[1:])
    if step.get('name'):
        with scene.edit():
            target.name = masks.unique_name(scene, str(step['name']), cont)
    return f'joined into {target.name}: {", ".join(node.name for node in nodes[1:])}'


def step_separate(scene, cont, step):
    node = find_node(scene, cont, step.get('object'))
    made = masks.blender.separate(scene, node)
    return f'{node.name} separated: {", ".join(item.name for item in made) or "nothing to split"}'


def step_modifier(scene, cont, step):
    node = find_node(scene, cont, step.get('object'))
    action = str(step.get('action') or '')
    which = step.get('modifier')
    if isinstance(which, str) and which.strip().isdigit():
        which = int(which)
    if action == 'add':
        kind = str(step.get('type') or '').upper()
        if kind not in masks.blender.MODIFIER_TYPES:
            recipe = masks.blender.MODIFIER_RECIPES.get(kind)
            raise EffectorInputError(f'type is one of {", ".join(masks.blender.MODIFIER_TYPES)}, got {kind!r}'
                                     + (f'; instead: {recipe}' if recipe else ''))
        made = masks.blender.add_modifier(scene, node, kind, **_params(step))
        return f'{node.name}: modifier {made.get("index")} {made.get("name")} added'
    if action == 'set':
        masks.blender.set_modifier(scene, node, which, **_params(step))
        return f'{node.name}: modifier {which} set'
    if action == 'remove':
        masks.blender.remove_modifier(scene, node, which)
        return f'{node.name}: modifier {which} removed'
    if action == 'apply':
        masks.blender.apply_modifiers(scene, node)
        return f'{node.name}: modifiers applied, it is a mesh now'
    raise EffectorInputError(f'action is add, set, remove or apply, got {action!r}')


#: Материалы `set_material` → функция масок.
MATERIALS = ('STANDARD', 'GLASS', 'SHADOW_CATCHER')


def _face_slots(scene, node, faces, material):
    """Материал только граням `faces` (короткие имена): слот материала граней — как `polygon.material_index` фасада
    `bpy`; генератор схлопывается в редактируемый меш, стек и CAD — отказ. Своей функции у масок нет — просьба автору
    (письмо 12.11); появится — этот код уходит на неё."""
    payload = node.payload
    if isinstance(payload, (micro3d.CADBody, micro3d.ModifiedObject)):
        raise EffectorInputError(f'{node.name!r} has a modifier stack or a CAD history: apply it first '
                                 f'(apply_modifiers), then give faces their material')
    if not isinstance(payload, PolyMesh):
        scene.to_poly(node)
    pm = node.payload
    current = node.material
    slots = list(current.submaterials) if isinstance(current, micro3d.MultiMaterial) else [current]
    names = [getattr(slot, 'name', None) for slot in slots]
    index = names.index(material.name) if material.name in names else len(slots)
    if index == len(slots):
        slots.append(material)
    else:
        slots[index] = material
    rows = {fid: row for row, fid in enumerate(face_ids(pm))}
    picked = []
    for name in faces:
        hit = scene.names.lookup(name)
        if hit is None or hit[0] != node.id or hit[1] not in rows:
            have = ', '.join(sorted(scene.names.node_names(node).values()))
            raise EffectorInputError(f'{node.name!r} has no face {name!r} (its faces: {have})')
        picked.append(rows[hit[1]])
    with scene.edit():
        for row in picked:
            pm.f_material[row] = index
            if 'material_id' in pm.faces.keys():
                pm.faces.set(row, 'material_id', index)
        scene.set_transform(node)
    masks.blender.assign_materials(scene, node, slots)
    return index


def step_material(scene, cont, step):
    node = find_node(scene, cont, step.get('object'))
    kind = str(step.get('type') or 'STANDARD').upper()
    params = _params(step)
    name = str(step.get('material_name') or '') or None
    if kind == 'STANDARD':
        material = masks.blender.principled_material(**({'name': name} if name else {}), **params)
    elif kind == 'GLASS':
        material = masks.blender.glass_material(**({'name': name} if name else {}), **params)
    elif kind == 'SHADOW_CATCHER':
        material = masks.blender.shadow_catcher_material(**({'name': name} if name else {}))
    else:
        raise EffectorInputError(f'type is one of {", ".join(MATERIALS)}, got {step.get("type")!r}')
    faces = _names(step, 'faces') if step.get('faces') else []
    if faces:
        slot = _face_slots(scene, node, faces, material)
        return f'{node.name}: material {material.name} ({kind}) on faces {", ".join(faces)} (slot {slot})'
    masks.blender.assign_materials(scene, node, material)
    return f'{node.name}: material {getattr(material, "name", kind)} ({kind})'


def step_world(scene, cont, step):
    params = _params(step)
    masks.blender.set_world(scene, **params)
    return 'world set: ' + ', '.join(f'{key}' for key in params) if params else 'world set to defaults'


def step_camera(scene, cont, step):
    """Активная камера и (или) кадрирование объектов камерой (без камеры — добавится перспективная)."""
    lines = []
    camera = find_node(scene, cont, step['camera']) if step.get('camera') else scene.active_camera()
    if step.get('camera') and not step.get('frame'):
        if not isinstance(camera.payload, micro3d.Camera):
            raise EffectorInputError(f'{camera.name!r} is not a camera')
        scene.set_active_camera(camera)
        lines.append(f'active camera: {camera.name}')
    if step.get('frame'):
        if camera is not None and not isinstance(camera.payload, micro3d.Camera):
            raise EffectorInputError(f'{camera.name!r} is not a camera')
        if camera is None:
            camera = masks.blender.create_object(scene, 'CAMERA')
            scene.set_active_camera(camera)
            lines.append(f'added camera {camera.name}')
        names = _names(step, 'objects') if step.get('objects') else []
        if len(names) > 1:
            raise EffectorInputError('objects: one object to frame, or none for the whole scene (or group them first)')
        target = find_node(scene, cont, names[0]) if names else None
        fit = str(step.get('fit') or 'tight').lower()
        if fit not in ('tight', 'box', 'sphere'):
            raise EffectorInputError(f'fit is tight, box or sphere, got {step.get("fit")!r}')
        scene.frame_object(target, camera, margin=float(step.get('margin') or 1.15), fit=fit)
        lines.append(f'{camera.name} frames {target.name if target is not None else "the whole scene"}')
    if not lines:
        raise EffectorInputError('give a camera to make active, or objects to frame')
    return '\n'.join(lines)


def step_merge(scene, cont, step):
    """Влить другую сцену `.m3d` (байты `data`) под контейнер масок этой (`micro3d_masks.append_m3d`, как импорт
    файла): её объекты — под узлом `name`; поза узла — `location` / `rotation`."""
    data = step.get('data')
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise EffectorInputError('data: the bytes of the .m3d scene to merge')
    pose = _pose(step)
    name = str(step.get('name') or '')
    before = masks.scene_inventory(scene, cont)
    with scene.appending(cont):
        roots, renamed, report = masks.append_m3d(scene, cont, bytes(data), name=name, group=True)
        if not roots:
            return 'merged: the other scene is empty'
        root, = roots
        if pose:
            masks.blender.set_pose(scene, root, **pose)
        after = masks.scene_inventory(scene, cont)
        return masks.assembly_text(f'merged the other scene as {root.name} (destination settings kept)',
                                   before, after, renamed, report)



#: Вид вершины сплайна (как у Blender / 3ds Max) → вид либы.
VERTEX_KINDS = ('corner', 'bezier_corner', 'smooth', 'bezier')
#: Вершин в сплайне одного шага, не больше.
MAX_CURVE_POINTS = 4096


def _spline(rows, closed, steps, what):
    """Строки вершин `[x, y, z, вид?, ручка_вход?, ручка_выход?]` → `Spline` либы (координаты — в осях масок)."""
    if not isinstance(rows, (list, tuple)) or len(rows) < 2 or len(rows) > MAX_CURVE_POINTS:
        raise EffectorInputError(f'{what}: from 2 to {MAX_CURVE_POINTS} points')
    verts = []
    for number, row in enumerate(rows, 1):
        if not isinstance(row, (list, tuple)) or len(row) < 3:
            raise EffectorInputError(f'{what}, point {number}: x y z [kind] [in handle] [out handle]')
        kind = str(row[3]) if len(row) > 3 else 'corner'
        if kind not in VERTEX_KINDS:
            raise EffectorInputError(f'{what}, point {number}: kind is one of {", ".join(VERTEX_KINDS)}, got {kind!r}')
        handles = [tuple(float(v) for v in item) if item is not None else None for item in list(row[4:6]) + [None] * 2]
        verts.append(micro3d.SplineVertex(tuple(float(v) for v in row[:3]), kind, handles[0], handles[1]))
    return micro3d.Spline(verts, closed=closed, steps=steps)


def step_curve(scene, cont, step):
    """Сплайн или форма с дырами (арх §7.1 `create_curve`): узел-кривая под контейнером масок."""
    closed = bool(step.get('closed'))
    steps = int(step.get('steps') or 8)
    outer = _spline(step.get('points'), closed, steps, 'points')
    holes = [_spline(rows, True, steps, f'hole {n}') for n, rows in enumerate(step.get('holes') or (), 1)]
    if holes and not closed:
        raise EffectorInputError('holes need a closed outline: closed = true')
    payload = micro3d.Shape([outer, *holes]) if holes else outer
    with scene.edit():
        node = scene.add(payload, parent=cont, name=masks.unique_name(scene, str(step.get('name') or 'Curve'), cont))
    pose = _pose(step)
    if pose:
        masks.blender.set_pose(scene, node, **pose)
    return f'created {node.name} ({"shape with " + str(len(holes)) + " holes" if holes else "curve"}, ' \
           f'{len(outer.verts) if hasattr(outer, "verts") else len(step["points"])} points)'


def _contours(node, h):
    payload = node.payload
    if isinstance(payload, micro3d.Shape):
        splines = list(payload.splines)
    elif isinstance(payload, micro3d.Spline):
        splines = [payload]
    else:
        raise EffectorInputError(f'{node.name!r} is not a curve (create one with create_curve)')
    flat = [spline.flatten(h=h)[0] for spline in splines]
    return [[tuple(p) for p in points] for points in flat], splines[0]


#: Ось вращения словом → направление в осях масок.
AXES = {'X': (1.0, 0.0, 0.0), 'Y': (0.0, 1.0, 0.0), 'Z': (0.0, 0.0, 1.0)}
CURVE_OPERATIONS = ('EXTRUDE', 'REVOLVE', 'SWEEP', 'LOFT', 'APEX')


def step_curve_to_mesh(scene, cont, step):
    """Сетка из сплайна или формы (арх §7.1 `curve_to_mesh`): новый объект на месте кривой, без живых параметров."""
    from modules.graphics3d.lib.micro3d.mesh import builders
    node = find_node(scene, cont, step.get('object'))
    operation = str(step.get('operation') or '').upper()
    if operation not in CURVE_OPERATIONS:
        raise EffectorInputError(f'operation is one of {", ".join(CURVE_OPERATIONS)}, got {step.get("operation")!r}')
    contours, first = _contours(node, scene.h)
    outer, holes = contours[0], contours[1:]
    params = _params(step)
    caps = bool(params.get('caps', True))
    segments = int(params.get('segments', 1 if operation == 'EXTRUDE' else 32))
    if operation == 'EXTRUDE':
        mesh = builders.extrude(outer, height=float(params.get('height', 1.0)), segments=segments,
                                top_scale=float(params.get('top_scale', 1.0)), cap_bottom=caps, cap_top=caps,
                                holes=holes or None, h=scene.h)
    elif operation == 'REVOLVE':
        axis = str(params.get('axis', 'Z')).upper()
        if axis not in AXES:
            raise EffectorInputError(f'axis is X, Y or Z, got {params.get("axis")!r}')
        mesh = builders.revolve(outer, axis_dir=AXES[axis], segments=segments,
                                sector_deg=float(params.get('sector', 360.0)), profile_closed=first.closed, cap=caps, h=scene.h)
    elif operation == 'SWEEP':
        path_node = find_node(scene, cont, step.get('path'))
        path, path_first = _contours(path_node, scene.h)
        # сечение протяжки — плоское: берётся в плоскости XY кривой (Z отбрасывается), путь — 3D
        mesh = builders.sweep(path[0], [(p[0], p[1]) for p in outer], path_closed=path_first.closed,
                              twist_deg=float(params.get('twist', 0.0)), scale=float(params.get('scale', 1.0)),
                              cap=caps, h=scene.h)
    elif operation == 'LOFT':
        second, _ = _contours(find_node(scene, cont, step.get('second')), scene.h)
        if len(second[0]) != len(outer):
            raise EffectorInputError(f'loft needs rings with equal point counts: {len(outer)} and {len(second[0])}')
        points, tris = builders.loft_strip(outer, second[0], closed=first.closed, h=scene.h)
        mesh = ([value for point in points for value in point], list(tris))
    else:
        apex = params.get('apex')
        if apex is None:
            centre = [sum(p[i] for p in outer) / len(outer) for i in range(3)]
            apex = (centre[0], centre[1], centre[2] + float(params.get('height', 1.0)))
        positions, indices = micro3d.to_apex(outer, apex=tuple(float(v) for v in apex), cap=caps, h=scene.h)[:2]
        mesh = (positions, indices)
    name = masks.unique_name(scene, str(step.get('name') or f'{node.name}_mesh'), cont)
    place = dict(parent=node.parent, name=name, translation=node.translation, rotation=node.rotation, scale=node.scale)
    with scene.edit():
        # построители отдают PolyMesh, лофт и сведение в точку — треугольники (точки, индексы)
        made = scene.add_mesh(*mesh, **place) if isinstance(mesh, tuple) else scene.add(mesh, **place)
    return f'created {made.name} from {node.name} ({operation.lower()})'


#: Текстуры `set_texture`, входы материала и проекции (имена Blender / 3ds Max).
TEXTURES = ('CHECKER', 'NOISE', 'GRADIENT', 'IMAGE')
TEXTURE_INPUTS = ('base_color', 'roughness', 'metallic', 'emission_color', 'normal')
MAPPINGS = {'UV': 'UVMap', 'XYZ': 'XYZMap', 'PLANAR': 'PlanarMap', 'BOX': 'BoxMap', 'CYLINDRICAL': 'CylindricalMap',
            'SPHERICAL': 'SphericalMap', 'SCREEN': 'ScreenMap', 'DIRECTION': 'DirectionMap'}


def step_texture(scene, cont, step):
    """Текстура во вход материала объекта (арх §7.4 `set_texture`): прочие числа материала — как были."""
    node = find_node(scene, cont, step.get('object'))
    kind = str(step.get('texture') or '').upper()
    if kind not in TEXTURES:
        raise EffectorInputError(f'texture_type is one of {", ".join(TEXTURES)}, got {step.get("texture")!r}')
    target = str(step.get('input') or 'base_color')
    if target not in TEXTURE_INPUTS:
        raise EffectorInputError(f'input is one of {", ".join(TEXTURE_INPUTS)}, got {target!r}')
    params = _params(step)
    mapping_name = str(step.get('mapping') or 'UV').upper()
    if mapping_name not in MAPPINGS:
        raise EffectorInputError(f'mapping is one of {", ".join(MAPPINGS)}, got {step.get("mapping")!r}')
    if kind == 'CHECKER':
        texture = micro3d.CheckerTexture(**params)
    elif kind == 'NOISE':
        texture = micro3d.NoiseTexture(**params)
    elif kind == 'GRADIENT':
        # linear — по первой координате проекции, radial — по расстоянию от начала (Gradient либы)
        texture = micro3d.Gradient(mapping=getattr(micro3d, MAPPINGS[mapping_name])(), **params)
    else:
        data = step.get('data')
        if not isinstance(data, (bytes, bytearray)) or not data:
            raise EffectorInputError('image: an attachment or a file with a png, jpeg, hdr or exr picture')
        texture = micro3d.ImageTexture.from_bytes(bytes(data), h=scene.h, mapping=getattr(micro3d, MAPPINGS[mapping_name])(),
                                                  **params)
    if target == 'normal':
        texture = micro3d.NormalMap(texture)
    settings = masks.blender.material_settings(node.material) if node.material is not None else {}
    lost = [key for key, value in settings.items() if value in ('texture', 'graph') and key != target]
    kept = {key: value for key, value in settings.items()
            if key in MATERIAL_KEYS and value not in ('texture', 'graph')}
    kept[target] = texture
    masks.blender.assign_materials(scene, node, masks.blender.principled_material(**kept))
    note = f'{node.name}: {kind.lower()} texture in {target} ({mapping_name.lower()} mapping)'
    return note + (f'; texture or graph inputs dropped from: {", ".join(lost)}' if lost else '')


#: Ключи Principled, которые переносятся при замене одного входа.
MATERIAL_KEYS = ('name', 'base_color', 'metallic', 'roughness', 'ior', 'alpha', 'transmission', 'emission_color',
                 'emission_strength', 'normal', 'alpha_mode')


#: Узлы графа материала (арх §7.4 `set_material_nodes`): вид → (класс узла либы, входы по порядку конструктора).
GRAPH_NODES = {'const': ('Const', ('value',)), 'attr': ('Attr', ('key', 'table', 'default')),
               'component': ('Component', ('value', 'index', 'default')), 'lerp': ('Lerp', ('a', 'b', 't')),
               'mul': ('Mul', ('a', 'b')), 'add': ('Add', ('a', 'b')), 'diffuse': ('DiffuseNode', ('color',)),
               'ggx': ('GGXNode', ('f0', 'roughness')), 'mix': ('MixNode', ('a', 'b', 'w')),
               'layer': ('LayerNode', ('top', 'bottom')),
               'standard_stack': ('StandardStackNode', ('base_color', 'metallic', 'roughness', 'transmission', 'ior')),
               'dielectric': ('DielectricNode', ('ior', 'roughness', 'tint')),
               'medium': ('MediumNode', ('ior', 'absorption')),
               'tex': ('Tex', ('texture',)), 'normal_map': ('NormalMap', ('texture', 'strength'))}
#: Входы, которые узел берёт значением как есть (не узлом графа).
GRAPH_PLAIN = {'key', 'table', 'index', 'default'}
#: Выходы материала узлами (корень графа).
GRAPH_OUTPUTS = ('surface', 'emission', 'opacity', 'normal', 'medium')
#: Узлов в одном графе, не больше.
MAX_GRAPH_NODES = 256


def _graph_texture(spec, name):
    """Текстура узла `tex`: `{type: checker | noise | gradient, …параметры}`."""
    if not isinstance(spec, dict) or str(spec.get('type', '')).lower() not in ('checker', 'noise', 'gradient'):
        raise EffectorInputError(f'node {name}: texture is {{type: checker | noise | gradient, …}}, got {spec!r}')
    params = {key: tuple(value) if isinstance(value, list) else value for key, value in spec.items() if key != 'type'}
    kind = str(spec['type']).lower()
    return {'checker': micro3d.CheckerTexture, 'noise': micro3d.NoiseTexture, 'gradient': micro3d.Gradient}[kind](
        **params)


def build_graph(spec):
    """Структура `{nodes: {имя: {type, входы…}}, outputs: {выход: имя узла или значение}}` → выходы материала.
    Вход узла — имя другого узла (строка из перечня узлов) или значение (число, список, строка-ключ). Кольцо имён —
    отказ (ссылка на ещё строящийся узел)."""
    from modules.graphics3d.lib.micro3d.materials import graph
    nodes = spec.get('nodes') or {}
    outputs = spec.get('outputs') or {}
    if not isinstance(nodes, dict) or not isinstance(outputs, dict) or not outputs:
        raise EffectorInputError('nodes: {nodes: {name: {type: …, inputs…}}, outputs: {surface: name, …}}')
    if len(nodes) > MAX_GRAPH_NODES:
        raise EffectorInputError(f'nodes: at most {MAX_GRAPH_NODES} nodes in one graph')
    built, building = {}, set()

    def value(item, where):
        if isinstance(item, str) and item in nodes:
            return node(item)
        return graph.Const(tuple(item) if isinstance(item, list) else item)

    def node(name):
        if name in built:
            return built[name]
        if name in building:
            raise EffectorInputError(f'node {name}: the graph loops back to it')
        building.add(name)
        item = nodes[name]
        kind = str(item.get('type', '')).lower() if isinstance(item, dict) else ''
        if kind not in GRAPH_NODES:
            raise EffectorInputError(f'node {name}: type is one of {", ".join(GRAPH_NODES)}, got {kind!r}')
        cls, order = GRAPH_NODES[kind]
        unknown = set(item) - set(order) - {'type'}
        if unknown:
            raise EffectorInputError(f'node {name} ({kind}): inputs are {", ".join(order)}; unknown: '
                                     f'{", ".join(sorted(unknown))}')
        args = {}
        for key in order:
            if key not in item:
                continue
            raw = item[key]
            if kind == 'const':
                args[key] = tuple(raw) if isinstance(raw, list) else raw
            elif key == 'texture':
                args[key] = node(raw) if isinstance(raw, str) and raw in nodes else _graph_texture(raw, name)
            elif key in GRAPH_PLAIN:
                args[key] = raw
            else:
                args[key] = value(raw, name)
        try:
            built[name] = getattr(graph, cls)(**args)
        except TypeError as error:
            raise EffectorInputError(f'node {name} ({kind}): {error}') from error
        building.discard(name)
        return built[name]

    out = {}
    for key, item in outputs.items():
        if key not in GRAPH_OUTPUTS:
            raise EffectorInputError(f'outputs: one of {", ".join(GRAPH_OUTPUTS)}, got {key!r}')
        out[key] = value(item, key)
    return out


def step_material_nodes(scene, cont, step):
    node = find_node(scene, cont, step.get('object'))
    outputs = build_graph(step.get('graph') or {})
    material = micro3d.Material(name=str(step.get('material_name') or 'Material'), **outputs)
    masks.blender.assign_materials(scene, node, material)
    return f'{node.name}: material {material.name} from a graph ({", ".join(outputs)})'


#: Копий одним шагом, не больше.
MAX_COPIES = 256


STEPS = {'extrude': step_extrude, 'inset': step_inset, 'bevel': step_bevel, 'bridge': step_bridge,
         'move': step_move, 'boolean': step_boolean, 'delete': step_delete, 'cleanup': step_cleanup,
         'check_settings': step_check_settings, 'create': step_create, 'modify': step_modify,
         'cad_create_part': step_cad_create_part, **CAD_STEPS,
         'duplicate': step_duplicate, 'group': step_group, 'join': step_join, 'separate': step_separate,
         'modifier': step_modifier, 'material': step_material, 'world': step_world, 'camera': step_camera,
         'merge': step_merge, 'curve': step_curve, 'curve_to_mesh': step_curve_to_mesh,
         'texture': step_texture, 'material_nodes': step_material_nodes}


def _settle(scene, poses):
    """Генераторы, ставшие мешем на шаге, — поправку осей в вершины (`micro3d_masks.settle_fix`)."""
    for node, pose in poses:
        if pose.fix and not masks.needs_fix(node.payload) and node.parent is not None:
            with scene.edit():
                masks.settle_fix(scene, node, pose)


def _changed_names(reports):
    """Имена объектов, которые шаги создали или изменили (по событиям отчётов)."""
    out = set()
    for rep in reports:
        for event in getattr(rep, 'events', ()):
            node = event.get('node')
            name = getattr(node, 'name', node)
            if isinstance(name, str) and name:
                out.add(name)
    return out


def contact_lines(scene, nodes=None):
    """Filter by live node identity before exact geometry queries."""
    wording = Wording()
    return [wording.contact_text(contact) for contact in scene.contacts(nodes=nodes)]


#: Строка грани в отчёте масок: «+ 4L8 sky blue next to: …», «~ 3 olive …», «− 4B orange», «÷ 3 olive … → …»
#: (грань разрезана).
FACE_SIGNS = ('+ ', '~ ', '\u2212 ', '\u00f7 ')
#: Заголовок объекта в отчёте масок: «object "horiz":».
OBJECT_HEADER = re.compile(r'^\s*object "(.+)":\s*$')


def _face_line(line):
    return line.lstrip().startswith(FACE_SIGNS)


def compact_report(text, limit, tail):
    """Отчёт правки длиннее `limit` строк о гранях → грани сводкой по объекту, прочее как есть, в конце — `tail`
    последних строк полного отчёта (решение владельца 13.11: на крупной правке список граней — сотни строк, находки и
    касания в конце тонут). Не длиннее — `None` (отчёт идёт целиком)."""
    lines = text.splitlines()
    faces = sum(1 for line in lines if _face_line(line))
    if limit <= 0 or faces <= limit:
        return None
    out, summaries, current = [], [], None
    for line in lines:
        if OBJECT_HEADER.match(line):
            out.append(line)
            current = {'+': [], '~': [], '−': [], '÷': [], 'at': len(out)}
            summaries.append(current)
            out.append(None)
            continue
        if _face_line(line):
            words = line.split()
            if current is not None and len(words) > 1:
                current[words[0]].append(words[1])
                continue
        out.append(line)
    for kinds in summaries:
        parts = []
        for sign in ('+', '~', '\u00f7', '\u2212'):
            names = kinds[sign]
            if names:
                shown = ', '.join(names) if len(names) <= 4 else f'{names[0]} … {names[-1]}'
                parts.append(f'{sign} {len(names)} ({shown})')
        out[kinds['at']] = '  faces: ' + (' · '.join(parts) if parts else 'none')
    body = [line for line in out if line is not None]
    end = [f'  {line}' for line in lines[-tail:]] if tail > 0 else []
    return body, faces, end


def _volumes(scene, cont, names):
    """Объём или причина отсутствия измерения для каждого найденного геометрического объекта."""
    out = {}
    with masks.using(scene):
        for node in scene.iter_nodes(cont):
            if node is not cont and node.name in names and is_geometry(node.payload):
                measure = scene.measure(node)
                if measure.volume is not None:
                    out[node.name] = f'{measure.volume:.6g}', measure.method
                else:
                    reason = (f'{measure.open_edges} open edges, {measure.nonmanifold_edges} non-manifold edges'
                              if measure.construction_ok else 'incomplete construction')
                    out[node.name] = f'unavailable ({reason})', None
    return out


@contextmanager
def _loaded(data, ceiling, h):
    """Open a private scene on the request meter, including the root and the decoder."""
    scene = micro3d.Scene(limits=ceiling, _h=h)
    with scene._process(shared=h):
        decode_m3d(data, limits=ceiling, scene_factory=lambda limits: scene)
        yield scene


class ApplySession(Micro3dSession):
    """Сцена `.m3d` + шаги → новая версия; отчёт и диагностика — в мете."""

    async def run(self, input, parameters, caught):
        steps = parameters['steps']
        if not isinstance(steps, (list, tuple)) or not steps:
            raise EffectorInputError('steps: a non-empty list of steps {op: …}')
        mark_progress('loading input scene')
        data = await body(input)
        ceiling = limits(parameters)
        h = micro3d.Homeostasis(ceiling)
        with _loaded(data, ceiling, h) as scene:
            return self._apply(scene, data, parameters, caught, steps)

    def _apply(self, scene, data, parameters, caught, steps):
        cont = masks.container(scene)
        reports, notes = [], []
        with masks.using(scene):
            for number, step in enumerate(steps, 1):
                op = str(step.get('op', '')) if isinstance(step, dict) else ''
                action = STEPS.get(op)
                if action is None:
                    raise EffectorInputError(f'step {number}: op is one of {", ".join(STEPS)}, got {op!r}')
                subject = step.get('object') or step.get('part') or step.get('name') or step.get('type') or ''
                stage = f'step {number}/{len(steps)}: {op} {subject}'.rstrip()
                mark_progress(stage)
                poses = [(node, masks.Pose.read(node)) for node in scene.iter_nodes(cont) if node is not cont]
                try:
                    with scene.track() as rep:
                        note = action(scene, cont, step)
                        _settle(scene, poses)
                        mark_progress(f'{stage}: collecting geometry changes')
                except EffectorInputError as error:
                    raise EffectorInputError(f'step {number} ({op}): {error.text}') from error
                except STEP_ERRORS as error:
                    if isinstance(error, LimitExceededError):
                        words = str(error)
                    elif op in CAD_STEPS:
                        # Объяснение CAD содержит геометрическую причину и способы сузить запрос.
                        hint = getattr(error, 'hint', None)
                        words = f'{error}\n{hint}' if hint else str(error)
                    else:
                        detail = str(error)
                        hint = masks.blender.refusal_text(error)
                        words = f'{detail}\n{hint}' if hint and hint != detail else detail
                    raise EffectorInputError(f'step {number} ({op}): {words}') from error
                reports.append(rep)
                if note:
                    notes.append(note)
        mark_progress('formatting change report')
        with scene._process() as h:
            parts = [masks.ReportTextEN().format(rep, h).rstrip() for rep in reports]
        changed = _changed_names(reports)
        if changed:
            mark_progress('checking contacts of changed objects')
            events = [e for report in reports for e in report.events]
            ids = {e['node_id'] for e in events if e.get('node_id') is not None}
            by_name = {e['node'] for e in events if e.get('node_id') is None and isinstance(e.get('node'), str)}
            affected = [n for n in scene.iter_nodes(cont) if is_geometry(n.payload)
                        and (n.id in ids or n.name in by_name)]
            contacts = contact_lines(scene, nodes=affected) if affected else []
            if len(contacts) > 8:
                contacts = contacts[:8] + [f'+{len(contacts) - 8} pairs. Full list: analyze_model on this version.']
            parts.append('contacts of the changed objects:\n' + '\n'.join(f'  {line}' for line in contacts)
                         if contacts else NO_CONTACTS)
        text = '\n\n'.join(part for part in parts if part)
        short = compact_report(text, int(parameters['compact_faces']), int(parameters['compact_tail']))
        if short is not None:
            mark_progress('measuring changed geometry for the report')
            text = self._shortened(short, data, parameters, scene, cont, changed)
        text = '\n\n'.join(part for part in [*notes, text] if part)
        mark_progress('encoding output scene')
        chunk = DetachedBinaryChunk(encode_m3d(scene), type_hint=formats.M3D.hint,
                                    extension=formats.M3D.extensions[0])
        chunk.meta.set(AREA_SEMILOCAL, REPORT_KEY, {'text': text, 'warnings': caught.texts(checks_reported=True)})
        chunk.meta.set(AREA_SEMILOCAL, SCENE_REVISION_KEY, True)
        return chunk

    @staticmethod
    def _shortened(short, data, parameters, scene, cont, changed):
        """Сжатый отчёт: пометка, объёмы изменённых тел «было → стало», отчёт со сводкой граней, конец полного."""
        body, faces, end = short
        lines = [f'the report is shortened: {faces} face lines became a summary per object; every face of an object '
                 f'— get_object_info']
        after = _volumes(scene, cont, changed)
        with scene.h.scope(), _loaded(data, limits(parameters), scene.h) as before_scene:
            before = _volumes(before_scene, masks.container(before_scene, create=False), changed)
        if before or after:
            volumes = []
            for name in sorted(before.keys() | after.keys()):
                a,source = before.get(name, ("absent", None))
                b,target = after.get(name, ("absent", None))
                methods = [method for method in (source, target) if method]
                label = " → ".join(dict.fromkeys(methods))
                if "mesh" in methods:
                    label = label.replace("mesh", "mesh approximation")
                volumes.append(f'{name} {a} → {b}' + (f' ({label})' if label else ''))
            lines.append('volume, scene units\u00b3: ' + '; '.join(volumes))
        lines += body
        if end:
            lines += ['', f'the last {len(end)} lines of the full report:'] + end
        return '\n'.join(lines)


class DiagnosticsSession(Micro3dSession):
    """Сцена → меры тел, все касания и пересечения, проверка сцены — текстом по-английски (`text`) и числами
    (`bodies`, `contacts`, `findings`). `object` — только это тело и его касания."""

    async def run(self, input, parameters, caught):
        scene = scene_of(await body(input), input.type_hint, parameters)
        cont = masks.container(scene, create=False)
        name = str(parameters['object'] or '')
        with masks.using(scene), scene._diagnostic_pass():
            if name:
                node = find_node(scene, cont, name)
                bodies = [node]
            else:
                bodies = [node for node in scene.iter_nodes(cont) if node is not cont and is_geometry(node.payload)]
            measures = [str(scene.measure(node)) for node in bodies]
            contacts = contact_lines(scene, nodes=bodies if name else None)
            found = [item for item in scene.check_scene() if getattr(item, 'severity', '') == 'warning']
            findings = [masks.finding_text(item) for item in found]
            kinds = sorted({str(item.code) for item in found})
        scope = f'bodies and contact pairs for {name}. Checks cover the whole scene.' if name else 'Whole scene.'
        lines = [scope, 'bodies:'] + [f'  {line}' for line in measures or ['none']]
        lines += ['contacts:'] + [f'  {line}' for line in contacts or ['none detected at the current tolerance']]
        check_title = 'check (scene defaults):' if parameters.get('camera') else 'check:'
        skipped = scene.check.omissions()
        lines.append(check_title)
        if skipped:
            lines.append('  Checks skipped: ' + ', '.join(skipped))
        lines += [f'  {line}' for line in findings]
        if not findings and scene.check.enabled:
            lines.append('  no problems found in enabled checks')
        lines += [f'warning: {line}' for line in caught.texts(checks_reported=True)]
        if parameters.get('camera'):
            with lib_axes(scene), scene._process() as budget, budget.scope():
                lines.extend(camera_report(scene, parameters['camera'], name, parameters['width'], parameters['height']))
        return {'text': '\n'.join(lines), 'bodies': len(measures), 'contacts': len(contacts),
                'findings': len(findings), 'kinds': kinds}


#: Показатели сцены `analyzer_model_measure` (они же — имена показателей утверждения `scene.measure`, арх §11).
MEASURES = ('nodes', 'bodies', 'triangles', 'vertices', 'faces', 'materials', 'textures', 'lights', 'cameras',
            'width', 'height', 'depth', 'volume', 'area', 'closed', 'cad_bodies',
            'volume_available', 'measured_by_formula', 'measured_by_boundary',
            'measured_by_integration', 'measured_by_mesh')


def _textures(material, seen):
    for value in vars(material).values() if hasattr(material, '__dict__') else ():
        if isinstance(value, micro3d.Texture):
            seen.add(id(value))
    for name in getattr(type(material), '__slots__', ()):
        value = getattr(material, name, None)
        if isinstance(value, micro3d.Texture):
            seen.add(id(value))


class MeasureSession(Micro3dSession):
    """Сцена → показатели (арх §9): узлы, тела, треугольники, вершины, грани, материалы, текстуры, лампы, камеры,
    габарит сцены (ширина X, глубина Y, высота Z — в осях масок, в единицах сцены), суммарные объём и площадь тел,
    замкнуты ли все тела, CAD-тела. `object` — показатели одного тела."""

    async def run(self, input, parameters, caught):
        scene = scene_of(await body(input), input.type_hint, parameters)
        cont = masks.container(scene, create=False)
        name = str(parameters['object'] or '')
        with masks.using(scene):
            nodes = [find_node(scene, cont, name)] if name else [
                node for node in scene.iter_nodes(cont) if node is not cont]
            bodies = [node for node in nodes if is_geometry(node.payload)]
            measures = [scene.measure(node) for node in bodies]
            materials, textures = set(), set()
            for node in nodes:
                if node.material is not None:
                    materials.add(id(node.material))
                    _textures(node.material, textures)
            boxes = [m.box for m in measures if m.box is not None]
        available = bool(measures) and all(m.volume is not None for m in measures)
        low = [min(box[0][i] for box in boxes) for i in range(3)] if boxes else [0.0] * 3
        high = [max(box[1][i] for box in boxes) for i in range(3)] if boxes else [0.0] * 3
        return {'nodes': len(nodes), 'bodies': len(bodies), 'triangles': sum(m.triangles for m in measures),
                'vertices': sum(int(getattr(node.payload, 'vertex_count', 0) or 0) for node in bodies),
                'faces': sum(m.faces for m in measures), 'materials': len(materials), 'textures': len(textures),
                'lights': sum(1 for node in nodes if isinstance(node.payload, micro3d.Light)),
                'cameras': sum(1 for node in nodes if isinstance(node.payload, micro3d.Camera)),
                'width': round(high[0] - low[0], 9), 'depth': round(high[1] - low[1], 9),
                'height': round(high[2] - low[2], 9),
                'volume': math.fsum(m.volume for m in measures) if available else None,
                'volume_available': available,
                'area': math.fsum(m.area for m in measures),
                'closed': bool(measures) and all(m.closed for m in measures),
                'cad_bodies': sum(isinstance(node.payload, micro3d.CADBody) for node in bodies),
                **{'measured_by_' + method: sum(m.method == method for m in measures)
                   for method in ('formula', 'boundary', 'integration', 'mesh')}}


def sharp_edges(scene, node, angle):
    """Рёбра узла острее порога `angle` (градусы) — именами `K-M` пар граней, как их ждёт `bevel_edges`; граничное
    ребро (открытый край) — `K-open` (угол 180°). Выделение — `select_edges_by_angle` либы (то же, что у модификатора
    фаски), имена граней — реестр сцены. Публичного «рёбра по углу именами» у либы нет — просьба автору (письмо 12.11);
    появится — этот код уходит на неё."""
    payload = node.payload
    pm = payload if isinstance(payload, PolyMesh) else getattr(payload, 'mesh', None)
    if not isinstance(pm, PolyMesh):
        raise EffectorInputError(f'{node.name!r} has no polygon faces to pick edges from (a CAD body or a modifier '
                                 f'stack: apply it first)')
    short = scene.names.node_names(node)
    ids = face_ids(pm)
    names = []
    with scene._process() as h:
        edges = micro3d.select_edges_by_angle(pm, angle, h=h)
    for he in sorted(edges.indices):
        twin = pm.he_twin[he]
        first = short.get(ids[pm.he_face[he]], '?')
        second = short.get(ids[pm.he_face[twin]], '?') if twin >= 0 else 'open'
        pair = sorted((first, second), key=lambda word: (word == 'open', len(word), word))
        names.append('-'.join(pair))
    return sorted(set(names), key=lambda word: (len(word), word))


class EdgesSession(Micro3dSession):
    """Сцена → рёбра объекта острее порога именами `K-M` (`value`) и текстом (`text`)."""

    async def run(self, input, parameters, caught):
        scene = scene_of(await body(input), input.type_hint, parameters)
        cont = masks.container(scene, create=False)
        angle = float(parameters['angle'])
        if not 0 < angle <= 180:
            raise EffectorInputError(f'angle: degrees above 0 and up to 180, got {angle:g}')
        with masks.using(scene):
            node = find_node(scene, cont, str(parameters['object'] or ''))
            names = sharp_edges(scene, node, angle)
        text = (f'{node.name}: {len(names)} edges at {angle:g}° or sharper: {", ".join(names)}' if names
                else f'{node.name}: no edge is {angle:g}° or sharper')
        return {'value': names, 'text': text}


def effectors(settings):
    multiplier = multiplier_field(settings.limits.multiplier)
    return [
        sketch_svg_effector(settings),
        Processor(name='processor_model_apply', session=ApplySession, execution=EXECUTION_POOL_ONLY,
                  types=(formats.M3D.hint,),
                  parameters=(Field('steps', 'list'),
                              Field('compact_faces', 'int', default=settings.report.compact_faces),
                              Field('compact_tail', 'int', default=settings.report.compact_tail), multiplier),
                  cost=CODEC_COST, max_duration=CODEC_DURATION),
        Analyzer(name='analyzer_model_measure', session=MeasureSession, execution=EXECUTION_POOL_ONLY,
                 input_types=formats.MODEL_HINTS, parameters=(Field('object', 'str', default=''), multiplier),
                 output_schema=Schema(tuple(Field(name, 'bool' if name in ('closed', 'volume_available') else
                                                  'any' if name == 'volume' else
                                                  'float' if name in ('width', 'height', 'depth', 'area')
                                                  else 'int') for name in MEASURES)),
                 routable=False, cost=CODEC_COST, max_duration=CODEC_DURATION),
        Analyzer(name='analyzer_model_edges', session=EdgesSession, execution=EXECUTION_POOL_ONLY,
                 input_types=formats.MODEL_HINTS,
                 parameters=(Field('object', 'str'), Field('angle', 'float', default=float(settings.mesh.edge_angle)),
                             multiplier),
                 output_schema=Schema((Field('value', 'list'), Field('text', 'str'))),
                 routable=False, cost=CODEC_COST, max_duration=CODEC_DURATION),
        Analyzer(name='analyzer_model_check', session=DiagnosticsSession, execution=EXECUTION_POOL_ONLY,
                 input_types=formats.MODEL_HINTS, parameters=(Field('object', 'str', default=''), Field('camera', 'str', default=''),
                             Field('width', 'int', default=settings.render.resolution_x),
                             Field('height', 'int', default=settings.render.resolution_y), multiplier),
                 output_schema=Schema((Field('text', 'str'), Field('bodies', 'int'), Field('contacts', 'int'),
                                       Field('findings', 'int'), Field('kinds', 'list'))),
                 routable=False, cost=CODEC_COST, max_duration=CODEC_DURATION),
    ]
