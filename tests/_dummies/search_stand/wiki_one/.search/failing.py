# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Провайдер стенда, которому отвечает мир отказом: страницы нет — `ConnectionRefusedError` акта.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""


async def search(ctx, query):
    await ctx.run_act_async('net.http_client.request', 'GET', 'https://nowhere.local/', {})
    return []
