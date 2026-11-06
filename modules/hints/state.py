# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля подсказок — только то, чего в сущностях ядра нет: контекст, настройки, кеш готовых вариантов
формулировок и отметка «подготовка уже идёт». Декларации и напоминания — сообщения лент (арх §4); кеш восстановим
перерендером, в снимок не идёт."""
from sync.async_floor import AsyncManualResetEvent
from sync.collections_concurrent import ConcurrentDict

CTX = None
SETTINGS = None
#: (id декларации, текст шаблона) → кортеж готовых строк.
VARIANTS = ConcurrentDict('hints-variants')
#: (id декларации, текст шаблона) → True, пока задача подготовки идёт.
PENDING = ConcurrentDict('hints-pending')
SUBSCRIPTIONS = ()
#: Готовый текст печати при создании агента (`''` — печатать нечего) и готовые варианты стоковых напоминаний
#: «имя → кортеж строк»: общий кеш на всех агентов, перерендер вне замка раз в минуту и после каждого рождения.
CREATION = ConcurrentDict('hints-creation')
STOCK = ConcurrentDict('hints-stock')
STOP = AsyncManualResetEvent('hints.stop')
TICKER = None


def reset():
    global CTX, SETTINGS, VARIANTS, PENDING, SUBSCRIPTIONS, CREATION, STOCK, STOP, TICKER
    CTX = None
    SETTINGS = None
    VARIANTS = ConcurrentDict('hints-variants')
    PENDING = ConcurrentDict('hints-pending')
    SUBSCRIPTIONS = ()
    CREATION = ConcurrentDict('hints-creation')
    STOCK = ConcurrentDict('hints-stock')
    STOP = AsyncManualResetEvent('hints.stop')
    TICKER = None
