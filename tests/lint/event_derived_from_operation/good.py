# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пара before_/after_ выведена из имени существующей мутирующей операции ядра."""


def subscribe_non_atomic(ctx, handler):
    ctx.kernel_subscribe_atomic('before_kernel_add_message_atomic', handler)
    ctx.kernel_subscribe_atomic('after_kernel_create_tool_activity_atomic', handler)
    return None
