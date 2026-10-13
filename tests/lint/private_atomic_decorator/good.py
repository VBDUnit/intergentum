# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Приватные атомарные — с декоратором своего класса; прочие классы декоратора не требуют."""
from kernel.atomic import atomic_operation, long_atomic_operation


class Manager:
    @atomic_operation('demo.touch')
    def _touch_registry_atomic(self):
        return None

    @long_atomic_operation('demo.drain', 19.92)
    def _drain_world_long_atomic(self):
        return None

    def _read_feed_non_atomic(self):
        return None

    async def _wait_async(self):
        return None

    def __atomic__(self):
        return None
