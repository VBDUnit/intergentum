# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Снимок сцены для просмотрщика в окне интерфейса (арх §6.4, §8; ТЗ просмотрщика модуля) — два эффектора в пуле, не
маршрутизируемые (их зовёт только бекенд просмотрщика `render_scene_view`):

- `converter_model_view` → `model/gltf-binary`: снимок `encode_view` либы — то же сырьё, что у рендеров (треугольники,
  рёбра с пометками, грани с цветами разметки, материалы, свет, камеры) бинарным GLB с расширением `MICRO3D_view`;
  страница просмотрщика (`viewer_html()`) только вертит и рисует его;
- `converter_model_view_image` → `image/png`: запасная картинка, если в браузере нет WebGL2 (`view_image` либы —
  сканлайн той же камерой). Картинка интерфейса, не контент ленты, поэтому кодирует сама либа 3D (решение владельца
  06.11).

Оси: сцена с контейнером масок на время снимка поворачивается в оси либы (Y вверх — как у glTF и у либы), чужой
формат читается под контейнер масок — как у видов и тестового рендера."""
from kernel.multimodal import EXECUTION_POOL_ONLY, Converter, EffectorInputError, Field
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.graphics3d import formats
from modules.graphics3d.effectors.common import CODEC_DURATION, Micro3dSession, body, multiplier_field
from modules.graphics3d.effectors.views import lib_axes, scene_of
from modules.graphics3d.lib import micro3d

GLB_HINT = 'model/gltf-binary'
PNG_HINT = 'image/png'
#: Режимы запасной картинки (`view_image` либы).
IMAGE_MODES = ('hq', 'smooth', 'flat', 'wire', 'markup')
#: Уровни разметки граней снимка.
MARKUP_LEVELS = ('face', 'surface', 'node')
#: Цена ребра: снимок — пакет рендера и сериализация; картинка — сканлайн.
VIEW_COST = 400


def _size(parameters):
    width, height = int(parameters['width']), int(parameters['height'])
    if not (16 <= width <= 4096 and 16 <= height <= 4096):
        raise EffectorInputError(f'width and height are 16…4096 pixels; got {width}x{height}')
    return width, height


class ViewSession(Micro3dSession):
    """Сцена → снимок GLB для просмотрщика."""

    async def run(self, input, parameters, caught):
        level = str(parameters['markup_level'])
        if level not in MARKUP_LEVELS:
            raise EffectorInputError(f'markup_level is one of {", ".join(MARKUP_LEVELS)}; got {level!r}')
        width, height = _size(parameters)
        scene = scene_of(await body(input), input.type_hint, parameters)
        with lib_axes(scene):
            data = micro3d.encode_view(scene, width=width, height=height, bake_size=int(parameters['bake_size']),
                                       markup_level=level)
        return DetachedBinaryChunk(bytes(data), type_hint=GLB_HINT, extension='glb')


class ViewImageSession(Micro3dSession):
    """Сцена → запасная картинка PNG (без WebGL2)."""

    async def run(self, input, parameters, caught):
        mode = str(parameters['mode'])
        if mode not in IMAGE_MODES:
            raise EffectorInputError(f'mode is one of {", ".join(IMAGE_MODES)}; got {mode!r}')
        level = str(parameters['markup_level'])
        if mode == 'markup' and level not in MARKUP_LEVELS:
            raise EffectorInputError(f'markup_level is one of {", ".join(MARKUP_LEVELS)}; got {level!r}')
        width, height = _size(parameters)
        scene = scene_of(await body(input), input.type_hint, parameters)
        with lib_axes(scene):
            data = micro3d.view_image(scene, width=width, height=height, mode=mode,
                                      markup_level='polygon' if level == 'face' else level)
        return DetachedBinaryChunk(bytes(data), type_hint=PNG_HINT, extension='png')


def effectors(settings):
    multiplier = multiplier_field(settings.limits.multiplier)
    viewer = settings.viewer
    size = (Field('width', 'int', default=viewer.width), Field('height', 'int', default=viewer.height))
    return [
        Converter(name='converter_model_view', session=ViewSession, execution=EXECUTION_POOL_ONLY,
                  pairs=tuple((hint, GLB_HINT) for hint in formats.VIEWER_HINTS),
                  parameters=size + (Field('bake_size', 'int', default=viewer.bake_size),
                                     Field('markup_level', 'str', default='face'),
                                     Field('memory_bytes', 'int', default=1 << 31), multiplier),
                  routable=False, lossy=True, cost=VIEW_COST, max_duration=CODEC_DURATION),
        Converter(name='converter_model_view_image', session=ViewImageSession, execution=EXECUTION_POOL_ONLY,
                  pairs=tuple((hint, PNG_HINT) for hint in formats.VIEWER_HINTS),
                  parameters=size + (Field('mode', 'str', default='hq'),
                                     Field('markup_level', 'str', default='surface'), multiplier),
                  routable=False, lossy=True, cost=VIEW_COST, max_duration=CODEC_DURATION,
                  worker_task_timeout=CODEC_DURATION),
    ]
