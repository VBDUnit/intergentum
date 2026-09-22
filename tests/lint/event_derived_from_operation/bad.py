# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Производное событие от операции, которой в ядре нет."""


def subscribe_non_atomic(ctx, handler):
    ctx.kernel_subscribe_atomic('before_kernel_add_feed_atomic', handler)  # НАРУШЕНИЕ
    ctx.kernel_subscribe_atomic('after_kernel_rewind_world_long_atomic', handler)  # НАРУШЕНИЕ
    return None
