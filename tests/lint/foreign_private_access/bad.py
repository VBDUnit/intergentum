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


class Door:
    """Приватное `Kernel` — через параметр `kernel` и через `self._kernel` (второе ревью, R-16)."""

    def __init__(self, kernel):
        self._kernel = kernel

    def defer(self, kernel, handle):
        kernel._defer_task(handle)  # НАРУШЕНИЕ
        return self._kernel._event_loop  # НАРУШЕНИЕ


class Chain:
    """Приватное чужой подсистемы через цепочку от ядра: `self._kernel.<подсистема>._x`, `kernel.<подсистема>._x`,
    `self._manager.kernel.<подсистема>._x` (ТЗ 1.15ж, пакет 4.7: X-08)."""

    def __init__(self, kernel, manager):
        self._kernel = kernel
        self._manager = manager

    def look(self, kernel):
        first = self._kernel.activities._registry  # НАРУШЕНИЕ
        second = kernel.world_lock._run_locked  # НАРУШЕНИЕ
        third = self._manager.kernel.activities._registry  # НАРУШЕНИЕ
        return first, second, third
