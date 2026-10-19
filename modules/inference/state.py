# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля инференса — только то, чего нет в сущностях ядра (арх §4: всё о беседе выводимо из лент):
контекст, настройки, провайдеры и таблица диалектов, замок генерации на активность и ручки идущих задач.

Замок — `ConcurrentDict` «активность → BUSY | RECHECK» (арх §6.1): одна генерация на ленту, пачка событий во время
генерации — одна догоняющая. Ручки задач — для отмены при удалении агента (ТЗ 2.2 И9). Открытые потоки (агент → талон) — признак «генерация идёт» для прерывания снаружи. Банки метрик агентов и
счётчики провайдеров — оперативная память (арх §9: в снимок не входят); подписки публичных событий — `EVENTS`."""
from sync.collections_concurrent import ConcurrentDict

BUSY = 'busy'
RECHECK = 'recheck'

CTX = None
SETTINGS = None
PROVIDERS = None
DIALECTS = {}
LOCKS = ConcurrentDict('inference-generation-locks')
TASKS = ConcurrentDict('inference-generation-tasks')
SUBSCRIPTIONS = ()
ACTS = ()
TOOLS = ()
FUNCTIONS = ()
EVENTS = None
BANKS = ConcurrentDict('inference-metric-banks')
PROVIDER_STATS = ConcurrentDict('inference-provider-stats')
SAMPLING = ()
DROPPED = ConcurrentDict('inference-sampling-dropped')
DISCOVERED = ConcurrentDict('inference-discovered-models')
STREAMS = ConcurrentDict('inference-open-streams')
GUI_TEMPLATE = {}
GUI_TEXTS = {}


def reset():
    global CTX, SETTINGS, PROVIDERS, DIALECTS, LOCKS, TASKS, SUBSCRIPTIONS, ACTS, TOOLS, FUNCTIONS, EVENTS, BANKS
    global PROVIDER_STATS, SAMPLING, DROPPED, DISCOVERED, STREAMS, GUI_TEMPLATE, GUI_TEXTS
    CTX = None
    SETTINGS = None
    PROVIDERS = None
    DIALECTS = {}
    LOCKS = ConcurrentDict('inference-generation-locks')
    TASKS = ConcurrentDict('inference-generation-tasks')
    SUBSCRIPTIONS = ()
    ACTS = ()
    TOOLS = ()
    FUNCTIONS = ()
    EVENTS = None
    BANKS = ConcurrentDict('inference-metric-banks')
    PROVIDER_STATS = ConcurrentDict('inference-provider-stats')
    SAMPLING = ()
    DROPPED = ConcurrentDict('inference-sampling-dropped')
    DISCOVERED = ConcurrentDict('inference-discovered-models')
    STREAMS = ConcurrentDict('inference-open-streams')
    GUI_TEMPLATE = {}
    GUI_TEXTS = {}
