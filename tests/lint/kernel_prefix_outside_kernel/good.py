# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль зовёт ядро через ctx, а свои функции называет своими именами."""


def send_message(ctx, text):
    return ctx.kernel_add_message_atomic(text)
