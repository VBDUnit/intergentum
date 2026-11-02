# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля контроля бюджетов — только то, чего нет в сущностях ядра (арх §4: модуль почти без состояния).
Счётчики и таймстампы сбросов — полулокальная мета носителей; здесь — контекст, настройки, оценки сборки до финала,
закладка тика сбросов (время и результаты прошлой проверки условий), время слепка, готовые банки напоминаний."""
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict

CTX = None
SETTINGS = None
#: агент → оценка токенов сборки из события отправки (фолбэк, если провайдер точных строк не отдал).
SENT = ConcurrentDict('budget-sent')
#: (комната, статья) → результат условия сброса на прошлой проверке (edge-дисциплина).
LAST_CONDITION = ConcurrentDict('budget-condition')
#: Время прошлой проверки условий (секунды грубых часов, календарное) — закладка в I-кадр.
LAST_TICK = Atomic(0)
LAST_SNAPSHOT = Atomic(0)
#: группа (weak/medium/strong) → кортеж готовых строк.
BANKS = {}
#: Подписки ядра и публичных событий инференса: (вид, id).
SUBSCRIPTIONS = ()
INFERENCE_SUBSCRIPTIONS = ()
TASKS = []
#: Мёртвые статьи, о которых уже предупредили (раз на статью).
WARNED = ConcurrentDict('budget-warned')
RUNNING = Atomic(0)


def reset():
    global CTX, SETTINGS, SENT, LAST_CONDITION, LAST_TICK, LAST_SNAPSHOT, BANKS, SUBSCRIPTIONS
    global INFERENCE_SUBSCRIPTIONS, TASKS, WARNED, RUNNING
    CTX = None
    SETTINGS = None
    SENT = ConcurrentDict('budget-sent')
    LAST_CONDITION = ConcurrentDict('budget-condition')
    LAST_TICK = Atomic(0)
    LAST_SNAPSHOT = Atomic(0)
    BANKS = {}
    SUBSCRIPTIONS = ()
    INFERENCE_SUBSCRIPTIONS = ()
    TASKS = []
    WARNED = ConcurrentDict('budget-warned')
    RUNNING = Atomic(0)
