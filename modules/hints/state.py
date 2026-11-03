# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля подсказок — только то, чего в сущностях ядра нет: контекст, настройки, кеш готовых вариантов
формулировок и отметка «подготовка уже идёт». Декларации и напоминания — сообщения лент (арх §4); кеш восстановим
перерендером, в снимок не идёт."""
from sync.collections_concurrent import ConcurrentDict

CTX = None
SETTINGS = None
#: (id декларации, текст шаблона) → кортеж готовых строк.
VARIANTS = ConcurrentDict('hints-variants')
#: (id декларации, текст шаблона) → True, пока задача подготовки идёт.
PENDING = ConcurrentDict('hints-pending')
SUBSCRIPTIONS = ()


def reset():
    global CTX, SETTINGS, VARIANTS, PENDING, SUBSCRIPTIONS
    CTX = None
    SETTINGS = None
    VARIANTS = ConcurrentDict('hints-variants')
    PENDING = ConcurrentDict('hints-pending')
    SUBSCRIPTIONS = ()
