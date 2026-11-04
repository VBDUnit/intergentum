# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля изображений — только то, чего в сущностях ядра нет (арх §4: «кухни нет», в снимок не идёт
ничего): контекст, настройки, дверь хоста библиотеки и имена собственных регистраций для снятия в `unload`."""

CTX = None
SETTINGS = None
#: Дверь хоста библиотеки в процессе системы (`host.door`: замки — `host.SystemHost`, файлы — дверь шрифтов),
#: подставленная в `init`.
HOST = None
#: Имена собственных регистраций по видам — снимаются в `unload` в обратном порядке.
ASSERTIONS = ()
EFFECTORS = ()
PUBLIC_FUNCTIONS = ()
TOOLS = ()


def reset():
    global CTX, SETTINGS, HOST, ASSERTIONS, EFFECTORS, PUBLIC_FUNCTIONS, TOOLS
    CTX = None
    SETTINGS = None
    HOST = None
    ASSERTIONS = ()
    EFFECTORS = ()
    PUBLIC_FUNCTIONS = ()
    TOOLS = ()


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив — ждать ещё осмысленно."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
