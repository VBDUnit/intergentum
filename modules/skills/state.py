# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля навыков — только то, чего в сущностях ядра нет (ТЗ 2.7 §1.1): контекст, настройки, каталог полок
(кеш: истина — папки `.skills` модулей на диске), разобранные файлы по отпечатку, учёт уже сделанных предупреждений,
наблюдатели полок, регистрации для снятия. Снимку из этого не нужно ничего: каталог пересобирается с диска, права и
методички едут лентами."""
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict
from sync.collections_rw import ReadWriteList

CTX = None
SETTINGS = None
#: Каталог (`shelf.catalog.Catalog`) — неизменяемый снимок полок; резолвер описаний и тулы читают его, за диском не ходят
#: (канон 060). Подменяется целиком после каждого скана.
CATALOG = None
#: Разобранные `SKILL.md`: путь → `(размер, время изменения, навык или причина отказа)` — неизменившийся не перечитывается.
PARSED = ConcurrentDict()
#: Предупреждения, уже сделанные оператору: ключ (код, путь, отпечаток) → True — раз на пару «путь, время изменения».
WARNED = ConcurrentDict()
#: Пересканирование (`handlers/watch.py`): 0 — не идёт, 1 — идёт, 2 — идёт и за время скана пришли изменения.
RESCAN = Atomic(0)
#: «Все модули загружены» пришло: полки — только загруженных модулей (сверка: не загрузившиеся уходят из каталога).
ALL_LOADED = Atomic(0)
WATCHERS = ()
PUBLIC = ()
TOOLS = ()
SUBSCRIPTIONS = ()
REQUEST_HANDLERS = ()
#: Подписчики публичного события «набор элементов палитры изменился» (`public/events.py`), по порядку подписки.
PALETTE_HANDLERS = ReadWriteList()


def reset():
    global CTX, SETTINGS, CATALOG, PARSED, WARNED, RESCAN, ALL_LOADED, WATCHERS, PUBLIC, TOOLS, SUBSCRIPTIONS
    global REQUEST_HANDLERS, PALETTE_HANDLERS
    CTX = None
    SETTINGS = None
    CATALOG = None
    PARSED = ConcurrentDict()
    WARNED = ConcurrentDict()
    RESCAN = Atomic(0)
    ALL_LOADED = Atomic(0)
    WATCHERS = ()
    PUBLIC = ()
    TOOLS = ()
    SUBSCRIPTIONS = ()
    REQUEST_HANDLERS = ()
    PALETTE_HANDLERS = ReadWriteList()
