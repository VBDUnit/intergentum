# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля поиска — только то, чего в сущностях ядра нет (арх §4: снапшот-контракт None — провайдеры без
состояния, перечень восстанавливается из файлов): контекст, настройки, перечень провайдеров, признак «перечень
собран» и имена собственных регистраций для снятия в `unload`.

Перечень провайдеров — неизменяемый кортеж записей, который скан подменяет ЦЕЛИКОМ одной записью ссылки (читатель
берёт ссылку один раз и работает со снимком); разделяемой изменяемой коллекции у модуля нет."""
from sync.async_floor import AsyncManualResetEvent

CTX = None
SETTINGS = None
#: Перечень провайдеров: кортеж `registry.ProviderEntry`, порядок — `providers/` модуля, затем `.search/` модулей в
#: порядке загрузки, файлы по алфавиту. Пуст, пока скан по «все модули загружены» не прошёл.
PROVIDERS = ()
#: Взводится, когда скан закончен (удачно или нет): поиск, пришедший раньше, ждёт его по секундомеру.
READY = None
#: Имена собственных регистраций — снимаются в `unload` в обратном порядке.
PUBLIC_FUNCTIONS = ()
TOOLS = ()
SUBSCRIPTIONS = ()


def reset():
    global CTX, SETTINGS, PROVIDERS, READY, PUBLIC_FUNCTIONS, TOOLS, SUBSCRIPTIONS
    CTX = None
    SETTINGS = None
    PROVIDERS = ()
    READY = AsyncManualResetEvent('search.providers_ready')
    PUBLIC_FUNCTIONS = ()
    TOOLS = ()
    SUBSCRIPTIONS = ()


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив — ждать ещё осмысленно."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
