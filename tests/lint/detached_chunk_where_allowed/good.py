# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Место из перечня: структурный слой узнаёт отвязанный чанк — он его и рождает на стороне без ядра."""
from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk


def is_binary(chunk):
    return isinstance(chunk, DetachedBinaryChunk)
