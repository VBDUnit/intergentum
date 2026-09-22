# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Скоуп написан в имени события — как класс в имени функции."""
from kernel.lock import atomic_operation


@atomic_operation('kernel_add_message_atomic')
def kernel_add_message_atomic(ctx):
    ctx.kernel_emit_atomic('after_kernel_add_message_atomic')
    return None
