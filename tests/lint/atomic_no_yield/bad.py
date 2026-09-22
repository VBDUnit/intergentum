# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генератор из атомарной: тело продолжится вне лока."""
from kernel.lock import atomic_operation


@atomic_operation('kernel_iter_messages_atomic')
def kernel_iter_messages_atomic(feed):
    for message in feed.items:
        yield message  # НАРУШЕНИЕ
