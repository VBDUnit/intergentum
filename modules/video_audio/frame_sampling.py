# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Договор пакетной выборки кадров между тулом, правом и эффектором."""

EFFECTOR = 'converter_video_frame_samples'
SAMPLE_KEY = 'video_audio.frame_sample'

# Пять цифр покрывают предельную сторону H.264 (16 384 px) и ограничивают разбор в праве.
_MAX_COMPONENT_LENGTH = 5


def valid_crop(rect):
    """Координаты (x, y, width, height) в видимой области кадра, до проверки её размера."""
    if len(rect) != 4 or any(type(value) is not int for value in rect):
        return False
    x, y, width, height = rect
    return min(x, y) >= 0 and min(width, height) > 0


def parse_crop(value):
    """Пусто — без кропа, WxH — от начала, WxH+X+Y — с указанным отступом. Всё в пикселях."""
    if value is None or value == '':
        return ()
    if not isinstance(value, str) or len(value) > 4 * _MAX_COMPONENT_LENGTH + 3:
        raise ValueError('crop: expected WxH or WxH+X+Y')
    size, *offset = value.lower().split('+')
    dimensions = size.split('x')
    if len(dimensions) == 2 and len(offset) in (0, 2):
        parts = (offset or ['0', '0']) + dimensions
        if all(part.isascii() and part.isdecimal() and len(part) <= _MAX_COMPONENT_LENGTH for part in parts):
            rect = tuple(map(int, parts))
            if valid_crop(rect):
                return rect
    raise ValueError('crop: expected WxH or WxH+X+Y with positive width and height')
