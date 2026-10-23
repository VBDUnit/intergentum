# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля gui — только то, чего в сущностях ядра нет (арх gui §4, §16): контекст, настройки, имена своих
регистраций, живые серверы исполнений `launch_gui`, словарь автотокенов. Реестр просмотрщиков, память ожиданий и кеш
смысла тулов придут с их шагами; в снимок из этого едет только реестр просмотрщиков (`get_i_state`), а конфиг
исполнения — I-состоянием тула (`snapshot.py`)."""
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
#: Свои публичные функции и подписки — `unload` снимает их в обратном порядке.
FUNCTIONS = ()
SUBSCRIPTIONS = ()
#: Подписки у модулей с палитрами: пары (модуль, обработчик) — для отписки в `unload`.
PALETTE_SUBSCRIPTIONS = ()
#: Словарь автотокенов (`data/token_words.txt`) — данные поставки, читаются один раз.
TOKEN_WORDS = None


def reset():
    global CTX, SETTINGS, ACTS, TOOLS, SERVERS, PORTS, TOKEN_WORDS, CONTRIBUTIONS, FUNCTIONS, SUBSCRIPTIONS, PALETTE_SUBSCRIPTIONS
    CTX = None
    SETTINGS = None
    ACTS = ()
    TOOLS = ()
    SERVERS = ConcurrentDict(name='gui-servers')
    PORTS = ConcurrentDict(name='gui-ports')
    TOKEN_WORDS = None
    CONTRIBUTIONS = None
    FUNCTIONS = ()
    SUBSCRIPTIONS = ()
    PALETTE_SUBSCRIPTIONS = ()
