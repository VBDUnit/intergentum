# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля универсального доступа — только то, чего в сущностях ядра нет (арх §4: снапшот-контракт None —
оркестрация живёт в телах исполнений): контекст, настройки и имена собственных регистраций для снятия в `unload`."""

CTX = None
SETTINGS = None
#: Имена зарегистрированных тулов — снимаются в `unload` в обратном порядке.
TOOLS = ()
EFFECTORS = ()
ASSERTIONS = ()


def reset():
    global CTX, SETTINGS, TOOLS, EFFECTORS, ASSERTIONS
    CTX = None
    SETTINGS = None
    TOOLS = ()
    EFFECTORS = ()
    ASSERTIONS = ()


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив — ждать ещё осмысленно."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
