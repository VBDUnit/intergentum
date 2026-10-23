# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля работы с файлами — только то, чего в сущностях ядра нет: контекст, настройки, разобранные
лентовые точки, реестр каталогов-алиасов чужих модулей (арх §8) и имена своих регистраций для снятия в `unload`.

Лент и файлов модуль у себя не держит: список лентовой точки — каждый раз сканирование ленты заново (словарей нет —
иначе «файл в списке есть, а не открывается»). Скоупы «только виртуальные носители» и «своя конфигурация точек» —
переменные контекста исполнения (переживают `await`, в потоки переезжают обёртками слоя `sync/`)."""
import contextvars

from sync.collections_rw import ReadWriteDict

CTX = None
SETTINGS = None
#: Платформа машины (`win32` / `linux` / `darwin`) — один раз в `init` актом `sys.platform`: Windows-правила путей.
PLATFORM = None
#: Лентовые точки: кортеж `FeedPointSettings` из настроек (арх §13); скоуп `feed_projection` подменяет на вызов.
POINTS = ()
#: Префикс алиаса → (модуль-постоялец, резолвер «виртуальный путь → реальный»), арх §8 «Реестр каталогов-алиасов».
ALIASES = None
#: Имена затенённых актов ядра — для расстенения в `unload`.
SHADOWED = ()
#: Имена своих актов и публичных функций.
ACTS = ()
PUBLIC_FUNCTIONS = ()

#: «Только виртуальные носители» (арх §8): `None` — запрета нет; `True` — любые виртуальные; имя диска — только он.
VIRTUAL_ONLY = contextvars.ContextVar('files_virtual_only', default=None)
#: Своя конфигурация лентовых точек на вызов (арх §13 `with feed_projection(config)`); `None` — из настроек.
PROJECTION = contextvars.ContextVar('files_feed_projection', default=None)


def reset():
    global CTX, SETTINGS, PLATFORM, POINTS, ALIASES, SHADOWED, ACTS, PUBLIC_FUNCTIONS
    CTX = None
    SETTINGS = None
    PLATFORM = None
    POINTS = ()
    ALIASES = ReadWriteDict('files.aliases')
    SHADOWED = ()
    ACTS = ()
    PUBLIC_FUNCTIONS = ()


def alive():
    """Предикат актуальности ожиданий модуля (Правило 3): контекст модуля жив — ждать ещё осмысленно."""
    ctx = CTX
    return ctx is not None and ctx.is_alive
