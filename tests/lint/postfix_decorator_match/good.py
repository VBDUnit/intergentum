# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Лок берёт декоратор, а не руки."""
from kernel.lock import atomic_operation, long_atomic_operation


@atomic_operation('kernel_touch_feed_atomic')
def kernel_touch_feed_atomic():
    return None


@long_atomic_operation('kernel_set_snapshot_long_atomic')
def kernel_set_snapshot_long_atomic():
    return None
