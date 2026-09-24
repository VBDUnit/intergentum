# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Постфикс события не совпадает с классом эмита: событие «вне замка» через атомарный эмит — и наоборот."""
from kernel.lock import atomic_operation


@atomic_operation('kernel_add_message_atomic')
def kernel_add_message_atomic(ctx):
    ctx.kernel_emit_atomic('snapshot_taken_non_atomic')  # НАРУШЕНИЕ
    return None


def kernel_take_snapshot_non_atomic(ctx):
    ctx.kernel_emit_non_atomic('tool_activity_finished_atomic')  # НАРУШЕНИЕ
    return None
