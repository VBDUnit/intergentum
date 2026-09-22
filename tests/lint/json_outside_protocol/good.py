# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Внутри — 078; JSON живёт только на границе с чужой стороной."""
from kernel.lib.serialization_078 import serialize


def save_state_non_atomic(state):
    return serialize(state)
