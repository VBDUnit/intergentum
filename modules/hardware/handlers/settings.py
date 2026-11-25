# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Актуализация разрешённых полей."""
from modules.hardware import state
from modules.hardware.schema import HardwareSettings


def on_settings_changed(payload):
    if payload.module == 'hardware':
        settings = payload.validated(HardwareSettings)
        state.CTX.kernel_accept_module_settings_atomic(payload.values)
        state.SETTINGS = settings
