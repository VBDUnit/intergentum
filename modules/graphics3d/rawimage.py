# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сырые картинки, которые модуль отдаёт и принимает (арх §6; канон картинок v26.170): кадры `image/bgra8` (виды,
рендер) и float-сырьё `image/bgra32f` / `image/gray32f` — в теле только пиксели (у float — float32 подряд, каналы B, G,
R, A у цветного), сведения — в мете по конвенции
модуля картинок (сырьё картинок без неё модуль картинок не читает; так же кладёт кадры модуль видео):

- `images.raw` — `width_px`, `height_px`, `pixel_format`, `loop_count`, `direction`, `source_format`, `dpi_x`,
  `dpi_y`, `pixel_aspect` (`[числитель, знаменатель]`);
- `images.frame_bounds` — границы кадров: `[[смещение_байт, длительность_мс], …]` (`-1` — вечный кадр).

Тип картинок привносит модуль картинок, не этот: модуль только кладёт и читает сырьё в его конвенции. Сторона без
ядра."""
import array

from kernel.entities.meta import AREA_SEMILOCAL
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk

RAW_KEY = 'images.raw'
BOUNDS_KEY = 'images.frame_bounds'
COLOR_HINT = 'image/bgra32f'
GRAY_HINT = 'image/gray32f'
FLOAT_HINTS = (COLOR_HINT, GRAY_HINT)
BGRA8_HINT = 'image/bgra8'


class RawError(ValueError):
    """Чанк назван сырьём, но сведений о нём нет или они расходятся с телом."""


def to_chunk(image, source_format=''):
    """Float-картинка либы (`Image`, данные `'f'`, строки сверху вниз, RGB(A) или серый) → сырой чанк: серый с альфой
    и без — `gray32f` (альфа отбрасывается: у серого сырья канала альфы нет), цветной — `bgra32f` (альфа 1, если её
    нет)."""
    width, height, channels, data = image.width, image.height, image.channels, image.data
    count = width * height
    if channels in (1, 2):
        pixels = array.array('f', data[0::channels]) if channels == 2 else array.array('f', data)
        hint, fmt = GRAY_HINT, 'gray32f'
    else:
        pixels = array.array('f', bytes(4 * 4 * count))
        pixels[0::4] = array.array('f', data[2::channels])
        pixels[1::4] = array.array('f', data[1::channels])
        pixels[2::4] = array.array('f', data[0::channels])
        pixels[3::4] = array.array('f', data[3::channels]) if channels == 4 else array.array('f', [1.0]) * count
        hint, fmt = COLOR_HINT, 'bgra32f'
    chunk = DetachedBinaryChunk(pixels.tobytes(), type_hint=hint, extension='raw')
    chunk.meta.set(AREA_SEMILOCAL, RAW_KEY, {
        'width_px': width, 'height_px': height, 'pixel_format': fmt, 'loop_count': 0, 'direction': 'forward',
        'source_format': source_format, 'dpi_x': None, 'dpi_y': None, 'pixel_aspect': [1, 1]})
    chunk.meta.set(AREA_SEMILOCAL, BOUNDS_KEY, [[0, -1]])
    return chunk


def bgra8_chunk(width, height, data, source_format=''):
    """Кадр BGRA8 (байты, строки сверху вниз) → сырой чанк картинки `image/bgra8` с метой конвенции картинок."""
    if len(data) != width * height * 4:
        raise RawError(f'frame must be {width}x{height} BGRA8 ({width * height * 4} bytes), got {len(data)}')
    chunk = DetachedBinaryChunk(bytes(data), type_hint=BGRA8_HINT, extension='raw')
    chunk.meta.set(AREA_SEMILOCAL, RAW_KEY, {
        'width_px': width, 'height_px': height, 'pixel_format': 'bgra8', 'loop_count': 0, 'direction': 'forward',
        'source_format': source_format, 'dpi_x': None, 'dpi_y': None, 'pixel_aspect': [1, 1]})
    chunk.meta.set(AREA_SEMILOCAL, BOUNDS_KEY, [[0, -1]])
    return chunk


def metadata(chunk):
    """Сведения сырого чанка из меты (`images.raw`) — без чтения тела."""
    found, value = chunk.meta.find_visible(RAW_KEY)
    if not found or not isinstance(value, dict):
        raise RawError(f'raw image chunk {chunk.diagnostic_name} carries no {RAW_KEY} meta')
    return value


def info(chunk):
    """Формат и размеры кадра с плавающей точкой для кодеков EXR и HDR."""
    value = metadata(chunk)
    if value.get('pixel_format') not in ('bgra32f', 'gray32f'):
        raise RawError(f'raw image chunk {chunk.diagnostic_name} is {value.get("pixel_format")}, not float')
    return value


def planes(chunk, body):
    """Первый кадр float-сырья → `(ширина, высота, {канал: array 'f'})` с каналами `R`, `G`, `B`, `A` (цветное) или
    `Y` (серое) — так их ждут кодеры EXR и HDR либы."""
    meta = info(chunk)
    width, height = int(meta['width_px']), int(meta['height_px'])
    channels = 4 if meta['pixel_format'] == 'bgra32f' else 1
    pixels = array.array('f')
    size = width * height * channels * 4
    if len(body) < size:
        raise RawError(f'raw image chunk {chunk.diagnostic_name}: body {len(body)} bytes, frame needs {size}')
    pixels.frombytes(body[:size])
    if channels == 1:
        return width, height, {'Y': pixels}
    return width, height, {'B': pixels[0::4], 'G': pixels[1::4], 'R': pixels[2::4], 'A': pixels[3::4]}
