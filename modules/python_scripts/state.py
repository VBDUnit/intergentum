# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля запуска Python — только то, чего в сущностях ядра нет (арх §4: «кухни нет», в снимок не идёт
ничего): контекст, настройки, готовые варианты текстов, сведения о среде (интерпретатор, платформа, режим изоляции —
собираются при старте), каталог пакетов, последний отпечаток окружения, семафор числа одновременных запусков и имена
своих регистраций для снятия в `unload`.

Каталог и сведения о среде заменяются целиком одним присваиванием (читатели — тела тулов и резолвер описания — берут
ссылку один раз и работают с неизменяемым снимком)."""
from sync.atomic import Atomic

CTX = None
SETTINGS = None
#: Язык → ключ текста → кортеж готовых вариантов (готовятся в `init`, генератор из-под замка не зовётся).
TEXTS = {}
TEXT_INDEX = Atomic(0)
#: Сведения о среде (`runtime.Runtime`); `None` — интерпретатор не найден, тул не зарегистрирован.
RUNTIME = None
#: Каталог пакетов (`catalog.Catalog`, неизменяемый); `None` — ещё не собран (до «все модули загружены»).
CATALOG = None
#: Ручка задачи сборки каталога (задача модуля): отменяется и дожидается в подготовке к выгрузке, пока акты живы.
CATALOG_TASK = None
#: Модуль готовится к выгрузке: новая сборка каталога не начинается (её процесс некому было бы снять).
UNLOADING = False
#: Последний отпечаток окружения (`fingerprint.Fingerprint`) — с ним сравнивается следующий (арх II.5.3).
FINGERPRINT = None
#: Семафор числа одновременных запусков (`[pool].max_workers`): сверх потолка вызовы ждут очереди.
GATE = None
#: Папка системных шрифтов этой ОС (`fontgate.root_for`) либо `None` — для записи `system_fonts` списка исключений
#: из запрета ссылок (`[links]`, решение владельца 12.11); узнаётся в `init` атомарными актами.
FONT_ROOT = None
PUBLIC_FUNCTIONS = ()
TOOLS = ()
SUBSCRIPTIONS = ()


def reset():
    global CTX, SETTINGS, TEXTS, TEXT_INDEX, RUNTIME, CATALOG, CATALOG_TASK, UNLOADING, FINGERPRINT, GATE, FONT_ROOT, PUBLIC_FUNCTIONS, TOOLS, SUBSCRIPTIONS
    CTX = None
    SETTINGS = None
    TEXTS = {}
    TEXT_INDEX = Atomic(0)
    RUNTIME = None
    CATALOG = None
    CATALOG_TASK = None
    UNLOADING = False
    FINGERPRINT = None
    FONT_ROOT = None
    GATE = None
    PUBLIC_FUNCTIONS = ()
    TOOLS = ()
    SUBSCRIPTIONS = ()


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив — ждать ещё осмысленно."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
