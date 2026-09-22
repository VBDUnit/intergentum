# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вместо callable — декларативный предикат данными."""
from kernel.lock import atomic_operation


@atomic_operation('kernel_select_messages_atomic')
def kernel_select_messages_atomic(feed, kind):
    return [m for m in feed.items if m.kind == kind]
