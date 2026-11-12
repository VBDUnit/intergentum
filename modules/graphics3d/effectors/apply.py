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
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import EXECUTION_POOL_ONLY, Analyzer, EffectorInputError, Field, Processor, Schema
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.graphics3d import formats
from modules.graphics3d.effectors.common import (CODEC_COST, CODEC_DURATION, Micro3dSession, body, find_node,
                                                 limits, multiplier_field)
from modules.graphics3d.effectors.views import scene_of
from modules.graphics3d.lib import micro3d
from modules.graphics3d.lib import micro3d_masks as masks
from modules.graphics3d.lib.micro3d.core.errors import (DecodeError, LimitExceededError, MalformedError,
                                                         UnsupportedError)
from modules.graphics3d.lib.micro3d.io.m3d import decode_m3d, encode_m3d
from modules.graphics3d.lib.micro3d.scene.entity import is_geometry
from modules.graphics3d.lib.micro3d.scene.messages import Wording

#: Отчёт действия в мете результата (тот же ключ и вид, что у кодеков: `{text, warnings}`).
REPORT_KEY = 'graphics3d.report'
#: Булеан словами Blender → операция либы.
BOOLEAN_OPS = {'UNION': 'union', 'DIFFERENCE': 'difference', 'INTERSECT': 'intersection'}
#: Ошибки либы по вине входа на шаге: отказ словами, не поломка.
STEP_ERRORS = (MalformedError, UnsupportedError, DecodeError, LimitExceededError)
#: Пусто после правки — так и пишется (без «changes: …» пустого отчёта).
NO_CONTACTS = 'contacts of the changed objects: none'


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
    scene.boolean(target, tool, BOOLEAN_OPS[operation])


def step_delete(scene, cont, step):
    """Удалить объекты с потомками (канон §7.1 `delete_object`); `object` — имя или перечень."""
    names = step.get('object')
    names = [names] if isinstance(names, str) else list(names or ())
    for node in [find_node(scene, cont, name) for name in names] or [find_node(scene, cont, '')]:
        if node.parent is not None:
            masks.blender.delete(scene, node, children=True)


STEPS = {'extrude': step_extrude, 'inset': step_inset, 'bevel': step_bevel, 'bridge': step_bridge,
         'move': step_move, 'boolean': step_boolean, 'delete': step_delete}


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


def contact_lines(scene, only=None):
    """Касания, пересечения и вложения тел словами либы (тела — именем и цветом, как на картинке разметки);
    `only` — оставить пары, где есть хоть одно из этих имён."""
    wording = Wording()
    lines = []
    for contact in scene.contacts():
        names = {str(contact.a.get('node', '')), str(contact.b.get('node', ''))}
        if only is not None and not names & only:
            continue
        lines.append(wording.contact_text(contact))
    return lines


class ApplySession(Micro3dSession):
    """Сцена `.m3d` + шаги → новая версия; отчёт и диагностика — в мете."""

    async def run(self, input, parameters, caught):
        steps = parameters['steps']
        if not isinstance(steps, (list, tuple)) or not steps:
            raise EffectorInputError('steps: a non-empty list of steps {op: …}')
        scene = decode_m3d(await body(input), limits=limits(parameters)).scene
        cont = masks.container(scene, create=False)
        if cont is None:
            raise EffectorInputError('the scene has no objects container: open or import it with the 3D tools first')
        reports = []
        with masks.using(scene):
            for number, step in enumerate(steps, 1):
                op = str(step.get('op', '')) if isinstance(step, dict) else ''
                action = STEPS.get(op)
                if action is None:
                    raise EffectorInputError(f'step {number}: op is one of {", ".join(STEPS)}, got {op!r}')
                poses = [(node, masks.Pose.read(node)) for node in scene.iter_nodes(cont) if node is not cont]
                try:
                    with scene.track() as rep:
                        action(scene, cont, step)
                        _settle(scene, poses)
                except STEP_ERRORS as error:
                    words = masks.blender.refusal_text(error) or str(error)
                    raise EffectorInputError(f'step {number} ({op}): {words}') from error
                reports.append(rep)
        parts = [masks.ReportTextEN().format(rep).rstrip() for rep in reports]
        changed = _changed_names(reports)
        if changed:
            contacts = contact_lines(scene, only=changed)
            parts.append('contacts of the changed objects:\n' + '\n'.join(f'  {line}' for line in contacts)
                         if contacts else NO_CONTACTS)
        chunk = DetachedBinaryChunk(encode_m3d(scene), type_hint=formats.M3D.hint,
                                    extension=formats.M3D.extensions[0])
        chunk.meta.set(AREA_SEMILOCAL, REPORT_KEY, {'text': '\n\n'.join(part for part in parts if part),
                                                    'warnings': caught.texts()})
        return chunk


class DiagnosticsSession(Micro3dSession):
    """Сцена → меры тел, все касания и пересечения, проверка сцены — текстом по-английски (`text`) и числами
    (`bodies`, `contacts`, `findings`). `object` — только это тело и его касания."""

    async def run(self, input, parameters, caught):
        scene = scene_of(await body(input), input.type_hint, parameters)
        cont = masks.container(scene, create=False)
        name = str(parameters['object'] or '')
        only = None
        with masks.using(scene):
            if name:
                node = find_node(scene, cont, name)
                bodies = [node]
                only = {name}
            else:
                bodies = [node for node in scene.iter_nodes(cont) if node is not cont and is_geometry(node.payload)]
            measures = [str(scene.measure(node)) for node in bodies]
            contacts = contact_lines(scene, only=only)
            findings = [masks.finding_text(item) for item in scene.check_scene()
                        if getattr(item, 'severity', '') == 'warning']
        lines = ['bodies:'] + [f'  {line}' for line in measures or ['none']]
        lines += ['contacts:'] + [f'  {line}' for line in contacts or ['none: no body touches another']]
        lines += ['check:'] + [f'  {line}' for line in findings or ['no problems found']]
        lines += [f'warning: {line}' for line in caught.texts()]
        return {'text': '\n'.join(lines), 'bodies': len(measures), 'contacts': len(contacts),
                'findings': len(findings)}


def effectors(settings):
    multiplier = multiplier_field(settings.limits.multiplier)
    return [
        Processor(name='processor_model_apply', session=ApplySession, execution=EXECUTION_POOL_ONLY,
                  types=(formats.M3D.hint,), parameters=(Field('steps', 'list'), multiplier),
                  cost=CODEC_COST, max_duration=CODEC_DURATION),
        Analyzer(name='analyzer_model_check', session=DiagnosticsSession, execution=EXECUTION_POOL_ONLY,
                 input_types=formats.MODEL_HINTS, parameters=(Field('object', 'str', default=''), multiplier),
                 output_schema=Schema((Field('text', 'str'), Field('bodies', 'int'), Field('contacts', 'int'),
                                       Field('findings', 'int'))),
                 routable=False, cost=CODEC_COST, max_duration=CODEC_DURATION),
    ]
