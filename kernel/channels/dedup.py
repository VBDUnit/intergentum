# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Окно дедупа волн (040 §5а п.3–4; записка `design_process_rooms.md` §2): множество номеров волн, которые процесс
уже видел, — единственная защита рассылки от эха и петель. Только ОЗУ: в снимки не входит, это свойство живого
процесса (бутстрап §4). Номера забываются по числу (старейший первым) и по возрасту.

Замок — собственный, слоя `sync/`, без `KernelLock`: окно трогает поток читателя канала на пути пересылки, который
замок ядра не берёт по построению (записка §2: пересылка не ждёт цикл, держащий замок)."""
from kernel import system_acts
from sync.base import LEVEL_COLLECTION, LEVEL_KERNEL_LOCK, holders_alive_sanity
from sync.collections_rw import ReadWriteDict, ReadWriteQueue
from sync.locks import Lock

#: Уровень замка окна: внутри `KernelLock` (окно трогают и атомарные операции), снаружи коллекций слоя.
LEVEL_DEDUP = (LEVEL_KERNEL_LOCK + LEVEL_COLLECTION) // 2


class WaveDedupWindow:
    def __init__(self, size, age):
        self._size = size
        self._age = age
        self._seen = ReadWriteDict('channels.dedup.seen')
        self._order = ReadWriteQueue('channels.dedup.order')
        #: «Видел? — запомнить» неделимо: два читателя двух каналов с одной волной не пропустят её оба.
        self._lock = Lock('channels.dedup', level=LEVEL_DEDUP)
        self._sanity = holders_alive_sanity(self._lock)

    def _evict(self, now):
        while True:
            found, oldest = self._order.try_peek()
            if not found:
                return
            seen_at = self._seen.try_get(oldest)[1]
            if self._order.size() <= self._size and now - seen_at <= self._age:
                return
            self._order.try_dequeue()
            self._seen.try_remove(oldest)

    def remember(self, wave_id):
        """Атомарно «видел? — запомнить»: `True` — волна новая (запомнена), `False` — видели, тишина."""
        now = system_acts.monotonic()
        with self._lock.held(self._sanity):
            self._evict(now)
            if self._seen.contains(wave_id):
                return False
            self._seen.set(wave_id, now)
            self._order.enqueue(wave_id)
            self._evict(now)
            return True

    def contains(self, wave_id):
        now = system_acts.monotonic()
        with self._lock.held(self._sanity):
            self._evict(now)
            return self._seen.contains(wave_id)

    def size(self):
        now = system_acts.monotonic()
        with self._lock.held(self._sanity):
            self._evict(now)
            return self._order.size()
