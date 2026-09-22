# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Функции протокола вне main.py: ядро их там не найдёт."""


def init(ctx):  # НАРУШЕНИЕ
    return None


def unload(ctx):  # НАРУШЕНИЕ
    return None
