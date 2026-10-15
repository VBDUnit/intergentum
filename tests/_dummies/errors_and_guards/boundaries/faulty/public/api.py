# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции-поломки: одна зарегистрирована с перехватом ошибок, другая — без (по умолчанию)."""


def boom_caught():
    raise LookupError('ловимая поломка публичной функции')


def boom_free():
    raise LookupError('свободная поломка публичной функции')
