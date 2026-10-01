# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""К чужой подсистеме — публичными функциями; своё приватное — своё."""
from kernel.subsystem import KernelSubsystem


class Demo(KernelSubsystem):
    def __init__(self, kernel):
        super().__init__(kernel, 'demo')
        self._activities = None
        self._own = _Inner()

    def _start(self):
        self._activities = self._kernel.activities

    def live_atomic(self, activity_id):
        activities = self._activities
        exists = activities.kernel_activity_exists_atomic(activity_id)
        return exists, self._activities.kernel_get_activity_atomic(activity_id), self._own._value


class _Inner:
    def __init__(self):
        self._value = 1


class Door:
    def __init__(self, kernel):
        self._kernel = kernel

    def defer(self, kernel, handle, fn, args, context):
        deferred, loop = kernel.try_defer_task(handle, fn, args, context)
        return deferred, loop, self._kernel.event_loop
