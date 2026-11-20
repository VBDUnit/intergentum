# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля gui — только то, чего в сущностях ядра нет (арх gui §4, §16): контекст, настройки, имена своих
регистраций, живые серверы исполнений `launch_gui`, словарь автотокенов, память связей (ожидания и кеш смысла тулов —
восстановимы наблюдением). Реестр просмотрщиков придёт со своим шагом; в снимок из этого едет только реестр просмотрщиков (`get_i_state`), а конфиг
исполнения — I-состоянием тула (`snapshot.py`)."""
from sync.async_floor import AsyncManualResetEvent
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict

CTX = None
SETTINGS = None
#: Имена своих актов и тулов — `unload` снимает их в обратном порядке.
ACTS = ()
TOOLS = ()
#: Живые серверы: id GUI-активности → `GuiServer` (восстановимо рестартом обвязки — в снимок не едет).
SERVERS = ConcurrentDict(name='gui-servers')
#: Порт → сервер, который его держит (рестарт после вливания ждёт, пока прежний погаснет).
PORTS = ConcurrentDict(name='gui-ports')
#: Вклады модулей из `.gui` (неизменяемый `Contributions`; пересборка подменяет целиком). `None` — скана ещё не было.
CONTRIBUTIONS = None
#: Скан `.gui` закончен (удачно или нет): права модулей из `.gui/rights` GUI-активность берёт только после него —
#: `launch_gui` при старте системы поднимается параллельно скану и иначе выдал бы себе права без них.
SCANNED = AsyncManualResetEvent(name='gui-contributions-scanned')
#: Свои публичные функции и подписки — `unload` снимает их в обратном порядке.
FUNCTIONS = ()
SUBSCRIPTIONS = ()
#: Подписки у модулей с палитрами: пары (модуль, обработчик) — для отписки в `unload`.
PALETTE_SUBSCRIPTIONS = ()
SETTINGS_CATALOG_SUBSCRIPTIONS = ()
#: Словарь автотокенов (`data/token_words.txt`) — данные поставки, читаются один раз.
TOKEN_WORDS = None
#: Память связей (`handlers/links.LinkWatch`): текущие ожидания, письма без адресата в аргументах, кеш смысла тулов.
LINKS = None
#: Подписка на «права изменились» у модуля ролей (id подписки) — для отписки в `unload`.
GRANTS_SUBSCRIPTION = None
#: Реестр просмотрщиков (`public/viewers.py`): id → `Viewer`; тип контента → id. Едет в снимок.
VIEWERS = ConcurrentDict(name='gui-viewers')
VIEWER_TYPES = ConcurrentDict(name='gui-viewer-types')
#: Журнал действий человека в окне (`journal.py`): сквозной номер → запись; кольцо последних `[journal].keep`.
#: Едет в снимок — трасса видит, какие пункты меню жал человек (письмо сессии модулей 02.11).
JOURNAL = ConcurrentDict(name='gui-journal')
JOURNAL_SEQ = Atomic(0)
#: Ждущие ответа человека тела `ask_user`: id своей активности → ждун (будит синхронный обработчик «сообщение
#: добавлено»). Восстановимо: тело после вливания снимка встаёт заново.
ASK_WAITERS = ConcurrentDict(name='gui-ask-waiters')
#: Пересадка окна на GUI записи другого запуска (`handlers/reseat.py`): живые серверы на начало вливания (порт →
#: конфиг) и места после него (id GUI-активности → живой конфиг; тело берёт своё один раз). Не едет в снимок.
RESEAT_LIVE = Atomic({})
SEATS = ConcurrentDict(name='gui-seats')
#: Утверждение `user_confirmed` (`assertions/user_confirmed.py`): id проверяемой инструментальной активности → ожидание
#: ответа человека (`Pending`: дочерний `ask_user`, исход). Исход живёт, пока жива проверяемая, — второй узел той же
#: проверки получает тот же ответ. Не едет в снимок: после вливания очищается, ответ берётся у воскрешённого `ask_user`.
ASSERTIONS = ()
CONFIRMS = ConcurrentDict(name='gui-confirms')


def reset():
    global CTX, SETTINGS, ACTS, TOOLS, SERVERS, PORTS, TOKEN_WORDS, CONTRIBUTIONS, FUNCTIONS, SUBSCRIPTIONS, PALETTE_SUBSCRIPTIONS
    global SETTINGS_CATALOG_SUBSCRIPTIONS
    global LINKS, GRANTS_SUBSCRIPTION, VIEWERS, VIEWER_TYPES, SCANNED, ASK_WAITERS, JOURNAL, JOURNAL_SEQ
    global RESEAT_LIVE, SEATS, ASSERTIONS, CONFIRMS
    CTX = None
    SETTINGS = None
    ACTS = ()
    TOOLS = ()
    SERVERS = ConcurrentDict(name='gui-servers')
    PORTS = ConcurrentDict(name='gui-ports')
    TOKEN_WORDS = None
    CONTRIBUTIONS = None
    SCANNED = AsyncManualResetEvent(name='gui-contributions-scanned')
    FUNCTIONS = ()
    SUBSCRIPTIONS = ()
    PALETTE_SUBSCRIPTIONS = ()
    SETTINGS_CATALOG_SUBSCRIPTIONS = ()
    LINKS = None
    GRANTS_SUBSCRIPTION = None
    VIEWERS = ConcurrentDict(name='gui-viewers')
    VIEWER_TYPES = ConcurrentDict(name='gui-viewer-types')
    ASK_WAITERS = ConcurrentDict(name='gui-ask-waiters')
    JOURNAL = ConcurrentDict(name='gui-journal')
    JOURNAL_SEQ = Atomic(0)
    RESEAT_LIVE = Atomic({})
    SEATS = ConcurrentDict(name='gui-seats')
    ASSERTIONS = ()
    CONFIRMS = ConcurrentDict(name='gui-confirms')
