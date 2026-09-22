# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чужая сериализация вместо своей бинарной."""
import pickle  # НАРУШЕНИЕ
import marshal  # НАРУШЕНИЕ


def save_state_non_atomic(state):
    return marshal.dumps(pickle.dumps(state))
