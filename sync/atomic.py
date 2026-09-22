# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`Atomic` — Interlocked-операции с семантикой `Meta` (арх 006 §4; арх 011 §3; навык §5.1).

Внутри — значение и крошечный `threading.Lock` (внутри слоя stdlib-замок легален как реализация).
CPU-атомиков в Python нет и они бессмысленны; класс существует ради семантики «кто первый»
(`compare_exchange` + возврат предыдущего) и единого API с `Meta`. Асинхронного варианта нет:
операции неблокирующие, из корутин зовутся напрямую. Приведение числовых операций — как у `Meta`:
не-число (строка, `None`, объект) — 0; нецелое — усекается отсечением дробной части.
"""
import numbers
import threading


def coerce_to_int(value):
    """Правило приведения арх 011 §3: не-число → 0, нецелое → усечь к нулю, NaN/∞ → 0."""
    if isinstance(value, int):
        return value
    if isinstance(value, numbers.Number):
        try:
            return int(value)
        except (ValueError, OverflowError, TypeError):
            return 0
    return 0


class Atomic:
    __slots__ = ('_value', '_lock')

    def __init__(self, value=0):
        self._value = value
        self._lock = threading.Lock()

    def get(self):
        with self._lock:
            return self._value

    def set(self, value):
        with self._lock:
            self._value = value

    def exchange(self, value):
        """Заменить и вернуть предыдущее."""
        with self._lock:
            previous = self._value
            self._value = value
            return previous

    def compare_exchange(self, comparand, value):
        """Заменить только при равенстве текущего `comparand`; вернуть предыдущее в любом случае."""
        with self._lock:
            previous = self._value
            if previous == comparand:
                self._value = value
            return previous

    def add(self, delta):
        """Прибавить целое слагаемое (с приведением) и вернуть предыдущее."""
        step = coerce_to_int(delta)
        with self._lock:
            previous = self._value
            self._value = coerce_to_int(previous) + step
            return previous

    def increment(self):
        return self.add(1)

    def decrement(self):
        return self.add(-1)

    def __repr__(self):
        return f'Atomic({self.get()!r})'
