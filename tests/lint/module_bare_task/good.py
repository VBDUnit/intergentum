# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Задача модуля — дверью контекста: отсоединённый контекст, кадр «задача», доклад о падении."""


async def _work():
    return 1992


def start(ctx):
    return ctx.kernel_spawn_task_non_atomic(_work, name='work')
