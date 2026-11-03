# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Провайдер стенда, отказывающий с понятной причиной.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""


async def search(ctx, query):
    raise ctx.refused('daily quota is over')
