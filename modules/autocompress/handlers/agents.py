# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Перечень агентов (решение архитектора 29.10, вопрос 1): рождение агента и корневой комнаты — синхронные
обработчики «после» создания; влитые из снимка приходят теми же событиями с `restored=True`. Обработчик только
запоминает экземпляр; что это агент и жив ли он — проверяет тик (корневая бывает тулом, удалённая комната здесь корневой не
держит)."""
from kernel.snapshots.model import LOAD_REPLACE
from modules.autocompress import state

EMITS = ()


def _note(activity_id):
    if activity_id is not None and state.AGENTS is not None:
        activity = state.CTX.kernel_find_activity_atomic(activity_id)
        if activity is not None:
            state.AGENTS.set(activity_id.value, activity)


def on_agent_created(payload):
    _note(payload.activity_id)
    return None


def on_room_created(payload):
    _note(payload.root_activity_id)
    return None


def on_snapshot_loading(payload):
    """При замещении забываем кеш мира. При добавлении тик сверяет экземпляр и обновляет запись только при подмене."""
    if payload.mode == LOAD_REPLACE and state.CACHE is not None:
        state.CACHE.clear()
    return None
