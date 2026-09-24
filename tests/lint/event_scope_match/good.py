# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Постфикс события совпадает с классом эмита: атомарный эмит — событие под замком, неатомарный — вне."""
from kernel.lock import atomic_operation


@atomic_operation('kernel_add_message_atomic')
def kernel_add_message_atomic(ctx):
    ctx.kernel_emit_atomic('after_kernel_add_message_atomic')
    return None


def kernel_take_snapshot_non_atomic(ctx):
    ctx.kernel_emit_non_atomic('snapshot_taken_non_atomic')
    return None
