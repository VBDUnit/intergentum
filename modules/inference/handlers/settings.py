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
    if 'default_provider' not in payload.changed:
        return
    name = payload.values.get('default_provider', '')
    if not isinstance(name, str):
        return
    ctx = state.CTX
    values = ctx.kernel_get_module_settings_atomic()
    values['default_provider'] = name
    ctx.kernel_accept_module_settings_atomic(values)
    state.SETTINGS.default_provider = name
    state.PROVIDERS.choose(name)


async def activate_providers(payload):
    if payload.module == 'inference' and any(k == 'providers' or k.startswith('providers.') for k in payload.changed):
        state.PROVIDERS.activate_new()
