# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль пишет мету своими методами: владелец — из контекста действия."""


def mark(message):
    message.meta.set('semilocal', 'flag', 905)
