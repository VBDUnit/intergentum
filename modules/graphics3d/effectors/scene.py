# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Новая сцена и тестовый рендер (арх §6.1, §7.1, §7.5, §9) — тело тула либу в процессе системы не зовёт (§7.0), эти
два эффектора делают работу в пуле.

- `generator_model_scene` → `model/x-m3d`: пустая сцена — контейнер масок (позы тулов и скриптов — в осях масок,
  `micro3d_masks.scene`) и единицы `unit` (метров в единице сцены). Своей лампы и камеры нет: рендер без ламп берёт
  стандартный свет, без камеры — ракурс 3/4.
- `converter_model_render` → `image/bgra8` (не маршрутизируемый): тестовый рендер (картинка цикла агента, ТЗ захода 2
  v2 §2.3) — рендерер видеокарты (`hardware`; нет видеокарты или сбой — либа сама переходит на сканлайн, в
  предупреждениях — `GpuFallbackWarning`) или сканлайн; разметка граней, поверхностей, деталей или материалов теми же
  цветами и подписями, что в отчётах, стандартным светом (`markup`) или нормальное качество — лампы, мир, материалы
  сцены; ракурсы — виды масок (имена Blender) одним коллажом с подписями видов (`views`: перечень через запятую,
  `sides`, `sides_and_corners`) или камера сцены по имени; без ракурса и камеры — активная камера, без неё — виды
  `[viewport].views`. Манифест разметки — в мету кадра (общий на все виды коллажа)."""
import contextlib
import math

from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.multimodal import EXECUTION_POOL_ONLY, Converter, EffectorInputError, Field, Generator, Schema
from modules.graphics3d import formats, rawimage
from modules.graphics3d.effectors.common import (CODEC_COST, CODEC_DURATION, HEAD_DURATION, Micro3dSession,
                                                 body, find_node, limits,
                                                 multiplier_field, renderer)
from modules.graphics3d.effectors.views import MANIFEST_KEY, lib_axes, scene_of
from modules.graphics3d.lib import micro3d
from modules.graphics3d.lib import micro3d_masks as masks
from modules.graphics3d.lib.micro3d.io.m3d import decode_m3d, encode_m3d

#: Что размечать (имена тула — заглавными, как у Blender; арх §7.5) → разметка либы.
LEVELS = ('SURFACE', 'POLYGON', 'OBJECT', 'MATERIAL')
#: Цена ребра: проекция на чистом Python — секунды на кадр.
RENDER_COST = 400
#: Наборы ракурсов по имени (6 сторон; 6 сторон и 8 углов).
VIEW_PRESETS = {'sides': ('front', 'back', 'left', 'right', 'top', 'bottom'),
                'sides_and_corners': ('front', 'back', 'left', 'right', 'top', 'bottom') + tuple(
                    f'iso_{a}_{b}_{c}' for a in ('front', 'back') for b in ('left', 'right') for c in ('top', 'bottom'))}
#: Ракурсов в одном коллаже, не больше.
MAX_VIEWS = 14
#: Метка источника кадра в мете сырья картинок.
SOURCE_FORMAT = 'viewport'
LEGEND_LIMIT_EXCEEDED = 'preview legend limit exceeded'


def _mode(level):
    if level == 'MATERIAL':
        return micro3d.material_markup()
    return micro3d.face_markup(level={'SURFACE': 'surface', 'POLYGON': 'polygon', 'OBJECT': 'node'}[level])


def find_camera(scene, name):
    """Узел камеры сцены по имени; нет — отказ с перечнем камер."""
    cameras = [node for node in scene.iter_nodes() if isinstance(node.payload, micro3d.Camera)]
    for node in cameras:
        if node.name == name:
            return node
    known = ', '.join(sorted(node.name for node in cameras)) or 'none'
    raise EffectorInputError(f'no camera named {name!r} in the scene; cameras: {known}')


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


def view_names(text, default):
    """Ракурсы словами (`front, iso`, `sides`, `sides_and_corners`) → имена видов масок; пусто — `default`."""
    words = [word.strip() for word in str(text or '').split(',') if word.strip()]
    names = []
    for word in words or list(default):
        for name in VIEW_PRESETS.get(word, (word,)):
            if name not in masks.VIEWS:
                raise EffectorInputError(f'unknown view {name!r}; views: {", ".join(masks.VIEWS)}, or sides, '
                                         f'sides_and_corners')
            if name not in names:
                names.append(name)
    if len(names) > MAX_VIEWS:
        raise EffectorInputError(f'at most {MAX_VIEWS} views in one picture, got {len(names)}')
    return names


#: Движки финала словами Blender → рендерер либы (то же соответствие, что у маски `bpy` фасада: WORKBENCH —
#: сканлайн стандартным светом, EEVEE — видеокарта, CYCLES — трассировка путей) и сверх Blender — RAYCAST, RAYTRACE.
ENGINES = ('WORKBENCH', 'EEVEE', 'CYCLES', 'RAYCAST', 'RAYTRACE', 'PROGRESSIVE')
SAMPLED_ENGINES = ('CYCLES', 'RAYTRACE')
#: Проекция видов коллажа (арх §7.5 `render_preview`).
PROJECTIONS = ('ORTHO', 'PERSP')


def draw(scene, parameters, observer=None, stopped=lambda: False, guard=None):
    """Кадр по параметрам рендера → `(картинка, кадры либы)`: камерой (по имени, иначе активной) или коллажом видов.
    `observer(главный элемент кадра)` → наблюдатель хода либы `on_progress(доля, ход)` (у коллажа — на каждый вид по
    очереди). Многопроцессный рендер (`workers` > 1) идёт под `guard(stopped)` — замком «один такой рендер на машину»
    из кода внешней среды (`effectors/external_environment/render.py`); без сторожа — в одном процессе."""
    level = str(parameters['level']).upper()
    if level not in LEVELS:
        raise EffectorInputError(f'level is one of {", ".join(LEVELS)}; got {parameters["level"]!r}')
    width, height = int(parameters['width']), int(parameters['height'])
    views, camera = str(parameters['views'] or ''), str(parameters['camera'] or '')
    markup = bool(parameters['markup'])
    engine_name = str(parameters['engine'] or '').upper()
    if engine_name and engine_name not in ENGINES:
        raise EffectorInputError(f'engine is one of {", ".join(ENGINES)}; got {parameters["engine"]!r}')
    mode = _mode(level) if markup else micro3d.RenderMode('shaded')
    light = {'lighting': 'default'} if markup or engine_name == 'WORKBENCH' else {}
    samples = int(parameters['samples'])
    if engine_name in SAMPLED_ENGINES:
        light['samples'] = samples
    if engine_name == 'PROGRESSIVE' and views:
        raise EffectorInputError('PROGRESSIVE renders one camera frame: give a camera or none (the active camera), '
                                 'not views')
    workers = int(parameters.get('workers') or 1) if guard is not None else 1
    if workers > 1:
        # многопроцессный рендер либы (арх §3.1): процессы — пулом либы, один такой рендер на машину (замок)
        light['workers'] = workers
    if observer is not None:
        light['on_progress'] = observer(mode.main)
        light['progress_every'] = float(parameters.get('progress_every') or 0.05)
    engine = renderer(bool(parameters['hardware']), engine_name)
    with lib_axes(scene), (guard(stopped) if workers > 1 else contextlib.nullcontext()):
        node = find_camera(scene, camera) if camera else (None if views else scene.active_camera())
        if engine_name == 'PROGRESSIVE':
            # Проходы трассировки с одним путём на пиксель, свод — среднее. Ход — по проходам (арх §7.6).
            frame = micro3d.render_progressive(scene, node, width, height, renderer=engine, passes=max(1, samples),
                                               samples=1, mode=mode, **light)
            return frame[mode.main], (frame,), 1
        if node is not None:
            frame = engine.render(scene, node, width, height, mode=mode, **light)
            return frame[mode.main], (frame,), 1
        names = view_names(views, parameters['default_views'])
        columns = 1 if len(names) == 1 else (2 if len(names) <= 4 else (3 if len(names) <= 9 else 4))
        rows = -(-len(names) // columns)
        side = max(64, min(width // columns, height // rows))
        projection = str(parameters.get('projection') or 'ORTHO').upper()
        if projection not in PROJECTIONS:
            raise EffectorInputError(f'projection is ORTHO or PERSP; got {parameters.get("projection")!r}')
        # кадрирование видов на одном объекте (арх §7.5 `render_preview`, `objects`): временные камеры либы, сцена
        # не меняется — «рассмотреть деталь» без правки
        focus = str(parameters.get('focus') or '')
        target = find_node(scene, masks.container(scene, create=False), focus) if focus else None
        result = micro3d.render_views(scene, views=masks.view_set(names, projection=projection.lower()), mode=mode,
                                      width=side, height=side, renderer=engine, columns=columns, focus=target,
                                      **light)
        return result.collage, tuple(result.frames.values()), len(names)


def picture_bgra8(picture):
    return picture.to_bgra8() if hasattr(picture, 'to_bgra8') else bgra_of(picture)


#: CANON-QUESTION: перечень рендереров, построивших виды кадра (включая сканлайн при переходе с GPU).
RENDER_ENGINES_KEY = 'graphics3d.render_engines'


def set_render_engines(chunk, frames):
    engines = list(dict.fromkeys(frame.render_engine for frame in frames if frame.render_engine))
    if engines:
        chunk.meta.set(AREA_SEMILOCAL, RENDER_ENGINES_KEY, engines)


class ViewportSession(Micro3dSession):
    """Сцена → тестовый рендер (`image/bgra8`): кадр камерой или коллаж видов; манифест разметки — в мете."""

    async def run(self, input, parameters, caught):
        scene = scene_of(await body(input), input.type_hint, parameters)
        picture, frames, _ = draw(scene, parameters)
        manifest = manifest_entries(frames, parameters['manifest_limit'])
        chunk = rawimage.bgra8_chunk(picture.width, picture.height, picture_bgra8(picture),
                                     source_format=SOURCE_FORMAT)
        chunk.meta.set(AREA_SEMILOCAL, MANIFEST_KEY, manifest)
        set_render_engines(chunk, frames)
        warnings = caught.texts()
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
                  pairs=tuple((hint, 'image/bgra8') for hint in formats.MODEL_HINTS),
                  parameters=(Field('level', 'str', default='SURFACE'), Field('views', 'str', default=''),
                              Field('camera', 'str', default=''), Field('width', 'int', default=side),
                              Field('height', 'int', default=side),
                              Field('markup', 'bool', default=True),
                              Field('hardware', 'bool', default=bool(settings.viewport.hardware)),
                              Field('default_views', 'list', default=list(settings.viewport.views)),
                              Field('engine', 'str', default=''), Field('samples', 'int', default=1),
                              Field('focus', 'str', default=''), Field('projection', 'str', default='ORTHO'),
                              Field('manifest_limit', 'int', default=0),
                              multiplier),
                  routable=False, lossy=True, cost=RENDER_COST, max_duration=CODEC_DURATION,
                  worker_task_timeout=CODEC_DURATION),
        Converter(name='converter_model_text', session=TextSession, execution=EXECUTION_POOL_ONLY,
                  pairs=tuple((hint, 'text/plain') for hint in formats.MODEL_HINTS),
                  parameters=(Field('faces', 'bool', default=bool(settings.info.faces)),
                              Field('node', 'str', default=''), multiplier),
                  routable=False, lossy=True, cost=CODEC_COST, max_duration=CODEC_DURATION),
    ]
