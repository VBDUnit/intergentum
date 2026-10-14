# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Исполнитель воркера: импорт по строке разрешён одной функции `resolve_callable`, а не файлу целиком.

Фикстура разбирается под путём `kernel/workers/executor.py` (см. `LintExceptionsTest`): строки с пометкой —
нарушения, все остальные — молчание.
"""
import importlib
from importlib import import_module  # НАРУШЕНИЕ

PRELOADED = importlib.import_module('json')  # НАРУШЕНИЕ


def resolve_callable(module, qualname):
    target = importlib.import_module(module)
    for part in qualname.split('.'):
        target = getattr(target, part)
    return target


def warm_up(names):
    loader = importlib.import_module  # НАРУШЕНИЕ
    return [loader(name) for name in names]


class Executor:
    def run(self, module):
        return __import__(module)  # НАРУШЕНИЕ
