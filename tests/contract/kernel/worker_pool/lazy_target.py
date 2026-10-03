# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль-мишень ленивого импорта: счётчик растёт ровно при исполнении модуля, то есть при его импорте."""
IMPORTS = 0
IMPORTS += 1


def import_count():
    return IMPORTS
