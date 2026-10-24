# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Расстояние правки и сходство строк (арх 040 §6.3; решение владельца 23.10): одна правда для модулей, которым нужно
нечёткое сравнение (модуль файлов — пути, заголовки, текст правок; распознаватель — имена тулов и аргументов).

Расстояние Левенштейна — вставка, удаление, замена символа стоят по одной правке; с `transpositions` ещё перестановка
двух соседних символов — одна правка (Дамерау, вариант «оптимальное выравнивание строк», OSA: каждый участок
правится не больше одного раза). Таблица — построчно, в памяти три строки. `limit` — отсечение: ответ больше —
`limit + 1`, считать дальше незачем (выход по разнице длин и по минимуму строки таблицы).

Строка от агента может быть длинной: квадрат на мегабайте — минуты. Без `limit` строки длиннее `MAX_UNLIMITED`
отвергаются (`ValueError`) — вызывающий даёт `limit`, и тогда считается полоса шириной `2·limit + 1` вокруг диагонали.
"""
import math

#: Потолок длины строк для расчёта без отсечения (квадрат 10⁸ клеток — уже секунды на чистом Python).
MAX_UNLIMITED = 10_000


def _check(left, right):
    if not isinstance(left, str) or not isinstance(right, str):
        raise TypeError('строки сравнения — str')


def edit_distance(left, right, *, limit=None, transpositions=False):
    """Расстояние правки; `limit` — отсечение (больше — `limit + 1`); `transpositions` — перестановка соседних одной
    правкой."""
    _check(left, right)
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 0):
        raise ValueError(f'limit — целое ≥ 0 или None, получено {limit!r}')
    if left == right:
        return 0
    if len(left) < len(right):
        left, right = right, left
    if limit is None and len(left) > MAX_UNLIMITED:
        raise ValueError(f'строка длиннее {MAX_UNLIMITED} символов: дай limit — считается полоса вокруг диагонали')
    if limit is not None and len(left) - len(right) > limit:
        return limit + 1
    width = len(right)
    big = len(left) + width + 1                       # «бесконечность» клеток вне полосы
    before = None
    previous = list(range(width + 1))
    for row in range(1, len(left) + 1):
        char = left[row - 1]
        low = 1 if limit is None else max(1, row - limit)
        high = width if limit is None else min(width, row + limit)
        current = [big] * (width + 1)
        current[0] = row
        best = row if low == 1 else big
        for column in range(low, high + 1):
            other = right[column - 1]
            value = min(previous[column] + 1, current[column - 1] + 1, previous[column - 1] + (char != other))
            if (transpositions and row > 1 and column > 1 and char == right[column - 2]
                    and left[row - 2] == other):
                value = min(value, before[column - 2] + 1)
            current[column] = value
            if value < best:
                best = value
        if limit is not None and best > limit:
            return limit + 1
        before, previous = previous, current
    found = previous[width]
    return found if limit is None or found <= limit else limit + 1


def similarity(left, right, *, threshold=0.0, transpositions=False):
    """Сходство `1 − расстояние / длина длинной` (0…1); ниже `threshold` точное значение не нужно — расстояние
    считается с отсечением, и ответ лишь гарантированно меньше порога."""
    _check(left, right)
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not 0.0 <= threshold <= 1.0:
        raise ValueError(f'threshold — число 0…1, получено {threshold!r}')
    longest = max(len(left), len(right))
    if longest == 0:
        return 1.0
    # Допуск на двоичную дробь: (1 − 0.9) · 50 во float — 4.999…, а не 5; без него отсечение на правку строже, и
    # «гарантированно меньше порога» превращается в «ровно порог».
    limit = math.floor((1.0 - threshold) * longest + 1e-9) if threshold > 0 else None
    found = edit_distance(left, right, limit=limit, transpositions=transpositions)
    return max(0.0, 1.0 - found / longest)
