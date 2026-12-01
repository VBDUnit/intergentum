# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Применяемые сразу настройки модуля."""
from modules.inference import state
from modules.inference.handlers.lifecycle import DEFAULT_PROVIDER_GLOBAL


def on_settings_changed(payload):
    if payload.module != 'inference':
        return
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
            provider = state.PROVIDERS.get(name)
            if not name or (provider is not None and provider.usable):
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
        state.PROVIDERS.default = state.SETTINGS.default_provider.casefold()
        ctx.kernel_global_set_atomic(DEFAULT_PROVIDER_GLOBAL, state.PROVIDERS.default)
