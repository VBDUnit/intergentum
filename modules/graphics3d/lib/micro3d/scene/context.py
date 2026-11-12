# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.context — модуль пакета micro3d (см. ARCHITECTURE.md)."""
import math
import array as _array
import contextlib as _contextlib
import warnings as _warnings
import abc as _abc
import enum as _enum
from fractions import Fraction as _Fraction
import zlib as _zlib
import struct as _struct
import base64 as _b64
import lzma as _lzma

from ..core.errors import (UnsupportedError)


class RenderContext:
    """
    База контекста запроса геометрии. Пустая: сам факт передачи контекста ничего
    не значит, важен его ТИП. Расширяется наследниками (камера, детализация, время).
    """
    __slots__ = ()
    kind = "context"


class CameraContext(RenderContext):
    """
    Контекст камеры: позиция и матрица вида-проекции. НЕ содержит объект камеры —
    транслятор вычисляет матрицу из камеры-объекта и кладёт сюда. Геометрия не должна
    зависеть от объектной модели камеры.
    """
    __slots__ = ("position", "view_proj", "view_dir")
    kind = "camera"

    def __init__(self, position, view_proj=None, view_dir=None):
        self.position = position          # Vec3 — позиция камеры в мире
        self.view_proj = view_proj        # матрица вида-проекции (или None)
        self.view_dir = view_dir          # Vec3 — направление взгляда (или None)


def _need_camera(context, what):
    """Проверка: запрошено камерозависимое, но контекста камеры нет → внятная ошибка."""
    if not isinstance(context, CameraContext):
        raise UnsupportedError(
            "%s requested — a camera context (CameraContext) is required" % (what,))
    return context
