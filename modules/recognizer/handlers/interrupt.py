# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчики прерывания тула чужим сообщением (канон v26.100; арх модуля §16): удаление активности вычёркивает
записи, рождение влитой инструментальной активности — в пересборку, вливание снимка — записи прошлого мира прочь,
«снимок загружен» — пересборка задачей. Логика — `launch/interrupt.py`.

Цепочка событий: обработчики правят только словари модуля; задача пересборки событий не рождает — колец нет."""
from modules.recognizer import state
from modules.recognizer.launch.interrupt import REBUILD_TASK, rebuild_async, wants, without


def on_activity_deleting(payload):
    """Удаление активности: вызвавшая — все её записи; инструментальная — её запись."""
    gone = payload.activity_id
    state.INTERRUPTS.try_remove(gone)
    state.INTERRUPT_RESTORED.try_remove(gone)
    for caller_id, records in state.INTERRUPTS.snapshot():
        stale = tuple(record for record in records if record[1] == gone)
        if stale:
            state.INTERRUPTS.update_or_remove(caller_id, lambda found, current, stale=stale: without(current, stale))
    return None


def on_tool_created(payload):
    """Рождение инструментальной активности: влитая из снимка — в пересборку по «снимок загружен»."""
    if payload.restored and payload.activity_id is not None and wants(state.CTX, getattr(payload.params, 'tool_name',
                                                                                          None)):
        state.INTERRUPT_RESTORED.set(payload.activity_id, True)
    return None


def on_snapshot_loading(payload):
    """Записи прошлого мира не переживают вливание: слоты и активности — из нового."""
    state.INTERRUPTS.clear()
    state.INTERRUPT_RESTORED.clear()
    return None


def on_snapshot_loaded(payload):
    state.CTX.kernel_spawn_task_non_atomic(rebuild_async, state.CTX, name=REBUILD_TASK)
    return None
