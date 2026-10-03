# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль зовёт либу ядра напрямую — мимо двери `kernel_*_atomic` (арх 040 §6.3)."""
from kernel.lib.repetition import find_repetition  # НАРУШЕНИЕ
import kernel.lib.callables as callables  # НАРУШЕНИЕ


def loops(sequence):
    return find_repetition(sequence), callables
