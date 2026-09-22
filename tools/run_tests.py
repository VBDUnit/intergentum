#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запуск тестов системы: `python tools/run_tests.py [--slow] [-v]`.

Тонкая обёртка над `python -m tests` — ровно те же флаги и тот же код возврата. Нужна для CI и для
запуска одной командой там, где `make` не живёт (Windows): вся логика прогона — в `tests/__main__.py`,
здесь только подстановка корня репозитория в пути импорта.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

if __name__ == '__main__':
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from tests.__main__ import main
    sys.exit(main(sys.argv[1:]))
