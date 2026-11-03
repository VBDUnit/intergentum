# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Провайдер стенда: поиск без сети — два пункта из текста запроса.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
DESCRIPTION = 'stand search for universal_access'


async def search(ctx, query):
    text = query.text()
    return [ctx.item(f'https://found.example/{number}', [ctx.text_chunk(f'{text} result {number}'),
                                                          ctx.text_chunk(f'snippet about {text} {number}')],
                     rank=number)
            for number in (1, 2)]
