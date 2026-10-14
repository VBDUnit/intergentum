# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Постфикс и декоратор разошлись."""
from kernel.lock import atomic_operation, long_atomic_operation


def kernel_touch_feed_atomic():  # НАРУШЕНИЕ
    return None


@atomic_operation('kernel_read_meta_non_atomic')
def kernel_read_meta_non_atomic():  # НАРУШЕНИЕ
    return None


class FeedManager:
    def kernel_touch_feed_atomic(self):  # НАРУШЕНИЕ
        return None

    @long_atomic_operation('feeds.read')
    def kernel_read_feed_atomic(self):  # НАРУШЕНИЕ
        return None
