# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля распознавания — только то, чего в сущностях ядра нет (ТЗ 2.3 §2.19): контекст, настройки,
собранные детектор и алгоритм оценки (неизменяемы после `init`), готовые тексты для модели, кеш разобранных прав,
регистрации для снятия. Снимку из этого не нужно ничего: всё пересчитается из настроек и лент."""
from sync.collections_concurrent import ConcurrentDict

CTX = None
SETTINGS = None
DETECTOR = None
SCORER = None
#: Плоскости исходов оценки вызова: (с маркером, без маркера).
PLANES = None
TEXTS = None
#: Банки шаблонов по языкам, запасные строки на пустую очередь, очереди в доливке (`texts.py`).
BANKS = None
FALLBACK = None
REFILLING = None
#: Кеш разобранных прав: (id сообщения, поколение) → разобранное право (деревья ограничений). Не канон, не в снимок.
RIGHTS = ConcurrentDict()
SUBSCRIPTIONS = ()
TOOLS = ()
PUBLIC = ()
ASSERTIONS = ()


def reset():
    global CTX, SETTINGS, DETECTOR, SCORER, PLANES, TEXTS, BANKS, FALLBACK, REFILLING, RIGHTS, SUBSCRIPTIONS, TOOLS, \
        PUBLIC, ASSERTIONS
    CTX = None
    SETTINGS = None
    DETECTOR = None
    SCORER = None
    PLANES = None
    TEXTS = None
    BANKS = None
    FALLBACK = None
    REFILLING = None
    RIGHTS = ConcurrentDict()
    SUBSCRIPTIONS = ()
    TOOLS = ()
    PUBLIC = ()
    ASSERTIONS = ()
