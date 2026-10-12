# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`SubtreeTable` — адресная доставка по идентичности мира (ТЗ 1.15е §2.5; вердикты §8 В1, В2).

Таблица «идентичность мира → канал вниз, в чьём поддереве этот мир». Живое производное состояние каналов: в снимок
не входит, после восстановления дети присоединяются заново и докладываются. Заполняется докладами снизу
(`SubtreeReport`), которые родитель пересылает вверх до корня — у корня полная карта сети, у середины — карта своего
поддерева; доклад с канала вверх в таблицу не идёт (карты вниз нет). Решение на узле — `route`: своя → `SELF`; в
таблице → канал; нет и есть канал вверх → `UP`; нет и я корень → `None`.

Таблицу правят потоки читателей каналов (замок ядра они не берут никогда) и атомарная операция отсоединения — обе
стороны через методы `ReadWriteDict`, составные операции — одним захватом.
"""
from sync.collections_rw import ReadWriteDict

#: Решения `route`, отличные от канала.
ROUTE_SELF = 'self'
ROUTE_UP = 'up'


class SubtreeTable:
    __slots__ = ('_down',)

    def __init__(self):
        self._down = ReadWriteDict('channels.subtree')

    def add(self, channel, worlds):
        """Доклад `attached` снизу: все миры поддерева — за этим каналом (повтор — перезапись: мир переехал)."""
        for world in worlds:
            self._down.set(world, channel)

    def remove_worlds(self, worlds):
        """Доклад `detached` снизу: убрать названные миры; вернуть кортеж убранных."""
        removed = []
        for world in worlds:
            found, _channel = self._down.try_remove(world)
            if found:
                removed.append(world)
        return tuple(removed)

    def remove_channel(self, channel):
        """Канал вниз закрылся или отсоединён: убрать всё его поддерево; вернуть кортеж убранных (пусто — повтор)."""
        worlds = tuple(world for world, owner in self._down.snapshot() if owner is channel)
        return self.remove_worlds(worlds)

    def worlds_of(self, channel):
        return tuple(world for world, owner in self._down.snapshot() if owner is channel)

    def worlds(self):
        return self._down.keys_snapshot()

    def route(self, world, own, uplink):
        """Куда слать адресное: `ROUTE_SELF`, канал вниз, `ROUTE_UP` (есть живой канал вверх) либо `None`."""
        if world == own:
            return ROUTE_SELF
        found, channel = self._down.try_get(world)
        if found and not channel.is_closed:
            return channel
        if uplink is not None and not uplink.is_closed and uplink.carries_objects:
            return ROUTE_UP
        return None

    def debug_snapshot(self):
        return {'/'.join(str(part) for part in world): channel.name for world, channel in self._down.snapshot()}
