# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сроки мира — секундомером ядра; момент для записи — стенными часами актом."""
from kernel.acts.names import WALL_CLOCK_ACT_NAME

from modules.demo import state


async def wait_for_child(ctx, event, timeout_sec):
    watch = ctx.kernel_create_stopwatch_atomic(timeout_sec)
    if await watch.wait_async(event):
        return 'done', watch.elapsed
    return 'timeout', watch.elapsed


def stamp():
    return state.CTX.kernel_get_act_atomic(WALL_CLOCK_ACT_NAME).run().value
