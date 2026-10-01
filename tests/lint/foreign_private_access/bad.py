# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер лезет в приватное другой подсистемы через её поле."""
from kernel.subsystem import KernelSubsystem


class Demo(KernelSubsystem):
    def __init__(self, kernel):
        super().__init__(kernel, 'demo')
        self._activities = None
        self._own = _Inner()

    def _start(self):
        self._activities = self._kernel.activities

    def live_atomic(self):
        ids = self._activities._registry.keys_snapshot()  # НАРУШЕНИЕ
        activities = self._activities
        activities._place(None, None, None)  # НАРУШЕНИЕ
        return ids, self._own._value


class _Inner:
    def __init__(self):
        self._value = 1
