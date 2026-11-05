# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля смоук-прогонов — контекст, настройки, имена регистраций и счётчик идущих прогонов (арх §4: кухни
нет — счётчик живёт, пока живы тела тулов, и в снимок не входит)."""
from sync.atomic import Atomic

CTX = None
SETTINGS = None
TOOLS = ()
#: Сколько прогонов идёт сейчас (решение владельца 05.11: не больше `[run].max_parallel` — каждая копия системы —
#: полная система со своей памятью).
RUNNING = Atomic(0)


def reset():
    global CTX, SETTINGS, TOOLS, RUNNING
    CTX = None
    SETTINGS = None
    TOOLS = ()
    RUNNING = Atomic(0)


def enter_run(limit):
    """Занять место прогона: `True` — занято, `False` — уже идут `limit` прогонов. Проверка и занятие неделимы
    (`compare_exchange`): два тела не займут одно последнее место."""
    while True:
        running = RUNNING.get()
        if running >= limit:
            return False
        if RUNNING.compare_exchange(running, running + 1) == running:
            return True


def leave_run():
    RUNNING.decrement()


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
