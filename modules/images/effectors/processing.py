# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конвертеры, обработчики и генераторы изображений (арх §9).

- Конвертеры битности, цветности и в ascii — над сырьём, в процессе системы (тяжёлое — в потоке слоя `sync`).
- `processor_image_apply` — один обработчик на все операции с инструкцией `steps` (канон 043), за один проход.
- `processor_image_fit` (доводчик под пределы) и `processor_image_collage` — в пуле воркеров: им нужны декод и
  кодирование, а кодеки исполняются только вне процесса системы, и звать другие эффекторы эффектор не может — поэтому
  весь план (декод, уменьшение, кодирование) — в одном сеансе воркера. Картинка уже в пределах — доводчик отдаёт
  входной чанк как есть (сигнал остановки рекурсии политики).
- Генераторы полотна, диаграммы и графика — структура → сырьё `bgra8`."""
import dataclasses
import math

from kernel.entities.chunks import TextChunk
from kernel.multimodal import (EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY, AsyncSingleShotSession, Converter,
                               Field, Generator, Processor, Schema)
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.images import formats, measure, ops, raw, render, work
from modules.images.effectors.common import (CODEC_DURATION, PROCESS_DURATION, ImageSession, body, cost,
                                             jpeg_ready, native_field)
from modules.images.lib import microimg
# Укладчик коллажа либа наружу не отдаёт — берём её же функции, чтобы расчёт раскладки совпал с рисованием (у автора
# microimg попрошен публичный расчёт раскладки или режим «вписать в полотно»).
from modules.images.lib.microimg._collage import _PAD as _CAPTION_PAD, _caption_block, choose_layout

DEPTH = {'image/bgra8': 'image/bgra16', 'image/bgra16': 'image/bgra8', 'image/gray8': 'image/gray16',
         'image/gray16': 'image/gray8'}
COLORSPACE = {'image/bgra8': 'image/gray8', 'image/gray8': 'image/bgra8', 'image/bgra16': 'image/gray16',
              'image/gray16': 'image/bgra16'}
#: Входы доводчика и коллажа: растровые форматы и сырьё (вектор доводке не подлежит — он идёт текстом или плашкой).
RASTER_INPUTS = tuple(fmt.hint for fmt in formats.RASTER) + formats.RAW_HINTS
FIT_FORMATS = ('', 'png', 'jpeg')


async def _read(chunk):
    return raw.from_bytes(chunk, await body(chunk))


class _ConvertSession(AsyncSingleShotSession):
    PAIRS = {}

    async def process(self, input, parameters):
        target = self.PAIRS[input.type_hint].split('/')[1]
        image = await _read(input)
        return raw.to_chunk(await work.in_thread(microimg.convert, image, target))


class DepthSession(_ConvertSession):
    """Битность: 8 ↔ 16 бит на канал (16 → 8 — с потерями)."""
    PAIRS = DEPTH


class ColorspaceSession(_ConvertSession):
    """Цветное ↔ серое (в серое — с потерями)."""
    PAIRS = COLORSPACE


class AsciiSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        image = await _read(input)
        text = await work.in_thread(_ascii, image, parameters)
        return TextChunk(text, type_hint='text/plain')


def _ascii(image, parameters):
    return microimg.to_ascii(image.frames[0], cols=parameters['cols'], mode=parameters['mode'],
                             invert=parameters['invert'])


class ApplySession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        image = await _read(input)
        return raw.to_chunk(await work.in_thread(ops.apply, image, parameters['steps']))


def fit_plan(measures, parameters):
    """Целевой размер по трём шагам подряд, самый строгий побеждает (арх §6 `.compress`): уменьшить в `factor` раз →
    вписать большую сторону в `max_side` → вписать площадь в `max_pixels`."""
    width, height = measures.width_px, measures.height_px
    factor = max(1, parameters['factor'])
    width, height = width / factor, height / factor
    side = max(width, height)
    if parameters['max_side'] > 0 and side > parameters['max_side']:
        scale = parameters['max_side'] / side
        width, height = width * scale, height * scale
    if parameters['max_pixels'] > 0 and width * height > parameters['max_pixels']:
        scale = math.sqrt(parameters['max_pixels'] / (width * height))
        width, height = width * scale, height * scale
    return max(1, math.floor(width)), max(1, math.floor(height))


def _encode(image, fmt, quality):
    animated = image.meta.frame_count > 1
    if fmt == 'jpeg' and not animated:
        return microimg.encode_jpeg(jpeg_ready(image.frames[0]), quality=quality), 'image/jpeg', 'jpg'
    return microimg.encode_png(image), 'image/apng' if animated else 'image/png', 'png'


class FitSession(ImageSession):
    async def run(self, input, parameters):
        fmt_name = parameters['format']
        if fmt_name not in FIT_FORMATS:
            raise ValueError(f'fit: format is png, jpeg or empty (keep), got {fmt_name!r}')
        data = await body(input)
        is_raw = input.type_hint in formats.RAW_HINTS
        measures = measure.from_raw(input) if is_raw else measure.from_data(data)
        source = None if is_raw else formats.recognize(data[:formats.HEAD])
        # Доводчик — путь картинки в модель: снимок с пометкой EXIF «повернуть» ставится прямо (решение владельца
        # 27.10, п. 16 (б)); тулы и скрипты видят файл как есть, если не включён автоповорот при декодировании.
        orientation = ops.exif_orientation(data) if source is not None and source.name == 'jpeg' else None
        turned = orientation in ops.EXIF_TURNED
        sideways = orientation in ops.EXIF_SIDEWAYS
        stored_w, stored_h = measures.width_px, measures.height_px
        if sideways:
            measures = dataclasses.replace(measures, width_px=stored_h, height_px=stored_w)
        width, height = fit_plan(measures, parameters)
        keep = source is not None and (not fmt_name or fmt_name == source.name) and source.writable and not turned
        fits_bytes = parameters['max_bytes'] <= 0 or len(data) <= parameters['max_bytes']
        if keep and (width, height) == (measures.width_px, measures.height_px) and fits_bytes:
            return input
        same = source is not None and source.writable and source.name in ('png', 'jpeg')
        target = fmt_name or (source.name if same else 'png')
        if is_raw:
            image = raw.from_bytes(input, data)
        else:
            scale = 1
            if source.name == 'jpeg':
                want_w, want_h = (height, width) if sideways else (width, height)
                while scale < 8 and stored_w // (scale * 2) >= want_w and stored_h // (scale * 2) >= want_h:
                    scale *= 2
            image = microimg.decode(data, scale=scale)
            if turned:
                image = microimg.upright(image, orientation)
        quality = parameters['quality']
        while True:
            current = image.frames[0].meta
            if (current.width, current.height) != (width, height):
                image = ops.resize(image, width, height)
            encoded, hint, extension = _encode(image, target, quality)
            if parameters['max_bytes'] <= 0 or len(encoded) <= parameters['max_bytes'] or width * height <= 64:
                return DetachedBinaryChunk(encoded, type_hint=hint, extension=extension)
            if target == 'jpeg' and quality > 40:
                quality = max(40, quality - 15)
            else:
                width, height = max(1, int(width * 0.8)), max(1, int(height * 0.8))


#: Кегль подписей коллажа (умолчание `microimg.collage`): тот же и в расчёте раскладки, и в рисовании.
_CAPTION_SIZE = 14
#: Шагов подбора масштаба коллажа: двоичный поиск по масштабу, точность — доли процента стороны.
COLLAGE_SCALE_STEPS = 18


def collage_target(areas, canvas_pixels, shrink_factor):
    """Площадь коллажа (решения 28.10): полотно `canvas_pixels`, и слияние любой пачки, даже из одной картинки,
    уменьшает — не больше суммы площадей входов / `shrink_factor²`; `canvas_pixels` ≤ 0 — без предела полотна."""
    if shrink_factor < 1:
        raise ValueError(f'collage: shrink_factor is 1 or more, got {shrink_factor}')
    limit = sum(areas) / (shrink_factor * shrink_factor)
    return min(limit, canvas_pixels) if canvas_pixels > 0 else limit


def collage_scale(sizes, captions, target, caption_pos):
    """Масштаб картинок коллажа по решению владельца 28.10: полотно — `target` пикселей; раскладка ячеек с сохранением
    пропорций и местом под подписи считается укладчиком либы (тот же, что рисует коллаж), и масштаб — наибольший, при
    котором уложенное полотно влезает в `target`. Потом каждая картинка уменьшается до своей ячейки и рисуется."""
    total = sum(w * h for w, h in sizes)
    if total <= 0 or target <= 0:
        return 1.0
    aspect = (3 / 4) * (sum(w for w, _ in sizes) / len(sizes)) / (sum(h for _, h in sizes) / len(sizes))

    def area(scale):
        cells = []
        for (width, height), caption in zip(sizes, captions):
            cell_w, cell_h = max(1, int(width * scale)), max(1, int(height * scale))
            if caption and caption_pos in ('under', 'above'):
                block = _caption_block(caption, cell_w - 2 * _CAPTION_PAD, _CAPTION_SIZE, None, None)
                cell_h += block[1] + 2 * _CAPTION_PAD if block else 0
            cells.append((cell_w, cell_h))
        _, _, used_w, used_h = choose_layout(cells, 0, aspect)
        return used_w * used_h

    high = min(1.0, math.sqrt(target / total))
    if area(high) <= target:
        return high
    low = 0.0
    for _ in range(COLLAGE_SCALE_STEPS):
        middle = (low + high) / 2
        if area(middle) <= target:
            low = middle
        else:
            high = middle
    return low


class CollageSession(ImageSession):
    """Сначала раскладка под полотно, потом уменьшение каждой картинки до её ячейки, потом холст (решения 28.10) —
    огромной промежуточной картинки нет, уменьшение одно."""

    async def run(self, input, parameters):
        chunks = input if isinstance(input, (list, tuple)) else [input]
        given = list(parameters['captions'])
        decoded = []
        for chunk in chunks:
            data = await body(chunk)
            decoded.append(raw.from_bytes(chunk, data) if chunk.type_hint in formats.RAW_HINTS else microimg.decode(data))
        captions = [given[index] if index < len(given) else chunk.visible_name for index, chunk in enumerate(chunks)]
        sizes = [(image.frames[0].meta.width, image.frames[0].meta.height) for image in decoded]
        target = collage_target([w * h for w, h in sizes], parameters['canvas_pixels'], parameters['shrink_factor'])
        scale = collage_scale(sizes, captions, target, parameters['caption_pos'])
        images, names = [], {}
        for image, caption, (width, height) in zip(decoded, captions, sizes):
            cell = max(1, int(width * scale)), max(1, int(height * scale))
            if cell != (width, height):
                image = ops.resize(image, *cell)
            image = image if image.meta.frame_count > 1 else image.frames[0]
            images.append(image)
            names[id(image)] = caption
        made = microimg.collage(images, caption=lambda image: names.get(id(image), ''),
                                caption_pos=parameters['caption_pos'], caption_size=_CAPTION_SIZE)
        image = ops.as_animation(made)
        encoded = microimg.encode_png(image)
        hint = 'image/apng' if image.meta.frame_count > 1 else 'image/png'
        return DetachedBinaryChunk(encoded, type_hint=hint, extension='png')


class CanvasSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return raw.to_chunk(await work.in_thread(render.canvas, input))


class DiagramSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return raw.to_chunk(await work.in_thread(render.diagram, input))


class ChartSession(AsyncSingleShotSession):
    async def process(self, input, parameters):
        return raw.to_chunk(await work.in_thread(render.chart, input))


def effectors(settings):
    """Паспорта: конвертеры → обработчики → генераторы (порядок канона)."""
    native, limits, tools = settings.native.enabled, settings.limits_image, settings.tools
    local = dict(execution=EXECUTION_IN_PROCESS_ONLY, max_duration=PROCESS_DURATION)
    pooled = dict(execution=EXECUTION_POOL_ONLY, max_duration=CODEC_DURATION + PROCESS_DURATION, cost=cost(native))
    made = [
        Converter(name='converter_image_depth', session=DepthSession, pairs=DEPTH, routable=True, lossy=True, cost=100,
                  **local),
        Converter(name='converter_image_colorspace', session=ColorspaceSession, pairs=COLORSPACE, routable=True,
                  lossy=True, cost=100, **local),
    ]
    made.append(Converter(name='converter_image_to_ascii', session=AsciiSession,
                          pairs={hint: 'text/plain' for hint in formats.RAW_HINTS},
                          parameters=(Field('cols', 'int', default=tools.ascii_cols),
                                      Field('mode', 'str', default=tools.ascii_mode),
                                      Field('invert', 'bool', default=False)),
                          routable=True, lossy=True, cost=100, **local))
    made += [
        Processor(name='processor_image_apply', session=ApplySession, types=formats.RAW_HINTS,
                  parameters=(Field('steps', 'list'),), lossy=True, cost=100, **local),
        Processor(name='processor_image_fit', session=FitSession, types=RASTER_INPUTS,
                  parameters=(native_field(native), Field('max_side', 'int', default=limits.max_side),
                              Field('max_pixels', 'int', default=limits.max_pixels),
                              Field('max_bytes', 'int', default=limits.max_bytes),
                              Field('format', 'str', default=''), Field('factor', 'int', default=1),
                              Field('quality', 'int', default=settings.jpeg.default_quality)),
                  lossy=True, **pooled),
        Processor(name='processor_image_collage', session=CollageSession, types=RASTER_INPUTS,
                  parameters=(native_field(native), Field('canvas_pixels', 'int',
                                                          default=settings.compress.canvas_pixels),
                              Field('shrink_factor', 'int', default=settings.compress.shrink_factor),
                              Field('captions', 'list', default=[]),
                              Field('caption_pos', 'str', default='under')),
                  lossy=True, **pooled),
    ]
    raw8 = ('image/bgra8',)
    made += [
        Generator(name='generator_image_canvas', session=CanvasSession, output_types=raw8, cost=10,
                  input_schema=Schema((Field('width_px', 'int'), Field('height_px', 'int'),
                                       Field('color', 'str', default='white'))), **local),
        Generator(name='generator_image_diagram', session=DiagramSession, output_types=raw8, cost=100,
                  input_schema=render.DIAGRAM_SCHEMA, **local),
        Generator(name='generator_image_chart', session=ChartSession, output_types=raw8, cost=100,
                  input_schema=render.CHART_SCHEMA, **local),
    ]
    return made
