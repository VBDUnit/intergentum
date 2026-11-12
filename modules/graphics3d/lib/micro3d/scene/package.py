# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.package — модуль пакета micro3d (см. ARCHITECTURE.md)."""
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




class RenderCorePackage:
    """
    Кернел-пакет: плоское сырьё для любого рендерера. Собран транслятором.
    Содержит РОВНО то, что запрошено (what), плюс всегда — свет и матрицу камеры.
    """
    __slots__ = ("data", "lights", "camera_matrix", "camera_context",
                 "materials", "node_ranges")

    def __init__(self):
        self.data = {}              # имя вида → объединённые данные по всей сцене
        self.lights = []            # [(kind, world_pos, world_dir, color, intensity, ...)]
        self.camera_matrix = None   # матрица вида-проекции (то, что нужно кернелу)
        self.camera_context = None  # CameraContext (позиция/направление — для силуэта)
        self.materials = []         # материалы, использованные в пакете
        self.node_ranges = []       # [(node, вид, начало, конец)] — откуда что пришло

    def __repr__(self):
        return "RenderCorePackage(views=%s, lights=%d, materials=%d)" % (
            sorted(self.data), len(self.lights), len(self.materials))
