# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Новая сцена и тестовый рендер (арх §6.1, §7.1, §7.5, §9) — тело тула либу в процессе системы не зовёт (§7.0), эти
два эффектора делают работу в пуле.

- `generator_model_scene` → `model/x-m3d`: пустая сцена — контейнер масок (позы тулов и скриптов — в осях масок,
  `micro3d_masks.scene`) и единицы `unit` (метров в единице сцены). Своей лампы и камеры нет: рендер без ламп берёт
  стандартный свет, без камеры — ракурс 3/4.
- `converter_model_render` → `image/bgra8` (не маршрутизируемый): тестовый рендер (картинка цикла агента, ТЗ захода 2
  v2 §2.3) — рендерер видеокарты (`hardware`; политика резерва задаётся `scanline_fallback`) или сканлайн;
  разметка граней, поверхностей, деталей или материалов теми же
  цветами и подписями, что в отчётах, стандартным светом (`markup`) или нормальное качество — лампы, мир, материалы
  сцены; ракурсы — виды масок (имена Blender) одним коллажом с подписями видов (`views`: перечень через запятую,
  `sides`, `sides_and_corners`) или камера сцены по имени; без ракурса и камеры — активная камера, без неё — виды
  `[viewport].views`. Манифест разметки — в мету кадра (общий на все виды коллажа)."""
import contextlib
import math

from kernel.entities.chunks import TextChunk
from dataclasses import asdict

from kernel.entities.meta import AREA_SEMILOCAL
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.multimodal import (END_OF_STREAM, EXECUTION_POOL_ONLY, AsyncEffectorSession, Converter,
                               EffectorInputError, Field, Generator, Schema)
from modules.graphics3d import formats, rawimage
from modules.graphics3d.lib.micro3d_masks.visibility import (
    camera_coverage, dominant_support, geometry_boxes, LightCoverage,
)
from modules.graphics3d.lib.micro3d.render.camera import resolve_camera
from modules.graphics3d.lib.micro3d.render.views import view_cameras
from modules.graphics3d.effectors.cad import cad_face_text
from modules.graphics3d.effectors.frame_feedback import frame_feedback
from modules.graphics3d.effectors.common import (CODEC_COST, CODEC_DURATION, HEAD_DURATION, Micro3dSession, Warnings,
                                                 body, find_node, input_refusal, limits, prepare,
                                                 multiplier_field, renderer)
from modules.graphics3d.effectors.views import MANIFEST_KEY, lib_axes, scene_of
from modules.graphics3d.lib import micro3d
from modules.graphics3d.lib import micro3d_masks as masks
from modules.graphics3d.lib.micro3d.core.errors import (DecodeError, GpuExecutionError, GpuLostError, GpuReadbackWarning,
                                                        LimitExceededError, MalformedError, UnsupportedError)
from modules.graphics3d.lib.micro3d.io.m3d import decode_m3d, encode_m3d
from modules.graphics3d.limits import RENDER_OUTPUT_BYTES, VIEWPORT_SIDE

#: Что размечать (имена тула — заглавными, как у Blender; арх §7.5) → разметка либы.
LEVELS = ('SURFACE', 'POLYGON', 'OBJECT', 'MATERIAL')
#: Цена ребра: проекция на чистом Python — секунды на кадр.
RENDER_COST = 400
#: Метка источника кадра в мете сырья картинок.
SOURCE_FORMAT = 'viewport'
LEGEND_LIMIT_EXCEEDED = 'preview legend limit exceeded'


def _mode(level):
    if level == 'MATERIAL':
        return micro3d.material_markup()
    return micro3d.face_markup(level={'SURFACE': 'surface', 'POLYGON': 'polygon', 'OBJECT': 'node'}[level])


def manifest_entries(frames, limit=0):
    """Манифест разметки кадров либы → значением меты (набор 078): короткое имя → имя, деталь, цвет по-английски,
    пиксели, подписан ли на картинке."""
    out = {}
    for frame in frames:
        for entry in (getattr(frame, 'manifest', None) or {}).values():
            pixels = int(entry.get('pixels', 0) or 0)
            if not pixels:
                continue
            short = str(entry.get('short', ''))
            if limit and len(out) == limit and short not in out:
                raise EffectorInputError(LEGEND_LIMIT_EXCEEDED)
            node = entry.get('node')
            label = entry.get('label') or {}
            record = out.setdefault(short, {'name': str(entry.get('name', '')),
                                            'node': None if node is None else str(getattr(node, 'name', node)),
                                            'color': masks.colour_name(entry['color_name'])
                                            if entry.get('color_name') else '',
                                            'pixels': 0, 'labeled': False})
            record['pixels'] += pixels
            record['labeled'] = record['labeled'] or label.get('status') == 'placed'
    return out


class NewSceneSession(Micro3dSession):
    """Структура `{unit}` → пустая сцена `.m3d` с контейнером масок."""

    async def run(self, input, parameters, caught):
        unit = float(input['unit'])
        if not math.isfinite(unit) or unit <= 0:
            raise EffectorInputError(f'unit is metres per scene unit, a number above zero; got {input["unit"]!r}')
        scene = micro3d.Scene()
        table = {key: str(value) for key, value in dict(parameters['axes']).items()}
        try:
            masks.check_axes(table)
        except ValueError as error:
            raise EffectorInputError(f'axes: {error}') from error
        masks.container(scene)
        masks.set_scene_axes(scene, table)
        scene.unit = unit
        return DetachedBinaryChunk(encode_m3d(scene), type_hint=formats.M3D.hint, extension=formats.M3D.extensions[0])


SHOT_KEY = 'graphics3d.shot'


def draw_plan(scene, parameters):
    """Одна проверка всего набора до расчёта, с прежним выбором одиночного кадра или коллажа."""
    views, camera = parameters['views'], parameters['camera']
    layout = parameters.get('layout') or ''
    if layout not in ('', 'frames', 'collage'):
        raise EffectorInputError("layout is 'frames' or 'collage'")
    try:
        shots = masks.select_shots(scene, camera, views, parameters['default_views'])
    except ValueError as error:
        raise EffectorInputError(str(error)) from error
    has_camera = any(kind == 'camera' for kind, _ in shots)
    if not layout:
        layout = 'frames' if len(shots) > 1 and has_camera else 'collage'
    if len(shots) == 1 and has_camera:
        layout = 'single' if layout != 'frames' else layout
    if parameters['engine'] == 'PROGRESSIVE' and layout == 'collage':
        if not (camera or views) and not has_camera:
            return [('auto', None)], 'single'
        raise EffectorInputError("PROGRESSIVE renders one camera frame or separate frames. Use layout='frames' for views.")
    return shots, layout


def shot_size(parameters, shot):
    if shot[0] == 'camera' and parameters.get('camera_width'):
        return parameters['camera_width'], parameters['camera_height']
    return parameters['width'], parameters['height']


def check_shots(scene, parameters, shots, layout):
    messages = []
    empty = []
    projection = str(parameters.get('projection') or 'ORTHO').lower()
    with lib_axes(scene), scene._process() as budget, budget.scope():
        boxes = geometry_boxes(scene)
        if not boxes:
            return messages
        focus = parameters.get('focus')
        target = find_node(scene, masks.container(scene, create=False), focus) if focus else None
        if layout == 'collage':
            views = masks.shot_view_set(shots, projection)
            cameras = view_cameras(scene, views, target, 1.0)
        light_views = {}
        authored_light = (parameters.get('light_coverage_warnings', True) and not parameters.get('markup')
                          and str(parameters.get('engine', '')).upper() != 'WORKBENCH')
        inspector = LightCoverage(scene, budget) if authored_light else None
        for shot in shots:
            kind, node = shot
            label = masks.shot_label(shot) or 'auto'
            width, height = shot_size(parameters, shot)
            aspect = 1.0 if layout == 'collage' else width / height
            if layout == 'collage':
                camera = cameras[label]
            elif kind in ('view', 'direction'):
                camera = masks.view_camera(scene, node if kind == 'view' else node[1], aspect, projection, target)
            else:
                camera = resolve_camera(scene, node, aspect)
            with budget.scope():
                groups, candidates = camera_coverage(boxes, camera, aspect, budget)
            if inspector and inspector.lights and candidates:
                # A focus on a geometry node explicitly identifies the subject of a standard view.
                if target is not None and kind in ('view', 'direction') and any(n is target for n, _ in boxes):
                    light_targets = [item for item in candidates if item[0] is target]
                else:
                    light_targets = candidates
                key = tuple(n.id for n, _ in light_targets)
                if key not in light_views:
                    budget.charge(16 * len(key) + 1024)
                    light_views[key] = ([], inspector.warnings(light_targets))
                light_views[key][0].append(label)
            if not groups or len(candidates) > 1:
                continue
            count = sum(map(len, groups.values()))
            reasons = []
            for reason, names in groups.items():
                sample = ', '.join(names[:5])
                if len(names) > 5:
                    sample += f' (+{len(names)-5} more)'
                reasons.append(f'{reason}: {sample}')
            line = f'{label}: {count}/{len(boxes)} objects outside frame. ' + '; '.join(reasons)
            if len(candidates) == 1:
                node, box = candidates[0]
                if box is not None:
                    description = ''
                    if target is not node and dominant_support(node, box, boxes, tuple(scene.axes.up), budget):
                        description = ' (large horizontal surface, possibly the floor)'
                    line += f'. Only {node.name}{description} may be in frame; check the intended subject.'
            if count == len(boxes):
                if 'behind camera' in groups or 'outside frame' in groups:
                    line += '. Check camera location and local -Z toward the subject.'
                if 'before near clip' in groups or 'beyond far clip' in groups:
                    line += '. Check camera clipping distances.'
                empty.append(line)
            messages.append(line)
        by_warning = {}
        for labels, notes in light_views.values():
            if notes:
                by_warning.setdefault(' '.join(notes), []).extend(labels)
        messages.extend(f'{", ".join(labels)}: {warning}' for warning, labels in by_warning.items())
    if empty and parameters.get('reject_empty_frame', True):
        raise EffectorInputError('Render stopped before sampling. ' + '\n'.join(empty))
    return messages


def shot_info(shot, index, total):
    return {'index': index, 'total': total, 'label': masks.shot_label(shot),
            'camera': shot[1].name if shot[0] == 'camera' else ''}


def check_frame_bytes(size):
    if size > RENDER_OUTPUT_BYTES:
        raise EffectorInputError(f'output for separate frames exceeds {RENDER_OUTPUT_BYTES >> 20} MiB; '
                                 'reduce the resolution or number of views')


#: Движки финала словами Blender → рендерер либы (то же соответствие, что у маски `bpy` фасада: WORKBENCH —
#: сканлайн стандартным светом, EEVEE — видеокарта, CYCLES — трассировка путей) и сверх Blender — RAYCAST, RAYTRACE.
ENGINES = ('WORKBENCH', 'EEVEE', 'CYCLES', 'RAYCAST', 'RAYTRACE', 'PROGRESSIVE')
SAMPLED_ENGINES = ('CYCLES', 'RAYTRACE')
TRACING_ENGINES = (*SAMPLED_ENGINES, 'PROGRESSIVE')
#: Проекция видов коллажа (арх §7.5 `render_preview`).
PROJECTIONS = ('ORTHO', 'PERSP')


def draw(scene, parameters, observer=None, stopped=lambda: False, guard=None, *, shots=None, layout=None,
         creature=None):
    """Кадр по параметрам рендера → `(картинка, кадры либы)`: камерой (по имени, иначе активной) или коллажом видов.
    `observer(главный элемент кадра)` → наблюдатель хода либы `on_progress(доля, ход)` (у коллажа — на каждый вид по
    очереди). Многопроцессный рендер (`workers` > 1) идёт под `guard(stopped)` — замком «один такой рендер на машину»
    из кода внешней среды (`effectors/external_environment/render.py`); без сторожа — в одном процессе."""
    level = str(parameters['level']).upper()
    if level not in LEVELS:
        raise EffectorInputError(f'level is one of {", ".join(LEVELS)}; got {parameters["level"]!r}')
    width, height = parameters['width'], parameters['height']
    if shots is None:
        shots, layout = draw_plan(scene, parameters)
    markup = bool(parameters['markup'])
    engine_name = str(parameters['engine'] or '').upper()
    if engine_name and engine_name not in ENGINES:
        raise EffectorInputError(f'engine is one of {", ".join(ENGINES)}; got {parameters["engine"]!r}')
    mode = _mode(level) if markup else micro3d.RenderMode('shaded')
    light = {'lighting': 'default'} if markup or engine_name == 'WORKBENCH' else {}
    if not markup and engine_name != 'WORKBENCH':
        light['scene_exposure'] = True
        light['elements'] = ['color', 'beauty.surface', 'coverage.surface']
    samples = int(parameters['samples'])
    if engine_name in SAMPLED_ENGINES:
        light['samples'] = samples
    seed = parameters.get('seed', 0)
    if seed:
        if engine_name not in TRACING_ENGINES:
            raise EffectorInputError(f'seed requires one of: {", ".join(TRACING_ENGINES)}')
        light['seed'] = seed
    workers = int(parameters.get('workers') or 1) if guard is not None else 1
    if workers > 1:
        # многопроцессный рендер либы (арх §3.1): процессы — пулом либы, один такой рендер на машину (замок)
        light['workers'] = workers
    if observer is not None:
        light['on_progress'] = observer(mode.main)
        light['progress_every'] = float(parameters.get('progress_every') or 0.05)
    engine = renderer(bool(parameters['hardware']), engine_name,
                      scanline_fallback=parameters.get('scanline_fallback', True))
    projection = str(parameters.get('projection') or 'ORTHO').upper()
    if projection not in PROJECTIONS:
        raise EffectorInputError(f'projection is ORTHO or PERSP; got {projection!r}')
    focus = parameters.get('focus')
    target = find_node(scene, masks.container(scene, create=False), focus) if focus else None
    budget = scene._process(shared=creature) if creature is not None else contextlib.nullcontext()
    with lib_axes(scene), (guard(stopped) if workers > 1 else contextlib.nullcontext()), budget:
        if layout != 'collage':
            (shot,) = shots
            kind, node = shot
            width, height = shot_size(parameters, shot)
            if kind in ('view', 'direction'):
                node = masks.view_camera(scene, node if kind == 'view' else node[1], width / height, projection.lower(), target)
            if engine_name == 'PROGRESSIVE':
                frame = micro3d.render_progressive(scene, node, width, height, renderer=engine,
                                                   passes=max(1, samples), samples=1, mode=mode, **light)
            else:
                frame = engine.render(scene, node, width, height, mode=mode, **light)
            return frame[mode.main], (frame,), 1
        count = len(shots)
        columns = 1 if count == 1 else (2 if count <= 4 else (3 if count <= 9 else 4))
        rows = -(-count // columns)
        side = parameters.get('tile_size') or max(64, min(width // columns, height // rows))
        if side * columns > VIEWPORT_SIDE[1] and parameters.get('tile_size'):
            raise EffectorInputError(f'size: at most {VIEWPORT_SIDE[1] // columns} px for this collage')
        result = micro3d.render_views(scene, views=masks.shot_view_set(shots, projection.lower()), mode=mode,
                                      width=side, height=side, renderer=engine, columns=columns, focus=target,
                                      **light)
        return result.collage, tuple(result.frames.values()), count


def picture_bgra8(picture):
    return picture.to_bgra8() if hasattr(picture, 'to_bgra8') else bgra_of(picture)


#: CANON-QUESTION: перечень рендереров, построивших виды кадра (включая сканлайн при переходе с GPU).
RENDER_ENGINES_KEY = 'graphics3d.render_engines'


def set_render_engines(chunk, frames):
    engines = list(dict.fromkeys(frame.render_engine for frame in frames if frame.render_engine))
    if engines:
        chunk.meta.set(AREA_SEMILOCAL, RENDER_ENGINES_KEY, engines)


class ViewportSession(AsyncEffectorSession):
    """Поток сырья снимка экрана: один кадр/коллаж или отдельные снимки по мере запроса."""

    async def open(self, input=None):
        self.input = input
        self._frames = None

    async def next(self):
        try:
            if self._frames is None:
                prepare()
                data = await body(self.input)
                with Warnings() as caught:
                    scene = scene_of(data, self.input.type_hint, self.parameters)
                self._frames = self._shots(scene, caught.texts())
            return next(self._frames, END_OF_STREAM)
        except (DecodeError, MalformedError, UnsupportedError, LimitExceededError) as error:
            raise input_refusal(error) from error

    async def close(self):
        if self._frames is not None:
            self._frames.close()

    def _shots(self, scene, warnings):
        parameters = self.parameters
        shots, layout = draw_plan(scene, parameters)
        warnings = [*warnings, *check_shots(scene, parameters, shots, layout)]
        if layout != 'frames':
            yield self._frame(scene, shots, layout, warnings)
            return
        check_frame_bytes(sum(w * h * 4 for w, h in (shot_size(parameters, shot) for shot in shots)))
        creature = scene._new_creature(log_px=parameters['width'] * parameters['height'])
        for index, shot in enumerate(shots, 1):
            with creature.scope():
                frame = self._frame(scene, [shot], 'single', warnings if index == 1 else (), creature, len(shots) > 1)
            frame.meta.set(AREA_SEMILOCAL, SHOT_KEY, shot_info(shot, index, len(shots)))
            yield frame

    def _frame(self, scene, shots, layout, warnings, creature=None, series=False):
        try:
            with Warnings() as caught:
                picture, frames, _ = draw(scene, self.parameters, shots=shots, layout=layout, creature=creature)
        except (GpuExecutionError, GpuLostError) as error:
            if self.parameters.get('scanline_fallback', True):
                raise
            raise EffectorInputError(f'GPU viewport could not render: {error}. '
                                     'Retry the same view with hardware=false to use scanline.') from error
        manifest = manifest_entries(frames, self.parameters['manifest_limit'])
        data = picture_bgra8(picture)
        chunk = rawimage.bgra8_chunk(picture.width, picture.height, data, source_format=SOURCE_FORMAT)
        feedback_budget = creature or scene._new_creature(log_px=picture.width * picture.height)
        frame_feedback(chunk, data, picture, frames, shots, self.parameters, budget=feedback_budget, scene=scene,
                       bgra=True, series=series)
        chunk.meta.set(AREA_SEMILOCAL, MANIFEST_KEY, manifest)
        set_render_engines(chunk, frames)
        warnings = list(dict.fromkeys([*warnings, *caught.texts()]))
        if any(issubclass(item.category, GpuReadbackWarning) for item in caught.items):
            warnings.append('The GPU frame is attached. To compare it with scanline, '
                            'repeat the same view with hardware=false.')
        if warnings:
            chunk.meta.set(AREA_SEMILOCAL, WARNINGS_KEY, warnings)
        return chunk


#: Предупреждения либы за кадр (находки проверки перед рендером и прочее) — словами, агенту в ответе тула.
WARNINGS_KEY = 'graphics3d.warnings'


def _value(value):
    if isinstance(value, float):
        return f'{value:.6g}'
    if isinstance(value, (list, tuple)):
        return '(' + ', '.join(_value(item) for item in value) + ')'
    if isinstance(value, dict):
        return ', '.join(f'{key}={_value(item)}' for key, item in value.items())
    return str(value)


def object_text(scene, node):
    """Объект словами Blender (`micro3d_masks.blender.object_info`): тип и параметры, поза, родитель и дети,
    материал, тени, стек модификаторов — строками `ключ: значение`."""
    with masks.using(scene):
        info = masks.blender.object_info(scene, node)
    lines = [f'object {info.get("name")}: {info.get("type")}']
    for key, value in info.items():
        if key in ('name', 'type') or value in (None, [], {}, ()):
            continue
        if key == 'modifiers':
            lines.append('modifiers:')
            lines += [f'  {index}. {_value(item)}' for index, item in enumerate(value)]
        else:
            lines.append(f'{key}: {_value(value)}')
    generator = node.payload.base if isinstance(node.payload, micro3d.ModifiedObject) else node.payload
    if isinstance(generator, micro3d.GeneratedObject):
        extra = sorted(set(getattr(generator, 'persist', ())) - set(info['params']) - {'fonts'})
        if extra:
            lines.append('additional generator fields for modify_object: ' + ', '.join(extra))
    return '\n'.join(lines)


class TextSession(Micro3dSession):
    """Сцена → текстом по-английски (`micro3d_masks.scene_text` — то же, что `m3d.text()` фасада): дерево узлов с
    типами, позами и материалами; с `faces` — поверхности и грани короткими именами и цветами, как на тестовом
    рендере. У файла не `.m3d` — ниже отчёт чтения (что пропущено)."""

    async def run(self, input, parameters, caught):
        data = await body(input)
        fmt = formats.BY_HINT.get(input.type_hint)
        report = None
        if fmt is None or fmt is formats.M3D:
            scene = decode_m3d(data, limits=limits(parameters)).scene
        else:
            scene = micro3d.Scene(limits=limits(parameters))
            _, report = masks.import_file(scene, data, fmt.lib, container=masks.container(scene))
        cont = masks.container(scene, create=False)
        name = str(parameters['node'] or '')
        node = find_node(scene, cont, name) if name else None
        if parameters.get('face'):
            with scene.edit():
                return TextChunk(cad_face_text(scene, cont, name, parameters['face']), type_hint='text/plain')
        parts = [] if node is None else [object_text(scene, node)]
        parts.append(masks.scene_text(scene, node=node, faces=bool(parameters['faces'])).rstrip())
        if report is not None:
            parts.append(str(masks.codec_report(report, 'read', fmt.title) or '').rstrip())
        parts += [f'warning: {line}' for line in caught.texts()]
        return TextChunk('\n'.join(part for part in parts if part), type_hint='text/plain')


def bgra_of(buffer):
    """Буфер элемента либы (`to_rgba8`) → байты BGRA8 строками сверху вниз."""
    rgba = bytes(buffer.to_rgba8())
    out = bytearray(len(rgba))
    out[0::4], out[1::4], out[2::4], out[3::4] = rgba[2::4], rgba[1::4], rgba[0::4], rgba[3::4]
    return bytes(out)


def effectors(settings):
    """Паспорта: генератор новой сцены, тестовый рендер, сцена текстом (все — пул, не маршрутизируемые)."""
    multiplier = multiplier_field(settings.limits.multiplier)
    side = settings.viewport.max_size
    return [
        Generator(name='generator_model_scene', session=NewSceneSession, execution=EXECUTION_POOL_ONLY,
                  output_types=(formats.M3D.hint,),
                  parameters=(Field('axes', 'dict', default={'x': settings.axes.x, 'y': settings.axes.y,
                                                            'z': settings.axes.z}), multiplier),
                  input_schema=Schema((Field('unit', 'float', default=float(settings.scene.unit)),)),
                  routable=False, cost=CODEC_COST, max_duration=HEAD_DURATION),
        Converter(name='converter_model_render', session=ViewportSession, execution=EXECUTION_POOL_ONLY,
                  pairs=tuple((hint, 'image/bgra8') for hint in formats.MODEL_HINTS), output_stream=True,
                  parameters=(Field('level', 'str', default='SURFACE'), Field('views', 'str', default=''),
                              Field('camera', 'str', default=''), Field('width', 'int', default=side),
                              Field('height', 'int', default=side),
                              Field('markup', 'bool', default=True),
                              Field('hardware', 'bool', default=bool(settings.viewport.hardware)),
                              Field('scanline_fallback', 'bool', default=True),
                              Field('default_views', 'list', default=list(settings.viewport.views)),
                              Field('color_samples', 'str', default=settings.viewport.color_samples),
                              Field('light_coverage_warnings', 'bool', default=settings.viewport.light_coverage_warnings),
                              Field('reject_empty_frame', 'bool', default=settings.viewport.reject_empty_frame),
                              Field('frame_warnings', 'dict', default=asdict(settings.frame_warnings)),
                              Field('engine', 'str', default=''), Field('samples', 'int', default=1),
                              Field('focus', 'str', default=''), Field('projection', 'str', default='ORTHO'),
                              Field('manifest_limit', 'int', default=0), Field('layout', 'str', default=''),
                              Field('tile_size', 'int', default=0), Field('camera_width', 'int', default=0),
                              Field('camera_height', 'int', default=0),
                              multiplier),
                  routable=False, lossy=True, cost=RENDER_COST, max_duration=CODEC_DURATION,
                  worker_task_timeout=CODEC_DURATION),
        Converter(name='converter_model_text', session=TextSession, execution=EXECUTION_POOL_ONLY,
                  pairs=tuple((hint, 'text/plain') for hint in formats.MODEL_HINTS),
                  parameters=(Field('faces', 'bool', default=bool(settings.info.faces)),
                              Field('node', 'str', default=''), Field('face', 'dict', default={}), multiplier),
                  routable=False, lossy=True, cost=CODEC_COST, max_duration=CODEC_DURATION),
    ]
