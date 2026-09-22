# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Под замком эмитится событие «вне замка» — и наоборот."""
from kernel.lock import atomic_operation


@atomic_operation('kernel_add_message_atomic')
def kernel_add_message_atomic(ctx):
    ctx.kernel_emit_atomic('snapshot_taken_non_atomic')  # НАРУШЕНИЕ
    return None


async def kernel_load_snapshot_async(ctx):
    ctx.kernel_emit_async('tool_activity_finished_atomic')  # НАРУШЕНИЕ
    return None
