# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Оповещение ядра с кодом — единственный способ сказать вслух."""


def report_non_atomic(ctx, text):
    return ctx.kernel_notify_atomic('module_report', text)
