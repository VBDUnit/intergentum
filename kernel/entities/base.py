# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Базовые классы сущностей ядра (арх 005 «Базовые классы всех сущностей»; 085 §2; навык `data-units` §8).

`TrackedObject` — единый предок всех сущностей. `MutableObject` (счётчик изменений, `notify_change()`) живёт в
`sync/mutable.py`: слой ниже ядра, коллекции слоя наследуют его, ядро импортирует — не наоборот.
`MutableObjectWithSubscribers` — контейнеры: набор слабых ссылок на подписчиков («bros»), после инкремента
себя уведомляет живых; защита от циклов — набор посещённых из пула (ноль аллокаций на горячем пути);
политика дерева синхронизации (085 §2): контейнерное ребро у узла ноль или одно — проверяется при
`subscribe`; прочие подписки — пассажиры механизма.

Контракт (маркеры «не чинить»): счётчик — сигнал для поллера, не барьер: цепочка неатомарна как целое,
окно «ребёнок тикнул, родитель ещё нет» легально; чинить замками запрещено. Уведомление — тупой сигнал без
нагрузки, порядка и вето. Значения счётчиков в снимки не входят.

Многопоточность: набор подписчиков — под `sync.Lock` (мутации редки — подписка при рождении контейнера);
уведомление читает СНИМОК набора и идёт по нему без замка, чтобы не держать замок ребёнка при входе в
родителя (иначе иерархия замков разных объектов — источник дедлоков). Пул наборов посещённых —
`sync.ObjectPool` слоя (арх 006 §5); на горячем пути (нет подписчиков) ни замок, ни пул не трогаются.
`sanity` замков — минимум слоя «держатели живы» (арх 006 §2): константы не существует.
"""
import weakref

from sync.base import LEVEL_META, holders_alive_sanity
from sync.locks import Lock
from sync.mutable import MutableObject, TrackedObject
from sync.pool import ObjectPool

#: Пул наборов посещённых для защиты от циклов: наборы переиспользуются, аллокация — только при росте
#: глубины вложенных уведомлений сверх запаса; 8 — глубже дерево «сообщение → лента → активность → комната
#: → корень» не бывает, а запас вдвое покрывает пассажиров механизма. Уведомления идут и из-под `KernelLock`
#: в потоке цикла, поэтому проверка этажей у замка пула снята, как у замков подписчиков.
VISITED_POOL_SIZE = 8
_visited_pool = ObjectPool(set, min_idle=0, max_idle=VISITED_POOL_SIZE, name='mutable-visited-pool', level=LEVEL_META,
                           floor_check=False)


class SubscriptionError(ValueError):
    """Нарушение правил подписки: себя на себя или второе контейнерное ребро (085 §2)."""


class MutableObjectWithSubscribers(MutableObject):
    """Мутабельный объект с подписчиками: тик себя → тик живых подписчиков, с защитой от циклов."""

    __slots__ = ('_subscribers', '_container', '_subscribers_lock', '__weakref__')

    def __init__(self):
        MutableObject.__init__(self)
        self._subscribers = ()          # кортеж слабых ссылок — заменяется целиком под замком (снимок для чтения)
        self._container = None          # слабая ссылка на контейнерного родителя или None
        self._subscribers_lock = None   # заводится при первой подписке: без подписчиков объект стоит ноль

    # --- подписка ---

    def _lock(self):
        lock = self._subscribers_lock
        if lock is None:
            lock = Lock(f'subscribers@{id(self):x}', level=LEVEL_META, floor_check=False)
            self._subscribers_lock = lock
        return lock

    def subscribe(self, subscriber, *, container=True):
        """Подписать `subscriber` (другой `MutableObject`) на свои изменения.

        `container=True` — контейнерное ребро дерева синхронизации: у узла оно одно; второе — ошибка.
        `container=False` — пассажир механизма (watch-окно, кеш-инвалидатор): системный обход по нему не ходит.
        """
        if subscriber is self:
            raise SubscriptionError('регистрация себя подписчиком себя — ошибка')
        if not isinstance(subscriber, MutableObject):
            raise SubscriptionError(f'подписчик — MutableObject, получено {type(subscriber).__name__}')
        lock = self._lock()
        with lock.held(holders_alive_sanity(lock)):
            live = [ref for ref in self._subscribers if ref() is not None]      # мёртвые — выметаем попутно
            if container:
                current = self._container() if self._container is not None else None
                if current is not None and current is not subscriber:
                    raise SubscriptionError(
                        f'второй контейнерный родитель: у узла уже есть контейнер {type(current).__name__}; '
                        f'контейнерных рёбер у узла ноль или одно (085 §2)')
                self._container = weakref.ref(subscriber)
            if not any(ref() is subscriber for ref in live):
                live.append(weakref.ref(subscriber))
            self._subscribers = tuple(live)

    def unsubscribe(self, subscriber):
        """Снять подписку; `True` — была снята, `False` — такого подписчика не было."""
        lock = self._lock()
        with lock.held(holders_alive_sanity(lock)):
            live = [ref for ref in self._subscribers if ref() is not None]
            kept = [ref for ref in live if ref() is not subscriber]
            found = len(kept) != len(live)
            if self._container is not None and self._container() is subscriber:
                self._container = None
            self._subscribers = tuple(kept)
            return found

    def subscribers_count(self):
        """Число живых подписчиков (диагностика; мёртвые не считаются)."""
        return sum(1 for ref in self._subscribers if ref() is not None)

    def container(self):
        """Контейнерный родитель или `None`."""
        return self._container() if self._container is not None else None

    # --- уведомление ---

    def notify_change(self):
        """Тикнуть себя; есть подписчики — уведомить живых (защита от циклов набором посещённых из пула)."""
        MutableObject.notify_change(self)
        if not self._subscribers:
            return
        visited = _visited_pool.acquire(_visited_pool.holders_alive)
        try:
            visited.add(id(self))
            self._propagate(visited)
        finally:
            visited.clear()                      # деструктора у пула нет: чистит владелец перед возвратом
            _visited_pool.release(visited)

    def _propagate(self, visited):
        for ref in self._subscribers:           # снимок-кортеж; замок не нужен
            target = ref()
            if target is None or id(target) in visited:
                continue
            visited.add(id(target))
            if isinstance(target, MutableObjectWithSubscribers):
                MutableObject.notify_change(target)
                target._propagate(visited)
            else:
                target.notify_change()
