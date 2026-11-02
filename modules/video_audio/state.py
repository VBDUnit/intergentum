# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля видео и звука — только то, чего в сущностях ядра нет (арх §4: «кухни нет», в снимок не идёт
ничего): контекст, настройки, предел процессов декода, двери хоста библиотек и имена собственных регистраций для
снятия в `unload`."""

CTX = None
SETTINGS = None
#: Предел процессов многопроцессного декода видео, вычисленный в `init` из `[decode].max_processes` и числа ядер.
DECODE_PROCESSES = 1
#: Двери хоста библиотек в процессе системы (`host.py`), подставленные в `init`.
HOSTS = ()
#: Имена собственных регистраций по видам — снимаются в `unload` в обратном порядке.
ASSERTIONS = ()
EFFECTORS = ()
PUBLIC_FUNCTIONS = ()
TOOLS = ()


def reset():
    global CTX, SETTINGS, DECODE_PROCESSES, HOSTS, ASSERTIONS, EFFECTORS, PUBLIC_FUNCTIONS, TOOLS
    CTX = None
    SETTINGS = None
    DECODE_PROCESSES = 1
    HOSTS = ()
    ASSERTIONS = ()
    EFFECTORS = ()
    PUBLIC_FUNCTIONS = ()
    TOOLS = ()


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив — ждать ещё осмысленно."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
