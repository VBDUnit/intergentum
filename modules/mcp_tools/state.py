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
#: Ожидания ответов агентов запросов к модели: id агента → событие (будит синхронный обработчик правки меты).
SAMPLING_WAITS = None
#: Комнаты, влитые из снимка: id → идентификатор (по «снимок загружен» сносятся сироты запросов к модели).
RESTORED_ROOMS = None
#: Наблюдатели файлов конфигов (ресурсы модуля: закрываются при выгрузке и при смене списка).
WATCHERS = ()
#: Свои акты модуля (имена — для снятия в `unload`).
ACTS = ()
#: Идущие входы OAuth: имя сервера → поток входа (один на сервер).
OAUTH_FLOWS = None
#: Общее для входов OAuth: приёмник возврата (`'receiver'`), идущие обновления токенов (`('refresh', сервер)`).
OAUTH_SHARED = None


def reset():
    global CTX, SETTINGS, ADAPTERS, MANAGER, SUBSCRIPTIONS, SAMPLING_WAITS, RESTORED_ROOMS, WATCHERS, OAUTH_FLOWS, \
        OAUTH_SHARED, ACTS
    from sync.collections_rw import ReadWriteDict
    CTX = None
    SETTINGS = None
    ADAPTERS = ()
    MANAGER = None
    SUBSCRIPTIONS = ()
    SAMPLING_WAITS = ReadWriteDict('mcp_tools.sampling_waits')
    RESTORED_ROOMS = ReadWriteDict('mcp_tools.restored_rooms')
    WATCHERS = ()
    ACTS = ()
    OAUTH_FLOWS = ReadWriteDict('mcp_tools.oauth_flows')
    OAUTH_SHARED = ReadWriteDict('mcp_tools.oauth_shared')
