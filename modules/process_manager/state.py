# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля менеджмента процессов — только то, чего в сущностях ядра нет (арх §4: собственного состояния
о процессах нет, всё узнаётся у ОС в момент запроса): контекст, настройки, готовые варианты текстов и имена своих
регистраций для снятия в `unload`."""
from sync.atomic import Atomic

CTX = None
SETTINGS = None
#: Язык → ключ текста → кортеж готовых вариантов.
TEXTS = {}
TEXT_INDEX = Atomic(0)
ACTS = ()
ASSERTIONS = ()
TOOLS = ()


def reset():
    global CTX, SETTINGS, TEXTS, TEXT_INDEX, ACTS, ASSERTIONS, TOOLS
    CTX = None
    SETTINGS = None
    TEXTS = {}
    TEXT_INDEX = Atomic(0)
    ACTS = ()
    ASSERTIONS = ()
    TOOLS = ()


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив — ждать ещё осмысленно."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
