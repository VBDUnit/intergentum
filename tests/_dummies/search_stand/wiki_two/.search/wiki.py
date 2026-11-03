# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Провайдер стенда с тем же именем, что у `wiki_one`: совпадение имён — адресация «модуль: имя».

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""


async def search(ctx, query):
    return [ctx.item('https://wiki-two.local/1', [ctx.text_chunk('two'), ctx.text_chunk(query.text())], rank=1)]
