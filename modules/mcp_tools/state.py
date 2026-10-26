# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля MCP — только то, чего в сущностях ядра нет (арх §4: кухни для снимка нет): контекст, настройки,
реестр адаптеров конфигов, менеджер серверов (живые процессы и сессии — свойства процесса, рестарт не переживают)
и подписки."""

CTX = None
SETTINGS = None
ADAPTERS = ()
MANAGER = None
SUBSCRIPTIONS = ()


def reset():
    global CTX, SETTINGS, ADAPTERS, MANAGER, SUBSCRIPTIONS
    CTX = None
    SETTINGS = None
    ADAPTERS = ()
    MANAGER = None
    SUBSCRIPTIONS = ()
