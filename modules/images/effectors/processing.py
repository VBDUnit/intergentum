# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конвертеры, обработчики и генераторы изображений (арх §9).

- Конвертеры битности и цветности — над сырьём, в процессе системы (тяжёлое — в потоке слоя `sync`).
- `converter_image_to_ascii` — из растра или сырья в пуле: декодирует сам, jpeg — сразу уменьшенным (по шапке);
  режим «авто» и легенда — `modules.images.ascii`.
- `processor_image_apply` — один обработчик на все операции с инструкцией `steps` (канон 043), за один проход.
- `processor_image_fit` (доводчик под пределы), `processor_image_collage` и `processor_image_storyboard`
  (раскадровка анимации в неподвижную сетку) — только сырьё → сырьё, в пуле воркеров (тяжёлая работа с пикселями);
  декод и кодирование вокруг них ставят правила политик инференса и сжатия цепочкой (арх §6, решение владельца
  30.10). Сырьё уже в пределах — доводчик отдаёт входной чанк как есть (сигнал остановки цепочки).
- Генераторы полотна, диаграммы и графика — структура → сырьё `bgra8`."""
import math

from kernel.entities.chunks import READ_ALL_LIMIT, TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import (EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY, AsyncSingleShotSession, Converter,
                               EffectorInputError, Field, Generator, Processor, Schema)
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.images import ascii, formats, limits as tool_limits, measure, ops, raw, render, work
from modules.images.effectors.common import (CODEC_DURATION, PROCESS_DURATION, ImageSession, body, cost,
                                             native_field)
from modules.images.lib import microimg

#: Битность, маршрутизируемая часть (канон v26.170, арх images §9): у маршрутизируемого конвертера у входа один выход
#: (гейт ядра 043) — «8 ↔ 16» и float → 8 бит (по ней маршрутизатор ведёт float-сырьё к кодировщикам).
DEPTH = {'image/bgra8': 'image/bgra16', 'image/bgra16': 'image/bgra8', 'image/gray8': 'image/gray16',
         'image/gray16': 'image/gray8', 'image/gray32f': 'image/gray8', 'image/bgra32f': 'image/bgra8'}
#: Остальные пары битности — немаршрутизируемым `converter_image_depth_extra` (решение владельца 04.11): float → 16 бит
#: и целые → float (0…1); зовут по имени.
DEPTH_EXTRA = {'image/gray32f': 'image/gray16', 'image/bgra32f': 'image/bgra16', 'image/gray8': 'image/gray32f',
               'image/gray16': 'image/gray32f', 'image/bgra8': 'image/bgra32f', 'image/bgra16': 'image/bgra32f'}
COLORSPACE = {'image/bgra8': 'image/gray8', 'image/gray8': 'image/bgra8', 'image/bgra16': 'image/gray16',
              'image/gray16': 'image/bgra16', 'image/bgra32f': 'image/gray32f', 'image/gray32f': 'image/bgra32f'}
#: Входы ascii-конвертера: растровые форматы и сырьё (вектор идёт к модели текстом или плашкой).
RASTER_INPUTS = tuple(fmt.hint for fmt in formats.RASTER) + formats.RAW_HINTS


async def _read(chunk):
    return raw.from_bytes(chunk, await body(chunk))


class _ConvertSession(AsyncSingleShotSession):
    PAIRS = {}

    async def process(self, input, parameters):
        target = self.PAIRS[input.type_hint].split('/')[1]
        image = await _read(input)
        return raw.to_chunk(await work.in_thread(self.convert, image, target, parameters), keep_float=True)

    @staticmethod
    def convert(image, target, parameters):
        return microimg.convert(image, target)


class DepthSession(_ConvertSession):
    """Битность: 8 ↔ 16 бит на канал (16 → 8 — с потерями); float → целые по `mapping` (`normalize` — диапазон значений
    кадра → 0…1, `clamp` — 0…1 как есть; канон v26.170)."""
    PAIRS = DEPTH

    @staticmethod
    def convert(image, target, parameters):
        return ops.depth(image, target, parameters['mapping'])


class DepthExtraSession(DepthSession):
    """Битность, немаршрутизируемые пары: float → 16 бит по `mapping`, целые → float (0…1)."""
    PAIRS = DEPTH_EXTRA


class ColorspaceSession(_ConvertSession):
    """Цветное ↔ серое (в серое — с потерями); float-сырьё остаётся float (`bgra32f` ↔ `gray32f`)."""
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


class ColorScopeSession(ImageSession):
    """Растр → PNG прибора и текст измерений в одном пуловом сеансе."""

    async def run(self, input, parameters):
        organism = microimg.Homeostasis(microimg.DEFAULT)
        with organism.scope():
            organism.stress(1 + input.size // 8192)
            organism.charge(input.size)
            source = await body(input)
            if input.type_hint in formats.PIPELINE_HINTS:
                count = raw.frame_count(input)
                if count > tool_limits.FRAMES_IN:
                    raise microimg.LimitExceededError(f'at most {tool_limits.FRAMES_IN} input frames')
                organism.stress(1 + count + input.size // 4096)
                with organism.scope():
                    organism.charge(input.size + count * 512)
                    source = raw.from_bytes(input, source)
            organism.release(input.size)
            png, report = microimg.color_scope_png(source, homeostasis=organism,
                                                   max_frames=tool_limits.FRAMES_IN, **parameters['options'])
            organism.charge(len(png) * 2 + 8192)
            return (TextChunk(report, type_hint='text/plain'),
                    DetachedBinaryChunk(png, type_hint='image/png', extension='png'))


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
        return raw.to_chunk(await work.in_thread(ops.apply, image, parameters['steps']),
                            keep_float=input.type_hint in formats.FLOAT_HINTS)


#: Запас предела байт (арх §9 `processor_image_fit`): вес сырья ×1.02 — у png шумной картинки бывает чуть больше
#: сырья, а после кодирования картинка обязана быть в пределах с первого раза.
RAW_WEIGHT_MARGIN = 1.02


def raw_weight(width, height, bytes_per_pixel):
    """Вес сырья по канону (арх §6): ширина × высота × байт на пиксель."""
    return width * height * bytes_per_pixel


def fit_plan(width, height, bytes_per_pixel, parameters):
    """Целевой размер по шагам подряд, самый строгий побеждает (арх §6): уменьшить в `factor` раз → вписать большую
    сторону в `max_side` → вписать площадь в `max_pixels` → вписать вес сырья (с запасом 2%) в `max_bytes`. Предел
    0 — без предела."""
    factor = max(1, parameters['factor'])
    width, height = width / factor, height / factor
    side = max(width, height)
    if parameters['max_side'] > 0 and side > parameters['max_side']:
        scale = parameters['max_side'] / side
        width, height = width * scale, height * scale
    if parameters['max_pixels'] > 0 and width * height > parameters['max_pixels']:
        scale = math.sqrt(parameters['max_pixels'] / (width * height))
        width, height = width * scale, height * scale
    limit = parameters['max_bytes']
    if limit > 0 and raw_weight(width, height, bytes_per_pixel) * RAW_WEIGHT_MARGIN > limit:
        scale = math.sqrt(limit / (raw_weight(width, height, bytes_per_pixel) * RAW_WEIGHT_MARGIN))
        width, height = width * scale, height * scale
    return max(1, math.floor(width)), max(1, math.floor(height))


class FitSession(ImageSession):
    """Доводчик к пределам (арх §9, решение владельца 30.10): только сырьё → сырьё того же типа; декод и кодирование
    вокруг него ставят правила политик. Уже в пределах — входной чанк как есть (ноль лишней работы, сигнал остановки
    цепочки). Анимация уменьшается, оставаясь анимацией."""

    async def run(self, input, parameters):
        if input.type_hint not in formats.PIPELINE_HINTS:
            raise ValueError(f'fit: raw pixels only (image/bgra8, bgra16, gray8, gray16, gray32f, bgra32f), got '
                             f'{input.type_hint!r}')
        measures = measure.from_raw(input)
        width, height = fit_plan(measures.width_px, measures.height_px, microimg.bytes_per_pixel(measures.format),
                                 parameters)
        if (width, height) == (measures.width_px, measures.height_px):
            return input
        image = raw.from_bytes(input, await body(input))
        return raw.to_chunk(ops.resize(image, width, height), keep_float=input.type_hint in formats.FLOAT_HINTS)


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
            if chunk.type_hint not in formats.RAW_HINTS:
                raise ValueError(f'collage: raw pixels only, got {chunk.type_hint!r} ({chunk.visible_name})')
            image = raw.from_bytes(chunk, await body(chunk))
            images.append(image if image.meta.frame_count > 1 else image.frames[0])
        captions = [given[index] if index < len(given) else chunk.visible_name for index, chunk in enumerate(chunks)]
        bound = {'max_pixels': parameters['canvas_pixels']} if parameters['canvas_pixels'] > 0 else {}
        made = microimg.collage(images, caption=captions, caption_pos=parameters['caption_pos'],
                                shrink=parameters['shrink_factor'], **bound)
        return raw.to_chunk(ops.as_animation(made))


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


#: Реплики по кадрам от чужого модуля (реестр 120: `frame_captions`, глобальный; пишет разбор ключевых кадров видео):
#: `[[время_с, текст], …]` в порядке кадров — подпись кадра «время · реплика».
FRAME_CAPTIONS_KEY = 'frame_captions'
STORYBOARD_SUMMARY = 'images.storyboard_summary'


def frame_captions(chunk, count):
    """Подписи кадров из `frame_captions` с временем и необязательной репликой или `None`, если мета не подходит."""
    found, value = chunk.meta.find_visible(FRAME_CAPTIONS_KEY)
    if not found or not isinstance(value, list) or len(value) != count:
        return None
    lines = []
    for entry in value:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            return None
        at, subtitle = entry
        if at is not None and not isinstance(at, (int, float)):
            return None
        time = 'Time unknown' if at is None else f'{float(at):.2f} s'
        text = ' '.join(str(subtitle or '').split())
        lines.append(f'{time} · {text}' if text else time)
    return lines


#: Раскадровка: полотно не меньше `STORYBOARD_FLOOR` пикселей; ячейка кадра не уже `STORYBOARD_CELL` — подпись под
#: кадром влезает в строку-две (кадр уже — увеличивается целым множителем ближайшим соседом, не больше
#: `STORYBOARD_ZOOM`; меньше при сжатии по байтам — полотно дальше не уменьшается); вес сырья сетки не влез в
#: `max_bytes` — полотно уменьшается в `STORYBOARD_STEP` раз.
STORYBOARD_FLOOR = 100_000
STORYBOARD_CELL = 120
STORYBOARD_ZOOM = 8
STORYBOARD_STEP = 0.7
#: Предел входного сырья видео. 16 кадров UHD BGRA8 занимают около 506 МиБ до уменьшения.
STORYBOARD_VIDEO_INPUT_BYTES = 1024 ** 3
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
    равномерно с пропусками; сетка с подписями — в `canvas_pixels`; вес сырья сетки больше `max_bytes` — полотно
    уменьшается. Раскладку и уменьшение каждого кадра сразу до ячейки делает либа (`collage` над неподвижными кадрами — в отличие от
    коллажа анимаций, кадры не проигрываются параллельно)."""

    async def run(self, input, parameters):
        if parameters['max_frames'] < 1:
            raise ValueError(f'storyboard: max_frames is 1 or more, got {parameters["max_frames"]}')
        if parameters['canvas_pixels'] < STORYBOARD_FLOOR:
            raise ValueError(f'storyboard: canvas_pixels is {STORYBOARD_FLOOR} or more, got '
                             f'{parameters["canvas_pixels"]}')
        if input.type_hint not in formats.RAW_HINTS:
            raise ValueError(f'storyboard: raw pixels only, got {input.type_hint!r}')
        is_video = raw.info(input).get('source_format') == 'video'
        limit = STORYBOARD_VIDEO_INPUT_BYTES if is_video else READ_ALL_LIMIT
        if input.size > limit:
            raise EffectorInputError(f'images.storyboard_input_limit:{input.size}:{limit}')
        image = raw.from_bytes(input, await input.read_all_async(limit=limit))
        frames = image.frames
        starts, clock = [], 0
        for frame in frames:
            starts.append(clock)
            clock += max(0, frame.meta.duration_ms)
        picks = storyboard_picks(len(frames), parameters['max_frames'])
        chosen = [frames[index] for index in picks]
        lines = frame_captions(input, len(frames))
        if lines is not None:
            captions = [f'{position}/{len(picks)} · {lines[index]}'
                        for position, index in enumerate(picks, 1)]
        else:
            captions = [storyboard_caption(parameters['caption'], index, len(frames), starts[index])
                        for index in picks]
        width, height = chosen[0].meta.width, chosen[0].meta.height
        if width < STORYBOARD_CELL:
            zoom = min(STORYBOARD_ZOOM, math.ceil(STORYBOARD_CELL / width))
            width, height = width * zoom, height * zoom
            chosen = [microimg.resize(frame, width, height, method='nearest') for frame in chosen]
        sizes = [(frame.meta.width, frame.meta.height) for frame in chosen]
        canvas = parameters['canvas_pixels']
        while True:
            plan = storyboard_plan(sizes, captions, canvas)
            made = ops.as_animation(microimg.collage(chosen, caption=captions, caption_pos='under', plan=plan))
            smaller = int(canvas * STORYBOARD_STEP)
            limit = parameters['max_bytes']
            # Предел — вес сырья сетки, мера та же, что у доводчика (решение владельца 30.10).
            meta = made.frames[0].meta
            weight = raw_weight(meta.width, meta.height, microimg.bytes_per_pixel(meta.pixel_format))
            if limit <= 0 or weight <= limit or smaller < STORYBOARD_FLOOR or \
                    plan.cells[0].image[2] * STORYBOARD_STEP ** 0.5 < STORYBOARD_CELL:
                result = raw.to_chunk(made)
                if is_video:
                    count = len(picks)
                    noun = 'frame' if count == 1 else 'frames'
                    result.meta.set(AREA_SEMILOCAL, STORYBOARD_SUMMARY,
                                    f'Storyboard contains {count} distinct sampled video {noun}.')
                return result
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
        Converter(name='converter_image_depth', session=DepthSession, pairs=DEPTH,
                  parameters=(Field('mapping', 'str', default=ops.MAPPINGS[0]),), routable=True, lossy=True, cost=100,
                  **local),
        Converter(name='converter_image_depth_extra', session=DepthExtraSession, pairs=DEPTH_EXTRA,
                  parameters=(Field('mapping', 'str', default=ops.MAPPINGS[0]),), routable=False, lossy=True,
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
        Converter(name='converter_image_color_scope', session=ColorScopeSession,
                  pairs=tuple((hint, output) for hint in RASTER_INPUTS + formats.FLOAT_HINTS
                              for output in ('text/plain', 'image/png')),
                  parameters=(native_field(native), Field('options', 'dict')),
                  routable=False, lossy=True, **pooled),
        Processor(name='processor_image_apply', session=ApplySession, types=formats.PIPELINE_HINTS,
                  parameters=(Field('steps', 'list'),), lossy=True, cost=100, **local),
        Processor(name='processor_image_fit', session=FitSession, types=formats.PIPELINE_HINTS,
                  parameters=(native_field(native), Field('max_side', 'int', default=limits.max_side),
                              Field('max_pixels', 'int', default=limits.max_pixels),
                              Field('max_bytes', 'int', default=limits.max_bytes),
                              Field('factor', 'int', default=1)),
                  lossy=True, **pooled),
        Processor(name='processor_image_collage', session=CollageSession, types=formats.RAW_HINTS,
                  parameters=(native_field(native), Field('canvas_pixels', 'int',
                                                          default=settings.compress.canvas_pixels),
                              Field('shrink_factor', 'int', default=settings.compress.shrink_factor),
                              Field('captions', 'list', default=[]),
                              Field('caption_pos', 'str', default='under')),
                  lossy=True, **pooled),
        Processor(name='processor_image_storyboard', session=StoryboardSession, types=formats.RAW_HINTS,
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
