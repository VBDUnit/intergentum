# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Отвязанный чанк тянет ядро: акт, замок ядра, дверь kernel_* — на стороне без ядра этого нет."""
from kernel import system_acts  # НАРУШЕНИЕ
from kernel.atomic import atomic_operation  # НАРУШЕНИЕ


class DetachedBinaryChunk:
    def try_read(self, offset, size):
        system_acts.monotonic()
        return self._blocks.kernel_try_read_block_atomic(self._block, offset, size)  # НАРУШЕНИЕ
