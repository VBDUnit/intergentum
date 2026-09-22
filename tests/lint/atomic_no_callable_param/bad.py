# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Под локом исполняется чужой код неизвестной длительности."""
from kernel.lock import atomic_operation


@atomic_operation('kernel_select_messages_atomic')
def kernel_select_messages_atomic(feed, predicate):
    return [m for m in feed.items if predicate(m)]  # НАРУШЕНИЕ
