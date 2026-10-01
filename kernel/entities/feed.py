# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`Feed` — лента активности, приватный тип ядра (арх 040 §3.0; навык `data-units` §7).

Пара структур под одной крышей: `ReadWriteList` сообщений (порядок) + `ReadWriteDict` id → сообщение
(O(1)-адресация). Согласованность пары не требует отдельного замка: мутации лент — только атомарными
операциями под `KernelLock` (обе структуры меняются вместе), собственные замки коллекций защищают чтения мимо
замка (видят либо до, либо после). Поколение ленты — `change_counter` (`MutableObjectWithSubscribers`):
сообщение подписано на ленту контейнерным ребром, лента — на активность.

Индекс занятых кастомных хвостов растёт и не убывает: приписка ` (2)` — навсегда, удаление соседа никого не
переименовывает (арх 005 «Коллизии хвостов»). Наружу лента не отдаётся ни в каком виде; итерации по ней нет.
"""
import dataclasses

from kernel.entities.base import MutableObjectWithSubscribers
from kernel.entities.identifiers import Identifier
from sync.collections_rw import ReadWriteDict, ReadWriteList, ReadWriteSet


class Feed(MutableObjectWithSubscribers):
    __slots__ = ('_order', '_by_id', '_tails', '_name')

    def __init__(self, name):
        MutableObjectWithSubscribers.__init__(self)
        self._name = name
        self._order = ReadWriteList(f'feed.order:{name}')
        self._by_id = ReadWriteDict(f'feed.by_id:{name}')
        self._tails = ReadWriteSet(f'feed.tails:{name}')

    def __iter__(self):
        raise TypeError(f'итерации по живой ленте «{self._name}» не существует: живая выборка или снимок')

    @property
    def name(self):
        return self._name

    # --- чтения (read-замки коллекций, без KernelLock) ---

    def length(self):
        return self._order.size()

    def messages(self):
        return self._order.snapshot()

    def try_get(self, message_id):
        return self._by_id.try_get(message_id)

    def try_get_at(self, index):
        """`(найдено, сообщение)` по позиции в ленте (отрицательная — с конца), без исключений."""
        return self._order.try_get(index)

    def contains(self, message_id):
        return self._by_id.contains(message_id)

    def index_of(self, message_id):
        """Позиция сообщения в ленте или `None`."""
        index = self._order.index_where(lambda message: message.id == message_id)
        return None if index < 0 else index

    def tail_taken(self, tail):
        return self._tails.contains(tail)

    # --- мутации (только под KernelLock, из менеджера активностей) ---

    def _insert(self, index, message):
        if index is None:
            self._order.append(message)
        else:
            self._order.insert(index, message)
        self._by_id.set(message.id, message)
        message.subscribe(self, container=True)
        self.notify_change()

    def _remove(self, message_id):
        found, message = self._by_id.try_remove(message_id)
        if not found:
            return None
        self._order.remove_first_where(lambda item: item.id == message_id)
        message.unsubscribe(self)
        self.notify_change()
        return message

    def _take_tail(self, tail):
        self._tails.add(tail)

    def debug_snapshot(self):
        return {'name': self._name, 'length': self._order.size(), 'tails': self._tails.size(),
                'change_counter': self.change_counter}


@dataclasses.dataclass(frozen=True, slots=True)
class FeedSnapshot:
    """Снимок ленты: снимки сообщений (постулат снимков), поколение ленты на момент, идентификатор активности."""

    activity_id: Identifier
    generation: int
    messages: tuple

    def as_tuple(self):
        return (self.activity_id, self.generation, tuple(message.as_tuple() for message in self.messages))
