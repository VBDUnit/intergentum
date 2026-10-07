# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчик «все модули загружены»."""
from modules.leaky import state


def on_all_loaded(payload):
    state.SEEN.append(tuple(payload.modules))
    return None
