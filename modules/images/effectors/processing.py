# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конвертеры, обработчики и генераторы изображений (арх §9).

- Конвертеры битности и цветности — над сырьём, в процессе системы (тяжёлое — в потоке слоя `sync`).
- `converter_image_to_ascii` — из растра или сырья в пуле: декодирует сам, jpeg — сразу уменьшенным (по шапке);
  режим «авто» и легенда — `modules.images.ascii`.
- `processor_image_apply` — один обработчик на все операции с инструкцией `steps` (канон 043), за один проход.
- `processor_image_fit` (доводчик под пределы), `processor_image_collage` и `processor_image_storyboard`
  (раскадровка анимации в неподвижную сетку) — в пуле воркеров: им нужны декод и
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
from modules.images import ascii, formats, measure, ops, raw, render, work
from modules.images.effectors.common import (CODEC_DURATION, PROCESS_DURATION, ImageSession, body, cost,
                                             jpeg_ready, native_field)
from modules.images.lib import microimg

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


class AsciiSession(ImageSession):
    """Картинка → ascii-арт для текстовой модели одним шагом в воркере (`modules.images.ascii`): декод сразу
    уменьшенный — размер из шапки, jpeg раскрывается шагом 1/2, 1/4 или 1/8 ровно настолько, чтобы хватило рабочего
    растра режима (фото 12 Мпикс на 100 колонок — 1/8: доли секунды вместо десяти); режим «авто» — фото по яркости,
    синтетика по контурам; `legend` — легенда первой строкой и арт в блоке кода. `auto_orient` — поставить снимок прямо
    по пометке EXIF (путь в модель; тул берёт файл как есть)."""

    async def run(self, input, parameters):
        cols, mode = parameters['cols'], parameters['mode']
        if mode not in ascii.MODES:
            raise ValueError(f'ascii: mode is {", ".join(ascii.MODES)}, got {mode!r}')
        if cols < 1:
            raise ValueError(f'ascii: cols is 1 or more, got {cols}')
        data = await body(input)
        if input.type_hint in formats.RAW_HINTS:
            image = raw.from_bytes(input, data)
        else:
            image = microimg.decode(data, scale=_ascii_scale(data, cols, mode, parameters['auto_orient']),
                                    auto_orient=parameters['auto_orient'])
        text = ascii.render(image.frames[0], cols=cols, mode=mode, invert=parameters['invert'],
                            top16_at=parameters['synthetic_top16'], repeat_at=parameters['synthetic_repeat'],
                            legend=parameters['legend'])
        return TextChunk(text, type_hint='text/plain')


def _ascii_scale(data, cols, mode, auto_orient):
    source = formats.recognize(data[:formats.HEAD])
    if source is None or source.name != 'jpeg':
        return 1
    measures = measure.from_data(data, source)
    stored_w, stored_h = measures.width_px, measures.height_px
    sideways = auto_orient and ops.exif_orientation(data) in ops.EXIF_SIDEWAYS
    if sideways:
        want_h, want_w = ascii.need(stored_h, stored_w, cols, mode)
    else:
        want_w, want_h = ascii.need(stored_w, stored_h, cols, mode)
    return ops.jpeg_scale(stored_w, stored_h, want_w, want_h)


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
                scale = ops.jpeg_scale(stored_w, stored_h, want_w, want_h)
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


