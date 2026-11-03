# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы генерации и растеризации (арх §7): пустой холст, диаграмма из описания, график из данных, растр из вектора (svg,
emf, wmf — одна схема аргументов; `image_render_svg` — знакомый синоним). Растеризация вектора — только этим тулом,
никогда автомаршрутизацией. Описание диаграммы и графика — структура строгим YAML ядра. Снапшот-контракт
«рестарт».

Пустой холст (письмо головной сессии 02.11, п.2: агенту не из чего было начать рисунок) — готовым генератором модуля
`generator_image_canvas` (эффектор полотна, арх §9), результат — png. Вектор текстом (там же, п.3: svg, который модель
пишет сама, вложением сделать нечем) — аргумент `svg` у `image_render_vector`: текст становится бинарным чанком svg и
идёт тем же путём, что вложение-вектор; источник — ровно один из двух."""
from kernel.multimodal import StructureError
from kernel.tools import ToolArgument
from modules.images import formats, limits, parse, raw, render, state, texts, work
from modules.images.lib import microimg
from modules.images.tools.common import (GROUP_RENDER, Refusal, bytes_within, descriptor, effector, kind_of, refusing,
                                         save, single, text_within, typed)

SVG_FORMAT = formats.BY_NAME['svg']

SPEC_HELP = {'ru': 'описание в YAML (блочный стиль)', 'en': 'a description in YAML (block style)'}


def _spec(text, schema):
    """Описание от модели — строгим YAML ядра (свой разбор не пишется)."""
    text_within(text, limits.SPEC, 'spec')
    try:
        documents = state.CTX.kernel_parse_strict_yaml_non_atomic(text)
    except ValueError as error:
        raise ValueError(f'spec is not valid YAML: {error}') from error
    if len(documents) != 1 or not isinstance(documents[0], dict):
        raise ValueError('spec: give one mapping (keys and values)')
    try:
        return schema.coerce(documents[0], where='spec')
    except StructureError as error:
        raise ValueError(str(error)) from error


@refusing
async def image_render_diagram(spec):
    frame = await work.in_thread(render.diagram, _spec(spec, render.DIAGRAM_SCHEMA))
    return await save(frame_animation(frame), None, 'png')


@refusing
async def image_render_chart(spec):
    frame = await work.in_thread(render.chart, _spec(spec, render.CHART_SCHEMA))
    return await save(frame_animation(frame), None, 'png')


def frame_animation(frame):
    return microimg.still_animation(frame)


def _side(text, what):
    """Сторона холста — целое 1..`limits.SIDE_OUT` (дробная сторона пикселей не бывает)."""
    value = parse.number(text, what, minimum=1, maximum=limits.SIDE_OUT)
    if value != int(value):
        raise ValueError(f'{what}: expected a whole number of pixels, got {text!r}')
    return int(value)


@refusing
async def image_create_canvas(width, height, color):
    parse.color(color)          # кривой цвет — отказ текстом до генератора
    made = await effector('generator_image_canvas').invoke_async(
        {'width_px': _side(width, 'width'), 'height_px': _side(height, 'height'), 'color': color})
    return await save(await raw.read(made), None, 'png')


def _vector_source(image, svg):
    """Ровно один источник: вложение-вектор или текст svg → `(чанк, формат)`; текст — бинарным чанком svg (байты
    родились в памяти — дверь «из байтов», навык modules/pitfalls §0в)."""
    has_svg = svg is not None and svg.strip() != ''
    given = [name for name, present in (('image', bool(image)), ('svg', has_svg)) if present]
    if len(given) != 1:
        raise Refusal(texts.text('vector_source', got=', '.join(given) or '—'))
    if has_svg:
        data = text_within(svg, limits.SVG_TEXT, 'svg').encode('utf-8')
        if not formats.is_svg(data):
            raise Refusal(texts.text('not_svg_text'))
        return state.CTX.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=SVG_FORMAT.hint,
                                                                      extension='svg'), SVG_FORMAT
    chunk = single(image)
    fmt = kind_of(chunk)
    if fmt == 'raw' or not fmt.vector:
        raise Refusal(texts.text('not_vector', name=chunk.visible_name))
    return chunk, fmt


@refusing
async def image_render_vector(image=None, svg=None, size=None, antialias='true', aa_samples='4'):
    chunk, fmt = _vector_source(image, svg)
    bytes_within(chunk, limits.BYTES_VECTOR)
    width = height = 0
    if size and size.strip():
        values = size.lower().replace(' ', '').split('x')
        if len(values) > 2:
            raise ValueError(f'size {size!r}: use WxH, Wx or xH')
        width = int(parse.number(values[0], 'size', minimum=0, maximum=limits.SIDE_OUT)) if values[0] else 0
        height = (int(parse.number(values[1], 'size', minimum=0, maximum=limits.SIDE_OUT))
                  if len(values) > 1 and values[1] else 0)
    decoded = await effector(f'decoder_image_{fmt.name}').invoke_async(typed(chunk, fmt), {
        'width': width, 'height': height, 'antialias': parse.flag(antialias, 'antialias'),
        'aa_samples': int(parse.number(aa_samples, 'aa_samples', minimum=1, maximum=limits.AA_SAMPLES))})
    return await save(await raw.read(decoded), None, 'png')


def tools(settings):
    vector_arguments = (
        ToolArgument('image', 'chunks', {'ru': 'векторное изображение-вложение (svg, emf, wmf); или svg, не оба',
                                         'en': 'a vector image attachment (svg, emf, wmf); or svg, not both'},
                     optional=True),
        ToolArgument('svg', 'text', {'ru': 'текст svg целиком, от <svg …> до </svg>; или image, не оба',
                                     'en': 'the whole svg text, from <svg …> to </svg>; or image, not both'},
                     optional=True),
        ToolArgument('size', 'text', {'ru': 'WxH, Wx или xH; по умолчанию — из вектора',
                                      'en': 'WxH, Wx or xH; by default from the vector'}, optional=True),
        ToolArgument('antialias', 'text', {'ru': 'true — сглаживание', 'en': 'true: antialiasing'}, optional=True,
                     default='true'),
        ToolArgument('aa_samples', 'text', {'ru': 'качество сглаживания (выборок)', 'en': 'antialiasing samples'},
                     optional=True, default='4'))
    vector_description = {
        'ru': 'Растеризовать векторное изображение (svg, emf, wmf) в png. Источник — ровно один: вложение в image или '
              'svg, который вы пишете сами, текстом в svg (так удобно рисовать логотипы, значки, простые схемы). '
              'Вектор модель читает текстом; растр нужен, чтобы увидеть картинку или передать её дальше как '
              'изображение.',
        'en': 'Rasterize a vector image (svg, emf, wmf) to png. Give exactly one source: an attachment in image, or '
              'svg you write yourself as text in svg (handy for logos, icons, simple drawings). A model reads vectors '
              'as text; a raster is needed to see the picture or to pass it on as an image.'}
    canvas_arguments = (
        ToolArgument('width', 'text', {'ru': f'ширина, пикселей (1..{limits.SIDE_OUT})',
                                       'en': f'width in pixels (1..{limits.SIDE_OUT})'}),
        ToolArgument('height', 'text', {'ru': f'высота, пикселей (1..{limits.SIDE_OUT})',
                                        'en': f'height in pixels (1..{limits.SIDE_OUT})'}),
        ToolArgument('color', 'text', {'ru': 'цвет заливки: имя (white), #RRGGBB, #RRGGBBAA, rgb(…) или transparent',
                                       'en': 'fill colour: a name (white), #RRGGBB, #RRGGBBAA, rgb(…) or transparent'},
                     optional=True, default=settings.tools.canvas_color))
    return (
        (descriptor('image_create_canvas', {
            'ru': 'Создать пустое изображение (холст) заданного размера, залитое одним цветом, — png. С него начинают '
                  'рисунок с нуля: дальше рисуют тулами image_draw_* и вставляют картинки image_paste. Пример: '
                  'width 400, height 300, color white.',
            'en': 'Create a blank image (canvas) of the given size filled with one colour, as png. Start a drawing '
                  'from scratch with it, then draw with the image_draw_* tools and paste pictures with image_paste. '
                  'Example: width 400, height 300, color white.'},
            canvas_arguments, group=GROUP_RENDER, aliases=('image_new',)), image_create_canvas),
        (descriptor('image_render_diagram', {
            'ru': 'Нарисовать диаграмму «узлы и связи» по описанию: nodes (id, label), edges (from, to, label), '
                  'direction TB (сверху вниз) или LR (слева направо). Пример (YAML):\nnodes: [a, b]\nedges:\n'
                  '  - from: a\n    to: b',
            'en': 'Draw a nodes-and-links diagram from a description: nodes (id, label), edges (from, to, label), '
                  'direction TB (top to bottom) or LR (left to right). Example (YAML):\nnodes: [a, b]\nedges:\n'
                  '  - from: a\n    to: b'},
            (ToolArgument('spec', 'text', SPEC_HELP),), group=GROUP_RENDER), image_render_diagram),
        (descriptor('image_render_chart', {
            'ru': 'Построить график из данных: type bar, line, scatter или pie; series — ряды {name, values}; x — '
                  'подписи по оси X; title; width_px, height_px. Пример (YAML):\ntype: bar\nx: [Q1, Q2]\nseries:\n'
                  '  - name: A\n    values: [3, 5]',
            'en': 'Plot a chart from data: type bar, line, scatter or pie; series are {name, values}; x are the X '
                  'labels; title; width_px, height_px. Example (YAML):\ntype: bar\nx: [Q1, Q2]\nseries:\n'
                  '  - name: A\n    values: [3, 5]'},
            (ToolArgument('spec', 'text', SPEC_HELP),), group=GROUP_RENDER), image_render_chart),
        (descriptor('image_render_vector', vector_description, vector_arguments, group=GROUP_RENDER,
                    aliases=('image_render_svg',)), image_render_vector),
    )
