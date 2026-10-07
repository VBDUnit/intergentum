# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчик собственного типа события модуля."""
from modules.zoo_acts import state


def on_pulse(payload):
    state.PULSES.append(payload.value)
    return None
