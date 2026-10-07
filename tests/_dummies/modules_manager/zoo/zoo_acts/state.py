# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Состояние аккуратного модуля зоопарка: контекст, подписка, принятые импульсы."""

CTX = None
SUBSCRIPTION = None
PULSES = []
UNLOADED = False


def reset():
    PULSES.clear()
