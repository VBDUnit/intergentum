# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Константный sanity — тот самый always_wait под другим именем."""
from sync.locks import Lock


def _alive():
    return True


class Holder:
    def __init__(self):
        self._lock = Lock('holder')

    def touch(self, pool):
        with self._lock.held(_alive):  # НАРУШЕНИЕ
            pass
        with self._lock.held(lambda: True):  # НАРУШЕНИЕ
            pass
        return pool.acquire(sanity=lambda: True)  # НАРУШЕНИЕ
