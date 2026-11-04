# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сырые пиксели конвейера (арх §6, §15): чанк `image/<формат>` (`bgra8`, `bgra16`, `gray8`, `gray16`; float-сырьё
`gray32f`, `bgra32f` — канон v26.170) — в теле только пиксели кадров подряд, сведения — в мете чанка (навык effectors
§5):

- `images.raw` — размеры и сведения анимации: `width_px`, `height_px`, `pixel_format`, `loop_count`, `direction`,
  `source_format`, `dpi_x`, `dpi_y`, `pixel_aspect` (`[числитель, знаменатель]`);
- `images.frame_bounds` — границы кадров: `[[смещение_байт, длительность_мс], …]` (длительность `-1` — вечный кадр).

Ключи полулокальные: писатель — модуль изображений (эффекторы модуля), читают все. Сторона без ядра: файл импортируют
процесс системы и воркер пула."""
from fractions import Fraction

from kernel.entities.meta import AREA_SEMILOCAL
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk
from modules.images import formats
from modules.images.lib import microimg

RAW_KEY = 'images.raw'
BOUNDS_KEY = 'images.frame_bounds'
#: Сырьё, которое знает конвейер: остальные форматы либы приводятся к ближайшему по битности и наличию цвета.
_TO_RAW = {'bgr8': 'bgra8', 'bgra8': 'bgra8', 'bgr16': 'bgra16', 'bgra16': 'bgra16', 'bgra32f': 'bgra16',
           'gray8': 'gray8', 'gray16': 'gray16', 'gray32f': 'gray16'}
#: Float-сырьё (канон v26.170) — там, где выход эффектора его объявляет (обработчики, конвертеры), остаётся float.
_KEEP_FLOAT = {'gray32f': 'gray32f', 'bgra32f': 'bgra32f'}


class RawError(ValueError):
    """Чанк назван сырьём, но сведений о нём нет или они расходятся с телом."""


def normalize(image, keep_float=False):
    """Анимация в форматах конвейера: каждый кадр — в `bgra8`/`bgra16`/`gray8`/`gray16`, формат у всех один;
    `keep_float` — float-сырьё остаётся float (`gray32f`/`bgra32f`), иначе — 16 бит (выход декодеров объявляет только
    целое сырьё)."""
    fmt = image.frames[0].meta.pixel_format
    target = _KEEP_FLOAT[fmt] if keep_float and fmt in _KEEP_FLOAT else _TO_RAW[fmt]
    if all(frame.meta.pixel_format == target for frame in image.frames):
        return image
    return microimg.convert(image, target)


def to_chunk(image, keep_float=False):
    """Анимация (или кадр) либы → сырой чанк стороны без ядра с метой (`keep_float` — см. `normalize`)."""
    if isinstance(image, microimg.Frame):
        image = microimg.still_animation(image)
    image = normalize(image, keep_float)
    first = image.frames[0].meta
    bounds, offset, parts = [], 0, []
    for frame in image.frames:
        bounds.append([offset, frame.meta.duration_ms])
        parts.append(frame.data)
        offset += len(frame.data)
    chunk = DetachedBinaryChunk(b''.join(parts), type_hint=formats.raw_hint(first.pixel_format), extension='raw')
    aspect = Fraction(first.pixel_aspect)
    chunk.meta.set(AREA_SEMILOCAL, RAW_KEY, {
        'width_px': first.width, 'height_px': first.height, 'pixel_format': first.pixel_format,
        'loop_count': image.meta.loop_count, 'direction': image.meta.direction.value,
        'source_format': image.meta.source_format or '', 'dpi_x': first.dpi_x, 'dpi_y': first.dpi_y,
        'pixel_aspect': [aspect.numerator, aspect.denominator]})
    chunk.meta.set(AREA_SEMILOCAL, BOUNDS_KEY, bounds)
    return chunk


def info(chunk):
    """Сведения сырого чанка из меты (`images.raw`) — без чтения тела."""
    found, value = chunk.meta.find_visible(RAW_KEY)
    if not found or not isinstance(value, dict):
        raise RawError(f'raw image chunk {chunk.diagnostic_name} carries no {RAW_KEY} meta')
    return value


def frame_count(chunk):
    found, bounds = chunk.meta.find_visible(BOUNDS_KEY)
    return len(bounds) if found and isinstance(bounds, list) and bounds else 1


def from_bytes(chunk, data):
    """Тело сырого чанка (байты) + его мета → анимация либы."""
    found, bounds = chunk.meta.find_visible(BOUNDS_KEY)
    return from_values(info(chunk), bounds if found else None, data, chunk.diagnostic_name)


def from_values(meta, bounds, data, name):
    """Тело сырого чанка + значения его меты (`images.raw`, `images.frame_bounds` или `None`) → анимация либы; `name` —
    имя чанка для текста ошибки."""
    if not isinstance(meta, dict):
        raise RawError(f'raw image chunk {name} carries no {RAW_KEY} meta')
    if not isinstance(bounds, list) or not bounds:
        bounds = [[0, -1]]
    width, height, pixel_format = meta.get('width_px'), meta.get('height_px'), meta.get('pixel_format')
    if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0):
        raise RawError(f'raw image chunk {name}: {RAW_KEY} has no positive width_px and height_px')
    if pixel_format not in formats.PIPELINE_FORMATS:
        raise RawError(f'raw image chunk {name}: pixel format {pixel_format!r} is not a raw format')
    size = width * height * microimg.bytes_per_pixel(pixel_format)
    if size * len(bounds) != len(data):
        raise RawError(f'raw image chunk {name}: {len(data)} bytes, expected {size * len(bounds)}')
    numerator, denominator = meta.get('pixel_aspect') or (1, 1)
    frames = []
    for offset, duration in bounds:
        frames.append(microimg.make_frame(width, height, pixel_format, bytes(data[offset:offset + size]),
                                          duration_ms=duration, pixel_aspect=Fraction(numerator, denominator),
                                          dpi_x=meta.get('dpi_x'), dpi_y=meta.get('dpi_y')))
    if len(frames) == 1 and frames[0].meta.duration_ms < 0:
        return microimg.still_animation(frames[0], source_format=meta.get('source_format') or '')
    return microimg.build_animation(frames, direction=microimg.PlayDirection(meta.get('direction') or 'forward'),
                                    loop_count=meta.get('loop_count') or 0,
                                    source_format=meta.get('source_format') or '')


async def read(chunk):
    """Сырой чанк → анимация либы (тело читается асинхронно, окном целиком)."""
    return from_bytes(chunk, await chunk.read_all_async())
