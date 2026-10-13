# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Равенство значений набора Value — одно на ядро (ревизия 1.1–1.10, этап 5; концепт 040 §3.2: текст сравнивается
без учёта регистра; арх 042 §3: утверждение `same`).

Семантика — объединение прежних сравнений предикатов поиска и утверждений: `bool` не равен числам (`True` ≠ `1`);
числа — по значению (`1 == 1.0 == Decimal('1')`); строки — через `casefold` при `case_sensitive=False`; прочее —
через `==` одинаковых типов (список и кортеж — разные типы и по `==` не равны); несравнимое — `False`.
"""
import numbers


def values_equal(left, right, *, case_sensitive=False):
    """Равны ли два значения; `case_sensitive` касается только строк."""
    # `True` ≠ `1`: булево равно только булеву (концепт 040 §3.2, вердикт архитектора по R-08 второго ревью).
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, numbers.Number) and isinstance(right, numbers.Number):
        try:
            return bool(left == right)
        except (TypeError, ValueError):
            return False
    if isinstance(left, str) and isinstance(right, str):
        return left == right if case_sensitive else left.casefold() == right.casefold()
    if type(left) is not type(right):
        return False
    try:
        return bool(left == right)
    except (TypeError, ValueError):
        return False
