# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Постфикс события совпадает с классом функции, которая его эмитит."""
from kernel.lock import atomic_operation


@atomic_operation('kernel_add_message_atomic')
def kernel_add_message_atomic(ctx):
    ctx.kernel_emit_atomic('after_kernel_add_message_atomic')
    return None


async def kernel_load_snapshot_async(ctx):
    ctx.kernel_emit_async('snapshot_loaded_non_atomic')
    return None
