# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ascii-арт для текстовой модели (решения владельца 29.10 по исследованию «яркость или контуры»): режим «авто»
различает фото и синтетику (скриншот, схема, график, логотип) двумя дешёвыми признаками на уменьшенной копии; фото идёт
по яркости после лёгкого размытия и растяжки контраста по перцентилям, синтетика — по контурам `block3`; первой
строкой — легенда «как читать арт» без догадок о содержимом, арт — в блоке кода.

Признаки (исследование, п. 5): доля пикселей, покрытых 16 самыми частыми цветами (после огрубления до 5 бит на канал),
и доля пикселей, равных соседу справа. Число разных цветов не годится — после сохранения в jpeg скриншот набирает их
как фото. Сторона без ядра; зовётся из сеанса конвертера в воркере."""
from collections import Counter

from modules.images.lib import microimg

AUTO = 'auto'
MODES = (AUTO, 'brightness', 'block3', 'block5')
#: Рабочих пикселей на символ по стороне у режимов либы: по яркости — один, по форме — клетка 3×3 или 5×5.
CELL = {'brightness': 1, 'block3': 3, 'block5': 5}
#: Знакоместо выше своей ширины вдвое (так считает строки либа).
CHAR_ASPECT = 2.0
#: Сторона копии для признаков, пикселей.
FEATURE_SIDE = 256
#: Огрубление цвета перед подсчётом частых цветов: 5 бит на канал (шум jpeg не дробит заливку на тысячи цветов).
_COARSE = bytes(value & 0xF8 for value in range(256))
#: Растяжка контраста: края гистограммы яркости, отрезаемые как выбросы (доля пикселей с каждой стороны).
STRETCH_CLIP = 0.01
#: Растяжка не нужна, если перцентили и так почти во весь диапазон.
STRETCH_MIN_GAIN = 1.1
#: Лёгкое размытие перед переводом по яркости (радиус на рабочем растре — втрое крупнее сетки символов).
BLUR_RADIUS = 1

PHOTO = 'photo'
SYNTHETIC = 'synthetic'
_SOURCE = {PHOTO: 'a photo', SYNTHETIC: 'a screenshot, diagram or drawing', None: 'an image'}


def grid(width, height, cols, mode):
    """Рабочий растр либы для прямой картинки: `(ширина, высота)` в пикселях, которые сводятся в символы."""
    cell = CELL[mode]
    rows = max(1, round(height * cols / (width * CHAR_ASPECT)))
    return cols * cell, rows * cell


def need(width, height, cols, mode):
    """Наибольший рабочий растр, который может понадобиться режиму (у «авто» — растр `block3`): по нему выбирается шаг
    уменьшенного декода jpeg до того, как известен вид картинки."""
    return grid(width, height, cols, 'block3' if mode == AUTO else mode)


def features(frame):
    """`(top16, repeat)` по копии не больше `FEATURE_SIDE`: доля 16 самых частых огрублённых цветов и доля пикселей,
    равных соседу справа."""
    small = _shrink(frame, FEATURE_SIDE, FEATURE_SIDE)
    small = microimg.convert(small, 'bgra8') if small.meta.pixel_format != 'bgra8' else small
    width, height = small.meta.width, small.meta.height
    pixels = memoryview(bytes(small.data).translate(_COARSE)).cast('I')
    total = width * height
    top16 = sum(count for _color, count in Counter(pixels).most_common(16)) / total
    same = pairs = 0
    for row in range(height):
        line = pixels[row * width:(row + 1) * width]
        same += sum(1 for left, right in zip(line, line[1:]) if left == right)
        pairs += width - 1
    return top16, (same / pairs if pairs else 0.0)


def classify(frame, top16_at, repeat_at):
    """Синтетика, если хотя бы один признак не ниже порога; иначе — фото (ascii из фото и так плох, а контуры на шерсти
    и листве дают шум, который модель достраивает до «гор»)."""
    top16, repeat = features(frame)
    return SYNTHETIC if top16 >= top16_at or repeat >= repeat_at else PHOTO


def stretch(frame):
    """Растяжка контраста по перцентилям яркости (`STRETCH_CLIP` с каждой стороны) уровнями либы; у плоской или уже
    контрастной картинки — без изменений."""
    gray = microimg.convert(frame, 'gray8') if frame.meta.pixel_format != 'gray8' else frame
    histogram = Counter(bytes(gray.data))
    total = gray.meta.width * gray.meta.height
    low, high = _percentile(histogram, total, STRETCH_CLIP), _percentile(histogram, total, 1 - STRETCH_CLIP)
    if high <= low or 255 / (high - low) < STRETCH_MIN_GAIN:
        return frame
    return microimg.levels(frame, in_black=low / 255, in_white=high / 255)


def render(frame, *, cols, mode, invert, top16_at, repeat_at, legend):
    """Кадр → текст для модели. Режим «авто» выбирается по признакам; по яркости — после размытия и растяжки."""
    kind = None
    if mode == AUTO:
        kind = classify(frame, top16_at, repeat_at)
        mode = 'brightness' if kind == PHOTO else 'block3'
    tw, th = grid(frame.meta.width, frame.meta.height, cols, mode)
    work = _shrink(frame, tw * 3, th * 3)
    if mode == 'brightness':
        work = stretch(microimg.blur(work, BLUR_RADIUS).to_frame())
    art = microimg.to_ascii(work, cols=cols, mode=mode, invert=invert)
    if not legend:
        return art
    return f'{explain(mode, kind, invert)}\n```text\n{art}\n```'


def explain(mode, kind, invert):
    """Легенда первой строкой (исследование, п. 4: короткая подсказка «как читать» помогает дёшево; догадок о
    содержимом в ней нет — модель поверила бы подписи, а не арту)."""
    dense, sparse = ('light', 'dark') if invert else ('dark', 'light')
    if mode == 'brightness':
        how = f'brightness mode: dense characters (#%@) are {dense} areas, spaces and dots are {sparse}'
    else:
        how = (f'edge mode: - / | \\ show the direction of edges, other characters show brightness '
               f'(dense = {dense})')
    return (f'ASCII art made automatically from {_SOURCE[kind]}, {how}. A character cell is about twice as tall as '
            f'wide; proportions are kept. Describe the overall shape and large objects; if unsure, give 2-3 guesses.')


def _shrink(frame, max_width, max_height):
    width, height = frame.meta.width, frame.meta.height
    if width <= max_width and height <= max_height:
        return frame
    return microimg.downscale(frame, max_width * max_height, max_width, max_height, gamma='full', bleed='on')


def _percentile(histogram, total, share):
    edge, seen = share * total, 0
    for value in range(256):
        seen += histogram.get(value, 0)
        if seen > edge:
            return value
    return 255
