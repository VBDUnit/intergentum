# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля распознавания — только то, чего в сущностях ядра нет (ТЗ 2.3 §2.19): контекст, настройки,
собранные детектор и алгоритм оценки (неизменяемы после `init`), готовые тексты для модели, кеш разобранных прав,
регистрации для снятия, записи прерывания тулов. Снимку из этого не нужно ничего: всё пересчитается из настроек и
лент (записи прерывания — из живых инструментальных активностей после вливания)."""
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
#: Проверенные на умолчания права: (id сообщения, поколение, тул, аргумент) → True — предупреждение одно на право.
DEFAULTS_CHECKED = ConcurrentDict()
#: Прерывание чужим сообщением (арх модуля справочный блок §5 п.6): вызвавшая активность → кортеж `(слот, тул)`.
INTERRUPTS = ConcurrentDict()
#: Влитые из снимка инструментальные активности тулов с ключом прерывания — до разбора по «снимок загружен».
INTERRUPT_RESTORED = ConcurrentDict()
PATH_SECRETS = ConcurrentDict()
PATH_CALLERS = ConcurrentDict()
#: Оперативный ключ для отпечатков вызовов с секретами. В снимок не входит.
GUID_SECRET_KEY = None
SUBSCRIPTIONS = ()
TOOLS = ()
PUBLIC = ()
ASSERTIONS = ()


def reset():
    global CTX, SETTINGS, DETECTOR, SCORER, PLANES, TEXTS, BANKS, FALLBACK, REFILLING, RIGHTS, SUBSCRIPTIONS, TOOLS, \
        PUBLIC, ASSERTIONS, INTERRUPTS, INTERRUPT_RESTORED, DEFAULTS_CHECKED, PATH_SECRETS, PATH_CALLERS, GUID_SECRET_KEY
    PATH_SECRETS = ConcurrentDict()
    PATH_CALLERS = ConcurrentDict()
    GUID_SECRET_KEY = None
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
    DEFAULTS_CHECKED = ConcurrentDict()
    INTERRUPTS = ConcurrentDict()
    INTERRUPT_RESTORED = ConcurrentDict()
    SUBSCRIPTIONS = ()
    TOOLS = ()
    PUBLIC = ()
    ASSERTIONS = ()
