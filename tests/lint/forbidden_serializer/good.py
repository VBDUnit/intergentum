# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сериализация одна — своя, бинарная; байты живут байтами."""
from kernel.lib.serialization_078 import serialize


def save_state_non_atomic(state):
    return serialize(state)
