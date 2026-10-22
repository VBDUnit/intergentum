# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля ролей — только то, чего в сущностях ядра нет (ТЗ 2.5 §2.1): контекст, настройки, учёт уже
предупреждённых битых файлов ролей, регистрации для снятия. Снимку из этого не нужно ничего: ролевые сообщения едут
лентами, роли — файлы на диске."""
from sync.collections_concurrent import ConcurrentDict

CTX = None
SETTINGS = None
#: Битые файлы ролей, о которых оператор уже предупреждён: (путь, время изменения) → True. Поиск идёт при каждом
#: вызове, и без учёта одно и то же предупреждение сыпалось бы на каждый вызов (ТЗ §2.3).
WARNED = ConcurrentDict()
PUBLIC = ()
ASSERTIONS = ()
TOOLS = ()
REQUEST_HANDLERS = ()


def reset():
    global CTX, SETTINGS, WARNED, PUBLIC, ASSERTIONS, TOOLS, REQUEST_HANDLERS
    CTX = None
    SETTINGS = None
    WARNED = ConcurrentDict()
    PUBLIC = ()
    ASSERTIONS = ()
    TOOLS = ()
    REQUEST_HANDLERS = ()