class CollageSession(ImageSession):
    """Коллаж всей пачки на полотне (решения 28.10): раскладку под `canvas_pixels` с подписями считает либа, каждая
    картинка уменьшается один раз сразу до своей ячейки, огромного промежуточного монтажа нет; `shrink_factor` — слияние
    любой пачки, даже из одной картинки, уменьшает (масштаб не больше 1/shrink_factor); `canvas_pixels` ≤ 0 — без
    предела полотна."""

    async def run(self, input, parameters):
        chunks = input if isinstance(input, (list, tuple)) else [input]
        given = list(parameters['captions'])
        if parameters['shrink_factor'] < 1:
            raise ValueError(f'collage: shrink_factor is 1 or more, got {parameters["shrink_factor"]}')
        images = []
        for chunk in chunks:
            data = await body(chunk)
            image = raw.from_bytes(chunk, data) if chunk.type_hint in formats.RAW_HINTS else microimg.decode(data)
            images.append(image if image.meta.frame_count > 1 else image.frames[0])
        captions = [given[index] if index < len(given) else chunk.visible_name for index, chunk in enumerate(chunks)]
        bound = {'max_pixels': parameters['canvas_pixels']} if parameters['canvas_pixels'] > 0 else {}
        made = microimg.collage(images, caption=captions, caption_pos=parameters['caption_pos'],
                                shrink=parameters['shrink_factor'], **bound)
        image = ops.as_animation(made)
        encoded = microimg.encode_png(image)
        hint = 'image/apng' if image.meta.frame_count > 1 else 'image/png'
        return DetachedBinaryChunk(encoded, type_hint=hint, extension='png')


def storyboard_picks(total, limit):
    """Номера кадров раскадровки (с 0): все, если их не больше `limit`; иначе `limit` штук равномерно с пропусками —
    первый и последний всегда."""
    if total <= limit:
        return list(range(total))
    if limit == 1:
        return [0]
    return sorted({round(step * (total - 1) / (limit - 1)) for step in range(limit)})


def storyboard_caption(template, index, total, start_ms):
    return template.format(index=index + 1, total=total, time=f'{start_ms / 1000:.2f}')


#: Раскадровка: полотно не меньше `STORYBOARD_FLOOR` пикселей; ячейка кадра не уже `STORYBOARD_CELL` — подпись под
#: кадром влезает в строку-две (кадр уже — увеличивается целым множителем ближайшим соседом, не больше
#: `STORYBOARD_ZOOM`; меньше при сжатии по байтам — полотно дальше не уменьшается); сжатая сетка не влезла в
#: `max_bytes` — полотно уменьшается в `STORYBOARD_STEP` раз.
STORYBOARD_FLOOR = 100_000
STORYBOARD_CELL = 120
STORYBOARD_ZOOM = 8
STORYBOARD_STEP = 0.7
#: Промежуток между ячейками сетки, пикселей: соседние кадры не сливаются в одну картинку.
STORYBOARD_GAP = 8
#: Сколько раз уточнять раскладку: соотношение сторон сетки считается по ячейке прошлой раскладки.
STORYBOARD_PASSES = 3


def storyboard_plan(sizes, captions, canvas):
    """Раскладка либы (`plan_collage`) в ровную сетку близкую к квадрату, кадры по порядку строками. Упаковщик либы
    ставит прямоугольники под заданное соотношение сторон полотна; соотношение сетки — по ячейке (кадр с полосой
    подписи), а высоту полосы знает только раскладка с подписями — поэтому раскладка уточняется."""
    cols = math.ceil(math.sqrt(len(sizes)))
    rows = math.ceil(len(sizes) / cols)
    plan = microimg.plan_collage(sizes, captions, caption_pos='under', cols=cols, rows=rows, gap=STORYBOARD_GAP,
                                 max_pixels=canvas)
    for _ in range(STORYBOARD_PASSES):
        x, y, width, _height = plan.cells[0].image
        _cx, cy, _cw, ch = plan.cells[0].caption
        cell_height = cy + ch - y
        aspect = cols * (width + STORYBOARD_GAP) / (rows * (cell_height + STORYBOARD_GAP))
        plan = microimg.plan_collage(sizes, captions, caption_pos='under', gap=STORYBOARD_GAP, max_pixels=canvas,
                                     target_aspect=aspect)
    return plan


