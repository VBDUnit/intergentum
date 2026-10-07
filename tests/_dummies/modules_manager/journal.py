# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Журнал порядка загрузки фикстур (для тестов порядка проходов)."""

LOADED = []


def record(name):
    LOADED.append(name)


def reset():
    LOADED.clear()
