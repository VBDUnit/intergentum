# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Голая постановка задачи слоя в ядре: доклада о падении нет."""
from sync.tasks import spawn_task  # НАРУШЕНИЕ


async def _watch():
    return 1992


def start():
    return spawn_task(_watch, name='demo.watch')
