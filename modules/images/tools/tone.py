# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы тона и цвета (арх §7.10): `image_adjust_color` — скаляры одним тулом (яркость, контраст, насыщенность —
множители, температура — сдвиг), `image_curves` — поканальные кривые (у них другая схема аргументов). Снапшот-контракт
«рестарт»."""
import functools

from kernel.tools import ToolArgument
from modules.images import limits, ops, parse, work
from modules.images.tools.common import descriptor, load, refusing, save, single, transform

IMAGE = ToolArgument('image', 'chunks', {'ru': 'одно изображение', 'en': 'one image'})


def _optional_number(value, what, bounds):
    return None if value is None or not value.strip() else parse.number(value, what, minimum=bounds[0],
                                                                          maximum=bounds[1])


@refusing
async def image_adjust_color(image, brightness=None, contrast=None, saturation=None, temperature=None):
    values = dict(brightness=_optional_number(brightness, 'brightness', limits.BRIGHTNESS),
                  contrast=_optional_number(contrast, 'contrast', limits.CONTRAST),
                  saturation=_optional_number(saturation, 'saturation', limits.SATURATION),
                  temperature=_optional_number(temperature, 'temperature', limits.TEMPERATURE))
    # Насыщенность — цикл Python по каждому пикселю в процессе системы: свой потолок стороны и кадров (`limits`).
    heavy = values['saturation'] is not None and values['saturation'] != 1
    decoded, fmt = await load(single(image), side=limits.SIDE_SATURATE if heavy else limits.SIDE_IN,
                              frames=limits.FRAMES_SATURATE if heavy else limits.FRAMES_IN)
    return await save(await work.in_thread(functools.partial(ops.adjust_color, decoded, **values)), fmt)


def _curve(value, what):
    return parse.curve(value, what) if value and value.strip() else None


@refusing
async def image_curves(image, r=None, g=None, b=None):
    if not any(value and value.strip() for value in (r, g, b)):
        raise ValueError('give a curve for at least one channel: r, g or b')
    return await transform(image, ops.curves, _curve(r, 'r'), _curve(g, 'g'), _curve(b, 'b'))


def _multiplier(ru, en):
    return {'ru': f'{ru}: множитель, 1 — без изменений', 'en': f'{en}: a multiplier, 1 keeps it'}


def _points(ru, en):
    return {'ru': f'кривая {ru}: точки x,y через ; в долях 0..1', 'en': f'{en} curve: x,y points separated by ; in 0..1'}


def tools(settings):
    return (
        (descriptor('image_adjust_color', {
            'ru': 'Яркость, контраст, насыщенность и цветовая температура изображения одним вызовом. Первые три — '
                  'множители (1 — без изменений, 1.2 — на 20% больше), температура — сдвиг от -1 (холоднее) до 1 '
                  '(теплее). Неуказанное не меняется.',
            'en': 'Brightness, contrast, saturation and colour temperature of an image in one call. The first three '
                  'are multipliers (1 keeps it, 1.2 is 20% more), temperature is a shift from -1 (cooler) to 1 '
                  '(warmer). Anything not given stays as is.'},
            (IMAGE, ToolArgument('brightness', 'text', _multiplier('яркость', 'brightness'), optional=True),
             ToolArgument('contrast', 'text', _multiplier('контраст', 'contrast'), optional=True),
             ToolArgument('saturation', 'text', _multiplier('насыщенность', 'saturation'), optional=True),
             ToolArgument('temperature', 'text', {'ru': 'температура: -1 холоднее … 1 теплее',
                                                  'en': 'temperature: -1 cooler … 1 warmer'}, optional=True))),
         image_adjust_color),
        (descriptor('image_curves', {
            'ru': 'Поканальные кривые тона: для красного, зелёного и синего — свои точки x,y (вход → выход в долях '
                  '0..1). Брать для цветокоррекции: тёплые тени, холодные света.',
            'en': 'Per-channel tone curves: own x,y points for red, green and blue (input → output in 0..1). Use it '
                  'for colour grading: warm shadows, cool highlights.'},
            (IMAGE, ToolArgument('r', 'text', _points('красного', 'red'), optional=True),
             ToolArgument('g', 'text', _points('зелёного', 'green'), optional=True),
             ToolArgument('b', 'text', _points('синего', 'blue'), optional=True))), image_curves),
    )
