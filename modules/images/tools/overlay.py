# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы наложения (арх §7.9): водяной знак (текстом или картинкой, одиночный или плиткой), подпись полосой, вставка
одной картинки в другую с маской и прозрачностью. Снапшот-контракт «рестарт»."""
import functools

from kernel.tools import ToolArgument
from modules.images import limits, ops, parse, texts, work
from modules.images.tools.common import (Refusal, coordinates, descriptor, load, over_limit, refusing, save, single,
                                         text_within, transform)


@refusing
async def image_watermark(image, opacity, mark=None, text=None, mode='single', color=None, gap_x=None, gap_y=None,
                          wobble=None):
    if (mark is None or not mark) == (text is None or not text.strip()):
        raise Refusal(texts.text('mark_or_text'))
    if not mark:
        text_within(text, limits.TEXT_MARK, 'text')
    step_x = parse.number(gap_x, 'gap_x', minimum=0, maximum=limits.GAP) if gap_x else None
    step_y = parse.number(gap_y, 'gap_y', minimum=0, maximum=limits.GAP) if gap_y else None
    chunk = single(image)
    base, fmt = await load(chunk)
    overlay = None
    if mark:
        overlay = (await load(single(mark, 'mark'), side=limits.MARK_SIDE[1], min_side=limits.MARK_SIDE[0]))[0]
        if mode == 'tile':
            _tiles_within(chunk, base.frames[0].meta, overlay.frames[0].meta, step_x, step_y)
    made = await work.in_thread(functools.partial(
        ops.watermark, base, text=text if not mark else None, mark=overlay, mode=mode,
        opacity=parse.number(opacity, 'opacity', minimum=0, maximum=1),
        color=parse.color(color) if color else (255, 255, 255, 255), gap_x=step_x, gap_y=step_y,
        wobble=parse.number(wobble, 'wobble', minimum=0, maximum=limits.WOBBLE) if wobble else 0.0))
    return await save(made, fmt)


def _tiles_within(chunk, base, sprite, gap_x, gap_y):
    """Плитка знаком-картинкой — цикл Python по площади кадра: повторов на кадр не больше потолка (шаг — как в
    `ops.watermark`)."""
    step_x = sprite.width + int(gap_x if gap_x is not None else sprite.width)
    step_y = sprite.height + int(gap_y if gap_y is not None else sprite.height)
    tiles = -(-base.height // step_y) * (-(-base.width // step_x) + 1)
    if tiles > limits.TILES:
        raise over_limit(chunk, 'watermark tiles per frame', tiles, f'at most {limits.TILES}')


@refusing
async def image_caption(image, text, position='bottom', bg_color=None, text_color=None, wrap='true'):
    text_within(text, limits.TEXT_CAPTION, 'text')
    return await transform(image, ops.caption, text, position, parse.color(bg_color) if bg_color else (0, 0, 0, 255),
                           parse.color(text_color) if text_color else (255, 255, 255, 255), parse.flag(wrap, 'wrap'))


@refusing
async def image_paste(base, overlay, xy, mask=None, opacity='1', src_rect=None):
    target, fmt = await load(single(base, 'base'))
    sprite = (await load(single(overlay, 'overlay')))[0]
    coverage = (await load(single(mask, 'mask')))[0] if mask else None
    x, y = coordinates(parse.numbers(xy, count=2, what='xy'), 'xy')
    rect = None
    if src_rect:
        first = sprite.frames[0].meta
        rect = parse.rect(src_rect, first.width, first.height)
    made = await work.in_thread(functools.partial(ops.paste, target, sprite, x, y, coverage,
                                                  parse.number(opacity, 'opacity', minimum=0, maximum=1), rect))
    return await save(made, fmt)


def tools(settings):
    return (
        (descriptor('image_watermark', {
            'ru': 'Водяной знак: текстом (text) или картинкой (mark) — ровно одно из двух. mode=single — одна плашка '
                  '(картинка — в правом нижнем углу), mode=tile — плиткой по всему полю; gap_x/gap_y — шаг плитки, '
                  'wobble — дрожание против машинного вида.',
            'en': 'A watermark: text (text) or an image (mark), exactly one of the two. mode=single is one stamp (an '
                  'image goes to the bottom right corner), mode=tile covers the whole picture; gap_x/gap_y set the '
                  'tile step, wobble jitters the tiles so they look less machine-made.'},
            (ToolArgument('image', 'chunks', {'ru': 'на что наносить', 'en': 'what to mark'}),
             ToolArgument('mark', 'chunks', {'ru': 'картинка-знак', 'en': 'a mark image'}, optional=True),
             ToolArgument('text', 'text', {'ru': 'текстовый знак', 'en': 'a text mark'}, optional=True),
             ToolArgument('mode', 'text', {'ru': 'single или tile', 'en': 'single or tile'}, optional=True,
                          default='single'),
             ToolArgument('opacity', 'text', {'ru': 'непрозрачность 0..1', 'en': 'opacity 0..1'}, optional=True,
                          default=str(settings.tools.watermark_opacity)),
             ToolArgument('color', 'text', {'ru': 'цвет текстового знака', 'en': 'text mark colour'}, optional=True),
             ToolArgument('gap_x', 'text', {'ru': 'шаг плитки по горизонтали', 'en': 'horizontal tile step'},
                          optional=True),
             ToolArgument('gap_y', 'text', {'ru': 'шаг плитки по вертикали', 'en': 'vertical tile step'},
                          optional=True),
             ToolArgument('wobble', 'text', {'ru': 'дрожание плитки 0..1', 'en': 'tile jitter 0..1'}, optional=True))),
         image_watermark),
        (descriptor('image_caption', {
            'ru': 'Подпись полосой под или над изображением: холст растёт, текст переносится по ширине.',
            'en': 'A caption band below or above an image: the canvas grows and the text wraps to the width.'},
            (ToolArgument('image', 'chunks', {'ru': 'что подписать', 'en': 'what to caption'}),
             ToolArgument('text', 'text', {'ru': 'текст подписи', 'en': 'caption text'}),
             ToolArgument('position', 'text', {'ru': 'bottom или top', 'en': 'bottom or top'}, optional=True,
                          default='bottom'),
             ToolArgument('bg_color', 'text', {'ru': 'цвет полосы', 'en': 'band colour'}, optional=True),
             ToolArgument('text_color', 'text', {'ru': 'цвет текста', 'en': 'text colour'}, optional=True),
             ToolArgument('wrap', 'text', {'ru': 'true — переносить длинный текст', 'en': 'true: wrap long text'},
                          optional=True, default='true'))), image_caption),
        (descriptor('image_paste', {
            'ru': 'Вставить одно изображение в другое в точку xy. mask — картинка-маска (яркость = видимость: круг, '
                  'мягкие края), opacity — прозрачность слоя, src_rect — взять только фрагмент вставляемого.',
            'en': 'Paste one image into another at xy. mask is a mask image (brightness = visibility: a circle, soft '
                  'edges), opacity is the layer opacity, src_rect takes only a part of the pasted image.'},
            (ToolArgument('base', 'chunks', {'ru': 'куда вставлять', 'en': 'where to paste'}),
             ToolArgument('overlay', 'chunks', {'ru': 'что вставлять', 'en': 'what to paste'}),
             ToolArgument('xy', 'text', {'ru': 'x,y — левый верхний угол вставки', 'en': 'x,y: the top left corner'}),
             ToolArgument('mask', 'chunks', {'ru': 'картинка-маска', 'en': 'a mask image'}, optional=True),
             ToolArgument('opacity', 'text', {'ru': 'непрозрачность 0..1', 'en': 'opacity 0..1'}, optional=True,
                          default='1'),
             ToolArgument('src_rect', 'text', {'ru': 'фрагмент вставляемого WxH+X+Y', 'en': 'part of the pasted '
                                               'image WxH+X+Y'}, optional=True))), image_paste),
    )
