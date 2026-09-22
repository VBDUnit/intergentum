# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ожидание под локом ядра: мир стоит, пока мы ждём.

Такое пишется единственным способом — рукописным `async def` с постфиксом атомарной (в синхронном `def`
`await` невозможен синтаксически). Именно эту лазейку ядро закрывает рантайм-сторожем, а линтер — здесь.
"""
from kernel.lock import atomic_operation


@atomic_operation('kernel_add_message_atomic')
async def kernel_add_message_atomic(feed):
    value = await feed.ready()  # НАРУШЕНИЕ
    return value
