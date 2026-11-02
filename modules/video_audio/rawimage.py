# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сырые картинки, которые отдаёт модуль (арх §6, §15): кадры видео и спектрограмма — чанк `image/bgra8`, в теле только
пиксели кадров подряд, сведения — в мете по конвенции модуля картинок (сырьё картинок без неё модуль картинок не
читает):

- `images.raw` — `width_px`, `height_px`, `pixel_format`, `loop_count`, `direction`, `source_format`, `dpi_x`,
  `dpi_y`, `pixel_aspect` (`[числитель, знаменатель]`);
- `images.frame_bounds` — границы кадров: `[[смещение_байт, длительность_мс], …]` (`-1` — вечный кадр);
- `frame_captions` (глобальный, реестр 120) — реплики по кадрам `[[время_с, текст], …]` в порядке кадров; пишет
  разбор ключевых кадров, читает раскадровка модуля картинок.

Тип картинок привносит модуль картинок, не этот: модуль только кладёт сырьё в его конвенции. Сторона без ядра."""
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk

RAW_KEY = 'images.raw'
BOUNDS_KEY = 'images.frame_bounds'
CAPTIONS_KEY = 'frame_captions'
HINT = 'image/bgra8'
BYTES_PER_PIXEL = 4


def to_chunk(width, height, frames, durations_ms=None, source_format='', captions=None):
    """Кадры BGRA8 (байты одинакового размера) → сырой чанк картинки с метой; `durations_ms` — длительность каждого
    кадра (`None` — один вечный кадр); `captions` — реплики `[[время_с, текст], …]` (пишутся, только если не пусты)."""
    size = width * height * BYTES_PER_PIXEL
    if not frames or any(len(frame) != size for frame in frames):
        raise ValueError(f'every frame must be {width}x{height} BGRA8 ({size} bytes)')
    if durations_ms is None:
        durations_ms = [-1] if len(frames) == 1 else [100] * len(frames)
    bounds = [[index * size, int(duration)] for index, duration in enumerate(durations_ms)]
    chunk = DetachedBinaryChunk(b''.join(bytes(frame) for frame in frames), type_hint=HINT, extension='raw')
    chunk.meta.set(AREA_SEMILOCAL, RAW_KEY, {
        'width_px': width, 'height_px': height, 'pixel_format': 'bgra8', 'loop_count': 0, 'direction': 'forward',
        'source_format': source_format, 'dpi_x': None, 'dpi_y': None, 'pixel_aspect': [1, 1]})
    chunk.meta.set(AREA_SEMILOCAL, BOUNDS_KEY, bounds)
    if captions and any(text for _, text in captions):
        chunk.meta.set(AREA_GLOBAL, CAPTIONS_KEY, [[float(at), str(text)] for at, text in captions])
    return chunk
