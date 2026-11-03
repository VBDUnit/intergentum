# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Изменения лент → будильник узла-программы (синхронно, только взвести событие: работу делает тело узла).

Добавление (письмо, слот под вызовом узла) и правка (заполнение слота) в ленте живого узла будят его тело; у прочих
активностей — выход первой строкой (поиск в словаре будильников)."""
from kernel.activities import added_messages, feed_changes
from modules.graphs import state

EMITS = ()


def on_message_added(payload):
    if state.NODES is None or state.NODES.is_empty_hint():
        return None
    for activity_id, _message in added_messages(payload):
        state.wake(activity_id)
    return None


def on_message_changed(payload):
    if state.NODES is None or state.NODES.is_empty_hint():
        return None
    for activity_id, _change in feed_changes(payload):
        state.wake(activity_id)
    return None
