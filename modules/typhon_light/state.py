# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля TyphonLight — только то, чего в сущностях ядра нет (арх §4: «кухни нет», в снимок не идёт ничего):
контекст, настройки, готовые варианты служебных текстов, счётчик выбора варианта, адаптер двери хоста библиотеки и
имена собственных регистраций для снятия в `unload`. Пул процессов-песочниц живёт внутри библиотеки."""
from sync.atomic import Atomic

CTX = None
SETTINGS = None
#: Язык → ключ текста → кортеж готовых вариантов (готовятся в `init`, генератор из-под замка не зовётся).
TEXTS = {}
TEXT_INDEX = Atomic(0)
#: Адаптер двери хоста (`host.ActsHost`), подставленный библиотеке в `init`.
HOST = None
#: Имена собственных регистраций по видам — снимаются в `unload` в обратном порядке.
ASSERTIONS = ()
EFFECTORS = ()
PUBLIC_FUNCTIONS = ()
TOOLS = ()


def reset():
    global CTX, SETTINGS, TEXTS, TEXT_INDEX, HOST, ASSERTIONS, EFFECTORS, PUBLIC_FUNCTIONS, TOOLS
    CTX = None
    SETTINGS = None
    TEXTS = {}
    TEXT_INDEX = Atomic(0)
    HOST = None
    ASSERTIONS = ()
    EFFECTORS = ()
    PUBLIC_FUNCTIONS = ()
    TOOLS = ()


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив — ждать ещё осмысленно."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
