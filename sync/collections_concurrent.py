# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Семейство `Concurrent*`: коллекция под одним `Lock` — «пишут и читают равноправно» (арх 006 §5; навык §5.4).

`ConcurrentDict` — тот же набор составных операций, что у `ReadWriteDict`, под одним замком с
короткими критическими секциями. `ConcurrentQueue` — неблокирующая обёртка `deque`: `append`/`popleft`
потокобезопасны сами по себе (единственная почти-lock-free структура stdlib), замок не нужен;
`snapshot()` — через `deque.copy()` (одна неделимая C-операция; итерация по deque под мутацией
на свободно-поточной сборке бросила бы `RuntimeError`). Правило выбора семейства: чтений в разы
больше записей — `ReadWrite*`; иначе — `Concurrent*`; сомневаешься — `Concurrent*`.
"""
import collections

from sync.atomic import coerce_to_int
from sync.base import LEVEL_COLLECTION, holders_alive_sanity, validate_sanity
from sync.locks import Lock
from sync.mutable import MutableObject


class ConcurrentDict(MutableObject):
    def __init__(self, name=None, *, level=LEVEL_COLLECTION, sanity=None, quantum=None):
        MutableObject.__init__(self)
        self._lock = Lock(name, level=level, quantum=quantum, floor_check=False)
        if sanity is None:
            sanity = holders_alive_sanity(self._lock)
        else:
            validate_sanity(sanity)
        self._sanity = sanity
        self._items = {}

    @property
    def name(self):
        return self._lock.name

    def __iter__(self):
        raise TypeError(f'итерации по живой коллекции «{self.name}» не существует — обход через snapshot()')

    def _held(self):
        return self._lock.held(self._sanity)

    def try_get(self, key):
        with self._held():
            if key in self._items:
                return True, self._items[key]
            return False, None

    def contains(self, key):
        with self._held():
            return key in self._items

    def size(self):
        with self._held():
            return len(self._items)

    def __len__(self):
        return self.size()

    def is_empty_hint(self):
        """Подсказка «пусто» без замка: чтение длины словаря атомарно в любой сборке интерпретатора, а ответ значит
        ровно «в этот миг пусто» — как снимок, снятый под замком в тот же миг. Для горячих путей, где пустая
        коллекция — норма (мета чанка), и захват замка ради пустого кортежа — главная цена."""
        return not self._items

    def snapshot(self):
        with self._held():
            return tuple(self._items.items())

    def keys_snapshot(self):
        with self._held():
            return tuple(self._items)

    def values_snapshot(self):
        with self._held():
            return tuple(self._items.values())

    def set(self, key, value):
        with self._held():
            self._items[key] = value
            self.notify_change()

    def try_add(self, key, value):
        with self._held():
            if key in self._items:
                return False
            self._items[key] = value
            self.notify_change()
            return True

    def get_or_add(self, key, factory):
        with self._held():
            if key in self._items:
                return self._items[key]
            value = self._items[key] = factory()
            self.notify_change()
            return value

    def add_or_update(self, key, add, update):
        with self._held():
            if key in self._items:
                value = self._items[key] = update(self._items[key])
            else:
                value = self._items[key] = add
            self.notify_change()
            return value

    def try_remove(self, key):
        with self._held():
            if key in self._items:
                value = self._items.pop(key)
                self.notify_change()
                return True, value
            return False, None

    def try_update(self, key, new, comparand):
        with self._held():
            if key in self._items and self._items[key] == comparand:
                self._items[key] = new
                self.notify_change()
                return True
            return False

    # --- Interlocked по ключу: возвращают `(было ли, прежнее)` — семантика едина с `Atomic` и `Meta` (арх 006 §4) ---

    def add(self, key, delta):
        """Прибавить `delta` (целое) к значению ключа: не-число — 0, нецелое усекается; отсутствующий ключ — `delta`."""
        with self._held():
            found = key in self._items
            previous = self._items.get(key)
            self._items[key] = (coerce_to_int(previous) if found else 0) + delta
            self.notify_change()
            return found, previous

    def exchange(self, key, value):
        """Положить значение, вернуть прежнее."""
        with self._held():
            found = key in self._items
            previous = self._items.get(key)
            self._items[key] = value
            self.notify_change()
            return found, previous

    def compare_exchange(self, key, comparand, value):
        """Положить `value`, только если текущее равно `comparand`; отсутствующий ключ равен только `None`."""
        with self._held():
            found = key in self._items
            previous = self._items.get(key)
            if previous == comparand:
                self._items[key] = value
                self.notify_change()
            return found, previous

    def update_or_remove(self, key, fn):
        """`fn(найдено, прежнее) → (оставить, новое)` под замком: `оставить=False` снимает ключ. Вернуть
        `(найдено, прежнее)`. `fn` — быстрая, без чужих замков и ожиданий (как `add`/`update` у `add_or_update`)."""
        with self._held():
            found = key in self._items
            previous = self._items.get(key)
            keep, new = fn(found, previous)
            if keep:
                self._items[key] = new
                self.notify_change()
            elif found:
                del self._items[key]
                self.notify_change()
            return found, previous

    # --- многоключевые мутации одним захватом ---

    def update_or_remove_many(self, keys, fn, *, include_existing=False):
        """`fn(ключ, найдено, прежнее) → (оставить, новое)` для каждого ключа под одним захватом: решения считаются по
        состоянию до мутации и применяются разом; исключение `fn` — ничего не применено (всё или ничего). Вернуть
        кортеж `(найдено, прежнее)` по ключам. `fn` — быстрая, без чужих замков и ожиданий.
        При include_existing также обработать остальные ключи, существующие на момент захвата."""
        keys = tuple(keys)
        if not keys and not include_existing:
            return ()
        with self._held():
            items = self._items
            if include_existing:
                keys = tuple(dict.fromkeys((*keys, *items)))
            seen = tuple((key, key in items, items.get(key)) for key in keys)
            decisions = tuple(fn(key, found, previous) for key, found, previous in seen)
            changed = False
            for (key, found, _previous), (keep, new) in zip(seen, decisions):
                if keep:
                    items[key] = new
                    changed = True
                elif key in items:
                    del items[key]
                    changed = True
            if changed:
                self.notify_change()
            return tuple((found, previous) for _key, found, previous in seen)

    def set_many(self, pairs):
        pairs = tuple(pairs)
        if not pairs:
            return
        with self._held():
            for key, value in pairs:
                self._items[key] = value
            self.notify_change()

    def replace_where(self, predicate, pairs):
        """Снять все пары, для которых `predicate(ключ, значение)` истинен, и положить `pairs` — одним захватом;
        вернуть кортеж снятых пар. `predicate` — быстрый, без чужих замков."""
        pairs = tuple(pairs)
        with self._held():
            removed = tuple((key, value) for key, value in self._items.items() if predicate(key, value))
            for key, _ in removed:
                del self._items[key]
            for key, value in pairs:
                self._items[key] = value
            if removed or pairs:
                self.notify_change()
            return removed

    def clear(self):
        with self._held():
            if self._items:
                self._items.clear()
                self.notify_change()

    def debug_snapshot(self):
        snapshot = self._lock.debug_snapshot()
        snapshot['change_counter'] = self.change_counter
        return snapshot


class ConcurrentQueue(MutableObject):
    """Неблокирующая очередь на `deque`: `enqueue` / `try_dequeue` / `snapshot`."""

    def __init__(self, name=None):
        MutableObject.__init__(self)
        self._name = name if name is not None else f'ConcurrentQueue@{id(self):x}'
        self._items = collections.deque()

    @property
    def name(self):
        return self._name

    def __iter__(self):
        raise TypeError(f'итерации по живой коллекции «{self._name}» не существует — обход через snapshot()')

    def enqueue(self, item):
        self._items.append(item)
        self.notify_change()

    def try_dequeue(self):
        try:
            item = self._items.popleft()
        except IndexError:
            return False, None
        self.notify_change()
        return True, item

    def size(self):
        return len(self._items)

    def __len__(self):
        return len(self._items)

    def snapshot(self):
        return tuple(self._items.copy())

    def drain(self):
        """Забрать всё накопленное кортежем в порядке постановки и оставить очередь пустой.

        Замка у очереди нет (арх 006 §3 «вне этажей»: `deque` потокобезопасен на `append`/`popleft`), поэтому
        «снимок и очистка одним захватом» здесь — цикл `popleft` до `IndexError`: каждый элемент уходит ровно одному
        вычерпывающему, а конкурентные `enqueue` не теряются (они либо попали в этот `drain`, либо в следующий).
        """
        out = []
        items = self._items
        while True:
            try:
                out.append(items.popleft())
            except IndexError:
                break
        if out:
            self.notify_change()
        return tuple(out)

    def clear(self):
        if self._items:
            self._items.clear()
            self.notify_change()

    def debug_snapshot(self):
        return {'name': self._name, 'kind': 'ConcurrentQueue', 'size': len(self._items),
                'change_counter': self.change_counter}
