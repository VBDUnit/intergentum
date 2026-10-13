# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`EntityRegistry` — один каркас реестра сущностей для менеджеров ядра (вердикт архитектора по F-08 ревизии
1.1–1.10; арх 040 §1.1: поведения в `KernelSubsystem` нет, общий каркас — композицией полем менеджера; навык
`kernel` §9: реестр — единственная точка правды).

Разделение ответственности: RW-словарь слоя (`ReadWriteDict`) отвечает за потокобезопасность словаря — он внутри
и наружу не отдаётся; реестр отвечает за то, что отличает реестр от словаря: **опубликованный снимок** для чтений
без замка (горячий путь: обычный `dict`, подменяется целиком под `KernelLock` после каждой мутации; старый снимок
дочитают его читатели), выдачи в порядке ключей, снятие пачки сущностей по условию одним захватом. Чего реестр
не знает: владельцев, событий, гейтов, оповещений — это дело менеджера. Пара производных событий реестра —
`emit_registry_before` / `emit_registry_after` рядом, один контракт на все менеджеры (арх 050 §4): вето у события
«перед» — ошибка операции вызвавшему; у события «после» откатывать нечего — вето даёт одно предупреждение.
"""
#: MECHANISM: Реестры сущностей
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


def emit_registry_before(events, event, payload_factory, error_class=None, what=None):
    """Событие «перед …» реестра (регистрация, удаление, изменение): нагрузка собирается лениво; вето синхронного
    обработчика — `error_class(«what отвергнута вето: кто: почему»)`, без класса — `EventVetoedError`. Менеджера
    событий ещё нет (`None`) — события нет, `None`. Вернуть результат эмита."""
    if events is None:
        return None
    result = events.kernel_emit_lazy_atomic(event, payload_factory)
    result.raise_if_vetoed(error_class, what)
    return result


def emit_registry_after(events, event, payload_factory, notify, code):
    """Событие «после …» реестра: операция состоялась, вето отменить её не может — одно предупреждение `code`
    через `notify` с перечнем «кто: почему», исключения нет. Вернуть результат эмита."""
    if events is None:
        return None
    result = events.kernel_emit_lazy_atomic(event, payload_factory)
    result.warn_if_vetoed(notify, code)
    return result


async def wait_idle_async(kernel, changes, busy, deadline=None, quantum=None):
    """Ждать квантами на событии `changes`, пока `busy()` (ТЗ 1.15ж, пакет 2.1: MM-07 — один цикл «закрыть — ждать —
    снять» на менеджеры эффекторов, тулов и модулей): Правило 3 с дедлайном-моментом монотонных часов
    (`sys.time.monotonic`; `None` — пока ядро живо). Вернуть, дождались ли: ядро умерло или дедлайн вышел — `False`.
    `busy` зовётся вызывающим слоем — ему решать, что считать занятостью (ячейка, живые активности, счётчик вызовов)."""
    from kernel import system_acts
    from sync import settings as sync_settings
    while busy():
        if not kernel.is_alive():
            return False
        step = quantum if quantum is not None else sync_settings.current().quantum
        if deadline is not None:
            remaining = deadline - system_acts.monotonic()
            if remaining <= 0:
                return False
            step = min(step, remaining)
        await changes.try_wait_for(step)
    return True
