# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Доставка чтений продолжает подготовку под тем же замком; восстановление её обрывает.

Изменение слота → правка цели → обычный конвейер. Повтор отсекается снятой меткой
ожидания; собственные события — анти-эхом. Восстановленные чтения только индексируют
эмиттеров: на snapshot_loaded все планы закрываются до исполнения восстановленных тел.
"""
from kernel.activities import feed_changes
from modules.recognizer import state
from modules.recognizer.launch import paths


def on_feed_changed(payload):
    if state.CTX.kernel_is_snapshot_loading_atomic():
        return None
    for caller, change in feed_changes(payload):
        if change.message is not None:
            paths.answered(state.CTX, caller, change.message)
        else:
            paths.removed(state.CTX, caller, change.message_id)
    return None


def on_tool_created(payload):
    if not payload.restored or payload.activity_id is None:
        return None
    activity = state.CTX.kernel_find_activity_atomic(payload.activity_id)
    if activity is not None and activity.tool_name == paths.READ_TOOL and activity.emitter_id is not None:
        state.PATH_CALLERS.set(activity.emitter_id, True)
    return None


def on_snapshot_loading(payload):
    state.PATH_SECRETS.clear()
    return None


def on_snapshot_loaded(payload):
    paths.abort_all(state.CTX, 'paths.restored')
    return None


def on_activity_deleting(payload):
    state.PATH_CALLERS.try_remove(payload.activity_id)
    for identifier, (caller, _) in state.PATH_SECRETS.snapshot():
        if caller == payload.activity_id:
            state.PATH_SECRETS.try_remove(identifier)
    return None


def on_module_unloading(payload):
    if payload.module == 'recognizer':
        paths.abort_all(state.CTX, 'paths.unloaded')
    return None
