# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Коллекция слоя как голый словарь: приватные поля снаружи слоя."""
from sync.collections_concurrent import ConcurrentDict


class Store:
    def __init__(self):
        self._store = ConcurrentDict('store')
        self._lock = None

    def bump(self, key):
        with self._store._held():  # НАРУШЕНИЕ
            self._store._items[key] = self._store._items.get(key, 0) + 1  # НАРУШЕНИЕ

    def peek(self, store):
        return store._lock  # НАРУШЕНИЕ
