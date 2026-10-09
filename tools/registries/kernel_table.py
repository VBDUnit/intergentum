# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Таблица хешей ядра `kernel_table.toml` в корне репозитория (ТЗ 1.15 §1 п.31): перегенерируется по фактическому
коду `kernel/` и `sync/` перед каждым прогоном; расчёт — `tools/kernel_table.py` (та же либа, что у ядра)."""
import os
import sys


def update(root: str) -> str:
    if root not in sys.path:
        sys.path.insert(0, root)
    from tools import kernel_table
    return kernel_table.update(root)
