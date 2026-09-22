# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`TrackedObject` и `MutableObject` — предки всех сущностей (арх 005 «Базовые классы всех сущностей»).

Живут в слое `sync/` по решению ТЗ захода 1.2 (п.9): слой ниже ядра, коллекции слоя наследуют
`MutableObject`, ядро импортирует его отсюда — не наоборот. Ядру принадлежит расширение
`MutableObjectWithSubscribers` (`kernel/entities/base.py`). Здесь — минимум без знания ядра:
единый предок и инкапсулированный атомарный счётчик изменений с публичным `notify_change()`.
Счётчик — сигнал для поллера, не барьер: окно «ребёнок тикнул, родитель ещё нет» легально, чинить
замками запрещено (арх 005). «Поколение» сущности из концепта 010 — это и есть `change_counter`.
"""
from sync.atomic import Atomic


class TrackedObject:
    """Единый предок всех сущностей системы (аналог object — свой, расширяемый)."""

    __slots__ = ()


class MutableObject(TrackedObject):
    """Мутабельная сущность: счётчик изменений по праву рождения."""

    __slots__ = ('_change_counter',)

    def __init__(self):
        self._change_counter = Atomic(0)

    @property
    def change_counter(self):
        return self._change_counter.get()

    def notify_change(self):
        """Тикнуть счётчик: зовут наследники внутри мутаций и владеющий код после пакетной правки."""
        self._change_counter.increment()
