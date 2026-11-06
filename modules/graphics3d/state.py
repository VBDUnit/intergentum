# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля трёхмерной графики — только то, чего в сущностях ядра нет (арх §4: «кухни нет», сцена живёт в
чанках ленты, в снимок не идёт ничего): контекст, настройки, дверь хоста либы, предел процессов рендера и имена
собственных регистраций для снятия в `unload`."""

CTX = None
SETTINGS = None
#: Дверь хоста либы в процессе системы (`host.door`: файлы — только дверью шрифтов над актами).
HOST = None
#: Предел процессов многопроцессного рендера, вычисленный в `init` из `[render].max_processes` и числа ядер.
RENDER_PROCESSES = 1
#: Имена собственных регистраций по видам — снимаются в `unload` в обратном порядке.
ASSERTIONS = ()
EFFECTORS = ()
PUBLIC_FUNCTIONS = ()
TOOLS = ()


def reset():
    global CTX, SETTINGS, HOST, RENDER_PROCESSES, ASSERTIONS, EFFECTORS, PUBLIC_FUNCTIONS, TOOLS
    CTX = None
    SETTINGS = None
    HOST = None
    RENDER_PROCESSES = 1
    ASSERTIONS = ()
    EFFECTORS = ()
    PUBLIC_FUNCTIONS = ()
    TOOLS = ()


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив — ждать ещё осмысленно."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
