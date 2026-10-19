# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля базовых тулов — только то, чего в сущностях ядра нет (арх §4): контекст, настройки, защищённые
ключи, индекс ожиданий (В3(б): цель → ждущие, своя лента → ждущий), идентификаторы подписок и обработчиков запросов.
Ничего из этого в снимок не идёт: ожидания переподписываются при продолжении, межкомнатные отправки
восстанавливаются обрывом; ответов миров модуль не хранит — перепись ведёт слой запросов ядра."""
from sync.collections_concurrent import ConcurrentDict

CTX = None
SETTINGS = None
#: Кортеж пар `(ключ меты, only_if_empty)` из `[protected].meta_keys`.
PROTECTED = ()
#: id цели → кортеж `Waiting`; id собственной ленты ожидания → `Waiting`.
WAITS = ConcurrentDict('basic_tools.waits')
WAITERS = ConcurrentDict('basic_tools.waiters')
SUBSCRIPTIONS = ()
REQUEST_HANDLERS = ()


def reset():
    global CTX, SETTINGS, PROTECTED, WAITS, WAITERS, SUBSCRIPTIONS, REQUEST_HANDLERS
    CTX = None
    SETTINGS = None
    PROTECTED = ()
    WAITS = ConcurrentDict('basic_tools.waits')
    WAITERS = ConcurrentDict('basic_tools.waiters')
    SUBSCRIPTIONS = ()
    REQUEST_HANDLERS = ()
