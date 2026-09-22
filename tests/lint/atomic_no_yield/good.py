# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Наружу — снимок, а не ленивый обход живой коллекции."""
from kernel.lock import atomic_operation


@atomic_operation('kernel_iter_messages_atomic')
def kernel_iter_messages_atomic(feed):
    return tuple(feed.items)