class StoryboardSession(ImageSession):
    """Раскадровка анимации (письмо головной сессии 28.10, решение владельца): кадры одной анимации по порядку — в
    неподвижную сетку близкую к квадрату, под каждым подпись по шаблону. Кадров больше `max_frames` — берутся
    равномерно с пропусками; сетка с подписями — в `canvas_pixels`; сжатая больше `max_bytes` — полотно уменьшается.
    Раскладку и уменьшение каждого кадра сразу до ячейки делает либа (`collage` над неподвижными кадрами — в отличие от
    коллажа анимаций, кадры не проигрываются параллельно)."""

    async def run(self, input, parameters):
        if parameters['max_frames'] < 1:
            raise ValueError(f'storyboard: max_frames is 1 or more, got {parameters["max_frames"]}')
        if parameters['canvas_pixels'] < STORYBOARD_FLOOR:
            raise ValueError(f'storyboard: canvas_pixels is {STORYBOARD_FLOOR} or more, got '
                             f'{parameters["canvas_pixels"]}')
        data = await body(input)
        image = raw.from_bytes(input, data) if input.type_hint in formats.RAW_HINTS else microimg.decode(data)
        frames = image.frames
        starts, clock = [], 0
        for frame in frames:
            starts.append(clock)
            clock += max(0, frame.meta.duration_ms)
        picks = storyboard_picks(len(frames), parameters['max_frames'])
        chosen = [frames[index] for index in picks]
        captions = [storyboard_caption(parameters['caption'], index, len(frames), starts[index]) for index in picks]
        width, height = chosen[0].meta.width, chosen[0].meta.height
        if width < STORYBOARD_CELL:
            zoom = min(STORYBOARD_ZOOM, math.ceil(STORYBOARD_CELL / width))
            width, height = width * zoom, height * zoom
            chosen = [microimg.resize(frame, width, height, method='nearest') for frame in chosen]
        sizes = [(frame.meta.width, frame.meta.height) for frame in chosen]
        canvas = parameters['canvas_pixels']
        while True:
            plan = storyboard_plan(sizes, captions, canvas)
            made = microimg.collage(chosen, caption=captions, caption_pos='under', plan=plan)
            encoded = microimg.encode_png(ops.as_animation(made))
            smaller = int(canvas * STORYBOARD_STEP)
            limit = parameters['max_bytes']
            if limit <= 0 or len(encoded) <= limit or smaller < STORYBOARD_FLOOR \
                    or plan.cells[0].image[2] * STORYBOARD_STEP ** 0.5 < STORYBOARD_CELL:
                return DetachedBinaryChunk(encoded, type_hint='image/png', extension='png')
            canvas = smaller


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
    # Одно ребро «растр → текст» (декод внутри, сразу уменьшенный): маршрут без промежуточного сырья во весь кадр.
    made.append(Converter(name='converter_image_to_ascii', session=AsciiSession,
                          pairs={hint: 'text/plain' for hint in RASTER_INPUTS},
                          parameters=(native_field(native), Field('cols', 'int', default=tools.ascii_cols),
                                      Field('mode', 'str', default=tools.ascii_mode),
                                      Field('invert', 'bool', default=False),
                                      Field('auto_orient', 'bool', default=True),
                                      Field('legend', 'bool', default=True),
                                      Field('synthetic_top16', 'float', default=tools.ascii_synthetic_top16),
                                      Field('synthetic_repeat', 'float', default=tools.ascii_synthetic_repeat)),
                          routable=True, lossy=True, **pooled))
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
        Processor(name='processor_image_storyboard', session=StoryboardSession, types=RASTER_INPUTS,
                  parameters=(native_field(native),
                              Field('max_frames', 'int', default=settings.storyboard.max_frames),
                              Field('canvas_pixels', 'int', default=settings.storyboard.canvas_pixels),
                              Field('max_bytes', 'int', default=settings.storyboard.max_bytes),
                              Field('caption', 'str', default=settings.storyboard.caption)),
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
