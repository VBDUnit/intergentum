# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля смоук-прогонов — только контекст, настройки и имена регистраций (арх §4: кухни нет)."""
CTX = None
SETTINGS = None
TOOLS = ()


def reset():
    global CTX, SETTINGS, TOOLS
    CTX = None
    SETTINGS = None
    TOOLS = ()


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
