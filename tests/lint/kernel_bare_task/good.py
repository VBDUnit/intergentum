# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Задача ядра дверью kernel/tasks.py: доклад о падении по умолчанию, ожидаемая — с признаком."""
from kernel.tasks import awaited_task_handle, schedule_or_defer_kernel_task


async def _watch():
    return 905


def start(kernel, context):
    return schedule_or_defer_kernel_task(kernel, awaited_task_handle('demo.watch'), _watch, (), context=context,
                                         reason='примере')
