# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`BlockingQueue` — ожидающая очередь поточного этажа (арх 006 §5 «Очереди ожидающие»; навык §5.5).

`dequeue(sanity, quantum)` вместо голого `get`: ожидание элемента — сигнальная операция по Правилу 3.
`enqueue` не блокирует (очередь неограниченная). Сделана на `deque` + `Condition` руками, а не поверх
`queue.Queue`: снимок содержимого через внутренности stdlib — протечка, своя очередь — три поля.
"""
import collections
import threading

from sync.base import WaitablePrimitive, validate_sanity
from sync.locks import _wait_condition
from sync.mutable import MutableObject


class BlockingQueue(WaitablePrimitive, MutableObject):
    kind = 'BlockingQueue'

    def __init__(self, name=None, *, spin=None, quantum=None):
        WaitablePrimitive.__init__(self, name, spin=spin, quantum=quantum)
        MutableObject.__init__(self)
        self._condition = threading.Condition(threading.Lock())
        self._items = collections.deque()

    def enqueue(self, item):
        with self._condition:
            self._items.append(item)
            self.notify_change()
            self._condition.notify(1)

    def _dequeue_once(self, timeout, box):
        with self._condition:
            if _wait_condition(self._condition, lambda: bool(self._items), timeout):
                box.append(self._items.popleft())
                self.notify_change()
                return True
            return False

    def dequeue(self, sanity, quantum=None):
        """Дождаться элемента по Правилу 3 и вернуть его."""
        validate_sanity(sanity)
        box = []
        if not self._dequeue_once(0, box):
            self._wait(sanity, quantum, lambda t: self._dequeue_once(t, box), what='ожидание элемента')
        return box[0]

    def try_dequeue(self):
        """`(True, элемент)` или `(False, None)` — без ожидания."""
        box = []
        if self._dequeue_once(0, box):
            return True, box[0]
        return False, None

    def drain(self):
        """Забрать всё накопленное кортежем в порядке постановки и опустошить очередь под условием — одним захватом."""
        with self._condition:
            if not self._items:
                return ()
            out = tuple(self._items)
            self._items.clear()
            self.notify_change()
            return out

    def size(self):
        with self._condition:
            return len(self._items)

    def snapshot(self):
        with self._condition:
            return tuple(self._items)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['size'] = self.size()
        return snapshot
