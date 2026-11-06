# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Новая сцена и тестовый рендер (арх §6.1, §7.1, §7.5, §9) — тело тула либу в процессе системы не зовёт (§7.0), эти
два эффектора делают работу в пуле.

- `generator_model_scene` → `model/x-m3d`: пустая сцена — контейнер масок (позы тулов и скриптов — в осях масок,
  `micro3d_masks.scene`) и единицы `unit` (метров в единице сцены). Своей лампы и камеры нет: рендер без ламп берёт
  стандартный свет, без камеры — ракурс 3/4.
- `converter_model_render` → `image/bgra8` (не маршрутизируемый): тестовый рендер — разметка граней, поверхностей,
  деталей или материалов теми же цветами и подписями, что в отчётах, проекцией и стандартным светом; ракурс — вид
  масок (имя Blender), камера сцены по имени или активная камера, а без неё — 3/4. Манифест разметки — в мету кадра.
  Заход 3 добавит рендереры, качество и постобработку теми же параметрами (ТЗ модуля §1)."""
import math

from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from kernel.multimodal import EXECUTION_POOL_ONLY, Converter, Field, Generator, Schema
from modules.graphics3d import formats, rawimage
from modules.graphics3d.effectors.common import (CODEC_COST, CODEC_DURATION, HEAD_DURATION, Micro3dSession,
                                                 SceneError, body, find_node, limits,
                                                 multiplier_field)
from modules.graphics3d.effectors.views import MANIFEST_KEY, lib_axes, scene_of
from modules.graphics3d.lib import micro3d
from modules.graphics3d.lib import micro3d_masks as masks
from modules.graphics3d.lib.micro3d.io.m3d import decode_m3d, encode_m3d
from modules.graphics3d.lib.micro3d.core.errors import DecodeError as _CodecDecodeError

#: Что размечать (имена тула — заглавными, как у Blender; арх §7.5) → разметка либы.
LEVELS = ('SURFACE', 'POLYGON', 'OBJECT', 'MATERIAL')
#: Ракурс без камеры в сцене (арх §7.1: «без камеры — ракурс 3/4»).
DEFAULT_VIEW = 'iso'
#: Цена ребра: проекция на чистом Python — секунды на кадр.
RENDER_COST = 400
#: Метка источника кадра в мете сырья картинок.
SOURCE_FORMAT = 'viewport'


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
    raise SceneError(f'no camera named {name!r} in the scene; cameras: {known}')


def manifest_entries(frames):
    """Манифест разметки кадров либы → значением меты (набор 078): короткое имя → имя, деталь, цвет по-английски,
    пиксели, подписан ли на картинке."""
    out = {}
    for frame in frames:
        for entry in (getattr(frame, 'manifest', None) or {}).values():
            pixels = int(entry.get('pixels', 0) or 0)
            if not pixels:
                continue
            short = str(entry.get('short', ''))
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
            raise SceneError(f'unit is metres per scene unit, a number above zero; got {input["unit"]!r}')
        scene = micro3d.Scene()
        masks.container(scene)
        scene.unit = unit
        return DetachedBinaryChunk(encode_m3d(scene), type_hint=formats.M3D.hint, extension=formats.M3D.extensions[0])


class ViewportSession(Micro3dSession):
    """Сцена → тестовый рендер (`image/bgra8`), манифест разметки — в мете результата."""

    async def run(self, input, parameters, caught):
        level = str(parameters['level']).upper()
        if level not in LEVELS:
            raise SceneError(f'level is one of {", ".join(LEVELS)}; got {parameters["level"]!r}')
        try:
            scene = scene_of(await body(input), input.type_hint, parameters)
        except _CodecDecodeError as error:
            raise SceneError(f'the scene file does not read: {error}') from error
        width, height = int(parameters['width']), int(parameters['height'])
        view, camera = str(parameters['view'] or ''), str(parameters['camera'] or '')
        mode = _mode(level)
        with lib_axes(scene):
            node = find_camera(scene, camera) if camera else (None if view else scene.active_camera())
            if node is not None:
                frame = micro3d.ProjectionRenderer().render(scene, node, width, height, mode=mode,
                                                            lighting='default')
                picture, frames = frame[mode.main], (frame,)
            else:
                name = view or DEFAULT_VIEW
                if name not in masks.VIEWS:
                    raise SceneError(f'unknown view {name!r}; views: {", ".join(masks.VIEWS)}')
                result = micro3d.render_views(scene, views=masks.view_set([name]), mode=mode, width=width,
                                              height=height, renderer='projection', lighting='default')
                picture, frames = result.collage, tuple(result.frames.values())
        rgba = picture.to_bgra8() if hasattr(picture, 'to_bgra8') else bgra_of(picture)
        chunk = rawimage.bgra8_chunk(picture.width, picture.height, rgba, source_format=SOURCE_FORMAT)
        chunk.meta.set(AREA_SEMILOCAL, MANIFEST_KEY, manifest_entries(frames))
        warnings = caught.texts()
        if warnings:
            chunk.meta.set(AREA_SEMILOCAL, WARNINGS_KEY, warnings)
        return chunk


#: Предупреждения либы за кадр (находки проверки перед рендером и прочее) — словами, агенту в ответе тула.
WARNINGS_KEY = 'graphics3d.warnings'


class TextSession(Micro3dSession):
    """Сцена → текстом по-английски (`micro3d_masks.scene_text` — то же, что `m3d.text()` фасада): дерево узлов с
    типами, позами и материалами; с `faces` — поверхности и грани короткими именами и цветами, как на тестовом
    рендере. У файла не `.m3d` — ниже отчёт чтения (что пропущено)."""

    async def run(self, input, parameters, caught):
        data = await body(input)
        fmt = formats.BY_HINT.get(input.type_hint)
        report = None
        try:
            if fmt is None or fmt is formats.M3D:
                scene = decode_m3d(data, limits=limits(parameters)).scene
            else:
                scene = micro3d.Scene(limits=limits(parameters))
                _, report = masks.import_file(scene, data, fmt.lib, container=masks.container(scene))
        except _CodecDecodeError as error:
            raise SceneError(f'the scene file does not read: {error}') from error
        cont = masks.container(scene, create=False)
        name = str(parameters['node'] or '')
        node = find_node(scene, cont, name) if name else None
        parts = [masks.scene_text(scene, node=node, faces=bool(parameters['faces'])).rstrip()]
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
                  output_types=(formats.M3D.hint,), parameters=(multiplier,),
                  input_schema=Schema((Field('unit', 'float', default=float(settings.scene.unit)),)),
                  routable=False, cost=CODEC_COST, max_duration=HEAD_DURATION),
        Converter(name='converter_model_render', session=ViewportSession, execution=EXECUTION_POOL_ONLY,
                  pairs=tuple((hint, 'image/bgra8') for hint in formats.MODEL_HINTS),
                  parameters=(Field('level', 'str', default='SURFACE'), Field('view', 'str', default=''),
                              Field('camera', 'str', default=''), Field('width', 'int', default=side),
                              Field('height', 'int', default=side), multiplier),
                  routable=False, lossy=True, cost=RENDER_COST, max_duration=CODEC_DURATION),
        Converter(name='converter_model_text', session=TextSession, execution=EXECUTION_POOL_ONLY,
                  pairs=tuple((hint, 'text/plain') for hint in formats.MODEL_HINTS),
                  parameters=(Field('faces', 'bool', default=bool(settings.info.faces)),
                              Field('node', 'str', default=''), multiplier),
                  routable=False, lossy=True, cost=CODEC_COST, max_duration=CODEC_DURATION),
    ]
