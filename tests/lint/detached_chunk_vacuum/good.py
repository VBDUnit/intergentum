# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Отвязанный чанк читает своё тело сам: байты в памяти или источник в файле."""
from kernel.entities.chunks import Chunk


class DetachedBinaryChunk(Chunk):
    def try_read(self, offset, size):
        return memoryview(self._body)[offset:offset + size]
