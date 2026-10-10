# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Журнал изменений мира для P-кадров (ТЗ 1.15 §1 п.3; записка `design_snapshots_and_world_lock.md` §5.2).

Один журнал на подсистему, много читателей (контекстов захвата) со своими курсорами. Две части:

- **входящая очередь** — неблокирующая `ConcurrentQueue` слоя: записи приходят из-под `KernelLock` (ленты,
  оповещения), из-под замка ключа меты (репортёр меты — самый внутренний замок, брать под ним другой нельзя), из тел
  актов (глобальные) и из задачи цикла (процессы); порядок постановки — порядок изменений;
- **нумерованная лента** — `deque` записей со сквозными номерами; её трогает только атомарная фаза захвата под
  `KernelLock` (`read_from`/`trim`/`drain`) — другого замка не нужно.

Вес записи оценивается без чтения тел; потолок — настройка `snapshot_journal_max_bytes`: переполнение обрезает ленту с
головы, курсоры ниже отрезанного теряют базу (`lost(cursor)`), об этом — оповещение менеджера. Без живых контекстов
журнал выключен: `append` — проверка одного флага и выход.
"""
import collections

from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentQueue

#: Виды записей журнала.
ENTRY_ACTIVITY_CREATED = 'activity_created'
ENTRY_ACTIVITY_REMOVED = 'activity_removed'
ENTRY_MESSAGE_ADDED = 'message_added'
ENTRY_MESSAGE_INSERTED = 'message_inserted'
ENTRY_MESSAGE_REMOVED = 'message_removed'
ENTRY_MESSAGE_CHANGED = 'message_changed'
ENTRY_META = 'meta'
ENTRY_GLOBAL = 'global'
ENTRY_NOTIFICATION = 'notification'
ENTRY_PROCESS_APPEARED = 'process_appeared'
ENTRY_PROCESS_DISAPPEARED = 'process_disappeared'
ENTRY_CHILD_FRAME = 'child_frame'

#: Снимок состояния журнала для диагностики и тестов.
JournalState = collections.namedtuple('JournalState', 'entries head floor weight overflows')


class Entry:
    """Запись ленты журнала: номер, вид, данные (живые объекты, не копии), оценка веса в байтах."""

    __slots__ = ('seq', 'kind', 'data', 'weight')

    def __init__(self, seq, kind, data, weight):
        self.seq = seq
        self.kind = kind
        self.data = data
        self.weight = weight

    def __repr__(self):
        return f'Entry({self.seq}, {self.kind})'


class ChangeJournal:
    """Журнал с курсорами читателей. `append` — из любого потока; остальное — под `KernelLock`."""

    __slots__ = ('_inbox', '_entries', '_seq', '_weight', '_floor', '_max_bytes', '_active', '_overflows',
                 '_on_overflow')

    def __init__(self, max_bytes, on_overflow=None):
        if type(max_bytes) is not int or max_bytes <= 0:
            raise ValueError(f'потолок журнала — положительное целое байт, получено {max_bytes!r}')
        self._inbox = ConcurrentQueue('snapshots.journal.inbox')
        self._entries = collections.deque()
        self._seq = 0            # номер последней занумерованной записи (голова)
        self._weight = 0
        self._floor = 0          # номер последней записи, отрезанной переполнением
        self._max_bytes = max_bytes
        self._active = Atomic(0)
        self._overflows = 0
        self._on_overflow = on_overflow

    # --- запись (любой поток) ---

    def activate(self, active):
        """Включить/выключить приём записей (есть ли живые контексты)."""
        self._active.set(1 if active else 0)

    @property
    def is_active(self):
        return self._active.get() == 1

    def append(self, kind, data, weight):
        if self._active.get() != 1:
            return
        self._inbox.enqueue((kind, data, weight))

    # --- чтение (под KernelLock) ---

    def drain(self):
        """Занумеровать накопленное; вернуть, было ли переполнение на этом шаге."""
        overflowed = False
        for kind, data, weight in self._inbox.drain():
            self._seq += 1
            self._entries.append(Entry(self._seq, kind, data, weight))
            self._weight += weight
        while self._weight > self._max_bytes and self._entries:
            dropped = self._entries.popleft()
            self._weight -= dropped.weight
            self._floor = dropped.seq
            overflowed = True
        if overflowed:
            self._overflows += 1
            if self._on_overflow is not None:
                self._on_overflow()
        return overflowed

    @property
    def head(self):
        """Номер последней занумерованной записи (после `drain`)."""
        return self._seq

    def lost(self, cursor):
        """Курсор ниже отрезанного переполнением: читателю не хватает записей — база потеряна."""
        return cursor < self._floor

    def read_from(self, cursor):
        """Записи с номерами больше курсора (лента после `drain`); потерянная база — ошибка читателя, не здесь."""
        if not self._entries or cursor >= self._seq:
            return ()
        first = self._entries[0].seq
        start = max(0, cursor - first + 1)
        if start == 0:
            return tuple(self._entries)
        out = []
        for index, entry in enumerate(self._entries):
            if index >= start:
                out.append(entry)
        return tuple(out)

    def trim(self, min_cursor):
        """Отрезать записи, прочитанные всеми (с номерами не больше самого отстающего курсора)."""
        entries = self._entries
        while entries and entries[0].seq <= min_cursor:
            self._weight -= entries.popleft().weight

    def clear(self):
        """Без живых контекстов: лента и входящие — в ноль (номера продолжаются)."""
        self._entries.clear()
        self._inbox.drain()
        self._weight = 0

    def state(self):
        return JournalState(len(self._entries) + self._inbox.size(), self._seq, self._floor, self._weight,
                            self._overflows)


__all__ = ['ChangeJournal', 'Entry', 'JournalState', 'ENTRY_ACTIVITY_CREATED', 'ENTRY_ACTIVITY_REMOVED',
           'ENTRY_MESSAGE_ADDED', 'ENTRY_MESSAGE_INSERTED', 'ENTRY_MESSAGE_REMOVED', 'ENTRY_MESSAGE_CHANGED',
           'ENTRY_META', 'ENTRY_GLOBAL', 'ENTRY_NOTIFICATION', 'ENTRY_PROCESS_APPEARED', 'ENTRY_PROCESS_DISAPPEARED',
           'ENTRY_CHILD_FRAME']
