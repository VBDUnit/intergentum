# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Приборы цвета. Измерения и PNG приходят из одного пулового сеанса."""

from types import MappingProxyType

from kernel.tools import ToolArgument
from modules.images import limits, parse, texts
from modules.images.lib.microimg import COLOR_SCOPE_LAYOUTS, COLOR_SCOPE_PRESETS
from modules.images.tools.common import META, checked_kind, descriptor, effector, refusing, single, typed

SCOPE_TOOLS = MappingProxyType({
    'card': 'image_color_diagnostics',
    'vectorscope': 'image_vectorscope',
    'brightness-saturation': 'image_waveform_brightness_saturation',
    'rgb': 'image_waveform_rgb',
    'yuv': 'image_waveform_yuv',
    'histogram': 'image_histogram',
})
LAYOUT_OPTIONS = MappingProxyType({
    'card': tuple(COLOR_SCOPE_LAYOUTS),
    'vectorscope': (),
    'brightness-saturation': ('tone_layout',),
    'rgb': ('channel_layout',),
    'yuv': ('channel_layout',),
    'histogram': ('histogram_layout',),
})
_DESCRIPTIONS = (
    ('Карточка 2×2: вектороскоп, яркость и насыщенность, гистограмма и осциллограмма RGB или YUV. Начните с неё, '
     'чтобы проверить тон, насыщенность, цветовой сдвиг и кодовые границы.',
     'A 2×2 card with a vectorscope, brightness and saturation waveform, histogram and RGB or YUV waveform. Start '
     'here to inspect tone, saturation, color bias and code endpoints.'),
    ('Вектороскоп Rec.601. Оси Cb/Cr, нейтраль в центре, яркость следа показывает плотность.',
     'Rec.601 vectorscope. Cb/Cr axes, neutral center, trace intensity shows density.'),
    ('Осциллограмма лумы Rec.601 и насыщенности HSV. X — столбец кадра, высота — уровень, яркость следа — плотность.',
     'Waveform of Rec.601 luma and HSV saturation. X is source column, height is level, trace intensity is density.'),
    ('Осциллограмма RGB для поиска областей с крайними уровнями. X — столбец кадра, высота — код канала.',
     'RGB waveform for finding columns with extreme levels. X is source column, height is channel code.'),
    ('Осциллограмма YUV, то есть Y′CbCr полного диапазона Rec.601. Нейтраль хромы — 128.',
     'YUV waveform showing full-range Rec.601 Y′CbCr. Chroma neutral is 128.'),
    ('Гистограмма лумы или RGB. X — код 8 бит, высота — частота.',
     'Histogram of luma or RGB. X is 8-bit code, height is frequency.'),
)
_RESULT_HINT = ('Each scope returns a PNG and text for one 8-bit frame. Read the level ranges and endpoint shares in '
                'the text even if inference shows ASCII. See images-color-diagnostics for interpretation.')
_SCOPE_META = tuple((key, (_RESULT_HINT,) if key == 'additionalmessages' else value) for key, value in META)


def _arg(name, ru, en):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=True)


_COMMON = (
    ToolArgument('image', 'chunks', {'ru': 'одно растровое изображение', 'en': 'one raster image'}),
    _arg('frame', 'индекс кадра с нуля, по умолчанию 0', 'zero-based frame index, default 0'),
    _arg('rect', 'область WxH+X+Y, по умолчанию весь кадр', 'region WxH+X+Y, default whole frame'),
    _arg('sampling', 'fast (до 500 000 позиций) или full, по умолчанию fast',
         'fast (up to 500,000 positions) or full, default fast'),
    _arg('scales', 'показать сетку и шкалы, true/false, по умолчанию true',
         'show grids, scales and targets, true/false, default true'),
    _arg('captions', 'подписи под панелями, true/false, по умолчанию true',
         'captions beneath the panels, true/false, default true'),
    _arg('width', f'ширина PNG до {limits.SIDE_OUT} px', f'PNG width, up to {limits.SIDE_OUT} px'),
    _arg('height', f'высота PNG до {limits.SIDE_OUT} px', f'PNG height, up to {limits.SIDE_OUT} px'),
)


def _whole(value, name, minimum, maximum):
    if value is None:
        return None
    if len(value) > len(str(maximum)) + 1 or not value.isascii() or not value.isdecimal():
        raise ValueError(f'{name}: expected a decimal integer')
    return int(parse.number(value, name, minimum=minimum, maximum=maximum))


def _tool(name, presets):
    async def body(image, preset=None, frame=None, rect=None, sampling=None, scales=None, captions=None,
                   width=None, height=None, **layouts):
        chunk = single(image)
        if preset is not None and preset not in presets:
            raise ValueError(f'preset: choose {", ".join(presets)}')
        options = dict(preset=presets[0] if preset is None else preset,
                       frame=_whole(frame, 'frame', 0, limits.FRAMES_IN - 1) if frame is not None else 0,
                       rect=rect, sampling='fast' if sampling is None else sampling,
                       scales=True if scales is None else parse.flag(scales, 'scales'),
                       captions=True if captions is None else parse.flag(captions, 'captions'),
                       width=_whole(width, 'width', 1, limits.SIDE_OUT),
                       height=_whole(height, 'height', 1, limits.SIDE_OUT), language=texts.language(), **layouts)
        fmt = await checked_kind(chunk)
        source = chunk if fmt == 'raw' else typed(chunk, fmt)
        return tuple(await effector('converter_image_color_scope').invoke_async(source, {'options': options}))

    body.__name__ = name
    return refusing(body)


def tools(settings):
    made = []
    for (family, name), (ru, en) in zip(SCOPE_TOOLS.items(), _DESCRIPTIONS, strict=True):
        presets = COLOR_SCOPE_PRESETS[family]
        choices = ', '.join(presets)
        arguments = (*_COMMON, _arg('preset', f'{choices}. По умолчанию {presets[0]}',
                                   f'{choices}. Default {presets[0]}'))
        for key in LAYOUT_OPTIONS[family]:
            values = ', '.join(COLOR_SCOPE_LAYOUTS[key])
            arguments += (_arg(key, f'переопределение раскладки: {values}', f'override the layout: {values}'),)
        passport = descriptor(name, {'ru': ru + ' Ответ — PNG и числовая сводка.',
                                    'en': en + ' Returns a PNG and numeric readings.'}, arguments)
        passport['meta'] = _SCOPE_META
        made.append((passport, _tool(name, presets)))
    return tuple(made)
