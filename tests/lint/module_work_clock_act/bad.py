# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль читает рабочие часы актом: сроки мира меряет секундомер ядра, акт тут — всегда ошибка."""
from kernel.acts.names import WORK_CLOCK_ACT_NAME

from modules.demo import state


def work_seconds():
    return state.CTX.kernel_get_act_atomic(WORK_CLOCK_ACT_NAME).run().value  # НАРУШЕНИЕ


def work_seconds_by_literal(ctx):
    return ctx.kernel_get_act_atomic('sys.time.work').run().value  # НАРУШЕНИЕ


async def progress(ctx, started):
    found = ctx.kernel_find_acts_atomic('sys.time.*')
    return found, started
