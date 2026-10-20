# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чистая операция ходит в ядро — уже не чистая."""
from kernel.atomic import pure_operation


class Kernel:
    @pure_operation('kernel.leak')
    def kernel_leak_atomic(self, name):
        return self._kernel.tools.find(name)  # НАРУШЕНИЕ

    @pure_operation('kernel.chain')
    def kernel_chain_atomic(self):
        return self.kernel_other_atomic()  # НАРУШЕНИЕ

    @pure_operation('kernel.lock')
    def kernel_lock_atomic(self):
        return self.lock  # НАРУШЕНИЕ
