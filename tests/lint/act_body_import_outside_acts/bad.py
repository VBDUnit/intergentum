# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тело встроенного акта импортируется мимо менеджера актов — вызов тела напрямую, без конвейера."""
from kernel.acts.builtin.sys import time_now  # НАРУШЕНИЕ
import kernel.acts.builtin.fs as fs_bodies  # НАРУШЕНИЕ


def now():
    return time_now(), fs_bodies
