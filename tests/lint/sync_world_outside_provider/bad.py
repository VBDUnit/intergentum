# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сведения о мире в слое примитивов — только через поставщика `World`; прямые вопросы к ОС — нарушение."""
import ctypes  # НАРУШЕНИЕ
import os
import time


def me():
    return os.getpid()  # НАРУШЕНИЕ


def now():
    return time.time()  # НАРУШЕНИЕ


def alive(pid):
    os.kill(pid, 0)  # НАРУШЕНИЕ
    with open(f'/proc/{pid}/stat', 'rb') as handle:  # НАРУШЕНИЕ
        return handle.read(), ctypes.c_int(0)
