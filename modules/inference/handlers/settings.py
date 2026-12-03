# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Применяемые сразу настройки модуля."""
from modules.inference import state


def on_settings_changed(payload):
    if payload.module != 'inference':
        return
    if any(key == 'providers' or key.startswith('providers.') for key in payload.changed):
        state.PROVIDERS.configuration_changed(payload.values.get('providers', {}))
    if payload.secret_status:
        state.PROVIDERS.update_status(payload.secret_status)
    accepted = {}
    if 'use_wysiwyg' in payload.changed:
        rich = payload.values.get('use_wysiwyg', True)
        if type(rich) is bool:
            accepted['use_wysiwyg'] = rich
    if 'default_provider' in payload.changed:
        name = payload.values.get('default_provider', '')
        if isinstance(name, str):
            accepted['default_provider'] = name
    if not accepted:
        return
    ctx = state.CTX
    values = ctx.kernel_get_module_settings_atomic()
    values.update(accepted)
    ctx.kernel_accept_module_settings_atomic(values)
    if 'use_wysiwyg' in accepted:
        state.SETTINGS.use_wysiwyg = accepted['use_wysiwyg']
    if 'default_provider' in accepted:
        state.SETTINGS.default_provider = accepted['default_provider']
        state.PROVIDERS.choose(accepted['default_provider'])
