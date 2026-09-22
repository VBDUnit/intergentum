# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Имя события из головы: подписка не сработает никогда и молча."""
from kernel.lock import atomic_operation


@atomic_operation('kernel_add_message_atomic')
def kernel_add_message_atomic(ctx):
    ctx.kernel_emit_atomic('message_was_added_atomic')  # НАРУШЕНИЕ
    return None


def subscribe_non_atomic(ctx, handler):
    ctx.kernel_subscribe_atomic('snapshot_finished_non_atomic', handler)  # НАРУШЕНИЕ
    return None
