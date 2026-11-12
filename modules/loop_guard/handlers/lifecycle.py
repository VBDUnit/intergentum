# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Жизненный цикл надзора: удаление агента (его память и инцидент), загрузка снимка (новая жизнь мира: задачи прошлой
не пишут, память и инциденты — с нуля, лениво; арх §4), смена настроек на ходу."""
from modules.loop_guard import schema, state


def on_activity_deleting(payload):
    activity_id = payload.activity_id
    state.MEMORY.try_remove(activity_id)
    state.INCIDENTS.try_remove(activity_id)
    state.OVERBUDGET.try_remove(activity_id)
    return None


def on_snapshot_loading(payload):
    state.EPOCH.increment()
    state.MEMORY.clear()
    state.INCIDENTS.clear()
    state.OVERBUDGET.clear()
    return None


def on_settings_changed(payload):
    if payload.module != 'loop_guard':
        return None
    settings = payload.validated(schema.LoopGuardSettings)
    if settings.policies.default in state.POLICIES:
        state.CTX.kernel_accept_module_settings_atomic(payload.values)
        state.SETTINGS = settings
    return None
