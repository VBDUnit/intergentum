# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Применяемые сразу настройки модуля."""
from modules.inference import state


def on_editor_settings_changed(payload):
    if payload.module != 'inference':
        return
    if payload.secret_status:
        state.PROVIDERS.update_status(payload.secret_status)
    if 'use_wysiwyg' not in payload.changed:
        return
    rich = payload.values.get('use_wysiwyg', True)
    if type(rich) is bool:
        ctx = state.CTX
        values = ctx.kernel_get_module_settings_atomic()
        values['use_wysiwyg'] = rich
        ctx.kernel_accept_module_settings_atomic(values)
        state.SETTINGS.use_wysiwyg = rich
