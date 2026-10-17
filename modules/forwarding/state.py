# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля пересылки — только то, чего в сущностях ядра нет: контекст, настройки, готовые строки заглушки
(словарь «язык → кортеж») и счётчик кольца заглушек. Рефлекс между событиями ничего не помнит (арх §4)."""
from sync.atomic import Atomic

CTX = None
SETTINGS = None
STUBS = {}
STUB_INDEX = Atomic(0)
SUBSCRIPTION = None


def reset():
    global CTX, SETTINGS, STUBS, STUB_INDEX, SUBSCRIPTION
    CTX = None
    SETTINGS = None
    STUBS = {}
    STUB_INDEX = Atomic(0)
    SUBSCRIPTION = None
