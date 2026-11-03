# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Провайдер стенда, принимающий только картинки png (поиск по картинке).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
accepts = ('image/png',)


async def search(ctx, query):
    return [ctx.item('https://pictures.local/1', [ctx.text_chunk('a picture')], rank=1)]
