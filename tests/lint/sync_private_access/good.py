# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Коллекция слоя — только публичными методами; свои поля с теми же именами — не чужие."""
from sync.collections_concurrent import ConcurrentDict


class Store:
    def __init__(self):
        self._store = ConcurrentDict('store')
        self._items = {}
        self._lock = None

    def bump(self, key):
        self._store.add_or_update(key, lambda: 1, lambda old: old + 1)
        return self._items, self._lock
