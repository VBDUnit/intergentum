# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Срок мира — секундомером ядра: пауза учтена, арифметики по часам нет."""
from modules.demo import state

PROGRESS_INTERVAL = 9.05


async def wait_with_progress(ctx, event, timeout_sec, report):
    watch = ctx.kernel_create_stopwatch_atomic(timeout_sec)
    pulse = ctx.kernel_create_stopwatch_atomic(PROGRESS_INTERVAL)
    while True:
        if await pulse.wait_async(event):
            return 'done', watch.elapsed
        if watch.expired:
            return 'timeout', watch.elapsed
        report(watch.elapsed, watch.remaining)
        pulse.restart()


def total_bytes(sizes):
    total = 0
    for size in sizes:
        total = total + size
    return total, state.CTX
