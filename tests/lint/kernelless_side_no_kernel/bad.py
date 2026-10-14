# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сторона без ядра (исполнитель воркера) тянет сборку ядра, менеджеров и акты."""
import os

from kernel import system_acts  # НАРУШЕНИЕ
from kernel.acts.model import ActPassport  # НАРУШЕНИЕ
from kernel.blocks.manager import BlockManager  # НАРУШЕНИЕ
import kernel.workers.pool  # НАРУШЕНИЕ


def pid():
    return os.getpid(), system_acts, ActPassport, BlockManager, kernel.workers.pool
