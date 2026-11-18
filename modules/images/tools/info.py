# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы сведений (арх §7): `image_info` — формат, размеры, режим, кадры, dpi; `image_sample_colors` — пипетка;
`image_to_ascii` — ascii-арт (тот же конвертер `converter_image_to_ascii`, что под слепого провайдера; файл — как есть,
без автоповорота).
Ничего в мире не меняют — снапшот-контракт «рестарт»."""
from kernel.tools import ToolArgument
from modules.images import ascii, limits, measure, ops, parse, texts, work
from modules.images.lib import microimg
from modules.images.tools.common import (IMAGE_BATCH, Refusal, bytes_within, descriptor, effector, image_batch,
                                         kind_of, load, refusing, single, typed)

IMAGE = ToolArgument('image', 'chunks', {'ru': 'одно изображение', 'en': 'one image'})


def _facts(frame_meta):
    dpi = aspect = details = ''
    if frame_meta.dpi_x:
        dpi = texts.text('dpi', x=round(frame_meta.dpi_x), y=round(frame_meta.dpi_y or frame_meta.dpi_x))
    if frame_meta.pixel_aspect != 1:
        aspect = texts.text('aspect', value=f'{frame_meta.pixel_aspect.numerator}:{frame_meta.pixel_aspect.denominator}')
    shown = {key: value for key, value in frame_meta.format_details.items()
             if key in ('bit_depth', 'color_kind', 'interlaced', 'subtype')}
    if shown:
        details = texts.text('details', value=', '.join(f'{key}={value}' for key, value in shown.items()))
    return dpi, aspect, details


async def _info(chunk):
    fmt = kind_of(chunk)
    dpi = aspect = details = ''
    if fmt == 'raw':
        m = measure.from_raw(chunk)
        name = f'raw {m.format}'
    else:
        bytes_within(chunk, limits.BYTES_VECTOR if fmt.vector else limits.BYTES_IN)
        data = bytes(await chunk.read_all_async())
        try:
            m, name = measure.from_data(data, fmt), fmt.title
        except measure.NeedMoreData as error:
            raise Refusal(texts.text('broken', name=chunk.visible_name, error=error)) from error
        if not fmt.vector:
            dpi, aspect, details = _facts(microimg.probe(data).frame_metas[0])
    return texts.text('info', format=name, width=m.width_px, height=m.height_px, mode=m.color_mode,
                      alpha=texts.text('yes' if m.has_alpha else 'no'), frames=m.frame_count, dpi=dpi, aspect=aspect,
                      details=details)


@refusing
async def image_info(image):
    chunks = image_batch(image)
    if len(chunks) == 1:
        return await _info(chunks[0])
    return '\n'.join([f'{chunk.visible_name}: {await _info(chunk)}' for chunk in chunks])


@refusing
async def image_sample_colors(image, points, absolute='false'):
    decoded, _ = await load(single(image))
    pts = parse.point_list(points, 'points')
    return '; '.join(await work.in_thread(ops.sample_colors, decoded, pts, parse.flag(absolute, 'absolute')))


@refusing
async def image_to_ascii(image, cols, mode, invert='false'):
    if mode not in ascii.MODES:
        raise ValueError(f'mode: {", ".join(ascii.MODES)}')
    chunk = single(image)
    fmt = kind_of(chunk)
    if fmt != 'raw':
        if fmt.vector:
            raise Refusal(texts.text('vector_first', name=chunk.visible_name, format=fmt.title))
        bytes_within(chunk)
        chunk = typed(chunk, fmt)
    made = await effector('converter_image_to_ascii').invoke_async(chunk, {
        'cols': int(parse.number(cols, 'cols', minimum=1, maximum=limits.ASCII_COLS)), 'mode': mode, 'invert': parse.flag(invert, 'invert'),
        'auto_orient': False, 'legend': False})
    return made.text


def tools(settings):
    t = settings.tools
    return (
        (descriptor('image_info', {
            'ru': 'Сведения об одном или нескольких изображениях: формат, размер, цветовой режим, прозрачность, '
                  'число кадров, dpi и соотношение пикселя. Брать, чтобы узнать размеры перед обрезкой или поворотом, или проверить '
                  'скан на 300 dpi.',
            'en': 'Facts about one or more images: format, size, colour mode, alpha, frame count, dpi and '
                  'pixel aspect. Use it to learn the size before cropping or rotating, or to check a scan for 300 dpi.'},
            (IMAGE_BATCH,)), image_info),
        (descriptor('image_sample_colors', {
            'ru': 'Пипетка: цвета изображения в заданных точках. Точки по умолчанию в долях (0.5,0.5 — центр); '
                  'absolute=true — в пикселях. Возвращает #RRGGBB, у полупрозрачных — #RRGGBBAA.',
            'en': 'Eyedropper: the colours of an image at given points. Points are fractions by default (0.5,0.5 is '
                  'the centre); absolute=true means pixels. Returns #RRGGBB, #RRGGBBAA for semi-transparent pixels.'},
            (IMAGE, ToolArgument('points', 'text', {'ru': 'точки x,y через точку с запятой',
                                                    'en': 'x,y points separated by semicolons'}),
             ToolArgument('absolute', 'text', {'ru': 'true — координаты в пикселях', 'en': 'true: pixel coordinates'},
                          optional=True, default='false'))), image_sample_colors),
        (descriptor('image_to_ascii', {
            'ru': 'Ascii-арт из изображения. Режимы: auto — фото по яркости, скриншоты, схемы и графики по контурам; '
                  'block3 — штрихи по краям, block5 — по форме глифов, детальнее; brightness — по яркости. Брать, '
                  'когда нужен текстовый набросок картинки.',
            'en': 'Ascii art from an image. Modes: auto draws photos by brightness and screenshots, diagrams and charts '
                  'by edges; block3 draws strokes along edges, block5 picks glyphs by shape, more detailed; brightness '
                  'goes by brightness. Use it when a text sketch of the picture is needed.'},
            (IMAGE, ToolArgument('cols', 'text', {'ru': 'ширина в символах', 'en': 'width in characters'},
                                 optional=True, default=str(t.ascii_cols)),
             ToolArgument('mode', 'text', {'ru': 'auto, block3, block5 или brightness',
                                          'en': 'auto, block3, block5 or brightness'},
                          optional=True, default=t.ascii_mode),
             ToolArgument('invert', 'text', {'ru': 'true — светлое на тёмном', 'en': 'true: light on dark'},
                          optional=True, default='false'))), image_to_ascii),
    )
