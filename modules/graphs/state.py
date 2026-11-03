# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние модуля графов. Модуль не помнит, что создавал (арх §4): граф живёт сам — права и тексты в лентах.
`NODES` — будильники живых узлов-программ (id активности → событие): обработчик изменений лент будит узел, когда что-то
легло в его ленту. Это не состояние для снимка: воскрешённый узел заводит будильник заново."""
from sync.async_floor import AsyncManualResetEvent
from sync.collections_concurrent import ConcurrentDict

CTX = None
SETTINGS = None
TOOLS = ()
ASSERTIONS = ()
SUBSCRIPTIONS = ()
NODES = None


def reset():
    global CTX, SETTINGS, TOOLS, ASSERTIONS, SUBSCRIPTIONS, NODES
    CTX = None
    SETTINGS = None
    TOOLS = ()
    ASSERTIONS = ()
    SUBSCRIPTIONS = ()
    NODES = ConcurrentDict('graphs.nodes')


def wake_event(activity_id):
    """Будильник узла (заводится при первом обращении)."""
    return NODES.get_or_add(activity_id, lambda: AsyncManualResetEvent(name='graphs.node'))


def forget_node(activity_id):
    NODES.try_remove(activity_id)


def wake(activity_id):
    found, event = NODES.try_get(activity_id)
    if found:
        event.set()
