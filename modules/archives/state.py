# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля архивов — только то, чего в сущностях ядра нет (арх §4: «кухни нет», в снимок не идёт ничего):
контекст, настройки и имена собственных регистраций для снятия в `unload`.

Разбор и сборка архивов — только в процессах-воркерах пула (эффекторы `pool_only`); в процессе системы библиотека
работает лишь чистыми функциями над строками и шапкой (`sniff`, `scan_name`) — двери хоста у модуля нет."""

CTX = None
SETTINGS = None
#: Имена собственных регистраций по видам — снимаются в `unload` в обратном порядке.
ASSERTIONS = ()
EFFECTORS = ()
PUBLIC_FUNCTIONS = ()
TOOLS = ()


def reset():
    global CTX, SETTINGS, ASSERTIONS, EFFECTORS, PUBLIC_FUNCTIONS, TOOLS
    CTX = None
    SETTINGS = None
    ASSERTIONS = ()
    EFFECTORS = ()
    PUBLIC_FUNCTIONS = ()
    TOOLS = ()
