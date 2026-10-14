# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подсистема ядра, которой отвязанный чанк знать незачем, тянет его класс: в мире с ядром чанк — чанк ядра."""
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk  # НАРУШЕНИЕ


def wrap(data):
    return DetachedBinaryChunk(data)
