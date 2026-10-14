# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер мультимодального контента смотрит вниз: пул воркеров, сериализатор, сущности."""
from kernel.entities.chunks import BinaryChunk
from kernel.multimodal.errors import MultimodalError
from kernel.workers.tasks import CallablePath


def path(chunk):
    return BinaryChunk, MultimodalError, CallablePath
