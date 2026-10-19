# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Срок мира руками по настоящим часам: подозрительно — на паузе мира он не встанет."""
from kernel.acts.names import CLOCK_ACT_NAME

from modules.demo import state


def clock():
    return state.CTX.kernel_get_act_atomic(CLOCK_ACT_NAME).run().value  # НАРУШЕНИЕ


def wall(ctx):
    return ctx.kernel_get_act_atomic('sys.time.now').run().value  # НАРУШЕНИЕ


async def wait_by_hand(event, timeout_sec, started):
    deadline = started + timeout_sec  # НАРУШЕНИЕ
    while True:
        if await event.try_wait_for(deadline - clock()):  # НАРУШЕНИЕ
            return True


async def progress(handle, timeout_sec):
    expires_at = clock() + timeout_sec  # НАРУШЕНИЕ
    return await handle.result_within_async(timeout_sec, clock), expires_at
