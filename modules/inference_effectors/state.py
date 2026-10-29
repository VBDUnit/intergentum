# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля (арх §4, §9.3): контекст, настройки, банки переспросов, реестр ждущих вызовов, кандидаты в
сироты после загрузки снимка, подписки. Между вызовами модуль ничего не хранит — в кадр снимка не едет."""

CTX = None
SETTINGS = None
#: Банки переспросов: язык → {ключ → шаблон}.
BANKS = None
#: Ждущие вызовы: id агента (текст) → `Waiter`.
WAITERS = None
#: Комнаты, влитые из снимка: id (текст) → id.
RESTORED_ROOMS = None
#: Подписки на события ядра.
SUBSCRIPTIONS = ()
#: Подписки на публичные события инференса: (имя функции отписки, id).
INFERENCE_SUBSCRIPTIONS = ()
#: Зарегистрированные эффекторы — имена.
EFFECTORS = ()


def reset():
    global CTX, SETTINGS, BANKS, WAITERS, RESTORED_ROOMS, SUBSCRIPTIONS, INFERENCE_SUBSCRIPTIONS, EFFECTORS
    from sync.collections_rw import ReadWriteDict
    CTX = None
    SETTINGS = None
    BANKS = None
    WAITERS = ReadWriteDict('inference_effectors.waiters')
    RESTORED_ROOMS = ReadWriteDict('inference_effectors.restored_rooms')
    SUBSCRIPTIONS = ()
    INFERENCE_SUBSCRIPTIONS = ()
    EFFECTORS = ()
