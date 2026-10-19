# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Грубые часы ядра и секундомер с учётом паузы мира (заход К-2 ТЗ 2.6)."""
from kernel.clock.errors import ClockError, ClockWaitAbandonedError
from kernel.clock.manager import CoarseTime, KernelClock, KernelStopwatch

__all__ = ['KernelClock', 'CoarseTime', 'KernelStopwatch', 'ClockError', 'ClockWaitAbandonedError']
