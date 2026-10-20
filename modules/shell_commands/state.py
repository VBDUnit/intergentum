# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля запуска команд оболочки — только то, чего в сущностях ядра нет (арх §4: кухни, переживающей
перезапуск, нет): контекст, настройки, готовые варианты текстов, сведения о среде (платформа и найденные оболочки —
пересобираются при старте и при загрузке снимка), семафор числа одновременных команд и имена своих регистраций для
снятия в `unload`."""
from sync.atomic import Atomic

CTX = None
SETTINGS = None
TEXTS = {}
TEXT_INDEX = Atomic(0)
#: Сведения о среде (`environment.Environment`): платформа и перечень найденных оболочек. Собираются в `init` и в
#: `restore_state` (снимок мог приехать с другой машины), держатся целиком, заменяются одним присваиванием.
ENVIRONMENT = None
#: Семафор числа одновременных команд (`[pool].max_concurrent`): сверх потолка вызовы ждут очереди (В11).
GATE = None
ASSERTIONS = ()
TOOLS = ()


def alive():
    """Жив ли модуль — предикат актуальности для ожиданий слоя примитивов (Правило 3)."""
    return CTX is not None and CTX.is_alive


def reset():
    global CTX, SETTINGS, TEXTS, TEXT_INDEX, ENVIRONMENT, GATE, ASSERTIONS, TOOLS
    CTX = None
    SETTINGS = None
    TEXTS = {}
    TEXT_INDEX = Atomic(0)
    ENVIRONMENT = None
    GATE = None
    ASSERTIONS = ()
    TOOLS = ()
