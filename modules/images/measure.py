# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Показатели картинки по шапке (арх §9 «анализаторы читают заголовок, а не пиксели», §11): ширина, высота, кадры,
прозрачность, цветовой режим. Одна реализация на анализаторы, утверждения и анализаторы токенов.

Растр — `microimg.probe` по началу файла; обрезанный заголовок (у jpeg перед размерами бывает длинный EXIF) — честное
«мало байт»: синхронная попытка отказывает, асинхронная читает больше. Сырьё — мета модуля (`raw.info`). Вектор —
размеры из корня svg (`width`, `height`, иначе `viewBox`) и из заголовка метафайла (рамка emf; рамка и единицы на дюйм
размещаемого wmf). Сторона без ядра."""
import dataclasses
import struct

from kernel.multimodal import SyncAttemptRefusedError
from modules.images import formats, raw
from modules.images.lib import microimg

#: Пикселей на дюйм у рамки вектора без своих единиц (CSS px).
CSS_DPI = 96
_COLOR_KINDS = {'gray': 'gray', 'grayscale': 'gray', 'rgb': 'rgb', 'rgba': 'rgba', 'ycbcr': 'rgb', 'palette': 'rgb',
                'cmyk': 'cmyk', 'ycck': 'cmyk', 'gray_alpha': 'graya', 'graya': 'graya'}
_CSS_UNITS = {'': 1.0, 'px': 1.0, 'pt': 96 / 72, 'pc': 16.0, 'in': 96.0, 'cm': 96 / 2.54, 'mm': 96 / 25.4}


@dataclasses.dataclass(frozen=True)
class Measures:
    width_px: int
    height_px: int
    frame_count: int
    has_alpha: bool
    color_mode: str
    format: str              # имя формата (`png`, …) или формат сырья (`bgra8`, …)

    @property
    def area_px(self):
        return self.width_px * self.height_px


class NeedMoreData(Exception):
    """Шапки не хватило: показатели — только по большему окну тела."""


def _raster(fmt, data):
    try:
        meta = microimg.probe(data)
    except (microimg.MalformedError, microimg.DecodeError) as error:
        raise NeedMoreData(str(error)) from error
    frame = meta.frame_metas[0]
    details = dict(frame.format_details)
    has_alpha = bool(details.get('has_alpha', microimg.bytes_per_pixel(frame.pixel_format) in (4, 8, 16)
                                 and frame.pixel_format.startswith('bgra')))
    kind = str(details.get('color_kind', '')).lower()
    mode = _COLOR_KINDS.get(kind) or ('gray' if frame.pixel_format.startswith('gray') else 'rgb')
    if has_alpha and mode == 'rgb':
        mode = 'rgba'
    elif has_alpha and mode == 'gray':
        mode = 'graya'
    return Measures(frame.width, frame.height, meta.frame_count, has_alpha, mode, fmt.name)


def _number(text):
    text = text.strip()
    end = len(text)
    while end and text[end - 1:end].isalpha():
        end -= 1
    unit = text[end:].lower()
    value = float(text[:end])
    if unit not in _CSS_UNITS:
        raise ValueError(f'unit {unit!r}')
    return value * _CSS_UNITS[unit]


def _attribute(tag, name):
    marker = f' {name}='
    position = tag.find(marker)
    if position < 0:
        return None
    position += len(marker)
    quote = tag[position:position + 1]
    if quote not in ('"', "'"):
        return None
    end = tag.find(quote, position + 1)
    return tag[position + 1:end] if end > 0 else None


def _svg(data):
    text = bytes(data[:formats.HEAD * 4]).decode('utf-8', 'replace')
    start = text.find('<svg')
    if start < 0:
        start = text.find(':svg')
    end = text.find('>', start)
    if start < 0 or end < 0:
        raise NeedMoreData('svg root element is not in the head')
    tag = ' ' + ' '.join(text[start:end].split())
    width, height = _attribute(tag, 'width'), _attribute(tag, 'height')
    try:
        if width and height and not width.endswith('%') and not height.endswith('%'):
            return round(_number(width)), round(_number(height))
        box = _attribute(tag, 'viewBox')
        if box:
            parts = box.replace(',', ' ').split()
            return round(float(parts[2])), round(float(parts[3]))
    except (ValueError, IndexError):
        pass
    return 0, 0


def _emf(data):
    if len(data) < 24:
        raise NeedMoreData('emf header is cut')
    left, top, right, bottom = struct.unpack_from('<4i', data, 8)
    return max(0, right - left + 1), max(0, bottom - top + 1)


def _wmf(data):
    data = bytes(data[:22])
    if not data.startswith(b'\xd7\xcd\xc6\x9a'):
        return 0, 0
    if len(data) < 16:
        raise NeedMoreData('wmf header is cut')
    left, top, right, bottom, inch = struct.unpack_from('<4hH', data, 6)
    inch = inch or 1440
    return round(abs(right - left) * CSS_DPI / inch), round(abs(bottom - top) * CSS_DPI / inch)


_VECTOR = {'svg': _svg, 'emf': _emf, 'wmf': _wmf}


def from_data(data, fmt=None):
    """Показатели закодированной картинки по её началу (или телу целиком); `NeedMoreData` — байт мало."""
    fmt = fmt or formats.recognize(data[:formats.HEAD])
    if fmt is None:
        raise ValueError('not an image: no known signature in the first bytes')
    if fmt.vector:
        width, height = _VECTOR[fmt.name](data)
        return Measures(width, height, 1, True, 'rgba', fmt.name)
    return _raster(fmt, data)


def from_raw(chunk):
    meta = raw.info(chunk)
    pixel_format = meta['pixel_format']
    alpha = pixel_format.startswith('bgra')
    mode = ('rgba' if alpha else 'rgb') if pixel_format.startswith('bgr') else 'gray'
    return Measures(meta['width_px'], meta['height_px'], raw.frame_count(chunk), alpha, mode, pixel_format)


def head_of(chunk):
    """Шапка чанка синхронно (она всегда в памяти); нет — отказ синхронной попытки."""
    head = chunk.try_read(0, min(chunk.size, formats.HEAD))
    if head is None:
        raise SyncAttemptRefusedError(f'head of {chunk.diagnostic_name} is not in memory')
    return bytes(head)


def of_chunk(chunk):
    """Показатели чанка синхронно, по шапке; шапки мало — `SyncAttemptRefusedError` (асинхронный вид дочитает)."""
    if chunk.type_hint in formats.PIPELINE_HINTS:
        return from_raw(chunk)
    try:
        return from_data(head_of(chunk))
    except NeedMoreData as error:
        if chunk.size <= formats.HEAD:
            raise ValueError(f'{chunk.diagnostic_name}: broken image header ({error})') from error
        raise SyncAttemptRefusedError(f'{chunk.diagnostic_name}: the header does not fit the head ({error})') from error


async def of_chunk_async(chunk, *, full=False):
    """Показатели чанка, читая столько тела, сколько нужно (`full` — целиком: число кадров gif — проход по файлу)."""
    if chunk.type_hint in formats.PIPELINE_HINTS:
        return from_raw(chunk)
    if not full:
        try:
            return of_chunk(chunk)
        except SyncAttemptRefusedError:
            pass
    data = bytes(await chunk.read_all_async())
    try:
        return from_data(data)
    except NeedMoreData as error:
        raise ValueError(f'{chunk.diagnostic_name}: broken image header ({error})') from error
