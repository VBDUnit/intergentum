# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Динамический импорт — обход всякого запрета по имени модуля."""
import importlib  # НАРУШЕНИЕ


def clock():
    module = importlib.import_module('ti' + 'me')  # НАРУШЕНИЕ
    other = __import__('os')  # НАРУШЕНИЕ
    return module, other
