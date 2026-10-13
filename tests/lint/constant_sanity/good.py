# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""sanity — минимум: держатели живы, объект не задиспосен."""
from sync.base import holders_alive_sanity
from sync.locks import Lock


class Holder:
    def __init__(self):
        self._lock = Lock('holder')
        self._closed = False

    def touch(self, pool):
        with self._lock.held(holders_alive_sanity(self._lock)):
            pass
        fallback = getattr(pool, 'is_alive', lambda: True)       # не sanity: умолчание атрибута
        return pool.acquire(sanity=lambda: not self._closed), fallback


def deadline_sanity(seconds, clock):
    """Фабрика sanity без постоянных веток."""
    stop_at = clock() + seconds
    return lambda: clock() < stop_at


def remember_sanity(default=lambda: True):  # не фабрика: умолчание параметра не возврат
    return default
