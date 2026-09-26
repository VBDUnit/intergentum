# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Крючки менеджера для тел актов `global.var.*` — журнал изменений и происшествий (кладётся в карантин ядра).

Тела событий не рождают (арх 041 §7) и ядра не видят: после отпуска замков они дописывают запись в журнал и
будят сток. Сток — задача менеджера: событие `global_var_changed_non_atomic` и зеркалирование (каталог событий,
строка 12: «тело задачи после акта»). Журнал — неблокирующая очередь слоя; будильник — побудка таймера стока
(потокобезопасна: из чужого потока — `call_soon_threadsafe`).
"""
import dataclasses

from sync.collections_concurrent import ConcurrentQueue


@dataclasses.dataclass(frozen=True, slots=True)
class GlobalRead:
    act: str
    names: tuple
    initiator: str


@dataclasses.dataclass(frozen=True, slots=True)
class GlobalChange:
    name: str
    value: object
    deleted: bool
    initiator: str
    previous: object = None
    has_previous: bool = False


class GlobalsHooks:
    """Журнал изменений и происшествий + будильник стока; `want_previous` — нужна ли старая величина в событии."""

    __slots__ = ('_changes', '_reads', '_incidents', '_wake', 'want_previous', 'want_reads')

    def __init__(self, wake, want_previous=False, want_reads=False):
        self._changes = ConcurrentQueue('globals.changes')
        self._reads = ConcurrentQueue('globals.reads')
        self._incidents = ConcurrentQueue('globals.incidents')
        self._wake = wake
        self.want_previous = want_previous
        self.want_reads = want_reads

    def note_read(self, act, names, initiator):
        self._reads.enqueue(GlobalRead(act, tuple(names), initiator))
        self._wake()

    def drain_reads(self):
        return self._drain(self._reads)

    def note_change(self, name, value, deleted, initiator, previous=None, has_previous=False):
        self._changes.enqueue(GlobalChange(name, value, deleted, initiator, previous, has_previous))
        self._wake()

    def note_incident(self, code, text):
        self._incidents.enqueue((code, text))
        self._wake()

    @staticmethod
    def _drain(queue):
        out = []
        while True:
            found, item = queue.try_dequeue()
            if not found:
                return out
            out.append(item)

    def drain_changes(self):
        return self._drain(self._changes)

    def drain_incidents(self):
        return self._drain(self._incidents)

    def pending(self):
        return self._changes.size() + self._reads.size() + self._incidents.size()
