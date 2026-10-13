# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Голая постановка задачи слоя в модуле: флаги постановщика едут в задачу, кадра и доклада о падении нет."""
from sync.tasks import spawn_task  # НАРУШЕНИЕ


async def _work():
    return 1992


def start(ctx):
    handle = spawn_task(_work, name='demo.work')  # НАРУШЕНИЕ
    return handle
