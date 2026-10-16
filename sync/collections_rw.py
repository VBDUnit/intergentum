# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `ReadWrite*`: коллекция + `ReadWriteLock` — «читают часто, пишут редко» (арх 006 §5; навык §5.4).

Общие правила: обход только через `snapshot()` (кортеж на момент, собран под замком); итерации по
живой коллекции НЕ существует (`__iter__` — ошибка типа); составные операции «прочитал–решил–записал»
— методами под одним захватом; фабрики `get_or_add`/`add_or_update` быстрые и без чужих замков
(исполняются под write-замком — уровень `LEVEL_COLLECTION`); все наследуют `MutableObject` и зовут
`notify_change()` под уже взятым замком на каждую СОСТОЯВШУЮСЯ мутацию.

Замок коллекции берётся внутренним `sanity` («держатели живы», навык §3: кому нечего проверять —
проверяет минимум) и квантом слоя; владелец может дать свой `sanity` (ядро — «система жива»).
Проверка этажей у внутреннего замка выключена: канон зовёт коллекции из корутин напрямую, потому что
критическая секция — наносекунды. Возвраты — кортежи `(найдено, значение)`, не `None`-как-результат.
"""
import collections

from sync.base import LEVEL_COLLECTION, holders_alive_sanity, validate_sanity
from sync.locks import ReadWriteLock
from sync.mutable import MutableObject


class _ReadWriteCollection(MutableObject):
    """Общее: RW-замок, `sanity` внутренних захватов, запрет итерации."""

    def __init__(self, name=None, *, level=LEVEL_COLLECTION, sanity=None, quantum=None):
        MutableObject.__init__(self)
        self._lock = ReadWriteLock(name, level=level, quantum=quantum, floor_check=False)
        if sanity is None:
            sanity = holders_alive_sanity(self._lock)
        else:
            validate_sanity(sanity)
        self._sanity = sanity

    @property
    def name(self):
        return self._lock.name

    def __iter__(self):
        raise TypeError(f'итерации по живой коллекции «{self.name}» не существует — обход через snapshot()')

    def _read(self):
        return self._lock.read_held(self._sanity)

    def _write(self):
        return self._lock.write_held(self._sanity)

    def debug_snapshot(self):
        snapshot = self._lock.debug_snapshot()
        snapshot['change_counter'] = self.change_counter
        return snapshot


class ReadWriteDict(_ReadWriteCollection):
    def __init__(self, name=None, *, level=LEVEL_COLLECTION, sanity=None, quantum=None):
        super().__init__(name, level=level, sanity=sanity, quantum=quantum)
        self._items = {}

    # --- чтения (read-замок) ---

    def try_get(self, key):
        with self._read():
            if key in self._items:
                return True, self._items[key]
            return False, None

    def contains(self, key):
        with self._read():
            return key in self._items

    def size(self):
        with self._read():
            return len(self._items)

    def __len__(self):
        return self.size()

    def snapshot(self):
        """Кортеж пар `(ключ, значение)` на момент."""
        with self._read():
            return tuple(self._items.items())

    def keys_snapshot(self):
        with self._read():
            return tuple(self._items)

    def values_snapshot(self):
        with self._read():
            return tuple(self._items.values())

    # --- мутации (write-замок) ---

    def set(self, key, value):
        with self._write():
            self._items[key] = value
            self.notify_change()

    def try_add(self, key, value):
        """Добавить, если ключа нет; `True` — добавлено."""
        with self._write():
            if key in self._items:
                return False
            self._items[key] = value
            self.notify_change()
            return True

    def get_or_add(self, key, factory):
        """Вернуть существующее или создать фабрикой под замком — фабрика зовётся ровно раз на ключ."""
        with self._write():
            if key in self._items:
                return self._items[key]
            value = self._items[key] = factory()
            self.notify_change()
            return value

    def add_or_update(self, key, add, update):
        """Нет ключа — положить `add`; есть — заменить на `update(старое)`; вернуть итог."""
        with self._write():
            if key in self._items:
                value = self._items[key] = update(self._items[key])
            else:
                value = self._items[key] = add
            self.notify_change()
            return value

    def try_remove(self, key):
        """`(True, значение)` или `(False, None)`."""
        with self._write():
            if key in self._items:
                value = self._items.pop(key)
                self.notify_change()
                return True, value
            return False, None

    def try_update(self, key, new, comparand):
        """Заменить на `new`, только если текущее равно `comparand`; `True` — заменено."""
        with self._write():
            if key in self._items and self._items[key] == comparand:
                self._items[key] = new
                self.notify_change()
                return True
            return False

    def clear(self):
        with self._write():
            if self._items:
                self._items.clear()
                self.notify_change()


class ReadWriteList(_ReadWriteCollection):
    def __init__(self, name=None, *, level=LEVEL_COLLECTION, sanity=None, quantum=None):
        super().__init__(name, level=level, sanity=sanity, quantum=quantum)
        self._items = []

    # --- чтения ---

    def try_get(self, index):
        with self._read():
            if -len(self._items) <= index < len(self._items):
                return True, self._items[index]
            return False, None

    def size(self):
        with self._read():
            return len(self._items)

    def __len__(self):
        return self.size()

    def snapshot(self):
        with self._read():
            return tuple(self._items)

    def index_where(self, predicate):
        """Индекс первого элемента по предикату или `-1`."""
        with self._read():
            for index, item in enumerate(self._items):
                if predicate(item):
                    return index
            return -1

    # --- мутации ---

    def append(self, item):
        with self._write():
            self._items.append(item)
            self.notify_change()

    def insert(self, index, item):
        with self._write():
            self._items.insert(index, item)
            self.notify_change()

    def try_remove_at(self, index):
        with self._write():
            if -len(self._items) <= index < len(self._items):
                item = self._items.pop(index)
                self.notify_change()
                return True, item
            return False, None

    def try_replace_at(self, index, item):
        with self._write():
            if -len(self._items) <= index < len(self._items):
                self._items[index] = item
                self.notify_change()
                return True
            return False

    def try_pop(self, index=-1):
        """`(True, элемент)` с конца (или по индексу) или `(False, None)`, если пусто."""
        return self.try_remove_at(index)

    def remove_first_where(self, predicate):
        """Удалить первый элемент по предикату: `(True, элемент)` или `(False, None)`."""
        with self._write():
            for index, item in enumerate(self._items):
                if predicate(item):
                    del self._items[index]
                    self.notify_change()
                    return True, item
            return False, None

    def replace_where(self, predicate, replacement):
        """Заменить все элементы по предикату на `replacement(элемент)`; вернуть число замен."""
        with self._write():
            replaced = 0
            for index, item in enumerate(self._items):
                if predicate(item):
                    self._items[index] = replacement(item)
                    replaced += 1
            if replaced:
                self.notify_change()
            return replaced

    def clear(self):
        with self._write():
            if self._items:
                self._items.clear()
                self.notify_change()


class ReadWriteSet(_ReadWriteCollection):
    def __init__(self, name=None, *, level=LEVEL_COLLECTION, sanity=None, quantum=None):
        super().__init__(name, level=level, sanity=sanity, quantum=quantum)
        self._items = set()

    def contains(self, item):
        with self._read():
            return item in self._items

    def size(self):
        with self._read():
            return len(self._items)

    def __len__(self):
        return self.size()

    def snapshot(self):
        with self._read():
            return tuple(self._items)

    def add(self, item):
        """`True` — добавлен; `False` — уже был."""
        with self._write():
            if item in self._items:
                return False
            self._items.add(item)
            self.notify_change()
            return True

    def try_remove(self, item):
        with self._write():
            if item in self._items:
                self._items.discard(item)
                self.notify_change()
                return True
            return False

    def clear(self):
        with self._write():
            if self._items:
                self._items.clear()
                self.notify_change()


class ReadWriteQueue(_ReadWriteCollection):
    """FIFO под RW-замком — для очередей, которые часто просматривают."""

    def __init__(self, name=None, *, level=LEVEL_COLLECTION, sanity=None, quantum=None):
        super().__init__(name, level=level, sanity=sanity, quantum=quantum)
        self._items = collections.deque()

    def size(self):
        with self._read():
            return len(self._items)

    def __len__(self):
        return self.size()

    def snapshot(self):
        with self._read():
            return tuple(self._items)

    def try_peek(self):
        with self._read():
            if self._items:
                return True, self._items[0]
            return False, None

    def enqueue(self, item):
        with self._write():
            self._items.append(item)
            self.notify_change()

    def try_dequeue(self):
        with self._write():
            if self._items:
                item = self._items.popleft()
                self.notify_change()
                return True, item
            return False, None

    def enqueue_bounded(self, item, limit, *, evict_oldest, absorbed_by=None):
        """Добавить с потолком одним захватом (ТЗ 1.15ж, пакет 2.13: B-06, вердикт 9.7): место есть — добавить;
        полна — при `evict_oldest` вытеснить старейший и добавить, иначе отказать. Вернуть `(добавлено, вытесненный
        или None)`. Проверка размера и изменение неделимы: конкурентные добавления не переполняют очередь и не
        выбрасывают лишнего. `absorbed_by(последний)` истинно — новый поглощён последним элементом и не добавляется
        (`(True, None)`; ТЗ 1.15и, схлопывание правок при стриминге): поглощает только хвост — порядок не меняется.
        Предикат исполняется под write-замком — быстрый и без чужих замков, как фабрики коллекций слоя."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError(f'потолок очереди «{self._name}» — положительное целое, получено {limit!r}')
        with self._write():
            if absorbed_by is not None and self._items and absorbed_by(self._items[-1]):
                return True, None
            evicted = None
            if len(self._items) >= limit:
                if not evict_oldest:
                    return False, None
                evicted = self._items.popleft()
            self._items.append(item)
            self.notify_change()
            return True, evicted

    def drain(self):
        """Забрать всё накопленное кортежем в порядке постановки и опустошить очередь одним захватом write-замка."""
        with self._write():
            if not self._items:
                return ()
            out = tuple(self._items)
            self._items.clear()
            self.notify_change()
            return out

    def clear(self):
        with self._write():
            if self._items:
                self._items.clear()
                self.notify_change()
