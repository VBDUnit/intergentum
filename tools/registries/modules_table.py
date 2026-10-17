# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Табель модулей `modules_table.toml` в корне репозитория: перечни файлов упомянутых модулей пересчитываются по
фактическому содержимому `modules/<имя>/` перед каждым прогоном; расчёт — `tools/modules_table.py`."""
import os
import sys


def update(root: str) -> str:
    if root not in sys.path:
        sys.path.insert(0, root)
    from tools import modules_table
    return modules_table.update(root)
