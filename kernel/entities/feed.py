# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`Feed` — лента активности, приватный тип ядра (арх 040 §3.0; навык `data-units` §7).

Пара структур под одной крышей: `ReadWriteList` сообщений (порядок) + `ReadWriteDict` id → сообщение
(O(1)-адресация). Согласованность пары не требует отдельного замка: мутации лент — только атомарными
операциями под `KernelLock` (обе структуры меняются вместе), собственные замки коллекций защищают чтения мимо
замка (видят либо до, либо после). Поколение ленты — `change_counter` (`MutableObjectWithSubscribers`):
сообщение подписано на ленту контейнерным ребром, лента — на активность.

Учёт имён вложений (арх 005 «Коллизии хвостов»): имя — пара «кастомный хвост, расширение» (`report.txt` и
`report.pdf` — разные имена), значение — сколько чанков ленты его держат сейчас. Имя занято, пока его держит хоть один
чанк: удалили последнего — имя свободно для нового. Приписка ` (2)` — часть хвоста держащего её чанка навсегда:
удаление соседа никого не переименовывает. Учёт ведёт менеджер активностей в той же точке, где места чанков (укладка,
изъятие, изменение сообщения, снос активности). Наружу лента не отдаётся ни в каком виде; итерации по ней нет.
"""
import dataclasses

from kernel.entities.base import MutableObjectWithSubscribers
from kernel.entities.identifiers import Identifier
from sync.collections_rw import ReadWriteDict, ReadWriteList


class Feed(MutableObjectWithSubscribers):
    __slots__ = ('_order', '_by_id', '_names', '_name')

    def __init__(self, name):
        MutableObjectWithSubscribers.__init__(self)
        self._name = name
        self._order = ReadWriteList(f'feed.order:{name}')
        self._by_id = ReadWriteDict(f'feed.by_id:{name}')
        self._names = ReadWriteDict(f'feed.names:{name}')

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

    def name_holders(self, name):
        """Сколько чанков ленты держат имя `(хвост, расширение)` сейчас; 0 — имя свободно."""
        found, count = self._names.try_get(name)
        return count if found else 0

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

    def _count_names(self, deltas):
        """Учесть держателей имён: `deltas` — `{(хвост, расширение): ±число}` одной мутации ленты."""
        for name, delta in deltas.items():
            if delta == 0:
                continue
            count = self.name_holders(name) + delta
            if count > 0:
                self._names.set(name, count)
            else:
                self._names.try_remove(name)

    def debug_snapshot(self):
        return {'name': self._name, 'length': self._order.size(), 'names': self._names.size(),
                'change_counter': self.change_counter}


@dataclasses.dataclass(frozen=True, slots=True)
class FeedSnapshot:
    """Снимок ленты: снимки сообщений (постулат снимков), поколение ленты на момент, идентификатор активности."""

    activity_id: Identifier
    generation: int
    messages: tuple

    def as_tuple(self):
        return (self.activity_id, self.generation, tuple(message.as_tuple() for message in self.messages))


class FeedView:
    """Лента как живой объект для модулей (ТЗ `TZ_kernel_cas` §2, решение архитектора 23.10): вид ленты, привязанный к
    активности, через которую её взяли. Комната и её корневая делят одну ленту (`Feed`), а событие ленты несёт id того,
    через кого обратились, — поэтому видов у одной ленты два, поколение у них общее. Хранилище остаётся внутренним:
    у вида только методы-делегаты в операции менеджера активностей (реализация одна — там замок ядра и события)."""

    __slots__ = ('_manager', '_activity_id')

    def __init__(self, manager, activity_id):
        self._manager = manager
        self._activity_id = activity_id

    @property
    def activity_id(self):
        """Активность, через которую взята лента (её id несут события операций этого вида)."""
        return self._activity_id

    def __iter__(self):
        raise TypeError(f'итерации по живой ленте {self._activity_id.value} не существует: живая выборка или снимок')

    # --- чтение ---

    def generation_atomic(self):
        """Поколение ленты — ожидание для CAS-методов ленты; растёт и от правки любого её сообщения."""
        return self._manager.kernel_get_feed_generation_atomic(self._activity_id)

    def generations_atomic(self):
        return self._manager.kernel_get_feed_generations_atomic(self._activity_id)

    def length_atomic(self):
        return self._manager.kernel_get_feed_length_atomic(self._activity_id)

    def get_message_atomic(self, message_id):
        return self._manager.kernel_get_message_atomic(self._activity_id, message_id)

    def get_message_at_atomic(self, index):
        return self._manager.kernel_get_message_at_atomic(self._activity_id, index)

    def messages_non_atomic(self, from_index=0, max_count=None):
        """Живая выборка: кортеж живых сообщений на момент; `max_count` — потолок."""
        return self._manager.kernel_get_feed_messages_non_atomic(self._activity_id, from_index, max_count)

    def snapshot_non_atomic(self, from_index=0, max_count=None, light=False):
        return self._manager.kernel_get_feed_snapshot_non_atomic(self._activity_id, from_index, max_count, light)

    def find_messages_atomic(self, meta_key, meta_value=None, backwards=True):
        return self._manager.kernel_find_messages_atomic(self._activity_id, meta_key, meta_value, backwards)

    def find_messages_iterative_non_atomic(self, predicate, batch=None, limit=None):
        if batch is None:
            return self._manager.kernel_find_messages_iterative_non_atomic(self._activity_id, predicate, limit=limit)
        return self._manager.kernel_find_messages_iterative_non_atomic(self._activity_id, predicate, batch, limit)

    # --- изменение ---

    def add_message_atomic(self, message):
        return self._manager.kernel_add_message_atomic(self._activity_id, message)

    def insert_message_after_atomic(self, anchor_message_id, message):
        return self._manager.kernel_insert_message_after_atomic(self._activity_id, anchor_message_id, message)

    def insert_message_at_atomic(self, index, message):
        return self._manager.kernel_insert_message_at_atomic(self._activity_id, index, message)

    def remove_message_atomic(self, message_id):
        return self._manager.kernel_remove_message_atomic(self._activity_id, message_id)

    def replace_message_content_atomic(self, message_id, source_message, meta_mode):
        return self._manager.kernel_replace_message_content_atomic(self._activity_id, message_id, source_message,
                                                                   meta_mode)

    def replace_or_add_message_atomic(self, message_id_or_none, message):
        return self._manager.kernel_replace_or_add_message_atomic(self._activity_id, message_id_or_none, message)

    def replace_range_atomic(self, from_message_id, to_message_id, new_messages):
        return self._manager.kernel_replace_feed_range_atomic(self._activity_id, from_message_id, to_message_id,
                                                              new_messages)

    def replace_messages_by_meta_atomic(self, meta_key, new_messages, stop_when_key_not_found=True, *, meta_value=None,
                                        insert_at=None):
        return self._manager.kernel_replace_messages_by_meta_atomic(self._activity_id, meta_key, new_messages,
                                                                    stop_when_key_not_found, meta_value=meta_value,
                                                                    insert_at=insert_at)

    def replace_messages_by_indexes_atomic(self, start_index, count, new_messages):
        return self._manager.kernel_replace_messages_by_indexes_atomic(self._activity_id, start_index, count,
                                                                       new_messages)

    # --- «сравнить поколение и изменить» (ТЗ `TZ_kernel_cas`): первым — ожидаемое поколение ленты; исход — `CasOutcome`

    def cas_add_message_atomic(self, expected_generation, message):
        return self._manager.kernel_cas_add_message_atomic(expected_generation, self._activity_id, message)

    def cas_insert_message_after_atomic(self, expected_generation, anchor_message_id, message):
        return self._manager.kernel_cas_insert_message_after_atomic(expected_generation, self._activity_id,
                                                                    anchor_message_id, message)

    def cas_insert_message_at_atomic(self, expected_generation, index, message):
        return self._manager.kernel_cas_insert_message_at_atomic(expected_generation, self._activity_id, index, message)

    def cas_remove_message_atomic(self, expected_generation, message_id):
        """Удалить, если лента не менялась («если не менялось само сообщение» — `message.cas_remove_atomic`)."""
        return self._manager.kernel_cas_remove_message_atomic(expected_generation, self._activity_id, message_id)

    def cas_replace_range_atomic(self, expected_generation, from_message_id, to_message_id, new_messages):
        return self._manager.kernel_cas_replace_feed_range_atomic(expected_generation, self._activity_id,
                                                                  from_message_id, to_message_id, new_messages)

    def cas_replace_messages_by_meta_atomic(self, expected_generation, meta_key, new_messages,
                                            stop_when_key_not_found=True, *, meta_value=None, insert_at=None):
        return self._manager.kernel_cas_replace_messages_by_meta_atomic(
            expected_generation, self._activity_id, meta_key, new_messages, stop_when_key_not_found,
            meta_value=meta_value, insert_at=insert_at)

    def cas_replace_messages_by_indexes_atomic(self, expected_generation, start_index, count, new_messages):
        return self._manager.kernel_cas_replace_messages_by_indexes_atomic(expected_generation, self._activity_id,
                                                                           start_index, count, new_messages)

    def __repr__(self):
        return f'FeedView({self._activity_id.value})'
