# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Провайдер стенда: «поиск по вики» без сети — пункты из текста запроса; запрос «thumbs» даёт пункт с миниатюрой
2000 байт (проверка потолка превью), «many» — 80 пунктов (проверка потолка числа).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
DESCRIPTION = 'stand wiki one'


async def search(ctx, query):
    text = query.text()
    count = 80 if text == 'many' else 3
    items = []
    for number in range(1, count + 1):
        chunks = [ctx.text_chunk(f'{text} page {number}'), ctx.text_chunk(f'about {text}, part {number}')]
        if text == 'thumbs':
            chunks.append(ctx.binary_chunk(b'\x89PNG' + b'0' * 1996, type_hint='image/png', extension='png'))
        items.append(ctx.item(f'https://wiki-one.local/{number}', chunks, rank=number, extra={'origin': ctx.name}))
    return items
