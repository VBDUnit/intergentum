# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`EntityRegistry` — один каркас реестра сущностей для менеджеров ядра (вердикт архитектора по F-08 ревизии
1.1–1.10; арх 040 §1.1: поведения в `KernelSubsystem` нет, общий каркас — композицией полем менеджера; навык
`kernel` §9: реестр — единственная точка правды).

Разделение ответственности: RW-словарь слоя (`ReadWriteDict`) отвечает за потокобезопасность словаря — он внутри
и наружу не отдаётся; реестр отвечает за то, что отличает реестр от словаря: **опубликованный снимок** для чтений
без замка (горячий путь: обычный `dict`, подменяется целиком под `KernelLock` после каждой мутации; старый снимок
дочитают его читатели), выдачи в порядке ключей, снятие пачки сущностей по условию одним захватом. Чего реестр
не знает: владельцев, событий, гейтов, оповещений — это дело менеджера. Пара производных событий реестра с
контрактом «вето → ошибка регистрации» — `emit_registry_event` рядом: один контракт на все менеджеры.
"""
from sync.collections_rw import ReadWriteDict


class EntityRegistry:
    """Реестр ключ → сущность: мутации — под `KernelLock` у вызывающего, чтения — по опубликованному снимку."""

    __slots__ = ('_items', '_view')

    def __init__(self, name):
        self._items = ReadWriteDict(name)
        self._view = {}

    # --- чтения без замка (опубликованный снимок) ---

    @property
    def name(self):
        return self._items.name

    def get(self, key, default=None):
        return self._view.get(key, default)

    def contains(self, key):
        return key in self._view

    def size(self):
        return len(self._view)

    def keys(self):
        """Кортеж ключей в порядке сортировки."""
        return tuple(sorted(self._view))

    def items(self):
        """Кортеж пар `(ключ, сущность)` в порядке ключей."""
        return tuple(sorted(self._view.items()))

    def values(self):
        """Кортеж сущностей в порядке ключей."""
        return tuple(entity for _, entity in sorted(self._view.items()))

    # --- мутации (каждая публикует новый снимок) ---

    def _publish(self):
        self._view = dict(self._items.snapshot())

    def try_add(self, key, entity):
        """Добавить, если ключа нет; `False` — занят (без подмены)."""
        added = self._items.try_add(key, entity)
        if added:
            self._publish()
        return added

    def set(self, key, entity):
        """Положить (новую или на место старой) и опубликовать."""
        self._items.set(key, entity)
        self._publish()

    def try_remove(self, key):
        """`(было ли, сущность)`; снятие публикуется."""
        found, entity = self._items.try_remove(key)
        if found:
            self._publish()
        return found, entity

    def remove_where(self, predicate):
        """Снять все пары, для которых `predicate(ключ, сущность)` истинен, одной публикацией; вернуть снятые пары
        в порядке ключей. `predicate` — быстрый, без чужих замков (исполняется под `KernelLock` вызывающего)."""
        removed = tuple((key, entity) for key, entity in self.items() if predicate(key, entity))
        for key, _ in removed:
            self._items.try_remove(key)
        if removed:
            self._publish()
        return removed

    def clear(self):
        self._items.clear()
        self._view = {}

    def debug_snapshot(self):
        snapshot = self._items.debug_snapshot()
        snapshot['published'] = len(self._view)
        return snapshot


def emit_registry_event(events, event, payload_factory, error_class, what):
    """Эмит производного события реестра (пара «перед»/«после» регистрации, удаления, изменения): без подписчиков —
    `None` без сборки нагрузки; вето синхронного обработчика — `error_class` с перечнем «кто: почему». Вернуть
    результат эмита."""
    if events is None or not events.has_subscribers(event):
        return None
    result = events.kernel_emit_lazy_atomic(event, payload_factory)
    if result.vetoes:
        raise error_class(f'{what} отвергнута вето: ' + '; '.join(f'{who}: {why}' for who, why in result.vetoes))
    return result
