# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля ролей — только то, чего в сущностях ядра нет (ТЗ 2.5 §2.1): контекст, настройки, учёт уже
предупреждённых битых файлов ролей, регистрации для снятия. Снимку из этого не нужно ничего: ролевые сообщения едут
лентами, роли — файлы на диске."""
from sync.atomic import Atomic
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
SUBSCRIPTIONS = ()
#: Эпоха мира: сдвигается на «загрузка снимка началась» — задача прошлой жизни (настройка корня комнаты) в новую ленту
#: не пишет (ленты заменены, id сообщений те же — урок навыка modules, заход 2.2).
EPOCH = Atomic(0)
#: Восстановленные при вливании корни агентов — кандидаты на доделку комнаты `create_agent_room` после загрузки.
RESTORED_ROOTS = ConcurrentDict()


def reset():
    global CTX, SETTINGS, WARNED, PUBLIC, ASSERTIONS, TOOLS, REQUEST_HANDLERS, SUBSCRIPTIONS, EPOCH, RESTORED_ROOTS
    CTX = None
    SETTINGS = None
    WARNED = ConcurrentDict()
    PUBLIC = ()
    ASSERTIONS = ()
    TOOLS = ()
    REQUEST_HANDLERS = ()
    SUBSCRIPTIONS = ()
    EPOCH = Atomic(EPOCH.get() + 1)
    RESTORED_ROOTS = ConcurrentDict()
