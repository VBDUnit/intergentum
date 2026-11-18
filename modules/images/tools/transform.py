# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы геометрии (арх §7): поворот, размер (формы ImageMagick), обрезка одного и нескольких прямоугольников.
Порождают новый чанк из входа, мир не меняют — снапшот-контракт «рестарт». `image_crop_multi` отдаёт по отдельному
чанку на прямоугольник: чанк — единица, которую агент назовёт («возьми второй кроп»)."""

from kernel.tools import ToolArgument
from modules.images import limits, ops, parse, state, work
from modules.images.tools.common import (IMAGE_BATCH, descriptor, image_batch, load, over_limit, refusing,
                                         result_side_within, save, single)

IMAGE = ToolArgument('image', 'chunks', {'ru': 'одно изображение', 'en': 'one image'})

@refusing
async def image_rotate(image, degrees, background=None):
    chunk = single(image)
    decoded, fmt = await load(chunk)
    angle = parse.number(degrees, 'degrees', minimum=-limits.DEGREES, maximum=limits.DEGREES)
    fill = parse.color(background) if background else None
    if fill is None and not decoded.frames[0].meta.pixel_format.startswith('bgra'):
        fill = parse.color(state.SETTINGS.rotate.fill)
    made = await work.in_thread(ops.rotate, decoded, angle, fill)
    return await save(made, fmt)

async def _resize(chunk, size, filter):
    decoded, fmt = await load(chunk)
    first = decoded.frames[0].meta
    width, height = parse.size(size, first.width, first.height)
    result_side_within(chunk, width, height, max(first.width, first.height))
    made = await work.in_thread(ops.resize, decoded, width, height, filter)
    return await save(made, fmt)


@refusing
async def image_resize(image, size, filter):
    chunks = image_batch(image)
    if len(chunks) == 1:
        return await _resize(chunks[0], size, filter)
    return tuple([await _resize(chunk, size, filter) for chunk in chunks])


@refusing
async def image_crop(image, rect):
    chunk = single(image)
    decoded, fmt = await load(chunk)
    first = decoded.frames[0].meta
    x, y, w, h = parse.rect(rect, first.width, first.height)
    return await save(await work.in_thread(ops.crop, decoded, x, y, w, h), fmt)

def _plan(chunk, decoded, specs):
    """Фрагменты `(x, y, w, h, итоговые w, h или None)` — все аргументы разобраны и проверены до работы."""
    first = decoded.frames[0].meta
    plan = []
    for spec in specs:
        geometry, _, scale = spec.partition('@')
        x, y, w, h = parse.rect(geometry, first.width, first.height)
        target = None
        if scale.strip():
            factor = parse.number(scale.strip().rstrip('x'), 'scale', minimum=limits.CROP_SCALE[0],
                                  maximum=limits.CROP_SCALE[1])
            target = max(1, round(w * factor)), max(1, round(h * factor))
            result_side_within(chunk, *target, max(w, h))
        plan.append((x, y, w, h, target))
    return plan


def _crops(decoded, plan):
    made = []
    for x, y, w, h, target in plan:
        piece = ops.crop(decoded, x, y, w, h)
        if target is not None:
            piece = ops.resize(piece, *target)
        made.append(piece)
    return made

@refusing
async def image_crop_multi(image, rects):
    chunk = single(image)
    decoded, fmt = await load(chunk)
    specs = [part.strip() for part in rects.replace('\n', ';').split(';') if part.strip()]
    if not specs:
        raise ValueError('rects: give at least one WxH+X+Y')
    if len(specs) > limits.RECTS:
        raise over_limit(chunk, 'rectangles', len(specs), f'at most {limits.RECTS}')
    pieces = await work.in_thread(_crops, decoded, _plan(chunk, decoded, specs))
    return tuple([await save(piece, fmt) for piece in pieces])

def tools(settings):
    return (
        (descriptor('image_rotate', {
            'ru': 'Повернуть изображение на угол по часовой стрелке. Угол кратен 90 — без потерь; иначе открывшиеся '
                  'углы заливаются background, а без него — прозрачным (если у картинки есть альфа) или цветом из '
                  'настроек.',
            'en': 'Rotate an image clockwise by an angle. Multiples of 90 are lossless; otherwise the uncovered '
                  'corners take background, or transparency (if the image has alpha) or the configured colour.'},
            (IMAGE, ToolArgument('degrees', 'text', {'ru': 'угол по часовой, градусы', 'en': 'clockwise angle, degrees'}),
             ToolArgument('background', 'text', {'ru': 'цвет углов', 'en': 'corner colour'}, optional=True))),
         image_rotate),
        (descriptor('image_resize', {
            'ru': 'Изменить размер одного или нескольких изображений. Результаты в порядке входа. '
                  'size — формы ImageMagick: 50%, 800x600 (вписать, пропорции '
                  'сохраняются), 800x600! (ровно), 800x600> (только уменьшать), 800x600< (только увеличивать), '
                  '800x600^ (заполнить), x100, 200x. filter: lanczos (сглаженный) или box (быстрый, без сглаживания).',
            'en': 'Resize one or more images. Outputs follow input order. '
                  'size uses ImageMagick forms: 50%, 800x600 (fit, keeps proportions), 800x600! '
                  '(exact), 800x600> (only shrink), 800x600< (only enlarge), 800x600^ (fill), x100, 200x. filter: '
                  'lanczos (smooth) or box (fast, no smoothing).'},
            (IMAGE_BATCH, ToolArgument('size', 'text', {'ru': 'целевой размер', 'en': 'target size'}),
             ToolArgument('filter', 'text', {'ru': 'lanczos или box', 'en': 'lanczos or box'}, optional=True,
                          default=settings.tools.resize_filter))), image_resize),
        (descriptor('image_crop', {
            'ru': 'Вырезать из изображения один прямоугольник WxH+X+Y (ширина x высота + отступ слева + отступ '
                  'сверху, в пикселях).',
            'en': 'Cut one rectangle WxH+X+Y out of an image (width x height + left offset + top offset, pixels).'},
            (IMAGE, ToolArgument('rect', 'text', {'ru': 'прямоугольник WxH+X+Y', 'en': 'rectangle WxH+X+Y'}))),
         image_crop),
        (descriptor('image_crop_multi', {
            'ru': 'Вырезать несколько прямоугольников, каждый — отдельным изображением. rects — WxH+X+Y через точку с '
                  'запятой, у каждого можно масштаб: 100x100+0+0@2 (вдвое крупнее).',
            'en': 'Cut several rectangles, each into its own image. rects: WxH+X+Y separated by semicolons, each may '
                  'carry a scale: 100x100+0+0@2 (twice as large).'},
            (IMAGE, ToolArgument('rects', 'text', {'ru': 'прямоугольники через ;', 'en': 'rectangles separated by ;'}))),
         image_crop_multi),
    )
