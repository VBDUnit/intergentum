# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль зовёт утилиту ядра через дверь ядра — функцию `kernel_*_atomic` (арх 040 §6.3)."""


def loops(kernel, sequence):
    return kernel.kernel_find_repetition_atomic(sequence)
