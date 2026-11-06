# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Шапка чанка и то, что по ней видно без декода: формат (`formats.recognize_head`), размеры картинок EXR / HDR (для
цены в токенах). Только чтение байт, без либы: зовётся синхронно в процессе системы (анализаторы распознавания и
токенов, утверждения) — тяжёлого и долгого здесь нет. Сторона без ядра."""
import struct

from kernel.multimodal import SyncAttemptRefusedError
from modules.graphics3d import formats

#: Строк заголовка HDR, которые просматриваются в поисках строки размера (заголовок либы — до 4096 строк; в шапке —
#: сколько влезло).
HDR_HEADER_LINES = 256
#: Атрибутов заголовка EXR, которые просматриваются в поисках `dataWindow`.
EXR_ATTRIBUTES = 256


def head_of(chunk):
    """Шапка чанка синхронно (она всегда в памяти); нет — отказ синхронной попытки (асинхронный вид дочитает)."""
    head = chunk.try_read(0, min(chunk.size, formats.HEAD))
    if head is None:
        raise SyncAttemptRefusedError(f'head of {chunk.diagnostic_name} is not in memory')
    return bytes(head)


def recognize(chunk):
    """Формат чанка по шапке: `Format`, `None` или `formats.UNDECIDED` (нужно дочитать)."""
    return formats.recognize_head(head_of(chunk), chunk.size)


async def recognize_async(chunk):
    """Формат чанка с дочитыванием там, где шапки мало (JSON — окно начала, zip — окно хвоста)."""
    size = chunk.size
    head = bytes(await chunk.read_async(0, min(size, formats.HEAD)))
    found = formats.recognize_head(head, size)
    if found is not formats.UNDECIDED:
        return found
    start = bytes(await chunk.read_async(0, min(size, formats.JSON_WINDOW)))
    tail_at = max(0, size - formats.ZIP_TAIL)
    tail = bytes(await chunk.read_async(tail_at, size - tail_at))
    return formats.recognize_more(start, tail, size)


def _hdr_size(head):
    """(ширина, высота) Radiance HDR по строке размера `-Y h +X w` после пустой строки заголовка; `None` — не видно."""
    lines = head.split(b'\n', HDR_HEADER_LINES)
    for index, line in enumerate(lines[:-1]):
        if line.strip():
            continue
        words = lines[index + 1].split()
        if len(words) == 4 and words[0] in (b'-Y', b'+Y') and words[2] in (b'-X', b'+X'):
            try:
                height, width = int(words[1]), int(words[3])
            except ValueError:
                return None
            return (width, height) if width > 0 and height > 0 else None
        return None
    return None


def _exr_size(head):
    """(ширина, высота) OpenEXR по атрибуту `dataWindow` (box2i) заголовка; `None` — не видно."""
    pos, count = 8, 0
    while pos < len(head) and head[pos] != 0 and count < EXR_ATTRIBUTES:
        name_end = head.find(b'\0', pos)
        type_end = head.find(b'\0', name_end + 1) if name_end >= 0 else -1
        if type_end < 0 or type_end + 5 > len(head):
            return None
        name = head[pos:name_end]
        (length,) = struct.unpack_from('<i', head, type_end + 1)
        value_at = type_end + 5
        if length < 0:
            return None
        if name == b'dataWindow':
            if length != 16 or value_at + 16 > len(head):
                return None
            x0, y0, x1, y1 = struct.unpack_from('<iiii', head, value_at)
            width, height = x1 - x0 + 1, y1 - y0 + 1
            return (width, height) if width > 0 and height > 0 else None
        pos, count = value_at + length, count + 1
    return None


def picture_size(chunk):
    """Размеры картинки EXR / HDR по шапке; `None` — не видно в шапке (оценка сверху у вызывающего)."""
    head = head_of(chunk)
    fmt = formats.recognize_head(head, chunk.size)
    if fmt is formats.EXR:
        return _exr_size(head)
    if fmt is formats.HDR:
        return _hdr_size(head)
    return None
