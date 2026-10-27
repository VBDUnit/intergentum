# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тяжёлая работа либы в процессе системы — в потоке слоя `sync` (навык tools §8 п.1: блокирующее от десятков
миллисекунд не исполняется на цикле событий). Ожидание — по Правилу 3: модуль жив — ждать осмысленно."""
from modules.images import state
from sync.threads import run_blocking


async def in_thread(function, *args):
    return await run_blocking(function, *args, sanity=state.alive)
