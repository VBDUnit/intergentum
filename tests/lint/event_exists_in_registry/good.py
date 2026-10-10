# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Имена взяты из глоссария: смысловое событие и производное от существующей операции ядра."""
from kernel.lock import atomic_operation


@atomic_operation('kernel_add_message_atomic')
def kernel_add_message_atomic(ctx):
    ctx.kernel_emit_atomic('after_kernel_add_message_atomic')
    return None


def subscribe_non_atomic(ctx, handler):
    ctx.kernel_subscribe_atomic('frame_released_non_atomic', handler)
    return None
