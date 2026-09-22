# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Префикс ядра в модуле: функцию не отличить от функции микроядра."""


def kernel_send_message_atomic(ctx):  # НАРУШЕНИЕ
    return None
