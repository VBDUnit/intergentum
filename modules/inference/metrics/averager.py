# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`Averager` — канон агрегата метрик (арх инференса §9.2, код архитектора): кольцо `count` значений; первое значение
преднаполняет всё кольцо (медиана и среднее осмысленны сразу, без прогрева); мусор (NaN, ±бесконечность) — ошибка:
доверенный код, положивший мусор, — баг, падаем громко.

Кольцо живёт внутри банка метрик агента, а банк меняется копированием (`copy`) под замком словаря банков: читатель
снимка никогда не видит кольцо посреди записи."""
import math
import statistics


class Averager:
    __slots__ = ('_ring', '_count', '_next', '_last')

    def __init__(self, count):
        if isinstance(count, bool) or not isinstance(count, int) or count < 2:
            raise ValueError(f'размер кольца Averager — целое ≥ 2, получено {count!r}')
        self._count = count
        self._ring = []
        self._next = 0
        self._last = None

    def put_value(self, value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f'Averager: значение {value!r} — не конечное число')
        if not self._ring:
            self._ring = [value] * self._count
            self._next = 1 % self._count
        else:
            self._ring[self._next] = value
            self._next = (self._next + 1) % self._count
        self._last = value

    def get_median(self):
        return statistics.median(self._ring) if self._ring else None

    def get_avg(self):
        return sum(self._ring) / self._count if self._ring else None

    def get_avg_avg_last(self):
        """(среднее + последнее) / 2 — гибрид истории и свежести."""
        return (self.get_avg() + self._last) / 2 if self._ring else None

    def copy(self):
        twin = Averager(self._count)
        twin._ring = list(self._ring)
        twin._next = self._next
        twin._last = self._last
        return twin

    def summary(self):
        """Значения для снимка метрик (078): медиана, среднее, гибрид; пустое кольцо — `None` у всех."""
        return {'median': self.get_median(), 'avg': self.get_avg(), 'avg_avg_last': self.get_avg_avg_last()}
