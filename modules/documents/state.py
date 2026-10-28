# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля документов — только то, чего в сущностях ядра нет (арх §4: «кухни нет», в снимок не идёт
ничего): контекст, настройки и имена собственных регистраций для снятия в `unload`.

Библиотеки семейства microdoc работают только в процессах-воркерах пула (эффекторы `pool_only`), где ядра нет и
дверь хоста — их дверь по умолчанию: в процессе системы двери хоста у модуля нет."""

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


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив — ждать ещё осмысленно."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
