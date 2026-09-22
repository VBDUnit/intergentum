# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`MutableObject` — заглушка-протокол на этот заход (арх 005 «Базовые классы всех сущностей»).

ВРЕМЕННОЕ МЕСТО: по канону `TrackedObject`/`MutableObject` — сущности ядра (`005`), заход 1.2 переносит
и расширяет их в `kernel/` (`MutableObjectWithSubscribers`, подписчики-«bros»). Здесь — минимум,
который нужен коллекциям слоя уже сейчас: инкапсулированный атомарный счётчик изменений и публичный
`notify_change()`. Счётчик — сигнал для поллера, не барьер: окно «ребёнок тикнул, родитель ещё нет»
легально, чинить замками запрещено (арх 005).
"""
from sync.atomic import Atomic


class MutableObject:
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
