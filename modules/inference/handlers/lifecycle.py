# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Жизненный цикл (арх §16; ТЗ 2.2 §2.3, вердикт И9): агент умирает — его задача генерации отменяется (поток
закроется `abort` в её `finally`, в мёртвую ленту она не пишет), замок снимается. Синхронный обработчик: только
отмена ручки и снятие записей. Банк метрик умирает с агентом (арх §16: чистка — мгновенно)."""
from modules.inference import state


def on_activity_deleting(payload):
    _found, entry = state.TASKS.try_remove(payload.activity_id)
    if entry is not None:
        entry[1].cancel()
    state.LOCKS.try_remove(payload.activity_id)
    state.BANKS.try_remove(payload.activity_id)
    return None
