# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Точка входа `python -m tests [--slow|--nightly] [-v] [--shard K/N]`: раннер живёт в `tests/_support/runner.py`.

Здесь нет внешнего мира — только запуск: прямой внешний мир в тестах разрешён лишь в `tests/_support/` и стендах
(правило линтера `tests_outside_world`, ТЗ 1.15ж, пакет 6.20). `tools/run_tests.py` берёт отсюда `main`."""
from tests._support.runner import main

__all__ = ('main',)

if __name__ == '__main__':
    import sys
    sys.exit(main())
