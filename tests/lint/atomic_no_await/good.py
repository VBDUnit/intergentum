# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Под локом — только снимок; ожидание живёт в асинхронной функции."""
from kernel.lock import atomic_operation


@atomic_operation('kernel_add_message_atomic')
def kernel_add_message_atomic(feed):
    return feed.snapshot()


async def kernel_wait_ready_async(feed):
    return await feed.ready()
